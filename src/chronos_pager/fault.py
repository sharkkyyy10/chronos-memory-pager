"""When to page in: a spike of the host's uncertainty, or a name that nothing in context mentions."""

from __future__ import annotations

from dataclasses import dataclass
from math import sqrt
from typing import Final

TRIGGERS: Final = ("uncertainty", "entity", "always")


@dataclass(frozen=True, slots=True)
class Fault:
    """Why pages were fetched, and what the signal looked like."""

    reason: str
    uncertainty: float
    threshold: float


@dataclass(slots=True)
class Monitor:
    """Exponential moving average and variance of the uncertainty signal."""

    k: float = 1.5
    rate: float = 0.05
    floor: float = 0.05
    """Smallest standard deviation, so that a steady signal never counts as a spike."""
    mean: float = 0.3
    variance: float = 0.01

    @property
    def threshold(self) -> float:
        return self.mean + self.k * max(sqrt(self.variance), self.floor)

    def observe(self, uncertainty: float) -> bool:
        """Tell whether it is a spike. Spikes are averaged in clipped, so they cannot hide the next."""
        limit = self.threshold
        delta = min(uncertainty, limit) - self.mean
        self.mean += self.rate * delta
        self.variance = (1 - self.rate) * (self.variance + self.rate * delta * delta)
        return uncertainty > limit
