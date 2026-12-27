"""Version 0.2: better choice of the pages, other ways than keywords, a report that is checked."""

import json
import sqlite3
from pathlib import Path
from typing import Any

import httpx
import pytest

from conftest import Harness
from fake import World, page
from scout.db import MIGRATIONS, migrate
from scout.domain.evidence import EXCERPT_TRUST, confidence, only_vendors, same_text, sketch
from scout.domain.passages import best_passages, closest
from scout.domain.profile import Profile
from scout.domain.research import narrower, pick, shortlist, widen
from scout.engines.base import Query, Service
from scout.engines.community import AppStore, StackExchange, stackexchange_thread
from scout.engines.papers import Citations, paper_id
from scout.engines.registry import ENGINES, INTERNAL
from scout.engines.web import Serper
from scout.pipeline import is_before
from scout.profiles import builtins
from scout.reader import extract_html
from test_guarantees import post


def service(answer: Any, **config: str) -> Service:
    return Service(httpx.AsyncClient(transport=httpx.MockTransport(answer)), config)


def profile(**changes: Any) -> Profile:
    base = builtins("fr")["general"].model_dump()
    return Profile.model_validate({**base, **changes})


# ---- choice of the pages ----


def result(i: int, site: str = "", **changes: Any) -> dict[str, Any]:
    url = f"https://{site or f's{i}.example.com'}/{i}"
    return {"id": i, "url": url, "score": 0, "hits": 1, "content": None, "snippet": "Some words", "shown": 0, "flags": "[]",
            "engines": '["searxng"]', **changes}  # fmt: skip


def test_r37_every_query_has_its_place() -> None:
    popular = [result(i, hits=3) for i in range(1, 11)]
    odd = [result(i) for i in range(11, 21)]
    found_by = {**{i: [1, 2] for i in range(1, 11)}, **{i: [3] for i in range(11, 21)}}
    first = [c["id"] for c in shortlist([*popular, *odd], found_by, profile(), 9)]
    assert sum(i > 10 for i in first) == 3  # one query in three, a third of the places
    assert len(set(first)) == 9


def test_r37_what_was_turned_down_comes_last() -> None:
    rows = [result(1, hits=5, shown=1), result(2), result(3)]
    assert [c["id"] for c in shortlist(rows, {1: [1], 2: [2], 3: [2]}, profile())] == [2, 3, 1]


def test_an_old_page_and_a_site_that_refuses_come_after() -> None:
    rows = [result(1, flags='["old"]'), result(2, flags='["unreadable"]'), result(3, score=9)]
    assert shortlist(rows, {}, profile())[0]["id"] == 3
    assert is_before("2024", "2025-03-01") and not is_before("2024", "2024-06-01")
    assert is_before("2024-05-01", "2024-06-01") and not is_before(None, "2024-06-01")


def test_a_title_alone_comes_after_what_can_be_read() -> None:
    rows = [
        result(1, snippet="", hits=2),
        result(2, score=5),
        result(3, snippet="", engines='["link"]'),
    ]
    assert [c["id"] for c in shortlist(rows, {}, profile())] == [3, 1, 2]
    rows[0]["hits"] = 1
    assert [c["id"] for c in shortlist(rows, {}, profile())] == [3, 2, 1]


