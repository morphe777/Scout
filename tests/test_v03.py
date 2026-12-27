"""Version 0.3: a model for each type of call, a backup, confidential researches, the period."""

import sqlite3
from pathlib import Path
from typing import Any

import pytest

from bench import by_type
from conftest import Harness
from fake import LLM2
from scout.db import MIGRATIONS, migrate
from scout.domain.calls import BASE, TYPE_OF
from scout.domain.errors import EngineError
from scout.engines.base import Query
from scout.pipeline import MAX_TOKENS, Pipeline
from scout.services import BACKUP_S
from test_guarantees import post

PRICE = {"input_usd": 1.0, "output_usd": 1.0}
MAIN, SPARE = "llm.example.test", "backup.example.test"


def choice(model: str, provider: int = 1) -> dict[str, Any]:
    return {"provider_id": provider, "model": model, **PRICE}


async def second_provider(h: Harness, trusted: bool = False) -> None:
    body = {"name": "Spare", "base_url": LLM2, "api_key": "k", "trusted": trusted}
    assert (await post(h.http, "/providers", **body)).status_code == 201


async def set_models(h: Harness, **types: Any) -> None:
    r = await h.http.put("/api/settings", json={"call_models": types})
    assert r.status_code == 200, r.text


def models_of(h: Harness, research_id: str) -> dict[str, set[str]]:
    rows = h.store.all(
        "SELECT step, model FROM calls WHERE research_id = ? AND kind = 'llm' AND error IS NULL",
        research_id,
    )
    out: dict[str, set[str]] = {}
    for r in rows:
        out.setdefault(r["step"], set()).add(r["model"])
    return out


# ---- a model for each type ----


def test_r80_every_step_has_a_type() -> None:
    assert set(TYPE_OF) == set(MAX_TOKENS) and set(TYPE_OF.values()) == set(BASE)


async def test_r80_nothing_set_nothing_changes(h: Harness) -> None:
    r = await h.research(profile=None)
    used = models_of(h, r["id"])
    assert used["plan"] == used["gaps"] == used["report"] == {"smart-1"}
    assert used["route"] == used["read"] == used["verify"] == {"fast-1"}


async def test_r80_a_type_takes_its_own_model(h: Harness) -> None:
    await set_models(h, reading={"model": choice("reader")}, writing={"model": choice("writer")})
    await set_models(h, checking={"model": choice("checker")})  # the others stay
    r = await h.research(profile=None)
    used = models_of(h, r["id"])
    assert used["read"] == {"reader"} and used["report"] == {"writer"}
    assert used["verify"] == {"checker"}
    assert used["plan"] == {"smart-1"} and used["route"] == {"fast-1"}
    await set_models(h, reading={"model": None})
    r = await h.research()
    assert models_of(h, r["id"])["read"] == {"fast-1"}


async def test_r80_all_the_types_set_need_no_general_model(h: Harness) -> None:
    await h.http.put("/api/settings", json={"fast_model": None, "smart_model": None})
    await set_models(h, **{kind: {"model": choice(kind)} for kind in list(BASE)[:-1]})
    assert not (await h.http.get("/api/info")).json()["models_ready"]
    r = await post(h.http, "/researches", query="Widget X200")
    assert (r.status_code, r.json()["detail"]) == (409, "llm_not_set")
    await set_models(h, checking={"model": choice("checking")})
    assert (await h.http.get("/api/info")).json()["models_ready"]
    assert (await h.research())["status"] == "completed"


async def test_r80_a_profile_has_its_exception(h: Harness) -> None:
    p = h.store.profile("best_price")["profile"]
    changed = {**p, "models": {"reading": choice("careful")}}
    assert (
        await h.http.put("/api/profiles/best_price", json={"profile": changed})
    ).status_code == 200
    await set_models(h, reading={"model": choice("reader")})
    assert models_of(h, (await h.research())["id"])["read"] == {"careful"}
    assert models_of(h, (await h.research(profile="market"))["id"])["read"] == {"reader"}


