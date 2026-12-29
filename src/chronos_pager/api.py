"""The pager: write memories, step through queries, get back what belongs in context."""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Final

import numpy as np
import numpy.typing as npt

from chronos_pager.embed import cosine, embed
from chronos_pager.fault import TRIGGERS, Fault, Monitor
from chronos_pager.index import FlatIndex
from chronos_pager.pages import Body, Page
from chronos_pager.store import Store
from chronos_pager.workingset import EVICTIONS, WorkingSet

_WORD: Final = re.compile(r"\w+")
_NAME_WORDS: Final = 3


@dataclass(frozen=True, slots=True)
class Config:
    """How a pager behaves. The defaults are the method described in the README."""

    context_budget_tokens: int = 2000
    epoch_steps: int = 100
    window: int = 50
    half_life: float = 25.0
    top_k: int = 6
    min_score: float = 0.2
    """Hits below this score are not worth loading."""
    use_similarity: float = 0.35
    """A resident page counts as used when it is at least this similar to the query."""

    fault_k: float = 1.5
    triggers: tuple[str, ...] = ("uncertainty", "entity")
    eviction: str = "working_set"

    def __post_init__(self) -> None:
        if not set(self.triggers) <= set(TRIGGERS):
            raise ValueError(f"triggers must be among {TRIGGERS}")
        if self.eviction not in EVICTIONS:
            raise ValueError(f"eviction must be one of {EVICTIONS}")
        if min(self.context_budget_tokens, self.epoch_steps, self.window, self.top_k) < 1:
            raise ValueError("budget, epoch length, window and top_k must be positive")


@dataclass(frozen=True, slots=True)
class View:
    """A page as it appears in context."""

    page: Page
    text: str
    tokens: int


@dataclass(frozen=True, slots=True)
class Context:
    """What the host should put in front of the model at one step."""

    t: int
    views: tuple[View, ...]
    loaded: tuple[int, ...] = ()
    evicted: tuple[int, ...] = ()
    fault: Fault | None = None

    @property
    def tokens(self) -> int:
        return sum(v.tokens for v in self.views)

    @property
    def ids(self) -> tuple[int, ...]:
        return tuple(v.page.id for v in self.views)

    @property
    def loaded_tokens(self) -> int:
        """Tokens that were not in context before this step."""
        return sum(v.tokens for v in self.views if v.page.id in self.loaded)

    def text(self) -> str:
        return "\n".join(v.text for v in self.views)