async def test_a_page_forgotten_by_the_model_is_read_again(h: Harness) -> None:
    real = h.world._read

    def read(user: str, schema: Any) -> Any:
        pages = real(user, schema)["pages"]
        return {"pages": pages[:1]}

    def plan(user: str, schema: Any) -> Any:
        one = {"engine": "openalex", "text": "widget", "site": None, "language": "en", "angle": "Papers"}  # fmt: skip
        return {**plan_before(user, schema), "queries": [one]}

    plan_before, h.world._plan = h.world._plan, plan  # type: ignore[method-assign]
    h.world._read = read  # type: ignore[method-assign]
    papers = [work(i, f"Paper {i}") for i in range(4)]

    async def route(q: httpx.Request) -> httpx.Response:
        if q.url.host == "api.openalex.org":
            return httpx.Response(200, json={"results": papers})
        return await h.world.service(q)

    h.services.client = httpx.AsyncClient(transport=httpx.MockTransport(route))
    h.services.llm.client = h.services.client
    r = await h.research(profile="academic", depth="quick")
    failed = h.store.value(
        "SELECT count(*) FROM sources WHERE research_id = ? AND reason = 'analysis'", r["id"]
    )
    read_papers = h.store.value("SELECT count(*) FROM sources WHERE url LIKE '%doi.org/10.1/%' AND status = 'used'")  # fmt: skip
    assert failed == 0 and read_papers == 4


def test_r32_a_preferred_site_leaves_half_of_the_room() -> None:
    p = profile(preferred_domains=["good.example"])
    good = [result(i, "good.example") for i in range(20)]
    other = [result(i) for i in range(30, 50)]
    chosen = pick([*good, *other], 10, p)
    assert sum("good.example" in c["url"] for c in chosen) == 5
    assert len(pick(good, 10, p)) == 10  # nobody else waits


def test_r32_r47_citations_and_links_have_their_share() -> None:
    papers = [result(i, engines='["citations"]', content="x") for i in range(20)]
    links = [result(i, engines='["link"]') for i in range(20, 40)]
    web = [result(i) for i in range(40, 60)]
    chosen = pick([*papers, *links, *web], 12, profile())
    ways = [json.loads(c["engines"])[0] for c in chosen]
    assert (ways.count("citations"), ways.count("link"), ways.count("searxng")) == (6, 3, 3)


async def test_the_second_pass_knows_what_is_missing(h: Harness) -> None:
    p = h.store.profile("best_price")["profile"]
    await h.http.put("/api/profiles/best_price", json={"profile": {**p, "pages": 2}})
    h.world.chosen = 2
    await h.research()
    selects = [text for step, text in h.world.prompts if step == "select"]
    assert "STILL MISSING" not in selects[0] and "Looked for: Offers" in selects[0]
    assert "STILL MISSING" in selects[1] and "- Refurbished offers" in selects[1]
    assert "already turned down once" in selects[1]
    reads = [text for step, text in h.world.prompts if step == "read"]
    assert "STILL MISSING" not in reads[0] and "- Refurbished offers" in reads[-1]


# ---- queries ----


def test_r44_widen() -> None:
    assert widen('"dyson v15" pas cher site:a.com') == "dyson v15 cher"
    assert (
        widen("how do craftsmen handle stock copying every evening") == "craftsmen copying evening"
    )
    assert widen("TVA") == "TVA"


async def test_r44_an_empty_query_is_made_again_once(h: Harness) -> None:
    real = h.world.results
    h.world.results = lambda q: [] if len(q.split()) > 3 else real(q)  # type: ignore[method-assign]
    r = await h.research()
    d = (await h.http.get(f"/api/researches/{r['id']}")).json()
    q = next(q for q in d["queries"] if q["engine"] == "searxng")
    assert q["text"] == "Widget X200 price searxng" and q["widened"] == "Widget price searxng"
    assert q["results"] == 3 and d["method"]["widened"] == 2
    gaps = next(text for step, text in h.world.prompts if step == "gaps")
    assert "nothing; « Widget price searxng » brought 3 results, 3 useful" in gaps


async def test_r44_the_site_is_dropped_too(h: Harness) -> None:
    real, plan = h.world.results, h.world._plan
    h.world.results = lambda q: [] if "site:" in q else real(q)  # type: ignore[method-assign]

    def one(user: str, schema: Any) -> Any:
        query = {"engine": "searxng", "text": "widget price", "site": "none.example", "language": "en", "angle": "x"}  # fmt: skip
        return {**plan(user, schema), "queries": [query]}

    h.world._plan = one  # type: ignore[method-assign]
    r = await h.research(depth="quick")
    row = h.store.one("SELECT widened, results FROM queries WHERE research_id = ?", r["id"])
    assert row == {"widened": "widget price", "results": 3}


