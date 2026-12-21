"""HTTP/TLS protocol tests, including on machines that prohibit listening sockets."""

import concurrent.futures
import http.client
import json
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import unittest
from contextlib import closing, contextmanager
from pathlib import Path
from unittest.mock import patch

from openchalk import remote, storage
from openchalk.errors import (
    AccessDenied,
    BudgetError,
    Conflict,
    ForumError,
    Invalid,
    NotFound,
    ResyncRequired,
    StaleView,
    TransportError,
)


class _Stream(socket.socket):
    """A connected socketpair endpoint. TCP_NODELAY has no AF_UNIX equivalent."""

    def setsockopt(self, level, option, *args):
        if (level, option) != (socket.IPPROTO_TCP, socket.TCP_NODELAY):
            return super().setsockopt(level, option, *args)


@contextmanager
def running_server(path, **tls):
    """Exercise a TCP listener where possible, otherwise wire up connected sockets.

    The fallback substitutes the dial/accept step only. http.client, TLS,
    HTTP framing, request handling and all database operations still run.
    """
    try:
        server = remote.ForumServer(path, **tls)
    except PermissionError:
        if os.environ.get("OPENCHALK_REQUIRE_TCP"):
            raise
        with remote.ForumServer(path, port=8765, bind_and_activate=False, **tls) as server:
            with concurrent.futures.ThreadPoolExecutor() as workers:

                def dial(address, timeout, source_address=None):
                    client, peer = socket.socketpair()
                    workers.submit(server.process_request_thread, peer, address)
                    stream = _Stream(fileno=client.detach())
                    stream.settimeout(timeout)
                    return stream

                with patch("socket.create_connection", dial):
                    yield server
        return

    with server:
        thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.shutdown()
            thread.join()


class RemoteTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "forum.db"
        storage.create(self.path, "A remote investigation")

    def test_invitation_lifecycle(self):
        with closing(storage.connect(self.path)) as db:
            db.execute("INSERT INTO participants VALUES ('host')")
            with self.assertRaises(Conflict):
                remote.invite(self.path, "host")
            with self.assertRaises(Invalid):
                remote.invite(self.path, " bad\nname")
            for invalid in (-1, 0, True, 1.5):
                with self.assertRaises(Invalid):
                    remote.invite(self.path, "Z", ttl=invalid)
            secret = remote.invite(self.path, "Bo")
            self.assertIn(storage.info(db)["forum_id"], secret)
            with self.assertRaises(Conflict):
                remote.invite(self.path, "Bo")
            self.assertTrue(remote.revoke(self.path, "Bo"))
            self.assertFalse(remote.revoke(self.path, "Bo"))
            with self.assertRaises(AccessDenied):
                remote.redeem(self.path, secret)

            with patch("openchalk.remote.time.time", return_value=1000):
                expired = remote.invite(self.path, "Bo", ttl=60)
            with self.assertRaises(AccessDenied):
                remote.redeem(self.path, expired)
            secret = remote.invite(self.path, "Bo")
            self.assertNotIn(secret, str(tuple(db.execute("SELECT * FROM credentials").fetchone())))
            agent, token = remote.redeem(self.path, secret)
            self.assertEqual(agent, "Bo")
            self.assertNotIn(token, str(tuple(db.execute("SELECT * FROM credentials").fetchone())))
            with self.assertRaises(Conflict):
                remote.invite(self.path, agent)
            for old in (secret, expired, token, "", None):
                with self.assertRaises(AccessDenied):
                    remote.redeem(self.path, old)
            other = self.path.with_name("different.db")
            storage.create(other, "Other")
            remote.invite(other, "Bo")
            with self.assertRaises(AccessDenied):
                remote.redeem(other, secret)

    def test_only_one_simultaneous_join(self):
        secret = remote.invite(self.path, "Eve")
        with running_server(self.path) as server:

            def join(_):
                try:
                    return remote.join(server.url, secret).token
                except AccessDenied:
                    return None

            with concurrent.futures.ThreadPoolExecutor(6) as pool:
                tokens = list(pool.map(join, range(6)))
            self.assertEqual(len([t for t in tokens if t]), 1)

    def test_remote_identity_and_revocation(self):
        secret = remote.invite(self.path, "Bo")
        with running_server(self.path) as server:
            with self.assertRaises(AccessDenied):
                remote.connect(server.url, secret)
            client = remote.join(server.url, secret)
            with self.assertRaises(AccessDenied):
                remote.join(server.url, secret)
            session = remote.connect(server.url, client.token)
            self.assertEqual(session.agent, "Bo")
            self.assertEqual(session.call("info", {})["forum_id"], server.forum_id)
            for method in ("invite", "revoke", "connect", "close", "__class__", "executescript"):
                with self.subTest(method=method), self.assertRaises(Invalid):
                    session.call(method, {})
            for method, params in (
                ("post", {"agent": "host", "body": "disallowed", "title": "test"}),
                ("post", []),
                ("post", {"title": "\ud800"}),
                ("post", {"body": "x" * remote._MAX_REQUEST}),
                ("ack", {"token": "opaque", "effect": "local-only"}),
                ("info", {"agent": "host"}),
            ):
                with self.subTest(method=method), self.assertRaises(Invalid):
                    session.call(method, params)
            self.assertTrue(remote.revoke(self.path, client.agent))
            with self.assertRaises(AccessDenied):
                session.call("info", {})
            second = remote.invite(self.path, "Bo")
            replacement = remote.join(server.url, second)
            self.assertNotEqual(replacement.token, client.token)
            with self.assertRaises(AccessDenied):
                remote.connect(server.url, client.token)

    def test_bad_requests(self):
        secret = remote.invite(self.path, "Bo")
        with running_server(self.path) as server:

            def request(url, payload, **extra):
                conn = http.client.HTTPConnection(*server.server_address[:2], timeout=5)
                with closing(conn):
                    headers = {"Content-Type": "application/json", **extra}
                    conn.request("POST", url, payload, headers)
                    response = conn.getresponse()
                    data = response.read()
                    self.assertNotIn(secret.encode(), data)
                    self.assertEqual(response.getheader("Cache-Control"), "no-store")
                    return response.status, json.loads(data)["error"]

            self.assertEqual(request("/v1/call", b""), (401, "AccessDenied"))
            auth = {"Authorization": f"Bearer {secret}"}
            for bad in (b"{", b"[]", b"null", b"\x81", b'{"name":"someone else"}'):
                self.assertEqual(request("/v1/join", bad, **auth), (400, "Invalid"))
            for key, value in (
                ("Transfer-Encoding", "chunked"),
                ("Content-Length", "-1"),
                ("Content-Length", "9000000"),
                ("Content-Type", "text/plain"),
            ):
                self.assertEqual(request("/v1/join", b"", **auth, **{key: value}), (400, "Invalid"))
            client = remote.join(server.url, secret)
            self.assertEqual(client.agent, "Bo")
            for bad in (
                rb'{"operation":"post","params":{"title":"\ud800"}}',
                rb'{"operation":"post","params":{"title":"x","title":"y"}}',
                rb'{"operation":"home","params":{"budget":1e500}}',
                rb'{"operation":"home","params":{"budget":NaN}}',
                rb'{"operation":"home","params":{"budget":Infinity}}',
            ):
                self.assertEqual(
                    request("/v1/call", bad, Authorization=f"Bearer {client.token}"),
                    (400, "Invalid"),
                )
            self.assertEqual(client.call("revision", {}), {"value": 0})

    def test_mixed_remote_and_local_investigation(self):
        from openchalk import Forum

        with running_server(self.path) as server, Forum(self.path, "Host") as host:
            first = remote.invite(self.path, "Lin")
            second = remote.invite(self.path, "Cy")
            with self.assertRaises(ForumError):
                Forum(self.path, "Lin")
            with Forum.join(server.url, first) as lin, Forum.join(server.url, second) as cy:
                token = lin.token
                self.assertEqual(lin.forum_id, host.forum_id)
                self.assertEqual(cy.title, host.title)
                task = host.post("Timing")
                lin.follow(task.id)
                trace = cy.post("Measurements", "Δt = 18 seconds")
                counter = cy.reply(
                    task.id, "Different timers", refs=[trace.id], request_id="measure"
                )
                self.assertEqual(
                    cy.reply(task.id, "Different timers", refs=[trace.id], request_id="measure"),
                    counter,
                )
                with self.assertRaises(Conflict):
                    cy.reply(task.id, "Edited", refs=[trace.id], request_id="measure")
                self.assertEqual(lin.references(trace.id, incoming=True).ids, (counter.id,))
                self.assertEqual(lin.search("TIMERS").ids, (counter.id,))
                self.assertEqual(host.read(counter.id), counter)
                self.assertEqual(lin.read(trace.id), trace)
                host.recommend(counter.id)
                home = lin.home(limit=1)
                self.assertEqual(home.items[0].pointer, counter.id)
                self.assertTrue(home.has_next)
                with self.assertRaises(StaleView):
                    cy.next(home)
                self.assertEqual(lin.back(lin.next(home)), home)
                summary = host.summarize(task.id, host.revision(), "Audit setup", [counter.id])
                lin.collapse(task.id, summary.id)
                self.assertFalse(cy.open(task.id).items[0].collapsed)
                self.assertTrue(lin.open(task.id).items[0].collapsed)
                self.assertEqual(lin.open(counter.id).items[0].parent, task.id)
                result = cy.reply(counter.id, "Resolved")
                self.assertEqual(lin.later(summary.id).ids, (result.id,))
                updates = lin.inbox()
                self.assertEqual(updates.ids, (counter.id, summary.id, result.id))
                with self.assertRaises(ResyncRequired):
                    cy.ack(updates)
                with self.assertRaises(NotFound):
                    lin.read("R9999")
                with self.assertRaises(BudgetError) as failed:
                    lin.home(budget=1)
                self.assertGreater(failed.exception.required, 1)

            with Forum.connect(server.url, token) as resumed:
                self.assertEqual(resumed.inbox().ids, updates.ids)
                self.assertTrue(resumed.open(task.id).items[0].collapsed)
                resumed.ack(updates)
                self.assertFalse(resumed.inbox().ids)
                self.assertTrue(remote.revoke(self.path, "Lin"))
                with self.assertRaises(AccessDenied):
                    resumed.next(home)

    def test_plaintext_restrictions(self):
        for host in ("0.0.0.0", "::", "192.0.2.1", "example.org"):
            with self.assertRaises(Invalid):
                remote.ForumServer(self.path, host, bind_and_activate=False)
        with self.assertRaises(Invalid):
            remote.ForumServer(self.path, certfile="incomplete")
        for url in (
            "http://example.org",
            "http://192.0.2.1",
            "ftp://127.0.0.1",
            "http://user:pass@127.0.0.1",
            "http://127.0.0.1?token=a",
            "https://host/path",
            "https://",
            "http://127.0.0.1:99999",
            "http://127.0.0.1\nHost:bad",
        ):
            with self.subTest(url=url), self.assertRaises(Invalid):
                remote.connect(url, "credential")
        with self.assertRaises(AccessDenied):
            remote.connect("http://127.0.0.1", "credential\r\nfoo:bar")

    def test_lost_write_response_and_concurrent_retries(self):
        from openchalk import Forum

        with running_server(self.path) as server:
            with Forum.join(server.url, remote.invite(self.path, "Sam")) as peer:
                token = peer.token
                # Drop the HTTP response after dispatch and SQLite commit.
                with patch.object(remote._Handler, "_respond", return_value=None):
                    with self.assertRaises(TransportError):
                        peer.post("Recovered", request_id="only-once")

            def retry(_):
                with Forum.connect(server.url, token) as peer:
                    return peer.post("Recovered", request_id="only-once")

            with concurrent.futures.ThreadPoolExecutor(4) as pool:
                receipts = list(pool.map(retry, range(8)))
            self.assertEqual([entry.revision for entry in receipts], [1] * 8)
            with Forum(self.path, "Observer") as host:
                self.assertEqual(host.revision(), 1)
                self.assertEqual(host.read(receipts[0].id).author, "Sam")

    @unittest.skipUnless(shutil.which("openssl"), "certificate fixture requires openssl")
    def test_private_ca_and_verification(self):
        key = self.path.with_suffix(".key")
        cert = self.path.with_suffix(".pem")
        config = self.path.with_suffix(".conf")
        config.write_text(
            "[req]\ndistinguished_name=dn\nx509_extensions=v3\nprompt=no\n"
            "[dn]\nCN=localhost\n[v3]\nsubjectAltName=IP:127.0.0.1\n"
            "basicConstraints=critical,CA:true\nsubjectKeyIdentifier=hash\n",
            encoding="utf-8",
        )
        subprocess.run(
            [
                "openssl",
                "req",
                "-x509",
                "-newkey",
                "rsa:2048",
                "-nodes",
                "-days",
                "1",
                "-keyout",
                key,
                "-out",
                cert,
                "-config",
                config,
            ],
            check=True,
            capture_output=True,
        )
        secret = remote.invite(self.path, "Lin")
        with running_server(self.path, certfile=cert, keyfile=key) as server:
            with self.assertRaises(TransportError):
                remote.join(server.url, secret)
            client = remote.join(server.url, secret, cafile=cert)
            self.assertEqual(client.agent, "Lin")
            session = remote.connect(server.url, client.token, cafile=cert)
            self.assertEqual(session.agent, "Lin")
