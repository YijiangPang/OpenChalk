"""Regressions from the lexical retrieval and reversible summary experiments."""

import runpy
import tempfile
import unittest
from pathlib import Path

from openchalk import Forum, Invalid, NotFound


class SourceTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(folder) / "sources.db"
        self.a = self.enterContext(Forum.create(self.path, "Ada"))
        self.b = self.enterContext(Forum(self.path, "Bo"))
        self.c = self.enterContext(Forum(self.path, "Cy"))
        self.r = self.enterContext(Forum(self.path, "Lin"))

    def test_all_retrieval_probe_queries_and_negative_controls(self):
        path = Path(__file__).resolve().parents[1] / "evidence/04_retrieval/probe.py"
        fixture = runpy.run_path(str(path))
        cases = fixture["FIXTURE"]
        # Reproduce the complete 626-entry corpus, including unrelated busywork.
        db = fixture["make"](index=False)
        self.addCleanup(db.close)
        mapping = {}
        for eid, kind, parent, body in db.execute(
            "SELECT eid,kind,parent,body FROM entry ORDER BY rev"
        ):
            if kind == "thread":
                entry = self.a.post(body)
            elif kind == "summary":
                entry = self.b.summarize(mapping[parent], self.b.revision(), body)
            else:
                entry = self.a.reply(mapping[parent], body)
            mapping[eid] = entry.id
        self.assertEqual(self.a.revision(), 626)
        self.r.collapse("T1")
        hits = 0
        for i, (_, query, body, _) in enumerate(cases, 1):
            with self.subTest(query=query):
                ids = self.r.search(query).ids
                expected = fixture["combined"](db, query, index=False)
                self.assertEqual(ids, tuple(mapping[x] for x in expected[:10]))
                hits += int(ids[:1] == (mapping[f"R{i}"],))
                self.assertEqual(self.r.read(mapping[f"R{i}"]).body, body)
        self.assertEqual(hits, 27)
        for query in fixture["ABSENT"]:
            self.assertEqual(self.r.search(query).ids, ())

    def test_match_labels_offsets_and_field_boundaries(self):
        t = self.a.post("Term just", "across fields")
        self.assertFalse(self.r.search("just across").items)
        folded = self.b.reply(t.id, "ß" * 300 + " Straße ending")
        exact = self.b.reply(t.id, "STRASSE")
        copied = self.a.summarize(t.id, 3, "STRASSE", [exact.id])
        matching = self.r.search("STRASSE")
        self.assertEqual(matching.ids, (exact.id, folded.id))
        self.assertEqual([m.match for m in matching.items], ["exact", "folded"])
        self.assertIn("Straße", matching.items[1].excerpt)
        self.assertTrue(matching.items[1].truncated)
        self.assertEqual(self.r.search("STRASSE", exact=True).ids, (exact.id,))
        all_types = self.r.search("STRASSE", include_summaries=True)
        self.assertEqual(all_types.ids[0], copied.id)
        self.assertIn("through v3", all_types.text)
        words = self.r.search("fields across")
        self.assertEqual(words.items[0].match, "words")
        for q in ("across field", "Term just"):
            self.assertEqual(self.r.search(q, exact=True).ids, (t.id,))
        self.assertFalse(self.r.search("field across").items)
        self.assertFalse(self.r.search("across + fields").items)
        self.assertFalse(self.r.search("' OR 1=1 --").items)
        with self.assertRaises(Invalid):
            self.r.search("  ")
        with self.assertRaises(NotFound):
            self.r.read("T999")

    def test_nested_private_folds_and_independent_recovery(self):
        thread = self.a.post("Why did the run slow down?").id
        branch = self.b.reply(thread, "Storage stalled").id
        sibling = self.c.reply(thread, "Duplicate evidence").id
        nested = self.a.reply(branch, "Timer scope?").id
        missed = self.c.reply(nested, "Duplicate evidence").id
        cutoff = self.a.revision()
        late = self.a.reply(missed, "No gap with aligned timers").id
        older = self.b.summarize(branch, cutoff - 1, "First", [nested]).id
        best = self.b.summarize(branch, cutoff, "Check stalls.", [branch]).id
        second = self.c.summarize(branch, cutoff, "Check scope.", [missed]).id
        stale = self.b.summarize(branch, cutoff - 1, "Repeated").id
        inner = self.a.summarize(nested, self.a.revision(), "Nested", [late]).id
        self.a.recommend(missed)
        self.r.collapse(nested, inner)
        self.r.collapse(branch)
        folded = self.r.open(branch)
        row = folded.items[0]
        self.assertEqual(folded.ids, (branch,))
        self.assertEqual(row.replies, 3)
        self.assertEqual(row.pointer, missed)
        self.assertEqual([p.id for p in row.previews], [second, best])
        self.assertEqual([p.later for p in row.previews], [1, 1])
        self.assertIn(f"cites {missed}", folded.text)
        self.assertEqual(self.r.history(branch).ids, (second, best, stale, older))
        self.assertEqual(self.r.later(second).ids, (late,))
        self.assertEqual(self.r.later(inner).ids, ())
        self.assertEqual(self.r.search("Duplicate", root=branch).ids, (missed,))
        self.assertEqual(self.r.search("Duplicate").ids, (missed, sibling))
        self.assertEqual(self.r.recommendations(nested).ids, (missed,))
        self.assertEqual(self.r.open(missed).items[0].parent, nested)
        self.assertEqual(self.r.branch(thread).ids, (thread, branch, sibling))
        self.assertEqual(self.b.branch(thread).ids, (thread, branch, sibling, nested, missed, late))
        with self.assertRaises(Invalid):
            self.r.collapse(branch, inner)
        self.assertTrue(self.r.collapse(branch, older))
        self.assertFalse(self.r.collapse(branch, older))
        chosen = self.r.open(branch).items[0].previews
        self.assertEqual([(p.id, p.later) for p in chosen], [(older, 2)])
        self.assertEqual(self.r.later(older).ids, (missed, late))
        self.assertTrue(self.r.expand(branch))
        self.assertFalse(self.r.expand(branch))
        self.assertEqual(self.r.branch(branch).ids, (branch, nested))
        self.r.expand(nested)
        self.assertEqual(self.r.branch(branch, recent=True).ids, (late, missed, nested, branch))
        self.assertEqual(self.r.open(thread).ids, (thread, branch, sibling))

    def test_later_cutoff_versus_publication_and_frozen_list(self):
        root = self.a.post("Investigation").id
        first = self.b.reply(root, "During drafting").id
        summary = self.a.summarize(root, 1, "Draft").id
        second = self.b.reply(first, "After publication").id
        page = self.r.later(summary, limit=1)
        self.assertEqual(page.ids, (first,))
        self.r.collapse(root, summary)
        folded = self.r.open(root)
        third = self.a.reply(second, "After snapshot").id
        end = self.r.next(page)
        self.assertFalse(end.has_next)
        self.assertEqual(end.ids, (second,))
        self.assertEqual(self.r.later(summary).ids, (first, second, third))
        self.assertEqual(folded.items[0].previews[0].later, 2)
        self.assertEqual(self.r.refresh(folded).items[0].previews[0].later, 3)
        with self.assertRaises(Invalid):
            self.r.later(root)

    def test_direct_links_backlinks_and_summary_sources(self):
        roots = [self.a.post(f"Source {i}").id for i in range(15)]
        r = self.b.reply(roots[0], "Synthesis", refs=roots[1:]).id
        sources = self.c.summarize(roots[0], 16, "Two types", [r], refs=[roots[-1]])
        self.assertEqual(self.r.references(sources.id).ids, (roots[-1], r))
        self.assertEqual(self.r.references(r, incoming=True).ids, (sources.id,))
        self.assertEqual(self.r.references(roots[-1], incoming=True).ids, (r, sources.id))
        page = self.r.references(r, limit=3)
        ids = []
        while True:
            ids.extend(page.ids)
            if not page.has_next:
                break
            page = self.r.next(page)
        self.assertEqual(ids, roots[1:])
        self.r.collapse(roots[1])
        self.assertEqual(self.r.open(roots[1]).items[0].previews, ())
        self.assertEqual(self.r.open(roots[1]).items[0].replies, 0)
