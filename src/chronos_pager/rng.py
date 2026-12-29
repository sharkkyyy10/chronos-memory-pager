"""The one place where seeded randomness is created."""

from __future__ import annotations

import numpy as np


def rng(seed: int, *stream: int) -> np.random.Generator:
    """A NumPy generator for ``seed``; extra integers select independent streams of the same seed."""
    return np.random.default_rng([seed, *stream])
