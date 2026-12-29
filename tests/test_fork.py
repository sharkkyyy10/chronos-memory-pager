from collections import Counter
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from chronos_pager.api import Config, Pager

SMALL = Config(epoch_steps=10, sleep_after=0, context_budget_tokens=60, min_lines=2)


def test_a_child_sees_the_parent_and_edits_only_its_own_copy() -> None:
    parent = Pager(":memory:", config=SMALL)
    page = parent.write("Ana's favourite tea is sencha.", "fact", ["Ana"], 0, "tea", "sencha")
    child = parent.fork("child")
    assert [p.id for p in child.pages] == [page.id]
    assert child.resident().text() == parent.resident().text()
    assert page.refcount == 2

    copy = child.update(page.id, "Ana's favourite tea is mint.", "mint")
    assert copy.cow_parent == page.id
    assert (page.refcount, copy.refcount) == (1, 1)
    assert "sencha" in parent.resident().text()
    assert "mint" not in parent.resident().text()
    assert "mint" in child.resident().text()
    assert "sencha" not in child.resident().text()

    extra = child.write("Bo waved.", entities=["Bo"], t=1)
    assert extra.id not in {p.id for p in parent.pages}
    with pytest.raises(ValueError, match="exists"):
        parent.fork("child")


def test_copies_are_relinked_when_the_page_they_came_from_goes() -> None:
    a = Pager(":memory:", config=SMALL)
    page = a.write("Ana saw a crow.", entities=["Ana"], t=0)
    b = a.fork("b")
    second = b.update(page.id, "Ana saw a crow and a jay.")
    c = b.fork("c")
    third = c.update(second.id, "Ana saw nothing.")
    assert third.cow_parent == second.id
    b.update(second.id, "Ana saw a jay.")
    assert third.cow_parent == page.id
    assert second.id not in a.store.pages


names = st.sampled_from(["Ana", "Bo"])
actions = st.lists(
    st.tuples(
        st.sampled_from(["write", "fact", "update", "idle", "fork", "step"]),
        st.integers(0, 3),
        names,
        st.integers(0, 9),
        st.integers(0, 6),
    ),
    max_size=40,
)


@settings(max_examples=60, deadline=None)
@given(actions)
def test_invariants_hold_under_any_history(
    tmp_path_factory: pytest.TempPathFactory, script: list[tuple[str, int, str, int, int]]
) -> None:
    path = tmp_path_factory.mktemp("fork") / "m.db"
    pagers = [Pager(path, "p0", config=SMALL)]
    store = pagers[0].store
    for action, who, name, number, wait in script:
        pager = pagers[who % len(pagers)]
        others = {p.namespace: [q.text for q in p.pages] for p in pagers if p is not pager}
        t = pager.t + wait
        raw = [p for p in pager.pages if not p.derived]
        if action == "write":
            pager.write(f"{name} met friend {number}.", entities=[name], t=t)
        elif action == "fact":
            pager.write(f"{name}'s number is {number}.", "fact", [name], t, "number", str(number))
        elif action == "update" and raw:
            pager.update(raw[number % len(raw)].id, f"{name} was edited {number}.", str(number))
        elif action == "idle":
            pager.idle(t)
        elif action == "step":
            pager.step(f"What about {name} and friend {number}?", 0.9, t)
        elif action == "fork" and len(pagers) < 4:
            pagers.append(pager.fork(f"p{len(pagers)}"))
        assert {p.namespace: [q.text for q in p.pages] for p in pagers if p.namespace in others} == others

        refs = {p.namespace: store.refs(p.namespace) for p in pagers}
        counts = Counter(page for held in refs.values() for page in held)
        assert {i: p.refcount for i, p in store.pages.items()} == counts
        for p in pagers:
            held = refs[p.namespace]
            assert p.resident().tokens <= SMALL.context_budget_tokens
            assert set(p.resident().ids) <= held.keys()
            assert all(set(q.sources) <= held.keys() for q in p.pages)
            assert {i for i, cold in held.items() if cold} == {i for i in held if i in p._cold}
            assert {i for i, cold in held.items() if not cold} == {i for i in held if i in p._hot}

    expected = {
        p.namespace: (
            p.state(),
            [(q.id, q.body, q.sources, q.refcount) for q in p.pages],
            p.resident().text(),
        )
        for p in pagers
    }
    store.close()
    again = Pager(path, "p0", config=SMALL)
    for name, before in expected.items():
        q = Pager(again.store, name, config=SMALL)
        pages = [(x.id, x.body, x.sources, x.refcount) for x in q.pages]
        assert (q.state(), pages, q.resident().text()) == before
    again.close()


def test_forks_survive_reopening(tmp_path: Path) -> None:
    path = tmp_path / "m.db"
    parent = Pager(path, "a", config=SMALL)
    parent.write("Ana saw a crow.", entities=["Ana"], t=0)
    parent.fork("b").write("Bo saw a jay.", entities=["Bo"], t=1)
    parent.close()
    child = Pager(path, "b", config=SMALL)
    assert [p.text for p in child.pages] == ["Ana saw a crow.", "Bo saw a jay."]
    assert [p.refcount for p in child.pages] == [2, 1]
    child.close()
