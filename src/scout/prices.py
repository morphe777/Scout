"""What a research will cost at least, before it spends anything.

R-03  The report, its shorter second try and the grouping are set aside from the start.
R-08  A provider may bill more than the worst case of a call (it ignores the limit of an answer,
      counts hidden words, adds a fee): what the last calls of the same model and step have shown is
      applied to the next ones.
R-09  A cap under which the research could not end is refused before any spending, with the
      least that it needs.
"""

from math import ceil
from typing import Any

from scout.domain.calls import TYPE_OF
from scout.domain.errors import ScoutError
from scout.domain.profile import Profile
from scout.domain.research import volume
from scout.engines.registry import ENGINES
from scout.services import Services

DIGEST = 150_000  # characters of sources given to the report
TABLE = 40_000  # characters of collected data given to the report
LINE = 350  # characters of one record in a prompt
BATCH = 150  # records grouped in one call
SMALLEST = 20_000  # characters of sources below which a report is not worth its price
SHORT = 4500  # tokens of a brief report
PER_SOURCE = 1000  # characters of one source in the report, on average
PASSAGES = 45_000  # characters given to the model that checks the report
MAX_TOKENS = {"route": 1000, "look": 1500, "plan": 5000, "select": 6000, "read": 8000,
              "gaps": 5000, "group": 6000, "report": 14000, "verify": 3000, "follow": 5000,
              "project": 6000}  # fmt: skip


class Prices:
    """r: a research, or what it is about to be."""

    def __init__(self, services: Services, r: dict[str, Any]) -> None:
        self.s = services
        self.r = r
        self.p = Profile.model_validate(r["profile"])
        self.params = r["params"]
        self.passes, self.queries, self.pages = volume(self.p, self.params["depth"])
        self.asked = len(r["query"]) + len(r["context"]) + len(r["answer"])
        # What is always in the report, beside the sources.
        self.fixed = self.asked + 8000
        self.fixed += TABLE if self.p.records else 0
        self.fixed += TABLE // 2 if self.params.get("previous") else 0

    def cost(self, step: str, characters: int, tokens_out: int = 0) -> float:
        """The worst case, with the model that would serve now."""
        confidential = bool(self.params.get("confidential"))
        model = self.s.models(TYPE_OF[step], self.r["profile_id"], confidential)[0]
        worst = model.cost_eur(characters // 3, tokens_out or MAX_TOKENS[step])
        return worst * self.s.excess(model, step)

    def report(self, characters: int) -> float:
        return self.cost("report", characters + 9000)

    def short(self) -> float:
        """R-03: a brief report, if the long one does not fit in its limit."""
        return self.cost("report", self.fixed + SMALLEST + 9000, SHORT)

    def verify(self) -> float:
        return self.cost("verify", PASSAGES + 4500) if self.p.verify else 0.0

    def group(self) -> float:
        if not (self.p.records and self.p.records.group):
            return 0.0
        return self.cost("group", BATCH * LINE + 3000)

    def aside(self, room: float | None) -> float:
        """R-03. The report with a fair part of what may be read, a second try and the check, as
        long as they leave half of the money to search; never less than a brief report. Then the
        sources given to the report shrink before the report itself."""
        sources = min(DIGEST, SMALLEST + self.passes * self.pages * PER_SOURCE)
        full = self.report(self.fixed + sources) + self.short() + self.verify()
        return (full if room is None else max(self.short(), min(full, room / 2))) + self.group()

    def minimum(self) -> float:
        """R-09: the plan, the first searches, one page read, and what is set aside."""
        look = self.cost("look", 8000 + self.asked) if self.p.look_first else 0.0
        plan = self.cost("plan", 20000 + self.asked)
        page = self.s.store.settings()["page_chars"]
        read = self.cost("read", page + 10000 + self.asked)
        ready = [ENGINES[e] for e in self.p.engines if e in ENGINES]
        prices = [
            self.s.store.connector(e.connector)["cost_usd"] * e.units
            for e in ready
            if self.s.store.ready(e.connector)
        ]
        search: float = max(prices, default=0) * self.queries * self.s.store.settings()["usd_eur"]
        return look + plan + search + read + self.aside(0)

    def check(self) -> None:
        cap = self.s.budget({"id": "", "caller": "", "project": "", **self.r}).limits[0].value()
        if cap is not None and cap < (least := self.minimum()):
            raise ScoutError("cap_too_low", f"{ceil(least * 100) / 100:.2f}", 409)
