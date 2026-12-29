"""Sleep: turn the raw pages of one finished epoch into merged facts and short extractive summaries.

Everything here is a pure function of the epoch's own source pages. What a derived page depends on is exactly
what its ``sources`` list says, which is what erasure and counterfactual forks rely on.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace

import numpy as np

from chronos_pager.embed import cosine
from chronos_pager.pages import Body, Key, Line, Page, count_tokens, summary_text


@dataclass(frozen=True, slots=True)
class Derived:
    """A page to be written, and the pages it is computed from."""

    body: Body
    sources: tuple[int, ...]


def merge_duplicates(pages: Iterable[Page]) -> list[Derived]:
    """Facts that say the same thing become one, dated like the latest of them."""
    groups: dict[tuple[Key, str], list[Page]] = {}
    for page in sorted(pages, key=lambda p: p.order):
        if page.kind == "fact" and page.body.key is not None and page.body.value is not None:
            groups.setdefault((page.body.key, page.body.value), []).append(page)
    return [
        Derived(
            replace(group[-1].body, text=f"{group[-1].text} (said {len(group)} times)"),
            tuple(p.id for p in group),
        )
        for group in groups.values()
        if len(group) > 1
    ]


def _line(page: Page) -> Line:
    return Line(page.text, page.created, page.body.key, page.body.value)


def _central(pages: Sequence[Page], budget: int) -> list[Page]:
    """The pages closest to all others, as many as fit in ``budget`` tokens; repeated sentences count once."""
    matrix = np.stack([p.embedding for p in pages])
    centrality = cosine(matrix, matrix.sum(axis=0))
    ranked = sorted(range(len(pages)), key=lambda i: (-centrality[i], pages[i].order))
    chosen: list[Page] = []
    texts: set[str] = set()
    for i in ranked:
        page = pages[i]
        size = count_tokens(_line(page).render())
        if page.text not in texts and size <= budget:
            budget -= size
            texts.add(page.text)
            chosen.append(page)
    return sorted(chosen, key=lambda p: p.order)


def digest_entities(
    pages: Iterable[Page], span: tuple[int, int], min_lines: int, budget: int
) -> list[Derived]:
    """One summary per main entity: its events and the last value of each of its facts, most central first."""
    clusters: dict[str, list[Page]] = {}
    last: dict[Key, Page] = {}
    for page in sorted(pages, key=lambda p: p.order):
        if page.kind == "fact" and page.body.key is not None:
            last[page.body.key] = page
        elif page.entities:
            clusters.setdefault(page.entities[0].lower(), []).append(page)
    for (entity, _), page in last.items():
        if entity in clusters:
            clusters[entity].append(page)
    out = []
    for _, cluster in sorted(clusters.items()):
        if len(cluster) < min_lines:
            continue
        name = cluster[0].entities[0]
        lines = tuple(_line(p) for p in _central(cluster, budget))
        text = summary_text(f"{name}, steps {span[0]} to {span[1]}:", lines)
        created = max(p.created for p in cluster)
        body = Body("summary", text, (name,), created, lines=lines)
        out.append(Derived(body, tuple(sorted(p.id for p in cluster))))
    return out


def overview(digests: Sequence[Page], span: tuple[int, int]) -> Derived | None:
    """A summary of the epoch's summaries: the first line of each."""
    if len(digests) < 2:
        return None
    lines = tuple(sorted((d.body.lines[0] for d in digests if d.body.lines), key=lambda x: (x.t, x.text)))
    names = tuple(d.entities[0] for d in digests)
    text = summary_text(f"Overview of steps {span[0]} to {span[1]}:", lines)
    body = Body("summary", text, names, max(d.created for d in digests), lines=lines)
    return Derived(body, tuple(d.id for d in digests))
