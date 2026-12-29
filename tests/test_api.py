from pathlib import Path

import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from chronos_pager.api import Config, Pager

NAMES = ["Ana", "Bo", "Cy", "Dee"]
THINGS = ["tea", "train", "paint", "garden", "invoice", "violin"]

actions = st.lists(
    st.tuples(
        st.sampled_from(["write", "step", "pin", "unpin"]),
        st.sampled_from(NAMES),
        st.lists(st.sampled_from(THINGS), min_size=1, max_size=30),
        st.floats(0, 1),
        st.integers(0, 20),
    ),
    max_size=40,
)


@settings(max_examples=80, deadline=None)
@given(actions, st.integers(1, 80))
def test_resident_tokens_never_exceed_the_budget(
    script: list[tuple[str, str, list[str], float, int]], budget: int
) -> None:
    pager = Pager(":memory:", context_budget_tokens=budget)
    t = 0
    for action, name, things, uncertainty, wait in script:
        t += wait
        text = f"{name} {' '.join(things)}"
        if action == "write":
            pager.write(text, entities=[name], t=t)
        elif action == "step":
            context = pager.step(text, uncertainty, t)
            assert context.tokens <= budget
            assert set(context.loaded) <= set(context.ids)
            assert not set(context.evicted) & set(context.ids)
        elif pager.pages:
            page = pager.pages[len(things) % len(pager.pages)]
            if action == "unpin":
                pager.unpin(page.id)
            else:
                try:
                    pager.pin(page.id)
                except ValueError:
                    continue
                assert page.id in pager.resident().ids
        assert pager.resident().tokens <= budget
        assert pager._ws.pins <= set(pager.resident().ids)


def test_a_query_brings_back_an_old_page() -> None:
    pager = Pager(":memory:", context_budget_tokens=40)
    old = pager.write("Ana's favourite tea is sencha.", "fact", ["Ana"], 0, "tea", "sencha")
    for t in range(1, 60):
        pager.write(f"Bo painted fence number {t}.", entities=["Bo"], t=t)
    assert old.id not in pager.resident().ids
    context = pager.step("Which tea does Ana like?", 0.9, 60)
    assert old.id in context.ids
    assert old.id in context.loaded
    assert "sencha" in context.text()
    assert context.loaded_tokens >= old.tokens


def test_names_of_several_words_are_recognised() -> None:
    pager = Pager(":memory:")
    pager.write("The Blue Door opened.", entities=["Blue Door", "Ana"], t=0)
    assert pager.entities_in("ana saw the blue door, Ana did") == ["ana", "blue door"]


def test_reopening_restores_the_context(tmp_path: Path) -> None:
    path = tmp_path / "m.db"
    pager = Pager(path, "one", 60)
    pages = [pager.write(f"Ana saw {thing}.", entities=["Ana"], t=i) for i, thing in enumerate(THINGS)]
    pager.pin(pages[0].id)
    pager.step("Ana and the violin", 0.5, 9)
    before, state = pager.resident(), pager._state()
    pager.close()
    again = Pager(path, "one", 60)
    assert again._state() == state
    assert [v.text for v in again.resident().views] == [v.text for v in before.views]
    assert again.t == 9
    again.close()
    with pytest.raises(ValueError, match="epochs of 100"):
        Pager(path, "one", config=Config(epoch_steps=7))


def test_bad_input_is_refused() -> None:
    pager = Pager(":memory:", context_budget_tokens=5)
    page = pager.write("one two three four", t=5)
    for call in (
        lambda: pager.step("x", 1.5),
        lambda: pager.step("x", 0.5, t=4),
        lambda: pager.write("x", "summary"),
        lambda: Config(window=0),
    ):
        with pytest.raises(ValueError):
            call()
    with pytest.raises(KeyError):
        Pager(pager.store, "other").pin(page.id)
    pager.pin(page.id)
    other = pager.write("five six")
    with pytest.raises(ValueError, match="budget"):
        pager.pin(other.id)
