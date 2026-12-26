"""Watches: a research made again on its own.

R-60  A watch runs at its hour, Paris time, every day, week (chosen weekday) or month
      (chosen day, or the last one of a shorter month).
R-61  A run missed while the app was stopped is made once at the start, not several times.
R-62  A run that is refused or fails is tried again an hour later, three times in all. The first
      failure is told, and stays visible until a run succeeds.
"""

from calendar import monthrange
from datetime import datetime, timedelta
from typing import Literal

from scout.domain.clock import PARIS

Every = Literal["day", "week", "month"]


def next_run(every: Every, hour: int, after: float, chosen: int) -> float:
    """First date after `after`. chosen: weekday (0 = Monday), or day of the month (1 to 31)."""
    day = datetime.fromtimestamp(after, PARIS).date()
    while True:
        due = (
            every == "day"
            or (every == "week" and day.weekday() == chosen)
            or (every == "month" and day.day == min(chosen, monthrange(day.year, day.month)[1]))
        )
        at = datetime(day.year, day.month, day.day, hour, tzinfo=PARIS).timestamp()
        if due and at > after:
            return at
        day += timedelta(days=1)
