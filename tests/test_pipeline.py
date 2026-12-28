"""Whole researches against the fake world."""

import asyncio
import json

import pytest

from conftest import Harness
from scout.runner import Runner


async def test_complete_research(h: Harness) -> None:
    r = await h.research()
    assert (r["status"], r["error"]) == ("completed", None)
    assert r["iteration"] == 2 and r["stage"] == "done"
    d = (await h.http.get(f"/api/researches/{r['id']}/records")).json()
    # R-13: sorted by total price; the offers of the shops and of the shopping engine together.
    totals = [x["data"]["total"] for x in d["rows"]]
    assert totals == sorted(totals) and totals[0] == 479.0 and 489.0 in totals and len(totals) == 5
    assert all(x["unverified"] == [] for x in d["rows"])
    # R-31: found by several queries, read once.
    webs = [x for kind, x in h.world.calls if kind == "web"]
    assert len(webs) == len(set(webs)) == 4
    md = (await h.http.get(f"/api/researches/{r['id']}/report")).text
    assert "# Best offer" in md and "| Widget X200 | Cheap shop | 479 |" in md
    csv = (await h.http.get(f"/api/researches/{r['id']}/records?format=csv")).text
    assert csv.startswith("\ufeffProduit;") and ";479;" in csv
    js = (await h.http.get(f"/api/researches/{r['id']}/report?format=json")).json()
    assert js["records"][0]["data"]["seller"] == "Cheap shop" and js["sources"][0]["number"] == 1


async def test_r21_cost_is_real_and_kept_after_deletion(h: Harness) -> None:
    r = await h.research()
    llm = len([1 for kind, _ in h.world.calls if kind == "llm"])
    spent = h.store.spent(r["id"])
    assert spent == pytest.approx(llm * 1200 / 1e6 + 0.002)
    assert (await h.http.delete(f"/api/researches/{r['id']}")).status_code == 200
    assert h.store.month_spent() == pytest.approx(spent)
    s = (await h.http.get("/api/spending")).json()
    assert s["total_eur"] == pytest.approx(spent) and s["by_caller"][0]["name"] == "admin"


async def test_r21_cost_given_by_the_provider_wins(h: Harness) -> None:
    h.world.usage = {"prompt_tokens": 10, "completion_tokens": 10, "cost": 0.01}  # type: ignore[dict-item]
    r = await h.research(depth="quick")
    llm = len([1 for kind, _ in h.world.calls if kind == "llm"])
    assert h.store.spent(r["id"]) == pytest.approx(llm * 0.01 + 0.002)


async def test_r03_r34_cap_reached_still_gives_a_report(h: Harness) -> None:
    h.world.usage = {"prompt_tokens": 1000, "completion_tokens": 200, "cost": 0.02}  # type: ignore[dict-item]
    r = await h.research(max_cost_eur=0.14)
    assert r["status"] == "partial", (r["error"], r["warnings"])
    assert {"code": "budget_research"} in r["warnings"]
    assert r["report"] and h.store.spent(r["id"]) <= 0.14
    # More money: goes on from the step that was cut.
    before = len(h.world.calls)
    out = await h.http.post(f"/api/researches/{r['id']}/resume", json={"max_cost_eur": None})
    assert out.status_code == 200
    r = await h.wait(r["id"])
    assert r["status"] == "completed"
    assert not any(w["code"].startswith("budget") for w in r["warnings"])
    assert ("llm", "plan") not in h.world.calls[before:]


async def test_r02_nothing_is_spent_when_the_cap_is_too_low(h: Harness) -> None:
    body = {"query": "Widget X200", "profile": "best_price", "max_cost_eur": 0.001}
    r = await h.http.post("/api/researches", json=body)
    assert (r.status_code, r.json()["detail"]) == (409, "cap_too_low")
    assert h.world.calls == []


async def test_r01_subscription_costs_nothing(h: Harness) -> None:
    h.store.run("UPDATE providers SET free = 1")
    h.store.save_connector("serper", False, {}, 0)
    r = await h.research(max_cost_eur=0.001)
    assert r["status"] == "completed" and h.store.spent(r["id"]) == 0


async def test_r04_token_cap(h: Harness) -> None:
    _, token = h.store.create_token("agent", "write", None, 0.0001)
    async with h.client(token) as c:
        r = await c.post("/api/researches", json={"query": "Widget X200", "profile": "best_price"})
    r2 = await h.wait(r.json()["id"])
    assert r2["error"] == "budget_token" and r2["caller"] == "agent"


async def test_r41_search_down_is_a_failure(h: Harness) -> None:
    h.world.search_fails = True
    h.world.serper_status = 401
    r = await h.research()
    assert (r["status"], r["error"]) == ("failed", "search_failed")
    # Repaired: the same research goes on.
    h.world.search_fails = False
    h.world.serper_status = 200
    await h.http.post(f"/api/researches/{r['id']}/resume", json={})
    assert (await h.wait(r["id"]))["status"] == "completed"


async def test_r41_one_engine_down_is_said(h: Harness) -> None:
    h.world.serper_status = 403
    r = await h.research()
    assert r["status"] == "completed"
    failed = [w for w in r["warnings"] if w["code"] == "engine_failed"]
    assert (failed[0]["engine"], failed[0]["error"]) == ("serper_shopping", "engine_refused")


