"""One typed interface for trusted local files and authenticated remote sessions."""

from __future__ import annotations

import sqlite3
from collections.abc import Callable, Iterable
from dataclasses import asdict
from inspect import signature
from pathlib import Path
from threading import RLock
from typing import Self

from . import navigation, queries, ranking, remote, storage
from .errors import AccessDenied, Invalid
from .models import Entry, Page, validate_name

Counter = Callable[[str], int]
Effect = Callable[[sqlite3.Connection], object]
Cursor = Page | str
PathLike = str | Path


class Forum:
    """A single participant's session. Open a separate connection in each process."""

    agent: str
    forum_id: str
    title: str
    token: str | None
    url: str | None
    _transport: remote.Transport | None

    def __init__(self, path: PathLike, agent: str, *, counter: Counter | None = None):
        self.agent = validate_name(agent)
        if counter is not None and not callable(counter):
            raise Invalid("counter must be callable")
        self._counter = counter
        self._lock = RLock()
        self._closed = False
        self._transport = None
        self.url = self.token = None
        self._db = db = storage.connect(path)
        try:
            with db:
                db.execute("BEGIN IMMEDIATE")
                if db.execute("SELECT 1 FROM credentials WHERE name=?", (agent,)).fetchone():
                    raise AccessDenied("Remote identity reserved. Connect using its token")
                db.execute("INSERT OR IGNORE INTO participants VALUES (?)", (agent,))
                info = storage.info(db)
                self.forum_id, self.title = info["forum_id"], info["title"]
        except BaseException:
            db.close()
            raise

    @classmethod
    def create(
        cls,
        path: PathLike,
        agent: str,
        *,
        title: str = "OpenChalk",
        counter: Counter | None = None,
    ) -> Self:
        """Initialize a new file. Never overwrite an existing database."""
        validate_name(agent)
        if counter is not None and not callable(counter):
            raise Invalid("counter must be callable")
        storage.create(path, title)
        return cls(path, agent, counter=counter)

    @classmethod
    def start(
        cls,
        path: PathLike,
        agent: str,
        question: str,
        body: str = "",
        *,
        counter: Counter | None = None,
    ) -> Self:
        """Create a new forum and publish the opening question as T1 atomically."""
        validate_name(agent)
        if counter is not None and not callable(counter):
            raise Invalid("counter must be callable")
        storage.create(path, "OpenChalk", opening=(agent, question, body))
        return cls(path, agent, counter=counter)

    @classmethod
    def _remote(cls, transport: remote.Transport) -> Self:
        session = cls.__new__(cls)
        session._transport = transport
        session._closed = False
        session._lock = RLock()
        info = transport.info
        session.agent, session.url, session.token = transport.agent, transport.url, transport.token
        session.forum_id, session.title = info["forum_id"], info["title"]
        return session

    @classmethod
    def join(cls, url: str, invitation: str, *, cafile: PathLike | None = None) -> Self:
        """Redeem a one-use invitation. Save the private token to reconnect."""
        return cls._remote(remote.join(url, invitation, cafile=cafile))

    @classmethod
    def connect(cls, url: str, token: str, *, cafile: PathLike | None = None) -> Self:
        return cls._remote(remote.connect(url, token, cafile=cafile))

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc):
        self.close()

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                (self._transport or self._db).close()
                self._closed = True

    def _send(self, op, params):
        params.pop("self")
        effect = params.pop("effect", None)
        if effect is not None and not callable(effect):
            raise Invalid("effect must be a local SQL callback")
        for key in ("refs", "sources"):
            if key in params:
                ids = params[key]
                if isinstance(ids, (str, bytes, dict)) or not isinstance(ids, Iterable):
                    raise Invalid("Supply an iterable of entry IDs")
                params[key] = tuple(ids)
        for key in ("view", "cursor", "token"):
            if isinstance(params.get(key), Page):
                page = params[key]
                params[key] = page.ack_token if key == "token" else page.cursor
        with self._lock:
            if self._closed:
                raise Invalid("This forum session is closed")
            if self._transport:
                if effect is not None:
                    raise Invalid("Atomic effects require a local connection")
                result = self._transport.call(op, params)
            else:
                with self._db as db:
                    db.execute("BEGIN" if op in ("read", "revision") else "BEGIN IMMEDIATE")
                    result = dispatch(db, self.agent, op, params, self._counter, effect)
        if op in _PAGES:
            return Page._decode(result)
        if op in _PUBLISH or op == "read":
            return Entry._decode(result)
        return result["value"]

    def revision(self) -> int:
        return self._send("revision", locals())

    def read(self, id: str) -> Entry:
        """Resolve a complete, unabridged original or summary by exact ID."""
        return self._send("read", locals())

    def post(
        self, title: str, body: str = "", *, refs: Iterable[str] = (), request_id: str | None = None
    ) -> Entry:
        return self._send("post", locals())

    def reply(
        self, parent: str, body: str, *, refs: Iterable[str] = (), request_id: str | None = None
    ) -> Entry:
        return self._send("reply", locals())

    def summarize(
        self,
        root: str,
        through: int,
        body: str,
        sources: Iterable[str] = (),
        *,
        refs: Iterable[str] = (),
        request_id: str | None = None,
    ) -> Entry:
        return self._send("summarize", locals())

    def recommend(self, id: str, *, request_id: str | None = None) -> bool:
        return self._send("recommend", locals())

    def withdraw(self, id: str, *, request_id: str | None = None) -> bool:
        return self._send("withdraw", locals())

    def follow(self, thread: str, *, request_id: str | None = None) -> bool:
        return self._send("follow", locals())

    def unfollow(self, thread: str, *, request_id: str | None = None) -> bool:
        return self._send("unfollow", locals())

    def collapse(
        self, root: str, summary: str | None = None, *, request_id: str | None = None
    ) -> bool:
        return self._send("collapse", locals())

    def expand(self, root: str, *, request_id: str | None = None) -> bool:
        return self._send("expand", locals())

    def home(
        self,
        *,
        counts: bool = False,
        limit: int = 10,
        budget: int = 2000,
        request_id: str | None = None,
    ) -> Page:
        """Lead by breadth, then give eligible new work its first group display."""
        return self._send("home", locals())

    def top(self, *, counts: bool = False, limit: int = 10, budget: int = 2000) -> Page:
        return self._send("top", locals())

    def new(self, *, counts: bool = False, limit: int = 10, budget: int = 2000) -> Page:
        return self._send("new", locals())

    def open(
        self, id: str, *, view: Cursor | None = None, limit: int = 10, budget: int = 2000
    ) -> Page:
        """Open in context. Pass the originating page to preserve its revision and go Back."""
        return self._send("open", locals())

    def branch(
        self,
        root: str,
        *,
        view: Cursor | None = None,
        recent: bool = False,
        limit: int = 10,
        budget: int = 2000,
    ) -> Page:
        return self._send("branch", locals())

    def references(
        self,
        id: str,
        *,
        view: Cursor | None = None,
        incoming: bool = False,
        limit: int = 10,
        budget: int = 2000,
    ) -> Page:
        return self._send("references", locals())

    def recommendations(
        self, root: str, *, view: Cursor | None = None, limit: int = 10, budget: int = 2000
    ) -> Page:
        return self._send("recommendations", locals())

    def search(
        self,
        query: str,
        *,
        view: Cursor | None = None,
        root: str | None = None,
        exact: bool = False,
        include_summaries: bool = False,
        limit: int = 10,
        budget: int = 2000,
    ) -> Page:
        return self._send("search", locals())

    def source(
        self,
        id: str,
        *,
        view: Cursor | None = None,
        field: str = "body",
        offset: int = 0,
        budget: int = 2000,
    ) -> Page:
        """Return an exact chunk. Next continues at a Unicode code point offset."""
        return self._send("source", locals())

    def history(
        self, root: str, *, view: Cursor | None = None, limit: int = 10, budget: int = 2000
    ) -> Page:
        return self._send("history", locals())

    def later(
        self, summary: str, *, view: Cursor | None = None, limit: int = 10, budget: int = 2000
    ) -> Page:
        return self._send("later", locals())

    def changes(self, consumer: str = "default", *, limit: int = 10, budget: int = 2000) -> Page:
        return self._send("changes", locals())

    def inbox(self, consumer: str = "default", *, limit: int = 10, budget: int = 2000) -> Page:
        return self._send("inbox", locals())

    def ack(
        self, token: Cursor, *, effect: Effect | None = None, request_id: str | None = None
    ) -> int:
        """Acknowledge a delivered page, its live cursor, or its signed delivery token."""
        return self._send("ack", locals())

    def dismiss(
        self, stream: str, consumer: str = "default", *, request_id: str | None = None
    ) -> int:
        return self._send("dismiss", locals())

    def next(self, cursor: Cursor, *, budget: int | None = None) -> Page:
        return self._send("next", locals())

    def back(self, cursor: Cursor, *, budget: int | None = None) -> Page:
        return self._send("back", locals())

    def refresh(self, cursor: Cursor, *, budget: int | None = None) -> Page:
        return self._send("refresh", locals())


