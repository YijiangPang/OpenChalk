"""Transport transcripts for the handshake-based and stateless MCP protocols."""

import io
import json
import unittest
from unittest.mock import Mock

from openchalk import __version__
from openchalk._stdio import run

TOOLS = [{"name": "forum_home", "inputSchema": {"type": "object", "properties": {}}}]
META = {
    "io.modelcontextprotocol/protocolVersion": "2026-07-28",
    "io.modelcontextprotocol/clientCapabilities": {},
}
READY = {"jsonrpc": "2.0", "method": "notifications/initialized"}


def request(rid, method, **params):
    return {"jsonrpc": "2.0", "id": rid, "method": method, "params": params}


def handshake(version="2025-11-25"):
    return request(
        "start",
        "initialize",
        protocolVersion=version,
        capabilities={},
        clientInfo={"name": "Researcher", "version": "1"},
    )


class StdioTests(unittest.TestCase):
    def exchange(self, *messages, call=None):
        data = b"".join(
            (msg if isinstance(msg, bytes) else json.dumps(msg).encode()) + b"\n"
            for msg in messages
        )
        output = io.BytesIO()
        callback = call if call is not None else Mock(return_value={"content": []})
        self.assertEqual(run(TOOLS, callback, "Guidance", stdin=io.BytesIO(data), stdout=output), 0)
        wire = output.getvalue()
        if wire:
            self.assertTrue(wire.endswith(b"\n"))
        responses = [json.loads(line) for line in wire.splitlines()]
        for response in responses:
            self.assertEqual(response["jsonrpc"], "2.0")
            self.assertIn("id", response)
            self.assertNotEqual("error" in response, "result" in response)
        return responses

    def test_legacy_initialization_and_negotiation(self):
        for requested, selected in [
            ("2025-11-25", "2025-11-25"),
            ("2025-06-18", "2025-06-18"),
            ("other", "2025-11-25"),
        ]:
            with self.subTest(requested=requested):
                initialized, pong, catalog, result = self.exchange(
                    handshake(requested),
                    request(0, "ping"),
                    READY,
                    request(1, "tools/list"),
                    request(2, "tools/call", name="forum_home"),
                )
                self.assertEqual(initialized["id"], "start")
                self.assertEqual(
                    initialized["result"],
                    {
                        "protocolVersion": selected,
                        "capabilities": {"tools": {}},
                        "serverInfo": {"name": "openchalk", "version": __version__},
                        "instructions": "Guidance",
                    },
                )
                self.assertEqual(pong["result"], {})
                self.assertEqual(pong["id"], 0)
                self.assertEqual(catalog["result"], {"tools": TOOLS})
                self.assertEqual(result["result"], {"content": []})

    def test_invalid_handshakes_notifications_and_lifecycle(self):
        call = Mock()
        notification = {"jsonrpc": "2.0", "method": "tools/call", "params": {"name": "forum_home"}}
        results = self.exchange(
            READY,
            request(1, "initialize"),
            request(2, "tools/list"),
            handshake(),
            request(3, "tools/call", name="forum_home"),
            READY,
            notification,
            {"jsonrpc": "2.0", "method": "notifications/cancelled"},
            handshake(),
            request(4, "unknown"),
            call=call,
        )
        call.assert_not_called()
        self.assertEqual([r["id"] for r in results], [1, 2, "start", 3, "start", 4])
        self.assertEqual(
            [r["error"]["code"] for r in results if "error" in r],
            [-32602, -32602, -32602, -32600, -32601],
        )

    def test_stateless_requests_and_discovery(self):
        args = {"title": "Δt\n预热", "nested": {"a": [False, 2, "x"]}}
        value = {
            "content": [{"type": "text", "text": "two\nlines — 原文"}],
            "_meta": {"internal": "opaque"},
        }
        call = Mock(return_value=value)
        tool, listing, discover, missing, ping = self.exchange(
            request("🔬", "tools/call", name="forum_home", arguments=args, _meta=META),
            request(2, "tools/list", _meta=META),
            request(3, "server/discover", _meta=META),
            request(4, "tools/list"),
            request(5, "ping", _meta=META),
            call=call,
        )
        call.assert_called_once_with("forum_home", args)
        self.assertEqual(tool["id"], "🔬")
        self.assertEqual(tool["result"]["content"], value["content"])
        self.assertEqual(tool["result"]["_meta"]["internal"], "opaque")
        self.assertEqual(listing["result"]["tools"], TOOLS)
        self.assertEqual(
            discover["result"]["supportedVersions"], ["2026-07-28", "2025-11-25", "2025-06-18"]
        )
        self.assertEqual(discover["result"]["capabilities"], {"tools": {}})
        for response in (tool, listing, discover, ping):
            self.assertEqual(response["result"]["resultType"], "complete")
            info = response["result"]["_meta"]["io.modelcontextprotocol/serverInfo"]
            self.assertEqual(info["version"], __version__)
        self.assertEqual(missing["error"]["code"], -32602)

    def test_metadata_and_protocol_mismatch(self):
        wrong = dict(META, **{"io.modelcontextprotocol/protocolVersion": "2099-01-01"})
        results = self.exchange(
            request(1, "server/discover", _meta=wrong),
            request(
                2, "tools/list", _meta={"io.modelcontextprotocol/protocolVersion": "2026-07-28"}
            ),
            request(3, "tools/list", _meta={"io.modelcontextprotocol/clientCapabilities": {}}),
            request(4, "tools/list", _meta=[]),
            request(5, "server/discover"),
        )
        self.assertEqual(results[0]["error"]["code"], -32022)
        self.assertEqual(results[0]["error"]["data"]["requested"], "2099-01-01")
        self.assertIn("2026-07-28", results[0]["error"]["data"]["supported"])
        self.assertEqual([r["error"]["code"] for r in results[1:]], [-32602] * 4)

    def test_malformed_frames_never_dispatch_and_valid_frames_still_work(self):
        malformed = [b"bad", b"\xff", b'{"a": 1,"a": 2}', b'{"a": NaN}', rb'{"a":"\udfff"}']
        invalid = [[], {}, request(None, "ping"), request(True, "ping"), request(2.5, "ping")]
        call = Mock()
        results = self.exchange(
            *malformed,
            *invalid,
            handshake(),
            READY,
            request(2, "tools/call", name="never"),
            request(3, "tools/call", name="forum_home", arguments=[]),
            request(4, "tools/list", cursor="bogus"),
            {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": []},
            request(6, "tools/list"),
            call=call,
        )
        call.assert_not_called()
        self.assertEqual(
            [r["error"]["code"] for r in results if "error" in r],
            [-32700] * len(malformed) + [-32600] * len(invalid) + [-32602] * 4,
        )
        self.assertEqual(results[-1]["result"]["tools"], TOOLS)

    def test_tool_errors_are_distinct_from_protocol_failures(self):
        call = Mock(
            side_effect=[
                ValueError("private"),
                RuntimeError("private"),
                {"content": [], "isError": True},
            ]
        )
        response = self.exchange(
            *(request(i, "tools/call", name="forum_home", _meta=META) for i in range(3)),
            call=call,
        )
        self.assertTrue(response[0]["result"]["isError"])
        self.assertEqual(response[1]["error"]["code"], -32603)
        self.assertTrue(response[2]["result"]["isError"])
        self.assertNotIn("private", str(response))
