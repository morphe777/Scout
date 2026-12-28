"""The API (`/api`) and the web interface, on one port. The MCP server is another client of it.

A person opens a session (cookie). An agent sends a token (`Authorization: Bearer`). With the
cookie, every change also needs the header `X-Scout: 1`, which another site cannot send.
"""

import asyncio
import json
import logging
import secrets
import sqlite3
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from datetime import date, datetime, time
from time import strftime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles
from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
    model_validator,
)

from scout import __version__, auth, export, projects, views
from scout.access import ACCESS, PUBLIC, allowed
from scout.config import Settings
from scout.db import check_data_dir, migrate, open_database, transaction
from scout.domain.budget import Budget
from scout.domain.calls import TYPE_OF, CallType, ModelChoice, TypeModels
from scout.domain.clock import PARIS, month_start, now, today
from scout.domain.errors import EngineError, LLMError, ScoutError
from scout.domain.passages import fold
from scout.domain.profile import Domain, Profile, slug
from scout.domain.research import DONE, Depth
from scout.domain.schedule import Every, next_run
from scout.domain.urls import is_web, page_key, site_of
from scout.engines.base import Query as SearchQuery
from scout.engines.registry import CONNECTORS, ENGINES, WEB
from scout.llm import STR, obj
from scout.profiles import builtins
from scout.reader import ReadError
from scout.runner import Runner
from scout.services import UI, Services
from scout.store import SUM_USD, Store
from scout.vault import Vault

log = logging.getLogger("scout")

COOKIE = "scout_session"
CSRF_HEADER = "x-scout"
MAX_WAIT_S = 55


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class SetupIn(Body):
    code: str = Field(max_length=64)
    password: str = Field(max_length=auth.PASSWORD_MAX)


class LoginIn(Body):
    password: str = Field(max_length=auth.PASSWORD_MAX)


class PasswordIn(Body):
    current: str = Field(max_length=auth.PASSWORD_MAX)
    new: str = Field(max_length=auth.PASSWORD_MAX)


class LanguageIn(Body):
    language: Literal["fr", "en"]


# As agents write them: « DE », « https://www.example.com/ ».
Code = Annotated[
    str,
    BeforeValidator(lambda v: v.strip().lower() if isinstance(v, str) else v),
    StringConstraints(pattern=r"^[a-z]{2}$"),
]
Site = Annotated[Domain, BeforeValidator(lambda v: (site_of(v) or v) if isinstance(v, str) else v)]


class ResearchIn(Body):
    query: str = Field(min_length=3, max_length=4000)
    context: str = Field(default="", max_length=20000)
    profile: str | None = None
    depth: Depth = "standard"
    language: Code | None = None
    max_cost_eur: float | None = Field(default=None, gt=0)
    can_ask: bool = False
    # Free label: one project, one word, always the same.
    project: str = Field(default="", max_length=60)
    # For this research only, instead of what the profile says.
    max_age_days: int | None = Field(default=None, ge=1, le=36500)
    country: Code | None = None
    # Of the queries. Empty: those of the profile, or of the country if it changes.
    languages: list[Code] = Field(default=[], max_length=5)
    sites: list[Site] = Field(default=[], max_length=20)
    # Pages to read first, whatever the engines find.
    urls: list[str] = Field(default=[], max_length=10)
    # R-82: only the AI providers that the person trusts. The engines still see the queries.
    confidential: bool = False

    @field_validator("urls")
    @classmethod
    def _web(cls, urls: list[str]) -> list[str]:
        if bad := [u for u in urls if not is_web(u) or len(u) > 2000]:
            raise ValueError(f"not a web address: {bad[0][:100]}")
        return urls


class WatchIn(Body):
    name: str = Field(min_length=1, max_length=80)
    request: ResearchIn
    every: Every
    hour: int = Field(ge=0, le=23)
    # Weekday (0 = Monday), or day of the month (1 to 31). null: the one of today.
    day: int | None = Field(default=None, ge=0, le=31)
    enabled: bool = True

    def chosen_day(self) -> int:
        if self.every == "week":
            return today().weekday() if self.day is None else min(self.day, 6)
        return today().day if self.day is None else max(self.day, 1)


class AnswerIn(Body):
    answer: str = Field(min_length=1, max_length=8000)


class ResumeIn(Body):
    max_cost_eur: float | None = Field(default=None, gt=0)


class QuestionIn(Body):
    question: str = Field(min_length=3, max_length=2000)
    # Seconds to wait for the answer; then status = pending and it comes with the research.
    wait: int = Field(default=MAX_WAIT_S, ge=0, le=MAX_WAIT_S)


class ProjectQuestionIn(QuestionIn):
    project: str = Field(min_length=1, max_length=60)


class SearchIn(Body):
    query: str = Field(min_length=2, max_length=300)
    profile: str | None = None
    engines: list[str] = Field(default=[], max_length=10)
    site: str = Field(default="", max_length=200)
    language: Code = "fr"
    country: Code = "fr"
    max_age_days: int | None = Field(default=None, ge=1, le=36500)
    limit: int = Field(default=10, ge=1, le=20)


class ReadIn(Body):
    url: str = Field(max_length=2000)
    max_chars: int = Field(default=20000, ge=500, le=200000)
    offset: int = Field(default=0, ge=0)
    fresh: bool = False  # true: never from the cache


class ProfileIn(Body):
    enabled: bool = True
    profile: Profile


class EnabledIn(Body):
    enabled: bool


class ConnectorIn(Body):
    enabled: bool
    config: dict[str, str | None] = {}
    cost_usd: float = Field(ge=0, le=10)


class ProviderIn(Body):
    name: str = Field(min_length=1, max_length=60)
    base_url: str = Field(max_length=300, pattern=r"^https?://\S+$")
    # null: keep the saved key.
    api_key: str | None = Field(default=None, max_length=500)
    free: bool = False
    # May serve the confidential researches.
    trusted: bool = False
    max_parallel: int = Field(default=4, ge=1, le=32)
    timeout_s: int = Field(default=600, ge=10, le=1800)


