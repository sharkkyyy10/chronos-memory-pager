import json
from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st
from typer.testing import CliRunner, Result

from chronos_pager.api import Config, Pager
from chronos_pager.cli import app
from chronos_pager.counterfactual import beliefs, compare
from chronos_pager.host import IDLE_EVERY, ask, run, tell
from chronos_pager.pages import Body, Page
from chronos_pager.rng import rng
from chronos_pager.store import Store
from chronos_pager.trace import record_whatif
from chronos_pager.workload import DOMAINS, Step, make_history

dags = st.lists(st.sets(st.integers(0, 30), max_size=4), min_size=1, max_size=20)


@settings(max_examples=100, deadline=None)
@given(dags, st.data())
def test_the_fork_holds_no_descendant_and_the_parent_is_untouched(
    shape: list[set[int]], data: st.DataObject
) -> None:
    store = Store(":memory:")
    ids: list[int] = []
    parents: dict[int, set[int]] = {}
    for i, wanted in enumerate(shape):
        sources = {ids[j] for j in wanted if j < i}
        ids.append(store.insert("main", 0, Body("event", f"note {i}", ("Ana",), i), tuple(sources)).id)
        parents[ids[-1]] = sources
    parent = Pager(store, "main")
    parent.rebuild([])
    without = data.draw(st.sets(st.sampled_from([i for i in ids if not parents[i]])))
    banned = set(without)
    for i in ids:
        if parents[i] & banned:
            banned.add(i)

    def picture() -> object:
        return parent.state(), store.refs("main"), store.epochs("main"), [p.body for p in parent.pages]

    before = picture()
    child = parent.fork(without=without)
    assert set(store.refs(child.namespace)) == set(ids) - banned
    assert picture() == before
    assert all(p.refcount == 1 + (p.id not in banned) for p in store.pages.values())
    store.drop(child.namespace)
    assert picture() == before
    assert all(p.refcount == 1 for p in store.pages.values())


def contents(pager: Pager) -> list[object]:
    """Everything a memory holds, without ids."""

    def shape(page: Page) -> object:
        sources = sorted((shape(pager.store.pages[s]) for s in page.sources), key=repr)  # a set, kept by id
        return page.body, page.epoch, page.tokens, page.id in pager._cold, sources

    return [shape(p) for p in pager.pages]


@pytest.mark.parametrize("name", DOMAINS)
@pytest.mark.parametrize("share", [0.01, 0.2])
def test_the_fork_equals_a_pager_that_was_never_told(name: str, share: float) -> None:
    config = Config(context_budget_tokens=400, min_lines=3)
    steps = make_history(name, 900, 21)
    parent = Pager(":memory:", config=config)
    outcomes = list(run(parent, steps, 21))
    told = [s.t for s in steps if s.memory]
    gen = rng(5, len(name))
    secret = {int(t) for t in gen.choice(told, size=max(1, int(share * len(told))), replace=False)}
    without = [p.id for p in parent.pages if not p.derived and p.created in secret]
    assert len(without) == len(secret)

    innocent = Pager(":memory:", config=config)
    for step in steps:
        if step.t not in secret:
            tell(innocent, step)
        if step.t % IDLE_EVERY == IDLE_EVERY - 1:
            innocent.idle(step.t)

    fork = parent.fork(without=without)
    reference = innocent.fork(without=[])  # nothing left out: the same memory with an empty context
    assert contents(fork) == contents(reference)
    assert beliefs(fork) == beliefs(reference)

    # Every question of the history, asked again at the end, one after the other.
    probes = [o.step for o in outcomes if o.step.probe]
    assert len(probes) > 150
    changed = 0
    original = parent.fork(without=[])
    for i, probe in enumerate(probes):
        again = Step(900 + i, probe.query, None, probe.probe)
        a, b, c = (ask(p, again, 21) for p in (fork, reference, original))
        assert a.answer == b.answer
        assert [x.text() for x in a.contexts] == [x.text() for x in b.contexts]
        changed += a.answer != c.answer
    if share > 0.1:
        assert changed > 0


writes = st.lists(
    st.tuples(st.integers(0, 2), st.sampled_from(["fact", "event"]), st.integers(0, 2), st.integers(0, 2)),
    min_size=1,
    max_size=40,
)


@settings(max_examples=150, deadline=None)
@given(writes, st.data())
def test_equality_holds_for_crowded_steps_too(
    plan: list[tuple[int, str, int, int]], data: st.DataObject
) -> None:
    """Many memories per step, many of them alike, so that ties are common."""
    config = Config(context_budget_tokens=60, epoch_steps=5, sleep_after=0, min_lines=2, summary_tokens=30)
    left_out = data.draw(st.sets(st.integers(0, len(plan) - 1)))

    def build(skip: set[int]) -> tuple[Pager, list[int]]:
        pager, ids, t = Pager(":memory:", config=config), [], 0
        for i, (gap, kind, who, what) in enumerate(plan):
            t += gap
            name, value = ("Ana", "Bo", "Cy")[who], ("mint", "chai", "oolong")[what]
            if i not in skip:
                body = (f"{name} likes {value}.", kind, [name], t)
                ids.append(pager.write(*body, *(("tea", value) if kind == "fact" else ())).id)
            if i % 7 == 6:
                pager.idle(t)
        pager.idle(t + 5)
        return pager, ids

    parent, ids = build(set())
    fork = parent.fork(without=[ids[i] for i in left_out])
    reference = build(left_out)[0].fork(without=[])
    assert contents(fork) == contents(reference)
    for t, query in enumerate(("What does Ana like?", "mint or chai", "Bo", "steps"), 200):
        a, b = fork.step(query, 0.9, t), reference.step(query, 0.9, t)
        assert a.text() == b.text()


