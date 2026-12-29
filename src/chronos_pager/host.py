"""A simulated host: it reads the context, answers probes and reports how unsure it is.

The noise model, per step:

* nothing needed, or the needed value is in context: uncertainty about 0.30 (standard deviation 0.06);
* the needed value is missing: about 0.75 (0.10), except that one time in twenty the host is sure anyway;
* only an outdated value is in context: the host notices half of the time, and otherwise answers with it;
* one step in thirty is a false alarm.

If the host is still unsure after a step, it asks once more before it answers. The draws depend on
the seed and the step only, so every method meets the same noise.
"""

from __future__ import annotations

from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from typing import Final

import numpy as np

from chronos_pager.api import Context, Pager
from chronos_pager.pages import Key
from chronos_pager.rng import rng
from chronos_pager.workload import Step

CALM: Final = (0.30, 0.06)
UNSURE: Final = (0.75, 0.10)
IDLE_EVERY: Final = 50


@dataclass(frozen=True, slots=True)
class Temper:
    """How well the host knows what it does not know."""

    overconfident: float = 0.05
    notices_outdated: float = 0.5
    false_alarm: float = 1 / 30


def read(context: Context, key: Key) -> str | None:
    """The most recent statement about ``key`` in the context."""
    stated = [(t, i, value) for i, v in enumerate(context.views) for k, value, t in v.facts if k == key]
    return max(stated)[2] if stated else None


@dataclass(frozen=True, slots=True)
class Outcome:
    """What happened at one step."""

    step: Step
    uncertainty: float
    contexts: tuple[Context, ...]
    answer: str | None = None
    limit: float = 1.0
    """The level above which the uncertainty counted as a spike."""

    @property
    def context(self) -> Context:
        return self.contexts[-1]

    @property
    def correct(self) -> bool:
        return self.step.probe is not None and self.answer == self.step.probe.gold

    @property
    def stale(self) -> bool:
        return self.step.probe is not None and self.answer in self.step.probe.former

    @property
    def faulted(self) -> bool:
        return any(c.fault for c in self.contexts)

    @property
    def loaded_tokens(self) -> int:
        return sum(c.loaded_tokens for c in self.contexts)


def _level(spec: tuple[float, float], noise: float) -> float:
    return float(np.clip(spec[0] + spec[1] * noise, 0.0, 1.0))


def tell(pager: Pager, step: Step) -> None:
    """Write the step's memory, if it has one."""
    if step.memory:
        m = step.memory
        pager.write(m.text, m.kind, (m.entity, *m.others), step.t, m.attribute, m.value)


def ask(pager: Pager, step: Step, seed: int, temper: Temper = Temper()) -> Outcome:
    """One query, with a second try if the host is still unsure."""
    gen = rng(seed, 7, step.t)
    noise, retry_noise = (float(x) for x in gen.standard_normal(2))
    sure_anyway = gen.random() < temper.overconfident
    notices = gen.random() < temper.notices_outdated
    alarmed = gen.random() < temper.false_alarm

    def unsure(context: Context) -> bool:
        if step.probe is None:
            return alarmed
        answer = read(context, step.probe.key)
        if answer == step.probe.gold:
            return alarmed
        return not sure_anyway if answer is None else notices

    uncertainty = _level(UNSURE if unsure(pager.resident()) else CALM, noise)
    limit = pager.fault_threshold
    contexts = [pager.step(step.query, uncertainty, step.t)]
    if step.probe is None:
        return Outcome(step, uncertainty, tuple(contexts), None, limit)
    if read(contexts[0], step.probe.key) != step.probe.gold and unsure(contexts[0]):
        contexts.append(pager.step(step.query, _level(UNSURE, retry_noise), step.t))
    return Outcome(step, uncertainty, tuple(contexts), read(contexts[-1], step.probe.key), limit)


def run(pager: Pager, steps: Sequence[Step], seed: int, temper: Temper = Temper()) -> Iterator[Outcome]:
    """Play a whole history. The agent is idle for a moment every ``IDLE_EVERY`` steps."""
    for step in steps:
        tell(pager, step)
        yield ask(pager, step, seed, temper)
        if step.t % IDLE_EVERY == IDLE_EVERY - 1:
            pager.idle(step.t)
