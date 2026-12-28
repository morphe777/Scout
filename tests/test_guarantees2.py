"""Second review: who pays, what is never lost, what is told."""

import asyncio
import json
import sqlite3
import time
from typing import Any

import httpx
import pytest

from conftest import Harness
from scout.domain.clock import now
from scout.engines.base import Query, Service
from scout.engines.web import Perplexity
from scout.pipeline import split_site
from scout.reader import structured_data
from test_guarantees import post


def answer(value: dict[str, Any], finish: str = "stop", **usage: Any) -> httpx.Response:
    choice = {"message": {"content": json.dumps(value)}, "finish_reason": finish}
    usage = {"prompt_tokens": 1000, "completion_tokens": 200, **usage}
    return httpx.Response(200, json={"choices": [choice], "usage": usage})


def test_a_trap_page_does_not_stop_the_app() -> None:
    for trap in ("<script ", "<script application/ld+json ", "application/ld+json>"):
        started = time.monotonic()
        structured_data(trap * (4_000_000 // len(trap)))
        assert time.monotonic() - started < 1


async def test_r52_a_token_acts_on_its_own_researches(h: Harness) -> None:
    r = await h.research(depth="quick")
    _, token = h.store.create_token("agent", "write", None, 0.01)
    async with h.client(token) as c:
        for what in ("resume", "cancel", "finish", "answer"):
            out = await post(c, f"/researches/{r['id']}/{what}", **{"answer": "x"} if what == "answer" else {})  # fmt: skip
            assert (out.status_code, out.json()["detail"]) == (403, "not_yours")
        assert (await c.get(f"/api/researches/{r['id']}/report")).status_code == 200


async def test_r21_a_cost_of_zero_is_not_believed(h: Harness) -> None:
    h.world.usage = {"prompt_tokens": 1000, "completion_tokens": 1000, "cost": 0}
    r = await h.research(depth="quick")
    calls = h.store.all("SELECT * FROM calls WHERE research_id = ? AND kind = 'llm'", r["id"])
    assert all(c["cost_eur"] == pytest.approx(0.002) and c["estimated"] for c in calls)


@pytest.mark.parametrize("how", ["read", "gateway"])
async def test_r21_an_answer_lost_on_the_way_is_counted(h: Harness, how: str) -> None:
    def lost(step: str, _: str) -> httpx.Response | None:
        if step != "plan":
            return None
        if how == "read":
            raise httpx.ReadError("cut")
        return httpx.Response(504)

    h.world.refuse = lost
    r = await h.research()
    calls = h.store.all("SELECT * FROM calls WHERE research_id = ?", r["id"])
    assert r["status"] == "failed" and len(calls) == 2
    assert all(c["cost_eur"] > 0 and c["estimated"] for c in calls)


async def test_r21_never_reached_costs_nothing(h: Harness) -> None:
    def closed(_: str, __: str) -> None:
        raise httpx.ConnectError("closed")

    h.world.refuse = closed
    r = await h.research()
    assert r["error"] == "llm_unreachable" and h.store.spent(r["id"]) == 0


async def test_r43_a_failed_resumption_keeps_the_report(h: Harness) -> None:
    h.world.usage = {"prompt_tokens": 6000, "completion_tokens": 3000}
    r = await h.research(max_cost_eur=0.12)
    assert r["status"] == "partial"
    h.world.llm_status = 401
    await post(h.http, f"/researches/{r['id']}/resume", max_cost_eur=5)
    again = await h.wait(r["id"])
    assert again["status"] == "partial" and again["report"] == r["report"]
    assert {"code": "resume_failed", "error": "llm_refused"} in again["warnings"]
    md = (await h.http.get(f"/api/researches/{r['id']}/report")).text
    assert "La dernière reprise a échoué" in md
    # Stopped by hand: kept too.
    h.world.llm_status = 200
    gate = asyncio.Event()

    async def hold(_: str) -> None:
        await gate.wait()

    h.world.on_llm = hold
    await post(h.http, f"/researches/{r['id']}/resume")
    await post(h.http, f"/researches/{r['id']}/cancel")
    assert h.store.research(r["id"])["status"] == "partial"


async def test_r04_the_person_goes_over_the_general_cap(h: Harness) -> None:
    h.world.usage = {"prompt_tokens": 6000, "completion_tokens": 3000}
    h.store.save_settings({"research_cap_eur": 0.12})
    r = await h.research()
    assert r["status"] == "partial"
    paid = h.store.spent(r["id"])
    same = await post(h.http, f"/researches/{r['id']}/resume")
    assert same.json()["detail"] == "cap_unchanged" and h.store.spent(r["id"]) == paid
    await post(h.http, f"/researches/{r['id']}/resume", max_cost_eur=5)
    assert (await h.wait(r["id"]))["status"] == "completed"


async def test_r05_a_cap_lowered_holds_at_once(h: Harness) -> None:
    async def lower(step: str) -> None:
        if step == "read":
            h.store.save_settings({"month_cap_eur": 0.001})

    h.world.on_llm = lower
    r = await h.research()
    kinds = [s for s, _ in h.world.prompts]
    assert "report" not in kinds and "gaps" not in kinds
    # R-03: what was read is told all the same, without another call.
    assert r["status"] == "partial" and r["stop_reason"] == "budget_month" and r["report"]


async def test_r51_revoked_stops_its_researches(h: Harness) -> None:
    token_id, token = h.store.create_token("agent", "write", None, None)
    gate = asyncio.Event()

    async def hold(_: str) -> None:
        await gate.wait()

    h.world.on_llm = hold
    async with h.client(token) as c:
        ids = [(await post(c, "/researches", query="Widget X200")).json()["id"] for _ in range(4)]
        for _ in range(6):
            await post(c, "/researches", query="Widget X200")
        full = await post(c, "/researches", query="Widget X200")
    assert len(h.app.state.runner.tasks) <= 2 and full.status_code in (202, 429)
    out = (await h.http.delete(f"/api/tokens/{token_id}")).json()
    assert out["stopped"] >= 10
    assert {h.store.research(i)["status"] for i in ids} == {"cancelled"}


async def test_one_agent_does_not_hold_the_queue(h: Harness) -> None:
    _, token = h.store.create_token("agent", "write", None, None)
    gate = asyncio.Event()

    async def hold(_: str) -> None:
        await gate.wait()

    h.world.on_llm = hold
    async with h.client(token) as c:
        codes = [(await post(c, "/researches", query="Widget X200")).status_code for _ in range(15)]
    assert 429 in codes
    mine = (await post(h.http, "/researches", query="Widget X200")).json()["id"]
    gate.set()
    await h.wait(mine)
    waiting = h.store.value("SELECT count(*) FROM researches WHERE status = 'queued'")
    assert waiting > 3  # before those the agent asked earlier


async def test_renew_an_expired_token(h: Harness) -> None:
    token_id, token = h.store.create_token("agent", "read", now() - 10, None)
    r = await h.http.post(f"/api/tokens/{token_id}/renew")
    assert (r.status_code, r.json()["detail"]) == (409, "token_expired")
    await h.http.put(f"/api/tokens/{token_id}", json={"access": "read"})
    async with h.client(token) as c:
        assert (await c.get("/api/me")).status_code == 200


async def test_r03_a_report_too_long_for_the_money_left_is_made_brief(h: Harness) -> None:
    seen = []

    def cut(step: str, _: str) -> httpx.Response | None:
        if step != "report":
            return None
        seen.append(h.world.last_llm["max_tokens"])
        if len(seen) > 1:
            return None
        # Room left after this answer: enough for a brief report, not for one twice as long.
        rid = h.store.value("SELECT id FROM researches")
        h.store.save_settings({"research_cap_eur": h.store.spent(rid) + 0.015 + 0.02})
        return answer({"answer": "too lo"}, "length", completion_tokens=14000)

    h.world.refuse = cut
    r = await h.research(max_cost_eur=0.12)
    assert r["report"] and h.store.spent(r["id"]) <= 0.12
    assert seen[0] == 14000 and seen[1] < 14000


async def test_agents_read_the_table_by_parts(h: Harness) -> None:
    fields = [
        {"key": k, "label": k, "type": "text", "help": "", "required": k == "url", "sum_of": []}
        for k in ("url", "source")
    ]
    r = await h.research(depth="quick")
    profile = r["profile"]
    profile["records"] |= {"fields": fields, "key_fields": [], "sort_by": "", "group": False}
    h.store.update(r["id"], profile=profile)
    source = h.store.value("SELECT id FROM sources WHERE number = 1")
    h.store.run("DELETE FROM records")
    for i in range(130):
        h.store.run(
            "INSERT INTO records (research_id, source_id, data) VALUES (?, ?, ?)",
            r["id"], source, json.dumps({"url": f"u{i}", "source": None}),
        )  # fmt: skip
    path = f"/api/researches/{r['id']}"
    report = (await h.http.get(f"{path}/report?format=json")).json()
    assert report["records_total"] == 130 and len(report["records"]) == 50
    first = report["records"][0]
    assert first["source"] == 1 and first["url"].startswith("http") and "url" in first["data"]
    page = (await h.http.get(f"{path}/records?format=page&limit=100&offset=100")).json()
    assert page["total"] == 130 and len(page["records"]) == 30


async def test_read_page_goes_on(h: Harness) -> None:
    body = {"url": "https://given.example.com/page", "max_chars": 500}
    one = (await post(h.http, "/read", **body)).json()
    two = (await post(h.http, "/read", **body, offset=500)).json()
    assert one["cut"] and one["text"] != two["text"] and one["total_chars"] > 500


async def test_r34_a_third_lost_is_partial(h: Harness) -> None:
    def moderation(step: str, text: str) -> httpx.Response | None:
        if step == "read" and "Widget X200 at Cheap" not in text:
            return httpx.Response(400, json={"error": {"message": "flagged"}})
        return None

    h.world.refuse = moderation
    r = await h.research(depth="quick")
    w = next(w for w in r["warnings"] if w["code"] == "pages_not_analysed")
    assert r["status"] == "partial" and w["failed"] * 3 > w["total"]


async def test_resume_keeps_the_warnings_still_true(h: Harness) -> None:
    h.world.serper_status = 403

    def broken(step: str, _: str) -> httpx.Response | None:
        return httpx.Response(401) if step == "report" else None

    h.world.refuse = broken
    r = await h.research(depth="quick")
    assert r["status"] == "failed"
    h.world.refuse = None
    await post(h.http, f"/researches/{r['id']}/resume")
    r = await h.wait(r["id"])
    assert any(w["code"] == "engine_failed" for w in r["warnings"])
    left = "SELECT count(*) FROM queries WHERE research_id = ? AND status = 'pending'"
    assert h.store.value(left, r["id"]) == 0


# ---- watches ----


async def make_watch(h: Harness) -> dict[str, Any]:
    request = {"query": "Widget X200", "profile": "best_price", "depth": "quick"}
    body = {"name": "X200", "request": request, "every": "month", "day": 1, "hour": 7}
    return dict((await post(h.http, "/watches", **body)).json())


async def test_r62_a_failed_run_is_tried_again(h: Harness) -> None:
    told: list[dict[str, Any]] = []
    h.store.save_settings(
        {"webhook_url": "http://hook.example.test/x", "public_url": "https://scout.example.test"}
    )

    async def hook(url: str, body: dict[str, Any]) -> None:
        told.append(body)

    h.services.notifier._post = hook  # type: ignore[method-assign]
    w = await make_watch(h)
    h.world.llm_status = 401
    h.store.run("UPDATE watches SET next_at = ?", now() - 1)
    runner = h.app.state.runner
    for n in range(1, 4):
        runner.run_watches()
        shown = (await h.http.get("/api/watches")).json()[0]
        assert len(shown["runs"]) == n
        await h.wait(shown["runs"][0]["id"])
        await asyncio.sleep(0.05)
        row = h.store.one("SELECT * FROM watches")
        assert row and row["error"] == "llm_refused" and (row["retry_at"] is not None) is (n < 3)
        h.store.run("UPDATE watches SET retry_at = ? WHERE retry_at IS NOT NULL", now() - 1)
    failed = (await h.http.get("/api/dashboard")).json()["watches_failed"]
    assert [x["name"] for x in failed] == ["X200"]
    h.world.llm_status = 200
    done = (await post(h.http, f"/watches/{w['id']}/run")).json()["id"]
    await h.wait(done)
    await asyncio.sleep(0.05)
    assert h.store.value("SELECT error FROM watches") is None
    assert [x["event"] for x in told] == ["watch_failed", "watch_done"]
    assert told[1]["url"] == f"https://scout.example.test/researches/{done}"


async def test_r70_alerts(h: Harness) -> None:
    got: list[dict[str, Any]] = []
    status = 200

    def hook(request: httpx.Request) -> httpx.Response:
        got.append(json.loads(request.content))
        return httpx.Response(status)

    h.services.notifier.client = httpx.AsyncClient(transport=httpx.MockTransport(hook))
    assert (await post(h.http, "/settings/webhook/test")).json()["detail"] == "webhook_missing"
    await h.http.put("/api/settings", json={"webhook_url": "http://hook.example.test/x"})
    assert (await post(h.http, "/settings/webhook/test")).status_code == 200
    status = 500
    out = (await post(h.http, "/settings/webhook/test")).json()
    assert (out["detail"], out["info"]) == ("webhook_failed", "HTTP 500")
    status = 200
    h.store.save_settings({"month_cap_eur": 1})
    for cost in (0.5, 0.35, 0.05, 0.1):
        h.store.record_call(caller="admin", kind="llm", service="x", cost_usd=cost)
        for _ in range(2):
            h.services.notifier.check_budget()
    await asyncio.sleep(0.05)
    assert [g["title"] for g in got if g["event"] == "budget"] == [
        "Plafond du mois : 80 %",
        "Plafond du mois : 100 %",
    ]


# ---- projects ----


async def test_projects(h: Harness) -> None:
    _, token = h.store.create_token("agent", "write", None, None, "Maison")
    body = {"query": "Widget X200", "profile": "best_price", "depth": "quick"}
    async with h.client(token) as c:
        r = await h.wait((await post(c, "/researches", **body)).json()["id"])
        assert r["project"] == "Maison"
        await post(c, "/search", query="Widget", engines=["serper_shopping"])
        r = await h.wait((await post(c, "/researches", **body, project=" maison ")).json()["id"])
        assert r["project"] == "Maison"
        assert (await c.get("/api/projects")).json() == ["Maison"]
        assert (await c.put("/api/projects", json={"name": "Maison"})).status_code == 403
        await h.http.put("/api/projects", json={"name": "MAISON", "month_cap_eur": 0.001})
        r = await h.wait((await post(c, "/researches", **body)).json()["id"])
    assert (r["status"], r["error"]) == ("failed", "budget_project")
    s = (await h.http.get("/api/spending")).json()
    assert [x["name"] for x in s["by_project"]] == ["Maison"]
    assert s["project_caps"] == {"Maison": 0.001}


# ---- small ones ----


async def test_r71_backup(h: Harness) -> None:
    await h.research(depth="quick")
    folder = h.services.settings.data_dir / "backup"
    h.store.backup(folder)
    h.store.backup(folder)
    copy = sqlite3.connect(folder / "scout.db")
    assert copy.execute("SELECT count(*) FROM researches").fetchone()[0] == 1
    assert [p.name for p in folder.iterdir()] == ["scout.db"]


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("best price site:a.com", ("best price", "a.com")),
        ("x site:a.com OR site:b.com", ("x site:a.com OR site:b.com", "")),
        ("x -site:a.com", ("x -site:a.com", "")),
        ("x site:", ("x site:", "")),
    ],
)
def test_split_site(text: str, expected: tuple[str, str]) -> None:
    assert split_site(text) == expected


