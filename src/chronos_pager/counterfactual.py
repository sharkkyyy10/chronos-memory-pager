"""What would this agent believe if it had never seen some page?

A counterfactual fork is a copy-on-write fork without the given pages, without their copies and without
anything derived from them. Epochs that lost a page are consolidated again from what is left. Since
consolidation depends on nothing but an epoch's own pages, the result is the memory of an agent that was
never told. The fork starts with an empty context, because what was in the parent's context may have
depended on those pages too.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from chronos_pager.fault import Monitor
from chronos_pager.pages import Key

if TYPE_CHECKING:
    from chronos_pager.api import Pager


def fork_without(parent: Pager, namespace: str | None, without: Iterable[int]) -> Pager:
    store = parent.store
    name = namespace or _free_name(parent)
    if name == parent.namespace or name in store.namespaces():
        raise ValueError(f"namespace {name!r} already exists")
    excluded = set(without)
    held = store.refs(parent.namespace).keys()
    for page_id in sorted(excluded):
        if not store.copies([page_id]) & held:
            raise KeyError(page_id)
        if store.pages[page_id].derived:
            raise ValueError(f"page {page_id} is derived; leave out its sources")
    roots = store.copies(excluded)
    gone = (roots | store.descendants(roots)) & held
    epochs = {store.pages[p].epoch for p in gone}
    calm = Monitor(parent.config.fault_k)
    with store.transaction():
        redo = sorted(epochs & store.epochs(parent.namespace).keys())
        store.share(parent.namespace, name, gone)
        store.reopen_epochs(name, epochs)
        state = {**parent.state(), "uses": {}, "pins": [], "signal": [calm.mean, calm.variance]}
        store.put_state(name, state)
        child = type(parent)(store, name, config=parent.config)
        child.rebuild(redo)
    return child


def _free_name(parent: Pager) -> str:
    taken = {parent.namespace, *parent.store.namespaces()}
    return next(n for i in range(len(taken) + 1) if (n := f"{parent.namespace}~{i}") not in taken)


def beliefs(pager: Pager) -> dict[Key, str]:
    """The current value of every fact."""
    return {
        page.body.key: page.body.value
        for page in pager.pages
        if page.kind == "fact" and page.body.key and page.body.value is not None and pager.is_current(page)
    }


@dataclass(frozen=True, slots=True)
class Difference:
    """How two memories differ."""

    removed: tuple[int, ...]
    added: tuple[int, ...]
    beliefs: tuple[tuple[Key, str | None, str | None], ...]
    """Facts with another current value: (what about, before, after)."""

    def as_json(self) -> dict[str, Any]:
        changed = [{"about": list(k), "before": b, "after": a} for k, b, a in self.beliefs]
        return {"removed": list(self.removed), "added": list(self.added), "beliefs": changed}


def compare(before: Pager, after: Pager) -> Difference:
    a, b = before.store.refs(before.namespace).keys(), after.store.refs(after.namespace).keys()
    old, new = beliefs(before), beliefs(after)
    changed = [
        (k, old.get(k), new.get(k)) for k in sorted(old.keys() | new.keys()) if old.get(k) != new.get(k)
    ]
    return Difference(tuple(sorted(a - b)), tuple(sorted(b - a)), tuple(changed))