class SettingsIn(Body):
    """Only the keys sent change. For the caps and the retention, null = unlimited."""

    research_cap_eur: float | None = Field(default=None, gt=0, le=10000)
    month_cap_eur: float | None = Field(default=None, gt=0, le=100000)
    # Typed by the person: only stays with rate_auto = false.
    usd_eur: float = Field(default=0.92, gt=0.1, lt=10)
    rate_auto: bool = True
    parallel_researches: int = Field(default=2, ge=1, le=10)
    parallel_pages: int = Field(default=4, ge=1, le=16)
    page_chars: int = Field(default=24000, ge=4000, le=200000)
    cache_days: int = Field(default=7, ge=0, le=365)
    retention_days: int | None = Field(default=None, ge=1, le=36500)
    fast_model: ModelChoice | None = None
    smart_model: ModelChoice | None = None
    # The types sent change, the others stay.
    call_models: dict[CallType, TypeModels] = {}
    webhook_url: str = Field(default="", max_length=1000, pattern=r"^(https?://\S+)?$")
    public_url: str = Field(default="", max_length=300, pattern=r"^(https?://\S+)?$")


class ProjectIn(Body):
    name: str = Field(min_length=1, max_length=60)
    month_cap_eur: float | None = Field(default=None, gt=0, le=100000)


class TokenRights(Body):
    access: Literal["read", "write"] = "write"
    # Last day of validity (Paris), null = no end.
    expires_on: str | None = Field(default=None, pattern=r"^\d{4}-\d{2}-\d{2}$")
    month_cap_eur: float | None = Field(default=None, gt=0, le=100000)
    # For the researches of this agent that name no project.
    project: str = Field(default="", max_length=60)


class TokenIn(TokenRights):
    name: str = Field(min_length=1, max_length=60)

    @model_validator(mode="after")
    def _not_reserved(self) -> "TokenIn":
        self.name = self.name.strip()
        if not self.name or self.name == UI:
            raise ValueError("reserved name")
        return self


class Caller(BaseModel):
    name: str
    access: str  # "ui", "read" or "write"
    session: str = ""