async def test_the_review_sees_what_each_query_brought(h: Harness) -> None:
    await h.research()
    gaps = next(text for step, text in h.world.prompts if step == "gaps")
    assert "searxng: Widget X200 price searxng -> 3 results, 3 useful" in gaps
    assert "1. Which shops sell it? (4)" in gaps


def test_less_queries_once_the_target_is_known() -> None:
    assert narrower(12, profile()) == 6 and narrower(12, profile(lateral=True)) == 12


async def test_first_look_feeds_the_plan(h: Harness) -> None:
    r = await h.research(profile="general")
    steps = [step for step, _ in h.world.prompts]
    assert steps[:2] == ["look", "plan"]
    plan = h.world.prompts[1][1]
    assert "A FIRST LOOK" in plan and "Widget X200 fast-shop.example.com" in plan
    assert plan.index("<data-") < plan.index("Widget X200 fast-shop.example.com")
    # Its queries are part of the volume, not beside it.
    assert "Write at most 6 queries" in plan  # 8 of the profile, 2 already made
    assert r["status"] == "completed"
    before = len([s for s in steps if s == "look"])
    assert before == 1


async def test_a_failed_first_look_never_stops_a_research(h: Harness) -> None:
    h.world.llm_broken = {"look"}
    assert (await h.research(profile="general"))["status"] == "completed"


async def test_suggestions_of_the_engine_are_kept() -> None:
    data = {
        "organic": [{"link": "https://a.example", "title": "A"}],
        "peopleAlsoAsk": [{"question": "Is it &amp; good?"}],
        "relatedSearches": [{"query": "widget x300"}],
    }
    hits = await Serper().search(service(lambda _: httpx.Response(200, json=data), api_key="k"), Query("x"))  # fmt: skip
    assert hits.related == ["Is it & good?", "widget x300"]  # type: ignore[attr-defined]


# ---- when to stop ----


async def test_r38_enough_is_refused_once_for_an_empty_question(h: Harness) -> None:
    h.world.enough, h.world.answers = True, [1]
    r = await h.research()
    assert r["iteration"] == 2
    d = (await h.http.get(f"/api/researches/{r['id']}")).json()
    assert [c["sources"] for c in d["method"]["coverage"]] == [5, 0]
    r = await h.research(depth="deep")  # three passes possible: refused once, not twice
    assert r["iteration"] == 2


async def test_r38_a_pass_without_anything_new_is_the_last(h: Harness) -> None:
    r = await h.research(depth="deep")
    codes = [e["code"] for e in h.store.all("SELECT code FROM events WHERE research_id = ?", r["id"])]  # fmt: skip
    assert r["iteration"] == 2 and "saturated" in codes  # a single new shop in the second pass


async def test_a_question_found_on_the_way_is_added_at_the_end(h: Harness) -> None:
    real = h.world._gaps

    def gaps(user: str, schema: Any) -> Any:
        return {**real(user, schema), "new_questions": ["Is it sold second-hand?"]}

    h.world._gaps = gaps  # type: ignore[method-assign]
    r = await h.research()
    assert r["plan"]["sub_questions"][2:] == ["Is it sold second-hand?"]


# ---- reading ----


def test_r42_acronyms_count() -> None:
    filler = "\n".join(f"Paragraph {i} about nothing at all. " * 10 for i in range(200))
    text = f"{filler}\nPTZ: maximum for DPE F, TVA 5.5 %.\n{filler}"
    assert "PTZ: maximum" in best_passages(text, "Le PTZ et le DPE", 12000)[0]
    assert "PTZ: maximum" in closest(text, "PTZ with a DPE")


