import pytest

from chronos_pager.api import Config, Pager
from chronos_pager.consolidate import digest_entities, merge_duplicates, overview
from chronos_pager.pages import Body, Page, make_page

SMALL = Config(epoch_steps=10, sleep_after=0, context_budget_tokens=200, min_lines=3)


def tea(pager: Pager, value: str, t: int) -> Page:
    return pager.write(f"Ana's favourite tea is {value}.", "fact", ["Ana"], t, "tea", value)


def test_a_newer_fact_retires_the_older_one() -> None:
    pager = Pager(":memory:", config=SMALL)
    old, new = tea(pager, "sencha", 0), tea(pager, "oolong", 1)
    assert not pager.is_current(old)
    assert pager.is_current(new)
    assert old.id not in pager.resident().ids
    context = pager.step("Which tea does Ana like?", 0.9, 2)
    assert "oolong" in context.text()
    assert "sencha" not in context.text()


def test_superseded_values_are_never_stated_as_current() -> None:
    pager = Pager(":memory:", config=SMALL)
    values = ["sencha", "oolong", "mint", "sencha", "rooibos"]
    for i, value in enumerate(values):
        tea(pager, value, 4 * i)
        for j in range(3):
            pager.write(f"Ana visited place {i}{j} for tea.", entities=["Ana"], t=4 * i + j)
        pager.idle(4 * i + 3)
        for repeat in range(3):  # the repeats are deep faults, which reach compacted pages
            context = pager.step("Which tea does Ana like?", 0.99, 4 * i + 3)
            stated = {v for view in context.views for key, v, _ in view.facts if key == ("ana", "tea")}
            assert stated == {value}, repeat


def test_originals_are_recoverable_by_a_deep_fault() -> None:
    pager = Pager(":memory:", config=SMALL)
    old = tea(pager, "sencha", 0)
    tea(pager, "oolong", 1)
    events = [pager.write(f"Ana bought item {i} at the market.", entities=["Ana"], t=2 + i) for i in range(5)]
    assert pager.idle(200) == [0]
    first = pager.step("What did Ana buy at the market? What tea did Ana like?", 0.99, 200)
    assert not {old.id, *(e.id for e in events)} & set(first.ids)
    second = pager.step("What did Ana buy at the market? What tea did Ana like?", 0.99, 200)
    assert {e.id for e in events} & set(second.ids)
    assert {p.id for p in pager.pages} >= {old.id, *(e.id for e in events)}
    shown = (
        pager.step("Ana's favourite tea is sencha.", 0.99, 201),
        pager.step("Ana's favourite tea is sencha.", 0.99, 201),
    )
    assert "sencha. (superseded)" in shown[1].text()


def test_duplicates_merge_and_the_merged_page_stands_in_for_them() -> None:
    pager = Pager(":memory:", config=SMALL)
    twins = [tea(pager, "sencha", 0), tea(pager, "sencha", 5)]
    pager.idle(50)
    merged = [p for p in pager.pages if p.derived]
    assert len(merged) == 1
    assert merged[0].sources == tuple(p.id for p in twins)
    assert "said 2 times" in merged[0].text
    assert pager.is_current(merged[0])
    context = pager.step("Which tea does Ana like?", 0.99, 51)
    assert context.ids == (merged[0].id,)


def test_summaries_name_their_sources() -> None:
    pager = Pager(":memory:", config=SMALL)
    ana = [pager.write(f"Ana saw bird {i}.", entities=["Ana"], t=i) for i in range(3)]
    bo = [pager.write(f"Bo fixed bike {i}.", entities=["Bo"], t=3 + i) for i in range(3)]
    fact = tea(pager, "mint", 7)
    pager.write("Cy slept.", entities=["Cy"], t=8)
    pager.idle(20)
    derived = [p for p in pager.pages if p.derived]
    by_name = {p.entities: p for p in derived}
    assert by_name["Ana",].sources == (*(p.id for p in ana), fact.id)
    assert by_name["Bo",].sources == tuple(p.id for p in bo)
    top = by_name["Ana", "Bo"]
    assert set(top.sources) == {by_name["Ana",].id, by_name["Bo",].id}
    assert pager.store.epochs("main") == {0: top.id}
    assert pager.store.descendants([fact.id]) == {by_name["Ana",].id, top.id}
    assert pager.idle(21) == []


def test_summaries_respect_their_token_budget_and_skip_repeats() -> None:
    pages = [make_page(i, 0, Body("event", f"Ana walked to stop {i % 20}.", ("Ana",), i)) for i in range(40)]
    (digest,) = digest_entities(pages, (0, 99), 3, 30)
    lines = digest.body.lines
    assert 0 < len(lines) <= 4
    assert len({x.text for x in lines}) == len(lines)
    assert digest_entities(pages[:2], (0, 99), 3, 30) == []
    assert overview([], (0, 99)) is None
    assert merge_duplicates(pages) == []


def test_outdated_lines_leave_a_summary() -> None:
    pager = Pager(":memory:", config=SMALL)
    tea(pager, "sencha", 0)
    for i in range(3):
        pager.write(f"Ana drank tea number {i}.", entities=["Ana"], t=1 + i)
    pager.idle(20)
    (digest,) = [p for p in pager.pages if p.kind == "summary"]
    before = pager._view(digest)
    assert "sencha" in before.text
    tea(pager, "oolong", 21)
    after = pager._view(digest)
    assert "sencha" not in after.text
    assert after.tokens < before.tokens
    assert "sencha" in digest.text


def test_editing_a_page_redoes_its_epoch() -> None:
    pager = Pager(":memory:", config=SMALL)
    pages = [pager.write(f"Ana saw bird {i}.", entities=["Ana"], t=i) for i in range(3)]
    pager.idle(20)
    new = pager.update(pages[0].id, "Ana saw a heron.")
    assert not [p for p in pager.pages if p.derived]
    assert pager.idle(20) == [0]
    (digest,) = [p for p in pager.pages if p.derived]
    assert new.id in digest.sources
    assert "heron" in digest.text
    with pytest.raises(ValueError, match="derived"):
        pager.update(digest.id, "x")


def test_sleep_can_be_switched_off() -> None:
    pager = Pager(":memory:", config=Config(epoch_steps=10, sleep_after=0, sleep=False, supersede=False))
    old = tea(pager, "sencha", 0)
    tea(pager, "oolong", 1)
    assert pager.idle(100) == []
    assert old.id in pager.resident().ids
    assert "superseded" not in pager.resident().text()
