import numpy as np
import pytest
from hypothesis import given
from hypothesis import strategies as st

from chronos_pager.embed import DIM, SCALE, cosine, embed
from chronos_pager.pages import Body, Line, count_tokens, make_page, pack, unpack

words = st.text(max_size=60)
keys = st.none() | st.tuples(words, words)
lines = st.builds(Line, words, st.integers(0, 10**6), keys, st.none() | words)
bodies = st.builds(
    Body,
    st.sampled_from(["fact", "event", "summary"]),
    words,
    st.lists(words, min_size=1, max_size=3).map(tuple),
    st.integers(0, 10**6),
    st.none() | words,
    st.none() | words,
    st.lists(lines, max_size=4).map(tuple),
)


@given(bodies)
def test_pack_round_trips(body: Body) -> None:
    assert unpack(pack(body)) == body


@given(words, words)
def test_dot_products_are_exact_whole_numbers(a: str, b: str) -> None:
    va, vb = embed(a), embed(b)
    exact = sum(int(x) * int(y) for x, y in zip(va, vb, strict=True))
    assert float(va @ vb) == exact
    assert abs(exact) < 2**24


def test_embedding_is_stable_and_scaled() -> None:
    v = embed("Ana's favourite tea is sencha.")
    assert v.shape == (DIM,)
    assert abs(float(np.linalg.norm(v)) - SCALE) < 10
    assert np.array_equal(v, embed("Ana's favourite tea is sencha."))
    assert not embed("?!").any()


def test_similar_text_scores_higher() -> None:
    q = embed("What tea does Ana like?")
    near, far = embed("Ana's favourite tea is sencha."), embed("The build of task 7 is blocked.")
    assert cosine(near[None], q)[0] > cosine(far[None], q)[0]


def test_tokens_and_validation() -> None:
    assert count_tokens("Ana's tea, please.") == 7
    assert make_page(1, 0, Body("event", "one two", (), 3)).tokens == 4  # "@3 one two"
    with pytest.raises(ValueError, match="kind"):
        Body("rumour", "x", (), 0)
    with pytest.raises(ValueError, match="entity"):
        Body("fact", "x", (), 0, attribute="tea")
