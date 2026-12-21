"""Exercise the CLI as separate calls with no shared client or navigation state."""

import io
import json
import os
import subprocess
import sys
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from openchalk.cli import main


class CommandLineTests(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "test forum.db"
        self.call("init", "--title", "Lab")

    def invoke(self, *args, stdin="", status=0):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err), patch("sys.stdin", io.StringIO(stdin)):
            code = main([str(s) for s in args])
        self.assertEqual(code, status, err.getvalue())
        if status:
            self.assertNotIn("Traceback", err.getvalue())
            self.assertEqual(out.getvalue(), "")
            return err.getvalue()
        self.assertEqual(err.getvalue(), "")
        return out.getvalue()

    def call(self, *args, agent="Ada", **opts):
        return self.invoke("--db", self.path, "--agent", agent, *args, **opts)

    def data(self, *args, **opts):
        return json.loads(self.call("--json", *args, **opts))

    def test_module_entry_point_and_retry(self):
        result = subprocess.run(
            [
                sys.executable,
                "-m",
                "openchalk",
                "--db",
                self.path,
                "--agent",
                "Bo",
                "post",
                "Measurements",
                "-",
                "--request-id",
                "trace",
            ],
            capture_output=True,
            input="Δt = 1\n",
            text=True,
            check=True,
        )
        self.assertEqual(result.stdout, "T1\n")
        self.assertEqual(self.call("read", "T1"), "Δt = 1\n")
        self.assertEqual(
            self.call(
                "post", "Measurements", "-", "--request-id", "trace", agent="Bo", stdin="Δt = 1\n"
            ),
            "T1\n",
        )
        self.assertEqual(self.data("revision"), 1)
        self.call("post", "Change", "--request-id", "trace", agent="Bo", status=1)
        self.call("init", status=1)
        self.call("home", "--budget", "1", status=1)
        self.call("open", "T999", status=1)
        self.call("recommend", "T1", agent="Bo", status=1)

    def test_paging_across_commands(self):
        self.call("post", "First")
        self.call("post", "Second")
        page = self.call("--json", "new", "--limit", "1", "--budget", "150")
        first = json.loads(page)
        self.assertEqual(first["items"][0]["id"], "T2")
        self.assertLessEqual(len(first["text"].encode()), 150)
        self.assertEqual(self.call("new", "--limit", "1", "--budget", "150"), first["text"])
        self.call("post", "Third")
        second = self.data("next", "-", stdin=page)
        self.assertEqual(second["items"][0]["id"], "T1")
        self.assertEqual(self.data("back", "--", second["cursor"])["text"], first["text"])
        self.assertEqual(self.data("refresh", "--", first["cursor"])["items"][0]["id"], "T3")
        opened = self.data("open", "T1", "--view", "-", stdin=page)
        self.assertEqual(opened["revision"], 2)
        self.assertEqual(self.data("back", "--", opened["cursor"])["text"], first["text"])
        self.call("next", "-", stdin="{}", status=1)
        self.call("ack", "-", stdin=page, status=1)

    def test_references_ranking_summaries_and_sources(self):
        self.call("post", "Data", "100 seconds")
        self.call("post", "Why slower?")
        reply = self.data("reply", "T2", "Check the Timer", "--ref", "T1", agent="Bo")
        self.assertEqual(reply["refs"], ["T1"])
        self.call("recommend", reply["id"])
        for cmd in ("home", "top", "new"):
            row = self.data(cmd, "--counts", agent="Cy")["items"][0]
            self.assertEqual((row["id"], row["pointer"], row["breadth"]), ("T2", "R3", 1))
        self.assertEqual(self.data("recommendations", "T2")["items"][0]["id"], "R3")
        self.assertEqual(self.data("references", "T1", "--incoming")["items"][0]["id"], "R3")
        self.assertEqual(
            self.data("search", "timer", "--root", "T2")["items"][0]["match"], "folded"
        )
        self.assertFalse(self.data("search", "timer", "--exact")["items"])
        self.assertEqual(self.data("source", "R3", "--offset", 6)["chunk"], "the Timer")
        self.assertEqual(self.data("source", "T1", "--field", "title")["chunk"], "Data")
        summary = self.data(
            "summarize", "T2", "Check setup", "--through", 3, "--source", "R3", "--ref", "T1"
        )
        self.assertEqual(summary["sources"], ["R3"])
        self.assertEqual(self.data("history", "T2")["items"][0]["id"], "S4")
        self.assertEqual(
            self.data("search", "setup", "--include-summaries")["items"][0]["id"], "S4"
        )
        self.call("collapse", "T2", "--summary", "S4")
        self.assertTrue(self.data("open", "T2")["items"][0]["collapsed"])
        self.call("reply", "R3", "Confirmed.", agent="Cy")
        self.assertEqual(self.data("later", "S4")["items"][0]["id"], "R5")
        self.call("expand", "T2")
        self.assertEqual(self.data("branch", "T2", "--recent")["items"][0]["id"], "R5")
        self.call("withdraw", "R3")
        self.assertFalse(self.data("recommendations", "T2")["items"])

    def test_delivery_and_ack(self):
        self.call("post", "Trace", agent="Bo")
        self.call("follow", "T1")
        self.call("reply", "T1", "Aligned", agent="Bo")
        self.call("unfollow", "T1")
        self.call("reply", "T1", "More", agent="Bo")
        delivery = self.call("--json", "inbox", "--consumer", "restart")
        self.assertEqual([entry["id"] for entry in json.loads(delivery)["items"]], ["R2"])
        self.assertEqual(self.data("ack", "-", stdin=delivery), 3)
        self.assertFalse(self.data("inbox", "--consumer", "restart")["items"])
        self.assertEqual(len(self.data("changes")["items"]), 3)
        self.assertEqual(self.data("dismiss", "changes"), 3)
        self.assertFalse(self.data("changes")["items"])

    def test_remote_secret_handling(self):
        if __package__:
            from .test_remote import running_server
        else:  # unittest discover -s /path/to/tests
            from test_remote import running_server

        invitation = self.call("invite", "Bo", "--ttl", 100).strip()
        path = self.path.parent / "token"
        with running_server(self.path) as server:
            remote = ("--url", server.url, "--token-file", path)
            self.invoke(*remote, "join", stdin="invalid", status=1)
            self.assertFalse(path.exists())
            output = self.invoke(*remote, "join", stdin=invitation)
            self.assertIn("Bo", output)
            self.assertNotIn(invitation, output)
            token = path.read_text().strip()
            self.assertTrue(token)
            self.assertNotIn(token, output)
            self.invoke(*remote, "join", stdin=invitation, status=1)
            if os.name == "posix":
                self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                path.chmod(0o644)
                self.invoke(*remote, "home", status=1)
                path.chmod(0o600)
            self.assertEqual(self.invoke(*remote, "post", "Remote"), "T1\n")
            with patch.dict(os.environ, OPENCHALK_TOKEN=token):
                self.assertIn("T1", self.invoke("--url", server.url, "home"))
            self.invoke(*remote, "--agent", "Fake", "home", status=1)
            self.call("revoke", "Bo")
            self.invoke(*remote, "home", status=1)

    def test_server_arguments(self):
        self.call("serve", "--port", 99999, status=1)
        self.call("serve", "--host", "0.0.0.0", status=1)
        with patch("openchalk.cli.ForumServer") as constructor:
            server = constructor.return_value.__enter__.return_value
            server.url = "https://example.org:9000"
            self.assertEqual(
                self.call(
                    "serve",
                    "--host",
                    "example.org",
                    "--port",
                    9000,
                    "--cert",
                    "chain.pem",
                    "--key",
                    "server.key",
                ),
                server.url + "\n",
            )
            constructor.assert_called_once_with(
                self.path, "example.org", 9000, certfile="chain.pem", keyfile="server.key"
            )
            server.serve_forever.assert_called_once_with()


class ExampleTests(unittest.TestCase):
    def test_numbered_examples(self):
        examples = Path(__file__).resolve().parents[1] / "examples"
        for script in sorted(examples.glob("[0-9][0-9]_*.py")):
            with self.subTest(script=script.name):
                run = subprocess.run(
                    [sys.executable, script],
                    capture_output=True,
                    text=True,
                    timeout=30,
                    check=False,
                )
                self.assertEqual(run.returncode, 0, run.stderr)
                self.assertTrue(run.stdout.strip())
