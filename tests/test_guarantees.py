"""What the reviews found once: caps that hold, failures that stay local, limits that are said."""

import asyncio
import json
from datetime import datetime
from typing import Any

import httpx
import pytest

from conftest import Harness
from scout.domain.clock import PARIS, now
from scout.domain.errors import EngineError
from scout.domain.passages import best_passages
from scout.domain.profile import Profile
from scout.domain.records import clean, missing_parts
from scout.domain.schedule import next_run
from scout.engines.base import Query, Service
from scout.engines.web import SearXNG
from scout.reader import PRIVATE_PATTERNS, enough, structured_data


async def post(c: httpx.AsyncClient, path: str, **body: Any) -> httpx.Response:
    return await c.post(f"/api{path}", json=body)


# ---- caps ----


async def test_r04_a_token_cannot_raise_a_cap(h: Harness) -> None:
    _, token = h.store.create_token("agent", "write", None, None)
    async with h.client(token) as c:
        body = {"query": "Widget X200", "profile": "best_price", "max_cost_eur": 0.15}
        h.world.usage = {"prompt_tokens": 9000, "completion_tokens": 6000}
        r = await h.wait((await post(c, "/researches", **body)).json()["id"])
        assert r["stop_reason"] == "budget_research"
        for asked in (50, None):
            again = await post(c, f"/researches/{r['id']}/resume", max_cost_eur=asked)
            assert again.json()["detail"] == "cap_unchanged"
            r = await h.wait(r["id"])
            assert r["params"]["max_cost_eur"] == 0.15 and h.store.spent(r["id"]) <= 0.15
    await post(h.http, f"/researches/{r['id']}/resume", max_cost_eur=1)
    assert (await h.wait(r["id"]))["status"] == "completed"


@pytest.mark.parametrize("cap", [0.06, 0.1, 0.15, 0.17, 0.18, 0.2, 0.25])
async def test_r03_a_capped_research_ends_with_a_report(h: Harness, cap: float) -> None:
    """Whatever the cap: refused before any spending, or there is a report. Never over the cap."""
    h.world.usage = {"prompt_tokens": 6000, "completion_tokens": 3000}
    body = {"query": "Widget X200", "profile": "market", "context": "x" * 15000}
    asked = await post(h.http, "/researches", **body, max_cost_eur=cap)
    if asked.status_code == 409:
        assert asked.json()["detail"] == "cap_too_low" and h.world.calls == []
        assert float(asked.json()["info"]) > cap
        return
    r = await h.wait(asked.json()["id"])
    assert h.store.spent(r["id"]) <= cap
    assert r["report"], (r["status"], r["error"])


async def test_r05b_reserves_count_for_parallel_researches(h: Harness) -> None:
    def full(step: str, _: str) -> None:
        """The longest answer that each call allows: a provider that bills more is over the cap by
        that much (see the README)."""
        h.world.usage = {
            "prompt_tokens": 9000,
            "completion_tokens": min(9000, h.world.last_llm["max_tokens"]),
        }

    h.world.refuse = full
    h.store.save_settings({"month_cap_eur": 0.25, "research_cap_eur": None})
    body = {"query": "Widget X200", "profile": "best_price"}
    ids = [(await post(h.http, "/researches", **body)).json()["id"] for _ in range(3)]
    done = [await h.wait(i) for i in ids]
    assert h.store.month_spent() <= 0.25
    assert all(r["report"] or h.store.spent(r["id"]) < 0.03 for r in done)
    assert h.services.month_hold.amount == pytest.approx(0)


async def test_r02_no_price_no_call(h: Harness) -> None:
    h.store.run("UPDATE providers SET free = 1")
    choice = {"provider_id": 1, "model": "fast-1"}
    assert (await h.http.put("/api/settings", json={"fast_model": choice})).status_code == 200
    paid = {"name": "Fake", "base_url": "http://llm.example.test/v1", "free": False}
    assert (await h.http.put("/api/providers/1", json=paid)).json()["detail"] == "price_needed"
    h.store.run("UPDATE providers SET free = 0")
    r = await post(h.http, "/researches", query="Widget X200", profile="best_price")
    assert r.json()["detail"] == "price_needed" and h.world.calls == []


async def test_r21_cost_estimated_without_usage_or_answer(h: Harness) -> None:
    h.world.usage = {}
    r = await h.research(depth="quick")
    rows = h.store.all("SELECT * FROM calls WHERE research_id = ? AND kind = 'llm'", r["id"])
    assert rows and all(c["cost_eur"] > 0 and c["estimated"] for c in rows)

    def slow(step: str, _: str) -> None:
        if step == "plan":
            raise httpx.ReadTimeout("slow")

    h.world.refuse = slow
    r = await h.research()
    assert r["error"] == "llm_timeout" and h.store.spent(r["id"]) > 0
    assert (await h.http.get("/api/spending")).json()["estimated_eur"] == pytest.approx(
        h.store.month_spent() - 0.002
    )


