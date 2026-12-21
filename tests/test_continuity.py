"""Commit-order catch-up, event-time follows, and interrupted consumers."""

import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from openchalk import BudgetError, Conflict, Forum, Invalid, ResyncRequired


class ContinuityTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "lab.db"
        self.a = self.enterContext(Forum.create(self.path, "A"))
        self.b = self.enterContext(Forum(self.path, "B"))
        self.c = self.enterContext(Forum(self.path, "C"))

    def test_historical_subscriptions_and_direct_replies(self):
        # Reproduce the thirteen publications in the continuity experiment.
        self.a.post("First")  # 1
        self.c.reply("T1", "Direct")  # 2
        self.b.post("Second")  # 3
        self.c.reply("T3", "Before first follow")  # 4
        self.assertTrue(self.a.follow("T3", request_id="watch"))
        self.b.reply("R4", "Followed")  # 5
        self.assertFalse(self.a.follow("T3"))
        self.a.reply("R5", "Mine")  # 6
        self.c.reply("R6", "Direct and followed")  # 7
        self.c.summarize("T3", 7, "Followed summary")  # 8
        self.assertTrue(self.a.unfollow("T3"))
        self.assertFalse(self.a.unfollow("T3"))
        self.assertTrue(self.a.follow("T3", request_id="watch"))  # Old receipt only.
        self.c.reply("T3", "In the gap")  # 9
        self.c.reply("R6", "Direct in gap")  # 10
        self.assertTrue(self.a.follow("T3"))
        self.c.reply("T3", "Following again")  # 11
        self.a.reply("T3", "Also mine")  # 12
        self.c.reply("R2", "Incidental", refs=["T1"])  # 13
        with self.assertRaises(Invalid):
            self.a.follow("R2")

        page = self.a.inbox("worker", limit=2)
        self.assertEqual(page.revision, 13)
        self.assertEqual(page.ids, ("R2", "R5"))
        self.c.reply("T3", "Next batch")
        self.a.unfollow("T3")
        self.c.reply("T3", "Afterwards")
        self.assertEqual(self.a.ack(page), 5)
        middle = self.a.inbox("worker", limit=2)
        self.assertEqual(middle.ids, ("R7", "S8"))
        self.assertEqual(self.a.ack(middle), 8)
        end = self.a.inbox("worker", limit=2)
        self.assertEqual(end.ids, ("R10", "R11"))
        self.assertFalse(end.has_next)
        self.assertEqual(self.a.ack(end), 13)
        following = self.a.inbox("worker")
        self.assertEqual(following.ids, ("R14",))
        self.assertEqual(self.a.ack(following), 15)
        self.b.post("Irrelevant")
        empty = self.a.inbox("worker")
        self.assertEqual(empty.ids, ())
        self.assertEqual(self.a.ack(empty), 16)
        self.assertEqual(self.a.changes("worker", limit=1).ids, ("T1",))
        self.assertEqual(
            self.a.inbox("observer").ids, ("R2", "R5", "R7", "S8", "R10", "R11", "R14")
        )
        self.assertNotIn("S8", self.b.inbox().ids)  # Summary of one's thread is not a direct reply.

    def test_bounded_stream_under_interleaved_appends_and_restarts(self):
        for i in range(48):
            self.b.post(f"v{i + 1}")
        seen = []
        for i in range(12):
            with Forum(self.path, "A") as restarted:
                page = restarted.changes(limit=4)
                self.assertEqual(page.revision, 48)
                self.assertEqual(page.has_next, i != 11)
                seen.extend(item.revision for item in page.items)
                if i != 11:
                    for _ in range(3):
                        self.b.post("Arrived while reading")
                self.assertEqual(restarted.ack(page), 4 * (i + 1))
        self.assertEqual(seen, list(range(1, 49)))
        next_batch = self.a.changes(limit=100, budget=20000)
        self.assertEqual([item.revision for item in next_batch.items], list(range(49, 82)))
        self.assertEqual(self.a.ack(next_batch), 81)

    def test_navigation_never_acknowledges_and_out_of_order_is_rejected(self):
        for title in ("First", "Second", "Third"):
            self.b.post(title)
        first = self.a.changes(limit=1)
        second = self.a.next(first)
        self.assertEqual(second.ids, ("T2",))
        self.a.home()
        self.a.collapse("T1")
        self.a.open("T1")
        self.assertEqual(self.a.changes(limit=1).ids, first.ids)
        with self.assertRaises(Conflict):
            self.a.ack(second)
        self.assertEqual(self.a.ack(first, request_id="receipt"), 1)
        self.assertEqual(self.a.ack(first, request_id="receipt"), 1)
        with self.assertRaises(Conflict):
            self.a.ack(first)
        self.assertEqual(self.a.ack(second.ack_token), 2)
        self.assertEqual(self.a.changes().ids, ("T3",))
        self.assertEqual(self.a.dismiss("changes"), 3)
        self.assertFalse(self.a.changes().items)
        self.assertEqual(self.a.changes("observer").ids, ("T1", "T2", "T3"))
        with self.assertRaises(Invalid):
            self.a.dismiss("other")

    def test_consumer_receipts_are_bound_to_identity_and_generation(self):
        self.b.post("A")
        first = self.a.changes()
        with self.assertRaises(ResyncRequired):
            self.b.ack(first.ack_token)
        with self.assertRaises(ResyncRequired):
            self.a.ack(first.ack_token + "x")
        with Forum.create(self.path.with_name("other.db"), "A") as other:
            other.post("A")
            other.changes()
            with self.assertRaises(ResyncRequired):
                other.ack(first.ack_token)
        self.a.dismiss("changes")
        with self.assertRaises(Conflict):
            self.a.ack(first)
        idle = self.a.changes()
        self.assertEqual(idle.ids, ())
        self.a.ack(idle)
        fresh = self.a.changes()
        with self.assertRaises(Conflict):
            self.a.ack(idle)  # Same revisions, different batch.
        self.assertEqual(self.a.ack(fresh), 1)

    def test_competing_page_sizes_cannot_skip_a_partial_checkpoint(self):
        for title in ("First", "Second", "Third", "Fourth"):
            self.b.post(title)
        with Forum(self.path, "A") as competing:
            long_page = competing.changes(limit=3)
            long_next = competing.next(long_page)
            short_page = self.a.changes(limit=1)
            self.assertEqual(self.a.ack(short_page), 1)
            for stale in (long_page, long_next):
                with self.assertRaises(Conflict):
                    competing.ack(stale)
            remaining = competing.changes()
            self.assertEqual(remaining.ids, ("T2", "T3", "T4"))
            self.assertEqual(competing.ack(remaining), 4)

    def test_budget_shortened_batch_advances_only_delivered_rows(self):
        for _ in range(30):
            self.b.post("Evidence " * 40)
        with self.assertRaises(BudgetError):
            self.a.changes(limit=30, budget=1)
        first = self.a.changes(limit=30, budget=160)
        self.assertTrue(first.has_next)
        self.assertLess(len(first.text.encode()), 161)
        self.assertTrue(0 < len(first.items) < 30)
        end = self.a.ack(first)
        self.assertEqual(end, first.items[-1].revision)
        self.assertEqual(self.a.changes().items[0].revision, end + 1)

    def test_checkpoint_past_retained_history_requires_resynchronization(self):
        self.b.post("Available")
        self.a.changes()
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("UPDATE checkpoints SET high=2")
        with self.assertRaises(ResyncRequired):
            self.a.changes()

    def test_empty_initial_poll_does_not_hide_future_work(self):
        self.assertFalse(self.a.inbox().items)
        root = self.a.post("Question")
        direct = self.b.reply(root.id, "Answer")
        self.assertEqual(self.a.inbox().ids, (direct.id,))

    def test_atomic_local_effect_and_real_process_exit(self):
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("CREATE TABLE results(entry TEXT)")
        self.b.post("Data")
        script = """
import os, sys
from openchalk import Forum
f = Forum(sys.argv[1], "A")
page = f.changes()
def interrupted(db):
    db.execute("INSERT INTO results VALUES (?)", (page.ids[0],))
    os._exit(7)
f.ack(page, effect=interrupted)
"""
        child = subprocess.run(
            [sys.executable, "-c", script, str(self.path)], timeout=30, check=False
        )
        self.assertEqual(child.returncode, 7)
        self.b.post("Later")
        with Forum(self.path, "A") as restarted:
            page = restarted.changes()
            self.assertEqual(page.ids, ("T1",))
            self.assertEqual(page.revision, 1)

            def save(db):
                db.execute("INSERT INTO results VALUES (?)", (page.ids[0],))

            def failed(db):
                save(db)
                raise RuntimeError("Could not save result")

            with self.assertRaises(RuntimeError):
                restarted.ack(page, effect=failed)
            self.assertEqual(restarted.changes().ids, ("T1",))
            self.assertEqual(restarted.ack(page, effect=save), 1)
            self.assertEqual(restarted.changes().ids, ("T2",))
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT * FROM results").fetchall(), [("T1",)])
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone(), ("ok",))
