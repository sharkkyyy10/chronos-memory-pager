"""Record a run for the site: every page once, then only what changed at each step."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import replace
from typing import Any, Final

from chronos_pager.api import Config, Pager
from chronos_pager.host import IDLE_EVERY, Outcome, ask, tell
from chronos_pager.pages import Page
from chronos_pager.workload import Step, make_history

BUDGET: Final = 400
CHILD: Final = "scout"


class _Recorder:
    """Watches one agent and notes what changed since the last step."""

    def __init__(self, pager: Pager, seen: dict[int, dict[str, Any]]) -> None:
        self.pager = pager
        self.seen = seen
        """Every page met so far, shared by all recorders."""
        self.resident: set[int] = set()
        self.cold: set[int] = set()
        self.shown: dict[int, str] = {}
        self.steps: list[dict[str, Any]] = []

    def _is_overview(self, page: Page) -> bool:
        kinds = {self.pager.store.pages[s].kind for s in page.sources}
        return kinds == {"summary"}

    def note(self, outcome: Outcome, slept: list[int]) -> None:
        for page in self.pager.pages:
            if page.id not in self.seen:
                self.seen[page.id] = {
                    "id": page.id,
                    "by": self.pager.namespace,
                    "kind": page.kind,
                    "epoch": page.epoch,
                    "t": page.created,
                    "born": outcome.step.t,
                    "tokens": page.tokens,
                    "text": page.text,
                    "about": "" if self._is_overview(page) else page.entities[0],
                    "sources": list(page.sources),
                }
        context = self.pager.resident()
        resident = set(context.ids)
        cold = {i for i, is_cold in self.pager.store.refs(self.pager.namespace).items() if is_cold}
        texts = {v.page.id: v.text for v in context.views}
        fault = next((c.fault for c in outcome.contexts if c.fault), None)
        step: dict[str, Any] = {
            "t": outcome.step.t,
            "query": outcome.step.query,
            "u": round(outcome.uncertainty, 3),
            "limit": round(outcome.limit, 3),
            "tokens": context.tokens,
            "count": len(resident),
        }
        optional = {
            "fault": fault.reason if fault else None,
            "deep": len([c for c in outcome.contexts if c.fault]) > 1,
            "in": sorted(resident - self.resident),
            "out": sorted(self.resident - resident),
            "cold": sorted(cold - self.cold),
            "warm": sorted(self.cold - cold),
            "text": {str(i): x for i, x in sorted(texts.items()) if self.shown.get(i) != x},
            "slept": slept,
        }
        step |= {k: v for k, v in optional.items() if v}
        if outcome.step.probe:
            step["probe"] = {"gold": outcome.step.probe.gold, "answer": outcome.answer}
        self.steps.append(step)
        self.resident, self.cold = resident, cold
        self.shown |= texts


def _play(recorder: _Recorder, steps: Iterable[Step], seed: int) -> None:
    pager = recorder.pager
    for step in steps:
        tell(pager, step)
        outcome = ask(pager, step, seed)
        slept = pager.idle(step.t) if step.t % IDLE_EVERY == IDLE_EVERY - 1 else []
        recorder.note(outcome, slept)


def record(workload: str, steps: int, seed: int, command: str) -> dict[str, Any]:
    """A run whose agent forks after five eighths of the way; the child then lives its own life."""
    config = Config(context_budget_tokens=BUDGET)
    seen: dict[int, dict[str, Any]] = {}
    main = _Recorder(Pager(":memory:", config=config), seen)
    history = make_history(workload, steps, seed)
    fork_at = steps * 5 // 8
    _play(main, history[:fork_at], seed)

    child = _Recorder(main.pager.fork(CHILD), seen)
    # The child hears a different story. Its questions have no known answers here.
    other = make_history(workload, steps, seed + 1)[fork_at : fork_at + steps // 4]
    _play(child, [replace(step, probe=None) for step in other], seed + 1)
    _play(main, history[fork_at:], seed)
    return {
        "generated_by": command,
        "workload": workload,
        "seed": seed,
        "budget": BUDGET,
        "epoch_steps": config.epoch_steps,
        "fork_at": fork_at,
        "pages": sorted(seen.values(), key=lambda p: p["id"]),
        "agents": {"main": main.steps, CHILD: child.steps},
    }