async def test_r16_a_fact_needs_its_words_in_the_page(h: Harness) -> None:
    r = await h.research(depth="quick")
    sources = (await h.http.get(f"/api/researches/{r['id']}/sources")).json()
    s = next(s for s in sources if s["domain"] == "fast-shop.example.com")
    assert [f["text"] for f in s["facts"]] == ["It is delivered in 2 days."]
    report = next(text for step, text in h.world.prompts if step == "report")
    assert "fact: It is delivered in 2 days. « delivered in 2 days »" in report
    assert "It flies" not in report


async def test_r45_a_blocked_page_leaves_its_excerpt(h: Harness) -> None:
    long = "Delivered in 2 days. " * 10
    h.world.results = lambda q: [  # type: ignore[method-assign]
        {"url": "https://walled.example.com/x", "title": "Walled", "content": long}
    ]
    h.world.web = lambda q: httpx.Response(403)  # type: ignore[method-assign]
    h.services.web = httpx.AsyncClient(transport=httpx.MockTransport(h.world.web))
    h.services.reader.web = h.services.web
    r = await h.research()
    s = next(
        s for s in (await h.http.get(f"/api/researches/{r['id']}/sources")).json()
        if s["domain"] == "walled.example.com"
    )  # fmt: skip
    assert (s["status"], s["partial"], s["trust"]) == ("used", "snippet", EXCERPT_TRUST)
    md = (await h.http.get(f"/api/researches/{r['id']}/report")).text
    assert "extrait du moteur seulement" in md


async def test_r46_a_site_that_refuses_is_left_alone(h: Harness) -> None:
    s = h.services
    for _ in range(2):
        s.read_result("https://wall.example.com/a", "blocked")
    s.read_result("https://wall.example.com/a", "timeout")  # a breakdown is not a refusal
    assert s.unreadable() == set()
    s.read_result("https://wall.example.com/b", "blocked")
    assert s.unreadable() == {"wall.example.com"}
    h.store.run("UPDATE unreadable SET at = at - 31 * 86400")
    assert s.unreadable() == set()
    s.read_result("https://wall.example.com/b", "blocked")  # counted from the start again
    assert s.unreadable() == set()
    s.read_result("https://wall.example.com/b", "")
    assert h.store.value("SELECT count(*) FROM unreadable") == 0


async def test_r46_no_request_to_a_site_that_refuses(h: Harness) -> None:
    for _ in range(3):
        h.services.read_result("https://cheap-shop.example.com/", "blocked")
    await h.research(depth="quick")
    assert ("web", "cheap-shop.example.com") not in h.world.calls
    given = "https://cheap-shop.example.com/x200"
    await h.research(depth="quick", urls=[given])  # the requester insists
    assert ("web", "cheap-shop.example.com") in h.world.calls


async def test_r47_the_primary_source_is_followed(h: Harness, world: World) -> None:
    link = '<p>See <a href="https://study.example.org/full">the original study of 2025</a></p>'
    real = world.web
    h.services.web = h.services.reader.web = httpx.AsyncClient(
        transport=httpx.MockTransport(
            lambda q: httpx.Response(200, html=page("fast-shop.example.com").replace("</article>", f"{link}</article>"))
            if "fast-shop" in q.url.host else real(q)
        )
    )  # fmt: skip
    asked: list[tuple[str, bool]] = []
    read = h.services.reader.read

    async def spy(url: str, browser: bool = True) -> Any:
        asked.append((url, browser))
        return await read(url, browser)

    h.services.reader.read = spy  # type: ignore[method-assign]
    r = await h.research(profile="general")
    assert ("https://study.example.org/full", False) in asked
    row = h.store.one("SELECT * FROM sources WHERE url LIKE '%study.example.org%'")
    assert row and row["engines"] == '["link"]' and row["iteration"] == 2
    assert "cited by fast-shop.example.com" in row["angle"] and r["status"] == "completed"
    # Without another pass to open them, links are not even shown to the reader.
    h.world.prompts.clear()
    await h.research(profile="general", depth="quick")
    assert not any("LINKS OF THE PAGE" in t for s, t in h.world.prompts if s == "read")