async def test_r02_no_model_without_a_price(h: Harness) -> None:
    free = {"provider_id": 1, "model": "x"}
    for own in ({"model": free}, {"backup": free}):
        r = await h.http.put("/api/settings", json={"call_models": {"reading": own}})
        assert r.json()["detail"] == "price_needed"
    p = h.store.profile("best_price")["profile"]
    r = await h.http.put(
        "/api/profiles/best_price", json={"profile": {**p, "models": {"reading": free}}}
    )
    assert r.json()["detail"] == "price_needed"
    r = await h.http.put("/api/settings", json={"call_models": {"dreaming": {}}})
    assert r.status_code == 422


async def test_a_provider_in_use_is_never_deleted(h: Harness) -> None:
    await second_provider(h)
    await set_models(h, reading={"backup": choice("spare", 2)})
    assert (await h.http.delete("/api/providers/2")).json()["detail"] == "provider_used"
    await set_models(h, reading={})
    p = h.store.profile("best_price")["profile"]
    changed = {**p, "models": {"writing": choice("w", 2)}}
    await h.http.put("/api/profiles/best_price", json={"profile": changed})
    assert (await h.http.delete("/api/providers/2")).json()["detail"] == "provider_used"
    await h.http.delete("/api/profiles/best_price")
    assert (await h.http.delete("/api/providers/2")).status_code == 200


async def test_the_checker_should_not_be_the_writer(h: Harness) -> None:
    assert not (await h.http.get("/api/settings")).json()["same_checker"]
    await set_models(h, checking={"model": choice("smart-1")})
    assert (await h.http.get("/api/settings")).json()["same_checker"]


# ---- backup ----


async def test_r81_the_backup_takes_over(h: Harness) -> None:
    await second_provider(h)
    await set_models(h, **{kind: {"backup": choice("spare", 2)} for kind in BASE})
    h.world.dead_llm = {MAIN}
    r = await h.research()
    assert r["status"] == "completed"
    assert all(used == {"spare"} for used in models_of(h, r["id"]).values())
    # The first one is left alone for a while: not one failure for each call.
    failed = h.store.value("SELECT count(*) FROM calls WHERE error IS NOT NULL")
    assert failed <= 2 * (2 + 4)  # two models, two tries, up to four pages read at the same time
    told = h.store.all("SELECT data FROM events WHERE code = 'backup_used'")
    assert told and all('"backup": "spare"' in e["data"] for e in told)
    assert len({e["data"] for e in told}) == len(told)


