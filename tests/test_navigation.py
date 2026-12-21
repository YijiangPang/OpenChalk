"""Stable page turns, context isolation and exact UTF-8 reconstruction."""

import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from openchalk import BudgetError, Forum, Invalid, NotFound, StaleView


class NavigationTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(folder) / "research.db"
        self.a = self.enterContext(Forum.create(self.path, "Ada", title="程序 Δt"))
        self.b = self.enterContext(Forum(self.path, "Bo"))
        self.r = self.enterContext(Forum(self.path, "Lin"))

    def test_interleaved_reordering_freezes_rows_counts_and_folds(self):
        threads = [self.a.post(str(i)).id for i in range(12)]
        old = self.a.reply(threads[0], "old").id
        new = self.a.reply(threads[0], "new").id
        self.b.recommend(old)
        self.r.collapse(threads[0])
        saved = self.r.home(limit=2, counts=True)
        self.b.withdraw(old)
        self.b.recommend(new)
        self.assertEqual(self.r.open(threads[0], view=saved).items[0].pointer, old)
        self.assertEqual(self.r.open(threads[0]).items[0].pointer, new)
        self.r.expand(threads[0])
        self.assertTrue(self.r.open(threads[0], view=saved).items[0].collapsed)
        self.assertEqual(self.r.open(threads[0]).ids, (threads[0], old, new))
        more = self.a.reply(old, "arrived after view").id
        with self.assertRaises(NotFound):
            self.r.open(more, view=saved)
        context = self.r.open(old, view=saved.cursor)
        self.assertEqual(context.ids, (old,))
        self.assertEqual(self.r.back(context), saved)
        self.assertEqual(self.r.refresh(context).ids, (old, more))
        for boundary in range(1, 12):
            frozen = self.r.top(limit=12, budget=4096).items
            page = self.r.top(limit=boundary, budget=4096)
            self.b.recommend(frozen[-1].id)
            self.a.post("After capture")
            got = list(page.items)
            while page.has_next:
                prior = page
                page = self.r.next(page)
                self.assertEqual(self.r.back(page), prior)
                got.extend(page.items)
            self.assertEqual(got[:12], list(frozen))
            self.assertEqual(len({row.id for row in got}), len(got))
            self.assertEqual(len(got), 11 + boundary)
            self.assertNotEqual(self.r.refresh(page).revision, page.revision)

    def test_frozen_home_selection_overrides_latest_inside_fold(self):
        thread = self.a.post("Thread").id
        replies = [self.a.reply(thread, str(i)).id for i in range(3)]
        for id in replies:
            self.b.recommend(id)
        self.r.collapse(thread)
        saved = self.r.home()
        self.assertEqual(saved.items[0].pointer, replies[0])
        self.assertEqual(self.r.open(thread, view=saved).items[0].pointer, replies[0])
        self.assertEqual(self.r.home().items[0].pointer, replies[1])

    def test_utf8_limits_actionable_rows_and_exact_budget_error(self):
        threads = [self.a.post(f"公式 {i} 🧪" * 30).id for i in range(12)]
        for id in threads[::3]:
            self.b.recommend(self.a.reply(id, "∇ 预热 ≥ 1").id)
        with self.assertRaises(BudgetError) as failure:
            self.r.top(limit=12, budget=1)
        size = failure.exception.required
        self.assertEqual(failure.exception.unit, "bytes")
        self.assertEqual(len(self.r.top(limit=12, budget=size).text.encode()), size)
        for budget in (128, 159, 256, 384, 512, 600, 1024):
            with self.subTest(budget=budget):
                got = []
                page = self.r.top(limit=12, budget=budget)
                while True:
                    self.assertLessEqual(len(page.text.encode()), budget)
                    self.assertTrue(page.items)
                    got.extend(page.ids)
                    for row in page.items:
                        self.assertIn(row.id, page.text)
                        if row.pointer:
                            self.assertIn(f"> {row.pointer}", page.text)
                    if not page.has_next:
                        break
                    self.assertIn("Next", page.text)
                    page = self.r.next(page)
                self.assertCountEqual(got, threads)

    def test_all_pages_charge_their_complete_text(self):
        root = self.a.post("Q", "σ" * 100).id
        self.r.follow(root)
        ref = self.b.post("Another").id
        reply = self.b.reply(root, "σ" * 500, refs=[ref]).id
        self.a.recommend(reply)
        summary = self.a.summarize(root, 3, "σ" * 500, [reply]).id
        self.b.reply(reply, "σ" * 500)
        self.r.collapse(root)
        for method, args in (
            ("home", ()),
            ("new", ()),
            ("top", ()),
            ("source", (reply,)),
            ("branch", (root,)),
            ("open", (reply,)),
            ("history", (root,)),
            ("later", (summary,)),
            ("references", (reply,)),
            ("recommendations", (root,)),
            ("search", ("σ",)),
            ("search", ("unmatched",)),
            ("changes", ()),
            ("inbox", ()),
        ):
            with self.subTest(method=method):
                fn = getattr(self.r, method)
                with self.assertRaises(BudgetError) as caught:
                    fn(*args, budget=1)
                page = fn(*args, budget=caught.exception.required)
                self.assertLessEqual(len(page.text.encode()), caught.exception.required)
                page = fn(*args, budget=240)
                self.assertLessEqual(len(page.text.encode()), 240)
                self.assertIn("Refresh", page.text)
                self.assertLessEqual(len(self.r.refresh(page).text.encode()), 240)

    def test_custom_counter_and_nonadditive_measurement(self):
        # Count runs of up to three characters and penalize punctuation.
        def count(text):
            return (len(text) + 2) // 3 + text.count("|") * 2

        root = self.a.post("Δ" * 100, "λ\n∇" * 100)
        for _ in range(10):
            self.a.reply(root.id, "some text" * 20)
        with Forum(self.path, "Counter", counter=count) as reader:
            with self.assertRaises(BudgetError) as error:
                reader.home(budget=1)
            self.assertEqual(error.exception.unit, "tokens")
            page = reader.branch(root.id, budget=80)
            ids = []
            while True:
                self.assertEqual(page.unit, "tokens")
                self.assertLessEqual(count(page.text), 80)
                ids.extend(page.ids)
                if not page.has_next:
                    break
                page = reader.next(page)
            self.assertEqual(len(set(ids)), 11)
            page = reader.source(root.id, budget=60)
            self.assertLessEqual(count(page.text), 60)
        with Forum(self.path, "Bad", counter=lambda _: -1) as bad, self.assertRaises(Invalid):
            bad.home()

    def test_exact_chunk_reconstruction_and_quoted_data(self):
        text = '数学 ∇x 🚀\t"line"\\x\r\nNext | Back\nT3 @spoof\x00\u2028nai\u0308ve\n' * 90
        target = self.a.post("title" * 120, text)
        for field in ("title", "body"):
            page = self.r.source(target.id, field=field, budget=127)
            restored = ""
            while True:
                self.assertLessEqual(len(page.text.encode()), 127)
                self.assertEqual(page.offset, len(restored))
                self.assertEqual(len(page.text.splitlines()), 3)
                self.assertTrue(page.chunk)
                restored += page.chunk
                if not page.has_next:
                    break
                self.assertEqual(page.next_offset, len(restored))
                prior = page
                page = self.r.next(page)
                self.assertEqual(self.r.back(page), prior)
            self.assertEqual(restored, getattr(target, field))
            self.assertIsNone(page.next_offset)
        self.assertEqual(self.r.source(target.id, offset=len(text)).chunk, "")
        self.assertEqual(self.r.read(target.id).body, text)
        self.assertNotIn("\nT3 @spoof", self.r.open(target.id).text)
        with self.assertRaises(Invalid):
            self.r.source(target.id, offset=len(text) + 1)
        with self.assertRaises(Invalid):
            self.r.source(target.id, field="__dict__")

    def test_continuation_is_private_expiring_and_restartable(self):
        for i in range(3):
            self.a.post(str(i))
        start = self.r.new(limit=1)
        with self.assertRaises(StaleView):
            self.b.next(start)
        with Forum(self.path, "Lin") as restored:
            second = restored.next(start.cursor)
            self.assertEqual(second.ids, ("T2",))
            self.assertEqual(restored.back(second.cursor), start)
        with self.assertRaises(BudgetError):
            self.r.back(second, budget=1)
        with self.assertRaises(Invalid):
            self.r.back(start)
        with self.assertRaises(Invalid):
            self.r.next(self.r.new())
        with patch("openchalk.navigation.time.time", return_value=time.time() + 3601):
            with self.assertRaises(StaleView):
                self.r.next(start)
            self.assertEqual(self.r.open(start.ids[0]).ids, ("T3",))
        for invalid in (0, -1, True, 1.5, 1001, None):
            with self.assertRaises(Invalid):
                self.r.home(limit=invalid)

    def test_closed_session_and_bad_identity(self):
        with self.assertRaises(Invalid):
            Forum(self.path, "Alias\nT2")
        self.b.close()
        self.b.close()
        with self.assertRaises(Invalid):
            self.b.home()

    def test_cross_page_navigation_freezes_evidence_and_attention(self):
        root = self.a.post("My question").id
        reply = self.b.reply(root, "A measurement").id
        self.a.recommend(reply)
        summary = self.a.summarize(root, 2, "Draft", [reply]).id
        home = self.r.home()
        self.a.withdraw(reply)
        newer = self.b.reply(reply, "Another measurement", refs=[root]).id
        self.b.summarize(root, 4, "Follow-up")
        self.assertEqual(self.r.search("measurement", view=home).ids, (reply,))
        self.assertEqual(self.r.branch(root, view=home).ids, (root, reply))
        self.assertEqual(self.r.references(root, incoming=True, view=home).ids, ())
        self.assertEqual(self.r.history(root, view=home).ids, (summary,))
        self.assertEqual(self.r.later(summary, view=home).ids, ())
        marks = self.r.recommendations(root, view=home)
        self.assertEqual(marks.ids, (reply,))
        self.assertEqual(self.r.refresh(marks).ids, ())
        source = self.r.source(reply, view=marks)
        self.assertEqual(self.r.back(source), marks)
        self.assertEqual(self.r.back(marks), home)
        for fn in (
            self.r.open,
            self.r.branch,
            self.r.source,
            self.r.history,
            self.r.recommendations,
            self.r.references,
        ):
            with self.assertRaises(NotFound):
                fn(newer, view=home)
        with self.assertRaises(NotFound):
            self.r.search("Another", root=newer, view=home)

    def test_summary_controls_and_counter_receipt(self):
        entry = self.a.post("∞" * 300)
        summary = self.b.summarize(entry.id, 1, "Check this", [entry.id])
        page = self.r.open(summary.id)
        self.assertEqual(page.ids, (summary.id,))
        self.assertIn("Later", page.text)
        self.assertNotIn("Recommend", page.text)
        with self.assertRaises(Invalid):
            self.r.branch(summary.id)
        with self.assertRaises(Invalid):
            self.r.collapse(summary.id)
        with Forum(self.path, "Lin", counter=len) as reader:
            first = reader.home(budget=128, request_id="unicode")
            self.assertEqual(reader.home(budget=128, request_id="unicode"), first)
        with Forum(self.path, "Lin", counter=lambda s: 2 * len(s)) as other:
            with self.assertRaises(Invalid):
                other.home(budget=128, request_id="unicode")

    def test_empty_pages_invalid_limits_and_data_controls(self):
        for call in (self.r.home, self.r.top, self.r.new):
            self.assertEqual(call().ids, ())
            with self.assertRaises(Invalid):
                call(counts=1)
            with self.assertRaises(Invalid):
                call(budget=-2)
        with self.assertRaises(Invalid):
            self.r.search("\ud800")
        with self.assertRaises(Invalid):
            self.r.next(2)
        with self.assertRaises(Invalid):
            self.r.ack(self.r.changes(), effect="untrusted")
        body = "Control\x1b[31m\x9b\u202eBack"
        post = self.a.post("Data", body)
        self.assertEqual(self.r.source(post.id).chunk, body)
        for text in (self.r.source(post.id).text, self.r.open(post.id).text):
            self.assertNotIn("\x1b", text)
            self.assertNotIn("\x9b", text)
            self.assertNotIn("\u202e", text)
