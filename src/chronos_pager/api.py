"""The pager: write memories, step through queries, get back what belongs in context."""

from __future__ import annotations

import re
from bisect import insort
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Final
from weakref import ref

import numpy as np
import numpy.typing as npt

from chronos_pager.consolidate import digest_entities, merge_duplicates, overview
from chronos_pager.counterfactual import fork_without
from chronos_pager.embed import cosine, embed
from chronos_pager.fault import TRIGGERS, Fault, Monitor
from chronos_pager.fork import fork
from chronos_pager.index import FlatIndex
from chronos_pager.pages import Body, Key, Page, count_tokens, render, summary_text
from chronos_pager.receipts import Receipt
from chronos_pager.store import Store
from chronos_pager.workingset import EVICTIONS, WorkingSet

_WORD: Final = re.compile(r"\w+")
_NAME_WORDS: Final = 3
_SMALLEST: Final = 2
"""No page has fewer tokens: the time alone takes two."""
_OUTDATED: Final = " (superseded)"
_OUTDATED_TOKENS: Final = count_tokens(_OUTDATED)


@dataclass(frozen=True, slots=True)
class Config:
    """How a pager behaves. The defaults are the method described in the README."""

    context_budget_tokens: int = 2000
    epoch_steps: int = 100
    window: int = 50
    half_life: float = 25.0
    top_k: int = 8
    min_score: float = 0.2
    """Hits below this score are not worth loading."""
    use_similarity: float = 0.35
    """A resident page counts as used when it is at least this similar to the query."""

    fault_k: float = 1.5
    triggers: tuple[str, ...] = ("uncertainty", "entity")
    eviction: str = "working_set"
    supersede: bool = True
    """A newer fact about the same thing retires the older one at once."""
    sleep: bool = True
    """Whether ``idle`` merges and summarises."""
    sleep_after: int = 100
    """Epochs are consolidated this many steps after they end."""
    min_lines: int = 6
    """Smaller groups of events are left as they are."""
    summary_tokens: int = 96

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
    facts: tuple[tuple[Key, str, int], ...] = ()
    """What the text states as current: (what about, value, step)."""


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
        self._cold = FlatIndex()
        """Pages that were compacted away. Only a deep fault looks at them."""
        self._facts: dict[Key, list[Page]] = {}
        self._covers: dict[int, set[int]] = {}
        """Merged facts and summaries that stand in for a page."""
        self._asked: tuple[str, int] | None = None
        """The query behind the last fault, to notice when the host is still unsure."""
        self._ws = WorkingSet(base.window, base.half_life, base.eviction)
        self._monitor = Monitor(base.fault_k)
        refs = self.store.refs(namespace)
        for page_id, cold in refs.items():
            self._link(self.store.pages[page_id])
            (self._cold if cold else self._hot).add(self.store.pages[page_id])
        self._restore(self.store.get_state(namespace))
        # Held weakly: a store does not keep the pagers of its namespaces alive.
        me = ref(self)
        self.store.on_erase(lambda pages: pager._on_erase(pages) if (pager := me()) else None)

    # -- state -----------------------------------------------------------------------------------------------

    def _restore(self, state: dict[str, Any] | None) -> None:
        if state is None:
            return
        if state["epoch_steps"] != self.config.epoch_steps:
            raise ValueError(f"this memory uses epochs of {state['epoch_steps']} steps")
        self.t = state["t"]
        # Pages may have been erased since.
        self._ws.uses = {p: list(steps) for p, steps in state["uses"].items() if p in self.store.pages}
        self._ws.pins = set(state["pins"]) & self._ws.uses.keys()
        self._monitor.mean, self._monitor.variance = state["signal"]

    def state(self) -> dict[str, Any]:
        return {
            "t": self.t,
            "epoch_steps": self.config.epoch_steps,
            "uses": self._ws.uses,
            "pins": sorted(self._ws.pins),
            "signal": [self._monitor.mean, self._monitor.variance],
        }

    def _save(self) -> None:
        self.store.put_state(self.namespace, self.state())

    def _advance(self, t: int | None) -> int:
        if t is not None:
            if t < self.t:
                raise ValueError(f"step {t} is before step {self.t}")
            self.t = t
        return self.t

    def _link(self, page: Page) -> None:
        """Note what a page says and which pages it stands in for."""
        if page.kind == "fact" and page.body.key is not None:
            insort(self._facts.setdefault(page.body.key, []), page, key=lambda p: p.order)
        for source in page.sources:
            if page.kind == "fact" or self.store.pages[source].kind == "event":
                self._covers.setdefault(source, set()).add(page.id)

    def _unlink(self, page: Page) -> None:
        self._hot.remove(page.id)
        self._cold.remove(page.id)
        self._ws.drop(page.id)
        self._covers.pop(page.id, None)
        for source in page.sources:
            self._covers.get(source, set()).discard(page.id)
        key = page.body.key
        if page.kind == "fact" and key is not None:
            self._facts[key].remove(page)
            if not self._facts[key]:
                del self._facts[key]

    def _outdated(self, key: Key | None, value: str | None) -> bool:
        """Whether the newest fact about ``key`` says something else than ``value``."""
        versions = self._facts.get(key) if key and self.config.supersede else None
        return versions is not None and versions[-1].body.value != value

    def is_current(self, page: Page) -> bool:
        """False for a fact that a newer fact, or a merged copy of itself, has replaced."""
        key = page.body.key
        return page.kind != "fact" or key is None or self._facts[key][-1] is page

    def _settle(self, pages: Iterable[Page]) -> None:
        """Move pages between the hot and the cold index, whichever they now belong to."""
        changed: dict[bool, list[int]] = {True: [], False: []}
        for page in pages:
            retired = self.config.supersede and not self.is_current(page)
            cold = retired or bool(self._covers.get(page.id))
            here, there = (self._cold, self._hot) if cold else (self._hot, self._cold)
            if page.id not in here:
                there.remove(page.id)
                here.add(page)
                changed[cold].append(page.id)
            if cold and page.id not in self._ws.pins:
                self._ws.drop(page.id)
        for cold, ids in changed.items():
            self.store.set_cold(self.namespace, ids, cold)

    @property
    def hot_pages(self) -> int:
        """How many pages an ordinary fault searches."""
        return len(self._hot)

    @property
    def fault_threshold(self) -> float:
        """The uncertainty that would count as a spike at the next step."""
        return self._monitor.threshold

    # -- reading ---------------------------------------------------------------------------------------------

    @property
    def pages(self) -> list[Page]:
        """Every page of this namespace, oldest first."""
        return sorted((self.store.pages[p] for p in self.store.refs(self.namespace)), key=lambda p: p.order)

    def _view(self, page: Page) -> View:
        """The page as shown now: outdated facts are marked, outdated lines of a summary are left out."""
        body, key = page.body, page.body.key
        if body.kind != "summary":
            if self._outdated(key, body.value):
                return View(page, render(body) + _OUTDATED, page.tokens + _OUTDATED_TOKENS)
            stated = () if key is None or body.value is None else ((key, body.value, page.created),)
            return View(page, render(body), page.tokens, stated)
        keep = [not self._outdated(line.key, line.value) for line in body.lines]
        lines = tuple(line for line, ok in zip(body.lines, keep, strict=True) if ok)
        facts = tuple((x.key, x.value, x.t) for x in lines if x.key is not None and x.value is not None)
        if len(lines) == len(body.lines):
            return View(page, page.text, page.tokens, facts)
        dropped = sum(n for n, ok in zip(page.line_tokens, keep, strict=True) if not ok)
        return View(page, summary_text(page.text.split("\n", 1)[0], lines), page.tokens - dropped, facts)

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
        return bool(self._hot.known([name]) or self._cold.known([name]))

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
            self._admit(page)
            self._ws.use(page.id, t)
            self._fit(())
            self._save()
        return page

    def _admit(self, page: Page) -> None:
        self._link(page)
        self._settle([page, *self._facts.get(page.body.key, [])[-2:-1]] if page.body.key else [page])

    def _release(self, page_ids: Iterable[int]) -> None:
        """Drop pages and what was derived from them; the epochs they were in are consolidated again later."""
        found = {p.id: p for p in (self.store.pages[i] for i in self._closure(page_ids))}
        self.store.release(self.namespace, found)
        self._forget(found.values())

    def _closure(self, page_ids: Iterable[int]) -> set[int]:
        roots = set(page_ids)
        return (roots | self.store.descendants(roots)) & self.store.refs(self.namespace).keys()

    def _forget(self, gone: Iterable[Page]) -> None:
        """Bring the indexes in line after pages have left the namespace."""
        gone = list(gone)
        for page in gone:
            self._unlink(page)
        self.store.reopen_epochs(self.namespace, {p.epoch for p in gone})
        ids = {p.id for p in gone}
        back = {s: self.store.pages[s] for p in gone for s in p.sources if s not in ids}
        for page in gone:
            if page.body.key is not None:
                back |= {p.id: p for p in self._facts.get(page.body.key, [])[-1:]}
        self._settle(back.values())

    def update(self, page_id: int, text: str, value: str | None = None) -> Page:
        """Edit a page. If other namespaces share it, they keep the old one and this one gets its own copy."""
        old = self.store.pages[page_id]
        if page_id not in self.store.refs(self.namespace):
            raise KeyError(page_id)
        if old.derived:
            raise ValueError("a derived page follows from its sources; edit those")
        body = replace(old.body, text=text, value=value if value is not None else old.body.value)
        with self.store.transaction():
            parent = old.id if old.refcount > 1 else old.cow_parent
            steps, pinned = self._ws.uses.get(page_id), page_id in self._ws.pins
            page = self.store.insert(self.namespace, old.epoch, body, cow_parent=parent)
            self._release([page_id])
            self._admit(page)
            if steps and page.id in self._hot:
                self._ws.uses[page.id] = steps
            self._fit(())
            if pinned:
                self.pin(page.id)
            self._save()
        return page

    # -- erasing ---------------------------------------------------------------------------------------------

    def erase(self, page_ids: Iterable[int]) -> Receipt:
        """Destroy written pages for good, in every namespace, with everything derived from them.

        Summaries that lose a source come back at the next ``idle``, computed from the pages that are left.
        """
        wanted = set(page_ids)
        missing = wanted - self.store.refs(self.namespace).keys()
        if missing:
            raise KeyError(min(missing))
        return self.store.erase(wanted, self.t)

    def _on_erase(self, pages: dict[int, Page]) -> None:
        with self.store.transaction():
            self._forget([p for i, p in pages.items() if i in self._hot or i in self._cold])
            self._save()

    # -- sleeping --------------------------------------------------------------------------------------------

    def idle(self, t: int | None = None) -> list[int]:
        """Consolidate every finished epoch that is due. Returns the epochs that were."""
        t = self._advance(t)
        due = self._due(t) if self.config.sleep else []
        with self.store.transaction():
            for epoch, pages in due:
                self._consolidate(epoch, pages)
            self._fit(())
            self._save()
        return [epoch for epoch, _ in due]

    def _due(self, t: int) -> list[tuple[int, list[Page]]]:
        done = self.store.epochs(self.namespace)
        length = self.config.epoch_steps
        found: dict[int, list[Page]] = {}
        for page_id in self.store.refs(self.namespace):
            page = self.store.pages[page_id]
            if page.epoch not in done and (page.epoch + 1) * length + self.config.sleep_after <= t:
                found.setdefault(page.epoch, []).append(page)
        return sorted(found.items())

    def _consolidate(self, epoch: int, pages: list[Page]) -> None:
        """Merge and summarise. Derived pages that would come out the same are kept."""
        old = {(p.body, p.sources): p for p in pages if p.derived}
        raw = [p for p in pages if not p.derived]
        span = (epoch * self.config.epoch_steps, (epoch + 1) * self.config.epoch_steps - 1)

        def add(body: Body, sources: tuple[int, ...]) -> Page:
            if kept := old.pop((body, tuple(sorted(sources))), None):
                return kept
            page = self.store.insert(self.namespace, epoch, body, sources)
            self._link(page)
            return page

        merged = [add(d.body, d.sources) for d in merge_duplicates(raw)]
        digests = [
            add(d.body, d.sources)
            for d in digest_entities(raw, span, self.config.min_lines, self.config.summary_tokens)
        ]
        top = overview(digests, span)
        summary = None if top is None else add(top.body, top.sources)
        self._release([p.id for p in old.values()])
        self._settle([*raw, *merged, *digests, *([summary] if summary else [])])
        self.store.set_epoch(self.namespace, epoch, span, summary.id if summary else None)

    def rebuild(self, epochs: Iterable[int]) -> None:
        """Consolidate the given epochs now, and sort every page into the index where it belongs."""
        pages = self.pages
        with self.store.transaction():
            for epoch in epochs:
                mine = [p for p in pages if p.epoch == epoch]
                if mine:
                    self._consolidate(epoch, mine)
            self._settle(self.pages)
            self._save()

    def fork(self, namespace: str | None = None, without: Iterable[int] | None = None) -> Pager:
        """A child agent that shares this memory until one of them edits it.

        With ``without``, those pages never existed for the child, and neither did anything derived from them.
        Such a fork starts with an empty context; its name may be left out.
        """
        if without is not None:
            return fork_without(self, namespace, without)
        if namespace is None:
            raise ValueError("a fork needs a name")
        return fork(self, namespace)

    def pin(self, page_id: int) -> None:
        """Keep a page in context until it is unpinned."""
        if page_id not in self.store.refs(self.namespace):
            raise KeyError(page_id)
        # A pinned fact may later be marked as superseded, which makes it a little longer.
        pinned = sum(self.store.pages[p].tokens + _OUTDATED_TOKENS for p in self._ws.pins | {page_id})
        if pinned > self.config.context_budget_tokens:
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

        ``uncertainty`` is the host's own signal in [0, 1], for example the entropy of its next token. Asking
        the same question again at the same step means "still unsure": that fault also searches cold pages.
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
            deep = fault is not None and self._asked == (query_text, t)
            fetched = self._fetch(vector, entities, t, deep) if fault else []
            self._asked = (query_text, t) if fault else None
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

    def _fetch(self, vector: npt.NDArray[np.float32], entities: list[str], t: int, deep: bool) -> list[int]:
        """Bring in the best pages, best first. A deep fetch also looks at pages that were compacted away."""
        k = min(self.config.top_k, self.config.context_budget_tokens // _SMALLEST)
        hits = self._hot.search(vector, entities, k)
        if deep or not hits or hits[0][0] < self.config.min_score:
            # The hot hits are in context already, or useless; the cold ones are what is new.
            hits = self._cold.search(vector, entities, k) + hits
        fetched = [page.id for score, page in hits if score >= self.config.min_score]
        for page_id in fetched:
            self._ws.use(page_id, t)
        return fetched

    def _fit(self, fetched: Sequence[int]) -> list[int]:
        sizes = {p: self._view(self.store.pages[p]).tokens for p in self._ws.uses}
        return self._ws.fit(sizes, self.config.context_budget_tokens, self.t, self.store.pages, fetched)

    def close(self) -> None:
        self.store.close()