def test_links_go_to_other_sites() -> None:
    html = """<html><body><a href="/here">another page of the site</a><a href="mailto:a@b.c">write to us now</a>
    <a href="https://other.example/x">the study of the university</a><a href="https://other.example/y">more</a></body></html>"""
    links = extract_html(html, "https://site.example/a").links
    assert links == [["the study of the university", "https://other.example/x"]]


# ---- what a statement is worth ----


ARTICLE = " ".join(f"word{i} thing{i % 7}" for i in range(150))


def test_r17_copies() -> None:
    a = sketch(ARTICLE)
    assert same_text(a, sketch(f"Published by us. {ARTICLE} Subscribe now to our letter."))
    assert not same_text(a, sketch(" ".join(f"other{i} matter{i % 5}" for i in range(150))))
    assert sketch("Too short to be compared.") == [] and not same_text([], [])


async def test_r17_a_copy_is_not_a_second_source(h: Harness) -> None:
    body = f"<html><body><article><p>{ARTICLE}</p></article></body></html>"
    h.services.web = h.services.reader.web = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, html=body))
    )
    h.store.save_connector("serper", False, {}, 0)
    r = await h.research(depth="quick", profile="general")
    d = (await h.http.get(f"/api/researches/{r['id']}")).json()
    assert d["method"]["used"] == 3 and d["method"]["copies"] == 2
    assert d["method"]["coverage"][0]["sources"] == 1
    report = next(text for step, text in h.world.prompts if step == "report")
    assert "same text as [1]" in report


async def test_excerpts_are_read_together(h: Harness) -> None:
    h.world.results = lambda q: [  # type: ignore[method-assign]
        {
            "url": f"https://walled{i}.example.com/x",
            "title": f"W{i}",
            "content": f"Delivered in 2 days, shop {i}. " * 4,
        }
        for i in range(8)
    ]
    h.world.chosen = 25
    h.store.save_connector("serper", False, {}, 0)
    h.services.web = h.services.reader.web = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(403))
    )
    r = await h.research(depth="quick")
    rows = h.store.all("SELECT status, partial FROM sources WHERE research_id = ?", r["id"])
    assert [(x["status"], x["partial"]) for x in rows if x["status"] != "found"] == [("used", "snippet")] * 8  # fmt: skip
    assert [s for s, _ in h.world.prompts].count("read") == 2


async def test_an_excerpt_among_long_pages(h: Harness) -> None:
    body = f"<html><body><article><p>{ARTICLE}</p></article></body></html>"
    h.world.results = lambda q: [  # type: ignore[method-assign]
        {
            "url": f"https://{site}.example.com/x",
            "title": site,
            "content": "Delivered in 2 days. " * 9,
        }
        for site in ("long", "walled", "other")
    ]

    def web(q: httpx.Request) -> httpx.Response:
        # The archive refuses too.
        read = q.url.host in ("long.example.com", "other.example.com")
        return httpx.Response(200, html=body) if read else httpx.Response(403)

    h.services.web = h.services.reader.web = httpx.AsyncClient(transport=httpx.MockTransport(web))
    r = await h.research(depth="quick")
    assert r["status"] == "completed"
    rows = h.store.all("SELECT sketch, partial, copy_of FROM sources WHERE status = 'used'")
    assert [(x["sketch"], x["copy_of"]) for x in rows if x["partial"] == "snippet"] == [
        ("[]", None)
    ]


def source(number: int = 1, trust: int = 80, kind: str = "press", **changes: Any) -> dict[str, Any]:
    return {"number": number, "trust": trust, "kind": kind, "partial": None, "copy_of": None,
            "flags": "[]", **changes}  # fmt: skip


