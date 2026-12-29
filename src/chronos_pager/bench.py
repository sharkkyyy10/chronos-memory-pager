"""Reference without a pager: how often is an old note still inside a fixed context window?"""

from __future__ import annotations

from typing import Any, Final

import numpy as np
import numpy.typing as npt

from chronos_pager import mbb
from chronos_pager.rng import rng

BUDGETS: Final = (128, 256, 512, 1024, 2048)
NOTES: Final = 400


def survival(policy: str, budget: int, n: int, seed: int) -> npt.NDArray[np.float64]:
    """For ``n`` random notes out of a history of ``NOTES``: 1 if the window still holds it, else 0."""
    hits = np.empty(n)
    for i in range(n):
        gen = rng(seed, i)
        sizes = gen.integers(8, 25, NOTES)
        order = np.arange(NOTES)[::-1] if policy == "recent" else gen.permutation(NOTES)
        held = order[np.cumsum(sizes[order]) <= budget]
        hits[i] = float(gen.integers(NOTES) in held)
    return hits


def bench(n: int, seed: int, command: str) -> dict[str, Any]:
    """MBB document of the two window policies."""
    names = {"recent": "recent_window", "random": "baseline:random_notes"}
    runs = [
        {"method": name, "points": [mbb.point(b, survival(policy, b, n, seed), seed) for b in BUDGETS]}
        for policy, name in names.items()
    ]
    return mbb.document("note_survival", "surviving_fraction", runs, seed, command)
