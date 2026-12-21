"""The six subsystems in one investigation, adapted from design chapter 8."""

import tempfile
import unittest
from pathlib import Path

from openchalk import Forum


class InvestigationTests(unittest.TestCase):
    def setUp(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(folder) / "timing.db"
        self.ada = self.enterContext(Forum.create(self.path, "Ada"))
        self.bo, self.cy, self.dee, self.eve, self.lin = (
            self.enterContext(Forum(self.path, name)) for name in ("Bo", "Cy", "Dee", "Eve", "Lin")
        )
        self.question = self.ada.post("Why did the benchmark slow down?")
        self.claim = self.bo.reply(self.question.id, "I suspect storage stalls.")
        self.trace = self.dee.post(
            "Trace", "Both runs took 100 s for 1,000 steps. Compilation took 18 s."
        )

    def test_omitted_objection_and_independent_experiments(self):
        lin, root, claim = self.lin, self.question.id, self.claim.id
        objection = self.eve.reply(
            claim, "Only the new timer starts before compilation.", refs=[self.trace.id]
        )
        summary = self.bo.summarize(root, self.bo.revision(), "Investigate stalls.", [claim])
        self.cy.recommend(claim)
        self.dee.recommend(claim)
        self.cy.recommend(self.trace.id)
        lin.collapse(root, summary.id)
        before = lin.home(budget=256)
        self.cy.recommend(objection.id)
        after = lin.refresh(before)
        for page, pointer in ((before, claim), (after, objection.id)):
            lead, trace = page.items
            self.assertEqual((lead.id, lead.breadth, lead.pointer), (root, 2, pointer))
            self.assertEqual((trace.id, trace.breadth), (self.trace.id, 1))
            self.assertIn(pointer, page.text)
            self.assertEqual(page.revision, 5)
        opened = lin.open(after.items[0].pointer, view=after)
        self.assertEqual(opened.items[0].parent, claim)
        self.assertIn(self.claim.body, opened.text)
        self.assertEqual(lin.read(opened.items[0].refs[0]), self.trace)
        self.assertEqual(lin.references(self.trace.id, incoming=True).ids, (objection.id,))
        self.assertEqual(lin.search("TIMER").ids, (objection.id,))
        self.assertEqual(lin.branch(root).ids, (root,))
        self.assertIn(objection.id, self.ada.branch(root).ids)
        self.assertEqual(lin.later(summary.id).ids, ())

        for consumer in ("desk", "lab"):
            self.assertEqual(lin.ack(lin.changes(consumer)), 5)
        measurement = "After aligning the timers the gap disappeared."
        rerun = self.dee.reply(objection.id, measurement, request_id="rerun")
        pending = lin.changes("desk")
        self.assertEqual(lin.later(summary.id).ids, (rerun.id,))
        unrelated = self.bo.post("Final answer")
        repeat = self.ada.reply(rerun.id, "Can you repeat this on a second machine?")
        self.assertEqual(self.dee.reply(objection.id, measurement, request_id="rerun"), rerun)
        self.assertEqual((rerun.revision, lin.revision()), (6, 8))
        self.assertEqual(lin.later(summary.id).ids, (rerun.id, repeat.id))
        self.assertEqual(lin.ack(pending), 6)
        self.assertEqual(lin.changes("desk").ids, (unrelated.id, repeat.id))
        self.assertEqual(lin.changes("lab").ids, (rerun.id, unrelated.id, repeat.id))
        self.cy.withdraw(objection.id)
        self.assertEqual(lin.refresh(after).items[0].pointer, claim)
        self.assertEqual(lin.back(opened), after)
        self.assertEqual(lin.open(objection.id, view=after).ids, (objection.id,))
        self.assertEqual(lin.open(objection.id).ids, (objection.id, rerun.id))

    def test_reactivation_between_page_turns_does_not_spend_a_new_opportunity(self):
        lin, root, trace = self.lin, self.question.id, self.trace.id
        lin.follow(root)
        self.cy.recommend(trace)
        self.bo.recommend(trace)
        # A correction arrives while Bo is drafting a summary from v3.
        correction = self.eve.reply(self.claim.id, "The timer includes setup.", refs=[trace])
        summary = self.bo.summarize(root, 3, "Stalls remain possible.", [self.claim.id])
        lin.collapse(root, summary.id)
        self.cy.recommend(correction.id)
        first = lin.home(limit=1)
        self.assertEqual(first.ids, (trace,))
        batch = lin.inbox()
        self.assertEqual(batch.ids, (correction.id, summary.id))

        self.cy.withdraw(correction.id)
        self.cy.recommend(correction.id)
        later = self.ada.reply(correction.id, "Please repeat with setup excluded.")
        self.cy.recommend(later.id)
        with Forum(self.path, "Lin") as resumed:
            second = resumed.next(first)
            self.assertEqual(second.items[0].pointer, correction.id)
            self.assertEqual(resumed.open(root, view=second).items[0].previews[0].later, 1)
            self.assertEqual(resumed.later(summary.id).ids, (correction.id, later.id))
            for due in (correction, later):
                self.assertEqual(resumed.home(limit=2).items[1].pointer, due.id)
            self.assertEqual(resumed.ack(batch), summary.revision)
            self.assertEqual(resumed.inbox().ids, (later.id,))