@pytest.mark.parametrize(
    ("said", "sources", "check", "expected"),
    [
        ("high", [source(1), source(2)], "supported", "high"),
        ("high", [source(1), source(2, copy_of=1)], None, "medium"),
        ("high", [source(kind="official")], None, "high"),  # the text of a law needs no second one
        ("high", [source(kind="official", trust=50)], None, "medium"),
        ("high", [source(partial="snippet"), source(2, partial="snippet")], None, "low"),
        ("high", [source(1), source(2)], "partly", "medium"),
        ("high", [source(1), source(2)], "unsupported", "low"),
        ("low", [source(1), source(2)], "supported", "low"),  # a ceiling, never a floor
        ("high", [source(kind="study", flags='["retracted"]')], None, "low"),
    ],
)
def test_r35_confidence(said: str, sources: Any, check: str | None, expected: str) -> None:
    assert confidence(said, sources, check) == expected


def test_r39_only_vendors() -> None:
    assert only_vendors([source(kind="vendor")]) and not only_vendors([])
    assert not only_vendors([source(kind="vendor"), source(2)])


async def test_r36_the_report_is_compared_with_its_sources(h: Harness) -> None:
    h.world.verdicts = {2: "unsupported", 1: "unsupported"}
    r = await h.research()
    first, second = r["report"]["findings"]
    assert (first["check"], first["confidence"]) == ("unsupported", "low")
    assert first["check_reason"] == "It says less."
    assert (second["check"], second["confidence"]) == ("supported", "medium")
    assert r["status"] == "completed"  # marked, not removed
    assert {"code": "findings_doubtful", "count": 1} in r["warnings"]
    assert {"code": "answer_doubtful"} in r["warnings"]
    text = next(text for step, text in h.world.prompts if step == "verify")
    assert "=== STATEMENT 1 ===\nThe best offer" in text and "delivered in 2 days" in text
    assert "[1] " in text and "Price: " in text  # the page itself, not only the summary
    md = (await h.http.get(f"/api/researches/{r['id']}/report")).text
    assert "non confirmé par ses sources" in md and "## Méthode" in md


async def test_r36_a_failed_check_never_costs_the_report(h: Harness) -> None:
    h.world.llm_broken = {"verify"}
    r = await h.research()
    assert r["status"] == "completed" and r["report"]["findings"][0]["check"] is None
    assert any(w["code"] == "verify_failed" for w in r["warnings"])


async def test_r40_a_restart_during_the_check_does_not_write_the_report_again(h: Harness) -> None:
    r = await h.research()
    h.store.update(r["id"], status="queued", stage="verify")
    before = len(h.world.prompts)
    h.app.state.runner.wake()
    assert (await h.wait(r["id"]))["status"] == "completed"
    assert [s for s, _ in h.world.prompts[before:]] == ["verify"]


async def test_no_check_when_the_profile_says_so(h: Harness) -> None:
    p = h.store.profile("best_price")["profile"]
    await h.http.put("/api/profiles/best_price", json={"profile": {**p, "verify": False}})
    await h.research()
    assert "verify" not in [s for s, _ in h.world.prompts]


async def test_r33_only_the_sources_shown_may_be_cited(h: Harness, monkeypatch: Any) -> None:
    from scout import pipeline

    real = pipeline.sources_digest
    monkeypatch.setattr(pipeline, "sources_digest", lambda s, i, _: real(s, i, 500))
    r = await h.research()
    left = next(w for w in r["warnings"] if w["code"] == "sources_left_out")
    shown = {n for f in r["report"]["findings"] for n in f["sources"]}
    assert left["count"] == 5 - len(shown) and len(shown) < 3


async def test_when_room_lacks_every_question_keeps_a_source(h: Harness) -> None:
    from scout.pipeline import sources_digest

    r = await h.research()
    rows = h.store.all("SELECT id FROM sources WHERE status = 'used' ORDER BY number")
    for i, row in enumerate(rows):
        h.store.run(
            "UPDATE sources SET answers = ?, relevance = ? WHERE id = ?",
            "[2]" if i == 0 else "[1]", 40 if i == 0 else 90, row["id"],
        )  # fmt: skip
    _, shown = sources_digest(h.store, r["id"], 900)
    assert 1 in shown and len(shown) < len(rows)


