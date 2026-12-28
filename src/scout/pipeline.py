"""One research, from the request to the report.

plan -> [ search -> select -> read -> gaps ] x passes -> report -> verify

Each step writes its result in the database before the next one starts: after a restart, the
research goes on where it was (R-40). A step that fails stops the research and says why (R-41):
nothing is delivered as complete when a part is missing (R-34). A report already written is never
lost because a resumption failed (R-43).
"""

import asyncio
import json
import logging
import re
import time
from collections import Counter
from collections.abc import Awaitable, Callable
from contextlib import AbstractContextManager
from dataclasses import astuple, replace
from datetime import timedelta
from itertools import zip_longest
from typing import Any

from scout import prompts
from scout.domain import records as rec
from scout.domain.budget import effective_cap
from scout.domain.clock import iso, now, today
from scout.domain.errors import BudgetReached, EngineError, LLMError, ScoutError
from scout.domain.evidence import (
    EXCERPT_TRUST,
    confidence,
    only_vendors,
    same_text,
    sketch,
)
from scout.domain.passages import best_passages, closest, fold, words
from scout.domain.profile import Profile, for_request
from scout.domain.research import (
    NEW_SOURCES,
    RELEVANT,
    check_report,
    fix_citations,
    narrower,
    pick,
    shortlist,
    volume,
    widen,
)
from scout.domain.urls import domain_of, in_domains, is_web, page_key, site_of
from scout.engines.base import Hit, Hits, Query
from scout.engines.papers import paper_id
from scout.engines.registry import ENGINES, WEB
from scout.llm import estimate_tokens
from scout.prices import BATCH, DIGEST, LINE, MAX_TOKENS, PASSAGES, SHORT, SMALLEST, TABLE, Prices
from scout.reader import ReadError
from scout.services import UI, Services

log = logging.getLogger("scout.pipeline")

SMALL = 6000  # contents brought by an engine are read several at a time
MAX_RUN_S = 5400
# What makes a report partial.
INCOMPLETE = ("budget", "stopped", "pages_not_analysed", "queries_failed", "pass_failed")
# One page may be the cause, or the answer too long: the pages are asked again by halves.
SPLIT = {"llm_bad_answer", "llm_declined", "llm_rejected", "llm_refused"}
HALVES = {*SPLIT, "llm_error"}  # the choice of the pages, once
PER_CALL = 5  # contents read in one call
FACTS = 3
EXCERPT = 80  # characters of a search result worth reading when the page refuses
FIRST_LOOK = 3  # broad queries before the plan
SEEDS = 6  # papers whose citations are followed
PAGE_LINKS = 25  # shown to the reader
KEY_FACTS = 8  # of a report written without AI


def split_site(text: str) -> tuple[str, str]:
    """« words site:a.com » -> the words, and the site for the engines that take it apart. Several
    sites stay in the text: only the engines with operators understand them."""
    sites = re.findall(r"(?<!\S)site:(\S+)", text, re.I)
    if len(sites) != 1 or not re.fullmatch(r"[\w-]+(\.[\w-]+)+(/\S*)?", sites[0]):
        return text, ""
    return " ".join(text.replace(f"site:{sites[0]}", " ").split()), sites[0]


def why(e: ScoutError) -> dict[str, str]:
    """R-25: a warning tells what went wrong, not only that something did."""
    return {"error": e.code, "detail": e.detail[:200]} if e.detail else {"error": e.code}