async def test_operators_do_not_reach_perplexity() -> None:
    sent = []

    def service(request: httpx.Request) -> httpx.Response:
        sent.append(json.loads(request.content))
        return httpx.Response(200, json={"results": []})

    client = httpx.AsyncClient(transport=httpx.MockTransport(service))
    query = Query('"dyson v15" price site:a.com OR site:b.com')
    await Perplexity().search(Service(client, {"api_key": "k"}), query)
    assert sent[0]["query"] == "dyson v15 price" and "search_domain_filter" not in sent[0]


async def test_question_asked_again_after_a_resumption(h: Harness) -> None:
    r = await h.research(depth="quick")
    path = f"/researches/{r['id']}/questions"
    await post(h.http, path, question="Which one?")
    h.store.update(r["id"], finished_at=now() + 1)
    await post(h.http, path, question="Which one?")
    assert [s for s, _ in h.world.prompts].count("follow") == 2


async def test_no_plan_yet(h: Harness) -> None:
    gate = asyncio.Event()

    async def hold(_: str) -> None:
        await gate.wait()

    h.world.on_llm = hold
    rid = (await post(h.http, "/researches", query="Widget X200")).json()["id"]
    assert (await post(h.http, f"/researches/{rid}/finish")).json()["detail"] == "no_plan_yet"
