"""The benchmark: recall of the current value against the context budget, for the pager and its rivals.

All methods are the same pager with different switches. Storage, embedding, index and token
counts are the same.
"""

from __future__ import annotations

import os
from collections.abc import Iterable, Mapping
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass, field, replace
from itertools import product
from multiprocessing import get_context
from typing import Any, Final

import numpy as np

from chronos_pager import mbb, residue
from chronos_pager.api import Config, Pager
from chronos_pager.host import Temper, run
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
    knobs: Mapping[str, tuple[float, ...]] = field(default_factory=dict)
    """Settings to vary one at a time, for ours only."""
    summary_sizes: tuple[int, ...] = (96,)
    erasure_steps: int = 600
    erasures: int = 20


KNOB_BUDGET: Final = 512


QUICK: Final = Plan((256, 1024), 600, 1)
FULL: Final = Plan(
    (128, 256, 512, 1024, 2048),
    5_000,
    2,
    knobs={"fault_k": (0.5, 1.0, 1.5, 2.0, 2.5, 3.0), "overconfident": (0.0, 0.05, 0.1, 0.2, 0.4)},
    summary_sizes=(24, 48, 96, 192),
    erasure_steps=2_000,
    erasures=100,
)


@dataclass(frozen=True, slots=True)
class Job:
    config: Config
    workload: str
    steps: int
    seed: int
    temper: Temper = field(default_factory=Temper)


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
    for outcome in run(pager, make_history(job.workload, job.steps, job.seed), job.seed, job.temper):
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


@dataclass(frozen=True, slots=True)
class Results:
    recall: list[dict[str, Any]]
    knobs: list[dict[str, Any]]
    erasure: list[dict[str, Any]]


def _knob_job(plan: Plan, seed: int, knob: str, value: float, workload: str, i: int) -> Job:
    config, temper = Config(context_budget_tokens=KNOB_BUDGET), Temper()
    if knob == "fault_k":
        config = replace(config, fault_k=value)
    else:
        temper = replace(temper, overconfident=value)
    return Job(config, workload, plan.steps, seed + i, temper)


def measure(plan: Plan, seed: int, workers: int | None = None) -> Results:
    """Everything in ``plan``. Rows come per method, workload and budget, and once over all workloads."""

    def job(method: str, budget: int, workload: str, i: int) -> Job:
        config = replace(plan.methods[method], context_budget_tokens=budget)
        return Job(config, workload, plan.steps, seed + i)

    histories = list(product(plan.workloads, range(plan.seeds)))
    settings = [(knob, value) for knob, values in plan.knobs.items() for value in values]
    jobs = {job(m, b, w, i): None for m in plan.methods for b in plan.budgets for w, i in histories}
    jobs |= {_knob_job(plan, seed, k, v, w, i): None for k, v in settings for w, i in histories}
    erasing = residue.requests(plan.summary_sizes, plan.erasure_steps, plan.erasures, seed)

    # One BLAS thread per process: the matrices are small and the processes already use every core.
    os.environ.setdefault("OPENBLAS_NUM_THREADS", "1")
    with ProcessPoolExecutor(workers or max(1, (os.cpu_count() or 1) - 2), get_context("spawn")) as pool:
        played = pool.map(play, jobs)
        erased = list(pool.map(residue.measure, erasing))
        tallies = dict(zip(jobs, played, strict=True))

    def pooled(wanted: Iterable[Job]) -> Tally:
        total = Tally()
        for one in wanted:
            total.add(tallies[one])
        return total

    recall = []
    for method, budget in product(plan.methods, plan.budgets):
        for name in (*plan.workloads, "all"):
            chosen = [job(method, budget, w, i) for w, i in histories if name in (w, "all")]
            recall.append(_row(method, name, budget, pooled(chosen), seed))
    knobs = []
    for knob, value in settings:
        tally = pooled(_knob_job(plan, seed, knob, value, w, i) for w, i in histories)
        knobs.append({"knob": knob, "value": value, **_row("ours", "all", KNOB_BUDGET, tally, seed)})
    return Results(recall, knobs, residue.rows(erasing, erased, seed))


def details(results: Results, plan: Plan, command: str) -> dict[str, Any]:
    """Everything measured: recall and costs per workload, single settings varied, and erasure."""
    return {
        "generated_by": command,
        "steps_per_run": plan.steps,
        "runs_per_workload": plan.seeds,
        "rows": results.recall,
        "knobs": results.knobs,
        "erasure": {"steps": plan.erasure_steps, "erasures_per_run": plan.erasures, "rows": results.erasure},
    }


def document(results: Results, seed: int, command: str) -> dict[str, Any]:
    """The MBB document: recall over all workloads, and erasure residue as an extra task."""
    fields = ("budget", "quality", "ci_low", "ci_high", "n")
    runs: dict[str, list[dict[str, Any]]] = {}
    for row in results.recall:
        if row["workload"] == "all":
            runs.setdefault(row["method"], []).append({k: row[k] for k in fields})
    doc = mbb.document(
        "long_horizon_recall",
        "current_value_recall",
        [{"method": m, "points": points} for m, points in runs.items()],
        seed,
        command,
    )
    doc["extra_tasks"] = [residue.task(results.erasure)]
    return doc
