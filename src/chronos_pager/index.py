"""Flat cosine index with an inverted index over entities."""

from __future__ import annotations

from collections.abc import Collection, Iterable
from typing import Final

import numpy as np
import numpy.typing as npt

from chronos_pager.embed import DIM, cosine
from chronos_pager.pages import Page

ENTITY_WEIGHT: Final = 0.5


class FlatIndex:
    """Exact nearest neighbours over the pages of one namespace."""

    def __init__(self) -> None:
        self._matrix: npt.NDArray[np.float32] = np.zeros((64, DIM), dtype=np.float32)
        self._pages: list[Page] = []
        self._row: dict[int, int] = {}
        self._entities: dict[str, set[int]] = {}

    def __len__(self) -> int:
        return len(self._pages)

    def __contains__(self, page_id: int) -> bool:
        return page_id in self._row

    def add(self, page: Page) -> None:
        if page.id in self._row:
            return
        n = len(self._pages)
        if n == len(self._matrix):
            self._matrix = np.concatenate([self._matrix, np.zeros_like(self._matrix)])
        self._matrix[n] = page.embedding
        self._pages.append(page)
        self._row[page.id] = n
        for entity in page.entities:
            self._entities.setdefault(entity.lower(), set()).add(page.id)

    def remove(self, page_id: int) -> None:
        """Forget a page; the last row takes its place."""
        row = self._row.pop(page_id, None)
        if row is None:
            return
        page, last = self._pages[row], self._pages.pop()
        if last.id != page_id:
            self._pages[row] = last
            self._row[last.id] = row
            self._matrix[row] = self._matrix[len(self._pages)]
        self._matrix[len(self._pages)] = 0
        for entity in page.entities:
            name = entity.lower()
            holders = self._entities.get(name)
            if holders is not None:
                holders.discard(page_id)
                if not holders:
                    del self._entities[name]

    def with_entity(self, entity: str) -> frozenset[int]:
        return frozenset(self._entities.get(entity.lower(), ()))

    def known(self, names: Iterable[str]) -> list[str]:
        """The names that some page mentions, in the given order."""
        return [name for name in names if name.lower() in self._entities]

    def search(
        self,
        vector: npt.NDArray[np.float32],
        entities: Collection[str],
        k: int,
        skip: Collection[int] = (),
    ) -> list[tuple[float, Page]]:
        """The best ``k`` pages by cosine plus the share of ``entities`` they mention; newer wins ties."""
        n = len(self._pages)
        if n == 0 or k <= 0:
            return []
        scores = cosine(self._matrix[:n], vector)
        for entity in entities:
            for page_id in self._entities.get(entity.lower(), ()):
                scores[self._row[page_id]] += ENTITY_WEIGHT / len(entities)
        for page_id in skip:
            row = self._row.get(page_id)
            if row is not None:
                scores[row] = -np.inf
        if n > 4 * k:
            limit = np.partition(scores, n - k)[n - k]
            rows = np.flatnonzero(scores >= limit)
        else:
            rows = np.arange(n)
        found = [(float(scores[r]), self._pages[r]) for r in rows if scores[r] > -np.inf]
        found.sort(key=lambda hit: (hit[0], hit[1].order), reverse=True)
        return found[:k]
