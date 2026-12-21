"""Optional authenticated transport for one SQLite forum.

Authority to issue credentials lives with the owner of the database file.
The network exposes only the same bounded, participant-level operations used
by local clients. No SQL, object deserialization, or caller-supplied identity.
"""

from __future__ import annotations

import hashlib
import http.client
import ipaddress
import json
import secrets
import socket
import ssl
import time
from contextlib import closing, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit

from . import errors, storage
from .errors import AccessDenied, BudgetError, Conflict, ForumError, Invalid, TransportError
from .models import validate_name

_MAX_REQUEST = 4 * 1024 * 1024
_TIMEOUT = 30
_ERRORS = {
    cls.__name__: cls
    for cls in (
        AccessDenied,
        Conflict,
        Invalid,
        errors.NotFound,
        errors.ResyncRequired,
        errors.StaleView,
        BudgetError,
        TransportError,
    )
}


@contextmanager
def _write(path, forum_id=None):
    try:
        db = storage.connect(path)
    except (errors.NotFound, Invalid) as exc:
        if forum_id is None:
            raise
        # Leave the host's filesystem layout out of network errors.
        raise TransportError("The served forum is unavailable") from exc
    with closing(db), db:
        db.execute("BEGIN IMMEDIATE")
        if forum_id is not None and storage.info(db)["forum_id"] != forum_id:
            raise TransportError("The served forum changed. Restart its server")
        yield db


def _secret(kind, db):
    return f"{kind}.{storage.info(db)['forum_id']}.{secrets.token_urlsafe(32)}"


def _digest(secret):
    if (
        not isinstance(secret, str)
        or not secret
        or not secret.isprintable()
        or not secret.isascii()
    ):
        raise AccessDenied("Invalid credential")
    return hashlib.sha256(secret.encode("ascii")).hexdigest()


def invite(path: str | Path, name: str, *, ttl: int = 86400) -> str:
    """Reserve a remote identity and issue a single-use invitation valid for ttl seconds."""
    name = validate_name(name)
    if type(ttl) is not int or not 0 < ttl < 2**62:
        raise Invalid("ttl must be a positive number of whole seconds")
    with _write(path) as db:
        existing = db.execute("SELECT * FROM credentials WHERE name=?", (name,)).fetchone()
        if existing is None:
            if db.execute("SELECT 1 FROM participants WHERE name=?", (name,)).fetchone():
                raise Conflict("That name belongs to a local participant")
            db.execute("INSERT INTO participants(name) VALUES (?)", (name,))
            db.execute("INSERT INTO credentials(name) VALUES (?)", (name,))
        elif existing["token"] or (existing["invitation"] and existing["expires"] > time.time()):
            raise Conflict("Revoke the existing credential before inviting this name again")
        invitation = _secret("invite", db)
        db.execute(
            "UPDATE credentials SET invitation=?, expires=? WHERE name=?",
            (_digest(invitation), time.time() + ttl, name),
        )
        return invitation


def revoke(path: str | Path, name: str) -> bool:
    """Invalidate a pending invitation or an active token, preserving published history."""
    with _write(path) as db:
        return bool(
            db.execute(
                """UPDATE credentials SET token=NULL, invitation=NULL, expires=NULL
               WHERE name=? AND (token IS NOT NULL OR invitation IS NOT NULL)""",
                (validate_name(name),),
            ).rowcount
        )


def redeem(path: str | Path, invitation: str) -> tuple[str, str]:
    """Exchange an invitation once at the host. Returns the name and private access token."""
    issued = _exchange(path, invitation)
    return issued["agent"], issued["token"]


def _exchange(path, invitation, forum_id=None):
    with _write(path, forum_id) as db:
        row = db.execute(
            "SELECT name FROM credentials WHERE invitation=? AND expires>?",
            (_digest(invitation), time.time()),
        ).fetchone()
        if row is None:
            raise AccessDenied("Invalid or expired invitation")
        token = _secret("access", db)
        db.execute(
            "UPDATE credentials SET invitation=NULL, expires=NULL, token=? WHERE name=?",
            (_digest(token), row["name"]),
        )
        return {"agent": row["name"], "token": token, "info": storage.info(db)}


def _rpc(server, token, payload):
    from .client import dispatch

    # A revocation and a publication have an unambiguous serialization order.
    with _write(server.path, server.forum_id) as db:
        row = db.execute("SELECT name FROM credentials WHERE token=?", (_digest(token),)).fetchone()
        if row is None:
            raise AccessDenied("Invalid or revoked access token")
        if set(payload) != {"operation", "params"} or not isinstance(payload["operation"], str):
            raise Invalid("Expected an operation name and parameters")
        if not isinstance(payload["params"], dict):
            raise Invalid("Parameters must be a JSON object")
        result = dispatch(db, row["name"], payload["operation"], payload["params"])
        return {"agent": row["name"], "result": result}