def test_summaries_that_would_come_out_the_same_stay_shared() -> None:
    pager = Pager(":memory:", config=Config(epoch_steps=10, sleep_after=0, min_lines=2))
    for i in range(3):
        pager.write(f"Ana saw bird {i}.", entities=["Ana"], t=i)
    crow = pager.write("Bo saw a crow.", entities=["Bo"], t=3)
    pager.write("Bo saw a wren.", entities=["Bo"], t=4)
    pager.idle(20)
    about_ana = next(p for p in pager.pages if p.derived and p.entities == ("Ana",))
    child = pager.fork(without=[crow.id])
    assert [p.id for p in child.pages if p.derived] == [about_ana.id]
    assert about_ana.refcount == 2


def test_a_belief_falls_back_to_what_was_known_before() -> None:
    pager = Pager(":memory:")
    pager.write("Ana's tea is mint.", "fact", ["Ana"], 0, "tea", "mint")
    chai = pager.write("Ana's tea is chai.", "fact", ["Ana"], 1, "tea", "chai")
    only = pager.write("Bo's tea is assam.", "fact", ["Bo"], 2, "tea", "assam")
    child = pager.fork(without=[chai.id, only.id])
    assert child.namespace == "main~0"
    assert child.resident().ids == ()
    difference = compare(pager, child)
    assert difference.removed == (chai.id, only.id)
    assert difference.beliefs == ((("ana", "tea"), "chai", "mint"), (("bo", "tea"), "assam", None))
    assert pager.fork(without=[]).namespace == "main~1"


def test_copies_are_left_out_too() -> None:
    pager = Pager(":memory:")
    page = pager.write("Ana saw a crow.", entities=["Ana"], t=0)
    child = pager.fork("child")
    child.update(page.id, "Ana saw two crows.")
    pager.write("Bo slept.", entities=["Bo"], t=1)
    assert [p.text for p in pager.fork(without=[page.id]).pages] == ["Bo slept."]
    # The child holds only its own edited copy, which would not exist without the original either.
    child.write("Cy woke up.", entities=["Cy"], t=2)
    assert [p.text for p in child.fork(without=[page.id]).pages] == ["Cy woke up."]


def test_a_fork_without_anything_still_has_a_name_of_its_own() -> None:
    pager = Pager(":memory:")
    page = pager.write("Ana saw a crow.", entities=["Ana"], t=0)
    names = [pager.fork(without=[page.id]).namespace for _ in range(3)]
    assert names == ["main~0", "main~1", "main~2"]


def test_bad_requests_are_refused(tmp_path: Path) -> None:
    pager = Pager(tmp_path / "m.db", config=Config(epoch_steps=10, sleep_after=0, min_lines=2))
    for i in range(3):
        pager.write(f"Ana saw bird {i}.", entities=["Ana"], t=i)
    pager.idle(20)
    derived = next(p for p in pager.pages if p.derived)
    with pytest.raises(ValueError, match="sources"):
        pager.fork(without=[derived.id])
    with pytest.raises(KeyError):
        pager.fork(without=[99])
    with pytest.raises(ValueError, match="exists"):
        pager.fork("main", without=[])
    with pytest.raises(ValueError, match="name"):
        pager.fork()
    pager.fork("other", without=[pager.pages[0].id])
    pager.close()
    again = Pager(tmp_path / "m.db", "other", config=pager.config)
    assert "bird 0" not in "".join(p.text for p in again.pages)
    again.close()


def test_the_command_reports_the_difference_and_leaves_nothing_behind(tmp_path: Path) -> None:
    db = tmp_path / "m.db"
    pager = Pager(db)
    pager.write("Ana's tea is mint.", "fact", ["Ana"], 0, "tea", "mint")
    chai = pager.write("Ana's tea is chai.", "fact", ["Ana"], 1, "tea", "chai")
    pager.close()

    def whatif(*args: str) -> Result:
        return CliRunner().invoke(app, ["whatif", "--db", str(db), *args])

    result = whatif("--without", str(chai.id))
    assert result.exit_code == 0
    assert json.loads(result.stdout) == {
        "removed": [chai.id],
        "added": [],
        "beliefs": [{"about": ["ana", "tea"], "before": "chai", "after": "mint"}],
    }
    assert whatif("--without", "99").exit_code == 1
    assert whatif("--without", str(chai.id), "--keep", "naive").exit_code == 0
    store = Store(db)
    assert sorted(store.namespaces()) == ["main", "naive"]
    assert store.pages[chai.id].refcount == 1
    store.close()


def test_the_committed_comparison_is_what_the_code_records() -> None:
    demo = json.loads(Path("site/public/data/whatif.json").read_text(encoding="utf-8"))
    assert record_whatif(demo["workload"], demo["steps"], demo["seed"], demo["generated_by"]) == demo
    pages = {p["id"]: p for p in demo["pages"]}
    for scenario in demo["scenarios"]:
        assert not set(scenario["without"]) & set(scenario["pages"])
        for page in scenario["pages"]:
            assert set(pages[page]["sources"]) <= set(scenario["pages"])
