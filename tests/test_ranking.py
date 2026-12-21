"""The priority and exposure contracts are independently observable."""

import concurrent.futures
import tempfile
import unittest
from pathlib import Path

from openchalk import BudgetError, Conflict, Forum, Invalid, NotFound


class RankingTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "rank.db"
        self.a = self.enterContext(Forum.create(self.path, "A"))
        self.b, self.c, self.d, self.reader = [
            self.enterContext(Forum(self.path, who)) for who in ("B", "C", "D", "Reader")
        ]

    def test_breadth_duplicate_marks_and_surviving_order(self):
        one = self.a.post("First").id
        two = self.a.post("Second").id
        many = [self.a.reply(one, f"reply {i}").id for i in range(12)]
        self.assertEqual(self.reader.top().ids, (two, one))
        for target in [one, *many, two]:
            self.assertTrue(self.b.recommend(target))
        for _ in range(50):
            self.d.reply(one, "more activity")
        self.assertFalse(self.b.recommend(many[-1]))
        self.assertEqual(self.reader.top().ids, (two, one))
        self.c.recommend(many[0])
        page = self.reader.top()
        self.assertEqual(page.ids, (one, two))
        self.assertEqual([r.breadth for r in page.items], [2, 1])
        self.assertEqual(page.items[0].pointer, many[0])
        self.assertEqual(page.items[0].alternatives, 11)
        self.assertIn("(+11)", page.text)
        self.assertNotIn("2 agents", page.text)
        self.assertIn("2 agents", self.reader.top(counts=True).text)
        self.assertEqual(self.reader.new().ids, (two, one))
        marks = self.reader.recommendations(one, limit=20)
        self.assertEqual(marks.ids, (many[0], *reversed(many[1:]), one))
        self.assertEqual(marks.items[0].marks, 2)
        self.assertTrue(self.c.withdraw(many[0]))
        self.assertFalse(self.c.withdraw(many[0]))
        self.assertEqual(self.reader.top().ids, (two, one))
        for target in many:
            self.b.withdraw(target)
        self.assertEqual(self.reader.top().items[-1].breadth, 1)
        self.b.withdraw(one)
        self.assertEqual(self.reader.top().items[-1].breadth, 0)
        self.assertEqual(self.reader.recommendations(two).ids, (two,))

    def test_replay_after_withdrawal_and_invalid_targets(self):
        target = self.a.post("Question").id
        summary = self.a.summarize(target, 1, "Account").id
        with self.assertRaises(Invalid):
            self.a.recommend(target)
        with self.assertRaises(Invalid):
            self.b.recommend(summary)
        with self.assertRaises(NotFound):
            self.b.recommend("R999")
        self.assertTrue(self.b.recommend(target, request_id="choice"))
        self.b.withdraw(target)
        self.assertTrue(self.b.recommend(target, request_id="choice"))
        self.assertFalse(self.reader.recommendations(target).items)
        with self.assertRaises(Conflict):
            self.b.withdraw(target, request_id="choice")
        self.assertEqual(self.reader.revision(), 2)

    def _leader(self):
        leader = self.a.post("Long-lived priority").id
        for voter in (self.b, self.c, self.d):
            voter.recommend(leader)
        return leader

    def test_no_prefetch_credit_first_eligible_visit_bound_and_receipts(self):
        lead = self._leader()
        waiting = [self.a.post(f"Candidate {i}").id for i in range(12)]
        self.assertEqual(self.reader.top(limit=2).ids, (lead, waiting[-1]))
        self.reader.new()
        self.reader.open(waiting[0])
        with self.assertRaises(BudgetError):
            self.reader.home(budget=2)
        self.assertEqual(self.reader.home(limit=1).ids, (lead,))
        first = self.reader.home(limit=2, request_id="first")
        self.assertEqual(first.ids, (lead, waiting[0]))
        for i, expected in enumerate(waiting[1:]):
            self.a.post(f"New arrival {i}")
            self.assertEqual(self.reader.home(limit=2, request_id="first"), first)
            self.assertEqual(self.reader.home(limit=2).ids, (lead, expected))
        with self.assertRaises(Conflict):
            self.reader.home(limit=3, request_id="first")

    def test_skip_ineligible_and_consume_only_returned_pointers(self):
        lead = self._leader()
        side = self.a.post("Side").id
        self.reader.home()
        first = self.a.reply(side, "old").id
        second = self.a.reply(side, "new").id
        self.b.recommend(first)
        self.b.recommend(second)
        later = self.a.post("New thread").id
        # B initiated both marks. A wrote all the threads and replies.
        self.assertEqual(self.b.home(limit=2).ids, (lead, later))
        self.a.home()
        page = self.reader.home(limit=1)
        self.assertEqual(page.ids, (lead,))
        self.assertEqual(self.reader.next(page).items[0].pointer, first)
        self.assertEqual(self.reader.home(limit=2).items[1].pointer, second)
        self.b.withdraw(first)
        self.b.recommend(first)
        newest = self.a.post("Third").id
        self.assertEqual(self.reader.home(limit=2).ids, (lead, newest))
        self.assertEqual(self.reader.top().items[1].pointer, first)

    def test_unserved_cancellation_requeue_and_saved_pointer(self):
        lead = self._leader()
        side = self.a.post("Side").id
        self.reader.home()
        old = self.a.reply(side, "counterexample").id
        self.b.recommend(old)
        saved = self.reader.home(limit=1)
        self.b.withdraw(old)
        self.assertIsNone(self.reader.top().items[1].pointer)
        older = self.a.post("Ahead of reactivation").id
        self.c.recommend(old)
        self.assertEqual(self.reader.next(saved).items[0].pointer, old)
        self.assertEqual(self.reader.home(limit=2).ids, (lead, older))
        newcomer = self.a.post("Behind reactivation").id
        self.assertEqual(self.reader.home(limit=2).ids, (lead, side))
        self.assertEqual(self.reader.home(limit=2).ids, (lead, newcomer))

    def test_pending_reply_survives_partial_withdrawal(self):
        lead = self._leader()
        side = self.a.post("Side").id
        self.reader.home()
        old = self.a.reply(side, "earliest").id
        self.b.recommend(old)
        self.c.recommend(old)
        later = self.a.post("Behind original activation").id
        self.b.withdraw(old)
        self.assertEqual(self.reader.home(limit=2).ids, (lead, side))
        self.assertEqual(self.reader.home(limit=2).ids, (lead, later))

    def test_serialized_first_displays_on_concurrent_connections(self):
        lead = self._leader()
        pending = {self.a.post(str(i)).id for i in range(8)}

        def visit(i):
            with Forum(self.path, f"worker{i}") as client:
                result = client.home(limit=2)
                self.assertEqual(result.ids[0], lead)
                return result.ids[1]

        with concurrent.futures.ThreadPoolExecutor(8) as pool:
            self.assertEqual(set(pool.map(visit, range(8))), pending)

    def test_one_row_serves_a_root_and_one_pending_reply(self):
        lead = self._leader()
        first = self.a.reply(lead, "A").id
        second = self.a.reply(lead, "B").id
        last = self.a.reply(lead, "C").id
        for reply in (first, second, last):
            self.b.recommend(reply)
        self.assertEqual(self.reader.top().items[0].pointer, last)
        for expected in (first, second, last, last):
            row = self.reader.home(limit=1).items[0]
            self.assertEqual((row.pointer, row.breadth), (expected, 3))
