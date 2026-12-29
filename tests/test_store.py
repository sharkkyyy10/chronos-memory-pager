from pathlib import Path

import pytest

from chronos_pager.pages import Body
from chronos_pager.store import Store


def body(text: str, t: int = 0) -> Body:
    return Body("event", text, ("Ana",), t)


def test_reopening_restores_pages_refs_and_state(tmp_path: Path) -> None:
    path = tmp_path / "m.db"
    store = Store(path)
    a = store.insert("one", 0, Body("fact", "Ana's tea is sencha.", ("Ana",), 4, "tea", "sencha"))
    b = store.insert("two", 1, body("rain", 120))
    store.set_cold("one", [a.id], True)
    store.touch([b.id], 130)
    store.put_state("one", {"resident": {a.id: [1, 2]}})
    store.close()

    again = Store(path)
    assert {i: p.body for i, p in again.pages.items()} == {a.id: a.body, b.id: b.body}
    assert again.refs("one") == {a.id: True}
    assert again.refs("two") == {b.id: False}
    assert again.pages[b.id].last_access == 130
    assert again.pages[a.id].tokens == a.tokens
    assert again.get_state("one") == {"resident": {a.id: [1, 2]}}
    assert again.get_state("two") is None
    assert again.namespaces() == ["one", "two"]
    again.close()


def test_a_failed_transaction_leaves_nothing_behind(tmp_path: Path) -> None:
    path = tmp_path / "m.db"
    store = Store(path)
    with pytest.raises(RuntimeError), store.transaction():
        store.insert("one", 0, body("lost"))
        raise RuntimeError
    assert store.pages == {}
    store.close()
    again = Store(path)
    assert again.pages == {}
    again.close()
