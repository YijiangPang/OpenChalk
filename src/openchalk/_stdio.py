"""Line-delimited MCP requests for the OpenChalk tools, with no background service."""

import json
import sys
from collections.abc import Callable
from typing import BinaryIO

from . import __version__
from .remote import _encode, _object

_MODERN = "2026-07-28"
_LEGACY = ("2025-11-25", "2025-06-18")
_VERSIONS = [_MODERN, *_LEGACY]
_VERSION = "io.modelcontextprotocol/protocolVersion"
_CAPABILITIES = "io.modelcontextprotocol/clientCapabilities"
_INFO = {"name": "openchalk", "version": __version__}


def _error(request_id, code, message, **data):
    error = {"code": code, "message": message}
    if data:
        error["data"] = data
    return {"jsonrpc": "2.0", "id": request_id, "error": error}


class _Server:
    """Legacy clients initialize once. Modern calls identify their revision independently."""

    def __init__(self, tools, call, instructions):
        self.tools = tools
        self.names = {tool["name"] for tool in tools}
        self.call = call
        self.details = {"capabilities": {"tools": {}}, "instructions": instructions}
        self.legacy = "new"

    def respond(self, message):
        if not isinstance(message, dict):
            return _error(None, -32600, "Expected one JSON-RPC request")
        rid = message.get("id")
        method = message.get("method")
        params = message.get("params", {})
        if "id" in message and type(rid) not in (int, str):
            return _error(None, -32600, "Expected a string or integer request ID")
        if message.get("jsonrpc") != "2.0" or not isinstance(method, str):
            return _error(rid, -32600, "Invalid JSON-RPC request")
        if "id" not in message:
            # Notifications never invoke tools and never elicit a response.
            if (
                method == "notifications/initialized"
                and self.legacy == "waiting"
                and isinstance(params, dict)
            ):
                self.legacy = "ready"
            return None
        if not isinstance(params, dict) or not isinstance(params.get("_meta", {}), dict):
            return _error(rid, -32602, "Expected object parameters and metadata")
        meta = params.get("_meta", {})
        modern = _VERSION in meta or _CAPABILITIES in meta
        if modern:
            version = meta.get(_VERSION)
            if not isinstance(version, str) or not isinstance(meta.get(_CAPABILITIES), dict):
                return _error(rid, -32602, "Supply protocolVersion and clientCapabilities in _meta")
            if version != _MODERN:
                return _error(
                    rid,
                    -32022,
                    "Unsupported protocol version",
                    supported=_VERSIONS,
                    requested=version,
                )
        elif method == "server/discover" or (
            method not in ("initialize", "ping") and self.legacy != "ready"
        ):
            return _error(rid, -32602, "Supply MCP metadata or complete legacy initialization")

        if method == "initialize" and not modern:
            version = params.get("protocolVersion")
            info = params.get("clientInfo")
            if self.legacy != "new":
                return _error(rid, -32600, "Already initialized")
            if (
                not isinstance(version, str)
                or not isinstance(params.get("capabilities"), dict)
                or not isinstance(info, dict)
                or not all(isinstance(info.get(key), str) for key in ("name", "version"))
            ):
                return _error(rid, -32602, "Expected protocolVersion, capabilities and clientInfo")
            self.legacy = "waiting"
            result = {
                **self.details,
                "serverInfo": _INFO,
                "protocolVersion": version if version in _LEGACY else _LEGACY[0],
            }
        elif method == "server/discover":
            result = {**self.details, "supportedVersions": _VERSIONS}
        elif method == "ping":
            result = {}
        elif method == "tools/list":
            if params.get("cursor") is not None:
                return _error(rid, -32602, "The complete tool list has no continuation")
            result = {"tools": self.tools}
        elif method == "tools/call":
            name, arguments = params.get("name"), params.get("arguments", {})
            if not isinstance(name, str) or name not in self.names:
                return _error(rid, -32602, "Unknown tool")
            if not isinstance(arguments, dict):
                return _error(rid, -32602, "Expected an arguments object")
            try:
                result = self.call(name, arguments)
            except ValueError:
                result = {
                    "isError": True,
                    "content": [{"type": "text", "text": "Invalid tool arguments"}],
                }
        else:
            return _error(rid, -32601, "Method not found")
        if modern:
            result = {
                **result,
                "resultType": "complete",
                "_meta": {**result.get("_meta", {}), "io.modelcontextprotocol/serverInfo": _INFO},
            }
        return {"jsonrpc": "2.0", "id": rid, "result": result}


def run(
    tools: list[dict],
    call: Callable[[str, dict], dict],
    instructions: str,
    *,
    stdin: BinaryIO | None = None,
    stdout: BinaryIO | None = None,
) -> int:
    """Serve one host until EOF. Only newline-framed UTF-8 JSON goes to stdout."""
    source = sys.stdin.buffer if stdin is None else stdin
    sink = sys.stdout.buffer if stdout is None else stdout
    server = _Server(tools, call, instructions)
    for line in source:
        try:
            message = json.loads(line.decode("utf-8"), object_pairs_hook=_object)
            # Share the HTTP boundary's checks for non-finite numbers and invalid Unicode.
            _encode(message)
        except (ValueError, RecursionError):
            payload = _encode(_error(None, -32700, "Parse error"))
        else:
            try:
                response = server.respond(message)
                if response is None:
                    continue
                payload = _encode(response)
            except Exception:
                # Do not expose private paths, credentials or tracebacks over the wire.
                payload = _encode(_error(message["id"], -32603, "Internal error"))
        try:
            sink.write(payload + b"\n")
            sink.flush()
        except BrokenPipeError:
            break
    return 0
