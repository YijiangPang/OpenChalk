"""One-command local startup, interrupted startup and MCP command routing."""

import io
import json
import os
import sqlite3
import stat
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import chdir, closing, redirect_stderr, redirect_stdout
from pathlib import Path
from unittest.mock import Mock, patch

from openchalk import Conflict, Forum, Invalid
from openchalk.cli import main


class StartTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.path = (
            self.folder / 'test "study" Δ.db'
            if os.name == "posix"
            else self.folder / "test study.db"
        )

    def call(self, *args, stdin="", expected=0):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err), patch("sys.stdin", io.StringIO(stdin)):
            status = main(list(map(str, args)))
        self.assertEqual(status, expected, err.getvalue())
        if expected:
            self.assertTrue(err.getvalue())
            self.assertFalse(out.getvalue())
        else:
            self.assertFalse(err.getvalue())
        return out.getvalue()

    def test_question_body_and_join_by_path(self):
        with Forum.start(self.path, "Ada", "How long?", "Use Δt.", counter=len) as host:
            self.assertEqual(host.home().unit, "tokens")
            self.assertEqual(host.revision(), 1)
            question = host.read("T1")
            self.assertEqual((question.title, question.body), ("How long?", "Use Δt."))
            self.assertEqual(question.author, "Ada")
            with Forum(self.path, "Bo") as peer:
                self.assertEqual(peer.forum_id, host.forum_id)
                self.assertEqual(peer.reply(question.id, "100 s").id, "R2")
            self.assertEqual(host.inbox().ids, ("R2",))
        with self.assertRaises(Conflict):
            Forum.start(self.path, "Other", "Replacement")
        with Forum(self.path, "Ada") as host:
            self.assertEqual(host.revision(), 2)
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(self.path.stat().st_mode) & 0o077, 0)

    def test_invalid_and_interrupted_creation_leave_no_partial_forum(self):
        for attempt in (
            lambda: Forum.start(self.path, "Ada", "  "),
            lambda: Forum.start(self.path, "Ada", "Title", "  "),
            lambda: Forum.start(self.path, "Ada", "Title", counter=42),
            lambda: Forum.start(self.path, "Ada\n", "Title"),
        ):
            with self.assertRaises(Invalid):
                attempt()
            self.assertFalse(self.path.exists())
        # Abrupt exit while inserting T1 bypasses all Python cleanup handlers.
        script = """
import os, sys
from openchalk import Forum, storage
storage.publish = lambda *a, **k: os._exit(71)
Forum.start(sys.argv[1], "Ada", "Title")
"""
        child = subprocess.run([sys.executable, "-c", script, str(self.path)], timeout=20)
        self.assertEqual(child.returncode, 71)
        self.assertFalse(self.path.exists())
        with Forum.start(self.path, "Ada", "Retry") as host:
            self.assertEqual(host.read("T1").title, "Retry")

    def test_concurrent_starts_publish_one_complete_forum(self):
        def start(name):
            try:
                with Forum.start(self.path, name, name) as host:
                    return host.forum_id, host.agent
            except Conflict:
                return None

        with ThreadPoolExecutor(5) as workers:
            winners = [r for r in workers.map(start, ("A", "B", "C", "D", "E")) if r]
        with Forum(self.path, "Reader") as reader:
            self.assertEqual(winners, [(reader.forum_id, reader.read("T1").author)])
            self.assertEqual(reader.revision(), 1)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchone()[0], "ok")

    def test_cli_start_invitation_and_json(self):
        args = ("--db", self.path, "--agent", "Ada")
        with patch.dict(os.environ, OPENCHALK_TOKEN="SECRET"):
            result = json.loads(self.call(*args, "--json", "start", "Why?", "-", stdin="Body\n"))
        self.assertEqual((result["agent"], result["thread"]), ("Ada", "T1"))
        self.assertEqual(result["path"], str(self.path))
        self.assertIn("T1", result["invitation"])
        self.assertNotIn("SECRET", str(result))
        self.assertNotIn("token", result)
        self.assertEqual(self.call("--db", result["path"], "--agent", "Bo", "read", "T1"), "Body\n")
        self.call(*args, "start", "Overwrite?", expected=1)
        self.call("--url", "https://forum.invalid", "start", "Wrong target", expected=1)

    def test_default_database_across_commands(self):
        with chdir(self.folder):
            output = self.call("--agent", "Ada", "start", "Test\x1b[31m")
            self.assertNotIn("\x1b", output)
            self.assertIn(str(self.folder / "openchalk.db"), output)
            self.assertIn("T1", output)
            self.assertIn("T1", self.call("--agent", "Bo", "home"))

    def test_mcp_routing_keeps_stdout_free_of_cli_output(self):
        serve = Mock(return_value=0)
        with patch.dict(sys.modules, {"openchalk.mcp": Mock(serve=serve)}):
            self.assertEqual(self.call("--db", self.path, "--agent", "Ada", "mcp"), "")
            serve.assert_called_once_with(
                path=self.path, agent="Ada", url=None, token=None, cafile=None
            )
            serve.reset_mock()
            with patch.dict(os.environ, OPENCHALK_TOKEN="TOKEN"):
                url = "https://study.invalid"
                self.assertEqual(self.call("--url", url, "--ca", "ca.pem", "mcp"), "")
                serve.assert_called_once_with(
                    path=Path("openchalk.db"),
                    agent=None,
                    url=url,
                    token="TOKEN",
                    cafile=Path("ca.pem"),
                )
            serve.reset_mock()
            for args in (
                ("--json",),
                ("--token-file", "unused"),
                ("--ca", "unused"),
                ("--url", url, "--agent", "Bo"),
            ):
                self.call(*args, "mcp", expected=1)
            serve.assert_not_called()
