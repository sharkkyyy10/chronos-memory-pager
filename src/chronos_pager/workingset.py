"""Denning's working set W(t, Δ): the pages used in the last Δ steps decide what stays in context."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Final

from chronos_pager.pages import Page

EVICTIONS: Final = ("working_set", "lru", "recency")


@dataclass(slots=True)
class WorkingSet:
    """Resident pages, each with the steps at which it was used."""

    window: int = 50
    half_life: float = 25.0
    policy: str = "working_set"
    """The two alternatives, for comparison: least recently used, and oldest page first."""
    uses: dict[int, list[int]] = field(default_factory=dict)
    pins: set[int] = field(default_factory=set)

    def __contains__(self, page_id: int) -> bool:
        return page_id in self.uses

    def use(self, page_id: int, t: int) -> None:
        """Record a use at step ``t``; a page that was not resident becomes so."""
        steps = self.uses.setdefault(page_id, [])
        if self.policy != "working_set":
            steps[:] = [t]
        elif not steps or steps[-1] != t:
            steps.append(t)

    def drop(self, page_id: int) -> None:
        self.uses.pop(page_id, None)
        self.pins.discard(page_id)

    def score(self, page_id: int, t: int) -> float:
        """Uses within the window, times a decay that halves every ``half_life`` steps since the last one."""
        steps = [s for s in self.uses[page_id] if s > t - self.window]
        return len(steps) * 0.5 ** ((t - steps[-1]) / self.half_life) if steps else 0.0

    def _worth(self, page_id: int, t: int) -> float:
        if self.policy == "lru":
            return self.uses[page_id][-1]
        return self.score(page_id, t) if self.policy == "working_set" else 0.0

    def expire(self, t: int) -> list[int]:
        """Drop pages without a use in the window, except pinned ones. Returns what was dropped."""
        if self.policy != "working_set":
            return []
        for page_id, steps in self.uses.items():
            self.uses[page_id] = [s for s in steps if s > t - self.window]
        gone = [p for p, steps in self.uses.items() if not steps and p not in self.pins]
        for page_id in gone:
            self.drop(page_id)
        return gone

    def fit(
        self, sizes: Mapping[int, int], budget: int, t: int, pages: Mapping[int, Page], fetched: Sequence[int]
    ) -> list[int]:
        """Evict until ``sizes`` add up to at most ``budget``.

        The least valuable goes first, then the oldest page. Pages in ``fetched`` (best first) go only when
        nothing else is left, worst first. Pinned pages never go.
        """
        total = sum(sizes[p] for p in self.uses)
        if total <= budget:
            return []
        rank = {page_id: len(fetched) - i for i, page_id in enumerate(fetched)}
        order = sorted(
            (p for p in self.uses if p not in self.pins),
            key=lambda p: (rank.get(p, 0), self._worth(p, t), pages[p].order),
        )
        gone = []
        for page_id in order:
            if total <= budget:
                break
            total -= sizes[page_id]
            self.drop(page_id)
            gone.append(page_id)
        return gone
