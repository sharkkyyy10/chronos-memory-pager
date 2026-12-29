"""How much of an erased memory can still be read? In the spirit of the Forgetting Residue Score.

A consolidated history gets erasure requests. One request covers a sentence and every page the agent was
told it on. After each request we look for that sentence in everything that can still be read, and at the
end once more in a backup from before the first request, opened with the key file of today.

* ``ours``: the keys are destroyed; both checks run on the real files.
* ``raw_delete_only``: the written pages are deleted, the summaries stay.
* ``cascade_delete``: the pages and everything derived from them are deleted from the live database.

The two baselines store plain text, so their backups still hold everything.
"""

from __future__ import annotations

import shutil
import sqlite3
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final

import numpy as np

from chronos_pager import mbb
from chronos_pager.api import Config, Pager
from chronos_pager.host import IDLE_EVERY, tell
from chronos_pager.pages import Page
from chronos_pager.rng import rng
from chronos_pager.store import Store
from chronos_pager.workload import DOMAINS, make_history

METHODS: Final = ("ours", "baseline:raw_delete_only", "baseline:cascade_delete")


@dataclass(frozen=True, slots=True)
class Request:
    """One history whose summaries may hold ``summary_tokens`` tokens."""

    workload: str
    summary_tokens: int
    steps: int
    erasures: int
    seed: int


def _found(text: str, pages: list[Page]) -> int:
    return int(any(text in p.text for p in pages))


def measure(job: Request) -> dict[str, Any]:
    """Residue per erased sentence, live and in the backup, and what became of the summaries."""
    with tempfile.TemporaryDirectory() as folder:
        path, backup = Path(folder) / "m.db", Path(folder) / "backup.db"
        store = Store(path, durable=False)
        pager = Pager(store, config=Config(summary_tokens=job.summary_tokens))
        for step in make_history(job.workload, job.steps, job.seed):
            tell(pager, step)
            if step.t % IDLE_EVERY == IDLE_EVERY - 1:
                pager.idle(step.t)
        copy = sqlite3.connect(backup)
        store._db.backup(copy)
        copy.close()

        done = store.epochs(pager.namespace)
        texts = sorted({p.text for p in pager.pages if not p.derived and p.epoch in done})
        picked = rng(job.seed, 11).choice(len(texts), size=min(job.erasures, len(texts)), replace=False)
        before = sum(p.derived for p in pager.pages)
        live: dict[str, list[int]] = {m: [] for m in METHODS}
        verified = lost = 0
        for i in picked:
            text = texts[int(i)]
            pages = pager.pages
            sources = {p.id for p in pages if not p.derived and p.text == text}
            tree = sources | store.descendants(sources)
            live["baseline:raw_delete_only"].append(_found(text, [p for p in pages if p.id not in sources]))
            live["baseline:cascade_delete"].append(_found(text, [p for p in pages if p.id not in tree]))
            receipt = pager.erase(sources)
            lost += len(receipt.pages) - len(sources)
            live["ours"].append(_found(text, list(store.pages.values())))
            verified += store.verify_erasure(min(sources)).ok
            pager.idle()
        after = sum(p.derived for p in pager.pages)
        store.close()

        shutil.copy(f"{path}.vault", f"{backup}.vault")
        restored = Store(backup, durable=False)
        old = list(restored.pages.values())
        ours_in_backup = [_found(texts[int(i)], old) for i in picked]
        restored.close()
    everything = [1] * len(picked)
    return {
        "live": live,
        "backup": {"ours": ours_in_backup, METHODS[1]: everything, METHODS[2]: everything},
        "verified": verified,
        "summaries_lost": lost,
        "derived_before": before,
        "derived_after": after,
    }


def rows(jobs: list[Request], results: list[dict[str, Any]], seed: int) -> list[dict[str, Any]]:
    """One row per method and summary size, over all workloads."""
    out = []
    for method in METHODS:
        for size in sorted({j.summary_tokens for j in jobs}):
            mine = [r for j, r in zip(jobs, results, strict=True) if j.summary_tokens == size]
            live = np.array([x for r in mine for x in r["live"][method]], dtype=float)
            backup = np.array([x for r in mine for x in r["backup"][method]], dtype=float)
            row = {"method": method, **mbb.point(size, live, seed), "backup_residue": float(backup.mean())}
            if method == "ours":
                row |= {k: sum(r[k] for r in mine) for k in ("verified", "summaries_lost")}
                row["derived_before"] = sum(r["derived_before"] for r in mine)
                row["derived_after"] = sum(r["derived_after"] for r in mine)
            out.append(row)
    return out


def requests(sizes: tuple[int, ...], steps: int, erasures: int, seed: int) -> list[Request]:
    return [Request(w, size, steps, erasures, seed) for size in sizes for w in DOMAINS]


def task(found: list[dict[str, Any]]) -> dict[str, Any]:
    """The second task of the MBB document. Lower is better."""
    fields = ("budget", "quality", "ci_low", "ci_high", "n")
    return {
        "task": "erasure_residue",
        "quality_metric": "forgetting_residue (share of erased sentences still readable, lower is better)",
        "budget_unit": "tokens",
        "budget_meaning": "largest size of a summary",
        "runs": [
            {"method": m, "points": [{k: r[k] for k in fields} for r in found if r["method"] == m]}
            for m in METHODS
        ],
    }