@pytest.mark.parametrize("step", ["plan", "read", "gaps", "report"])
async def test_r20_a_bad_answer_never_passes_for_a_result(h: Harness, step: str) -> None:
    h.world.llm_broken = {step}
    r = await h.research()
    assert (r["status"], r["error"]) == ("failed", "llm_bad_answer")
    assert r["report"] is None
    h.world.llm_broken = set()
    await h.http.post(f"/api/researches/{r['id']}/resume", json={})
    assert (await h.wait(r["id"]))["status"] == "completed"


async def test_r20_select_failure_uses_the_order(h: Harness) -> None:
    p = h.store.profile("best_price")["profile"]
    await h.http.put("/api/profiles/best_price", json={"profile": {**p, "pages": 2}})
    h.world.llm_broken = {"select"}
    r = await h.research()
    assert r["status"] == "completed" and "select_failed" in [w["code"] for w in r["warnings"]]


async def test_r41_key_refused_stops_at_once(h: Harness) -> None:
    h.world.llm_status = 401
    r = await h.research()
    assert (r["status"], r["error"]) == ("failed", "llm_refused")
    assert len(h.world.calls) == 1


async def test_r41_all_pages_dead(h: Harness) -> None:
    h.store.save_connector("serper", False, {}, 0)
    h.world.dead_hosts = {f"{x}-shop.example.com" for x in ("fast", "cheap", "third", "late")}
    r = await h.research()
    assert (r["status"], r["error"]) == ("failed", "nothing_found")


async def test_r33_invented_source_is_removed(h: Harness) -> None:
    h.world.bad_citation = True
    r = await h.research()
    assert "999" not in json.dumps(r["report"])
    assert len(r["report"]["findings"]) == 2
    assert {"code": "findings_removed", "count": 1} in r["warnings"]


async def test_questions_then_answer(h: Harness) -> None:
    h.world.ask_questions = True
    r = await h.research(can_ask=True)
    assert r["status"] == "needs_input" and r["questions"] == ["New only, or refurbished too?"]
    await h.http.post(f"/api/researches/{r['id']}/answer", json={"answer": "New only"})
    r = await h.wait(r["id"])
    assert r["status"] == "completed"
    assert "New only" in next(text for step, text in h.world.prompts if step == "report")
    # An agent that cannot answer is never asked.
    assert (await h.research())["status"] == "completed"


async def test_profile_chosen_by_scout_and_groups(h: Harness) -> None:
    assert (await h.research(profile=None))["profile_id"] == "best_price"
    r = await h.research(profile="pain_points")
    d = (await h.http.get(f"/api/researches/{r['id']}/records")).json()
    # Frequency is counted by the program: number of different sources.
    assert d["groups"][0]["sources"] == len({x["source_id"] for x in d["rows"]}) >= 1


async def test_enough_stops_before_the_last_pass(h: Harness) -> None:
    h.world.enough = True
    r = await h.research()
    assert r["status"] == "completed" and r["iteration"] == 1


async def test_finish_early_and_cancel(h: Harness) -> None:
    gate = asyncio.Event()
    reached = asyncio.Event()

    async def hold(step: str) -> None:
        if step == "gaps":
            reached.set()
            await gate.wait()

    h.world.on_llm = hold
    body = {"query": "Widget X200", "profile": "best_price"}
    rid = (await h.http.post("/api/researches", json=body)).json()["id"]
    await reached.wait()
    assert (await h.http.post(f"/api/researches/{rid}/finish")).status_code == 200
    gate.set()
    r = await h.wait(rid)
    assert r["status"] == "partial" and {"code": "stopped_by_user"} in r["warnings"]

    gate.clear()
    reached.clear()
    rid = (await h.http.post("/api/researches", json=body)).json()["id"]
    await reached.wait()
    assert (await h.http.post(f"/api/researches/{rid}/cancel")).status_code == 200
    assert h.store.research(rid)["status"] == "cancelled"


async def test_r40_goes_on_after_a_restart(h: Harness) -> None:
    reached = asyncio.Event()

    async def hold(step: str) -> None:
        if step == "gaps":
            reached.set()
            await asyncio.Event().wait()

    h.world.on_llm = hold
    body = {"query": "Widget X200", "profile": "best_price"}
    rid = (await h.http.post("/api/researches", json=body)).json()["id"]
    await reached.wait()
    await h.app.state.runner.stop()
    assert h.store.research(rid)["status"] == "running"
    h.world.on_llm = None
    before = len(h.world.calls)
    h.app.state.runner = Runner(h.services)
    h.app.state.runner.start()
    assert (await h.wait(rid))["status"] == "completed"
    after = h.world.calls[before:]
    assert ("llm", "plan") not in after and ("web", "cheap-shop.example.com") not in after


async def test_untrusted_text_is_fenced(h: Harness) -> None:
    """Web text only appears between the marks announced as data."""
    await h.research(depth="quick")
    for step, text in h.world.prompts:
        if step in ("read", "report"):
            start = text.index("<data-")
            assert "Widget X200 at Fast" not in text[:start]
            assert "sold with delivery" not in text[:start]


async def test_follow_up(h: Harness) -> None:
    r = await h.research(depth="quick")
    out = await h.http.post(
        f"/api/researches/{r['id']}/questions", json={"question": "Fast delivery?"}
    )
    assert out.json()["enough"] is True
    d = (await h.http.get(f"/api/researches/{r['id']}")).json()
    assert d["follow_ups"][0]["question"] == "Fast delivery?"
