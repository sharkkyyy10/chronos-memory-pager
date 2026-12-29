"""Erasure receipts: a hash chain in which every entry commits to all entries before it."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from hashlib import sha256
from typing import Final

GENESIS: Final = "0" * 64


@dataclass(frozen=True, slots=True)
class Receipt:
    """What one erasure destroyed: pages, and the key wraps (derived, source) that went with them."""

    prev: str
    pages: tuple[int, ...]
    wraps: tuple[tuple[int, int], ...]
    t: int
    hash: str


@dataclass(frozen=True, slots=True)
class Verdict:
    """The outcome of checking one erasure."""

    page: int
    pages: tuple[int, ...]
    """The page and everything derived from it or copied from it."""
    keys_tried: int
    problems: tuple[str, ...]

    @property
    def ok(self) -> bool:
        return not self.problems


def _hash(prev: str, pages: tuple[int, ...], wraps: tuple[tuple[int, int], ...], t: int) -> str:
    # JSON keeps the parts apart: plain concatenation would let "1, 23" pass for "12, 3".
    return sha256(prev.encode() + json.dumps([pages, wraps, t], separators=(",", ":")).encode()).hexdigest()


def issue(prev: str, pages: Iterable[int], wraps: Iterable[tuple[int, int]], t: int) -> Receipt:
    pages, wraps = tuple(sorted(pages)), tuple(sorted(wraps))
    return Receipt(prev, pages, wraps, t, _hash(prev, pages, wraps, t))


def chain_is_intact(receipts: Iterable[Receipt], head: str | None = None) -> bool:
    """Whether every receipt matches its hash and its predecessor, and the last one is ``head``, if given.

    The chain is not signed. Someone who can rewrite the whole database can also rewrite the whole chain,
    unless you keep a copy of the head elsewhere and pass it here.
    """
    prev = GENESIS
    for r in receipts:
        if r.prev != prev or r.hash != _hash(r.prev, r.pages, r.wraps, r.t):
            return False
        prev = r.hash
    return head is None or prev == head
