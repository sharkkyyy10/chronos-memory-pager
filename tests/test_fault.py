import pytest
from hypothesis import given
from hypothesis import strategies as st

from chronos_pager.api import Config, Pager
from chronos_pager.fault import Monitor
from chronos_pager.rng import rng


@given(st.floats(0, 1))
def test_a_steady_signal_never_spikes_once_learned(level: float) -> None:
    monitor = Monitor()
    seen = [monitor.observe(level) for _ in range(400)]
    assert not any(seen[200:])


def test_a_spike_stands_out_from_noise() -> None:
    monitor = Monitor()
    noise = rng(1).normal(0.3, 0.05, 500)
    alarms = sum(monitor.observe(float(u)) for u in noise)
    assert alarms / 500 < 0.12  # 6.7% of a normal signal lies above 1.5 standard deviations
    assert monitor.observe(0.9)
    assert monitor.observe(0.9)  # one spike does not hide the next


def filled(**options: object) -> Pager:
    pager = Pager(":memory:", config=Config(context_budget_tokens=60, **options))  # type: ignore[arg-type]
    pager.write("Ana's favourite tea is sencha.", "fact", ["Ana"], 0, "tea", "sencha")
    for t in range(1, 80):
        pager.write(f"Ana walked past shop number {t}.", entities=["Ana"], t=t)
    return pager


def test_a_spike_triggers_retrieval_and_a_steady_signal_does_not() -> None:
    pager = filled()
    for t in range(80, 100):
        assert pager.step("Which tea does Ana like?", 0.3, t).fault is None
        assert "sencha" not in pager.resident().text()
    context = pager.step("Which tea does Ana like?", 0.9, 100)
    assert context.fault is not None
    assert context.fault.reason == "uncertainty"
    assert context.fault.uncertainty > context.fault.threshold
    assert "sencha" in context.text()


def test_an_unknown_name_in_context_triggers_retrieval() -> None:
    pager = filled()
    pager.write("Bo plays the violin.", entities=["Bo"], t=80)
    for t in range(81, 140):
        pager.write(f"Ana walked past shop number {t}.", entities=["Ana"], t=t)
    context = pager.step("What does Bo play?", 0.1, 140)
    assert context.fault is not None
    assert context.fault.reason == "entity"
    assert "violin" in context.text()


def test_triggers_can_be_switched_off() -> None:
    assert filled(triggers=()).step("Which tea does Ana like?", 1.0, 100).fault is None
    entity_only = filled(triggers=("entity",))
    assert entity_only.step("Which tea does Ana like?", 1.0, 100).fault is None
    always = filled(triggers=("always",))
    context = always.step("Which tea does Ana like?", 0.0, 100)
    assert context.fault is not None
    assert context.fault.reason == "always"
    with pytest.raises(ValueError, match="triggers"):
        Config(triggers=("mood",))
    with pytest.raises(ValueError, match="eviction"):
        Config(eviction="random")


def test_eviction_policies_differ() -> None:
    kept = {}
    for eviction in ("working_set", "lru", "recency"):
        pager = Pager(":memory:", config=Config(context_budget_tokens=13, triggers=(), eviction=eviction))
        a = pager.write("Ana paints fences today.", entities=["Ana"], t=0)
        pager.write("Bo sings songs.", entities=["Bo"], t=1)
        for t in (2, 3):
            pager.step("Ana", 0.0, t)
        pager.write("Cy naps.", entities=["Cy"], t=4)
        kept[eviction] = a.id in pager.resident().ids
    assert kept == {"working_set": True, "lru": True, "recency": False}