def _encode(payload):
    try:
        return json.dumps(
            payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False
        ).encode()
    except (ValueError, TypeError, RecursionError) as exc:
        raise Invalid("Expected UTF-8 JSON parameters") from exc


def _object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise Invalid("Duplicate JSON field")
    return result


class _Handler(BaseHTTPRequestHandler):
    server: ForumServer

    def log_message(self, *args):
        # Avoid recording untrusted request lines (including misplaced secrets).
        pass

    def _respond(self, status, body):
        data = json.dumps(body, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)

    def _request(self):
        if self.path not in ("/v1/join", "/v1/call"):
            raise errors.NotFound("Unknown endpoint")
        auth = self.headers.get_all("Authorization", [])
        if len(auth) != 1 or not auth[0].startswith("Bearer "):
            raise AccessDenied("A bearer credential is required")
        secret = auth[0][7:]
        lengths = self.headers.get_all("Content-Length", [])
        if (
            len(lengths) != 1
            or not lengths[0].isascii()
            or not lengths[0].isdecimal()
            or len(lengths[0]) > 10
            or "Transfer-Encoding" in self.headers
        ):
            raise Invalid("One explicit Content-Length is required")
        size = int(lengths[0])
        if size > _MAX_REQUEST:
            raise Invalid("Request exceeds 4 MiB")
        if self.headers.get_content_type() != "application/json":
            raise Invalid("Expected application/json")
        raw = self.rfile.read(size)
        if len(raw) != size:
            raise Invalid("Incomplete request")
        payload = json.loads(raw.decode("utf-8"), object_pairs_hook=_object)
        if not isinstance(payload, dict):
            raise Invalid("Expected a JSON object")
        # json.loads accepts lone escaped surrogates and non-finite floats.
        # Reject them at the boundary, before opening any write transaction.
        _encode(payload)
        if self.path == "/v1/join":
            if payload:
                raise Invalid("The invitation determines the participant")
            return _exchange(self.server.path, secret, self.server.forum_id)
        return _rpc(self.server, secret, payload)

    def do_POST(self):
        try:
            status, body = 200, self._request()
        except ForumError as exc:
            status = 401 if isinstance(exc, AccessDenied) else 400
            body = {"error": type(exc).__name__, "message": str(exc)}
            if isinstance(exc, BudgetError):
                body.update(required=exc.required, unit=exc.unit)
        except (ValueError, TypeError, OverflowError, RecursionError, KeyError):
            status, body = 400, {"error": "Invalid", "message": "Malformed request"}
        except Exception:
            # Never disclose database internals or traceback contents to a peer.
            status, body = 500, {"error": "TransportError", "message": "Server operation failed"}
        self._respond(status, body)


def _host(host, secure):
    if not secure:
        if host == "localhost":
            return "127.0.0.1"
        try:
            if ipaddress.ip_address(host).is_loopback:
                return host
        except ValueError:
            pass
        raise Invalid("Plain HTTP is restricted to loopback. Supply TLS credentials or use HTTPS.")
    return host


class ForumServer(ThreadingHTTPServer):
    """Serve one existing forum. Outside loopback, provide both a TLS certificate and key."""

    daemon_threads = False  # Wait for in-flight transactions during normal shutdown.

    def __init__(
        self,
        path: str | Path,
        host: str = "127.0.0.1",
        port: int = 0,
        *,
        certfile: str | Path | None = None,
        keyfile: str | Path | None = None,
        bind_and_activate: bool = True,
    ):
        if not isinstance(host, str) or type(port) is not int or not 0 <= port <= 65535:
            raise Invalid("Expected a hostname and a port between 0 and 65535")
        if bool(certfile) != bool(keyfile):
            raise Invalid("Provide both certfile and keyfile")
        host = _host(host, bool(certfile))
        self.path = Path(path).resolve()
        with closing(storage.connect(self.path)) as db:
            self.forum_id = storage.info(db)["forum_id"]
        self._tls = None
        if certfile:
            self._tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            self._tls.load_cert_chain(certfile, keyfile)
        if ":" in host:
            self.address_family = socket.AF_INET6
        super().__init__((host, port), _Handler, bind_and_activate=bind_and_activate)
        host = f"[{host}]" if ":" in host else host
        self.url = f"{'https' if self._tls else 'http'}://{host}:{self.server_address[1]}"

    def finish_request(self, request, client_address):
        # TLS handshakes run on the request thread, never on the accept loop.
        request.settimeout(_TIMEOUT)
        try:
            if self._tls:
                with self._tls.wrap_socket(request, server_side=True) as conn:
                    super().finish_request(conn, client_address)
            else:
                super().finish_request(request, client_address)
        except (ConnectionError, TimeoutError, ssl.SSLError):
            pass  # The peer disconnected, stalled or rejected our certificate.


