"""What a research needs around it: clients, models, engines, caps. One per process."""

import asyncio
import json
import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Any
from urllib.parse import urljoin

import httpx

from scout.config import Settings
from scout.domain.budget import Budget, Hold, Limit, effective_cap
from scout.domain.calls import BASE, TYPE_OF, CallType, is_down
from scout.domain.clock import absolute, now
from scout.domain.errors import EngineError, LLMError, ScoutError
from scout.domain.urls import asks_robot, domain_of, is_web, redirect_target
from scout.engines.base import Hit, Pace, Query, Service
from scout.engines.registry import ENGINES, INTERNAL
from scout.llm import LLM, Model, Usage
from scout.net import service_client, web_client
from scout.notify import Notifier
from scout.rates import Rates
from scout.reader import Page, Reader
from scout.store import Store

BACKUP_S = 300  # the backup serves so long before the first model is tried again
PARTIAL = {"select", "read", "group", "verify"}  # R-24: a part of these is worth having
SEEN_CALLS = 30  # R-08
MAX_EXCESS = 5.0  # one odd bill must not close the app
UNREADABLE = 3  # refusals in a row
UNREADABLE_DAYS = 30
UI = "admin"  # the person, in the interface


class Services:
    def __init__(
        self,
        settings: Settings,
        store: Store,
        client: httpx.AsyncClient | None = None,
        web: httpx.AsyncClient | None = None,
        pause: float = 2.0,
    ) -> None:
        self.settings = settings
        self.store = store
        self.client = client or service_client(settings.ca_file)
        self.web = web or web_client()
        self.llm = LLM(self.client, pause)
        self.pace = Pace()
        self.reader = Reader(self.web, self.service, store.checked)
        self.month_hold = Hold()
        self.holds: dict[tuple[str, str], Hold] = {}
        self.notifier = Notifier(store, self.client)
        self.rates = Rates(store, self.client)
        self._gates: dict[tuple[int, int], asyncio.Semaphore] = {}
        self.follow_after = 0.0
        self.down: dict[tuple[str, str], float] = {}  # provider and model -> until when

    async def close(self) -> None:
        await self.client.aclose()
        await self.web.aclose()

    def service(self, connector_id: str) -> Service | None:
        if not self.store.ready(connector_id):
            return None
        return Service(self.client, self.store.connector(connector_id)["config"])

    # ---- models ----

    def models(
        self, kind: CallType, profile_id: str = "", confidential: bool = False
    ) -> list[Model]:
        """R-80, R-82: those that may serve, the first one first. A model that just failed goes
        after the others."""
        s = self.store.settings()
        own = s["call_models"].get(kind) or {}
        wanted = [
            self.store.profile_models(profile_id).get(kind),
            own.get("model") or s[BASE[kind]],
            own.get("backup"),
        ]
        choices = [c for c in wanted if c]
        if not choices:
            raise ScoutError("llm_not_set", kind, 409)
        if confidential:
            choices = [c for c in choices if self.store.provider(c["provider_id"])["trusted"]]
            if not choices:
                raise ScoutError("not_confidential", kind, 409)
        found: dict[tuple[str, str], Model] = {}
        for m in map(self.build_model, choices):
            found.setdefault((m.provider, m.model), m)
        return sorted(found.values(), key=lambda m: self.down.get((m.provider, m.model), 0) > now())

    def ready_for(self, profile_id: str = "", confidential: bool = False) -> None:
        """Refused now rather than after a wait in the queue."""
        for kind in BASE:
            self.models(kind, profile_id, confidential)

    def build_model(self, choice: dict[str, Any]) -> Model:
        p = self.store.provider(choice["provider_id"])
        if not p["free"] and None in (choice.get("input_usd"), choice.get("output_usd")):
            raise ScoutError("price_needed", choice["model"], 409)  # R-02: no price, no cap
        places = max(1, p["max_parallel"])
        gate = self._gates.setdefault((p["id"], places), asyncio.Semaphore(places))
        return Model(
            provider=p["name"], base_url=p["base_url"], api_key=p["api_key"],
            model=choice["model"], input_usd=choice.get("input_usd"),
            output_usd=choice.get("output_usd"), free=bool(p["free"]), timeout_s=p["timeout_s"],
            gate=gate, rate=self.store.settings()["usd_eur"],
        )  # fmt: skip

    # ---- caps ----

    def excess(self, model: Model, step: str) -> float:
        """R-08: the most that its last calls went over their worst case; 1 when they did not."""
        ratio = self.store.value(
            "SELECT max(cost_usd / worst_usd) FROM (SELECT cost_usd, worst_usd FROM calls"
            " WHERE step = ? AND model = ? AND service = ? AND worst_usd > 0 AND error IS NULL"
            " ORDER BY id DESC LIMIT ?)",
            step, model.model, model.provider, SEEN_CALLS,
        )  # fmt: skip
        return min(MAX_EXCESS, max(1.0, float(ratio or 1)))

    def shared_limits(self, caller: str, project: str = "") -> list[Limit]:
        """R-01: the month of the app, of the token and of the project."""
        store = self.store
        limits = [
            Limit(
                "budget_month",
                lambda: store.settings()["month_cap_eur"],
                self.store.month_spent,
                self.month_hold,
            )
        ]
        if caller != UI:
            limits.append(
                Limit(
                    "budget_token",
                    lambda: store.value("SELECT month_cap_eur FROM tokens WHERE name = ?", caller),
                    lambda: store.month_spent(caller=caller),
                    self.holds.setdefault(("token", caller), Hold()),
                )
            )
        if project:
            limits.append(
                Limit(
                    "budget_project",
                    lambda: store.value(
                        "SELECT month_cap_eur FROM projects WHERE name = ?", project
                    ),
                    lambda: store.month_spent(project=project),
                    self.holds.setdefault(("project", project), Hold()),
                )
            )
        return limits

    def budget(self, r: dict[str, Any], params: dict[str, Any] | None = None) -> Budget:
        """params: those of the research, or the ones about to replace them."""
        params = params or r["params"]
        own = params.get("max_cost_eur")

        def cap() -> float | None:
            if params.get("cap_by_person"):  # R-04
                return own
            return effective_cap(self.store.settings()["research_cap_eur"], own)

        spent = lambda: self.store.spent(r["id"])  # noqa: E731
        return Budget(
            [Limit("budget_research", cap, spent), *self.shared_limits(r["caller"], r["project"])]
        )

    # ---- calls, always recorded with their cost ----

    async def ask(
        self,
        step: str,
        system: str,
        user: str,
        schema: dict[str, Any],
        max_tokens: int,
        guard: Callable[[float], AbstractContextManager[None]],
        research_id: str | None = None,
        caller: str = UI,
        profile_id: str = "",
        confidential: bool = False,
        project: str = "",
    ) -> Any:
        """project: who pays when the call serves no research in particular."""
        payer = {"project": project} if project else {}
        models = self.models(TYPE_OF[step], profile_id, confidential)

        def recorder(model: Model) -> Callable[[Usage], None]:
            def record(usage: Usage) -> None:
                self.store.record_call(
                    research_id=research_id, caller=caller, profile_id=profile_id, kind="llm",
                    service=model.provider, model=model.model, step=step,
                    input_tokens=usage.input_tokens, output_tokens=usage.output_tokens,
                    cost_usd=usage.cost_usd, usd_eur=model.rate, ms=usage.ms, error=usage.error,
                    estimated=int(usage.estimated), worst_usd=usage.worst_usd, **payer,
                )  # fmt: skip

            return record

        for model, following in zip(models, [*models[1:], None], strict=True):
            try:
                return await self.llm.ask(
                    model, system, user, schema, max_tokens, recorder(model), guard,
                    2 if following else 4,  # no need to insist when another one is ready
                    step in PARTIAL, self.excess(model, step),
                )  # fmt: skip
            except LLMError as e:
                if following is None or not is_down(e):
                    raise
                self.down[(model.provider, model.model)] = now() + BACKUP_S
                if research_id:
                    self.store.event_once(
                        research_id, "backup_used", "warning", type=TYPE_OF[step],
                        model=model.model, backup=following.model, error=e.code,
                    )  # fmt: skip
        raise AssertionError("no model")

    async def search(
        self,
        engine_id: str,
        query: Query,
        budget: Budget,
        research_id: str | None = None,
        caller: str = UI,
        profile_id: str = "",
    ) -> list[Hit]:
        engine = ENGINES.get(engine_id) or INTERNAL[engine_id]
        service = self.service(engine.connector)
        if service is None:
            raise EngineError("engine_off")
        price = self.store.connector(engine.connector)["cost_usd"] * engine.units
        rate = self.store.settings()["usd_eur"]
        with budget.hold(price * rate):
            await self.pace.wait(engine)
            started = time.monotonic()
            error: str | None = None
            try:
                hits = await engine.search(service, query)
                for h in hits:
                    h.published = absolute(h.published)
            except EngineError as e:
                error = str(e)
                raise
            except (KeyError, TypeError, ValueError, IndexError, AttributeError, SyntaxError) as e:
                # The service changed its answer: a clear failure of this engine, not of the run.
                error = f"engine_error: unexpected answer ({type(e).__name__})"
                raise EngineError("engine_error", "unexpected answer") from e
            finally:
                self.store.record_call(
                    research_id=research_id, caller=caller, profile_id=profile_id, kind="search",
                    service=engine_id, cost_usd=0 if error else price, usd_eur=rate,
                    ms=int((time.monotonic() - started) * 1000), error=error,
                )  # fmt: skip
        await self.resolve(hits)
        return hits

    # ---- addresses of the engines ----

    async def resolve(self, hits: list[Hit]) -> None:
        """R-48: the address of the page itself, never the one through which an engine sends to it.
        What cannot be found is marked."""
        gate = asyncio.Semaphore(4)

        async def one(h: Hit) -> None:
            async with gate:
                final = await self.final_address(h.url)
            h.url, h.hidden = final or h.url, not final

        await asyncio.gather(*(one(h) for h in hits if redirect_target(h.url) is not None))

    async def final_address(self, url: str) -> str:
        """The page behind an address of a search engine; empty if the engine does not say it."""
        for _ in range(4):
            target = redirect_target(url)
            if target is None:
                return url
            url = target or await self._location(url)
            if not url:
                return ""
        return ""

    async def _location(self, url: str) -> str:
        """Where this address sends, without going there. R-06: public addresses only."""
        if self.follow_after > now():
            return ""
        try:
            async with (
                asyncio.timeout(8),
                self.web.stream("GET", url, follow_redirects=False) as response,
            ):
                to = urljoin(url, response.headers.get("location") or "")
                if response.status_code == 429 or asks_robot(to):
                    self.follow_after = now() + 600  # it wants a person: leave it in peace
                    return ""
                found = response.is_redirect and is_web(to) and to != url and len(to) <= 2000
                return to if found else ""
        except (httpx.HTTPError, httpx.InvalidURL, TimeoutError, UnicodeError, ValueError):
            return ""

    async def read(self, url: str, max_days: int | None = None, browser: bool = True) -> Page:
        """From the cache if the page was read recently (max_days = 0: always read again).
        browser = False: not with Browserless, for an address that a page gave."""
        days = self.store.settings()["cache_days"]
        if max_days is not None:
            days = min(days, max_days)
        row = self.store.one("SELECT * FROM pages WHERE url = ?", url)
        if row and row["at"] > now() - days * 86400:
            return Page(**json.loads(row["data"]))
        page = await self.reader.read(url, browser)
        if self.store.settings()["cache_days"]:
            data = json.dumps(page.__dict__, ensure_ascii=False)
            self.store.run("INSERT OR REPLACE INTO pages VALUES (?, ?, ?)", url, now(), data)
        return page

    def kept_text(self, *urls: str | None) -> str:
        """The text of a page read during the research, if the cache still has it."""
        for url in filter(None, urls):
            if data := self.store.value("SELECT data FROM pages WHERE url = ?", url):
                return str(json.loads(data)["text"])
        return ""

    # ---- sites that refuse ----

    def unreadable(self) -> set[str]:
        """R-46: refused the last three readings, less than a month ago."""
        since = now() - UNREADABLE_DAYS * 86400
        rows = self.store.all(
            "SELECT domain FROM unreadable WHERE times >= ? AND at > ?", UNREADABLE, since
        )
        return {r["domain"] for r in rows}

    def read_result(self, url: str, reason: str) -> None:
        """reason: '' when the page was read. Only a refusal counts, not a breakdown."""
        site = domain_of(url)
        if not reason:
            self.store.run("DELETE FROM unreadable WHERE domain = ?", site)
        elif reason == "blocked":
            since = now() - UNREADABLE_DAYS * 86400
            self.store.run("DELETE FROM unreadable WHERE at <= ?", since)
            self.store.run(
                "INSERT INTO unreadable VALUES (?, 1, ?) ON CONFLICT (domain) DO UPDATE SET"
                " times = times + 1, at = excluded.at",
                site, now(),
            )  # fmt: skip
