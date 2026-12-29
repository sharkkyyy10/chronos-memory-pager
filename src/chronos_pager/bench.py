"""The benchmark: recall of the current value against the context budget, for the pager and its rivals.

All methods are the same pager with different switches. Storage, embedding, index and token
counts are the same.
"""

from __future__ import annotations

import os
from collections.abc import Mapping, Sequence
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field, replace
from itertools import product
from multiprocessing import get_context
from typing import Any, Final

import numpy as np

from chronos_pager import mbb
from chronos_pager.api import Config, Pager
from chronos_pager.host import run
from chronos_pager.workload import DOMAINS, make_history

RAW: Final = Config(supersede=False, sleep=False)
FILL: Final = 10_000
"""A ``top_k`` that only the budget limits."""

METHODS: Final[dict[str, Config]] = {
    "ours": Config(),
    "baseline:always_retrieve": replace(RAW, triggers=("always",), top_k=FILL, min_score=-1.0),
    "baseline:recency_only": replace(RAW, triggers=(), eviction="recency"),
    "baseline:no_consolidation": RAW,
    "baseline:paging_lru": Config(triggers=("entity",), eviction="lru"),
    "ablation:no_sleep": Config(sleep=False),
    "ablation:always_retrieve_ours": Config(triggers=("always",), top_k=FILL, min_score=-1.0),
}


@dataclass(frozen=True, slots=True)
class Plan:
    """How large a run is."""

    budgets: tuple[int, ...]
    steps: int
    seeds: int
    methods: Mapping[str, Config] = field(default_factory=lambda: METHODS)
    workloads: tuple[str, ...] = tuple(DOMAINS)


QUICK: Final = Plan((256, 1024), 600, 1)
FULL: Final = Plan((128, 256, 512, 1024, 2048), 5_000, 2)


@dataclass(frozen=True, slots=True)
class Job:
    config: Config
    workload: str
    steps: int
    seed: int


@dataclass(slots=True)
class Tally:
    """Counts over one or more runs."""

    correct: list[int] = field(default_factory=list)
    stale: list[int] = field(default_factory=list)
    is_fact: list[int] = field(default_factory=list)
    steps: int = 0
    faults: int = 0
    loaded_tokens: int = 0
    context_tokens: int = 0
    hot_pages: int = 0
    pages: int = 0

    def add(self, other: Tally) -> None:
        self.correct += other.correct
        self.stale += other.stale
        self.is_fact += other.is_fact
        self.steps += other.steps
        self.faults += other.faults
        self.loaded_tokens += other.loaded_tokens
        self.context_tokens += other.context_tokens
        self.hot_pages += other.hot_pages
        self.pages += other.pages


def play(job: Job) -> Tally:
    """One method on one history."""
    pager = Pager(":memory:", config=job.config)
    facts = {a.name for a in DOMAINS[job.workload].attributes}
    tally = Tally()
    for outcome in run(pager, make_history(job.workload, job.steps, job.seed), job.seed):
        tally.steps += 1
        tally.faults += outcome.faulted
        tally.loaded_tokens += outcome.loaded_tokens
        tally.context_tokens += outcome.context.tokens
        if outcome.step.probe:
            tally.correct.append(int(outcome.correct))
            tally.stale.append(int(outcome.stale))
            tally.is_fact.append(int(outcome.step.probe.key[1] in facts))
    tally.hot_pages, tally.pages = pager.hot_pages, len(pager.pages)
    pager.close()
    return tally


def _row(method: str, workload: str, budget: int, tally: Tally, seed: int) -> dict[str, Any]:
    correct, stale = np.array(tally.correct, dtype=float), np.array(tally.stale, dtype=float)
    fact = np.array(tally.is_fact, dtype=bool)
    return {
        "method": method,
        "workload": workload,
        **mbb.point(budget, correct, seed),
        "fact_recall": round(float(correct[fact].mean()), 6),
        "event_recall": round(float(correct[~fact].mean()), 6),
        "stale_rate": round(float(stale.mean()), 6),
        "loaded_tokens_per_step": round(tally.loaded_tokens / tally.steps, 3),
        "context_tokens_per_step": round(tally.context_tokens / tally.steps, 3),
        "fault_rate": round(tally.faults / tally.steps, 6),
        "hot_share": round(tally.hot_pages / tally.pages, 6),
    }


def measure(plan: Plan, seed: int, workers: int | None = None) -> list[dict[str, Any]]:
    """One row per method, workload and budget, and one per method and budget over all workloads."""

    def job(method: str, budget: int, workload: str, i: int) -> Job:
        config = replace(plan.methods[method], context_budget_tokens=budget)
        return Job(config, workload, plan.steps, seed + i)

    jobs = [job(*x) for x in product(plan.methods, plan.budgets, plan.workloads, range(plan.seeds))]
    # One BLAS thread per process: the matrices are small and the processes already use every core.
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
    with ProcessPoolExecutor(workers or max(1, (os.cpu_count() or 1) - 2), get_context("spawn")) as pool:
        tallies = dict(zip(jobs, pool.map(play, jobs), strict=True))
    rows = []
    for method in plan.methods:
        for budget in plan.budgets:
            total = Tally()
            for workload in plan.workloads:
                part = Tally()
                for i in range(plan.seeds):
                    part.add(tallies[job(method, budget, workload, i)])
                rows.append(_row(method, workload, budget, part, seed))
                total.add(part)
            rows.append(_row(method, "all", budget, total, seed))
    return rows


def details(rows: list[dict[str, Any]], plan: Plan, command: str) -> dict[str, Any]:
    """Everything measured, per workload: recall, outdated answers, tokens loaded, faults."""
    return {
        "generated_by": command,
        "steps_per_run": plan.steps,
        "runs_per_workload": plan.seeds,
        "rows": rows,
    }


def document(rows: Sequence[dict[str, Any]], seed: int, command: str) -> dict[str, Any]:
    """The MBB document made of the rows over all workloads."""
    fields = ("budget", "quality", "ci_low", "ci_high", "n")
    runs: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        if row["workload"] == "all":
            runs.setdefault(row["method"], []).append({k: row[k] for k in fields})
    return mbb.document(
        "long_horizon_recall",
        "current_value_recall",
        [{"method": m, "points": points} for m, points in runs.items()],
        seed,
        command,
    )
