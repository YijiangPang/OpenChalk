"""Persistence, thread structure, scope, and multi-process write regressions."""

import sqlite3
import subprocess
import sys
import tempfile
import unittest
from collections import Counter
from contextlib import ExitStack, closing
from pathlib import Path

from openchalk import Conflict, Forum, Invalid, NotFound


class StorageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / "lab #1 ?.db"
        self.a = self.enterContext(Forum.create(self.path, "Ada", title="Measure Δt"))
        self.b = self.enterContext(Forum(self.path, "Bo"))

    def test_create_connect_reopen_and_no_accidental_overwrite(self):
        self.assertEqual(self.b.title, "Measure Δt")
        self.assertEqual(self.a.forum_id, self.b.forum_id)
        self.assertEqual(self.a.revision(), 0)
        original = self.a.post("Question", "nai\u0308ve\n∇x→0\n\n")
        with self.assertRaises(Conflict):
            Forum.create(self.path, "Cy")
        with Forum(self.path, "Cy") as c:
            self.assertEqual(c.read(original.id), original)
            self.assertEqual(c.forum_id, self.a.forum_id)
        other = self.path.with_name("missing")
        with self.assertRaises(NotFound):
            Forum(other, "Bo")
        self.assertFalse(other.exists())
        other.write_bytes(b"not a database" * 100)
        with self.assertRaises(Invalid):
            Forum(other, "Bo")
        with self.assertRaises(Conflict):
            Forum.create(other, "Bo")
        self.assertEqual(other.read_bytes(), b"not a database" * 100)

    def test_references_do_not_change_ancestry(self):
        proposal = self.a.post("Proposal")
        thread = self.b.post("Evidence")
        claim = self.a.reply(proposal.id, "Text mentioning T2 is unlinked.")
        self.assertEqual(claim.refs, ())
        reply = self.b.reply(claim.id, "Challenge", refs=[thread.id, proposal.id, thread.id])
        self.assertEqual((reply.thread, reply.parent), (proposal.id, claim.id))
        self.assertEqual(reply.refs, (thread.id, proposal.id))
        self.assertEqual(self.a.read(reply.id), reply)
        with self.assertRaises(NotFound):
            self.b.reply(claim.id, "Bad link", refs=[thread.id, "T999"], request_id="attempt")
        with self.assertRaises(NotFound):
            self.b.reply("R999", "Bad parent")
        self.assertEqual(self.a.revision(), reply.revision)
        correction = self.b.reply(claim.id, "Fixed", refs=[thread.id], request_id="attempt")
        self.assertEqual(correction.revision, reply.revision + 1)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM links").fetchone()[0], 3)
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_idempotency_scope_and_conflicts(self):
        root = self.a.post("Original", request_id="1")
        other = self.b.post("Independent", request_id="1")
        reply = self.a.reply(root.id, "Measured", refs=[other.id], request_id="2")
        self.assertNotEqual(root, other)
        with Forum(self.path, "Ada") as restarted:
            for _ in range(100):
                self.assertEqual(
                    restarted.reply(root.id, "Measured", refs=[other.id], request_id="2"), reply
                )
            for invalid in (
                lambda: restarted.post("Changed", request_id="1"),
                lambda: restarted.reply(root.id, "Changed", refs=[other.id], request_id="2"),
                lambda: restarted.reply(root.id, "Measured", request_id="2"),
                lambda: restarted.reply(other.id, "Measured", refs=[other.id], request_id="2"),
                lambda: restarted.follow(root.id, request_id="1"),
            ):
                with self.assertRaises(Conflict):
                    invalid()
            self.assertEqual(restarted.revision(), 3)

    def test_malformed_publications(self):
        root = self.a.post("Study")
        for invalid in (
            lambda: self.a.post("  "),
            lambda: self.a.post("Title", "\ud800"),
            lambda: self.a.post("\udfff", "Text"),
            lambda: self.a.post("Title", request_id=""),
            lambda: self.a.post("Title", request_id=42),
            lambda: self.a.reply(root.id, "\t"),
            lambda: self.a.reply(root.id, None),
            lambda: self.a.reply(root.id, "Bad refs", refs="T1"),
            lambda: self.a.reply(root.id, "Bad refs", refs=[{"id": root.id}]),
            lambda: self.a.reply(root.id, "Missing link", refs=[None]),
            lambda: self.a.summarize(root.id, True, "Invalid revision"),
            lambda: self.a.summarize(root.id, 1.0, "Invalid revision"),
            lambda: self.a.summarize(root.id, 1, ""),
        ):
            with self.assertRaises(Invalid):
                invalid()
        self.assertEqual(self.a.revision(), 1)

    def test_cutoff_scope_and_versions(self):
        root = self.a.post("T")
        branch = self.b.reply(root.id, "A")
        sibling = self.b.reply(root.id, "B")
        child = self.a.reply(branch.id, "C")
        other = self.a.post("Context")
        cutoff = self.a.revision()
        late = self.b.reply(child.id, "Already late")
        summary = self.a.summarize(
            branch.id, cutoff, "Notes", [branch.id, child.id, child.id], refs=[other.id]
        )
        self.assertEqual(summary.sources, (branch.id, child.id))
        self.assertEqual(summary.refs, (other.id,))
        self.assertEqual(summary.root, branch.id)
        self.assertEqual(summary.thread, root.id)
        self.assertEqual(summary.through, cutoff)
        self.assertIsNone(summary.parent)
        self.assertGreater(summary.revision, late.revision)
        for through, source in (
            (summary.revision + 1, child.id),
            (1, branch.id),
            (cutoff, root.id),
            (cutoff, sibling.id),
            (cutoff, other.id),
            (cutoff, late.id),
            (summary.revision, summary.id),
            (cutoff, "R999"),
        ):
            with self.subTest(through=through, source=source), self.assertRaises(Invalid):
                self.a.summarize(branch.id, through, "Bad", [source])
        with self.assertRaises(Invalid):
            self.a.reply(summary.id, "Illegal parent")
        with self.assertRaises(Invalid):
            self.a.summarize(summary.id, summary.revision, "Illegal root")
        self.assertEqual(self.a.revision(), summary.revision)

    def test_deep_chain_does_not_require_python_recursion(self):
        root = self.a.post("T")
        parent = root.id
        for _ in range(2048):
            parent = self.a.reply(parent, "next").id
        version = self.b.summarize(root.id, 2049, "Long chain", [parent])
        self.assertEqual(version.sources, (parent,))
        self.assertEqual(version.revision, 2050)

    def test_database_enforces_parent_edges_and_append_only_records(self):
        self.a.post("T")
        self.a.post("U")
        self.b.reply("T1", "Original", refs=["T2"])
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("PRAGMA foreign_keys=ON")
            for parent in ("R4", "R5", "T2"):
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(
                        """INSERT INTO entries(revision,id,author,kind,thread,parent,body,action)
                           VALUES(4,'R4','Ada','reply','T1',?,'x',4)""",
                        (parent,),
                    )
            for sql in (
                "UPDATE entries SET body='altered'",
                "DELETE FROM entries",
                "UPDATE links SET dest='T1'",
                "DELETE FROM links",
            ):
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute(sql)
        self.assertEqual(self.a.read("R3").body, "Original")

    def test_process_race_on_the_same_four_requests(self):
        self.a.post("T")
        self.b.post("Trace")
        script = """
import sys
from openchalk import Forum
with Forum(sys.argv[1], sys.argv[2]) as reader:
    print("ready", flush=True)
    sys.stdin.readline()
    print(reader.reply("T1", "Evidence", refs=["T2", "T2"], request_id="one").id)
"""
        with ExitStack() as stack:
            workers = [
                stack.enter_context(
                    subprocess.Popen(
                        [sys.executable, "-c", script, str(self.path), f"Worker{i % 4}"],
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                        text=True,
                    )
                )
                for i in range(8)
            ]
            for worker in workers:
                self.assertEqual(worker.stdout.readline().strip(), "ready")
            for worker in workers:
                worker.stdin.write("start\n")
                worker.stdin.flush()
            results = [worker.communicate(timeout=30)[0].strip() for worker in workers]
            self.assertTrue(all(w.returncode == 0 for w in workers))
        self.assertEqual(sorted(Counter(results).values()), [2, 2, 2, 2])
        self.assertEqual(self.a.revision(), 6)
        for id in set(results):
            self.assertEqual(self.b.read(id).refs, ("T2",))
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone(), ("ok",))
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])

    def test_lost_write_response_after_process_exit(self):
        self.a.post("Proposal")
        script = """
import os, sys
from openchalk import Forum
f = Forum(sys.argv[1], "Bo")
f.reply("T1", "Observation", request_id="run-1")
os._exit(9)
"""
        child = subprocess.run(
            [sys.executable, "-c", script, str(self.path)], timeout=30, check=False
        )
        self.assertEqual(child.returncode, 9)
        replay = self.b.reply("T1", "Observation", request_id="run-1")
        self.assertEqual(replay.id, "R2")
        self.assertEqual(self.a.revision(), 2)
