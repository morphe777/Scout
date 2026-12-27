"""Tells the person, through the web address they gave, what waits for them (R-70).

One JSON object is posted: event, title, message, url. A failure is kept to be shown in the
settings; it never stops nor delays a research.
"""

import asyncio
import logging
from typing import Any

import httpx

from scout.domain.clock import today
from scout.domain.errors import ScoutError
from scout.net import bad_certificate
from scout.store import Store

log = logging.getLogger("scout.notify")

TEXTS = {
    "fr": {
        "test": ("Scout", "Les alertes arrivent bien."),
        "watch_done": ("Veille : {name}", "{text}"),
        "watch_failed": ("Veille en échec : {name}", "Code : {text}"),
        "needs_input": ("Scout a une question", "{text}"),
        "budget": ("Plafond du mois : {text} %", "Dépensé : {spent} € sur {cap} €."),
    },
    "en": {
        "test": ("Scout", "Alerts do arrive."),
        "watch_done": ("Watch: {name}", "{text}"),
        "watch_failed": ("Watch failed: {name}", "Code: {text}"),
        "needs_input": ("Scout has a question", "{text}"),
        "budget": ("Monthly cap: {text}%", "Spent: €{spent} of €{cap}."),
    },
}


class Notifier:
    def __init__(self, store: Store, client: httpx.AsyncClient) -> None:
        self.store = store
        self.client = client
        self.error: str | None = None
        self.tasks: set[asyncio.Task[None]] = set()

    def send(self, event: str, path: str = "", **values: str) -> None:
        """Does not wait for the answer."""
        s = self.store.settings()
        if not s["webhook_url"]:
            return
        title, message = TEXTS[self.store.language()][event]
        for key, value in values.items():
            title = title.replace(f"{{{key}}}", value)
            message = message.replace(f"{{{key}}}", value)
        body = {
            "event": event, "title": title, "message": message[:1000],
            "url": f"{s['public_url'].rstrip('/')}{path}" if s["public_url"] else "",
        }  # fmt: skip
        task = asyncio.create_task(self._post(s["webhook_url"], body))
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

    async def _post(self, url: str, body: dict[str, Any]) -> None:
        self.error = None
        try:
            response = await self.client.post(url, json=body, timeout=15)
            if not response.is_success:  # a redirection delivers nothing
                self.error = f"HTTP {response.status_code}"
        except httpx.HTTPError as e:
            self.error = "certificate refused" if bad_certificate(e) else type(e).__name__
        if self.error:  # never the address: it may hold a secret
            log.warning("alert %s not delivered: %s", body["event"], self.error)

    async def test(self) -> None:
        self.send("test")
        await asyncio.gather(*self.tasks, return_exceptions=True)
        if self.error:
            raise ScoutError("webhook_failed", self.error, 502)

    def check_budget(self) -> None:
        """Once a month at 80 %, once at 100 %."""
        cap = self.store.settings()["month_cap_eur"]
        if cap is None:
            return
        spent = self.store.month_spent()
        level = 100 if spent >= cap * 0.99 else 80 if spent >= cap * 0.8 else 0
        month, _, last = str(self.store.note("budget_alert") or "").partition(":")
        now = today().strftime("%Y-%m")
        if level > (int(last) if month == now else 0):
            self.store.save_note("budget_alert", f"{now}:{level}")
            self.send(
                "budget", "/spending", text=str(level), spent=f"{spent:.2f}", cap=f"{cap:.2f}"
            )
