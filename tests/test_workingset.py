import pytest

from chronos_pager.pages import Body, make_page
from chronos_pager.workingset import WorkingSet

PAGES = {i: make_page(i, 0, Body("event", f"note {i}", (), i)) for i in range(1, 6)}


def test_score_counts_uses_in_the_window_and_decays() -> None:
    ws = WorkingSet(window=10, half_life=5)
    for t in (0, 4, 8):
        ws.use(1, t)
    ws.use(1, 8)  # the same step counts once
    assert ws.score(1, 8) == 3
    assert ws.score(1, 13) == pytest.approx(2 * 0.5)
    assert ws.score(1, 18) == 0


def test_expiry_spares_pinned_pages() -> None:
    ws = WorkingSet(window=10)
    ws.use(1, 0)
    ws.use(2, 0)
    ws.use(3, 5)
    ws.pins.add(2)
    assert ws.expire(10) == [1]
    assert set(ws.uses) == {2, 3}


def test_fit_evicts_low_scores_first_and_fetched_pages_last() -> None:
    ws = WorkingSet(window=100, half_life=50)
    for page_id, steps in {1: [9], 2: [7, 8, 9], 3: [2], 4: [9], 5: [1]}.items():
        for t in steps:
            ws.use(page_id, t)
    ws.pins.add(5)
    gone = ws.fit(dict.fromkeys(range(1, 6), 10), 30, 9, PAGES, fetched=[4])
    assert gone == [3, 1]
    assert ws.fit(dict.fromkeys(range(1, 6), 10), 20, 9, PAGES, fetched=[4]) == [2]
    assert ws.fit(dict.fromkeys(range(1, 6), 10), 0, 9, PAGES, fetched=[4]) == [4]
    assert set(ws.uses) == {5}