async def test_r81_the_first_model_comes_back(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    await second_provider(h)
    await set_models(h, reading={"backup": choice("spare", 2)})
    s = h.services
    s.down[("Fake", "fast-1")] = 1000.0 + BACKUP_S
    monkeypatch.setattr("scout.services.now", lambda: 1001.0)
    assert [m.model for m in s.models("reading")] == ["spare", "fast-1"]
    monkeypatch.setattr("scout.services.now", lambda: 1001.0 + BACKUP_S)
    assert [m.model for m in s.models("reading")] == ["fast-1", "spare"]
    s.down[("Fake", "fast-1")] = 9e9
    await h.http.put("/api/settings", json={"usd_eur": 1.0})  # repaired by hand
    assert s.models("reading")[0].model == "fast-1"


async def test_r81_a_refused_content_is_not_a_breakdown(h: Harness) -> None:
    await second_provider(h)
    await set_models(h, **{kind: {"backup": choice("spare", 2)} for kind in BASE})
    h.world.llm_broken = {"plan"}
    r = await h.research()
    assert r["error"] == "llm_bad_answer"
    assert SPARE not in {host for host, _ in h.world.served}


async def test_r81_no_backup_no_change(h: Harness) -> None:
    h.world.dead_llm = {MAIN}
    r = await h.research()
    assert r["error"] == "llm_unreachable"
    assert h.store.value("SELECT count(*) FROM calls WHERE kind = 'llm'") == 4


async def test_r02_the_backup_stays_under_the_cap(h: Harness) -> None:
    await second_provider(h)
    dear = {**choice("spare", 2), "input_usd": 900.0, "output_usd": 900.0}
    await set_models(h, reflection={"backup": dear})
    h.world.dead_llm = {MAIN}
    r = await h.research()
    assert r["error"] == "budget_research" and h.store.spent(r["id"]) == 0


async def test_the_same_model_is_not_its_own_backup(h: Harness) -> None:
    await second_provider(h)
    p = h.store.profile("best_price")["profile"]
    changed = {**p, "models": {"reading": choice("a")}}
    await h.http.put("/api/profiles/best_price", json={"profile": changed})
    await set_models(h, reading={"model": choice("b", 2), "backup": choice("a")})
    assert [m.model for m in h.services.models("reading", "best_price")] == ["a", "b"]


# ---- confidential ----


async def test_r82_refused_without_a_trusted_provider(h: Harness) -> None:
    body = {"query": "Widget X200", "profile": "best_price", "confidential": True}
    r = await post(h.http, "/researches", **body)
    assert (r.status_code, r.json()["detail"], r.json()["info"]) == (
        409, "not_confidential", "reflection",
    )  # fmt: skip
    assert h.world.served == []


async def test_r82_only_trusted_providers_at_every_step(h: Harness) -> None:
    await second_provider(h, trusted=True)
    p = h.store.profile("best_price")["profile"]
    changed = {**p, "models": {"reading": choice("untrusted")}}
    await h.http.put("/api/profiles/best_price", json={"profile": changed})
    await set_models(h, **{kind: {"backup": choice("spare", 2)} for kind in BASE})
    r = await h.research(confidential=True)
    assert r["status"] == "completed"
    await post(h.http, f"/researches/{r['id']}/questions", question="When is it delivered?")
    assert {host for host, _ in h.world.served} == {SPARE}
    d = (await h.http.get(f"/api/researches/{r['id']}")).json()
    assert d["confidential"] and "follow" in models_of(h, r["id"])
    r = await h.research()
    assert {host for host, _ in h.world.served} == {SPARE, MAIN}


async def test_r82_no_way_out_when_the_trusted_one_is_down(h: Harness) -> None:
    await second_provider(h, trusted=True)
    await set_models(h, **{kind: {"backup": choice("spare", 2)} for kind in BASE})
    h.world.dead_llm = {SPARE}
    r = await h.research(confidential=True)
    assert r["error"] == "llm_unreachable" and h.world.served == []


async def test_r82_scout_chooses_the_profile_with_a_trusted_model(h: Harness) -> None:
    await second_provider(h, trusted=True)
    await set_models(h, **{kind: {"model": choice("spare", 2)} for kind in BASE})
    r = await h.research(profile=None, confidential=True)
    assert r["profile_id"] == "best_price" and {x for x, _ in h.world.served} == {SPARE}


async def test_r82_trust_withdrawn_holds_at_once(h: Harness) -> None:
    await second_provider(h, trusted=True)
    await set_models(h, **{kind: {"model": choice("spare", 2)} for kind in BASE})
    body = {"name": "Spare", "base_url": LLM2, "trusted": False}

    async def withdraw(step: str) -> None:
        if step == "plan":
            assert (await h.http.put("/api/providers/2", json=body)).status_code == 200

    h.world.on_llm = withdraw
    r = await h.research(confidential=True)
    assert r["error"] == "not_confidential"
    assert {step for kind, step in h.world.calls if kind == "llm"} <= {"look", "plan"}


async def test_r82_a_watch_stays_confidential(h: Harness) -> None:
    request = {"query": "Widget X200", "profile": "best_price", "confidential": True}
    body = {"name": "W", "request": request, "every": "week", "hour": 7}
    watch = (await post(h.http, "/watches", **body)).json()
    r = await post(h.http, f"/watches/{watch['id']}/run")
    assert r.json()["detail"] == "not_confidential" and h.world.served == []


# ---- figures ----


async def test_figures_by_type_of_call(h: Harness) -> None:
    r = await h.research(profile=None)
    types = {x["name"]: x for x in (await h.http.get("/api/spending")).json()["by_type"]}
    assert set(types) == {"reflection", "sorting", "reading", "writing", "checking"}
    total = h.store.value("SELECT sum(cost_eur) FROM calls WHERE kind = 'llm'")
    assert sum(x["eur"] for x in types.values()) == pytest.approx(total)
    assert all(x["avg_ms"] >= 0 and x["errors"] == 0 for x in types.values())
    await post(h.http, "/models/test", **choice("fast-1"))  # belongs to no type
    after = (await h.http.get("/api/spending")).json()["by_type"]
    assert {x["name"]: x["calls"] for x in after} == {k: x["calls"] for k, x in types.items()}
    costs = (await h.http.get(f"/api/researches/{r['id']}")).json()["costs"]
    assert {c["type"] for c in costs if c["kind"] == "search"} == {None}
    bench = by_type(costs)
    assert bench["reading"]["models"] == ["fast-1"]
    assert bench["reading"]["calls"] == types["reading"]["calls"]


# ---- the period ----


def only(h: Harness, site: str | None) -> None:
    plan = h.world._plan
    query = {"engine": "searxng", "text": "widget price", "site": site, "language": "en", "angle": "x"}  # fmt: skip
    h.world._plan = lambda user, schema: {**plan(user, schema), "queries": [query]}  # type: ignore[method-assign]


@pytest.mark.parametrize("site", ["forum.example", None])
async def test_r44b_the_site_matters_more_than_the_period(
    h: Harness, monkeypatch: pytest.MonkeyPatch, site: str | None
) -> None:
    asked: list[Query] = []
    real = h.services.search

    async def search(engine: str, query: Query, *args: Any) -> Any:
        asked.append(query)
        return [] if query.max_age_days else await real(engine, query, *args)

    monkeypatch.setattr(h.services, "search", search)
    only(h, site)
    body = {"query": "Widget X200", "profile": "best_price", "depth": "quick", "max_age_days": 30}
    r = await h.wait((await post(h.http, "/researches", **body)).json()["id"])
    row = h.store.one(
        "SELECT undated, widened, results FROM queries WHERE research_id = ?", r["id"]
    )
    if site:
        assert row == {"undated": 1, "widened": None, "results": 3}
        assert "without the period: 3 results" in Pipeline(h.services, r["id"]).done()[0]
        assert [(q.site, q.max_age_days) for q in asked] == [(site, 30), (site, None)]
    else:  # no site asked for: the period holds
        assert row is not None and row["undated"] == 0
        assert all(q.max_age_days == 30 for q in asked)


async def test_r44b_an_engine_half_silent_hides_nothing(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Seen for real: nothing in the period, and one engine behind SearXNG asks for a CAPTCHA."""
    real = h.services.search

    async def search(engine: str, query: Query, *args: Any) -> Any:
        if query.max_age_days:
            raise EngineError("engine_busy", "no answer from duckduckgo")
        return await real(engine, query, *args)

    monkeypatch.setattr(h.services, "search", search)
    only(h, "forum.example")
    r = await h.research(depth="quick", max_age_days=30)
    row = h.store.one("SELECT status, undated, results FROM queries WHERE research_id = ?", r["id"])
    assert row == {"status": "done", "undated": 1, "results": 3} and r["status"] == "completed"


async def test_r44b_the_period_comes_back_with_the_whole_web(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    asked: list[Query] = []
    real = h.services.search

    async def search(engine: str, query: Query, *args: Any) -> Any:
        asked.append(query)
        return [] if query.site else await real(engine, query, *args)

    monkeypatch.setattr(h.services, "search", search)
    only(h, "none.example")
    await h.research(depth="quick", max_age_days=30)
    assert [(q.site, q.max_age_days) for q in asked] == [
        ("none.example", 30), ("none.example", None), ("", 30),
    ]  # fmt: skip


async def test_r44b_then_the_shorter_query(h: Harness) -> None:
    real = h.world.results
    h.world.results = lambda q: [] if "site:" in q else real(q)  # type: ignore[method-assign]
    only(h, "none.example")
    r = await h.research(depth="quick", max_age_days=30)
    row = h.store.one(
        "SELECT undated, widened, results FROM queries WHERE research_id = ?", r["id"]
    )
    assert row == {"undated": 1, "widened": "widget price", "results": 3}


# ---- an existing database ----


def test_an_older_database_is_brought_up_to_date(tmp_path: Path) -> None:
    path = tmp_path / "scout.db"
    with sqlite3.connect(path) as conn:
        for script in MIGRATIONS[:-1]:
            conn.executescript(script.replace("fold(", "lower("))
        conn.execute(f"PRAGMA user_version = {len(MIGRATIONS) - 1}")
        conn.execute("INSERT INTO providers (name, base_url) VALUES ('P', 'http://p.test')")
    assert not migrate(path)
    with sqlite3.connect(path) as conn:
        assert conn.execute("SELECT trusted FROM providers").fetchone() == (0,)