async def test_r21_cancelled_call_is_counted(h: Harness) -> None:
    reached = asyncio.Event()

    async def hold(_: str) -> None:
        reached.set()
        await asyncio.Event().wait()

    h.world.on_llm = hold
    rid = (await post(h.http, "/researches", query="Widget", profile="best_price")).json()["id"]
    await reached.wait()
    await post(h.http, f"/researches/{rid}/cancel")
    assert h.store.spent(rid) > 0


# ---- failures stay local ----


@pytest.mark.parametrize("status", [400, 403])
async def test_r41_one_page_refused_by_the_model(h: Harness, status: int) -> None:
    def moderation(step: str, text: str) -> httpx.Response | None:
        if step == "read" and "Widget X200 at Cheap" in text:
            return httpx.Response(status, json={"error": {"message": "flagged", "code": status}})
        return None

    h.world.refuse = moderation
    r = await h.research()
    assert r["status"] == "completed"
    assert any(w["code"] == "analysis_failed" for w in r["warnings"])


async def test_r22_cut_answer_gets_more_room(h: Harness) -> None:
    seen = []

    def cut(step: str, _: str) -> httpx.Response | None:
        if step != "plan":
            return None
        seen.append(h.world.last_llm["max_tokens"])
        if len(seen) > 1:
            return None
        choice = {"message": {"content": '{"title": "Be'}, "finish_reason": "length"}
        return httpx.Response(200, json={"choices": [choice], "usage": h.world.usage})

    h.world.refuse = cut
    assert (await h.research())["status"] == "completed"
    assert seen[1] == 2 * seen[0]


async def test_max_completion_tokens(h: Harness) -> None:
    def newer(_: str, __: str) -> httpx.Response | None:
        if "max_tokens" not in h.world.last_llm:
            return None
        text = "Unsupported parameter: use 'max_completion_tokens' instead"
        return httpx.Response(400, json={"error": {"message": text}})

    h.world.refuse = newer
    assert (await h.research(depth="quick"))["status"] == "completed"


async def test_unexpected_answer_of_a_site_api(h: Harness, monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken(*_: Any) -> str:
        raise KeyError("body")

    monkeypatch.setattr("scout.reader.github_readme", broken)
    h.store.save_connector("github", True, {}, 0)
    r = await post(h.http, "/read", url="https://github.com/a/b")
    assert r.status_code == 200 and r.json()["via"] == "direct"


async def test_searxng_without_answer_is_a_failure() -> None:
    data = {"results": [], "unresponsive_engines": [["google", "suspended"]]}
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=data))
    )
    with pytest.raises(EngineError, match="google"):
        await SearXNG().search(Service(client, {"url": "http://s.example.test"}), Query("x"))


async def test_the_true_reason_when_the_cap_stops_before_reading(h: Harness) -> None:
    def costly(step: str, _: str) -> None:
        h.world.usage = {"prompt_tokens": 10, "completion_tokens": 10, "cost": 0.09}  # type: ignore[dict-item]

    h.world.refuse = costly
    r = await h.research(max_cost_eur=0.14)
    assert (r["status"], r["error"]) == ("failed", "budget_research")


# ---- safety ----


def test_r06_the_browser_stays_out_of_the_home_network() -> None:
    import re

    def blocked(url: str) -> bool:
        return any(re.search(p, url) for p in PRIVATE_PATTERNS)

    for url in ("http://192.168.1.1/", "https://10.0.0.2:8080/x", "http://localhost/", "http://nas/",
                "https://app.internal.example/", "http://box.lan", "http://172.20.0.3", "http://[::1]/"):  # fmt: skip
        assert blocked(url), url
    for url in ("https://example.com/internal/", "https://www.example.com:443/", "http://172.40.0.1/",
                "https://shop.example.org/10.0.0.1", "data:image/png;base64,xx"):  # fmt: skip
        assert not blocked(url), url


async def test_r06_browser_sent_elsewhere(h: Harness) -> None:
    def browser(request: httpx.Request) -> httpx.Response:
        assert "rejectRequestPattern" in json.loads(request.content)
        return httpx.Response(
            200, html="<p>secret</p>" * 200, headers={"X-Response-URL": "http://127.0.0.1/"}
        )

    h.store.save_connector("browserless", True, {"url": "http://b.example.test"}, 0)
    h.services.client = httpx.AsyncClient(transport=httpx.MockTransport(browser))
    h.services.reader.service = h.services.service
    from scout.reader import ReadError

    with pytest.raises(ReadError, match="private"):
        await h.services.reader._browser("http://93.184.216.34/")


