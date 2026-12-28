"""Spending caps.

R-01  Caps are per research, and per calendar month (Paris): all, per token, per project.
      No value = unlimited.
R-02  A call starts only if its worst case fits under every cap, whatever runs in parallel.
R-03  The cost of the final report is set aside from the start: a capped research still ends
      with a report. If even a brief one does not fit any more, the research fails with the cap as
      its error: nothing read is lost, and it goes on from there once the cap is raised.
R-04  A caller may lower the cap of its research, never raise it: only the person can.
      The cap that the person sets to resume a research replaces the general one.
R-05  A cap that changes holds at once, for what is already running too.
R-05b The money set aside for the reports counts for the researches that run in parallel.
R-09: see scout.prices.
"""

from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field

from scout.domain.errors import BudgetReached


def effective_cap(*caps: float | None) -> float | None:
    """R-04: the lowest of the caps that are set."""
    known = [c for c in caps if c is not None]
    return min(known) if known else None


@dataclass
class Hold:
    """Committed but not yet spent. Shared by all the researches under the same cap."""

    amount: float = 0.0


@dataclass
class Limit:
    code: str
    # A function is read again at each check: a cap lowered now holds for what already runs.
    cap: float | Callable[[], float | None] | None
    spent: Callable[[], float]
    held: Hold = field(default_factory=Hold)

    def value(self) -> float | None:
        return self.cap() if callable(self.cap) else self.cap

    def fits(self, amount: float) -> bool:
        cap = self.value()
        return cap is None or self.spent() + self.held.amount + amount <= cap + 1e-9


class Budget:
    def __init__(self, limits: Sequence[Limit] = ()) -> None:
        self.limits = list(limits)
        self.reserve = 0.0

    def set_aside(self, amount: float) -> None:
        """R-03, R-05b: kept for the report, and seen by everyone under the same caps."""
        for limit in self.limits:
            limit.held.amount += amount - self.reserve
        self.reserve = amount

    def room(self) -> float | None:
        """What this research may still spend, its own reserve included. None = no cap."""
        left = [
            cap - limit.spent() - limit.held.amount + self.reserve
            for limit in self.limits
            if (cap := limit.value()) is not None
        ]
        return max(0.0, min(left)) if left else None

    @contextmanager
    def hold(self, worst: float, final: bool = False) -> Iterator[None]:
        """Set `worst` aside while the call runs; the caller records the real cost meanwhile."""
        if worst > 0:
            # The reserve is already held: only the report may use it.
            own = self.reserve if final else 0.0
            for limit in self.limits:
                if not limit.fits(worst - own):
                    raise BudgetReached(limit.code)
        for limit in self.limits:
            limit.held.amount += worst
        try:
            yield
        finally:
            for limit in self.limits:
                limit.held.amount -= worst
