"""Server-side snapshots let a Python client or a stateless CLI keep one opaque cursor."""

import json
import secrets
import time
from dataclasses import asdict

from . import queries, ranking, render, storage
from .errors import BudgetError, Invalid, NotFound, StaleView
from .models import Page

_LIFETIME = 3600
_CURSOR_ENTROPY = 24
# Unpadded base64url chars plus the prefix. Hosts can reserve room before rendering.
CURSOR_BYTES = len("p_") + (_CURSOR_ENTROPY * 8 + 5) // 6
_STREAMS = ("inbox", "changes")


def _load(db, agent, cursor):
    if not isinstance(cursor, str):
        raise Invalid("Pass the page or its cursor")
    row = db.execute(
        """
        SELECT v.handle,v.state,p.previous,p.position,p.result FROM pages p
        JOIN views v ON v.handle=p.handle
        WHERE p.cursor=? AND v.agent=? AND v.expires>?""",
        (cursor, agent, time.time()),
    ).fetchone()
    if not row:
        raise StaleView("Unknown or expired page. Start a new view or open the last stable ID")
    return row, json.loads(row["state"]), json.loads(row["result"])


def _save(db, agent, state):
    handle = secrets.token_urlsafe(24)
    now = int(time.time())
    db.execute("DELETE FROM views WHERE expires<=?", (now,))
    db.execute(
        "INSERT INTO views VALUES(?,?,?,?)",
        (handle, agent, now + _LIFETIME, json.dumps(state, separators=(",", ":"))),
    )
    return handle


def _fresh(db, agent, kind, args):
    previous = args.pop("view", None)
    if previous is not None:
        _, prior, _ = _load(db, agent, previous)
        high, folds = prior["high"], prior["folds"]
        marks, chosen = prior["marks"], prior["chosen"]
        target = args.get("id", args.get("root", args.get("summary")))
        if target is not None and storage.get(db, target).revision > high:
            raise NotFound(f"{target} was not published at v{high}. Refresh the view")
    else:
        high = storage.revision(db)
        folds = dict(db.execute("SELECT root,summary FROM folds WHERE agent=?", (agent,)))
        # Capture counts and target order, without retaining recommender identities.
        marks = [
            tuple(r)
            for r in db.execute("""
            SELECT target,count(*) FROM marks GROUP BY target ORDER BY max(action) DESC""")
        ]
        chosen = []
    state = dict(kind=kind, args=args, high=high, folds=folds, marks=marks, chosen=chosen)
    if kind not in (*_STREAMS, "source"):
        state["rows"] = queries.select(db, agent, state)
        if folds and kind in ("home", "top", "new"):
            # A due reply on Home takes precedence over the latest mark.
            state["chosen"] = [r["pointer"] for r in state["rows"] if "pointer" in r]
    return state, previous


def navigate(db, agent, operation, params, counter=None):
    """Run inside a short transaction. No connection stays pinned between pages."""

    def measure(text):
        n = len(text.encode()) if counter is None else counter(text)
        if type(n) is not int or n < 0:
            raise Invalid("A counter must return a nonnegative integer")
        return n

    unit = "bytes" if counter is None else "tokens"
    args = dict(params)
    budget = args.pop("budget")
    handle = position = previous = None
    if operation in ("next", "back", "refresh"):
        cursor = args["cursor"]
        row, state, saved = _load(db, agent, cursor)
        if budget is None:
            budget = saved["budget"]
        if operation == "back":
            if not row["previous"]:
                raise Invalid("No previous page")
            _, _, previous_page = _load(db, agent, row["previous"])
            if params["budget"] is None:
                budget = previous_page["budget"]
            if type(budget) is not int or budget <= 0:
                raise Invalid("Expected a positive budget")
            size = measure(previous_page["text"])
            if size > budget:
                raise BudgetError(size, unit)
            return {**previous_page, "budget": budget, "unit": unit}
        if operation == "next":
            if not saved["has_next"]:
                raise Invalid("No next page")
            handle, position, previous = row["handle"], row["position"], cursor
        operation, args = state["kind"], state["args"]
    if type(budget) is not int or budget <= 0:
        raise Invalid("Expected a positive budget")
    if operation != "source" and (type(args["limit"]) is not int or not 1 <= args["limit"] <= 1000):
        raise Invalid("limit must be an integer from 1 to 1000")
    for flag in ("counts", "incoming", "recent", "exact", "include_summaries"):
        if flag in args and type(args[flag]) is not bool:
            raise Invalid(f"{flag} must be boolean")
    if handle is None:
        state, previous = _fresh(db, agent, operation, args)
    frame = budget, measure, unit, previous is not None
    if operation == "source":
        offset = args["offset"] if position is None else position
        fields = render.source(db, state, offset, *frame)
        position = fields["next_offset"] or 0
    elif operation in _STREAMS:
        consumer = args["consumer"]
        ids, high, start = storage.batch(db, agent, operation, consumer, args["limit"], position)
        if handle and (
            high != state["high"] or _nonce(db, agent, operation, consumer) != state["nonce"]
        ):
            raise StaleView("This batch has ended. Resume from the saved checkpoint")
        state["high"] = high
        state["nonce"] = _nonce(db, agent, operation, consumer)
        fields = render.render(db, state, [{"id": id} for id in ids], *frame)
        position = fields["items"][-1].revision if fields["has_next"] else high
        fields["ack_token"] = storage.issue(db, agent, operation, consumer, start, high, position)
    else:
        start = position or 0
        rows = state["rows"][start : start + args["limit"] + 1]
        fields = render.render(db, state, rows, *frame)
        position = start + len(fields["items"])
        if operation == "home":
            ranking.serve(db, agent, rows[: len(fields["items"])])
    if handle is None:
        handle = _save(db, agent, state)
    cursor = "p_" + secrets.token_urlsafe(_CURSOR_ENTROPY)
    result = asdict(
        Page(
            kind=operation,
            revision=state["high"],
            cursor=cursor,
            has_back=previous is not None,
            budget=budget,
            unit=unit,
            **fields,
        )
    )
    db.execute(
        "INSERT INTO pages VALUES(?,?,?,?,?)",
        (cursor, handle, previous, position, json.dumps(result, separators=(",", ":"))),
    )
    return result


def _nonce(db, agent, stream, consumer):
    return db.execute(
        """SELECT nonce FROM checkpoints
                         WHERE agent=? AND stream=? AND consumer=?""",
        (agent, stream, consumer),
    ).fetchone()[0]


def delivery_token(db, agent, cursor):
    """Resolve an agent-owned delivery without sending its signed receipt to a model."""
    _, _, page = _load(db, agent, cursor)
    if not page["ack_token"]:
        raise Invalid("Acknowledge an Inbox or Changes page")
    return page["ack_token"]
