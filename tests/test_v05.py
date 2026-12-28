"""Version 0.5: a research always ends with a report and says why it stopped; true addresses."""

import base64
import json
from typing import Any

import httpx
import pytest

from conftest import Harness
from fake import World, page
from scout.domain.urls import redirect_target
from scout.engines.base import Query, Service
from scout.engines.web import SearXNG
from scout.prices import Prices


async def post(c: httpx.AsyncClient, path: str, **body: Any) -> httpx.Response:
    return await c.post(f"/api{path}", json=body)


def steps(h: Harness) -> list[str]:
    return [s for s, _ in h.world.prompts]


def codes(r: dict[str, Any]) -> list[str]:
    return [w["code"] for w in r["warnings"]]


# ---- R-03: a report whatever happens ----


@pytest.mark.parametrize("cap", [0.18, 0.2, 0.22])
async def test_r03_cap_reached_while_reading_gives_a_report(h: Harness, cap: float) -> None:
    """The case of 27-12-2026: a data table to group, and a provider that bills more than the limit
    asked. The research stopped at its cap with everything read and no report."""

    def costly(step: str, _: str) -> None:
        out = {"read": 9000, "group": 14000, "report": 30000}.get(step, 400)
        h.world.usage = {"prompt_tokens": 9000, "completion_tokens": out}

    h.world.refuse = costly
    r = await h.research(profile="pain_points", max_cost_eur=cap)
    assert r["status"] == "partial" and r["report"], (r["error"], r["warnings"])
    assert r["stop_reason"] == "budget_research"
    assert h.store.spent(r["id"]) <= 0.3


async def test_r03_a_report_without_ai_when_nothing_fits_any_more(h: Harness) -> None:
    def swallowed(step: str, _: str) -> None:
        """The last reading eats all that was set aside."""
        cost = 0.207 if step == "read" else 0.001
        h.world.usage = {"prompt_tokens": 10, "completion_tokens": 10, "cost": cost}  # type: ignore[dict-item]

    h.world.refuse = swallowed
    h.store.save_settings({"parallel_pages": 1})
    r = await h.research(max_cost_eur=0.21)
    assert "report" not in steps(h)
    assert r["status"] == "partial" and "report_without_ai" in codes(r)
    report = r["report"]
    assert report["findings"][0]["sources"] == [1] and "2 days" in report["findings"][0]["text"]
    assert report["findings"][0]["confidence"] == "low" and "[1]" in report["body"]
    assert "verify_failed" not in codes(r)
    md = (await h.http.get(f"/api/researches/{r['id']}/report?format=brief")).text
    assert "sans synthèse" in md and "rédigé sans IA" in md
    # More money: the same sources, and a real report this time.
    h.world.refuse, h.world.usage = None, {"prompt_tokens": 1000, "completion_tokens": 200}
    await post(h.http, f"/researches/{r['id']}/resume", max_cost_eur=5)
    again = await h.wait(r["id"])
    assert again["status"] == "completed" and "Cheap shop" in again["report"]["answer"]
    assert "report_without_ai" not in codes(again)


async def test_r08_what_a_provider_bills_is_expected_next_time(h: Harness) -> None:
    model = h.services.models("sorting")[0]
    assert h.services.excess(model, "select") == 1

    def call(**values: Any) -> None:
        h.store.record_call(
            **{"research_id": None, "caller": "admin", "kind": "llm", "service": model.provider,
               "model": model.model, "step": "select", "cost_usd": 0.004, "worst_usd": 0.002, **values}
        )  # fmt: skip

    call(step="read")
    call(error="llm_timeout")
    call(worst_usd=None)
    assert h.services.excess(model, "select") == 1
    call()
    assert h.services.excess(model, "select") == pytest.approx(2)
    call(cost_usd=9.0)
    assert h.services.excess(model, "select") == 5  # one odd bill does not close everything


# ---- R-09: refused before any spending ----


