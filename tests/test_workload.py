import pytest

from chronos_pager.host import read, run
from chronos_pager.pages import Key
from chronos_pager.workload import DOMAINS, make_history


@pytest.mark.parametrize("name", DOMAINS)
def test_histories_are_seeded_and_their_answers_are_right(name: str) -> None:
    steps = make_history(name, 1500, 3)
    assert steps == make_history(name, 1500, 3)
    assert steps != make_history(name, 1500, 4)
    said: dict[Key, list[tuple[str, int]]] = {}
    probes = 0
    for step in steps:
        if step.memory:
            assert step.memory.value in step.memory.text
            assert step.memory.entity in step.memory.text
            said.setdefault(step.memory.key, []).append((step.memory.value, step.t))
        if step.probe:
            probes += 1
            history = said[step.probe.key]
            assert step.probe.gold == history[-1][0]
            assert step.probe.former == {v for v, _ in history} - {step.probe.gold}
            assert {(step.probe.gold, t) for t in step.probe.gold_steps} <= set(history)
            assert step.probe.gold_steps[-1] == history[-1][1]
            assert step.probe.gold not in step.query
    assert probes > 250
    assert any(step.probe and step.probe.former for step in steps)


def test_an_unknown_workload_is_refused() -> None:
    with pytest.raises(ValueError, match="assistant"):
        make_history("gardening", 10, 0)


def test_the_reader_takes_the_latest_statement() -> None:
    from chronos_pager.api import Config, Pager

    pager = Pager(":memory:", config=Config(supersede=False, sleep=False))
    for t, tea in enumerate(["mint", "chai", "mint", "sencha"]):
        pager.write(f"Ana's tea is {tea}.", "fact", ["Ana"], t, "tea", tea)
    assert read(pager.resident(), ("ana", "tea")) == "sencha"
    assert read(pager.resident(), ("bo", "tea")) is None


def test_same_seed_gives_the_same_run() -> None:
    from chronos_pager.api import Config, Pager

    def play() -> list[object]:
        pager = Pager(":memory:", config=Config(context_budget_tokens=300))
        steps = make_history("tracker", 600, 9)
        return [(o.context.ids, o.uncertainty, o.answer, o.context.text()) for o in run(pager, steps, 9)]

    assert play() == play()
