"""SQLite records and private delivery state.

Except for file creation, the caller owns the transaction. Mutating operations
(including starting a catch-up batch) run under BEGIN IMMEDIATE.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import sqlite3
from collections.abc import Callable, Iterable
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from .errors import Conflict, Invalid, NotFound, ResyncRequired
from .models import Entry
from .schema import EXTRA

_SCHEMA = """
PRAGMA user_version = 1;
CREATE TABLE metadata(
    forum_id TEXT PRIMARY KEY, title TEXT NOT NULL,
    action INTEGER NOT NULL, secret BLOB NOT NULL
);
CREATE TABLE participants(name TEXT PRIMARY KEY);
CREATE TABLE credentials(
    name TEXT PRIMARY KEY REFERENCES participants(name),
    invitation TEXT UNIQUE, expires INTEGER, token TEXT UNIQUE
);

CREATE TABLE entries(
    revision INTEGER PRIMARY KEY CHECK(revision > 0),
    id TEXT NOT NULL UNIQUE,
    author TEXT NOT NULL REFERENCES participants(name),
    kind TEXT NOT NULL,
    thread TEXT NOT NULL,
    parent TEXT,
    root TEXT,
    through INTEGER,
    title TEXT,
    body TEXT NOT NULL,
    action INTEGER NOT NULL UNIQUE,
    UNIQUE(thread, id),
    FOREIGN KEY(thread, parent) REFERENCES entries(thread, id),
    FOREIGN KEY(thread, root) REFERENCES entries(thread, id),
    CHECK(
        (kind = 'thread' AND id = 'T' || revision AND id = thread
         AND parent IS NULL AND root IS NULL AND through IS NULL AND title IS NOT NULL)
        OR
        (kind = 'reply' AND id = 'R' || revision AND parent IS NOT NULL
         AND parent GLOB '[TR]*' AND CAST(substr(parent, 2) AS INTEGER) < revision
         AND root IS NULL AND through IS NULL AND title IS NULL)
        OR
        (kind = 'summary' AND id = 'S' || revision AND parent IS NULL
         AND root IS NOT NULL AND root GLOB '[TR]*' AND typeof(through) = 'integer'
         AND CAST(substr(root, 2) AS INTEGER) <= through AND through < revision
         AND title IS NULL)
    )
);
CREATE INDEX children ON entries(parent, revision);
CREATE INDEX summaries ON entries(root, through DESC, revision DESC);
CREATE INDEX by_thread ON entries(thread, revision);
CREATE INDEX by_kind ON entries(kind, revision);
CREATE TABLE links(
    src TEXT NOT NULL REFERENCES entries(id),
    dest TEXT NOT NULL REFERENCES entries(id),
    source INTEGER NOT NULL CHECK(source IN (0,1)),
    PRIMARY KEY(src, dest, source),
    CHECK(CAST(substr(dest, 2) AS INTEGER) < CAST(substr(src, 2) AS INTEGER))
);
CREATE INDEX backlinks ON links(dest, src);
CREATE TRIGGER immutable_entry BEFORE UPDATE ON entries BEGIN
    SELECT RAISE(ABORT, 'entries are immutable');
END;
CREATE TRIGGER retain_entry BEFORE DELETE ON entries BEGIN
    SELECT RAISE(ABORT, 'entries are append-only');
END;
CREATE TRIGGER immutable_link BEFORE UPDATE ON links BEGIN
    SELECT RAISE(ABORT, 'links are immutable');
END;
CREATE TRIGGER retain_link BEFORE DELETE ON links BEGIN
    SELECT RAISE(ABORT, 'links are append-only');
END;

