"""Copy-on-write forks: a child starts with the parent's page table and shares its pages until an edit."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from chronos_pager.api import Pager


def fork(parent: Pager, namespace: str) -> Pager:
    """A child that sees everything the parent sees now, including what is in context."""
    store = parent.store
    if namespace == parent.namespace or namespace in store.namespaces():
        raise ValueError(f"namespace {namespace!r} already exists")
    with store.transaction():
        store.share(parent.namespace, namespace)
        store.put_state(namespace, parent.state())
    return type(parent)(store, namespace, config=parent.config)
