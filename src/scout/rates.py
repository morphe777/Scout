"""What a dollar is worth in euros: the reference rate of the European Central Bank.

R-08  Read once a day, unless the person prefers to type it. Without an answer, the last rate
      known stays and the next try comes an hour later; the settings say so. No research waits.
"""

import logging
import re
from typing import Any

import httpx

from scout.db import transaction
from scout.domain.clock import now, today
from scout.domain.errors import ScoutError
from scout.store import Store

log = logging.getLogger("scout.rates")

ECB = "https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml"
RETRY_S = 3600


def read_ecb(text: str) -> tuple[str, float]:
    """Day of the rate, and euros for one dollar (the bank gives dollars for one euro)."""
    day = re.search(r"""time=["'](\d{4}-\d\d-\d\d)["']""", text)
    usd = re.search(r"""currency=["']USD["']\s+rate=["'](\d+(?:\.\d+)?)["']""", text)
    if not day or not usd or not 0.1 < float(usd[1]) < 10:
        raise ValueError("unexpected answer")
    return day[1], round(1 / float(usd[1]), 4)


class Rates:
    def __init__(self, store: Store, client: httpx.AsyncClient) -> None:
        self.store = store
        self.client = client
        self.tried = 0.0

    def _known(self) -> dict[str, Any] | None:
        """The last rate read, unless another one was typed since."""
        last = self.store.note("rate")
        return last if last and last["usd_eur"] == self.store.settings()["usd_eur"] else None

    def state(self) -> dict[str, Any]:
        """rate_day: day of the bank's rate, null when it was typed."""
        known = self._known()
        return {
            "rate_day": known["day"] if known else None,
            "rate_error": self.store.note("rate_error"),
        }

    def due(self) -> bool:
        if not self.store.settings()["rate_auto"] or now() - self.tried < RETRY_S:
            return False
        known = self._known()
        return known is None or today(known["at"]) != today(now())

    async def update(self, daily: bool = False) -> None:
        """daily: gives way to the person who turned it off meanwhile."""
        self.tried = now()
        try:
            response = await self.client.get(ECB, timeout=15)
            if response.status_code != 200:
                raise ValueError(f"HTTP {response.status_code}")
            day, usd_eur = read_ecb(response.text)
        except (httpx.HTTPError, ValueError) as e:
            detail = str(e) if isinstance(e, ValueError) else type(e).__name__
            self.store.save_note("rate_error", detail)
            log.warning("rate of the dollar not read: %s", detail)
            raise ScoutError("rate_failed", detail, 502) from e
        self.tried = 0.0  # the hour of patience is for a failure
        if daily and not self.store.settings()["rate_auto"]:
            return
        with transaction(self.store.conn):
            self.store.save_settings({"usd_eur": usd_eur})
            self.store.save_note("rate", {"day": day, "at": now(), "usd_eur": usd_eur})
            self.store.save_note("rate_error", None)
        log.info("1 USD = %s EUR, rate of %s", usd_eur, day)