CREATE TABLE receipts(
    agent TEXT NOT NULL, request_id TEXT NOT NULL,
    digest BLOB NOT NULL, result TEXT NOT NULL,
    PRIMARY KEY(agent, request_id)
);
CREATE TABLE follows(
    agent TEXT NOT NULL, thread TEXT NOT NULL REFERENCES entries(id),
    lo INTEGER NOT NULL, hi INTEGER CHECK(hi >= lo)
);
CREATE UNIQUE INDEX following ON follows(agent, thread) WHERE hi IS NULL;
CREATE INDEX intervals ON follows(agent, thread, lo, hi);
CREATE TABLE checkpoints(
    agent TEXT NOT NULL, stream TEXT NOT NULL, consumer TEXT NOT NULL,
    done INTEGER NOT NULL DEFAULT 0, high INTEGER CHECK(high >= done), nonce TEXT,
    PRIMARY KEY(agent, stream, consumer)
);
"""


def _text(value, field: str) -> str:
    if not isinstance(value, str) or not value.strip():
        raise Invalid(f"{field} must be nonempty text")
    try:
        value.encode()
    except UnicodeEncodeError as exc:
        raise Invalid(f"{field} must be UTF-8 encodable") from exc
    return value


def _connect(path) -> sqlite3.Connection:
    # mode=rw ensures typos and missing mounts cannot create a new generation.
    uri = Path(path).absolute().as_uri() + "?mode=rw"
    db = sqlite3.connect(uri, uri=True, isolation_level=None, timeout=10, check_same_thread=False)
    db.row_factory = sqlite3.Row
    try:
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA synchronous=FULL")
    except BaseException:
        db.close()
        raise
    return db


def create(path, title: str, *, opening: tuple[str, str, str] | None = None) -> None:
    """Make the complete database visible atomically, without replacing any file."""
    _text(title, "title")
    path = Path(path)
    # Stage on the same filesystem. Even a process exit during schema creation
    # leaves the final path free for retry. Close SQLite to checkpoint the WAL
    # before linking the finished file into place.
    with TemporaryDirectory(dir=path.parent, prefix=".openchalk-") as folder:
        staged = Path(folder) / "new.db"
        os.close(os.open(staged, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600))
        with closing(_connect(staged)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("BEGIN IMMEDIATE;\n" + _SCHEMA + "\n" + EXTRA)
            db.execute(
                "INSERT INTO metadata VALUES (?, ?, 0, ?)",
                (secrets.token_hex(16), title, secrets.token_bytes(32)),
            )
            if opening is not None:
                agent, question, body = opening
                db.execute("INSERT INTO participants VALUES (?)", (agent,))
                publish(db, agent, "thread", body, title=question)
            db.commit()
        try:
            os.link(staged, path)
        except FileExistsError as exc:
            raise Conflict(f"Already exists: {path}") from exc


def connect(path) -> sqlite3.Connection:
    if not Path(path).is_file():
        raise NotFound(f"No forum at {path}")
    try:
        db = _connect(path)
    except sqlite3.DatabaseError as exc:
        raise Invalid("Unable to open OpenChalk database") from exc
    try:
        if db.execute("PRAGMA user_version").fetchone()[0] != 1:
            raise Invalid("Unrecognized or unsupported OpenChalk database")
        info(db)
        return db
    except sqlite3.DatabaseError as exc:
        db.close()
        raise Invalid("Unable to read OpenChalk database") from exc
    except BaseException:
        db.close()
        raise


def info(db) -> dict:
    row = db.execute("SELECT forum_id, title FROM metadata").fetchone()
    if row is None:
        raise Invalid("Missing forum metadata")
    return dict(row)


def action(db) -> int:
    """Allocate a position in the shared publication / recommendation order."""
    db.execute("UPDATE metadata SET action=action+1")
    return db.execute("SELECT action FROM metadata").fetchone()[0]


def revision(db) -> int:
    return db.execute("SELECT coalesce(max(revision), 0) FROM entries").fetchone()[0]


def _row(db, id: str, *, full=False) -> sqlite3.Row:
    # Validating an edge should not pull the target's entire body into Python.
    sql = (
        "SELECT * FROM entries WHERE id=?"
        if full
        else ("SELECT kind,thread,revision FROM entries WHERE id=?")
    )
    row = db.execute(sql, (_text(id, "entry ID"),)).fetchone()
    if row is None:
        raise NotFound(f"No entry {id}")
    return row


def get(db, id: str) -> Entry:
    row = dict(_row(db, id, full=True))
    del row["action"]
    refs: list[str] = []
    sources: list[str] = []
    for dest, source in db.execute(
        "SELECT dest, source FROM links WHERE src=? ORDER BY rowid", (id,)
    ):
        (sources if source else refs).append(dest)
    return Entry(**row, refs=tuple(refs), sources=tuple(sources))


def _ids(values: Iterable[str]) -> tuple[str, ...]:
    if isinstance(values, (str, bytes, dict)) or not isinstance(values, Iterable):
        raise Invalid("Expected a sequence of entry IDs")
    return tuple(dict.fromkeys(_text(v, "entry ID") for v in values))


def publish(
    db,
    agent: str,
    kind: str,
    body: str,
    *,
    title=None,
    parent=None,
    refs=(),
    root=None,
    through=None,
    sources=(),
) -> Entry:
    """Validate all edges at the serialized write boundary before inserting."""
    rev = revision(db) + 1
    refs, sources = _ids(refs), _ids(sources)
    if kind != "summary" and (sources or root is not None or through is not None):
        raise Invalid("Only summaries can have a scope or sources")
    if kind != "thread" or body != "":
        _text(body, "body")
    if kind == "thread":
        _text(title, "title")
        if parent is not None:
            raise Invalid("A thread cannot have a parent")
        id = thread = f"T{rev}"
    else:
        if title is not None or kind not in ("reply", "summary"):
            raise Invalid("Invalid entry kind or title")
        target = _row(db, parent if kind == "reply" else root)
        if target["kind"] == "summary":
            raise Invalid("Expected an original thread or reply")
        thread = target["thread"]
        if kind == "reply":
            id = f"R{rev}"
        else:
            id = f"S{rev}"
            if (
                parent is not None
                or type(through) is not int
                or not target["revision"] <= through < rev
            ):
                raise Invalid("Cutoff must include the root and cannot exceed the current revision")
            if sources:
                eligible = db.execute(
                    """WITH RECURSIVE branch(id) AS (
                           VALUES(?) UNION ALL
                           SELECT e.id FROM entries e JOIN branch b ON e.parent=b.id
                           WHERE e.revision<=?
                       ) SELECT id FROM branch""",
                    (root, through),
                )
                missing = set(sources)
                for row in eligible:
                    missing.discard(row[0])
                    if not missing:
                        break
                if missing:
                    raise Invalid("Summary sources must be originals in the branch at the cutoff")

    for ref in refs:
        _row(db, ref)
    db.execute(
        """INSERT INTO entries(revision,id,author,kind,thread,parent,root,through,title,body,action)
           VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
        (rev, id, agent, kind, thread, parent, root, through, title, body, action(db)),
    )
    for flag, targets in enumerate((refs, sources)):
        db.executemany("INSERT INTO links VALUES (?,?,?)", ((id, dest, flag) for dest in targets))
    return Entry(
        id=id,
        revision=rev,
        author=agent,
        kind=kind,
        thread=thread,
        body=body,
        title=title,
        parent=parent,
        root=root,
        through=through,
        refs=refs,
        sources=sources,
    )


