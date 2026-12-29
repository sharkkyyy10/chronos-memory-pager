"""A 256-dimensional hashed n-gram embedding with whole-number entries.

Vectors are scaled to length ``SCALE`` and rounded. Any partial sum of a dot product of two of them stays
far below 2**24, so 32-bit floats add it up exactly, in any order. Rankings are therefore the same on
every CPU and with every BLAS library.
"""

from __future__ import annotations

import re
from itertools import pairwise
from math import fsum, sqrt
from typing import Final
from zlib import crc32

import numpy as np
import numpy.typing as npt

DIM: Final = 256
SCALE: Final = 1024
WORD_WEIGHT: Final = 2.0
_WORD: Final = re.compile(r"\w+")


def _features(text: str) -> tuple[list[int], list[float]]:
    words = _WORD.findall(text.lower())
    names = [f"w {w}" for w in words] + [f"b {a} {b}" for a, b in pairwise(words)]
    weights = [WORD_WEIGHT] * len(names)
    for word in words:
        padded = f"<{word}>"
        grams = [padded[i : i + 3] for i in range(len(padded) - 2)]
        names += grams
        weights += [1 / len(grams)] * len(grams)
    return [crc32(name.encode()) for name in names], weights


def embed(text: str) -> npt.NDArray[np.float32]:
    """Embed ``text``; the zero vector if it has no words."""
    hashes, weights = _features(text)
    out = np.zeros(DIM, dtype=np.float64)
    for h, w in zip(hashes, weights, strict=True):
        out[h % DIM] += w if (h >> 16) & 1 else -w
    norm = sqrt(fsum(out * out))  # fsum: the same on every CPU
    scaled: npt.NDArray[np.float32] = np.rint(out * (SCALE / norm) if norm else out).astype(np.float32)
    return scaled


def cosine(a: npt.NDArray[np.float32], b: npt.NDArray[np.float32]) -> npt.NDArray[np.float64]:
    """Similarity of rows of ``a`` with ``b``, exact up to one division."""
    products: npt.NDArray[np.float64] = (a @ b).astype(np.float64)
    return products / (SCALE * SCALE)
