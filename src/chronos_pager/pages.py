"""Memory pages: what they hold, how they are counted, ordered and packed."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Final

import msgpack
import numpy as np
import numpy.typing as npt
import zstandard

from chronos_pager.embed import embed

KINDS: Final = ("fact", "event", "summary")
_TOKEN: Final = re.compile(r"\w+|[^\w\s]")

Key = tuple[str, str]
"""What a fact is about: (entity, attribute), both lower case."""


def count_tokens(text: str) -> int:
    """Words and punctuation marks. A stand-in for a model's tokenizer that needs no vocabulary."""
    return len(_TOKEN.findall(text))


def fact_key(entity: str, attribute: str) -> Key:
    return entity.lower(), attribute.lower()


@dataclass(frozen=True, slots=True)
class Line:
    """One sentence copied into a summary, with its time and the fact it states, if any."""

    text: str
    t: int
    key: Key | None = None
    value: str | None = None

    def render(self) -> str:
        return f"@{self.t} {self.text}"


@dataclass(frozen=True, slots=True)
class Body:
    """The content of a page. It never changes; editing a page means writing a new one."""

    kind: str
    text: str
    entities: tuple[str, ...]
    created: int
    attribute: str | None = None
    value: str | None = None
    lines: tuple[Line, ...] = ()

    def __post_init__(self) -> None:
        if self.kind not in KINDS:
            raise ValueError(f"unknown page kind {self.kind!r}")
        if self.attribute is not None and not self.entities:
            raise ValueError("a page with an attribute needs an entity")

    @property
    def key(self) -> Key | None:
        return None if self.attribute is None else fact_key(self.entities[0], self.attribute)


@dataclass(slots=True, eq=False)
class Page:
    """A stored page: its body, what is computed from it, and its bookkeeping."""

    id: int
    epoch: int
    body: Body
    tokens: int
    embedding: npt.NDArray[np.float32] = field(repr=False)
    last_access: int
    refcount: int = 1
    cow_parent: int | None = None
    sources: tuple[int, ...] = ()
    line_tokens: tuple[int, ...] = field(init=False)

    def __post_init__(self) -> None:
        self.line_tokens = tuple(count_tokens(line.render()) for line in self.body.lines)

    @property
    def derived(self) -> bool:
        return bool(self.sources)

    @property
    def created(self) -> int:
        return self.body.created

    @property
    def kind(self) -> str:
        return self.body.kind

    @property
    def text(self) -> str:
        return self.body.text

    @property
    def entities(self) -> tuple[str, ...]:
        return self.body.entities

    @property
    def order(self) -> tuple[int, int, bool, tuple[int, ...]]:
        """Newest last. Ties go by when raw pages were written, never by when a derived page was, so that
        leaving a page out or sleeping again does not reorder the others."""
        return self.created, KINDS.index(self.kind), self.derived, self.sources or (self.id,)


def render(body: Body) -> str:
    """The page as shown in context. Raw pages carry their time, summaries one time per line."""
    return body.text if body.kind == "summary" else f"@{body.created} {body.text}"


def summary_text(title: str, lines: tuple[Line, ...]) -> str:
    return "\n".join([title, *(line.render() for line in lines)])


def pack(body: Body) -> bytes:
    """msgpack, then zstd. The embedding is recomputed on load, since it is a pure function of the text."""
    row = [
        body.kind,
        body.text,
        body.entities,
        body.created,
        body.attribute,
        body.value,
        [(x.text, x.t, x.key, x.value) for x in body.lines],
    ]
    return zstandard.ZstdCompressor(level=3).compress(msgpack.packb(row))


def unpack(blob: bytes) -> Body:
    row: list[Any] = msgpack.unpackb(zstandard.ZstdDecompressor().decompress(blob))
    kind, text, entities, created, attribute, value, lines = row
    return Body(
        kind,
        text,
        tuple(entities),
        created,
        attribute,
        value,
        tuple(Line(s, t, (key[0], key[1]) if key else None, v) for s, t, key, v in lines),
    )


def make_page(page_id: int, epoch: int, body: Body, sources: tuple[int, ...] = ()) -> Page:
    return Page(
        id=page_id,
        epoch=epoch,
        body=body,
        tokens=count_tokens(render(body)),
        embedding=embed(body.text),
        last_access=body.created,
        sources=sources,
    )
