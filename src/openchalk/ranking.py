"""Distinct-agent priority and the separate, group-wide first-display queue."""

from collections import defaultdict

from . import storage
from .errors import Invalid


def mark(db, agent, target, enabled):
    entry = storage.get(db, target)
    if entry.kind == "summary" or entry.author == agent:
        raise Invalid("Only a peer's thread or reply can be recommended")
    if enabled:
        if db.execute("SELECT 1 FROM marks WHERE agent=? AND target=?", (agent, target)).fetchone():
            return False
        tick = storage.action(db)
        db.execute("INSERT INTO marks VALUES(?,?,?)", (agent, target, tick))
        if entry.parent:
            db.execute(
                """INSERT OR IGNORE INTO exposure(target,initiator,action)
                          VALUES(?,?,?)""",
                (target, agent, tick),
            )
        return True

    removed = db.execute("DELETE FROM marks WHERE agent=? AND target=?", (agent, target))
    if not removed.rowcount:
        return False
    db.execute(
        """DELETE FROM exposure WHERE target=? AND served=0
                  AND NOT EXISTS(SELECT 1 FROM marks WHERE target=?)""",
        (target, target),
    )
    return True


def order(db, agent, kind):
    """Produce a compact snapshot, including pointers for rows beyond page one."""
    roots = db.execute("""
        WITH priority AS (
            SELECT e.thread, count(DISTINCT m.agent) AS breadth, max(m.action) AS latest
            FROM marks m JOIN entries e ON m.target=e.id GROUP BY e.thread
        )
        SELECT t.id, coalesce(p.breadth,0) AS breadth, t.action, t.author, x.served
        FROM entries t LEFT JOIN priority p ON p.thread=t.id
        LEFT JOIN exposure x ON x.target=t.id WHERE t.kind='thread'
        ORDER BY breadth DESC, p.latest DESC, t.revision DESC, t.id
    """).fetchall()
    if kind == "new":
        roots.sort(key=lambda r: -r["action"])

    replies = defaultdict(list)
    due: dict[str, tuple[int, str]] = {}
    pending = []
    if kind == "home":
        pending = [
            (t["action"], t["id"]) for t in roots if t["author"] != agent and not t["served"]
        ]
    for row in db.execute("""
            SELECT e.thread,e.id,e.author,x.initiator,x.served,x.action
            FROM entries e JOIN marks m ON m.target=e.id
            JOIN exposure x ON x.target=e.id WHERE e.kind='reply'
            GROUP BY e.id ORDER BY max(m.action) DESC"""):
        root = row["thread"]
        replies[root].append(row["id"])
        if kind == "home" and not row["served"] and agent not in (row["author"], row["initiator"]):
            action = row["action"]
            pending.append((action, root))
            if root not in due or action < due[root][0]:
                due[root] = (action, row["id"])

    ranked = {}
    for thread in roots:
        root = thread["id"]
        item = {"id": root, "breadth": thread["breadth"]}
        if replies[root]:
            item.update(pointer=replies[root][0], alternatives=len(replies[root]) - 1)
        if root in due:
            item["activation"], item["pointer"] = due[root]
        ranked[root] = item
    if not pending:
        return list(ranked.values())
    ids = [next(iter(ranked)), *(root for _, root in sorted(pending)), *ranked]
    return [ranked[root] for root in dict.fromkeys(ids)]


def serve(db, agent, rows):
    """Called only for complete Home rows actually returned, under the selection lock."""
    for row in rows:
        db.execute(
            """INSERT OR IGNORE INTO exposure(target,action,served)
                      SELECT id, action, 1 FROM entries WHERE id=? AND author<>?""",
            (row["id"], agent),
        )
        if "activation" in row:
            # An old view cannot spend the opportunity of a newer reactivation.
            db.execute(
                """UPDATE exposure SET served=1
                          WHERE target=? AND action=? AND served=0
                          AND EXISTS(SELECT 1 FROM marks WHERE target=?)""",
                (row["pointer"], row["activation"], row["pointer"]),
            )