class Pager:
    """The memory of one agent (one namespace)."""

    def __init__(
        self,
        path: str | Path | Store,
        namespace: str = "main",
        context_budget_tokens: int | None = None,
        config: Config | None = None,
    ) -> None:
        base = config or Config()
        if context_budget_tokens is not None:
            base = replace(base, context_budget_tokens=context_budget_tokens)
        self.config = base
        self.namespace = namespace
        self.store = path if isinstance(path, Store) else Store(path)
        self.t = 0
        self._hot = FlatIndex()
        self._ws = WorkingSet(base.window, base.half_life, base.eviction)
        self._monitor = Monitor(base.fault_k)
        for page_id in self.store.refs(namespace):
            self._hot.add(self.store.pages[page_id])
        self._restore(self.store.get_state(namespace))

    # -- state -----------------------------------------------------------------------------------------------

    def _restore(self, state: dict[str, Any] | None) -> None:
        if state is None:
            return
        if state["epoch_steps"] != self.config.epoch_steps:
            raise ValueError(f"this memory uses epochs of {state['epoch_steps']} steps")
        self.t = state["t"]
        self._ws.uses = {int(p): list(steps) for p, steps in state["uses"].items()}
        self._ws.pins = set(state["pins"])
        self._monitor.mean, self._monitor.variance = state["signal"]

    def _state(self) -> dict[str, Any]:
        return {
            "t": self.t,
            "epoch_steps": self.config.epoch_steps,
            "uses": self._ws.uses,
            "pins": sorted(self._ws.pins),
            "signal": [self._monitor.mean, self._monitor.variance],
        }

    def _save(self) -> None:
        self.store.put_state(self.namespace, self._state())

    def _advance(self, t: int | None) -> int:
        if t is not None:
            if t < self.t:
                raise ValueError(f"step {t} is before step {self.t}")
            self.t = t
        return self.t

    # -- reading ---------------------------------------------------------------------------------------------

    @property
    def pages(self) -> list[Page]:
        """Every page of this namespace, oldest first."""
        return sorted((self.store.pages[p] for p in self.store.refs(self.namespace)), key=lambda p: p.order)

    def _view(self, page: Page) -> View:
        return View(page, page.text, page.tokens)

    def resident(self) -> Context:
        """The current context, without taking a step."""
        return self._context((), (), None)

    def _context(self, loaded: Iterable[int], evicted: Iterable[int], fault: Fault | None) -> Context:
        pages = sorted((self.store.pages[p] for p in self._ws.uses), key=lambda p: p.order)
        return Context(self.t, tuple(self._view(p) for p in pages), tuple(loaded), tuple(evicted), fault)

    def entities_in(self, text: str) -> list[str]:
        """Names in ``text`` that some page of this namespace mentions, longest match first."""
        words = _WORD.findall(text.lower())
        found: list[str] = []
        i = 0
        while i < len(words):
            for size in range(min(_NAME_WORDS, len(words) - i), 0, -1):
                name = " ".join(words[i : i + size])
                if self._knows(name):
                    if name not in found:
                        found.append(name)
                    i += size - 1
                    break
            i += 1
        return found

    def _knows(self, name: str) -> bool:
        return bool(self._hot.known([name]))

    # -- writing ---------------------------------------------------------------------------------------------

    def write(
        self,
        text: str,
        kind: str = "event",
        entities: Sequence[str] = (),
        t: int | None = None,
        attribute: str | None = None,
        value: str | None = None,
    ) -> Page:
        """Store a memory. It starts out resident, because the host has just seen it."""
        if kind == "summary":
            raise ValueError("summaries are derived, not written")
        body = Body(kind, text, tuple(entities), self.t if t is None else t, attribute, value)
        t = self._advance(t)
        with self.store.transaction():
            page = self.store.insert(self.namespace, t // self.config.epoch_steps, body)
            self._hot.add(page)
            self._ws.use(page.id, t)
            self._fit(())
            self._save()
        return page

    def pin(self, page_id: int) -> None:
        """Keep a page in context until it is unpinned."""
        page = self.store.pages[page_id]
        if page_id not in self.store.refs(self.namespace):
            raise KeyError(page_id)
        pinned = sum(self._view(self.store.pages[p]).tokens for p in self._ws.pins - {page_id})
        if pinned + self._view(page).tokens > self.config.context_budget_tokens:
            raise ValueError("pinned pages would exceed the context budget")
        with self.store.transaction():
            self._ws.use(page_id, self.t)
            self._ws.pins.add(page_id)
            self._fit(())
            self._save()

    def unpin(self, page_id: int) -> None:
        self._ws.pins.discard(page_id)
        self._save()

    # -- stepping --------------------------------------------------------------------------------------------

    def step(self, query_text: str, uncertainty: float = 0.0, t: int | None = None) -> Context:
        """Advance to step ``t`` and return the context, after paging in what is missing if a fault fires.

        ``uncertainty`` is the host's own signal in [0, 1], for example the entropy of its next token.
        """
        if not 0.0 <= uncertainty <= 1.0:
            raise ValueError("uncertainty must be between 0 and 1")
        t = self._advance(t)
        vector = embed(query_text)
        entities = self.entities_in(query_text)
        before = set(self._ws.uses)
        with self.store.transaction():
            used = self._use_relevant(vector, entities, t)
            fault = self._fault(uncertainty, entities)
            fetched = self._fetch(vector, entities, t) if fault else []
            if fault and fault.reason == "always":
                for page_id in before - set(fetched) - self._ws.pins:
                    self._ws.drop(page_id)
            self._ws.expire(t)
            self._fit(fetched)
            after = set(self._ws.uses)
            self.store.touch(sorted((used | set(fetched)) & after), t)
            self._save()
        return self._context([p for p in fetched if p in after - before], sorted(before - after), fault)

    def _fault(self, uncertainty: float, entities: list[str]) -> Fault | None:
        limit = self._monitor.threshold
        spike = self._monitor.observe(uncertainty)
        triggers = self.config.triggers
        if "always" in triggers:
            return Fault("always", uncertainty, limit)
        if spike and "uncertainty" in triggers:
            return Fault("uncertainty", uncertainty, limit)
        if "entity" in triggers:
            here = {e.lower() for p in self._ws.uses for e in self.store.pages[p].entities}
            if any(e not in here for e in entities):
                return Fault("entity", uncertainty, limit)
        return None

    def _use_relevant(self, vector: npt.NDArray[np.float32], entities: list[str], t: int) -> set[int]:
        """Resident pages that bear on the query count as used."""
        used = set()
        for page_id in list(self._ws.uses):
            page = self.store.pages[page_id]
            named = any(e.lower() in entities for e in page.entities)
            if named or float(cosine(page.embedding[None], vector)[0]) >= self.config.use_similarity:
                self._ws.use(page_id, t)
                used.add(page_id)
        return used

    def _fetch(self, vector: npt.NDArray[np.float32], entities: list[str], t: int) -> list[int]:
        """Bring in the best pages, best first."""
        hits = self._hot.search(vector, entities, self.config.top_k)
        fetched = [page.id for score, page in hits if score >= self.config.min_score]
        for page_id in fetched:
            self._ws.use(page_id, t)
        return fetched

    def _fit(self, fetched: Sequence[int]) -> list[int]:
        sizes = {p: self._view(self.store.pages[p]).tokens for p in self._ws.uses}
        return self._ws.fit(sizes, self.config.context_budget_tokens, self.t, self.store.pages, fetched)

    def close(self) -> None:
        self.store.close()
