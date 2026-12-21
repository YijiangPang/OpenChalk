"""Deterministic rendering, pagination and navigation probes. Python 3.10+.
Run with python probe.py. Reports UTF-8 bytes and exact IDs, never tokens.
"""
from contextlib import closing
from dataclasses import dataclass
import json
from pathlib import Path
from sqlite3 import connect
from tempfile import TemporaryDirectory


@dataclass(frozen=True)
class Row:
    thread: str
    title: str
    opening: str
    target: str = ""
    excerpt: str = ""
    others: int = 0


ROWS = (
    Row("T1", "Does storage explain the slowdown?", "The disk stalled during setup.",
        "R99", "The new timer includes compilation.", 1),
    Row("T2", "GPU clock at the first batch", "Could low clocks affect the first step?"),
    Row("T3", "Old and new per-step timing", "Are the recorded steps comparable?",
        "R12", "Both versions need 100 seconds for 1,000 steps."),
    Row("T4", "Which binary ran on node 5?", "Compare build identifiers across hosts."),
    Row("T5", "JIT warm-up and the profiler", "The report covers three traces."),
    Row("T6", "重跑时缓存是否清空？", "清空缓存后，第二次运行仍然慢了 18%。"),
    Row("T7", "Variance across warm restarts", "Inspect the spread over five repeats.",
        "R34", "The standard deviation is below 0.5 seconds."),
    Row("T8", "Independent timing trace", "Check the boundaries before pooling results.",
        "R60", "Compilation accounts for 18 seconds."),
    Row("T9", "Profiler synchronization", "Do we include gpu.synchronize()?"),
    Row("T10", "Estimate Δt = t₂ − t₁", "Use elapsed times from the same host."),
    Row("T11", "Memory use in the new build", "Peak allocation increased by 0.4 GB."),
    Row("T12", "Driver patch and power limits", "Both hosts use the same driver release."),
)
MODES = ("titles", "opening_excerpts", "reply_ids", "reply_quotes", "ids_then_quotes")
BUDGETS = (256, 384, 512, 600, 1024)
HEAD = "Home · Why did the benchmark slow down? · v112"
FOOT = "Open ID | Recommendations T | New | Refresh"
NEXT = " | Next"


def size(s):
    return len(s.encode("utf-8"))


def row_text(row, mode, quote=False):
    label = f"{row.thread} {row.title}"
    if mode == "opening_excerpts":
        return f"{label}\n  {row.opening}"
    if mode != "titles" and row.target:
        label += " > " + row.target
        if row.others:
            label += f" (+{row.others})"
        if mode == "reply_quotes" or quote:
            return f"{label}\n  {row.excerpt}"
    return label


def render(rows, mode, budget):
    """Fit complete rows in order. Optional quotes consume only slack."""
    def screen(n, quotes):
        lines = [HEAD]
        for row in rows[:n]:
            lines.append(row_text(row, mode, row.thread in quotes))
        lines.append(FOOT + (NEXT if n < len(rows) else ""))
        return "\n".join(lines)
    fit = 0
    for n in range(1, len(rows)+1):
        if size(screen(n, set())) <= budget:
            fit = n
    if fit == 0:
        raise ValueError("cannot fit a row with controls")
    selected = rows[:fit]
    quotes = set()
    if mode == "ids_then_quotes":
        for row in selected:
            trial = quotes | {row.thread}
            if row.target and size(screen(fit, trial)) <= budget:
                quotes = trial
    text = screen(fit, quotes)
    assert size(text) <= budget
    assert (" | Next" in text) == (fit < len(rows))
    return selected, text


def pages():
    report = {}
    for budget in BUDGETS:
        report[str(budget)] = {}
        for mode in MODES:
            stats = dict(first_threads=0, first_reply_ids=0, first_reply_quotes=0,
                         first_R99_id=0, first_R99_quote=0, pages=0, total_bytes=0)
            for slot in range(len(ROWS)):
                ordered = ROWS[slot:]+ROWS[:slot]
                seen = []
                while len(seen) < len(ordered):
                    selected, text = render(ordered[len(seen):], mode, budget)
                    if not seen:
                        stats["first_threads"] += len(selected)
                        stats["first_reply_ids"] += sum(r.target in text for r in ROWS if r.target)
                        stats["first_reply_quotes"] += sum(r.excerpt in text for r in ROWS if r.target)
                        stats["first_R99_id"] += int("R99" in text)
                        stats["first_R99_quote"] += int(ROWS[0].excerpt in text)
                    seen += list(selected)
                    stats["pages"] += 1
                    stats["total_bytes"] += size(text)
                assert tuple(seen) == ordered
            report[str(budget)][mode] = stats
        for key in ("first_threads","first_reply_ids","first_R99_id","pages"):
            assert report[str(budget)]["reply_ids"][key] == report[str(budget)]["ids_then_quotes"][key]
    try:
        render(ROWS, "titles", 32)
        raise AssertionError("undersized page accepted")
    except ValueError:
        pass
    return report