# ---- papers ----


def test_paper_id() -> None:
    assert paper_id("https://doi.org/10.1000/ABC") == "doi:10.1000/abc"
    assert paper_id("https://arxiv.org/abs/2402.14207v2") == "doi:10.48550/arxiv.2402.14207"
    assert paper_id("https://openalex.org/W12") == "openalex:W12"
    assert paper_id("https://example.com/10.1/x") == ""


def work(i: int, title: str, abstract: bool = True, **changes: Any) -> dict[str, Any]:
    return {
        "id": f"https://openalex.org/W{i}", "doi": f"https://doi.org/10.1/{i}", "title": title,
        "publication_year": 2020, "cited_by_count": 5, "authorships": [],
        "abstract_inverted_index": {"Some": [0], "words": [1]} if abstract else None, **changes,
    }  # fmt: skip


def openalex(request: httpx.Request) -> httpx.Response:
    p = request.url.params
    what = p.get("filter", "")
    if p["select"] == "id,referenced_works":
        refs = [["W10", "W11"], ["W10", "W12"]]
        found = [
            {"id": f"https://openalex.org/W{i}", "referenced_works": [f"https://openalex.org/{x}" for x in r]}
            for i, r in enumerate(refs, 1)
        ]  # fmt: skip
    elif what.startswith("openalex:"):
        found = [
            work(12, "A scale of mood"),
            work(10, "Shared by both"),
            work(11, "No text", False),
        ]
    elif what.startswith("cites:"):
        found = [work(20, "Newer work on widgets", is_retracted=True), work(1, "A seed")]
    else:
        found = [work(1, "Widgets in the workshop"), work(2, "Widgets again")]
    return httpx.Response(200, json={"results": found})


async def test_citations_go_back_and_ahead() -> None:
    query = Query("doi:10.1/1 doi:10.1/2", about="widgets in the workshop", limit=10)
    hits = await Citations().search(service(openalex), query)
    # Shared by both first, then what cites them; neither the seeds nor what cannot be read.
    assert [h.title for h in hits] == ["Shared by both", "Newer work on widgets", "A scale of mood"]
    assert hits[1].retracted and "citations" in INTERNAL and "citations" not in ENGINES


async def test_citations_are_followed_once(h: Harness) -> None:
    old = h.services.client

    async def route(q: httpx.Request) -> httpx.Response:
        return openalex(q) if q.url.host == "api.openalex.org" else await h.world.service(q)

    h.services.client = httpx.AsyncClient(transport=httpx.MockTransport(route))
    h.services.llm.client = h.services.client
    for off in ("serper", "searxng", "semanticscholar", "europepmc", "arxiv", "crossref"):
        h.store.save_connector(off, False, {}, 0)
    real = h.world._plan

    def plan(user: str, schema: Any) -> Any:
        one = {"engine": "openalex", "text": "widget", "site": None, "language": "en", "angle": "Papers"}  # fmt: skip
        return {**real(user, schema), "queries": [one]}

    h.world._plan = plan  # type: ignore[method-assign]
    h.world.enough = True  # the first pass never closes a research that may follow citations
    r = await h.research(profile="academic", depth="deep")
    d = (await h.http.get(f"/api/researches/{r['id']}")).json()
    lines = [q for q in d["queries"] if q["engine"] == "citations"]
    assert len(lines) == 1 and lines[0]["iteration"] == 2 and lines[0]["results"] == 3
    sources = (await h.http.get(f"/api/researches/{r['id']}/sources")).json()
    assert any(s["flags"] == ["retracted"] for s in sources)
    report = next(text for step, text in h.world.prompts if step == "report")
    assert "MARKED AS RETRACTED" in report
    await old.aclose()


