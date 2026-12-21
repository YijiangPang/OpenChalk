"""Select IDs and mutable display metadata. Body text stays in the append-only log."""

import re
import unicodedata

from . import ranking, storage
from .errors import Invalid, NotFound


def original(db, root):
    entry = storage.get(db, root)
    if entry.kind == "summary":
        raise Invalid("Expected a thread or reply as the branch root")
    return entry


def fold(db, agent, root, summary, enabled):
    original(db, root)
    if not enabled:
        return bool(
            db.execute("DELETE FROM folds WHERE agent=? AND root=?", (agent, root)).rowcount
        )
    if summary is not None and storage.get(db, summary).root != root:
        raise Invalid("Choose a summary of this branch")
    return bool(
        db.execute(
            """
        INSERT INTO folds VALUES (?,?,?) ON CONFLICT(agent,root)
        DO UPDATE SET summary=excluded.summary WHERE summary IS NOT excluded.summary
    """,
            (agent, root, summary),
        ).rowcount
    )


def _branch(db, root, high):
    """Primary descendants only. Iteration in revision order always sees parents first."""
    return db.execute(
        """
        WITH RECURSIVE branch(id) AS (
            VALUES(?) UNION ALL
            SELECT e.id FROM entries e JOIN branch b ON e.parent=b.id WHERE e.revision<=?
        )
        SELECT e.id, e.revision, e.parent FROM branch b JOIN entries e ON b.id=e.id
        ORDER BY e.revision""",
        (root, high),
    ).fetchall()


def _history(db, root, high):
    return db.execute(
        """SELECT id,author,through FROM entries WHERE root=? AND revision<=?
                         ORDER BY through DESC, revision DESC""",
        (root, high),
    )


def _previews(db, root, high, selected, branch):
    choices = []
    authors = set()
    for sid, author, cutoff in _history(db, root, high):
        if selected and selected != sid or author in authors:
            continue
        choices.append({"id": sid, "later": sum(row["revision"] > cutoff for row in branch)})
        authors.add(author)
        if selected or len(choices) == 2:
            break
    return choices


def _tree(db, kind, root, high, folds, pointers, recent):
    target = storage.get(db, root)
    if target.revision > high:
        raise NotFound(f"{root} was not published at v{high}. Refresh the view")
    if target.kind == "summary":
        if kind != "open":
            raise Invalid("A summary cannot be a branch root")
        return [{"id": root}]
    rows = []
    visible = set()
    if kind == "open":
        entries = db.execute(
            """SELECT id,parent FROM entries WHERE (id=? OR parent=?) AND revision<=?
               ORDER BY revision""",
            (root, root, high),
        )
    else:
        entries = _branch(db, root, high)
    for entry in entries:
        id = entry["id"]
        if id != root and entry["parent"] not in visible:
            continue
        row = {"id": id}
        if id in folds:
            branch = _branch(db, id, high)
            members = {child["id"] for child in branch}
            row.update(
                collapsed=True,
                replies=len(branch) - 1,
                previews=_previews(db, id, high, folds[id], branch),
            )
            for target_id in pointers:
                if target_id in members and target_id != id:
                    row["pointer"] = target_id
                    break
        else:
            visible.add(id)
        rows.append(row)
    if recent:
        rows.reverse()
    return rows


def _fold(text):
    return unicodedata.normalize("NFC", unicodedata.normalize("NFC", text).casefold())


def _source_offset(text, position):
    # Folded positions can drift arbitrarily far from the original after e.g. ß.
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi) // 2
        if len(_fold(text[:mid])) <= position:
            lo = mid + 1
        else:
            hi = mid
    return max(0, lo - 1)


def _search(db, args, high):
    query = args["query"]
    storage._text(query, "search query")
    allowed = None
    if args["root"] is not None:
        root = original(db, args["root"]).id
        allowed = {r["id"] for r in _branch(db, root, high)}
    folded = _fold(query)
    parts = folded.split()
    terms = set(parts) if len(parts) > 1 and all(p.isalnum() for p in parts) else set()
    groups: dict[str, list[dict]] = {"exact": [], "folded": [], "words": []}
    for row in db.execute(
        """SELECT id,root,title,body FROM entries
                              WHERE revision<=? AND (? OR kind!='summary')
                              ORDER BY revision DESC""",
        (high, args["include_summaries"]),
    ):
        if allowed is not None and (row["root"] or row["id"]) not in allowed:
            continue
        fields = [("title", row["title"] or ""), ("body", row["body"])]
        matches = []
        for field, value in fields:
            if query in value:
                matches.append((0, "exact", field, value.index(query)))
                break
            if args["exact"]:
                continue
            norm = _fold(value)
            if folded in norm:
                matches.append((1, "folded", field, _source_offset(value, norm.index(folded))))
            elif (
                terms
                and all(t in norm for t in terms)
                and terms.issubset(re.findall(r"[^\W_]+", norm))
            ):
                first = min(norm.index(t) for t in terms)
                matches.append((2, "words", field, _source_offset(value, first)))
        if matches:
            _, label, field, pos = min(matches)
            groups[label].append(dict(id=row["id"], match=label, field=field, pos=pos))
    return groups["exact"] + groups["folded"] + groups["words"]


def select(db, agent, state):
    """Return compact row descriptors. Selections are frozen for the browse session."""
    kind, args, high = state["kind"], state["args"], state["high"]
    if kind in ("home", "top", "new"):
        return ranking.order(db, agent, kind)
    if kind == "search":
        return _search(db, args, high)
    if kind in ("open", "branch"):
        root = args["id"] if kind == "open" else args["root"]
        pointers = state["chosen"] + [id for id, _ in state["marks"]]
        return _tree(db, kind, root, high, state["folds"], pointers, args.get("recent", False))
    if kind == "references":
        target = storage.get(db, args["id"])
        if args["incoming"]:
            return [
                {"id": r[0]}
                for r in db.execute(
                    """
                SELECT DISTINCT e.id FROM links l JOIN entries e ON l.src=e.id
                WHERE l.dest=? AND e.revision<=? ORDER BY e.revision""",
                    (target.id, high),
                )
            ]
        return [{"id": id} for id in dict.fromkeys(target.refs + target.sources)]
    if kind == "later":
        summary = storage.get(db, args["summary"])
        if summary.kind != "summary":
            raise Invalid("Expected a summary ID")
        return [
            {"id": r["id"]}
            for r in _branch(db, summary.root, high)
            if r["revision"] > summary.through
        ]
    root = original(db, args["root"])
    if kind == "history":
        return [{"id": r["id"]} for r in _history(db, root.id, high)]
    if kind == "recommendations":
        within = {r["id"] for r in _branch(db, root.id, high)}
        return [{"id": id, "marks": n} for id, n in state["marks"] if id in within]
    raise Invalid("Unknown page")
