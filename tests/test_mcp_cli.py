"""A live MCP host reads every answer while the CLI still has an open input pipe."""

import itertools
import json
import os
import subprocess
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import openchalk

if __package__:
    from .test_stdio import READY, handshake, request
else:
    from test_stdio import READY, handshake, request


class MCPCLITests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.reader = self.enterContext(ThreadPoolExecutor(1))
        self.ids = itertools.count()

    def launch(self, *options):
        # The child starts in an empty workspace, even when running from a source checkout.
        root = Path(openchalk.__file__).resolve().parent.parent
        process = self.enterContext(
            subprocess.Popen(
                [sys.executable, "-m", "openchalk", *options, "mcp"],
                cwd=self.folder,
                env={**os.environ, "PYTHONPATH": str(root)},
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
            )
        )
        self.addCleanup(self.shutdown, process)
        self.assertIn("tools", self.exchange(process, handshake())["result"]["capabilities"])
        process.stdin.write(json.dumps(READY).encode() + b"\n")
        process.stdin.flush()
        return process

    def shutdown(self, process):
        process.stdin.close()
        try:
            status = process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            raise
        self.assertEqual((status, process.stdout.read(), process.stderr.read()), (0, b"", b""))

    def exchange(self, process, message):
        raw = isinstance(message, bytes)
        frame = message if raw else json.dumps(message, ensure_ascii=False).encode()
        process.stdin.write(frame + b"\n")
        process.stdin.flush()
        line = self.reader.submit(process.stdout.readline).result(timeout=10)
        response = json.loads(line)
        self.assertEqual(response["id"], None if raw else message["id"])
        return response

    def call(self, process, operation, *, error=None, **args):
        msg = request(next(self.ids), "tools/call", name="forum_" + operation, arguments=args)
        result = self.exchange(process, msg)["result"]
        self.assertEqual(result.get("isError", False), error is not None, result)
        data = result["structuredContent"]
        if error:
            self.assertEqual(data["error"], error)
        return {**data, "text": result["content"][0]["text"]}

    def test_shared_workspace_and_pinned_identity(self):
        host = self.launch()
        peer = self.launch("--agent", "Bo")
        self.call(host, "join", agent="Ada", error="NotFound")
        self.assertFalse((self.folder / "openchalk.db").exists())
        created = self.call(host, "create", agent="Ada", question="Why did Δt change?")
        self.assertEqual((created["agent"], created["thread"]), ("Ada", "T1"))
        joined = self.call(peer, "join")
        self.assertEqual(joined["agent"], "Bo")
        self.assertEqual(joined["forum_id"], created["forum_id"])
        self.call(peer, "post", agent="Ada", title="Impersonation", error="Invalid")
        self.call(host, "post", title="Missing identity", error="Invalid")
        self.assertEqual(self.call(peer, "post", title="测量" * 100)["id"], "T2")
        reply = self.call(host, "reply", agent="Ada", parent="T2", body="Rerun\nΔt = 1")
        self.assertEqual(reply["id"], "R3")
        thread = self.call(peer, "open", id="T2")
        self.assertIn("T2 @Bo", thread["text"])
        self.assertIn("R3 @Ada", thread["text"])

        first = self.call(host, "home", agent="Ada", limit=1, budget=180)
        self.assertTrue(first["has_next"])
        self.assertRegex(first["page"], r"^p_[A-Za-z0-9_-]{32}$")
        self.call(peer, "next", page=first["page"], error="StaleView")
        self.call(peer, "post", title="New result during pagination")
        second = self.call(host, "next", agent="Ada", page=first["page"])
        self.assertCountEqual(first["ids"] + second["ids"], ["T1", "T2"])
        self.assertEqual(second["revision"], 3)
        self.assertTrue(second["has_back"])
        for page in (first, second):
            self.assertLessEqual(len(page["text"].encode()), 180)
            self.assertTrue(page["text"].endswith(f"[{page['page']}]"))
        self.assertEqual(self.call(host, "back", agent="Ada", page=second["page"]), first)

    def test_bad_frames_do_not_close_the_session(self):
        host = self.launch()
        self.assertEqual(self.exchange(host, b"{")["error"]["code"], -32700)
        unknown = self.exchange(host, request(next(self.ids), "unknown"))
        self.assertEqual(unknown["error"]["code"], -32601)
        listing = self.exchange(host, request(next(self.ids), "tools/list"))
        tools = {tool["name"] for tool in listing["result"]["tools"]}
        self.assertTrue({"forum_create", "forum_join", "forum_home"} <= tools)
        self.assertEqual(self.call(host, "create", question="Why?", agent="Ada")["revision"], 1)