def moving_order():
    """Move exactly one thread through each rank pair and vary the page boundary.
    Scores of all other threads stay fixed. This isolates mutable-key effects.
    """
    base = tuple(range(1, 13))
    old = {i: 2*i for i in base}  # smaller rank keys come first
    trials = 0
    methods = {m: dict(omissions=0, duplicates=0, any_error=0)
               for m in ("live_offset", "live_keyset", "frozen_order")}
    for item in base:
        for goal in base:
            if goal == item:
                continue
            new = old.copy()
            new[item] = 2*goal + (-1 if goal < item else 1)
            now = tuple(sorted(base, key=new.get))
            assert now[goal-1] == item
            for k in range(1, len(base)):
                trials += 1
                boundary = old[base[k-1]]
                suffixes = dict(live_offset=now[k:],
                                live_keyset=tuple(x for x in now if new[x]>boundary),
                                frozen_order=base[k:])
                for m, tail in suffixes.items():
                    read = base[:k] + tail
                    missing = bool(set(base)-set(read))
                    duplicate = len(set(read)) < len(read)
                    methods[m]["omissions"] += int(missing)
                    methods[m]["duplicates"] += int(duplicate)
                    methods[m]["any_error"] += int(missing or duplicate)
    assert trials == 1452 and methods["frozen_order"]["any_error"] == 0
    assert methods["live_offset"]["any_error"] == 572
    assert methods["live_keyset"]["omissions"] == 286
    assert methods["live_keyset"]["duplicates"] == 341
    return dict(trials=trials, methods=methods)


def navigation():
    """Two connections. A writer commits after a reader has left its read transaction."""
    with TemporaryDirectory() as d:
        path = Path(d) / "discussion.db"
        with closing(connect(path)) as reader, closing(connect(path)) as writer:
            reader.executescript("""
              CREATE TABLE entries(id TEXT PRIMARY KEY, parent TEXT, body TEXT, rev INTEGER UNIQUE);
              CREATE TABLE marks(t TEXT, target TEXT, rev INTEGER UNIQUE);
              INSERT INTO entries VALUES ('T1',NULL,'Does storage explain the slowdown?',1);
              INSERT INTO entries VALUES ('R2','T1','The disk stalled during setup.',2);
              INSERT INTO entries VALUES ('R99','R2','The new timer includes compilation.',99);
              INSERT INTO entries VALUES ('S1','R2','The group suspects storage.',100);
              INSERT INTO marks VALUES ('T1','R99',112);
            """)
            def snapshot():
                reader.execute("BEGIN")
                try:
                    rev, ptr = reader.execute("SELECT rev,target FROM marks ORDER BY rev DESC LIMIT 1").fetchone()
                    bodies = dict((r[0],r[1:]) for r in reader.execute(
                        "SELECT id,parent,body FROM entries WHERE rev<=?",(rev,)))
                    return rev, ptr, bodies
                finally:
                    reader.commit()
            def branch(snap, folded):
                v, ptr, bodies = snap
                parent = bodies[ptr][0]
                head = f"T1 · v{v} · recommended {ptr}\n{parent} {bodies[parent][1]}"
                if parent in folded:
                    return f"{head}\nS1 {bodies['S1'][1]}\nOpen {ptr} | Expand {parent} | Back"
                children = sorted(f"{i} {body}" for i,(p,body) in bodies.items()
                                  if p==parent and i.startswith("R"))
                return "\n".join([head]+children+[f"Collapse {parent} | Back"])
            def open_source(snap):
                v, ptr, bodies = snap
                parent, body = bodies[ptr]
                return f"T1 · v{v}\n{parent} {bodies[parent][1]}\n{ptr} {body}\nBack"
            frozen = snapshot()
            folded_a = {"R2"}
            folded_b = set()
            home = render(ROWS,"ids_then_quotes",256)[1]
            collapsed = branch(frozen,folded_a)
            expanded = branch(frozen,folded_b)
            assert ROWS[0].excerpt not in collapsed and ROWS[0].excerpt in expanded
            history = [home, collapsed]
            assert "R99" in home and not reader.in_transaction
            with writer:
                writer.execute("INSERT INTO entries VALUES ('R110','R2','Run 4 used a new host.',113)")
                writer.execute("INSERT INTO marks VALUES ('T1','R110',114)")
            fresh = snapshot()
            source = open_source(frozen)
            history.append(source)
            assert "R2 The disk" in source and "R99 The new" in source
            assert "R110" not in source and "R110" in open_source(fresh)
            history.pop()
            assert history[-1] == branch(frozen,folded_a) == collapsed
            folded_a.remove("R2")
            assert branch(frozen,folded_a) == expanded
            folded_a.add("R2")
            assert branch(frozen,folded_a) == collapsed and branch(frozen,folded_b) == expanded
            history.pop()
            assert history[-1] == home and frozen[1] != fresh[1]
            return {"saved_pointer":frozen[1],"fresh_pointer":fresh[1],
                    "home":home,"folded":collapsed,"expanded":expanded,"original":source}


def chunks():
    # Test a long, mixed-language original containing combining marks and code.
    source = ("试验 Δt = t₂ − t₁;  诊断 ⚙️  e\u0301\n" + "  result = f(x)  # only if x > 0\n")*50
    limit = 127
    parts = []
    part = ""
    for c in source:
        if size(part+c) > limit:
            parts.append(part)
            part = ""
        part += c
    if part:
        parts.append(part)
    assert all(0 < size(t) <= limit for t in parts)
    assert "".join(parts).encode("utf8") == source.encode("utf8")
    return dict(bytes=size(source), characters=len(source), payload_limit=limit, chunks=len(parts))


if __name__ == "__main__":
    result = dict(layout_totals_over_12_rotations=pages(),rank_edits=moving_order(),
                  navigation=navigation(),utf8_chunks=chunks())
    print(json.dumps(result, ensure_ascii=False, indent=2, sort_keys=True))