async def test_r09_a_cap_too_low_is_refused_with_the_least_needed(h: Harness) -> None:
    body = {"query": "Where to buy the Widget X200?", "profile": "best_price"}
    r = await post(h.http, "/researches", **body, max_cost_eur=0.05)
    assert (r.status_code, r.json()["detail"]) == (409, "cap_too_low")
    assert h.world.calls == [] and h.store.value("SELECT count(*) FROM researches") == 0
    # What it says is enough.
    least = float(r.json()["info"])
    done = await h.research(max_cost_eur=least)
    assert done["report"] and h.store.spent(done["id"]) <= least


async def test_r09_checked_again_once_the_profile_is_known(h: Harness) -> None:
    r = await h.research(profile=None, max_cost_eur=0.05)
    assert (r["status"], r["error"]) == ("failed", "cap_too_low")
    assert float(r["error_detail"]) > 0.05 and steps(h) == ["route"]


async def test_r09_costs_nothing_with_a_subscription(h: Harness) -> None:
    h.store.run("UPDATE providers SET free = 1")
    h.store.save_connector("serper", False, {}, 0)
    asked = {"query": "x", "context": "", "answer": "", "profile_id": "best_price",
             "profile": h.store.profile("best_price")["profile"], "params": {"depth": "deep"}}  # fmt: skip
    assert Prices(h.services, asked).minimum() == 0


# ---- R-25: why the choice of the pages failed ----


async def few_pages(h: Harness) -> None:
    p = h.store.profile("best_price")["profile"]
    await h.http.put("/api/profiles/best_price", json={"profile": {**p, "pages": 2}})


@pytest.mark.parametrize(
    ("reply", "error", "detail"),
    [
        (httpx.Response(502, json={"error": {"message": "schema_mismatch"}}), "llm_error", "schema_mismatch"),
        (httpx.Response(422, json={"error": {"message": "too long"}}), "llm_rejected", "too long"),
    ],
)  # fmt: skip
async def test_r25_the_choice_of_the_pages_says_why_it_failed(
    h: Harness, reply: httpx.Response, error: str, detail: str
) -> None:
    await few_pages(h)
    h.world.refuse = lambda step, _: reply if step == "select" else None
    r = await h.research()
    failed = [w for w in r["warnings"] if w["code"] == "select_failed"]
    assert r["status"] == "completed" and failed[0]["error"] == error
    assert detail in failed[0]["detail"]
    md = (await h.http.get(f"/api/researches/{r['id']}/report?format=brief")).text
    assert "choix des pages" in md


async def test_r24_one_refused_result_does_not_cost_the_whole_choice(h: Harness) -> None:
    await few_pages(h)

    def moderated(step: str, user: str) -> httpx.Response | None:
        if step == "select" and "third-shop" in user:
            choice = {"message": {"content": "", "refusal": "no"}, "finish_reason": "stop"}
            return httpx.Response(200, json={"choices": [choice], "usage": h.world.usage})
        return None

    h.world.refuse = moderated
    r = await h.research(depth="quick")
    assert steps(h).count("select") == 3  # the whole list, then each half
    shown = h.store.all("SELECT url, shown FROM sources WHERE research_id = ?", r["id"])
    assert any(s["shown"] for s in shown)
    assert not any(s["shown"] for s in shown if "third-shop" in s["url"])


async def test_r22_the_choice_has_room_for_a_model_that_thinks(h: Harness) -> None:
    """Measured on a real list of 120 results: 5002 tokens, for 2500 allowed until 0.4.2."""
    await few_pages(h)
    seen = []

    def look(step: str, _: str) -> None:
        if step == "select":
            seen.append(h.world.last_llm["max_tokens"])

    h.world.refuse = look
    await h.research(depth="quick")
    assert seen and seen[0] >= 5002


# ---- R-27: the same reason in a research as in the test of the engine ----