def replay(db, agent, request_id, operation: str, payload: dict, run: Callable[[], dict]) -> dict:
    """Replay the original response without re-applying an old mutation."""
    if request_id is None:
        return run()
    _text(request_id, "request_id")
    try:
        encoded = json.dumps(
            [operation, payload], sort_keys=True, separators=(",", ":"), allow_nan=False
        )
    except (TypeError, ValueError, RecursionError) as exc:
        raise Invalid("Request arguments must be JSON-serializable") from exc
    digest = hashlib.sha256(encoded.encode()).digest()
    old = db.execute(
        "SELECT digest,result FROM receipts WHERE agent=? AND request_id=?", (agent, request_id)
    ).fetchone()
    if old:
        if digest != old["digest"]:
            raise Conflict("Request ID already used with different operation or arguments")
        return json.loads(old["result"])
    result = run()
    db.execute(
        "INSERT INTO receipts VALUES (?,?,?,?)",
        (agent, request_id, digest, json.dumps(result, separators=(",", ":"))),
    )
    return result


def follow(db, agent: str, thread: str, enabled: bool) -> bool:
    if _row(db, thread)["kind"] != "thread":
        raise Invalid("Follow a thread ID")
    if enabled:
        cursor = db.execute(
            "INSERT OR IGNORE INTO follows VALUES (?,?,?,NULL)", (agent, thread, revision(db))
        )
    else:
        cursor = db.execute(
            "UPDATE follows SET hi=? WHERE agent=? AND thread=? AND hi IS NULL",
            (revision(db), agent, thread),
        )
    return cursor.rowcount == 1


def _stream(stream: str, consumer: str) -> None:
    if stream not in ("inbox", "changes"):
        raise Invalid("Expected 'changes' or 'inbox'")
    _text(consumer, "consumer")


