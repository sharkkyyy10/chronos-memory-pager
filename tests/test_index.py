import numpy as np
from hypothesis import given, settings
from hypothesis import strategies as st

from chronos_pager.embed import cosine, embed
from chronos_pager.index import ENTITY_WEIGHT, FlatIndex
from chronos_pager.pages import Body, Page, make_page

VOCAB = ["ana", "tea", "blue", "task", "rain", "seven", "moved", "likes"]
NAMES = ["Ana", "Bo", "Cy"]
notes = st.tuples(st.lists(st.sampled_from(VOCAB), min_size=1, max_size=5), st.sets(st.sampled_from(NAMES)))


def page(i: int, note: tuple[list[str], set[str]]) -> Page:
    return make_page(i, 0, Body("event", " ".join(note[0]), tuple(sorted(note[1])), i // 3))


@settings(max_examples=60, deadline=None)
@given(st.lists(notes, min_size=1, max_size=40), st.data())
def test_search_matches_brute_force(items: list[tuple[list[str], set[str]]], data: st.DataObject) -> None:
    pages = [page(i, x) for i, x in enumerate(items)]
    index = FlatIndex()
    for p in pages:
        index.add(p)
    gone = data.draw(st.sets(st.sampled_from(range(len(pages)))))
    for i in gone:
        index.remove(i)
    query = " ".join(data.draw(st.lists(st.sampled_from(VOCAB), min_size=1, max_size=4)))
    wanted = sorted(data.draw(st.sets(st.sampled_from(NAMES))))
    k = data.draw(st.integers(1, 6))
    skip = data.draw(st.sets(st.sampled_from(range(len(pages)))))
    q = embed(query)

    def score(p: Page) -> float:
        total = float(cosine(p.embedding[None], q)[0])
        for name in wanted:
            if name in p.entities:
                total += ENTITY_WEIGHT / len(wanted)
        return total

    alive = [p for p in pages if p.id not in gone and p.id not in skip]
    expected = sorted(alive, key=lambda p: (score(p), p.order), reverse=True)[:k]
    assert [p.id for _, p in index.search(q, wanted, k, skip)] == [p.id for p in expected]
    assert len(index) == len(pages) - len(gone)


def test_growth_and_entities() -> None:
    index = FlatIndex()
    for i in range(200):
        index.add(page(i, (["tea", VOCAB[i % 8]], {NAMES[i % 3]})))
    assert index.with_entity("ana") == {i for i in range(200) if i % 3 == 0}
    assert index.known(["ANA", "Zed"]) == ["ANA"]
    for i in range(0, 200, 3):
        index.remove(i)
    assert index.known(["Ana"]) == []
    index.remove(0)  # removing twice is harmless
    assert index.search(np.zeros(256, dtype=np.float32), [], 0) == []