_PUBLISH = {"post": "thread", "reply": "reply", "summarize": "summary"}
_PAGES = {
    "home",
    "top",
    "new",
    "open",
    "branch",
    "history",
    "later",
    "recommendations",
    "references",
    "source",
    "search",
    "inbox",
    "changes",
    "next",
    "back",
    "refresh",
}
_METHODS = (
    _PAGES
    | set(_PUBLISH)
    | {
        "read",
        "revision",
        "recommend",
        "withdraw",
        "collapse",
        "expand",
        "follow",
        "unfollow",
        "ack",
        "dismiss",
    }
)
_SIGNATURES = {op: signature(getattr(Forum, op)) for op in _METHODS}


def dispatch(db, agent, operation, params, counter=None, effect=None):
    """Only explicitly listed participant methods can cross the wire.

    Bind arguments to the public signature before touching storage. Identity,
    local effects and the connection are supplied by trusted code only.
    """
    if operation == "info" and not params:
        return storage.info(db)
    if operation not in _SIGNATURES or "effect" in params:
        raise Invalid("Unsupported operation or argument")
    try:
        bound = _SIGNATURES[operation].bind(None, **params)
    except TypeError as exc:
        raise Invalid("Invalid arguments to " + operation) from exc
    bound.apply_defaults()
    args = bound.arguments
    del args["self"]
    args.pop("effect", None)
    key = args.pop("request_id", None)

    def execute():
        if operation in _PAGES:
            return navigation.navigate(db, agent, operation, args, counter)
        if operation in _PUBLISH:
            entry = storage.publish(db, agent, _PUBLISH[operation], **args)
            return {"id": entry.id}
        if operation == "read":
            return asdict(storage.get(db, **args))
        if operation == "revision":
            value = storage.revision(db)
        elif operation in ("recommend", "withdraw"):
            value = ranking.mark(db, agent, args["id"], operation == "recommend")
        elif operation in ("collapse", "expand"):
            value = queries.fold(
                db, agent, args["root"], args.get("summary"), operation == "collapse"
            )
        elif operation in ("follow", "unfollow"):
            value = storage.follow(db, agent, args["thread"], operation == "follow")
        elif operation == "ack":
            token = args["token"]
            if isinstance(token, str) and token.startswith("p_"):
                token = navigation.delivery_token(db, agent, token)
            value = storage.ack(db, agent, token)
            if effect is not None:
                effect(db)
        elif operation == "dismiss":
            value = storage.dismiss(db, agent, **args)
        else:
            raise Invalid("Unsupported operation")
        return {"value": value}

    payload: dict = args
    if operation == "home" and key is not None:
        payload = {**args, "unit": "bytes" if counter is None else "tokens"}
    result = storage.replay(db, agent, key, operation, payload, execute)
    if operation == "home" and key is not None and counter is not None:
        # A caller reconnecting with a different tokenizer must never receive
        # an over-budget receipt. Preserve the original screen for retry.
        if counter(result["text"]) > args["budget"]:
            raise Invalid("Retry Home with its original token counter")
    if operation in _PUBLISH:
        return asdict(storage.get(db, result["id"]))
    return result
