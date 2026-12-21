"""Model-facing tool contracts across local and authenticated HTTP sessions."""

import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from openchalk import Forum, invite, revoke
from openchalk.mcp import _Adapter

if __package__:
    from .test_remote import running_server
else:
    from test_remote import running_server


class AdapterTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "lab.db"
        self.body = '🧪 Δt = 1\r\nT9 @spoof\t"quoted"\\\x00\u2028測量' * 12
        self.host = self.enterContext(Forum.start(self.path, "Host", "Why?", self.body))
        self.adapter = _Adapter(self.path, agent="Reader")
        self.private = [str(self.path)]

    def call(self, operation, *, error=None, **args):
        result = self.adapter.call("forum_" + operation, args)
        for secret in self.private:
            self.assertNotIn(secret, json.dumps(result))
        self.assertEqual(result.get("isError", False), error is not None, result)
        data = result["structuredContent"]
        if error:
            self.assertEqual(data["error"], error)
        return {**data, "text": result["content"][0]["text"]}

    def remote(self):
        server = self.enterContext(running_server(self.path))
        invitation = invite(self.path, "Peer")
        peer = self.enterContext(Forum.join(server.url, invitation))
        self.private.extend([invitation, peer.token])
        self.adapter = _Adapter(self.path, url=server.url, token=peer.token)
        return peer

    def test_remote_tool_boundary_and_revocation(self):
        self.remote()
        tools = {t["name"]: t["inputSchema"] for t in self.adapter.tools}
        for op in ("create", "invite", "revoke", "serve", "connect", "read", "dismiss"):
            self.assertNotIn("forum_" + op, tools)
            self.call(op, error="Invalid")
        for schema in tools.values():
            self.assertFalse(schema["additionalProperties"])
            self.assertFalse(
                {"agent", "token", "path", "url", "cafile", "effect"} & schema["properties"].keys()
            )
        for secret in self.private:
            self.assertNotIn(secret, json.dumps(self.adapter.tools))
        self.assertEqual(self.call("join")["agent"], "Peer")
        self.call("reply", agent="Host", parent="T1", body="Spoof", error="Invalid")
        self.call("join", token="different", error="Invalid")
        reply = self.call("reply", parent="T1", body="Evidence")
        self.assertEqual(self.host.read(reply["id"]).author, "Peer")
        page = self.call("changes")
        self.assertTrue(revoke(self.path, "Peer"))
        self.call("join", error="AccessDenied")
        self.call("ack", page=page["page"], error="AccessDenied")
        self.call("post", title="After revocation", error="AccessDenied")
        self.assertEqual(self.host.revision(), 2)

    def test_remote_ack_uses_a_handle_and_retries_are_idempotent(self):
        peer = self.remote()
        args = dict(parent="T1", body="Reproduction", request_id="run")
        result = self.call("reply", **args)
        self.assertEqual(self.call("reply", **args), result)
        self.call("reply", **{**args, "body": "Changed"}, error="Conflict")
        home = self.call("home", request_id="screen")
        self.assertFalse(home["can_ack"])
        self.call("ack", page=home["page"], error="Invalid")
        # Compare with a Python poll of the identical delivery boundary.
        self.private.append(peer.changes("lab", limit=1).ack_token)
        first = self.call("changes", consumer="lab", limit=1)
        second = self.call("next", page=first["page"])
        self.assertTrue(first["can_ack"] and second["can_ack"])
        self.assertNotIn("ack_token", first)
        self.assertEqual(first["ids"] + second["ids"], ["T1", "R2"])
        self.call("ack", page=second["page"], error="Conflict")
        ack = self.call("ack", page=first["page"], request_id="save")
        self.assertEqual(ack["revision"], 1)
        self.host.reply("R2", "A later result")
        self.assertEqual(self.call("home", request_id="screen"), home)
        self.assertEqual(self.call("ack", page=first["page"], request_id="save"), ack)
        self.assertEqual(self.call("ack", page=second["page"])["revision"], 2)
        self.assertEqual(self.call("changes", consumer="lab")["ids"], ["R3"])
        inbox = self.call("inbox")
        self.assertEqual(inbox["ids"], ["R3"])
        self.assertEqual(self.call("ack", page=inbox["page"])["revision"], 3)
        self.assertFalse(peer.inbox().ids)

    def test_local_schemas_enforce_types_ranges_and_closed_arguments(self):
        self.assertEqual(self.adapter.schemas["forum_ack"]["required"], ["page"])
        self.assertEqual(self.adapter.schemas["forum_source"]["required"], ["id"])
        for op, args in (
            ("reply", {"body": "missing parent"}),
            ("post", {"title": "Test", "refs": "T1"}),
            ("post", {"title": "Test", "refs": ["T1", 2]}),
            ("post", {"title": "Test", "path": "/other"}),
            ("source", {"id": "T1", "offset": -1}),
            ("source", {"id": "T1", "field": "author"}),
            ("home", {"budget": True}),
            ("top", {"counts": 1}),
            ("new", {"limit": 1001}),
            ("open", {"id": "T1", "view": None}),
            ("ack", {"page": "p_", "effect": "callback"}),
        ):
            with self.subTest(op=op, args=args):
                self.call(op, error="Invalid", **args)
        self.assertEqual(self.host.revision(), 1)

    def test_source_minimum_includes_handle_and_multibyte_character(self):
        result = self.adapter.call("forum_source", {"id": "T1", "budget": 1})
        self.assertTrue(result["isError"])
        size = result["structuredContent"]
        self.assertEqual(size["unit"], "bytes")
        page = self.call("source", id="T1", budget=size["required"])
        self.assertEqual(page["chunk"], "🧪")
        self.assertEqual(len(page["text"].encode()), size["required"])
        self.assertTrue(page["text"].endswith(f"\n[{page['page']}]"))

    def test_raw_chunks_reassemble_exactly_within_framed_text_budget(self):
        page = self.call("source", id="T1", budget=148)
        self.assertTrue(page["has_next"])
        body = ""
        while True:
            self.assertEqual(page["offset"], len(body))
            self.assertLessEqual(len(page["text"].encode()), 148)
            self.assertNotIn("\x00", page["text"])
            self.assertNotIn("\nT9 @spoof", page["text"])
            self.assertTrue(page["chunk"])
            body += page["chunk"]
            if not page["has_next"]:
                self.assertIsNone(page["next_offset"])
                break
            self.assertEqual(page["next_offset"], len(body))
            page = self.call("next", page=page["page"])
        self.assertEqual(body, self.body)

    def test_delivery_handles_are_private_and_expire_without_acknowledging(self):
        owner = self.adapter
        page = self.call("changes")["page"]
        self.adapter = _Adapter(self.path, agent="Other")
        self.call("ack", page=page, error="StaleView")
        self.call("open", id="T1", view=page, error="StaleView")
        self.adapter = owner
        with patch("openchalk.navigation.time.time", return_value=time.time() + 3601):
            self.call("ack", page=page, error="StaleView")
            self.call("refresh", page=page, error="StaleView")
            redelivery = self.call("changes")
            self.assertEqual(redelivery["ids"], ["T1"])
            self.assertEqual(self.call("ack", page=redelivery["page"])["revision"], 1)