async def test_r27_a_research_gives_the_reason_of_the_engine_test(h: Harness) -> None:
    fine = h.services.client

    async def service(request: httpx.Request) -> httpx.Response:
        if request.url.host == "searxng.example.test":
            raise httpx.ConnectError("x") from ConnectionRefusedError(111, "refused")
        return await h.world.service(request)

    h.services.client = httpx.AsyncClient(transport=httpx.MockTransport(service))
    told = (await h.http.post("/api/connectors/searxng/test")).json()
    r = await h.research(depth="quick")
    await fine.aclose()
    failed = next(w for w in r["warnings"] if w["code"] == "engine_failed")
    assert (failed["engine"], failed["error"]) == ("searxng", "engine_closed")
    assert told["detail"] == "engine_closed"
    md = (await h.http.get(f"/api/researches/{r['id']}/report?format=brief")).text
    assert "connexion refusée" in md and "engine_closed" not in md


# ---- R-83: why it stopped ----


async def stopped(h: Harness, r: dict[str, Any]) -> tuple[str, str]:
    detail = (await h.http.get(f"/api/researches/{r['id']}")).json()
    brief = (await h.http.get(f"/api/researches/{r['id']}/report?format=brief")).text
    return detail["stop_reason"], next(x for x in brief.splitlines() if "Fin de la collecte" in x)


async def test_r83_all_the_passes(h: Harness) -> None:
    reason, told = await stopped(h, await h.research())
    assert reason == "passes" and "2 sur 2" in told


async def test_r83_the_review_finds_it_enough(h: Harness) -> None:
    h.world.enough = True
    reason, told = await stopped(h, await h.research())
    assert reason == "enough" and "1 sur 2" in told


async def test_r83_nothing_new(h: Harness) -> None:
    reason, _ = await stopped(h, await h.research(depth="deep"))
    assert reason == "saturated"


async def test_r83_no_other_query(h: Harness) -> None:
    ask = h.world._gaps
    h.world._gaps = lambda u, s: {**ask(u, s), "queries": []}  # type: ignore[method-assign]
    reason, _ = await stopped(h, await h.research())
    assert reason == "no_query"


@pytest.mark.parametrize("how", ["stopped_by_user", "stopped_too_long", "budget_month"])
async def test_r83_cut_short(h: Harness, monkeypatch: pytest.MonkeyPatch, how: str) -> None:
    async def cut(step: str) -> None:
        if step != "gaps":
            return
        if how == "stopped_by_user":
            h.store.run("UPDATE researches SET finish_early = '1'")
        elif how == "stopped_too_long":
            monkeypatch.setattr("scout.pipeline.MAX_RUN_S", -1)
        else:
            h.store.save_settings({"month_cap_eur": 0.0001})

    h.world.on_llm = cut
    r = await h.research()
    assert (await stopped(h, r))[0] == how and r["status"] == "partial" and r["report"]


async def test_r83_forgotten_when_it_goes_on(h: Harness) -> None:
    h.world.enough = True
    r = await h.research()
    h.store.update(r["id"], status="partial")
    await post(h.http, f"/researches/{r['id']}/resume")
    assert h.store.research(r["id"])["stop_reason"] is None


# ---- R-48: the address of the page itself ----

PAGE = "https://shop.example.com/x200"
BING = base64.urlsafe_b64encode(PAGE.encode()).decode().rstrip("=")


@pytest.mark.parametrize(
    ("url", "target"),
    [
        (PAGE, None),
        ("https://www.google.com/search?q=x", None),
        ("https://notgoogle.com/url?q=https://a.example.com", None),
        (f"https://www.google.com/url?q={PAGE}&sa=U", PAGE),
        (f"https://www.google.co.uk/url?sa=t&url={PAGE}", PAGE),
        ("https://www.google.com/goto?url=CAESrgEBxCJF1xqB_s14", ""),
        (f"https://www.bing.com/ck/a?!&&p=1&u=a1{BING}&ntb=1", PAGE),
        ("https://www.bing.com/ck/a?u=a1zzz", ""),
        ("https://duckduckgo.com/l/?uddg=https%3A%2F%2Fshop.example.com%2Fx200", PAGE),
        ("https://r.search.yahoo.com/_ylt=A/RU=https%3a%2f%2fshop.example.com%2fx200/RK=2/RS=a", PAGE),
        ("https://www.google.com/url?q=javascript:alert(1)", ""),
        ("https://[bad/url?q=x", None),
    ],
)  # fmt: skip
def test_r48_addresses_of_the_engines(url: str, target: str | None) -> None:
    assert redirect_target(url) == target