class StopCollecting(Exception):
    """The report is made now, with what was found."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


class NeedsInput(Exception):
    pass


class Pipeline:
    last_error: LLMError | None = None

    def __init__(self, services: Services, research_id: str) -> None:
        self.s = services
        self.store = services.store
        self.id = research_id
        self.tag = prompts.new_tag()
        self.started = time.monotonic()
        self.load()

    def load(self) -> None:
        r = self.store.research(self.id)
        self.r = r
        self.p = Profile.model_validate(r["profile"])
        self.params = r["params"]
        self.lang: str = self.params["language"]
        self.passes, self.queries, self.pages = volume(self.p, self.params["depth"])
        self.budget = self.s.budget(r)
        self.prices = Prices(self.s, r)

    # ---- running ----

    async def run(self) -> None:
        """Ends in a final state, or raises asyncio.CancelledError when the app stops."""
        started = time.monotonic()
        self.store.update(self.id, status="running", started_at=self.r["started_at"] or now())
        final: dict[str, Any] = {}
        try:
            if not self.r["profile_id"]:
                await self.route()
            final = await self._steps()
        except NeedsInput:
            final = {"status": "needs_input"}
        except ScoutError as e:
            log.warning("research %s failed: %s", self.id, e)
            final = self.failed(e.code, e.detail[:500])
        except Exception as e:
            log.exception("research %s failed", self.id)
            final = self.failed("internal", type(e).__name__)
        finally:
            self.budget.set_aside(0)
            spent = time.monotonic() - started
            self.store.run(
                "UPDATE researches SET active_s = active_s + ? WHERE id = ?", spent, self.id
            )
        if final["status"] != "needs_input":
            final["finished_at"] = now()
        self.store.update(self.id, **final)

    def failed(self, code: str, detail: str) -> dict[str, Any]:
        self.store.event(self.id, code, "error", detail=detail)
        if self.r["report"]:  # R-43
            self.store.warn(self.id, "resume_failed", error=code)
            return {"status": "partial"}
        return {"status": "failed", "error": code, "error_detail": detail}

    async def route(self) -> None:
        """No profile given: the one whose description fits best."""
        profiles = {
            p["id"]: Profile.model_validate(p["profile"]) for p in self.store.profiles(True)
        }
        if not profiles:
            raise ScoutError("unknown_profile", status=404)
        chosen = next(iter(profiles))
        if len(profiles) > 1:
            schema = prompts.route_schema(list(profiles))
            text = prompts.route(self.r["query"], self.r["context"], profiles)
            chosen = str((await self.ask("route", text, schema))["profile"])
        if not self.params.get("cap_by_person"):
            self.params["max_cost_eur"] = effective_cap(
                self.params["max_cost_eur"], profiles[chosen].max_cost_eur
            )
        self.store.update(
            self.id, profile_id=chosen, params=self.params,
            profile=for_request(profiles[chosen], self.params).model_dump(),
        )  # fmt: skip
        self.store.event(self.id, "routed", profile=profiles[chosen].name)
        self.load()

    async def _steps(self) -> dict[str, Any]:
        self.s.ready_for(self.r["profile_id"], bool(self.params.get("confidential")))
        if self.r["plan"] is None:
            self.prices.check()  # R-09: the profile or the caps may have changed since the request
        self.budget.set_aside(self.prices.aside(self.budget.room()))
        steps: dict[str, Callable[[], Awaitable[str]]] = {
            "plan": self.plan, "search": self.search, "select": self.select,
            "read": self.read, "gaps": self.gaps,
        }  # fmt: skip
        stage = self.r["stage"]
        try:
            while stage not in ("report", "verify"):
                if stage != "plan":
                    self.check_stop()
                stage = await steps[stage]()
                self.store.update(self.id, stage=stage)
        except (BudgetReached, StopCollecting) as e:
            if self.store.research(self.id)["plan"] is None:
                raise
            self.cut(stage, e)
        if stage != "verify" or not self.store.research(self.id)["report"]:
            self.store.update(self.id, stage="report")
            await self.report()
            self.store.update(self.id, stage="verify")
        await self.verify()
        self.count_failures()
        warnings = self.store.research(self.id)["warnings"]
        cut = any(w["code"].startswith(INCOMPLETE) for w in warnings)
        self.store.event(self.id, "done")
        return {"status": "partial" if cut else "completed", "stage": "done", "error": None,
                "error_detail": ""}  # fmt: skip

    def cut(self, stage: str, e: BudgetReached | StopCollecting) -> None:
        """Ended before its plan: why, and where to go on from."""
        reason = e.code if isinstance(e, BudgetReached) else e.reason
        self.params.setdefault("cut_at", stage)
        if isinstance(e, BudgetReached):
            cap = next(x for x in self.budget.limits if x.code == e.code).value()
            month = today().strftime("%Y-%m")
            self.params["cut"] = {"code": e.code, "cap": cap, "month": month}
        self.store.update(self.id, params=self.params)
        self.collected(reason)
        self.store.warn(self.id, reason)

    def collected(self, reason: str) -> None:
        """R-83: why no other pass is made. The first reason is the true one."""
        self.store.run(
            "UPDATE researches SET stop_reason = ? WHERE id = ? AND stop_reason IS NULL",
            reason, self.id,
        )  # fmt: skip

    def count_failures(self) -> None:
        """R-34: a third of the work lost is not a complete research."""
        read = """SELECT count(*) AS total, coalesce(sum(reason = 'analysis'), 0) AS failed
            FROM sources WHERE research_id = ?
            AND (status IN ('used', 'discarded') OR reason = 'analysis')"""
        asked = """SELECT count(*) AS total, coalesce(sum(status = 'failed'), 0) AS failed
            FROM queries WHERE research_id = ?"""
        for code, sql in (("pages_not_analysed", read), ("queries_failed", asked)):
            n = self.store.one(sql, self.id)
            if n and n["failed"] * 3 > n["total"]:
                self.store.warn(self.id, code, failed=n["failed"], total=n["total"])

    def check_stop(self) -> None:
        if self.store.value("SELECT finish_early FROM researches WHERE id = ?", self.id):
            raise StopCollecting("stopped_by_user")
        if time.monotonic() - self.started > MAX_RUN_S:
            raise StopCollecting("stopped_too_long")

    async def ask(
        self,
        step: str,
        user: str,
        schema: dict[str, Any],
        final: bool = False,
        max_tokens: int = 0,
    ) -> Any:
        def guard(worst: float) -> AbstractContextManager[None]:
            return self.budget.hold(worst, final)

        return await self.s.ask(
            step, prompts.system(self.tag), user, schema, max_tokens or MAX_TOKENS[step], guard,
            self.id, self.r["caller"], self.r["profile_id"], bool(self.params.get("confidential")),
        )  # fmt: skip

    # ---- plan ----

    def engines(self) -> list[str]:
        known = [e for e in self.p.engines if e in ENGINES]
        ready = [e for e in known if self.store.ready(ENGINES[e].connector)]
        if not ready:
            raise ScoutError("no_engine", ", ".join(self.p.engines), 409)
        web = any(e in WEB for e in ready)  # one general engine is enough
        if off := [e for e in known if e not in ready and not (web and e in WEB)]:
            self.store.warn(self.id, "engines_off", engines=off)
        return ready

    async def plan(self) -> str:
        r = self.r
        engines = self.engines()
        may_ask = bool(self.params.get("can_ask")) and not r["answer"]
        seen, count = await self.look(engines)
        plan = await self.ask(
            "plan",
            prompts.plan(r["query"], r["context"], r["answer"], self.p, engines, count, self.lang, may_ask, seen, self.tag),
            prompts.plan_schema(engines),
        )  # fmt: skip
        if may_ask and plan["questions_to_requester"]:
            self.store.update(self.id, questions=plan["questions_to_requester"][:3])
            self.store.event(self.id, "questions")
            if r["caller"] == UI:
                questions = " ".join(plan["questions_to_requester"][:3])
                self.s.notifier.send("needs_input", f"/researches/{self.id}", text=questions)
            raise NeedsInput
        if not plan["queries"]:
            raise LLMError("llm_bad_answer", "no query")
        self.r["plan"] = {
            k: v for k, v in plan.items() if k not in ("queries", "questions_to_requester")
        }
        self.store.update(self.id, plan=self.r["plan"], iteration=1)
        for given in self.params.get("urls", []):
            url = await self.s.final_address(given) or given
            self.store.run(
                "INSERT OR IGNORE INTO sources (research_id, iteration, key, url, engines, status)"
                " VALUES (?, 1, ?, ?, '[\"requester\"]', 'selected')",
                self.id, page_key(url), url,
            )  # fmt: skip
        self.add_queries(plan["queries"], 1, count)
        self.store.event(self.id, "planned", queries=len(plan["queries"]))
        return "search"

    async def look(self, engines: list[str]) -> tuple[str, int]:
        """A few broad queries before the plan, which else is written blind. Their results count as
        those of the first pass. Returns what was seen and the number of queries left."""
        if not self.p.look_first:
            return "", self.queries
        first = min(FIRST_LOOK, max(1, self.queries // 3))
        if not self.store.value("SELECT 1 FROM queries WHERE research_id = ?", self.id):
            r = self.r
            try:
                answer = await self.ask(
                    "look",
                    prompts.look(r["query"], r["context"], r["answer"], self.p, engines, first),
                    prompts.look_schema(engines),
                )  # fmt: skip
            except LLMError as e:
                if e.fatal:
                    raise
                return "", self.queries
            self.add_queries(answer["queries"], 1, first)
        await self.run_queries(1)
        blocks = []
        for q in self.store.all("SELECT * FROM queries WHERE research_id = ?", self.id):
            found = self.store.all(
                "SELECT s.title, s.url, s.snippet FROM finds f JOIN sources s ON s.id = f.source_id"
                " WHERE f.query_id = ? ORDER BY f.rank LIMIT 8", q["id"],
            )  # fmt: skip
            lines = [f"- {x['title'][:120]} | {domain_of(x['url'])} | {x['snippet'][:200]}" for x in found]  # fmt: skip
            near = json.loads(q["related"])
            lines += [f"- also searched: {'; '.join(near)}"] if near else []
            blocks.append(f"{q['engine']}: {q['text']}\n" + ("\n".join(lines) or "- nothing"))
        return "\n\n".join(blocks), max(2, self.queries - len(blocks))

    def add_queries(self, queries: list[dict[str, Any]], iteration: int, most: int) -> int:
        """At most the volume of the profile, never the same query twice."""
        rows = self.store.all("SELECT engine, text FROM queries WHERE research_id = ?", self.id)
        seen = {(q["engine"], q["text"].lower()) for q in rows}
        added = 0
        for q in queries:
            site = site_of(q["site"] or "")
            if not ENGINES[q["engine"]].site_search:
                site = ""
            text = q["text"].strip()[:300]
            full = f"{text} site:{site}" if site else text
            if not text or (q["engine"], full.lower()) in seen or added == most:
                continue
            seen.add((q["engine"], full.lower()))
            code = q["language"][:2].lower()
            self.store.run(
                "INSERT INTO queries (research_id, iteration, engine, text, angle, language)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                self.id, iteration, q["engine"], full, q["angle"][:200],
                code if code.isalpha() and len(code) == 2 else self.p.languages[0],
            )  # fmt: skip
            added += 1
        return added

    @property
    def asked(self) -> str:
        r = self.r
        return prompts.asked(r["query"], r["context"], r["answer"], r["plan"]["understanding"])

    @property
    def iteration(self) -> int:
        return int(self.store.value("SELECT iteration FROM researches WHERE id = ?", self.id))

    # ---- search ----

    async def run_queries(self, n: int) -> None:
        todo = self.store.all(
            "SELECT * FROM queries WHERE research_id = ? AND iteration = ? AND status = 'pending'",
            self.id, n,
        )  # fmt: skip
        gate = asyncio.Semaphore(4)

        async def one(q: dict[str, Any]) -> None:
            async with gate:
                await self.one_query(q, n)

        await self.together([one(q) for q in todo])

    async def search(self) -> str:
        n = self.iteration
        await self.run_queries(n)
        counts = self.store.one(
            "SELECT count(*) AS total, sum(status = 'failed') AS failed, sum(results) AS results"
            " FROM queries WHERE research_id = ? AND iteration = ?",
            self.id, n,
        )  # fmt: skip
        assert counts is not None
        if counts["failed"] == counts["total"]:
            if n == 1:
                error = self.store.value(
                    "SELECT error FROM queries WHERE research_id = ? AND error IS NOT NULL", self.id
                )
                raise ScoutError("search_failed", str(error or ""), 502)
            self.store.warn(self.id, "pass_failed", iteration=n)
        self.store.event(self.id, "searched", iteration=n, results=counts["results"] or 0)
        return "select"

    async def one_query(self, q: dict[str, Any], iteration: int) -> None:
        text, site = split_site(q["text"])
        papers = q["engine"] == "citations"
        query = Query(
            text, site, q["language"], self.p.country, self.p.max_age_days,
            2 * self.pages if papers else 10, self.words() if papers else "",
        )  # fmt: skip

        async def ask(query: Query) -> list[Hit]:
            return await self.s.search(
                q["engine"], query, self.budget, self.id, self.r["caller"], self.r["profile_id"]
            )

        widened, undated = None, False
        try:
            dated_site = bool(query.max_age_days) and "site:" in q["text"].lower()
            try:
                hits = await ask(query)
            except EngineError as e:
                # Nothing in the period, and one engine behind SearXNG that does not answer.
                if not dated_site or e.code != "engine_busy":
                    raise
                hits = []
            if not hits and dated_site:  # R-44b
                undated = True
                hits = await ask(replace(query, max_age_days=None))
            shorter = widen(text)  # R-44
            if not hits and not papers and shorter and (shorter != text or site):
                widened = shorter
                hits = await ask(Query(shorter, "", *astuple(query)[2:]))
        except EngineError as e:
            self.store.run(
                "UPDATE queries SET status = 'failed', error = ? WHERE id = ?", str(e), q["id"]
            )
            self.store.warn(self.id, "engine_failed", engine=q["engine"], **why(e))
            return
        kept = 0
        for rank, h in enumerate(hits):
            if not is_web(h.url) or in_domains(h.url, self.p.excluded_domains):
                continue
            kept += 1
            row = self.store.run(
                """INSERT INTO sources (research_id, iteration, key, url, title, snippet, engines,
                   angle, content, full_url, published, score, flags)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                   ON CONFLICT (research_id, key) DO UPDATE SET hits = hits + 1,
                   score = min(coalesce(score, excluded.score), excluded.score),
                   snippet = CASE WHEN length(excluded.snippet) > length(snippet)
                             THEN excluded.snippet ELSE snippet END,
                   content = coalesce(content, excluded.content),
                   full_url = coalesce(full_url, excluded.full_url),
                   published = coalesce(published, excluded.published),
                   engines = CASE WHEN instr(engines, ?) THEN engines
                             ELSE json_insert(engines, '$[#]', ?) END RETURNING id""",
                self.id, iteration, page_key(h.url), h.url, h.title[:300], h.snippet[:2000],
                json.dumps([q["engine"]]), q["angle"], h.content,
                h.full_url if h.full_url and is_web(h.full_url) else None, h.published, rank,
                json.dumps([f for f, on in (("hidden", h.hidden), ("retracted", h.retracted)) if on]),
                f'"{q["engine"]}"', q["engine"],
            ).fetchall()  # fmt: skip
            self.store.run(
                "INSERT OR IGNORE INTO finds VALUES (?, ?, ?)", q["id"], row[0]["id"], rank
            )
        related = hits.related if isinstance(hits, Hits) else []
        self.store.run(
            "UPDATE queries SET status = 'done', results = ?, widened = ?, undated = ?, related = ?"
            " WHERE id = ?",
            kept, widened, int(undated), json.dumps(related, ensure_ascii=False), q["id"],
        )  # fmt: skip

    @staticmethod
    async def together(jobs: list[Any]) -> None:
        """All to the end, then the most serious error: work already paid for is kept."""
        done = await asyncio.gather(*jobs, return_exceptions=True)
        errors = [e for e in done if isinstance(e, BaseException)]
        for kind in (asyncio.CancelledError, LLMError):
            for e in errors:
                if isinstance(e, kind):
                    raise e
        unexpected = [e for e in errors if not isinstance(e, BudgetReached | StopCollecting)]
        for e in [*unexpected, *errors]:
            raise e

    # ---- choice of the pages ----

    def missing(self) -> list[str]:
        """What the last review said is missing, and the sub-questions without a source."""
        last = self.store.value(
            "SELECT data FROM syntheses WHERE research_id = ? ORDER BY iteration DESC LIMIT 1",
            self.id,
        )
        if last is None:
            return []
        empty = [c["question"] for c in coverage(self.store, self.id) if not c["sources"]]
        return list(dict.fromkeys([*json.loads(last)["gaps"], *empty]))[:12]

    def marked(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """« old »: the date is known and out of the period. « unreadable »: R-46."""
        since = ""
        if self.p.max_age_days:
            since = (today() - timedelta(days=self.p.max_age_days)).isoformat()
        refused = self.s.unreadable()
        for row in rows:
            flags = {f for f in json.loads(row["flags"]) if f in ("retracted", "hidden")}
            if since and is_before(row["published"], since):
                flags.add("old")
            if domain_of(row["url"]) in refused:
                flags.add("unreadable")
            if (text := json.dumps(sorted(flags))) != row["flags"]:
                row["flags"] = text
                self.store.run("UPDATE sources SET flags = ? WHERE id = ?", text, row["id"])
        return rows

    async def select(self) -> str:
        rows = self.store.all(
            "SELECT * FROM sources WHERE research_id = ? AND status = 'found'", self.id
        )
        found_by: dict[int, list[int]] = {}
        for f in self.store.all(
            "SELECT f.* FROM finds f JOIN queries q ON q.id = f.query_id WHERE q.research_id = ?"
            " ORDER BY f.query_id", self.id,
        ):  # fmt: skip
            found_by.setdefault(f["source_id"], []).append(f["query_id"])
        ranked = shortlist(self.marked(rows), found_by, self.p)
        if len(ranked) > self.pages or any(c["shown"] for c in ranked):
            ranked = await self.choose(ranked)
        chosen = pick(ranked, self.pages, self.p)
        whole = 0
        for c in chosen:
            # The full text of the best papers only; the abstract is enough for the others.
            full = c["full_url"] if whole < max(3, self.pages // 3) else None
            whole += full is not None
            self.store.run(
                "UPDATE sources SET status = 'selected', full_url = ? WHERE id = ?", full, c["id"]
            )
        self.store.event(self.id, "selected", pages=len(chosen), iteration=self.iteration)
        return "read"

    async def choose(self, rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """The model chooses, best first. One result may be what it refuses, or the list too long
        for it: it is asked again by halves. What fails even so keeps the order of the engines, and
        the reason is told (R-25)."""
        try:
            return await self.chosen(rows, self.pages)
        except BudgetReached as e:
            if self.used():
                raise
            # Nothing read yet: the money left is better spent on reading.
            self.store.warn(self.id, "select_failed", **why(e))
            return rows
        except LLMError as e:
            if e.fatal:
                raise
            if e.code not in HALVES or len(rows) < 2:
                self.store.warn(self.id, "select_failed", **why(e))
                return rows
        picked, rest = [], []
        for half in (rows[::2], rows[1::2]):
            try:
                picked.append(await self.chosen(half, max(1, self.pages // 2)))
            except (LLMError, BudgetReached) as e:
                if isinstance(e, LLMError) and e.fatal:
                    raise
                self.store.warn(self.id, "select_failed", **why(e))
                rest.append(half)
        # Each half in turn: the best of both come first.
        return [c for turn in zip_longest(*picked, *rest) for c in turn if c]

    async def chosen(self, rows: list[dict[str, Any]], count: int) -> list[dict[str, Any]]:
        answer = await self.ask(
            "select",
            prompts.select(
                self.asked, self.p, self.r["plan"]["sub_questions"], self.missing(), rows, count,
                self.tag,
            ),
            prompts.SELECT_SCHEMA,
        )  # fmt: skip
        numbers = dict.fromkeys(i for i in answer["chosen"] if 1 <= i <= len(rows))
        if not numbers:
            return rows
        self.store.run(
            "UPDATE sources SET shown = 1 WHERE id IN (SELECT value FROM json_each(?))",
            json.dumps([c["id"] for c in rows]),
        )
        return [rows[i - 1] for i in numbers]

    # ---- reading ----

    async def read(self) -> str:
        rows = self.store.all(
            "SELECT * FROM sources WHERE research_id = ? AND status = 'selected' ORDER BY id",
            self.id,
        )
        gate = asyncio.Semaphore(self.store.settings()["parallel_pages"])
        batches: list[list[dict[str, Any]]] = []
        size = 0
        for row in rows:
            length = len(row["content"] or "")
            if not length or row["full_url"]:
                continue
            if not batches or size + length > SMALL * 2 or len(batches[-1]) == PER_CALL:
                batches.append([])
                size = 0
            batches[-1].append(row)
            size += length
        alone = [[row] for row in rows if not row["content"] or row["full_url"]]

        excerpts: list[dict[str, Any]] = []

        async def one(batch: list[dict[str, Any]]) -> None:
            async with gate:
                self.check_stop()
                excerpts.extend(await self.read_batch(batch))

        async def few(batch: list[dict[str, Any]]) -> None:
            async with gate:
                self.check_stop()
                await self.analyse(batch)

        await self.together([one(b) for b in [*batches, *alone]])
        # A few lines each: one call for several, once every page was tried.
        groups = [excerpts[i : i + PER_CALL] for i in range(0, len(excerpts), PER_CALL)]
        await self.together([few(g) for g in groups])
        self.store.event(self.id, "read", iteration=self.iteration, used=self.used())
        return "gaps"

    def used(self) -> int:
        return int(
            self.store.value(
                "SELECT count(*) FROM sources WHERE research_id = ? AND status = 'used'", self.id
            )
        )

    async def read_batch(self, batch: list[dict[str, Any]]) -> list[dict[str, Any]]:
        """Returns the page that refused, when an excerpt of it is left to analyse."""
        for source in batch:
            source["sketch"] = []  # the column holds text, and an excerpt is never compared
            try:
                await self.fetch(source)
            except ReadError as e:
                if e.reason in ("private", "address", "missing") or not self.excerpt(source):
                    self.fail_source(source["id"], e.reason)
                    return []
                return batch  # only a page alone can refuse
        await self.analyse(batch)
        return []

    def excerpt(self, source: dict[str, Any]) -> bool:
        """R-45: a page that refuses is not lost when the engine gave some of its text. What it
        says is kept as what it is: a few lines, low trust."""
        if len(source["snippet"]) < EXCERPT:
            return False
        source["text"], source["via"], source["partial"] = source["snippet"], "engine", "snippet"
        return True

    async def fetch(self, source: dict[str, Any]) -> None:
        """The text to analyse, and how it was read (R-42)."""
        paper = source["content"]
        if paper:
            source["via"], source["text"] = "engine", paper[: SMALL * 4]
            source["partial"] = "abstract" if "\nAbstract: " in paper else None
            source["sketch"] = sketch(paper.partition("\nAbstract: ")[2] or paper)
            if not source["full_url"]:
                return
            try:
                page = await self.s.read(source["full_url"], self.p.cache_days)
            except ReadError:
                return
            if len(page.text) < 2 * len(paper):
                return
            head = f"{paper}\n\nFULL TEXT\n"
        else:
            given = source["engines"] == '["requester"]'
            if "unreadable" in source["flags"] and not given:
                raise ReadError("blocked")
            try:
                page = await self.s.read(
                    source["url"], self.p.cache_days, browser=source["engines"] != '["link"]'
                )
            except ReadError as e:
                self.s.read_result(source["url"], e.reason)
                raise
            self.s.read_result(source["url"], "")
            head = ""
            source["sketch"] = await asyncio.to_thread(sketch, page.text)
            if self.follows:
                source["links"] = self.best_links(page.links)
            source["title"] = source["title"] or page.title
            source["published"] = source["published"] or page.published
        limit = self.store.settings()["page_chars"]
        text, cut = best_passages(page.text, self.words(), limit)
        source["text"], source["via"] = head + text, page.via
        source["partial"] = "archived" if page.via == "wayback" else "excerpts" if cut else None

    @property
    def follows(self) -> bool:
        """The links read now would be opened by the next pass."""
        return self.p.links and self.iteration < self.passes

    def best_links(self, links: list[list[str]]) -> list[list[str]]:
        wanted = {*words(self.words())}
        ranked = sorted(links, key=lambda x: -len(wanted & {*words(x[0])}))
        return ranked[:PAGE_LINKS]

    def words(self) -> str:
        """What is looked for, in the languages of the queries too."""
        queries = self.store.all("SELECT text FROM queries WHERE research_id = ?", self.id)
        plan = self.r["plan"]
        return " ".join([self.r["query"], *plan["sub_questions"], *(q["text"] for q in queries)])

    async def analyse(self, batch: list[dict[str, Any]]) -> None:
        try:
            answer = await self.ask(
                "read",
                prompts.read(
                    self.asked, self.r["plan"], self.p, batch, self.missing(), self.lang, self.tag
                ),
                prompts.read_schema(self.p, any(s.get("links") for s in batch)),
            )  # fmt: skip
        except LLMError as e:
            if e.fatal:
                raise
            if len(batch) > 1 and e.code in SPLIT:
                half = len(batch) // 2
                await self.analyse(batch[:half])
                await self.analyse(batch[half:])
                return
            self.last_error = e
            for source in batch:
                self.fail_source(source["id"], "analysis")
            self.store.warn(self.id, "analysis_failed", **why(e))
            return
        found = {a["page"]: a for a in answer["pages"]}
        for number, source in enumerate(batch, 1):
            if number in found:
                self.keep(source, found[number])
            elif len(batch) > 1:  # forgotten among the others: read again alone
                await self.analyse([source])
            else:
                self.fail_source(source["id"], "analysis")

    def fail_source(self, source_id: int, reason: str) -> None:
        self.store.run(
            "UPDATE sources SET status = 'failed', reason = ? WHERE id = ?", reason, source_id
        )

    def keep(self, source: dict[str, Any], a: dict[str, Any]) -> None:
        relevance = min(100, max(0, a["relevance"]))
        # R-16: a passage that is not in the page takes its fact away.
        facts = [f for f in a["facts"] if rec.quoted(f["quote"], source["text"])][:FACTS]
        extract = a["extract"].strip() or " ".join(f["text"] for f in facts)
        useful = relevance >= RELEVANT and bool(extract)
        trust = min(100, max(0, a["trust"]))
        if source["partial"] == "snippet":
            trust = min(trust, EXCERPT_TRUST)
        questions = len(self.r["plan"]["sub_questions"])
        answers = sorted({n for n in a["answers"] if 1 <= n <= questions})
        published = a["published"] or source["published"]
        source["published"] = published
        self.marked([source])
        print_ = source.get("sketch") or []
        number = copy_of = None
        if useful:
            copy_of = self.same_as(print_)
            number = 1 + int(
                self.store.value(
                    "SELECT coalesce(max(number), 0) FROM sources WHERE research_id = ?", self.id
                )
            )
        self.store.run(
            """UPDATE sources SET status = ?, reason = ?, via = ?, partial = ?, title = ?, extract = ?,
               relevance = ?, trust = ?, trust_reason = ?, kind = ?, bias = ?, leads = ?,
               published = ?, number = ?, answers = ?, facts = ?, sketch = ?, copy_of = ?
               WHERE id = ?""",
            "used" if useful else "discarded", None if useful else "irrelevant", source["via"], source["partial"],
            source["title"][:300], extract, relevance, trust,
            a["trust_reason"], a["kind"][:60], json.dumps(a["bias"], ensure_ascii=False),
            json.dumps(a["leads"][:3], ensure_ascii=False), published,
            number, json.dumps(answers), json.dumps(facts, ensure_ascii=False), json.dumps(print_),
            copy_of, source["id"],
        )  # fmt: skip
        if useful:
            self.keep_links(source, a.get("follow", []))
        if not useful or not self.p.records:
            return
        for raw in a["records"][:40]:
            data, unverified = rec.clean(raw, self.p.records, source["text"])
            if rec.useful(data, self.p.records):
                self.store.run(
                    "INSERT INTO records (research_id, source_id, data, unverified) VALUES (?, ?, ?, ?)",
                    self.id, source["id"], json.dumps(data, ensure_ascii=False), json.dumps(unverified),
                )  # fmt: skip

    def same_as(self, print_: list[int]) -> int | None:
        """R-17: the first source that carries the same text."""
        for s in self.store.all(
            "SELECT number, copy_of, sketch FROM sources WHERE research_id = ? AND number IS NOT NULL"
            " ORDER BY number", self.id,
        ):  # fmt: skip
            if same_text(print_, json.loads(s["sketch"])):
                return int(s["copy_of"] or s["number"])
        return None

    def keep_links(self, source: dict[str, Any], numbers: list[int]) -> None:
        """R-47: only an address really written in the page, never one made up by the model. They
        wait for the next pass, which chooses among them like among the other results."""
        links = source.get("links") or []
        for n in [n for n in dict.fromkeys(numbers) if 1 <= n <= len(links)][:2]:
            text, url = links[n - 1]
            if in_domains(url, self.p.excluded_domains):
                continue
            self.store.run(
                "INSERT OR IGNORE INTO sources (research_id, iteration, key, url, title, engines,"
                " angle, score) VALUES (?, ?, ?, ?, ?, '[\"link\"]', ?, 0)",
                self.id, self.iteration + 1, page_key(url), url, text,
                f"primary source cited by {domain_of(source['url'])}",
            )  # fmt: skip

    # ---- next pass ----

    async def gaps(self) -> str:
        n = self.iteration
        if not self.used():
            self.nothing_used(n)
        if n >= self.passes:
            self.collected("passes")
            return "report"
        fresh = self.store.value(
            "SELECT count(*) FROM sources WHERE research_id = ? AND iteration = ?"
            " AND status = 'used' AND copy_of IS NULL", self.id, n,
        )  # fmt: skip
        if n > 1 and fresh < NEW_SOURCES:  # R-38
            self.store.event(self.id, "saturated", iteration=n)
            self.collected("saturated")
            return "report"
        engines = self.engines()
        leads = [
            lead
            for row in self.store.all(
                "SELECT leads FROM sources WHERE research_id = ? AND iteration = ?", self.id, n
            )
            for lead in json.loads(row["leads"])
        ]
        covered = coverage(self.store, self.id)
        count = narrower(self.queries, self.p)
        answer = await self.ask(
            "gaps",
            prompts.gaps(
                self.asked,
                [f"{i}. {c['question']} ({c['sources']})" for i, c in enumerate(covered, 1)],
                self.p, engines, count, self.digest(DIGEST // 2)[0], self.done(),
                list(dict.fromkeys(leads))[:40], self.related(n), self.lang, self.tag,
            ),
            prompts.gaps_schema(engines),
        )  # fmt: skip
        plan = self.r["plan"]
        # Added at the end only: the numbers that the sources already carry stay true.
        new = [q.strip() for q in answer["new_questions"] if q.strip()][:2]
        if new and len(plan["sub_questions"]) < 8 and not answer["enough"]:
            plan["sub_questions"] += new
            self.store.update(self.id, plan=plan)
        # R-38: once, whatever the model thinks, for the questions that nobody answers.
        before = self.store.all("SELECT data FROM syntheses WHERE research_id = ?", self.id)
        forced = (
            answer["enough"]
            and any(not c["sources"] for c in covered)
            and not any(json.loads(b["data"]).get("forced") for b in before)
        )
        papers = self.follow_citations(n + 1)
        self.store.run(
            "INSERT OR REPLACE INTO syntheses VALUES (?, ?, ?)", self.id, n,
            json.dumps(
                {**{k: answer[k] for k in ("known", "gaps", "enough")}, "forced": forced},
                ensure_ascii=False,
            ),
        )  # fmt: skip
        if answer["enough"] and not forced and not papers:
            self.store.event(self.id, "enough", iteration=n)
            self.collected("enough")
            return "report"
        if not self.add_queries(answer["queries"], n + 1, count) and not papers:
            self.store.event(self.id, "no_query", iteration=n)
            self.collected("no_query")
            return "report"
        self.store.update(self.id, iteration=n + 1)
        self.store.event(self.id, "next_pass", iteration=n + 1)
        return "search"

    def done(self) -> list[str]:
        """The queries made and what each one brought: a wording that finds nothing is dropped."""
        rows = self.store.all(
            """SELECT q.*, (SELECT count(*) FROM finds f JOIN sources s ON s.id = f.source_id
               WHERE f.query_id = q.id AND s.status = 'used') AS used
               FROM queries q WHERE q.research_id = ? AND q.engine <> 'citations' ORDER BY q.id""",
            self.id,
        )
        out = []
        for q in rows:
            if q["status"] == "failed":
                told = "the engine did not answer"
            elif q["widened"] is not None:
                told = f"nothing; « {q['widened']} » brought {q['results']} results, {q['used']} useful"
            else:
                told = f"{q['results'] or 0} results, {q['used']} useful"
                told = (
                    f"no result in the period; without the period: {told}" if q["undated"] else told
                )
            out.append(f"{q['engine']}: {q['text']} -> {told}")
        return out

    def related(self, iteration: int) -> list[str]:
        rows = self.store.all(
            "SELECT related FROM queries WHERE research_id = ? AND iteration = ?",
            self.id,
            iteration,
        )
        # One of each query in turn: ten in all, not ten of the first.
        lists = [json.loads(r["related"]) for r in rows]
        turns = [x for group in zip_longest(*lists) for x in group if x]
        return list(dict.fromkeys(turns))[:10]

    def follow_citations(self, iteration: int) -> bool:
        """Once: from the best papers read, to those they cite and those that cite them."""
        if not self.p.citations or not self.store.ready("openalex"):
            return False
        if self.store.value(
            "SELECT 1 FROM queries WHERE research_id = ? AND engine = 'citations'", self.id
        ):
            return False
        rows = self.store.all(
            "SELECT url FROM sources WHERE research_id = ? AND status = 'used' AND copy_of IS NULL"
            " AND instr(flags, 'retracted') = 0 ORDER BY relevance * trust DESC", self.id,
        )  # fmt: skip
        ids = [x for r in rows if (x := paper_id(r["url"]))][:SEEDS]
        if not ids:
            return False
        self.store.run(
            "INSERT INTO queries (research_id, iteration, engine, text, language)"
            " VALUES (?, ?, 'citations', ?, 'en')", self.id, iteration, " ".join(ids),
        )  # fmt: skip
        return True

    def nothing_used(self, iteration: int) -> None:
        """R-41: no report without a source. A later pass may still find some."""
        if self.store.value(
            "SELECT 1 FROM sources WHERE research_id = ? AND reason = 'analysis'", self.id
        ):
            raise self.last_error or LLMError("llm_bad_answer", "no page could be analysed")
        if iteration >= self.passes:
            raise ScoutError("nothing_found", status=404)

    # ---- report ----

    def digest(self, room: int) -> tuple[str, set[int]]:
        """The numbered sources, as many as fit, and their numbers."""
        return sources_digest(self.store, self.id, room)

    async def report(self) -> None:
        if not self.used():
            for w in self.store.research(self.id)["warnings"]:
                if w["code"].startswith(("budget", "stopped")):  # the true reason
                    raise ScoutError(w["code"], status=409)
            self.nothing_used(self.passes)
            raise ScoutError("nothing_found", status=404)
        table = (await self.group())[:TABLE]
        warnings = self.store.research(self.id)["warnings"]
        cut = any(w["code"].startswith(("budget", "stopped")) for w in warnings)

        known: set[int] = set()

        def text(room: int) -> str:
            sources, shown = self.digest(room)
            known.clear()  # only what the model has seen may be cited
            known.update(shown)
            return prompts.report(
                self.r["query"], self.r["context"], self.r["answer"], self.r["plan"], self.p,
                sources, table, cut, self.lang, self.tag, self.previous(),
            )  # fmt: skip

        try:
            report, removed = await self.written(text, known)
        except BudgetReached as e:  # R-03: what was found is never lost for lack of money
            self.cut("report", e)
            self.store.warn(self.id, "report_without_ai")
            self.store.update(self.id, report=self.judged(self.plain_report()))
            return
        if removed:
            self.store.warn(self.id, "findings_removed", count=removed)
        if len(known) < self.used():
            self.store.warn(self.id, "sources_left_out", count=self.used() - len(known))
        self.store.update(self.id, report=self.judged(report))

    async def written(
        self, text: Callable[[int], str], known: set[int]
    ) -> tuple[dict[str, Any], int]:
        """The report of the model, and the number of findings removed for lack of a source."""
        prompt = text(self.affordable())
        log.info("research %s: report from ~%d tokens", self.id, estimate_tokens(prompt))
        for _ in range(2):
            try:
                answer = await self.ask("report", prompt, prompts.REPORT_SCHEMA, final=True)
            except BudgetReached:  # the first answer did not fit, a longer one costs too much
                brief = "\n\nBe brief: the whole answer in less than 1200 words."
                answer = await self.ask(
                    "report", text(SMALLEST) + brief, prompts.REPORT_SCHEMA, True, SHORT
                )
            report, removed = check_report(answer, known)
            if report["findings"]:
                return report, removed
            prompt += "\n\nEvery finding must cite at least one [number] of the list above."
        raise LLMError("llm_bad_answer", "no finding with a source")  # R-33b

    def plain_report(self) -> dict[str, Any]:
        """R-03: written by the program when no call fits any more. No synthesis: what the best
        sources say, each with its number, in the words kept while reading."""
        w = prompts.PLAIN.get(self.lang, prompts.PLAIN["en"])
        rows = self.store.all(
            "SELECT number, title, extract, facts, answers FROM sources WHERE research_id = ?"
            " AND status = 'used' AND copy_of IS NULL ORDER BY relevance * trust DESC, number",
            self.id,
        )
        findings = []
        for r in rows[:KEY_FACTS]:
            facts = json.loads(r["facts"])
            said = facts[0]["text"] if facts else r["extract"][:400]
            findings.append({
                "text": fix_citations(said, set()), "confidence": "low", "sources": [r["number"]],
            })  # fmt: skip
        blocks, told = [], set()
        for i, question in enumerate(self.r["plan"]["sub_questions"], 1):
            mine = [r for r in rows if i in json.loads(r["answers"]) and r["number"] not in told]
            told |= {r["number"] for r in mine}
            blocks.append((question, mine))
        blocks.append((w["other"], [r for r in rows if r["number"] not in told]))
        body = "\n\n".join(
            f"## {title}\n\n"
            + "\n".join(f"- {fix_citations(r['extract'], set())} [{r['number']}]" for r in mine)
            for title, mine in blocks
            if mine
        )
        empty = [c["question"] for c in coverage(self.store, self.id) if not c["sources"]]
        return {"answer": w["answer"], "findings": findings, "body": body, "contradictions": [],
                "gaps": empty, "next_steps": []}  # fmt: skip

    def judged(
        self, report: dict[str, Any], checks: dict[int, Any] | None = None
    ) -> dict[str, Any]:
        """R-35, R-36, R-39: what each finding is worth. checks: verdict by place, 1 = the answer."""
        rows = {
            s["number"]: s
            for s in self.store.all(
                "SELECT number, trust, kind, partial, copy_of, flags FROM sources"
                " WHERE research_id = ? AND number IS NOT NULL",
                self.id,
            )
        }
        findings = []
        for i, f in enumerate(report["findings"], 2):
            sources = [rows[n] for n in f["sources"]]
            check = (checks or {}).get(i)
            findings.append({
                **f,
                "confidence": confidence(f["confidence"], sources, check and check["verdict"]),
                "check": check and check["verdict"],
                "check_reason": check["reason"] if check else "",
                "only_vendors": only_vendors(sources),
            })  # fmt: skip
        first = (checks or {}).get(1)
        return {**report, "findings": findings, "answer_check": first and first["verdict"],
                "answer_reason": first["reason"] if first else ""}  # fmt: skip

    async def verify(self) -> None:
        """R-36: the report against the passages of its sources. A failure here never costs the
        report: it is delivered, and said not to have been checked."""
        r = self.store.research(self.id)
        report = r["report"]
        if not self.p.verify or any(w["code"] == "report_without_ai" for w in r["warnings"]):
            return
        cited = [int(n) for n in re.findall(r"\[(\d+)\]", report["answer"])]
        items = [(report["answer"], list(dict.fromkeys(cited)))]
        items += [(f["text"], f["sources"]) for f in report["findings"]]
        room = PASSAGES // len(items)
        texts = [(text, self.passages(text, numbers, room)) for text, numbers in items]
        try:
            answer = await self.ask(
                "verify", prompts.verify(texts, self.lang, self.tag),
                prompts.VERIFY_SCHEMA, final=True,
            )  # fmt: skip
        except (LLMError, BudgetReached) as e:
            self.store.warn(self.id, "verify_failed", **why(e))
            return
        checks = {c["statement"]: c for c in answer["checks"]}
        if not cited:  # an answer without a number has nothing to be compared with
            checks.pop(1, None)
        report = self.judged(report, checks)
        done = sum(f["check"] is not None for f in report["findings"])
        if done < len(report["findings"]):
            total = len(report["findings"])
            self.store.warn(self.id, "verify_partial", done=done, total=total)
        self.store.update(self.id, report=report)
        doubtful = sum(f["check"] == "unsupported" for f in report["findings"])
        if doubtful:
            self.store.warn(self.id, "findings_doubtful", count=doubtful)
        if report["answer_check"] == "unsupported":
            self.store.warn(self.id, "answer_doubtful")
        self.store.event(self.id, "verified", count=len(checks))

    def passages(self, statement: str, numbers: list[int], room: int) -> str:
        """The checked quotes of the sources, then the passages of their pages nearest to it."""
        rows = [
            s for n in numbers[:6]
            if (s := self.store.one("SELECT * FROM sources WHERE research_id = ? AND number = ?", self.id, n))
        ]  # fmt: skip
        out = []
        for s in rows:
            quotes = "\n".join(f"« {f['quote']} »" for f in json.loads(s["facts"]))
            whole = self.s.kept_text(s["full_url"], s["url"]) or s["content"] or ""
            if s["partial"] == "snippet":
                whole = s["snippet"]
            share = room // len(rows)
            near = closest(f"{s['content'] or ''}\n{whole}", statement, max(300, share // 3))
            data = self.store.all("SELECT data FROM records WHERE source_id = ?", s["id"])
            kept = "\n".join(prompts.compact(json.loads(d["data"]))[:LINE] for d in data[:3])
            text = "\n".join(x for x in (quotes, near, kept) if x)
            out.append(
                f"[{s['number']}] {domain_of(s['url'])}, {s['published'] or 'no date'}\n{text[:share]}"
            )
        return "\n".join(out) or "none"

    def affordable(self) -> int:
        """R-03: characters of sources that the money left allows, a second attempt included if
        that still leaves enough to say something."""
        room = self.budget.room()
        best = DIGEST
        if room is not None:
            room -= self.prices.short() + self.prices.verify()
            for tries in (2, 1):
                best = DIGEST
                while (
                    best > SMALLEST and self.prices.report(self.prices.fixed + best) * tries > room
                ):
                    best -= 5000
                if best > SMALLEST:
                    break
        return best

    def previous(self) -> str:
        """The last report of the watch, to say what changed."""
        before = self.params.get("previous")
        if not before or not self.store.value("SELECT 1 FROM researches WHERE id = ?", before):
            return ""
        r = self.store.research(before)
        if not r["report"]:
            return ""
        report = r["report"]
        text = "\n".join([report["answer"], *(f"- {f['text']}" for f in report["findings"])])
        table = data_lines(self.store, r, TABLE // 4)
        text = fix_citations(f"Date: {iso(r['created_at'])}\n{text}", set())
        return (text[: TABLE // 4] + (f"\nDATA THEN:\n{table}" if table else ""))[: TABLE // 2]

    async def group(self) -> str:
        """The data table for the report, with the similar records grouped if the profile asks."""
        spec = self.p.records
        if spec is None:
            return ""
        rows = research_records(self.store, self.id, self.p)
        if not rows:
            return ""
        if not spec.group or len(rows) < 3:
            return data_lines(self.store, self.store.research(self.id), TABLE)
        # Every source in turn: if the money runs out, what is grouped is still a fair sample.
        rank: Counter[int] = Counter()
        turns = []
        for i, row in enumerate(rows):
            turns.append((rank[row["source_id"]], i))
            rank[row["source_id"]] += 1
        rows = [rows[i] for _, i in sorted(turns)]
        # From here only the report itself is set aside.
        prices = self.prices
        fixed_cost = prices.report(prices.fixed + SMALLEST) + prices.short() + prices.verify()
        self.budget.set_aside(min(self.budget.reserve, fixed_cost))
        made: dict[str, dict[str, Any]] = {}
        done = 0
        for start in range(0, len(rows), BATCH):
            batch = rows[start : start + BATCH]
            try:
                answer = await self.ask(
                    "group",
                    prompts.group(
                        self.asked, spec, [prompts.compact(r["data"])[:LINE] for r in batch],
                        [g["title"] for g in made.values()], self.lang, self.tag,
                    ),
                    prompts.GROUP_SCHEMA,
                )  # fmt: skip
            except (LLMError, BudgetReached) as e:
                if isinstance(e, LLMError) and e.fatal:
                    raise
                if done:
                    break
                self.store.warn(self.id, "group_failed", **why(e))
                return data_lines(self.store, self.store.research(self.id), TABLE)
            taken: set[int] = set()
            for g in answer["groups"]:
                mine = [
                    i for i in dict.fromkeys(g["items"]) if 1 <= i <= len(batch) and i not in taken
                ]
                if not mine:
                    continue
                taken.update(mine)
                group = made.setdefault(fold(g["title"]).strip(), {**g, "rows": []})
                group["rows"] += [batch[i - 1] for i in mine]
            done = start + len(batch)
        if done < len(rows):
            self.store.warn(self.id, "group_partial", done=done, total=len(rows))
        return self.save_groups(list(made.values()), done, len(rows))

    def save_groups(self, groups: list[dict[str, Any]], done: int, total: int) -> str:
        """Counted here, never by the model. The table for the report, most frequent first."""
        self.store.run("UPDATE records SET group_id = NULL WHERE research_id = ?", self.id)
        self.store.run("DELETE FROM groups WHERE research_id = ?", self.id)
        blocks = []
        for g in groups:
            cur = self.store.run(
                "INSERT INTO groups (research_id, title, summary) VALUES (?, ?, ?)",
                self.id, g["title"], g["summary"],
            )  # fmt: skip
            for row in g["rows"]:
                self.store.run(
                    "UPDATE records SET group_id = ? WHERE id = ?", cur.lastrowid, row["id"]
                )
            sources = {n for row in g["rows"] for n in (row["number"], *row["also"])}
            samples = "\n".join(
                f"  [{row['number']}] {prompts.compact(row['data'])[:LINE]}"
                for row in g["rows"][:5]
            )
            blocks.append(
                (len(sources), f"- {g['title']}: {len(g['rows'])} items from {len(sources)} "
                 f"sources. {g['summary']}\n{samples}")
            )  # fmt: skip
        blocks.sort(key=lambda x: -x[0])
        head = f"Counted on {done} items out of {total}, a sample.\n" if done < total else ""
        text = head + "\n".join(text for _, text in blocks)
        return text if len(text) <= TABLE else text[:TABLE].rsplit("\n", 1)[0]


def is_before(published: str | None, since: str) -> bool:
    """« 2024 » is before 2025-03-01, not before 2024-06-01. No date: not known, so not old."""
    day = (published or "")[:10]
    return bool(re.match(r"\d{4}", day)) and day < since[: len(day)]


def coverage(store: Any, research_id: str) -> list[dict[str, Any]]:
    """For each sub-question, the number of independent sources that help to answer it."""
    plan = store.research(research_id)["plan"] or {}
    counted: Counter[int] = Counter(
        n
        for row in store.all(
            "SELECT answers FROM sources WHERE research_id = ? AND status = 'used'"
            " AND copy_of IS NULL", research_id,
        )
        for n in json.loads(row["answers"])
    )  # fmt: skip
    return [
        {"question": q, "sources": counted[i]}
        for i, q in enumerate(plan.get("sub_questions", []), 1)
    ]


def sources_digest(
    store: Any, research_id: str, room: int, numbers: dict[int, int] | None = None
) -> tuple[str, set[int]]:
    """The best sources of each sub-question in turn: when room lacks, no question loses all of
    its own. Returns the text and the numbers really in it. numbers: those of the project."""

    def named(n: int) -> int:
        return numbers[n] if numbers else n

    rows = store.all(
        "SELECT * FROM sources WHERE research_id = ? AND status = 'used'"
        " ORDER BY copy_of IS NOT NULL, relevance * trust DESC, number",
        research_id,
    )
    lines: dict[int, list[dict[str, Any]]] = {}
    for r in rows:
        r["answers"] = json.loads(r["answers"])
        for n in r["answers"] or [0]:
            lines.setdefault(n, []).append(r)
    # Those that answer no question in particular come after the turns of the others.
    rest = lines.pop(0, [])
    turns = [r for group in zip_longest(*(lines[n] for n in sorted(lines))) for r in group if r]
    out: list[str] = []
    shown: set[int] = set()
    for r in [*turns, *rest]:
        if r["number"] in shown:
            continue
        bias = json.loads(r["bias"])
        about = ", ".join(map(str, r["answers"]))
        text = (
            f"[{named(r['number'])}] {r['title']} | {domain_of(r['url'])} | {r['published'] or 'no date'} | "
            f"trust {r['trust']}/100, {r['kind']}{' | bias: ' + ', '.join(bias) if bias else ''}"
            f"{' | sub-questions: ' + about if about else ''}"
            f"{' | same text as [' + str(named(r['copy_of'])) + ']' if r['copy_of'] else ''}"
            f"{prompts.flags(r)}"
            f"{' | ' + prompts.READ_AS[r['partial']] if r['partial'] else ''}\n{r['extract']}"
            + "".join(f"\n  fact: {f['text']} « {f['quote']} »" for f in json.loads(r["facts"]))
        )
        if room < len(text):
            continue
        room -= len(text)
        out.append(text)
        shown.add(r["number"])
    return "\n\n".join(out), shown


def data_lines(
    store: Any, r: dict[str, Any], room: int, named: dict[int, int] | None = None
) -> str:
    """The table of a research for a prompt, the first rows as many as fit."""
    out = []
    for row in research_records(store, r["id"], Profile.model_validate(r["profile"])):
        places = [named[n] if named else n for n in (row["number"], *row["also"])]
        numbers = "".join(f"[{n}]" for n in dict.fromkeys(places))
        line = f"{numbers} {prompts.compact(row['data'])[:LINE]}"
        if row["unverified"]:
            line += f" (unverified: {', '.join(row['unverified'])})"
        for key, lacking in row["missing"].items():
            line += f" ({key} without: {', '.join(lacking)}, not given)"
        room -= len(line) + 1
        if room < 0:
            break
        out.append(line)
    return "\n".join(out)


def research_records(store: Any, research_id: str, profile: Profile) -> list[dict[str, Any]]:
    """R-12, R-13: without duplicates, sorted as the profile asks, most trusted sources first."""
    if profile.records is None:
        return []
    rows = store.all(
        """SELECT r.id, r.source_id, r.data, r.unverified, r.group_id, s.number, s.url, s.title, s.trust
           FROM records r JOIN sources s ON s.id = r.source_id WHERE r.research_id = ?
           ORDER BY s.trust DESC, r.id""",
        research_id,
    )
    for r in rows:
        r["data"] = json.loads(r["data"])
        r["unverified"] = json.loads(r["unverified"])
    rows = rec.arrange(rows, profile.records)
    for r in rows:  # after the duplicates have completed each other
        r["missing"] = rec.missing_parts(r["data"], profile.records)
    return rows
