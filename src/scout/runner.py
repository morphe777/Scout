"""The queue: starts the researches, oldest first, a few at a time."""

import asyncio
import json
import logging
import secrets
from collections import Counter
from contextlib import suppress
from typing import Any

from scout import projects, prompts
from scout.domain.budget import Budget, Limit, effective_cap
from scout.domain.clock import now, today
from scout.domain.errors import ScoutError
from scout.domain.profile import Profile, for_request
from scout.domain.research import ACTIVE, DONE, fix_citations
from scout.domain.schedule import next_run
from scout.pipeline import (
    INCOMPLETE,
    Pipeline,
    data_lines,
    sources_digest,
)
from scout.prices import DIGEST, MAX_TOKENS, TABLE, Prices
from scout.services import UI, Services

log = logging.getLogger("scout.runner")

MAX_QUEUE = 200
MAX_PER_TOKEN = 10  # waiting: one agent must not hold the queue of the others
RETRY_S = 3600
TRIES = 3


class Runner:
    def __init__(self, services: Services) -> None:
        self.s = services
        self.store = services.store
        self.tasks: dict[str, asyncio.Task[None]] = {}
        # Questions being answered: id of the row, or « p » and its id for those to a project.
        self.asked: dict[int | str, asyncio.Task[None]] = {}
        self._wake = asyncio.Event()
        self._loop: asyncio.Task[None] | None = None
        self._rate: asyncio.Task[None] | None = None

    def start(self) -> None:
        # R-40: interrupted by a restart, they go on where they were.
        for r in self.store.all("SELECT id FROM researches WHERE status = 'running'"):
            self.store.update(r["id"], status="queued")
            self.store.event(r["id"], "resumed")
        for table in ("questions", "project_questions"):
            self.store.run(
                f"UPDATE {table} SET status = 'failed', error = 'interrupted'"  # noqa: S608
                " WHERE status = 'pending'"
            )
        self._loop = asyncio.create_task(self._run())

    async def stop(self) -> None:
        tasks = [
            t for t in (self._loop, self._rate, *self.tasks.values(), *self.asked.values()) if t
        ]
        tasks += self.s.notifier.tasks
        for t in tasks:
            t.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    async def _run(self) -> None:
        purged = 0.0
        while True:
            try:
                if now() - purged > 86400:
                    purged = now()
                    if count := self.store.purge():
                        log.info("%d old researches deleted", count)
                    self.backup()
            except Exception:
                log.exception("purge and backup")
            try:
                if self.s.rates.due():  # aside: a silent bank must not delay the queue
                    self._rate = asyncio.create_task(self._read_rate())
            except Exception:
                log.exception("rate")
            try:
                self.run_watches()
            except Exception:
                log.exception("watches")
            try:
                self._start_next()
                self.s.notifier.check_budget()
            except Exception:
                log.exception("queue")
            self._wake.clear()
            try:
                await asyncio.wait_for(self._wake.wait(), 60)
            except TimeoutError:
                continue

    async def _read_rate(self) -> None:
        try:
            await self.s.rates.update(daily=True)
        except ScoutError:
            pass  # logged, shown in the settings, tried again in an hour
        except Exception:
            log.exception("rate")

    def backup(self) -> None:
        """R-71: once a day, whatever the number of restarts; nothing to save before the password."""
        folder = self.s.settings.data_dir / "backup"
        saved = folder / "scout.db"
        recent = saved.exists() and now() - saved.stat().st_mtime < 82800
        if not recent and self.store.value("SELECT password_hash FROM app"):
            self.store.backup(folder)

    def wake(self) -> None:
        self._wake.set()

    def _start_next(self) -> None:
        """The caller with the fewest researches running goes first, then the oldest request."""
        waiting = [
            r
            for r in self.store.all(
                "SELECT id, caller FROM researches WHERE status = 'queued' ORDER BY created_at"
            )
            if r["id"] not in self.tasks
        ]
        running = Counter(
            r["caller"]
            for r in self.store.all("SELECT caller FROM researches WHERE status = 'running'")
        )
        while waiting and len(self.tasks) < self.store.settings()["parallel_researches"]:
            r = min(waiting, key=lambda r: running[r["caller"]])
            waiting.remove(r)
            running[r["caller"]] += 1
            self.tasks[r["id"]] = asyncio.create_task(self._one(r["id"]))

    async def _one(self, research_id: str) -> None:
        try:
            await Pipeline(self.s, research_id).run()
        except Exception as e:  # a broken row must not block the queue
            log.exception("research %s", research_id)
            self.store.update(
                research_id, status="failed", error="internal", error_detail=type(e).__name__,
                finished_at=now(),
            )  # fmt: skip
        finally:
            self.tasks.pop(research_id, None)
            self.wake()
        self.watch_ended(research_id)

    # ---- commands ----

    def create(
        self,
        query: str,
        caller: str,
        context: str = "",
        profile: str | None = None,
        depth: str = "standard",
        language: str | None = None,
        max_cost_eur: float | None = None,
        can_ask: bool = False,
        project: str = "",
        watch_id: int | None = None,
        **scope: Any,
    ) -> str:
        """scope: max_age_days, country, sites, urls, confidential, previous. Answers at once:
        everything that calls a model, the choice of the profile included, is done in the queue."""
        count = "SELECT count(*) FROM researches WHERE status = 'queued'"
        if self.store.value(count) >= MAX_QUEUE or (
            caller != UI and self.store.value(f"{count} AND caller = ?", caller) >= MAX_PER_TOKEN
        ):
            raise ScoutError("queue_full", status=429)
        if not project and caller != UI:
            project = self.store.value("SELECT project FROM tokens WHERE name = ?", caller) or ""
        self.s.ready_for(profile or "", bool(scope.get("confidential")))
        enabled = self.store.profiles(enabled_only=True)
        if profile is not None:
            found = self.store.profile(profile)
            if not found["enabled"]:
                raise ScoutError("profile_off", profile, 409)
        elif enabled:
            found = enabled[0]  # stands in until the first step chooses
        else:
            raise ScoutError("unknown_profile", status=404)
        params = {
            "depth": depth,
            "language": language or self.store.language(),
            "asked_cap_eur": max_cost_eur,
            "max_cost_eur": max_cost_eur
            if profile is None
            else effective_cap(max_cost_eur, found["profile"]["max_cost_eur"]),
            "can_ask": can_ask,
            **{k: v for k, v in scope.items() if v},
        }
        data = Profile.model_validate(found["profile"])
        if profile is not None:
            data = for_request(data, params)
        if profile is not None:  # else checked once Scout has chosen
            asked = {"query": query, "context": context, "answer": "", "params": params,
                     "profile": data.model_dump(), "profile_id": profile}  # fmt: skip
            Prices(self.s, asked).check()  # R-09
        research_id = secrets.token_hex(5)
        self.store.run(
            "INSERT INTO researches (id, query, context, project, watch_id, profile_id, profile,"
            " params, caller, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', ?)",
            research_id, query, context, self.store.project_name(project), watch_id, profile or "", data.model_dump_json(),
            json.dumps(params, ensure_ascii=False), caller, now(),
        )  # fmt: skip
        self.store.index(research_id)
        self.wake()
        return research_id

    # ---- watches ----

    def run_watches(self) -> None:
        """R-60, R-61, R-62."""
        for w in self.store.all(
            "SELECT * FROM watches WHERE enabled = 1 AND (next_at <= ? OR retry_at <= ?)",
            now(), now(),
        ):  # fmt: skip
            due = w["next_at"] <= now()
            self.store.run(
                "UPDATE watches SET next_at = ?, retry_at = NULL, tries = ? WHERE id = ?",
                next_run(w["every"], w["hour"], now(), w["day"]) if due else w["next_at"],
                1 if due else w["tries"] + 1, w["id"],
            )  # fmt: skip
            with suppress(ScoutError):  # kept with the watch
                self.run_watch(w)

    def watch_ended(self, research_id: str) -> None:
        r = self.store.research(research_id)
        w = self.store.one("SELECT * FROM watches WHERE id = ?", r["watch_id"])
        if w is None:
            return
        path = f"/researches/{research_id}"
        if r["status"] == "failed":
            self.watch_failed(w["id"], r["error"], path)
        elif r["status"] in DONE:
            self.store.run(
                "UPDATE watches SET error = NULL, tries = 0, retry_at = NULL WHERE id = ?", w["id"]
            )
            self.s.notifier.send("watch_done", path, name=w["name"], text=r["report"]["answer"])

    def watch_failed(self, watch_id: int, error: str, path: str = "/watches") -> None:
        """R-62. tries = 0: started by hand, the person sees the failure and decides."""
        w = self.store.one("SELECT * FROM watches WHERE id = ?", watch_id)
        if w is None:
            return
        again: float | None = now() + RETRY_S
        if not 0 < w["tries"] < TRIES or now() + RETRY_S >= w["next_at"]:
            again = None
        self.store.run(
            "UPDATE watches SET error = ?, retry_at = ? WHERE id = ?", error, again, watch_id
        )
        if w["tries"] == 1:
            self.s.notifier.send("watch_failed", path, name=w["name"], text=error)

    def run_watch(self, w: dict[str, Any]) -> str | None:
        """One run, unless the last one is not over: it does the work of this one."""
        if self.store.value(
            "SELECT 1 FROM researches WHERE watch_id = ? AND status IN ('queued', 'running')",
            w["id"],
        ):
            return None
        last = self.store.value(
            "SELECT id FROM researches WHERE watch_id = ? AND status IN ('completed', 'partial')"
            " ORDER BY created_at DESC LIMIT 1",
            w["id"],
        )
        try:
            return self.create(
                **json.loads(w["request"]), caller=UI, watch_id=w["id"], previous=last
            )
        except ScoutError as e:
            log.warning("watch %s: %s", w["id"], e)
            self.watch_failed(w["id"], e.code)
            raise

    def answer(self, research_id: str, text: str) -> None:
        r = self.store.research(research_id)
        if r["status"] != "needs_input":
            raise ScoutError("not_waiting", status=409)
        questions = "\n".join(f"- {q}" for q in r["questions"])
        self.store.update(research_id, answer=f"{questions}\n=> {text}", status="queued")
        self.wake()

    def finish(self, research_id: str) -> None:
        """Stop collecting and write the report with what was found."""
        r = self.store.research(research_id)
        if r["status"] not in ACTIVE:
            raise ScoutError("not_running", status=409)
        if r["plan"] is None:
            raise ScoutError("no_plan_yet", status=409)
        self.store.update(research_id, finish_early="1")
        self.wake()

    async def cancel(self, research_id: str) -> None:
        r = self.store.research(research_id)
        if r["status"] not in (*ACTIVE, "needs_input"):
            raise ScoutError("not_running", status=409)
        task = self.tasks.get(research_id)
        if task:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        self.store.event(research_id, "cancelled", "warning")
        if r["report"]:  # R-43: the one of before the resumption
            self.store.warn(research_id, "resume_failed", error="cancelled")
        self.store.update(
            research_id, status="partial" if r["report"] else "cancelled", finished_at=now()
        )
        self.wake()

    async def cancel_all(self, caller: str) -> int:
        """R-51: a revoked token stops spending at once."""
        rows = self.store.all(
            "SELECT id FROM researches WHERE caller = ?"
            " AND status IN ('queued', 'running', 'needs_input')",
            caller,
        )
        stopped = 0
        for r in rows:
            with suppress(ScoutError):  # ended on its own in the meantime
                await self.cancel(r["id"])
                stopped += 1
        for table, prefix in (("questions", ""), ("project_questions", "p")):
            asking = f"SELECT id FROM {table} WHERE caller = ? AND status = 'pending'"  # noqa: S608
            for q in self.store.all(asking, caller):
                key = f"{prefix}{q['id']}" if prefix else q["id"]
                if task := self.asked.get(key):
                    task.cancel()
                    await asyncio.gather(task, return_exceptions=True)
                    self.asked.pop(key, None)
            self.store.run(
                f"UPDATE {table} SET status = 'failed', error = 'interrupted'"  # noqa: S608
                " WHERE caller = ? AND status = 'pending'",
                caller,
            )
        return stopped

    async def ask_project(
        self, project: str, question: str, caller: str, wait: float
    ) -> dict[str, Any]:
        """R-90: one answer from all the finished researches of a project. Not ready after `wait`
        seconds: status pending; the same question asked again gives the same answer, never paid
        for twice, as long as no other research has ended."""
        reader = None if caller == UI else caller
        name = projects.known_name(self.store, project, reader)
        every = projects.researches(self.store, name, reader)
        rows = [r for r in every if r["status"] in DONE]
        if not rows:
            raise ScoutError("no_finished_research", name, 409)
        confidential = any(r["params"].get("confidential") for r in every)  # R-91: in any state
        self.s.models("writing", "", confidential)  # refused now rather than later
        readable = {r["id"] for r in rows}
        same = self.store.all(
            "SELECT id, researches, left_out FROM project_questions WHERE project = ?"
            " AND question = ? AND status <> 'failed' AND at >= ? ORDER BY id DESC",
            name, question, max(r["finished_at"] or 0 for r in rows),
        )  # fmt: skip
        # R-53: an answer drawn from what this caller may read, all of it and nothing else.
        row_id = next(
            (
                int(q["id"])
                for q in same
                if (used := set(json.loads(q["researches"]))) <= readable
                and len(used) + q["left_out"] == len(readable)
            ),
            None,
        )
        if row_id is None:
            seen = projects.material(self.store, rows, question)
            # Its researches are known from the start: deleting one of them forgets the answer too.
            row_id = self.store.run(
                "INSERT INTO project_questions (project, at, caller, question, researches, left_out)"
                " VALUES (?, ?, ?, ?, ?, ?)",
                name, now(), caller, question, json.dumps(seen["used"]), seen["left_out"],
            ).lastrowid or 0  # fmt: skip
            job = self._answer_project(row_id, name, seen, question, caller, confidential)
            self.asked[f"p{row_id}"] = asyncio.create_task(job)
        if task := self.asked.get(f"p{row_id}"):
            await asyncio.wait({task}, timeout=wait)
        row = self.store.one("SELECT * FROM project_questions WHERE id = ?", row_id)
        if row is None:  # a research of the project was deleted meanwhile
            raise ScoutError("interrupted", status=409)
        if row["status"] == "failed":
            raise ScoutError(row["error"], status=409)
        secret = projects.hidden(self.store, name, reader)
        return {**projects.question(row), "researches_hidden": len(secret)}

    async def _answer_project(
        self, row_id: int, project: str, seen: dict[str, Any], question: str, caller: str,
        confidential: bool,
    ) -> None:  # fmt: skip
        start = self.store.value("SELECT coalesce(max(id), 0) FROM calls")
        own = Limit(
            "budget_research",
            lambda: self.store.settings()["research_cap_eur"],
            lambda: self.store.value(
                "SELECT coalesce(sum(cost_eur), 0) FROM calls WHERE id > ? AND step = 'project'"
                " AND project = ? AND caller = ?", start, project, caller,
            ),
        )  # fmt: skip
        budget = Budget([own, *self.s.shared_limits(caller, project)])
        tag = prompts.new_tag()
        try:
            text = projects.prompt(
                question, project, seen["text"], seen["left_out"], self.store.language(), tag
            )
            answer = await self.s.ask(
                "project", prompts.system(tag), text, prompts.PROJECT_SCHEMA,
                MAX_TOKENS["project"], budget.hold, None, caller, "", confidential, project,
            )  # fmt: skip
            known = set(seen["sources"])
            clean = fix_citations(answer["answer"], known)
            against = [fix_citations(x, known) for x in answer["contradictions"] if x.strip()]
            cited = {int(n) for n in projects.CITED.findall("\n".join([clean, *against]))}
            sources = [s for n, s in sorted(seen["sources"].items()) if n in cited]
            self.store.run(
                "UPDATE project_questions SET status = 'done', answer = ?, contradictions = ?,"
                " enough = ?, sources = ? WHERE id = ?",
                clean, json.dumps(against, ensure_ascii=False),
                int(answer["enough"] and bool(cited)),  # nothing cited: nothing proven
                json.dumps(sources, ensure_ascii=False), row_id,
            )  # fmt: skip
        except Exception as e:
            code = e.code if isinstance(e, ScoutError) else "internal"
            log.warning("question on a project: %s", e if code != "internal" else type(e))
            self.store.run(
                "UPDATE project_questions SET status = 'failed', error = ? WHERE id = ?",
                code, row_id,
            )  # fmt: skip
        finally:
            self.asked.pop(f"p{row_id}", None)

    def resume(
        self, research_id: str, max_cost_eur: float | None, change_cap: bool, person: bool
    ) -> None:
        """Failed, cancelled or cut short: goes on from the step that did not end.

        R-04: a token may only lower the cap; the person may set any, or none.
        """
        r = self.store.research(research_id)
        if r["status"] not in ("failed", "cancelled", "partial"):
            raise ScoutError("not_resumable", status=409)
        params = r["params"]
        cut = params.pop("cut", None)
        stage = params.pop("cut_at", None) or r["stage"]
        failed_queries = self.store.value(
            "SELECT count(*) FROM queries WHERE research_id = ? AND iteration = ?"
            " AND status = 'failed'",
            research_id, r["iteration"],
        )  # fmt: skip
        if stage == "done":
            stage = "search" if failed_queries else "report"
        if change_cap and person:
            params |= {"max_cost_eur": max_cost_eur, "asked_cap_eur": max_cost_eur}
            params["cap_by_person"] = True
        elif change_cap:
            params["max_cost_eur"] = effective_cap(params["max_cost_eur"], max_cost_eur)
        if cut and cut["cap"] is not None:
            # The same cap would only pay for the same report again.
            limits = self.s.budget({**r, "params": params}).limits
            cap = next((x.value() for x in limits if x.code == cut["code"]), None)
            same_month = cut["month"] == today().strftime("%Y-%m")
            if (
                cap is not None and cap <= cut["cap"]
                and (same_month or cut["code"] == "budget_research")
            ):  # fmt: skip
                raise ScoutError("cap_unchanged", cut["code"], 409)
        # Only what this attempt may solve disappears.
        solved = [*INCOMPLETE, "analysis_failed", "resume_failed", "report_without_ai"]
        if stage == "search":
            solved.append("engine_failed")
        warnings = [w for w in r["warnings"] if not w["code"].startswith(tuple(solved))]
        if r["error"] == "nothing_found":  # the same pages would give nothing again
            stage = "plan"
            self.store.run("DELETE FROM queries WHERE research_id = ?", research_id)
            self.store.run("DELETE FROM sources WHERE research_id = ?", research_id)
        if stage == "search":
            self.store.run(
                "UPDATE queries SET status = 'pending', error = NULL WHERE research_id = ?"
                " AND iteration = ? AND status = 'failed'",
                research_id, r["iteration"],
            )  # fmt: skip
        retry = self.store.run(
            "UPDATE sources SET status = 'selected', reason = NULL WHERE research_id = ?"
            " AND status = 'failed' AND reason = 'analysis'",
            research_id,
        ).rowcount
        if retry and stage in ("gaps", "report", "verify"):
            stage = "read"
        self.store.update(
            research_id, status="queued", stage=stage, params=params, warnings=warnings,
            finish_early=None, error=None, error_detail="", finished_at=None, stop_reason=None,
        )  # fmt: skip
        self.store.event(research_id, "resumed")
        self.wake()

    async def follow_up(
        self, research_id: str, question: str, caller: str, wait: float
    ) -> dict[str, Any]:
        """A question on a finished research. Not ready after `wait` seconds: status pending, the
        answer comes later with the research. The same question is never paid for twice."""
        r = self.store.research(research_id)
        if r["status"] not in DONE:
            raise ScoutError("not_finished", status=409)
        row_id: int | None = self.store.value(
            "SELECT id FROM questions WHERE research_id = ? AND question = ? AND status <> 'failed'"
            " AND at >= ?",  # an older answer knew less
            research_id, question, r["finished_at"] or 0,
        )  # fmt: skip
        if row_id is None:
            row_id = self.store.run(
                "INSERT INTO questions (research_id, at, caller, question) VALUES (?, ?, ?, ?)",
                research_id, now(), caller, question,
            ).lastrowid or 0  # fmt: skip
            self.asked[row_id] = asyncio.create_task(self._answer(row_id, r, question, caller))
        if task := self.asked.get(row_id):
            await asyncio.wait({task}, timeout=wait)
        row = self.store.one(
            "SELECT id, question, status, answer, enough, error FROM questions WHERE id = ?", row_id
        )
        if row is None:
            raise ScoutError("unknown_research", research_id, 404)
        if row["status"] == "failed":
            raise ScoutError(row["error"], status=409)
        return {**row, "enough": bool(row["enough"])}

    async def _answer(self, row_id: int, r: dict[str, Any], question: str, caller: str) -> None:
        start = self.store.spent(r["id"])

        def cap() -> float | None:
            return self.store.settings()["research_cap_eur"]  # type: ignore[no-any-return]

        own = Limit("budget_research", cap, lambda: self.store.spent(r["id"]) - start)
        budget = Budget([own, *self.s.shared_limits(caller, r["project"])])
        report = r["report"]
        text = "\n".join(
            [report["answer"], *(f["text"] for f in report["findings"]), report["body"]]
        )
        tag = prompts.new_tag()
        try:
            answer = await self.s.ask(
                "follow", prompts.system(tag),
                prompts.follow_up(
                    question, r["query"], text, data_lines(self.store, r, TABLE),
                    sources_digest(self.store, r["id"], DIGEST)[0], r["params"]["language"], tag,
                ),
                prompts.FOLLOW_SCHEMA, MAX_TOKENS["follow"], budget.hold, r["id"], caller,
                r["profile_id"], bool(r["params"].get("confidential")),
            )  # fmt: skip
            numbers = self.store.all(
                "SELECT number FROM sources WHERE research_id = ? AND number IS NOT NULL", r["id"]
            )
            clean = fix_citations(answer["answer"], {n["number"] for n in numbers})
            self.store.run(
                "UPDATE questions SET status = 'done', answer = ?, enough = ? WHERE id = ?",
                clean, int(answer["enough"]), row_id,
            )  # fmt: skip
        except Exception as e:
            code = e.code if isinstance(e, ScoutError) else "internal"
            log.warning("question on %s: %s", r["id"], e if code != "internal" else type(e))
            self.store.run(
                "UPDATE questions SET status = 'failed', error = ? WHERE id = ?", code, row_id
            )
        finally:
            self.asked.pop(row_id, None)