async def test_r48_google_as_searxng_gives_it_now() -> None:
    data = {"results": [{"url": "http:///url?opi=8&q=CAES", "title": "A"}, {"url": PAGE}]}
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, json=data))
    )
    hits = await SearXNG().search(Service(client, {"url": "http://s.example.test"}), Query("x"))
    assert [h.url for h in hits] == ["https://www.google.com/url?opi=8&q=CAES", PAGE]


class Google(World):
    """One result leads to a page that another engine gives directly, one leads nowhere."""

    status = 302

    def results(self, q: str) -> list[dict[str, Any]]:
        goto = "https://www.google.com/goto?url="
        return [
            {"url": f"{goto}CAESmarket", "title": "Market", "content": "A widget to buy"},
            {"url": f"{goto}CAESlost", "title": "Lost", "content": "A widget somewhere"},
        ]

    def web(self, request: httpx.Request) -> httpx.Response:
        if request.url.host == "www.google.com":
            self.calls.append(("google", request.url.params["url"]))
            if self.status != 302:
                return httpx.Response(self.status)
            if "market" in request.url.params["url"]:
                to = "https://market.example.org/x200?utm_source=g"
                return httpx.Response(302, headers={"location": to})
            return httpx.Response(200, html=page("lost"))
        return super().web(request)


async def through_google(h: Harness, status: int = 302) -> tuple[Google, list[dict[str, Any]]]:
    world = Google()
    world.status = status
    h.services.client = httpx.AsyncClient(transport=httpx.MockTransport(world.service))
    h.services.web = httpx.AsyncClient(
        transport=httpx.MockTransport(world.web), follow_redirects=True
    )
    h.services.llm.client = h.services.client
    h.services.reader.web = h.services.web
    r = await h.research(depth="quick")
    return world, (await h.http.get(f"/api/researches/{r['id']}/sources")).json()


async def test_r48_the_final_address_and_one_source_for_two_paths(h: Harness) -> None:
    _, sources = await through_google(h)
    market = [s for s in sources if "market.example.org" in s["url"]]
    assert len(market) == 1 and sorted(market[0]["engines"]) == ["searxng", "serper_shopping"]
    engine = [s for s in sources if "google.com" in s["url"]]
    assert len(engine) == 1 and engine[0]["flags"] == ["hidden"]  # said, not hidden


async def test_r48_google_that_refuses_is_left_in_peace(h: Harness) -> None:
    world, sources = await through_google(h, 429)
    tries = [c for c in world.calls if c[0] == "google"]
    assert 1 <= len(tries) <= 6 and all("hidden" in s["flags"] for s in sources if "google" in s["url"])  # fmt: skip
    before = len(world.calls)
    assert await h.services.final_address("https://www.google.com/goto?url=CAESx") == ""
    assert len(world.calls) == before


@pytest.mark.parametrize(
    "to", ["http://", "ftp://a.example.com/x", "https://consent.google.com/m?continue=x", "/goto?url=CAES"]
)  # fmt: skip
async def test_r48_never_a_wrong_address(h: Harness, to: str) -> None:
    h.services.web = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(302, headers={"location": to}))
    )
    assert await h.services.final_address("https://www.google.com/goto?url=CAES") == ""


async def test_the_stop_reason_of_older_researches(h: Harness) -> None:
    """The migration reads it in their events, and says nothing when it does not know."""
    from scout.db import MIGRATIONS

    r = await h.research(depth="deep")
    other = await h.research(depth="quick")
    h.store.run("UPDATE researches SET stop_reason = NULL")
    sql = MIGRATIONS[5]
    h.store.run(sql[sql.index("UPDATE researches") : sql.index("-- R-08")])
    assert h.store.research(r["id"])["stop_reason"] == "saturated"
    assert h.store.research(other["id"])["stop_reason"] is None
    assert json.loads(json.dumps(r["warnings"])) == r["warnings"]