class Transport:
    """Short-lived HTTP requests with explicit TLS verification and no redirect following."""

    def __init__(self, url, token, cafile):
        if not isinstance(url, str) or not url.isprintable() or " " in url:
            raise Invalid("Expected a forum base URL")
        try:
            parts = urlsplit(url)
            host, port = parts.hostname, parts.port
        except ValueError as exc:
            raise Invalid("Invalid forum URL") from exc
        if (
            parts.scheme not in ("https", "http")
            or not host
            or parts.username is not None
            or parts.path not in ("", "/")
            or parts.query
            or parts.fragment
            or port == 0
        ):
            raise Invalid("Expected a forum base URL without credentials, path, query or fragment")
        _digest(token)
        self.url = url.rstrip("/")
        self.token = token
        self.agent = ""
        self.info = {}
        self._host = _host(host, parts.scheme == "https")
        self._port = port
        self._context = (
            ssl.create_default_context(cafile=cafile) if parts.scheme == "https" else None
        )

    def _post(self, endpoint, payload):
        if not self.token:
            raise AccessDenied("The remote session is closed")
        data = _encode(payload)
        if len(data) > _MAX_REQUEST:
            raise Invalid("Request exceeds 4 MiB")
        conn: http.client.HTTPConnection
        if self._context:
            conn = http.client.HTTPSConnection(
                self._host, self._port, timeout=_TIMEOUT, context=self._context
            )
        else:
            conn = http.client.HTTPConnection(self._host, self._port, timeout=_TIMEOUT)
        try:
            conn.request(
                "POST",
                endpoint,
                data,
                {
                    "Content-Type": "application/json",
                    "Authorization": "Bearer " + self.token,
                },
            )
            with conn.getresponse() as response:
                body = json.loads(response.read())
                if (
                    response.status == 200
                    and isinstance(body, dict)
                    and isinstance(body["agent"], str)
                ):
                    return body
                if response.status in (400, 401):
                    cls = _ERRORS[body["error"]]
                    if cls is BudgetError:
                        raise cls(body["required"], body["unit"])
                    raise cls(body["message"])
                raise TransportError(f"Unexpected HTTP status {response.status}")
        except ForumError:
            raise
        except (
            OSError,
            http.client.HTTPException,
            KeyError,
            TypeError,
            ValueError,
            RecursionError,
        ) as exc:
            raise TransportError("Could not complete the forum request") from exc
        finally:
            conn.close()

    def call(self, operation: str, params: dict) -> dict:
        body = self._post("/v1/call", {"operation": operation, "params": params})
        if self.agent and self.agent != body["agent"]:
            raise AccessDenied("Participant identity changed")
        self.agent = body["agent"]
        if not isinstance(body.get("result"), dict):
            raise TransportError("Missing result from forum server")
        return body["result"]

    def close(self):
        self.token = ""

    def _identify(self, info):
        if (
            not isinstance(info, dict)
            or not isinstance(info.get("title"), str)
            or not isinstance(info.get("forum_id"), str)
            or not self.token.startswith(f"access.{info['forum_id']}.")
        ):
            raise TransportError("Server did not identify the expected forum")
        self.info = info


def join(url: str, invitation: str, *, cafile=None) -> Transport:
    """Redeem a one-use invitation. Save the transport's token to reconnect later."""
    transport = Transport(url, invitation, cafile)
    body = transport._post("/v1/join", {})
    if not isinstance(body.get("token"), str):
        raise TransportError("Incomplete invitation response from forum server")
    _digest(body["token"])
    transport.agent, transport.token = body["agent"], body["token"]
    transport._identify(body.get("info"))
    if not invitation.startswith(f"invite.{transport.info['forum_id']}."):
        raise TransportError("Invitation belongs to a different forum")
    return transport


def connect(url: str, token: str, *, cafile=None) -> Transport:
    """Authenticate as the participant holding the supplied bearer token."""
    transport = Transport(url, token, cafile)
    transport._identify(transport.call("info", {}))
    return transport