# ---- communities ----


async def test_stack_exchange_is_a_network() -> None:
    asked: list[str] = []

    def answer(q: httpx.Request) -> httpx.Response:
        asked.append(q.url.params["site"])
        item = {"link": "https://money.stackexchange.com/questions/1/x", "title": "T", "body": "<p>B</p>",
                "score": 3, "answer_id": 1, "is_accepted": True}  # fmt: skip
        return httpx.Response(200, json={"items": [item]})

    s = service(answer)
    await StackExchange().search(s, Query("late payment", site="money.stackexchange.com"))
    await StackExchange().search(s, Query("late payment", site="reddit.com"))
    text = await stackexchange_thread(s, "https://money.stackexchange.com/questions/1/x")
    assert asked == ["money.stackexchange.com", "stackoverflow", *["money.stackexchange.com"] * 2]
    assert text and "Question on money.stackexchange.com" in text and "accepted" in text


async def test_low_marks_come_first_and_it_is_said() -> None:
    def answer(q: httpx.Request) -> httpx.Response:
        if q.url.path == "/search":
            app = {"trackName": "App", "trackId": 1, "averageUserRating": 4.8}
            return httpx.Response(200, json={"results": [app]})
        number = int(q.url.path.split("page=")[1].split("/")[0])
        entries = [
            {"im:rating": {"label": "2" if i == 49 else "5"}, "im:version": {"label": "1"},
             "updated": {"label": "2026-12-01T"}, "title": {"label": f"p{number}"}, "content": {"label": "text"}}
            for i in range(50 if number < 3 else 10)
        ]  # fmt: skip
        return httpx.Response(200, json={"feed": {"entry": entries}})

    [hit] = await AppStore().search(service(answer), Query("app"))
    text = hit.content or ""
    assert "the 110 most recent ones, 2 of them with 1 to 3 stars" in text
    assert text.index("[2/5") < text.index("[5/5")


# ---- an existing database ----


async def test_the_database_of_the_first_version_is_brought_up_to_date(tmp_path: Path) -> None:
    path = tmp_path / "scout.db"
    with sqlite3.connect(path) as old:
        old.executescript(MIGRATIONS[0] + "PRAGMA user_version = 1;")
        data = builtins("fr")["general"].model_dump_json(
            exclude={"look_first", "citations", "links", "verify"}
        )
        old.execute("INSERT INTO profiles (id, data, updated_at) VALUES ('mine', ?, 0)", (data,))
    assert migrate(path) is False and migrate(path) is False
    with sqlite3.connect(path) as new:
        assert new.execute("PRAGMA user_version").fetchone()[0] == len(MIGRATIONS)
        kept = Profile.model_validate_json(new.execute("SELECT data FROM profiles").fetchone()[0])
    assert kept.verify and not kept.citations


async def test_a_report_of_the_first_version_is_still_read(h: Harness) -> None:
    r = await h.research(depth="quick")
    old = {k: v for k, v in r["report"].items() if not k.startswith("answer_")}
    old["findings"] = [
        {k: f[k] for k in ("text", "confidence", "sources")} for f in old["findings"]
    ]
    h.store.update(r["id"], report=old)
    h.store.run("UPDATE sources SET kind = 'fiche produit', facts = '[]', answers = '[]'")
    for path in ("", "/report", "/report?format=json", "/sources"):
        assert (await h.http.get(f"/api/researches/{r['id']}{path}")).status_code == 200


async def test_web_text_is_fenced_in_the_new_steps(h: Harness) -> None:
    await h.research(profile="general")
    for step, text in h.world.prompts:
        if step in ("plan", "select", "verify", "gaps"):
            assert "Widget X200 fast-shop" not in text[: text.index("<data-")], step
    out = await post(h.http, "/search", query="x", engines=["citations"])
    assert out.status_code == 422
