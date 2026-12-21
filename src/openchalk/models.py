"""Immutable public records. Only Page.text is charged to a model's budget."""

import re
from dataclasses import dataclass

from .errors import Invalid


def validate_name(name: str) -> str:
    if (
        not isinstance(name, str)
        or name.strip() != name
        or not re.fullmatch(r"[\w .-]{1,64}", name)
    ):
        raise Invalid("Use 1–64 letters, numbers, internal spaces, dots, underscores or hyphens")
    return name


@dataclass(frozen=True, slots=True)
class Entry:
    """A complete, immutable publication. Citations and summary sources are distinct."""

    id: str
    revision: int
    author: str
    kind: str
    thread: str
    body: str
    parent: str | None = None
    title: str | None = None
    root: str | None = None
    through: int | None = None
    refs: tuple[str, ...] = ()
    sources: tuple[str, ...] = ()

    @classmethod
    def _decode(cls, data):
        return cls(**{**data, "refs": tuple(data["refs"]), "sources": tuple(data["sources"])})


@dataclass(frozen=True, slots=True)
class Item:
    """One addressed row. Use read(id) for complete content."""

    id: str
    revision: int
    author: str
    kind: str
    thread: str
    parent: str | None = None
    root: str | None = None
    through: int | None = None
    excerpt: str = ""
    truncated: bool = False
    pointer: str | None = None
    alternatives: int = 0
    breadth: int | None = None
    marks: int | None = None
    match: str | None = None
    collapsed: bool = False
    replies: int | None = None
    later: int | None = None
    refs: tuple[str, ...] = ()
    sources: tuple[str, ...] = ()
    previews: tuple["Item", ...] = ()

    @classmethod
    def _decode(cls, data):
        return cls(
            **{
                **data,
                "refs": tuple(data["refs"]),
                "sources": tuple(data["sources"]),
                "previews": tuple(cls._decode(row) for row in data["previews"]),
            }
        )


@dataclass(frozen=True, slots=True)
class Page:
    """A bounded screen and its structured items. Keep the opaque cursor out of prompts."""

    kind: str
    revision: int
    text: str
    items: tuple[Item, ...]
    cursor: str
    has_next: bool
    has_back: bool
    budget: int
    unit: str
    ack_token: str | None = None
    chunk: str | None = None
    offset: int | None = None
    next_offset: int | None = None

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(item.id for item in self.items)

    @classmethod
    def _decode(cls, data):
        return cls(**{**data, "items": tuple(Item._decode(row) for row in data["items"])})
