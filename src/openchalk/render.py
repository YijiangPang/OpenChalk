"""Budget the actual model-visible string, including navigation and attribution."""

import json
from dataclasses import replace

from . import storage
from .errors import BudgetError, Invalid
from .models import Item


def _count(n, unit, plural=None):
    return f"{n} {unit if n == 1 else plural or unit + 's'}"


# Escape terminal C1 controls, line separators and bidirectional overrides.
_ESCAPES = {
    n: f"\\u{n:04x}" for n in (*range(0x7F, 0xA0), *range(0x2028, 0x202F), *range(0x2066, 0x206A))
}


def quote(value):
    """Keep even pasted commands and control characters in one quoted row."""
    return json.dumps(value, ensure_ascii=False).translate(_ESCAPES)


def _item(entry, row):
    return Item(
        entry.id,
        entry.revision,
        entry.author,
        entry.kind,
        entry.thread,
        entry.parent,
        entry.root,
        entry.through,
        refs=entry.refs,
        sources=entry.sources,
        **{
            k: row[k]
            for k in (
                "breadth",
                "pointer",
                "alternatives",
                "marks",
                "match",
                "collapsed",
                "replies",
                "later",
            )
            if k in row
        },
    )


class _Line:
    """One required address, followed by optional links and a quoted excerpt."""

    def __init__(self, db, row, kind, counts=False, role=""):
        e = storage.get(db, row["id"])
        self.item = _item(e, row)
        self.children = []
        self.links = e.sources + e.refs if kind not in ("home", "top", "new") else ()
        self.shown = 0
        self.prefix = f"{role}{e.id} @{e.author}"
        if e.parent:
            self.prefix += f" <{e.parent}"
            if e.parent != e.thread:
                self.prefix += f" in {e.thread}"
        if e.root:
            self.prefix += f" for {e.root} through v{e.through}"
        if row.get("collapsed"):
            self.prefix += f" [collapsed {_count(row['replies'], 'reply', 'replies')}]"
        if row.get("pointer"):
            self.prefix += " > " + row["pointer"]
            if row.get("alternatives"):
                self.prefix += f" (+{row['alternatives']})"
        if counts and "breadth" in row:
            self.prefix += f" [{_count(row['breadth'], 'agent')}]"
        if "marks" in row:
            self.prefix += f" [{_count(row['marks'], 'mark')}]"
        if "later" in row:
            self.prefix += f" [{row['later']} later]"
        if "match" in row:
            self.prefix += " " + row["match"]
        if kind in ("home", "top", "new"):
            value = e.title or ""
        elif "field" in row:
            value = getattr(e, row["field"])
        else:
            value = " — ".join(v for v in (e.title, e.body) if v)
        self.pos = max(0, row.get("pos", 0) - 12)
        self.value = value[self.pos :]
        self.length = 0

    def text(self):
        out = self.prefix
        if self.shown:
            out += " cites " + ",".join(self.links[: self.shown])
        if self.shown < len(self.links):
            out += f" +{_count(len(self.links) - self.shown, 'link')}"
        if self.length:
            out += " " + ("…" if self.pos else "") + quote(self.value[: self.length])
        if self.length < len(self.value):
            out += "…"
        return out + "".join("\n  " + child.text() for child in self.children)

    def finish(self):
        return replace(
            self.item,
            excerpt=self.value[: self.length],
            truncated=bool(self.pos or self.length < len(self.value)),
            previews=tuple(child.finish() for child in self.children),
        )


def _heading(kind, args, high):
    name = kind.capitalize()
    if kind == "references" and args["incoming"]:
        name = "Backlinks"
    if kind == "search":
        name += " all" if args["include_summaries"] else " originals"
    scope = args.get("id") or args.get("root") or args.get("summary")
    if scope:
        name += " " + scope
    return f"{name} v{high}"


def _actions(kind, more, back, collapsed):
    if kind in ("home", "top", "new"):
        actions = "Open ID | Recommendations T | New"
    elif collapsed:
        actions = "Open ID | Later S | History | Expand"
    elif kind == "summary":
        actions = "Source | References | Later | History"
    elif kind == "open":
        actions = "Source | References | Reply | Recommend"
    elif kind == "history":
        actions = "Open ID | Later S | Expand"
    elif kind == "source":
        actions = "Open ID"
    else:
        actions = "Open ID | Source"
    if back:
        actions += " | Back"
    if more:
        actions += " | Next"
    return actions + " | Refresh"


def _largest(lo, hi, fits):
    """Conservative even with a non-monotonic tokenizer. Only return tested lengths."""
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if fits(mid):
            lo = mid
        else:
            hi = mid - 1
    return lo


