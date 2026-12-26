"""Third review: what a real use would have met first."""

import asyncio
import json
import shutil
import sqlite3
from pathlib import Path
from typing import Any

import httpx
import pytest

from conftest import Harness, Settings
from scout import export
from scout.app import create_app
from scout.domain.clock import absolute, today
from scout.domain.profile import Profile, RecordSpec, for_request
from scout.domain.records import arrange
from scout.domain.urls import site_of
from scout.profiles import builtins
from scout.reader import Reader
from test_guarantees import post


async def test_r51_revoking_stops_all_even_if_one_ends_meanwhile(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    token_id, token = h.store.create_token("agent", "write", None, None)
    gate = asyncio.Event()

    async def hold(_: str) -> None:
        await gate.wait()

    h.world.on_llm = hold
    async with h.client(token) as c:
        ids = [
            (await post(c, "/researches", query="Where is the X200?", profile="best_price")).json()["id"]
            for _ in range(4)
        ]  # fmt: skip
    runner = h.app.state.runner
    real, seen = runner.cancel, []

    async def cancel(research_id: str) -> None:
        seen.append(research_id)
        if len(seen) == 2:
            h.store.update(research_id, status="completed")
        await real(research_id)

    monkeypatch.setattr(runner, "cancel", cancel)
    r = await h.http.delete(f"/api/tokens/{token_id}")
    assert (r.status_code, r.json()) == (200, {"stopped": 3})
    left = {h.store.research(i)["status"] for i in ids}
    assert left == {"cancelled", "completed"}
    gate.set()


async def test_r51_revoking_stops_its_questions(h: Harness) -> None:
    token_id, token = h.store.create_token("agent", "write", None, None)
    async with h.client(token) as c:
        made = await post(c, "/researches", query="Where is the X200?", profile="best_price")
        done = await h.wait(made.json()["id"])
        gate = asyncio.Event()

        async def hold(_: str) -> None:
            await gate.wait()

        h.world.on_llm = hold
        asked = await post(
            c, f"/researches/{done['id']}/questions", question="And in blue?", wait=0
        )
        assert asked.json()["status"] == "pending"
    await h.http.delete(f"/api/tokens/{token_id}")
    assert not h.app.state.runner.asked
    assert h.store.value("SELECT status FROM questions") == "failed"
    gate.set()


async def test_r71_a_new_database_never_replaces_the_copy_of_a_lost_one(
    h: Harness, tmp_path: Path
) -> None:
    await h.research(depth="quick")
    source = h.services.settings.data_dir / "backup"
    h.store.backup(source)
    data = tmp_path / "new"
    (data / "backup").mkdir(parents=True)
    shutil.copy(source / "scout.db", data / "backup" / "scout.db")
    app = create_app(Settings(data_dir=data, secret_key="test", web_dir=data / "none"))
    async with app.router.lifespan_context(app):
        await asyncio.sleep(0.1)
    copies = list((data / "backup").glob("*.db"))
    assert len(copies) == 1 and copies[0].name != "scout.db"
    with sqlite3.connect(copies[0]) as copy:
        assert copy.execute("SELECT count(*) FROM researches").fetchone()[0] == 1


async def many_pains(h: Harness) -> dict[str, Any]:
    real = h.world._read

    def read(user: str, schema: Any) -> Any:
        out = real(user, schema)
        for page in out["pages"]:
            one = page["records"][0]
            page["records"] = [
                {**one, "pain": f"pain {i} {hash(user)}", "quote": None} for i in range(40)
            ]
        return out

    h.world._read = read  # type: ignore[method-assign]
    h.world.chosen = 25
    h.world.results = lambda q: [
        {"url": f"https://h{i}-{abs(hash(q)) % 99}.example.com/x", "title": "t", "content": "c"}
        for i in range(12)
    ]
    return await h.research(profile="pain_points", query="What frustrates craftsmen?")


async def test_r15_every_record_is_grouped_not_the_first_ones(h: Harness) -> None:
    r = await many_pains(h)
    total = h.store.value("SELECT count(*) FROM records WHERE research_id = ?", r["id"])
    grouped = "SELECT count(*) FROM records WHERE research_id = ? AND group_id IS NOT NULL"
    assert total > 300 and h.store.value(grouped, r["id"]) == total
    assert h.store.value("SELECT count(*) FROM groups WHERE research_id = ?", r["id"]) == 1
    prompts = [text for step, text in h.world.prompts if step == "group"]
    assert "Groups already made" not in prompts[0] and "- Stock copied by hand" in prompts[1]
    assert "group_partial" not in {w["code"] for w in r["warnings"]}


async def test_r15_a_partial_grouping_says_so(h: Harness) -> None:
    def refuse(step: str, user: str) -> httpx.Response | None:
        return httpx.Response(400) if "Groups already made" in user else None

    h.world.refuse = refuse
    r = await many_pains(h)
    warning = next(w for w in r["warnings"] if w["code"] == "group_partial")
    assert warning["done"] == 150 < warning["total"]
    report = [text for step, text in h.world.prompts if step == "report"][-1]
    assert f"Counted on 150 items out of {warning['total']}" in report


SHOP = RecordSpec(
    name="x",
    fields=[  # type: ignore[arg-type]
        {"key": "name", "label": "Name", "required": True},
        {"key": "price", "label": "Price", "type": "price"},
        {"key": "shipping", "label": "Shipping", "type": "price"},
        {"key": "total", "label": "Total", "type": "price", "sum_of": ["price", "shipping"]},
        {"key": "currency", "label": "Currency"},
    ],
    key_fields=["name"],
)


def row(number: int, unverified: list[str] | None = None, **data: Any) -> dict[str, Any]:
    empty = {f.key: None for f in SHOP.fields}
    return {"data": {**empty, **data}, "unverified": unverified or [], "source_id": number, "number": number}  # fmt: skip


def test_r12_the_same_records_complete_each_other() -> None:
    [one] = arrange(
        [row(1, name="Notion", currency="USD"),
         row(2, ["price"], name="Notion", price=10.0, currency="EUR"),
         row(3, name="notion", shipping=2.0, currency="EUR")], SHOP,
    )  # fmt: skip
    assert one["data"] == {"name": "Notion", "price": 10, "shipping": 2, "total": 12, "currency": "EUR"}  # fmt: skip
    assert one["number"] == 1 and one["also"] == [2, 3] and one["unverified"] == ["price"]


def test_r12_amounts_of_two_currencies_are_never_mixed() -> None:
    rows = [row(1, name="A", price=10.0, currency="EUR"), row(2, name="A", shipping=5.0, currency="USD")]  # fmt: skip
    [one] = arrange(rows, SHOP)
    assert (
        one["data"]["shipping"] is None and one["data"]["total"] == 10
    )  # R-14: said without shipping
    rows = [row(1, name="A", price=10.0), row(2, name="A", currency="USD")]
    assert arrange(rows, SHOP)[0]["data"]["currency"] is None


async def test_a_project_is_found_whatever_its_case(h: Harness) -> None:
    await h.research(depth="quick", project="Maison")
    r = await h.http.get("/api/researches", params={"project": "maison"})
    assert r.json()["total"] == 1


@pytest.mark.parametrize(
    ("written", "site"),
    [("[reddit.com]", "reddit.com"), ("null", ""), ("a.com, b.com", "a.com"), ("", ""),
     ("https://www.idealo.fr/x", "idealo.fr"), ("site:old.reddit.com/r/x", "old.reddit.com")],
)  # fmt: skip
async def test_a_site_badly_written_never_stops_a_research(
    h: Harness, written: str, site: str
) -> None:
    assert site_of(written) == site
    real = h.world._plan

    def plan(user: str, schema: Any) -> Any:
        out = real(user, schema)
        for q in out["queries"]:
            q["site"] = written
        return out

    h.world._plan = plan  # type: ignore[method-assign]
    r = await h.research(depth="quick")
    assert r["status"] == "completed"
    texts = [q["text"] for q in h.store.all("SELECT text FROM queries WHERE engine = 'searxng'")]
    assert texts and all(t.endswith(f"site:{site}") if site else "site:" not in t for t in texts)


async def test_every_step_knows_the_constraints(h: Harness) -> None:
    await h.research(context="Never on Amazon", profile="pain_points")
    steps = {step: text for step, text in h.world.prompts}
    for step in ("plan", "read", "gaps", "group", "report"):
        assert "Never on Amazon" in steps[step], step


def test_another_country_changes_the_words_and_the_shops() -> None:
    all_profiles = builtins("fr")
    shop, market = all_profiles["best_price"], all_profiles["market"]
    german = for_request(shop, {"country": "de"})
    assert german.languages == ["de", "en"] and german.preferred_domains == []
    assert "g2.com" in for_request(market, {"country": "de"}).preferred_domains
    assert for_request(shop, {"country": "fr"}) == shop
    mine = for_request(shop, {"country": "de", "languages": ["pl"], "sites": ["idealo.de"]})
    assert mine.languages == ["pl"] and mine.preferred_domains == ["idealo.de"]


async def test_a_request_as_agents_write_it(h: Harness) -> None:
    sites = ["https://www.idealo.de/"]
    r = await h.research(depth="quick", country="DE", languages=["DE"], sites=sites)
    profile = Profile.model_validate(h.store.research(r["id"])["profile"])
    assert (profile.country, profile.languages) == ("de", ["de"])
    assert profile.preferred_domains == ["idealo.de"]
    bad = await post(h.http, "/researches", query="Where is it?", sites=["nothing"])
    assert bad.status_code == 422


async def test_a_mark_without_the_reviews_is_the_last_resort() -> None:
    rating = {"@type": "AggregateRating", "ratingValue": "2.1", "reviewCount": "900"}
    data = json.dumps({"@type": "Organization", "name": "Acme", "aggregateRating": rating})
    html = f'<html><script type="application/ld+json">{data}</script><body></body></html>'
    asked: list[str] = []

    def service(name: str) -> None:
        asked.append(name)

    web = httpx.AsyncClient(transport=httpx.MockTransport(lambda _: httpx.Response(200, html=html)))
    page = await Reader(web, service).read("https://reviews.example.com/acme")  # type: ignore[arg-type]
    assert "browserless" in asked and "Rating: 2.1" in page.text


def test_whole_numbers_are_written_whole() -> None:
    spec = RecordSpec(name="x", fields=[{"key": "n", "label": "N", "type": "number"}])  # type: ignore[list-item]
    rows = [
        {"data": {"n": v}, "number": 1, "also": [4], "url": "u"} for v in (1250000.0, 2021.0, 9.5)
    ]
    lines = export.to_csv(rows, spec, "fr").splitlines()[1:]
    assert lines == ["1250000;1 4;u", "2021;1 4;u", "9,5;1 4;u"]


async def test_r70_a_redirection_is_not_a_delivery(h: Harness) -> None:
    h.store.save_settings({"webhook_url": "http://alerts.example.test/x"})
    moved = httpx.Response(308, headers={"location": "https://alerts.example.test/x"})
    h.services.notifier.client = httpx.AsyncClient(transport=httpx.MockTransport(lambda _: moved))
    r = await h.http.post("/api/settings/webhook/test")
    assert (r.status_code, r.json()["detail"]) == (502, "webhook_failed")


async def test_a_watch_without_its_profile_can_be_paused(h: Harness) -> None:
    profile = h.store.profile("best_price")["profile"] | {"name": "Mine"}
    made = (await h.http.post("/api/profiles", json={"profile": profile})).json()
    body = {"name": "W", "every": "day", "hour": 7, "request": {"query": "Where?", "profile": made["id"]}}  # fmt: skip
    watch = (await h.http.post("/api/watches", json=body)).json()
    await h.http.delete(f"/api/profiles/{made['id']}")
    path = f"/api/watches/{watch['id']}"
    assert (await h.http.put(path, json=body)).status_code == 404
    assert (await h.http.put(path, json=body | {"enabled": False})).status_code == 200


async def test_r04_no_cap_chosen_by_the_person_stays_when_scout_chooses(h: Harness) -> None:
    profile = h.store.profile("best_price")["profile"] | {"max_cost_eur": 0.5}
    await h.http.put("/api/profiles/best_price", json={"profile": profile})
    h.world.llm_broken = {"route"}
    made = (await post(h.http, "/researches", query="Where is it?")).json()
    assert (await h.wait(made["id"]))["status"] == "failed"
    h.world.llm_broken = set()
    await post(h.http, f"/researches/{made['id']}/resume", max_cost_eur=None)
    assert (await h.wait(made["id"]))["status"] == "completed"
    assert h.store.research(made["id"])["params"]["max_cost_eur"] is None


@pytest.mark.parametrize(
    ("said", "days"),
    [("3 days ago", 3), ("il y a 2 semaines", 14), ("vor 5 Stunden", 0), ("hace 1 mes", 30),
     ("1 year ago", 365)],
)  # fmt: skip
def test_a_relative_date_becomes_a_date(said: str, days: int) -> None:
    from datetime import date

    assert (today() - date.fromisoformat(absolute(said) or "")).days == pytest.approx(days, abs=1)
    assert absolute("Dec 20, 2026") == "Dec 20, 2026" and absolute("recently") is None


@pytest.mark.parametrize("name", ["not_ready", "model_not_allowed"])
async def test_an_error_code_in_words_is_told(h: Harness, name: str) -> None:
    body = {"error": {"code": name, "message": "no"}}
    h.world.refuse = lambda step, _: httpx.Response(200, json=body)
    r = await h.research(depth="quick")
    assert r["status"] == "failed" and r["error"].startswith("llm_")


def test_the_news_told_by_many_are_one_event() -> None:
    records = builtins("en")["news"].records
    assert records and records.group