def batch(db, agent, stream, consumer, limit, after=None) -> tuple[list[str], int, int]:
    """Pin H durably, then fetch one lookahead row. Merely reading never acks."""
    _stream(stream, consumer)
    if type(limit) is not int or not 0 < limit < 2**63 - 1:
        raise Invalid("Invalid page size")
    key = (agent, stream, consumer)
    head = revision(db)
    db.execute("INSERT OR IGNORE INTO checkpoints(agent, stream, consumer) VALUES (?,?,?)", key)
    done, high = db.execute(
        "SELECT done,high FROM checkpoints WHERE agent=? AND stream=? AND consumer=?", key
    ).fetchone()
    if done > head or (high is not None and high > head):
        raise ResyncRequired("Stored checkpoint extends beyond retained history")
    if high is None or (done == high < head):
        high = head
        db.execute(
            """UPDATE checkpoints SET high=?,nonce=?
               WHERE agent=? AND stream=? AND consumer=?""",
            (high, secrets.token_hex(16), *key),
        )
    start = done if after is None else after
    if type(start) is not int or not 0 <= start <= high:
        raise ResyncRequired("Invalid position for this batch")
    query = "SELECT e.id FROM entries e WHERE e.revision>:start AND e.revision<=:high"
    if stream == "inbox":
        # Only primary replies qualify directly. A summary is eligible through
        # the historical follow interval even if the reader later unfollowed.
        query += """
            AND e.author != :agent AND (
              EXISTS (SELECT 1 FROM entries p WHERE p.id=e.parent AND p.author=:agent)
              OR EXISTS (
                 SELECT 1 FROM follows f WHERE f.agent=:agent AND f.thread=e.thread
                 AND f.lo<e.revision AND (f.hi IS NULL OR e.revision<=f.hi)
              )
            )"""
    params = {"start": start, "high": high, "agent": agent, "fetch": limit + 1}
    rows = db.execute(query + " ORDER BY e.revision LIMIT :fetch", params)
    return [row[0] for row in rows], high, start


def _sign(db, data: str) -> str:
    secret = db.execute("SELECT secret FROM metadata").fetchone()[0]
    return hmac.digest(secret, data.encode(), "sha256").hex()


def issue(db, agent, stream, consumer, start, high, boundary) -> str:
    """Sign exactly the rendered page boundary, not any prefetched rows."""
    row = db.execute(
        "SELECT nonce FROM checkpoints WHERE agent=? AND stream=? AND consumer=? AND high=?",
        (agent, stream, consumer, high),
    ).fetchone()
    if not row or not 0 <= start <= boundary <= high:
        raise ResyncRequired("Inactive batch or invalid page boundary")
    payload = json.dumps(
        [info(db)["forum_id"], agent, stream, consumer, start, high, boundary, row[0]],
        separators=(",", ":"),
    )
    data = base64.urlsafe_b64encode(payload.encode()).decode()
    return data + "." + _sign(db, data)


def ack(db, agent: str, token: str) -> int:
    """A signed receipt certifies delivery. CAS enforces contiguous processing."""
    if not isinstance(token, str) or not token.isascii():
        raise ResyncRequired("Invalid acknowledgment token")
    data, _, sig = token.rpartition(".")
    if not hmac.compare_digest(sig, _sign(db, data)):
        raise ResyncRequired("Wrong forum or invalid acknowledgment token")
    forum, owner, stream, consumer, start, high, end, nonce = json.loads(
        base64.urlsafe_b64decode(data)
    )
    if forum != info(db)["forum_id"] or owner != agent or high > revision(db):
        raise ResyncRequired("Wrong forum, participant, or unavailable history")
    cursor = db.execute(
        """UPDATE checkpoints SET done=?,high=?,nonce=?
           WHERE agent=? AND stream=? AND consumer=? AND done=? AND high=? AND nonce=?""",
        (
            end,
            None if end == high else high,
            None if end == high else nonce,
            agent,
            stream,
            consumer,
            start,
            high,
            nonce,
        ),
    )
    if cursor.rowcount != 1:
        raise Conflict("Stale or out-of-order acknowledgment. Resume from the saved checkpoint")
    return end


def dismiss(db, agent: str, stream: str, consumer: str) -> int:
    """Explicitly discard a consumer's backlog, invalidating outstanding receipts."""
    _stream(stream, consumer)
    head = revision(db)
    db.execute(
        """INSERT INTO checkpoints(agent,stream,consumer,done) VALUES (?,?,?,?)
           ON CONFLICT(agent,stream,consumer) DO UPDATE SET done=excluded.done,high=NULL,nonce=NULL""",
        (agent, stream, consumer, head),
    )
    return head