def render(db, state, rows, budget, measure, unit, back):
    kind, args = state["kind"], state["args"]
    heading = _heading(kind, args, state["high"])
    controls = kind
    lines: list[_Line] = []
    parent = None
    if kind == "open":
        entry = storage.get(db, args["id"])
        if entry.kind == "summary":
            controls = "summary"
        if entry.parent:
            parent = _Line(db, {"id": entry.parent}, kind, role="Parent ")
        if entry.id != entry.thread:
            heading += " in " + entry.thread
    empty = "No lexical matches. Try an ID or different wording." if kind == "search" else "(empty)"
    limit = args["limit"]

    def screen():
        actions = _actions(
            controls, len(lines) < len(rows), back, any(line.item.collapsed for line in lines)
        )
        body = [line.text() for line in lines] or [empty]
        if parent:
            body.insert(0, parent.text())
        return "\n".join([heading, *body, actions])

    # Address first. A pointer and its thread are one indivisible row. Count
    # UTF-8 rows incrementally, but give a tokenizer the complete string.
    fixed = measure(heading + "\n") if unit == "bytes" else 0
    if parent and unit == "bytes":
        fixed += measure(parent.text() + "\n")
    collapsed = False
    for row in rows[:limit]:
        line = _Line(db, row, kind, args.get("counts", False))
        lines.append(line)
        if unit == "bytes":
            fixed += measure(line.text() + "\n")
            collapsed |= line.item.collapsed
            size = fixed + measure(_actions(controls, len(lines) < len(rows), back, collapsed))
        else:
            size = measure(screen())
        if size > budget:
            lines.pop()
            if not lines:
                raise BudgetError(size, unit)
            break
    used = measure(screen())
    if used > budget:
        raise BudgetError(used, unit)

    for line, row in zip(lines, rows, strict=False):
        for preview in row.get("previews", ()):
            child = _Line(db, preview, kind)
            line.children.append(child)
            cost = used + measure("\n  " + child.text()) if unit == "bytes" else measure(screen())
            if cost > budget:
                line.children.pop()
                break
            used = cost

    # The page title and literal query are data too. Keep them only when they fit.
    label = None
    if kind in ("home", "top", "new"):
        label = storage.info(db)["title"]
    elif kind == "search":
        label = args["query"]
    if label:
        title = " " + quote(label[:64]) + ("…" if len(label) > 64 else "")
        original = heading
        heading += title
        if measure(screen()) > budget:
            heading = original
        used = measure(screen())

    def fill(line, attribute, end, allowance):
        nonlocal used
        start = getattr(line, attribute)
        if start == end:
            return
        # Byte costs add across rows. Token counts often do not.
        other = used - measure(line.text()) if unit == "bytes" else 0

        def size():
            return other + measure(line.text()) if unit == "bytes" else measure(screen())

        def fits(n):
            setattr(line, attribute, n)
            return size() <= allowance

        # Removing a trailing omission marker can make the complete line shorter.
        if not fits(end):
            setattr(line, attribute, _largest(start, end - 1, fits))
        used = size()

    all_lines = [part for line in lines for part in (line, *line.children)]
    if parent:
        all_lines.insert(1, parent)
    for line in all_lines:
        fill(line, "shown", len(line.links), budget)

    # Split spare space across rows first, then use any leftover capacity.
    for fair in (True, False):
        for i, line in enumerate(all_lines):
            allowance = used + (budget - used) // (len(all_lines) - i) if fair else budget
            end = len(line.value)
            if unit == "bytes":
                end = min(end, line.length + allowance - used + 3)
            fill(line, "length", end, allowance)
    text = screen()
    size = measure(text)
    if size > budget:
        raise BudgetError(size, unit)
    return dict(
        text=text, items=tuple(line.finish() for line in lines), has_next=len(lines) < len(rows)
    )


def source(db, state, offset, budget, measure, unit, back):
    """Offsets are code points in the original field, before escaping for display."""
    args = state["args"]
    entry = storage.get(db, args["id"])
    field = args["field"]
    if field not in ("body", "title") or (field == "title" and entry.title is None):
        raise Invalid("Select body, or title for a thread")
    value = getattr(entry, field)
    if type(offset) is not int or not 0 <= offset <= len(value):
        raise Invalid("Offset outside the original field")

    def screen(stop):
        header = f"Source {entry.id} @{entry.author} {field}[{offset}:{stop}] v{state['high']}"
        return "\n".join(
            (header, quote(value[offset:stop]), _actions("source", stop < len(value), back, False))
        )

    def fits(stop):
        return measure(screen(stop)) <= budget

    end = len(value)
    if unit == "bytes":
        end = min(end, offset + budget)
    minimum = min(offset + 1, len(value))
    if fits(end) and end >= minimum:
        stop = end
    elif not fits(minimum):
        raise BudgetError(measure(screen(minimum)), unit)
    else:
        stop = _largest(minimum, end, fits)
        # Prefer a nearby line break for code when there is room to do so.
        newline = value.rfind("\n", (offset + stop) // 2, stop)
        if stop < len(value) and newline >= offset and fits(newline + 1):
            stop = newline + 1
    chunk = value[offset:stop]
    item = replace(_item(entry, {}), excerpt=chunk, truncated=bool(offset or stop < len(value)))
    return dict(
        text=screen(stop),
        items=(item,),
        has_next=stop < len(value),
        offset=offset,
        next_offset=stop if stop < len(value) else None,
        chunk=chunk,
    )