async def test_login_burst_is_stopped(h: Harness) -> None:
    from scout import auth

    h.store.run("UPDATE app SET password_hash = ?", auth.hash_password("right right right"))
    async with h.client() as c:
        c.headers["X-Scout"] = "1"
        out = await asyncio.gather(*(post(c, "/login", password="wrong") for _ in range(12)))
    codes = [r.status_code for r in out]
    assert codes.count(401) == auth.MAX_FAILURES and codes.count(429) == 12 - auth.MAX_FAILURES


# ---- what agents get ----


async def test_quick_search_uses_one_web_engine(h: Harness) -> None:
    r = (await post(h.http, "/search", query="coffee machine")).json()
    assert {x["engine"] for x in r["results"]} == {"searxng"}
    assert [k for k, _ in h.world.calls] == ["searxng"]
    r = (await post(h.http, "/search", query="Widget", engines=["serper_shopping"])).json()
    assert "Price: 489,00 €" in r["results"][0]["content"]


async def test_search_in_past_researches(h: Harness) -> None:
    await h.research(
        depth="quick", query="Meilleur prix aspirateur robot Écovacs", project="Maison"
    )

    async def total(**q: str) -> int:
        return int((await h.http.get("/api/researches", params=q)).json()["total"])

    assert await total(q="robot aspirateur") == await total(q="prix ECOVACS") == 1
    assert await total(q="aspirateur balai") == 0
    assert await total(project="Maison") == 1 and await total(project="x") == 0
    assert (await h.http.get("/api/projects")).json() == ["Maison"]
    s = (await h.http.get("/api/spending")).json()
    assert s["by_project"][0]["name"] == "Maison"


async def test_request_overrides_the_profile(h: Harness) -> None:
    url = "https://given.example.com/page"
    r = await h.research(
        depth="quick", max_age_days=7, country="de", sites=["idealo.de"], urls=[url]
    )
    p = Profile.model_validate(r["profile"])
    assert (p.max_age_days, p.country, p.preferred_domains) == (7, "de", ["idealo.de"])
    plan = next(text for step, text in h.world.prompts if step == "plan")
    assert "COUNTRY: DE" in plan and "PERIOD: since" in plan
    assert ("web", "given.example.com") in h.world.calls
    bad = await post(h.http, "/researches", query="Widget", urls=["file:///etc/passwd"])
    assert bad.status_code == 422


async def test_profile_is_chosen_in_the_queue(h: Harness) -> None:
    gate = asyncio.Event()

    async def hold(_: str) -> None:
        await gate.wait()

    h.world.on_llm = hold
    r = (await post(h.http, "/researches", query="Widget X200")).json()
    assert r["profile_id"] == "" and r["profile_name"] == ""
    gate.set()
    assert (await h.wait(r["id"]))["profile_id"] == "best_price"


async def test_follow_up_sees_the_data_and_is_paid_once(h: Harness) -> None:
    r = await h.research(depth="quick")
    h.world.follow_text = "Cheap shop [1], not [77]."
    gate = asyncio.Event()

    async def hold(step: str) -> None:
        await gate.wait()

    h.world.on_llm = hold
    path = f"/researches/{r['id']}/questions"
    out = (await post(h.http, path, question="Which is the cheapest?", wait=0)).json()
    assert out["status"] == "pending"
    gate.set()
    out = (await post(h.http, path, question="Which is the cheapest?")).json()
    assert out["status"] == "done" and "[77]" not in out["answer"]
    asked = [text for step, text in h.world.prompts if step == "follow"]
    assert len(asked) == 1 and '"seller": "Cheap shop"' in asked[0]


async def test_limits_are_said(h: Harness) -> None:
    h.world.serper_status = 403
    r = await h.research()
    md = (await h.http.get(f"/api/researches/{r['id']}/report")).text
    assert "## Limites et hypothèses" in md and "Hypothèse: Delivery in France" in md
    assert "serper_shopping" in md


async def test_r33b_no_sourced_finding_is_a_failure(h: Harness) -> None:
    def unsourced(step: str, _: str) -> httpx.Response | None:
        if step != "report":
            return None
        report = {**h.world._report("", {}), "findings": [
            {"text": "Invented.", "confidence": "high", "sources": [99]}]}  # fmt: skip
        choice = {"message": {"content": json.dumps(report)}, "finish_reason": "stop"}
        return httpx.Response(200, json={"choices": [choice], "usage": h.world.usage})

    h.world.refuse = unsourced
    r = await h.research()
    assert (r["status"], r["error"], r["report"]) == ("failed", "llm_bad_answer", None)