def create_app(settings: Settings, services: Services | None = None) -> FastAPI:
    check_data_dir(settings.data_dir)
    saved = settings.data_dir / "backup" / "scout.db"
    if migrate(settings.database) and saved.exists():
        # R-71: a new, empty database must never replace the copy of a lost one.
        kept = saved.with_name(f"scout-{strftime('%Y%m%d-%H%M%S')}.db")
        saved.rename(kept)
        log.warning("New database, but a copy of an older one exists. It is kept: %s", kept)
    conn = services.store.conn if services else open_database(settings.database)
    store = services.store if services else Store(conn, Vault(settings.secret_key))
    throttle = auth.Throttle()
    # One check of a password at a time: otherwise a burst would pass before the first failure.
    door = asyncio.Lock()
    state: dict[str, str] = {}

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        s = services or Services(settings, store)
        app.state.services = s
        app.state.runner = Runner(s)
        if auth.password_hash(conn) is None:
            state["setup_code"] = secrets.token_urlsafe(9)
            # Convention: the one-time code is read in the container logs.
            log.warning("No password yet. One-time setup code: %s", state["setup_code"])
        if not store.vault.encrypted:
            log.warning("SCOUT_SECRET_KEY is not set: API keys are stored in clear")
        app.state.runner.start()
        yield
        await app.state.runner.stop()
        if services is None:
            await s.close()
            conn.close()

    app = FastAPI(
        title="Scout",
        version=__version__,
        lifespan=lifespan,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
    )

    def session_of(request: Request) -> str:
        token = request.cookies.get(COOKIE, "")
        return token if auth.session_valid(conn, token) else ""

    async def caller_of(request: Request) -> Caller:
        """R-50: every route goes through here."""
        level = ACCESS.get((request.method, request.scope["route"].path))
        if level is None:
            raise HTTPException(403, "not_declared")
        scheme, _, value = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() == "bearer":
            row = store.check_token(value.strip())
            if row is None:
                raise HTTPException(401, "bad_token", {"WWW-Authenticate": "Bearer"})
            if not allowed(level, row["access"]):
                raise HTTPException(403, "token_not_allowed")
            return Caller(name=row["name"], access=row["access"])
        if request.method != "GET" and request.headers.get(CSRF_HEADER) != "1":
            raise HTTPException(403, "missing_header")
        session = session_of(request)
        if not session and level != PUBLIC:
            raise HTTPException(401, "not_authenticated")
        return Caller(name=UI, access="ui", session=session)

    Who = Annotated[Caller, Depends(caller_of)]
    api = APIRouter(prefix="/api", dependencies=[Depends(caller_of)])

    @app.exception_handler(ScoutError)
    async def scout_error(_: Request, e: ScoutError) -> JSONResponse:
        return JSONResponse({"detail": e.code, "info": e.detail}, status_code=e.status)

    @app.exception_handler(RequestValidationError)
    async def invalid(_: Request, e: RequestValidationError) -> JSONResponse:
        first = e.errors()[0]
        place = ".".join(str(x) for x in first["loc"][1:])
        return JSONResponse(
            {"detail": "invalid", "info": f"{place}: {first['msg']}"}, status_code=422
        )

    @app.middleware("http")
    async def headers(request: Request, call_next: Callable[[Request], Any]) -> Any:
        response = await call_next(request)
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; img-src 'self' data:; style-src 'self' 'unsafe-inline'; "
            "object-src 'none'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'"
        )
        if request.url.path.startswith("/api/"):
            response.headers["Cache-Control"] = "no-store"
            if request.method != "GET" or response.status_code >= 500:
                log.info("%s %s -> %d", request.method, request.url.path, response.status_code)
        return response

    def set_cookie(response: Response, token: str) -> None:
        response.set_cookie(
            COOKIE, token, max_age=auth.SESSION_DAYS * 86400, httponly=True,
            secure=settings.secure_cookies, samesite="strict", path="/",
        )  # fmt: skip

    def throttled() -> None:
        left = throttle.locked()
        if left:
            raise HTTPException(429, "too_many_attempts", {"Retry-After": str(int(left) + 1)})

    def srv(request: Request) -> Services:
        found: Services = request.app.state.services
        return found

    def queue(request: Request) -> Runner:
        found: Runner = request.app.state.runner
        return found

    Srv = Annotated[Services, Depends(srv)]
    Queue = Annotated[Runner, Depends(queue)]

    # ---- before login: name of the app only ----

    @api.get("/health")
    async def health() -> dict[str, str]:
        store.value("SELECT 1 FROM app")
        return {"status": "ok"}

    @api.get("/public")
    async def public(request: Request) -> dict[str, Any]:
        return {
            "app": "Scout",
            "setup_required": auth.password_hash(conn) is None,
            "authenticated": bool(session_of(request)),
            "language": store.language(),
        }

    @api.post("/setup")
    async def setup(body: SetupIn, response: Response) -> dict[str, bool]:
        throttled()
        if auth.password_hash(conn) is not None:
            raise HTTPException(409, "already_set")
        code = state.get("setup_code", "")
        if not code or not secrets.compare_digest(body.code.strip().encode(), code.encode()):
            throttle.failed()
            raise HTTPException(403, "bad_code")
        try:
            auth.check_password_rules(body.password)
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        hashed = await asyncio.to_thread(auth.hash_password, body.password)
        # Only if still unset: two setups at once cannot both win.
        cur = conn.execute(
            "UPDATE app SET password_hash = ? WHERE password_hash IS NULL", (hashed,)
        )
        if cur.rowcount == 0:
            raise HTTPException(409, "already_set")
        state.pop("setup_code", None)
        throttle.succeeded()
        set_cookie(response, auth.open_session(conn))
        log.info("Password created")
        return {"ok": True}

    @api.post("/login")
    async def login(body: LoginIn, response: Response) -> dict[str, bool]:
        async with door:
            throttled()
            stored = auth.password_hash(conn)
            if stored is None:
                raise HTTPException(409, "setup_required")
            if not await asyncio.to_thread(auth.verify_password, body.password, stored):
                throttle.failed()
                raise HTTPException(401, "bad_password")
            throttle.succeeded()
        set_cookie(response, auth.open_session(conn))
        return {"ok": True}

    @api.post("/logout")
    async def logout(request: Request, response: Response) -> dict[str, bool]:
        auth.close_session(conn, request.cookies.get(COOKIE, ""))
        response.delete_cookie(
            COOKIE, path="/", secure=settings.secure_cookies, httponly=True, samesite="strict"
        )
        return {"ok": True}

    # ---- researches ----

    @api.get("/me")
    async def me(who: Who) -> dict[str, Any]:
        """Who calls, and what is left to spend."""
        s = store.settings()
        cap = store.value("SELECT month_cap_eur FROM tokens WHERE name = ?", who.name)
        return {
            "name": who.name,
            "access": who.access,
            "research_cap_eur": s["research_cap_eur"],
            "month_cap_eur": s["month_cap_eur"],
            "month_spent_eur": store.month_spent(),
            "own_month_cap_eur": cap,
            "own_month_spent_eur": store.month_spent(who.name),
        }

    def reader(who: Caller) -> str | None:
        """R-53: None for the person, who reads everything."""
        return None if who.access == "ui" else who.name

    @api.get("/researches")
    async def researches(
        who: Who,
        q: str = "",
        status: str = "",
        profile: str = "",
        caller: str = "",
        project: str = "",
        watch: int | None = None,
        limit: Annotated[int, Query(ge=1, le=1000)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> dict[str, Any]:
        clause, own = store.readable(reader(who))
        where: list[str] = [clause]
        args: list[Any] = [*own]
        for word in fold(q).split()[:12]:  # every word, in any order, without accents
            where.append("instr(search_text, ?)")
            args.append(word)
        for column, value in (
            ("status", status), ("profile_id", profile), ("caller", caller),
            ("project", store.project_name(project)), ("watch_id", watch),
        ):  # fmt: skip
            if value:
                where.append(f"{column} = ?")
                args.append(value)
        clause = " AND ".join(where)
        rows = store.all(
            f"SELECT id FROM researches WHERE {clause} ORDER BY created_at DESC LIMIT ? OFFSET ?",  # noqa: S608
            *args, limit, offset,
        )  # fmt: skip
        return {
            "total": store.value(f"SELECT count(*) FROM researches WHERE {clause}", *args),  # noqa: S608
            "items": [views.summary(store, store.research(r["id"])) for r in rows],
        }

    def request_of(body: ResearchIn) -> dict[str, Any]:
        out = body.model_dump()
        out.update({k: out[k].strip() for k in ("query", "context", "project")})
        return {**out, "profile": body.profile or None}

    # A label may hold any character: it is a parameter, never a part of the address.

    @api.get("/projects")
    async def project_labels(who: Who) -> list[str]:
        """The labels already used."""
        return projects.labels(store, reader(who))

    @api.get("/projects/detail")
    async def project_detail(name: str, who: Who) -> dict[str, Any]:
        """Its researches, its totals and the questions asked. No call to a model."""
        return projects.overview(store, name, reader(who))

    @api.get("/projects/records")
    async def project_records(
        name: str,
        who: Who,
        q: str = "",
        profile: str = "",
        since: date | None = None,
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
    ) -> dict[str, Any]:
        """The data of all its finished researches, a part at a time."""
        data = projects.records(store, name, reader(who), q, profile, since)
        keys = ("research_id", "research_title", "profile_id", "page", "also_in")
        return {
            "total": len(data["rows"]),
            "sources_total": data["sources"],
            "researches_hidden": data["hidden"],
            "offset": offset,
            "records": [
                {**{k: x[k] for k in keys}, **record(x)}
                for x in data["rows"][offset : offset + limit]
            ],
        }

    @api.post("/projects/questions")
    async def ask_project(body: ProjectQuestionIn, who: Who, runner: Queue) -> dict[str, Any]:
        return await runner.ask_project(body.project, body.question.strip(), who.name, body.wait)

    @api.put("/projects")
    async def save_project(body: ProjectIn) -> dict[str, bool]:
        """Its cap for a month; null = unlimited."""
        name = store.project_name(body.name)
        store.run("INSERT OR REPLACE INTO projects VALUES (?, ?)", name, body.month_cap_eur)
        return {"ok": True}

    def may_act(research_id: str, who: Caller) -> None:
        """R-52: a token acts on its own researches only: the others are paid by someone else."""
        if who.access != "ui" and store.research(research_id)["caller"] != who.name:
            raise ScoutError("not_yours", status=403)

    @api.post("/researches", status_code=202)
    async def create_research(body: ResearchIn, who: Who, runner: Queue) -> dict[str, Any]:
        research_id = runner.create(**request_of(body), caller=who.name)
        return views.summary(store, store.research(research_id))

    @api.get("/researches/{research_id}")
    async def research(
        research_id: str, who: Who, wait: Annotated[int, Query(ge=0, le=MAX_WAIT_S)] = 0
    ) -> dict[str, Any]:
        """wait: seconds to wait for the end before answering."""
        r = store.research(research_id, reader(who))
        end = now() + wait
        while r["status"] in ("queued", "running") and now() < end:
            await asyncio.sleep(min(1, max(0.01, end - now())))
            r = store.research(research_id)
        return views.detail(store, r)

    def record(x: dict[str, Any]) -> dict[str, Any]:
        """For the agents: the fields of the profile apart, whatever their names."""
        keys = {"source": "number", "other_sources": "also", "url": "url", "group": "group_id"}
        return {
            **{k: x[v] for k, v in keys.items()},
            **{k: x[k] for k in ("unverified", "missing", "data")},
        }

    @api.get("/researches/{research_id}/report", response_model=None)
    async def report(
        research_id: str, who: Who, format: Literal["markdown", "brief", "json"] = "markdown"
    ) -> dict[str, Any] | Response:
        r = store.research(research_id, reader(who))
        if r["status"] not in DONE:
            raise ScoutError("not_finished", r["status"], 409)
        sources = views.sources(store, research_id)
        data = views.records(store, r)
        if format != "json":
            spec = Profile.model_validate(r["profile"]).records
            text = export.markdown(
                r,
                sources,
                data["rows"],
                data["groups"],
                spec,
                views.method(store, r),
                format == "brief",
            )
            name = f"scout-{slug(r['plan']['title'])}.md"
            return PlainTextResponse(
                text,
                media_type="text/markdown; charset=utf-8",
                headers={"Content-Disposition": f'attachment; filename="{name}"'},
            )
        return {
            **views.summary(store, r),
            "plan": r["plan"],
            "report": r["report"],
            "warnings": r["warnings"],
            "method": views.method(store, r),
            "groups": data["groups"],
            "records_total": len(data["rows"]),
            "records": [record(x) for x in data["rows"][:50]],
            "sources": [
                {k: s[k] for k in ("number", "url", "title", "published", "trust", "trust_reason", "kind", "bias", "partial", "flags", "copy_of", "facts")}
                for s in sources if s["number"]
            ],
        }  # fmt: skip

    @api.get("/researches/{research_id}/sources")
    async def research_sources(research_id: str, who: Who) -> list[dict[str, Any]]:
        store.research(research_id, reader(who))
        return views.sources(store, research_id)

    @api.get("/researches/{research_id}/records", response_model=None)
    async def research_records(
        research_id: str,
        who: Who,
        format: Literal["json", "csv", "page"] = "json",
        limit: Annotated[int, Query(ge=1, le=200)] = 50,
        offset: Annotated[int, Query(ge=0)] = 0,
        group: int | None = None,
    ) -> dict[str, Any] | Response:
        """page: for the agents, a part at a time (limit, offset, group)."""
        r = store.research(research_id, reader(who))
        data = views.records(store, r)
        if format == "page":
            rows = [x for x in data["rows"] if group is None or x["group_id"] == group]
            part = rows[offset : offset + limit]
            return {"total": len(rows), "offset": offset, "records": [record(x) for x in part]}
        if format == "json":
            return data
        spec = Profile.model_validate(r["profile"]).records
        if spec is None:
            raise ScoutError("no_records", status=404)
        name = f"scout-{slug((r['plan'] or {}).get('title') or r['id'])}.csv"
        return Response(
            export.to_csv(data["rows"], spec, r["params"]["language"]),
            media_type="text/csv; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{name}"'},
        )

    @api.post("/researches/{research_id}/answer")
    async def answer(research_id: str, body: AnswerIn, who: Who, runner: Queue) -> dict[str, bool]:
        may_act(research_id, who)
        runner.answer(research_id, body.answer.strip())
        return {"ok": True}

    @api.post("/researches/{research_id}/finish")
    async def finish(research_id: str, who: Who, runner: Queue) -> dict[str, bool]:
        may_act(research_id, who)
        runner.finish(research_id)
        return {"ok": True}

    @api.post("/researches/{research_id}/cancel")
    async def cancel(research_id: str, who: Who, runner: Queue) -> dict[str, bool]:
        may_act(research_id, who)
        await runner.cancel(research_id)
        return {"ok": True}

    @api.post("/researches/{research_id}/resume")
    async def resume(research_id: str, body: ResumeIn, who: Who, runner: Queue) -> dict[str, bool]:
        may_act(research_id, who)
        runner.resume(
            research_id, body.max_cost_eur, "max_cost_eur" in body.model_fields_set,
            who.access == "ui",
        )  # fmt: skip
        return {"ok": True}

    @api.post("/researches/{research_id}/questions")
    async def ask(research_id: str, body: QuestionIn, who: Who, runner: Queue) -> dict[str, Any]:
        store.research(research_id, reader(who))
        return await runner.follow_up(research_id, body.question.strip(), who.name, body.wait)

    @api.delete("/researches/{research_id}")
    async def delete_research(research_id: str) -> dict[str, bool]:
        if store.research(research_id)["status"] in ("queued", "running"):
            raise ScoutError("still_running", status=409)
        store.run("DELETE FROM researches WHERE id = ?", research_id)
        return {"ok": True}

    @api.post("/search")
    async def quick_search(body: SearchIn, who: Who, s: Srv) -> dict[str, Any]:
        """Raw results of the engines, without any model: seconds, not minutes."""
        known = body.engines or (
            store.profile(body.profile)["profile"]["engines"] if body.profile else WEB
        )
        if unknown := [e for e in known if e not in ENGINES]:
            raise ScoutError("unknown_engine", unknown[0], 422)
        engines = [e for e in known if store.ready(ENGINES[e].connector)]
        if not engines:
            raise ScoutError("no_engine", ", ".join(known), 409)
        project = store.value("SELECT project FROM tokens WHERE name = ?", who.name) or ""
        budget = Budget(s.shared_limits(who.name, project))
        query = SearchQuery(
            body.query, body.site, body.language, body.country, body.max_age_days, body.limit
        )
        if known is WEB:
            engines = engines[:1]  # one general engine is enough, the free one first
        done = await asyncio.gather(
            *(s.search(e, query, budget, caller=who.name) for e in engines), return_exceptions=True
        )
        results: dict[str, dict[str, Any]] = {}
        errors = {}
        for engine, found in zip(engines, done, strict=True):
            if isinstance(found, EngineError):
                errors[engine] = str(found)
            elif isinstance(found, BaseException):
                raise found
            else:
                for h in found:
                    entry = {
                        "engine": engine, "url": h.url, "title": h.title, "snippet": h.snippet,
                        "content": (h.content or "")[:3000] or None, "published": h.published,
                    }  # fmt: skip
                    results.setdefault(page_key(h.url), entry)
        return {"results": list(results.values()), "errors": errors}

    @api.post("/read")
    async def read_page(body: ReadIn, s: Srv) -> dict[str, Any]:
        """Readable text of one public page."""
        if not is_web(body.url):
            raise ScoutError("read_address", status=422)
        try:
            page = await s.read(body.url, 0 if body.fresh else None)
        except ReadError as e:
            raise ScoutError(f"read_{e.reason}", status=422) from None
        return {
            "url": body.url, "title": page.title, "published": page.published, "via": page.via,
            "text": page.text[body.offset : body.offset + body.max_chars],
            "total_chars": len(page.text), "cut": len(page.text) > body.offset + body.max_chars,
        }  # fmt: skip

    # ---- profiles ----

    @api.get("/profiles")
    async def profiles(who: Who) -> list[dict[str, Any]]:
        rows = store.profiles(enabled_only=who.access != "ui")
        counts = {
            r["profile_id"]: r["n"]
            for r in store.all("SELECT profile_id, count(*) AS n FROM researches GROUP BY 1")
        }
        for r in rows:
            engines = r["profile"]["engines"]
            r["ready_engines"] = [
                e for e in engines if e in ENGINES and store.ready(ENGINES[e].connector)
            ]
            r["researches"] = counts.get(r["id"], 0)
        return rows

    @api.get("/profiles/{profile_id}")
    async def profile(profile_id: str) -> dict[str, Any]:
        return store.profile(profile_id)

    def check_profile(p: Profile) -> None:
        if unknown := [e for e in p.engines if e not in ENGINES]:
            raise ScoutError("unknown_engine", unknown[0], 422)
        for kind, choice in p.models.items():
            check_model(kind, choice.model_dump())

    @api.post("/profiles", status_code=201)
    async def create_profile(body: ProfileIn) -> dict[str, Any]:
        check_profile(body.profile)
        taken = {p["id"] for p in store.profiles()}
        base = slug(body.profile.name)
        profile_id = next(
            x for x in [base, *(f"{base}_{i}" for i in range(2, 1000))] if x not in taken
        )
        store.save_profile(profile_id, body.enabled, body.profile)
        return store.profile(profile_id)

    @api.put("/profiles/{profile_id}")
    async def save_profile(profile_id: str, body: ProfileIn) -> dict[str, Any]:
        store.profile(profile_id)
        check_profile(body.profile)
        same = builtins(store.language()).get(profile_id) == body.profile
        store.save_profile(profile_id, body.enabled, None if same else body.profile)
        return store.profile(profile_id)

    @api.put("/profiles/{profile_id}/enabled")
    async def enable_profile(profile_id: str, body: EnabledIn) -> dict[str, bool]:
        p = store.profile(profile_id)
        custom = Profile.model_validate(p["profile"]) if p["modified"] or not p["builtin"] else None
        store.save_profile(profile_id, body.enabled, custom)
        return {"ok": True}

    @api.delete("/profiles/{profile_id}")
    async def delete_profile(profile_id: str) -> dict[str, bool]:
        """A built-in profile goes back to its original text; another one is deleted."""
        store.profile(profile_id)
        store.run("DELETE FROM profiles WHERE id = ?", profile_id)
        return {"ok": True}

    # ---- watches ----

    def the_watch(watch_id: int) -> dict[str, Any]:
        row = store.one("SELECT * FROM watches WHERE id = ?", watch_id)
        if row is None:
            raise ScoutError("unknown_watch", status=404)
        return row

    def check_request(body: ResearchIn, enabled: bool = True) -> str:
        if body.profile and enabled:  # a watch whose profile is gone can still be paused
            store.profile(body.profile)
        # Nobody is there to answer.
        return json.dumps({**request_of(body), "can_ask": False}, ensure_ascii=False)

    @api.get("/watches")
    async def watches(who: Who) -> list[dict[str, Any]]:
        rows = store.all("SELECT * FROM watches ORDER BY name")
        if reader(who) is not None:  # R-53: they are all started by the person
            rows = [w for w in rows if not json.loads(w["request"]).get("confidential")]
        return [views.watch(store, w, reader(who)) for w in rows]

    @api.post("/watches", status_code=201)
    async def create_watch(body: WatchIn) -> dict[str, Any]:
        at = now()
        cur = store.run(
            "INSERT INTO watches (name, request, every, hour, day, enabled, created_at, next_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            body.name.strip(), check_request(body.request), body.every, body.hour,
            body.chosen_day(), int(body.enabled), at,
            next_run(body.every, body.hour, at, body.chosen_day()),
        )  # fmt: skip
        return views.watch(store, the_watch(cur.lastrowid or 0))

    @api.put("/watches/{watch_id}")
    async def save_watch(watch_id: int, body: WatchIn) -> dict[str, Any]:
        the_watch(watch_id)
        store.run(
            "UPDATE watches SET name = ?, request = ?, every = ?, hour = ?, day = ?, enabled = ?,"
            " next_at = ?, error = NULL, tries = 0, retry_at = NULL WHERE id = ?",
            body.name.strip(), check_request(body.request, body.enabled), body.every, body.hour,
            body.chosen_day(), int(body.enabled),
            next_run(body.every, body.hour, now(), body.chosen_day()), watch_id,
        )  # fmt: skip
        return views.watch(store, the_watch(watch_id))

    @api.post("/watches/{watch_id}/run")
    async def run_watch(watch_id: int, runner: Queue) -> dict[str, str]:
        w = the_watch(watch_id)
        store.run("UPDATE watches SET tries = 0, retry_at = NULL WHERE id = ?", watch_id)
        research_id = runner.run_watch(w)
        if research_id is None:
            raise ScoutError("already_running", status=409)
        return {"id": research_id}

    @api.delete("/watches/{watch_id}")
    async def delete_watch(watch_id: int) -> dict[str, bool]:
        """Its past researches are kept."""
        the_watch(watch_id)
        store.run("UPDATE researches SET watch_id = NULL WHERE watch_id = ?", watch_id)
        store.run("DELETE FROM watches WHERE id = ?", watch_id)
        return {"ok": True}

    # ---- administration ----

    @api.get("/info")
    async def info(s: Srv) -> dict[str, Any]:
        try:
            s.ready_for()
            ready = True
        except ScoutError:
            ready = False
        return {
            "version": __version__,
            "commit": settings.commit,
            "running": store.value("SELECT count(*) FROM researches WHERE status = 'running'"),
            "queued": store.value("SELECT count(*) FROM researches WHERE status = 'queued'"),
            "models_ready": ready,
            "engines_ready": sum(store.ready(e.connector) for e in ENGINES.values()),
            "web_ready": any(store.ready(c) for c in WEB),
            "keys_encrypted": store.vault.encrypted,
        }

    @api.get("/changelog")
    async def changelog() -> dict[str, str]:
        path = settings.changelog
        return {"text": path.read_text(encoding="utf-8") if path.exists() else ""}

    @api.get("/dashboard")
    async def dashboard() -> dict[str, Any]:
        start = month_start()
        s = store.settings()
        active = store.all(
            "SELECT id FROM researches WHERE status IN ('queued', 'running', 'needs_input')"
            " ORDER BY created_at"
        )
        recent = store.all(
            "SELECT id FROM researches WHERE status NOT IN ('queued', 'running', 'needs_input')"
            " ORDER BY created_at DESC LIMIT 8"
        )
        return {
            "month_eur": store.month_spent(),
            "month_cap_eur": s["month_cap_eur"],
            "month_researches": store.value(
                "SELECT count(*) FROM researches WHERE created_at >= ?", start
            ),
            "month_failed": store.value(
                "SELECT count(*) FROM researches WHERE created_at >= ? AND status = 'failed'", start
            ),
            "month_pages": store.value(
                """SELECT count(*) FROM sources s JOIN researches r ON r.id = s.research_id
                   WHERE r.created_at >= ? AND s.status = 'used'""",
                start,
            ),
            "watches_failed": store.all(
                "SELECT id, name, error, retry_at IS NOT NULL AS retried FROM watches"
                " WHERE enabled AND error IS NOT NULL ORDER BY name"
            ),
            "active": [views.detail(store, store.research(r["id"])) for r in active],
            "recent": [views.summary(store, store.research(r["id"])) for r in recent],
        }

    @api.get("/spending")
    async def spending(
        month: Annotated[str, Query(pattern=r"^\d{4}-(0[1-9]|1[0-2])$")] = "",
    ) -> dict[str, Any]:
        first = datetime.strptime(month or today().strftime("%Y-%m"), "%Y-%m").date()
        after = first.replace(year=first.year + first.month // 12, month=first.month % 12 + 1)
        span = [datetime.combine(d, time(), PARIS).timestamp() for d in (first, after)]

        def by(column: str) -> list[dict[str, Any]]:
            return store.all(
                f"""SELECT {column} AS name, sum(cost_eur) AS eur, {SUM_USD} AS usd, count(*) AS calls,
                    sum(input_tokens + output_tokens) AS tokens, sum(error IS NOT NULL) AS errors,
                    count(DISTINCT research_id) AS researches
                    FROM calls WHERE at >= ? AND at < ? GROUP BY 1 ORDER BY eur DESC, calls DESC""",  # noqa: S608
                *span,
            )

        def by_type() -> list[dict[str, Any]]:
            """What each type of call costs, how long it takes and how often it fails."""
            cases = " ".join(f"WHEN '{step}' THEN '{kind}'" for step, kind in TYPE_OF.items())
            return store.all(
                f"""SELECT CASE step {cases} END AS name, sum(cost_eur) AS eur, {SUM_USD} AS usd,
                    count(*) AS calls,
                    sum(input_tokens + output_tokens) AS tokens, sum(error IS NOT NULL) AS errors,
                    coalesce(avg(CASE WHEN error IS NULL THEN ms END), 0) AS avg_ms,
                    count(DISTINCT research_id) AS researches
                    FROM calls WHERE kind = 'llm' AND at >= ? AND at < ?
                    GROUP BY 1 HAVING name IS NOT NULL ORDER BY eur DESC, calls DESC""",  # noqa: S608
                *span,
            )

        days: dict[str, float] = {}
        for c in store.all("SELECT at, cost_eur FROM calls WHERE at >= ? AND at < ?", *span):
            day = today(c["at"]).isoformat()
            days[day] = days.get(day, 0) + c["cost_eur"]
        return {
            "month": first.strftime("%Y-%m"),
            "total_eur": sum(days.values()),
            # Null when the month has calls made before the dollars were kept.
            "total_usd": store.value(
                f"SELECT {SUM_USD} FROM calls WHERE at >= ? AND at < ?",  # noqa: S608
                *span,
            ),
            # Calls whose provider gave no figure, or that never answered.
            "estimated_eur": store.value(
                "SELECT coalesce(sum(cost_eur), 0) FROM calls WHERE estimated AND at >= ? AND at < ?",
                *span,
            ),
            "month_cap_eur": store.settings()["month_cap_eur"],
            "days": [{"day": d, "eur": e} for d, e in sorted(days.items())],
            "by_service": by("CASE kind WHEN 'llm' THEN model ELSE service END"),
            "by_type": by_type(),
            "by_profile": by("profile_id"),
            "by_caller": by("caller"),
            "by_project": by("project"),
            "project_caps": {
                p["name"]: p["month_cap_eur"] for p in store.all("SELECT * FROM projects")
            },
        }

    @api.get("/settings")
    async def get_settings(s: Srv) -> dict[str, Any]:
        error = s.notifier.error
        return {
            **store.settings(),
            "language": store.language(),
            "webhook_error": error,
            **s.rates.state(),
            "same_checker": same_checker(s),
        }

    def same_checker(s: Services) -> bool:
        """The report is checked by the model that wrote it: it would miss its own mistakes."""
        try:
            a, b = (s.models(kind)[0] for kind in ("writing", "checking"))
        except ScoutError:
            return False
        return (a.provider, a.model) == (b.provider, b.model)

    @api.post("/settings/rate/update")
    async def update_rate(s: Srv) -> dict[str, Any]:
        await s.rates.update()
        return await get_settings(s)

    @api.post("/settings/webhook/test")
    async def test_webhook(s: Srv) -> dict[str, bool]:
        if not store.settings()["webhook_url"]:
            raise ScoutError("webhook_missing", status=409)
        await s.notifier.test()
        return {"ok": True}

    def check_model(place: str, choice: dict[str, Any] | None) -> None:
        """Without a price, no cap could be kept."""
        if choice is None or store.provider(choice["provider_id"])["free"]:
            return
        if None in (choice["input_usd"], choice["output_usd"]):
            raise ScoutError("price_needed", place, 422)

    @api.put("/settings")
    async def put_settings(body: SettingsIn, runner: Queue, s: Srv) -> dict[str, Any]:
        values = body.model_dump(include=body.model_fields_set)
        for role in ("fast_model", "smart_model"):
            check_model(role, values.get(role))
        for kind, own in values.get("call_models", {}).items():
            check_model(kind, own["model"])
            check_model(kind, own["backup"])
        if "call_models" in values:
            values["call_models"] = store.settings()["call_models"] | values["call_models"]
        store.save_settings(values)
        s.down.clear()  # what was changed may have repaired it
        runner.wake()
        return await get_settings(s)

    @api.put("/settings/language")
    async def put_language(body: LanguageIn) -> dict[str, bool]:
        store.run("UPDATE app SET language = ?", body.language)
        return {"ok": True}

    @api.get("/connectors")
    async def connectors() -> list[dict[str, Any]]:
        return store.connectors()

    def known_connector(connector_id: str) -> None:
        if connector_id not in CONNECTORS:
            raise ScoutError("unknown_connector", status=404)

    @api.put("/connectors/{connector_id}")
    async def put_connector(connector_id: str, body: ConnectorIn) -> dict[str, bool]:
        known_connector(connector_id)
        url = body.config.get("url")
        if url and not is_web(url):
            raise ScoutError("bad_url", status=422)
        store.save_connector(connector_id, body.enabled, body.config, body.cost_usd)
        return {"ok": True}

    async def read_example(s: Services, connector_id: str) -> None:
        """R-27: a page that everybody knows, to tell the service from what else could answer."""
        url = "https://example.com/"
        try:
            if connector_id == "wayback":
                page = await s.reader._archive(url)
            else:
                service = s.service(connector_id)
                page = await s.reader.browserless(service, url) if service else None
        except ReadError as e:
            if e.reason in ("empty", "format"):
                raise EngineError("engine_unexpected") from None
            raise EngineError("engine_error", e.reason) from None
        if page is None or "Example" not in page.title + page.text:
            raise EngineError("engine_unexpected")

    @api.post("/connectors/{connector_id}/test")
    async def test_connector(connector_id: str, s: Srv) -> dict[str, Any]:
        """One real, small call with the saved settings."""
        known_connector(connector_id)
        if not store.ready(connector_id):
            raise ScoutError("engine_off", status=409)
        if connector_id in ("browserless", "wayback"):
            try:
                await read_example(s, connector_id)
            except EngineError as e:
                store.checked(connector_id, e.code)
                raise
            store.checked(connector_id, None)
            return {"results": 1}
        engine = next(e for e in ENGINES.values() if e.connector == connector_id)
        words = {"best": "coffee", "papers": "sleep memory"}
        text = words["papers" if "papers" in type(engine).__module__ else "best"]
        budget = Budget(s.shared_limits(UI))
        hits = await s.search(engine.id, SearchQuery(text, limit=3), budget)
        return {"results": len(hits)}

    @api.get("/providers")
    async def providers() -> list[dict[str, Any]]:
        return store.providers()

    def save_provider(body: ProviderIn, provider_id: int | None) -> None:
        values: dict[str, Any] = body.model_dump(exclude={"api_key"})
        values |= {"free": int(body.free), "trusted": int(body.trusted)}
        if body.api_key is not None:
            values["api_key"] = store.vault.seal(body.api_key.strip())
        try:
            if provider_id is None:
                names, marks = ", ".join(values), ", ".join("?" * len(values))
                store.run(f"INSERT INTO providers ({names}) VALUES ({marks})", *values.values())  # noqa: S608
            else:
                sets = ", ".join(f"{k} = ?" for k in values)
                store.run(
                    f"UPDATE providers SET {sets} WHERE id = ?",  # noqa: S608
                    *values.values(),
                    provider_id,
                )
        except sqlite3.IntegrityError:
            raise ScoutError("name_taken", status=409) from None

    @api.post("/providers", status_code=201)
    async def create_provider(body: ProviderIn) -> dict[str, bool]:
        save_provider(body, None)
        return {"ok": True}

    @api.put("/providers/{provider_id}")
    async def put_provider(provider_id: int, body: ProviderIn, s: Srv) -> dict[str, bool]:
        store.provider(provider_id)
        for place, choice in store.model_choices():
            unknown = None in (choice["input_usd"], choice["output_usd"])
            if not body.free and choice["provider_id"] == provider_id and unknown:
                raise ScoutError("price_needed", place, 422)
        save_provider(body, provider_id)
        s.down.clear()
        return {"ok": True}

    @api.delete("/providers/{provider_id}")
    async def delete_provider(provider_id: int) -> dict[str, bool]:
        store.provider(provider_id)
        used = [place for place, c in store.model_choices() if c["provider_id"] == provider_id]
        if used:
            raise ScoutError("provider_used", ", ".join(dict.fromkeys(used)), 409)
        store.run("DELETE FROM providers WHERE id = ?", provider_id)
        return {"ok": True}

    @api.get("/providers/{provider_id}/models")
    async def provider_models(provider_id: int, s: Srv) -> list[dict[str, Any]]:
        p = store.provider(provider_id)
        return await s.llm.models(p["base_url"], p["api_key"])

    @api.post("/models/test")
    async def test_model(body: ModelChoice, s: Srv) -> dict[str, Any]:
        """One real, tiny call that needs a structured answer."""
        model = s.build_model(body.model_dump())
        seen: dict[str, Any] = {}

        def record(usage: Any) -> None:
            seen.update(ms=usage.ms, cost_eur=usage.cost_usd * model.rate)
            store.record_call(
                caller=UI, kind="llm", service=model.provider, model=model.model, step="test",
                input_tokens=usage.input_tokens, output_tokens=usage.output_tokens,
                cost_usd=usage.cost_usd, usd_eur=model.rate, ms=usage.ms, error=usage.error,
                estimated=int(usage.estimated),
            )  # fmt: skip

        budget = Budget(s.shared_limits(UI))
        answer = await s.llm.ask(
            model, "You answer in JSON.", "What is the capital of France?", obj(capital=STR), 2000,
            record, budget.hold,
        )  # fmt: skip
        if "paris" not in answer["capital"].lower():
            raise LLMError("llm_bad_answer", answer["capital"][:100])
        return seen

    @api.get("/tokens")
    async def tokens() -> list[dict[str, Any]]:
        return store.tokens()

    def end_of(expires_on: str | None) -> float | None:
        if not expires_on:
            return None
        try:
            day = datetime.strptime(expires_on, "%Y-%m-%d").date()
        except ValueError:
            raise ScoutError("invalid", "expires_on", 422) from None
        if day < today():
            raise ScoutError("date_past", status=422)
        return datetime.combine(day, time(23, 59, 59), PARIS).timestamp()

    @api.post("/tokens", status_code=201)
    async def create_token(body: TokenIn) -> dict[str, Any]:
        """The token is shown once: only its hash is kept."""
        end = end_of(body.expires_on)
        project = store.project_name(body.project)
        token_id, token = store.create_token(
            body.name, body.access, end, body.month_cap_eur, project
        )
        return {"id": token_id, "token": token}

    @api.put("/tokens/{token_id}")
    async def change_token(token_id: int, body: TokenRights) -> dict[str, bool]:
        """Rights, end and cap; the agent keeps the same token."""
        cur = store.run(
            "UPDATE tokens SET access = ?, expires_at = ?, month_cap_eur = ?, project = ?"
            " WHERE id = ?",
            body.access, end_of(body.expires_on), body.month_cap_eur,
            store.project_name(body.project), token_id,
        )  # fmt: skip
        if cur.rowcount == 0:
            raise ScoutError("unknown_token", status=404)
        return {"ok": True}

    @api.post("/tokens/{token_id}/renew")
    async def renew_token(token_id: int) -> dict[str, Any]:
        """A new token for the same agent, a revoked one included: name and history stay."""
        return {"id": token_id, "token": store.renew_token(token_id)}

    @api.delete("/tokens/{token_id}")
    async def revoke_token(token_id: int, runner: Queue) -> dict[str, int]:
        """R-51: revoked at once, its researches stopped; the line stays for the history."""
        cur = store.run(
            "UPDATE tokens SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL", now(), token_id
        )
        if cur.rowcount == 0:
            raise ScoutError("unknown_token", status=404)
        name = store.value("SELECT name FROM tokens WHERE id = ?", token_id)
        return {"stopped": await runner.cancel_all(name)}

    @api.post("/password")
    async def change_password(body: PasswordIn, who: Who) -> dict[str, bool]:
        async with door:
            throttled()
            stored = auth.password_hash(conn)
            if stored is None or not await asyncio.to_thread(
                auth.verify_password, body.current, stored
            ):
                throttle.failed()
                raise HTTPException(403, "bad_password")
        try:
            auth.check_password_rules(body.new)
        except ValueError as e:
            raise HTTPException(422, str(e)) from None
        hashed = await asyncio.to_thread(auth.hash_password, body.new)
        with transaction(conn):
            conn.execute("UPDATE app SET password_hash = ?", (hashed,))
            auth.close_other_sessions(conn, who.session)
        throttle.succeeded()
        log.info("Password changed, other sessions closed")
        return {"ok": True}

    app.include_router(api)
    app.state.api = api

    @app.api_route("/api/{rest:path}", methods=["GET", "POST", "PUT", "PATCH", "DELETE"])
    async def api_not_found(rest: str) -> None:
        raise HTTPException(404, "not_found")

    # ---- the interface (single page app) ----
    ui = settings.web_dir
    if ui.is_dir():
        index = ui / "index.html"
        app.mount("/assets", StaticFiles(directory=ui / "assets"), name="assets")

        @app.get("/{path:path}", include_in_schema=False)
        async def spa(path: str) -> FileResponse:
            file = (ui / path).resolve()
            if path and file.is_file() and file.is_relative_to(ui.resolve()):
                return FileResponse(file)
            return FileResponse(index, headers={"Cache-Control": "no-cache"})

    return app