async def test_prices_are_never_from_the_cache(h: Harness) -> None:
    for profile, again in (("best_price", True), ("customer_reviews", False)):
        await h.research(profile=profile, depth="quick")
        before = len(h.world.calls)
        await h.research(profile=profile, depth="quick")
        assert any(k == "web" for k, _ in h.world.calls[before:]) is again


async def test_tokens_change_and_renew(h: Harness) -> None:
    made = (await post(h.http, "/tokens", name="Agent", access="read")).json()
    path = f"/api/tokens/{made['id']}"
    r = await h.http.put(path, json={"access": "write", "month_cap_eur": 3})
    assert r.status_code == 200
    t = (await h.http.get("/api/tokens")).json()[0]
    assert (t["access"], t["month_cap_eur"]) == ("write", 3)
    await h.http.delete(path)
    new = (await h.http.post(f"{path}/renew")).json()["token"]
    for token, code in ((made["token"], 401), (new, 200)):
        async with h.client(token) as c:
            r = await c.get("/api/me")
            assert r.status_code == code
    assert r.json()["name"] == "Agent" and len((await h.http.get("/api/tokens")).json()) == 1


# ---- watches ----


def at(text: str) -> float:
    return datetime.fromisoformat(text).replace(tzinfo=PARIS).timestamp()


@pytest.mark.parametrize(
    ("every", "day", "after", "expected"),
    [
        ("day", 0, "2026-03-28T07:00", "2026-03-29T07:00"),  # clocks change that night
        ("day", 0, "2026-03-28T06:59", "2026-03-28T07:00"),
        ("week", 5, "2026-02-01T00:00", "2026-02-07T07:00"),  # Saturday
        ("month", 31, "2026-02-01T00:00", "2026-02-28T07:00"),
    ],
)
def test_r60_next_run(every: Any, day: int, after: str, expected: str) -> None:
    assert next_run(every, 7, at(after), day) == at(expected)


async def test_r61_watch(h: Harness) -> None:
    body = {
        "name": "Prix du X200", "every": "week", "hour": 7,
        "request": {"query": "Widget X200", "profile": "best_price", "depth": "quick"},
    }  # fmt: skip
    w = (await post(h.http, "/watches", **body)).json()
    first = (await post(h.http, f"/watches/{w['id']}/run")).json()["id"]
    await h.wait(first)
    # Late by several weeks: one run, which knows the last one.
    h.store.run("UPDATE watches SET next_at = ?", now() - 30 * 86400)
    h.app.state.runner.run_watches()
    h.app.state.runner.run_watches()
    w = (await h.http.get("/api/watches")).json()[0]
    assert len(w["runs"]) == 2 and w["next_at"] is not None
    await h.wait(w["runs"][0]["id"])
    text = [t for s, t in h.world.prompts if s == "report"][-1]
    assert "PREVIOUS REPORT" in text and "DATA THEN" in text
    # Refused: said on the watch.
    h.store.save_settings({"fast_model": None})
    r = await post(h.http, f"/watches/{w['id']}/run")
    assert r.json()["detail"] == "llm_not_set"
    assert (await h.http.delete(f"/api/watches/{w['id']}")).status_code == 200
    assert (await h.http.get("/api/researches")).json()["total"] == 2


# ---- texts ----


def test_r42_long_text_keeps_what_matters() -> None:
    filler = "\n".join(f"Paragraph {i} about nothing at all. " * 10 for i in range(200))
    text = filler + "\nThe tenant has eight days to withdraw.\n" + filler
    out, cut = best_passages(text, "délai tenant withdraw", 12000)
    assert cut and len(out) <= 12000 and "eight days to withdraw" in out
    assert out.startswith("Paragraph 0") and "[...]" in out
    assert best_passages("short", "x", 100) == ("short", False)


def test_r14_unknown_shipping_is_said() -> None:
    from scout.profiles import builtins

    spec = builtins("fr")["best_price"].records
    assert spec is not None
    data, _ = clean({"product": "X", "seller": "S", "price": 10}, spec, "10 €")
    assert data["total"] == 10 and missing_parts(data, spec) == {"total": ["Port"]}
    data, _ = clean({"product": "X", "seller": "S", "price": 10, "shipping": 0}, spec, "10 €")
    assert missing_parts(data, spec) == {}


def test_offer_alone_is_enough() -> None:
    html = """<script type="application/ld+json">{"@type": "Product", "name": "X", "offers":
    {"@type": "Offer", "priceSpecification": {"price": 499, "priceCurrency": "EUR"}}}</script>"""
    text = structured_data(html)
    assert "Offer: price 499 EUR" in text and enough(text)
    assert not enough("Loading...")
