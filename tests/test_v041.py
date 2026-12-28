"""What a model or a service answers wrongly: said as it is, and nothing good is lost with it."""

import json
import ssl
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
import pytest

from conftest import Harness
from scout.domain.calls import is_down
from scout.domain.errors import EngineError, LLMError
from scout.engines.base import call
from scout.llm import LLM, STR, Model, Usage, arr, obj, tidy
from scout.net import service_client
from scout.prompts import GROUP_SCHEMA, VERIFY_SCHEMA

Reply = Callable[[int, dict[str, Any]], httpx.Response]


def said(content: str | None, finish: str = "stop", **message: Any) -> httpx.Response:
    choice = {"message": {"content": content, **message}, "finish_reason": finish}
    usage = {"prompt_tokens": 10, "completion_tokens": 5}
    return httpx.Response(200, json={"choices": [choice], "usage": usage})


async def asked(
    reply: Reply, schema: dict[str, Any], partial: bool = False
) -> tuple[Any, list[dict[str, Any]], list[Usage]]:
    """The answer or the error, the requests sent, the calls recorded."""
    import asyncio

    bodies: list[dict[str, Any]] = []
    seen: list[Usage] = []

    def handle(request: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(request.content))
        return reply(len(bodies), bodies[-1])

    model = Model("P", "http://llm.example.test/v1", "k", "m", 1, 1, False, 30, asyncio.Semaphore(1), 1.0)  # fmt: skip
    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        try:
            out: Any = await LLM(client, 0).ask(
                model, "system", "user", schema, 1000, seen.append, partial=partial
            )
        except LLMError as e:
            out = e
    return out, bodies, seen


# ---- answers of the models ----


@pytest.mark.parametrize(
    "reply",
    [said(None, refusal="I will not do that."), said("", "content_filter")],
    ids=["refusal", "content_filter"],
)
async def test_r23_a_refusal_is_said_and_not_asked_again(reply: httpx.Response) -> None:
    out, bodies, seen = await asked(lambda n, b: reply, VERIFY_SCHEMA)
    assert isinstance(out, LLMError) and out.code == "llm_declined"
    assert len(bodies) == 1 and not out.fatal and not is_down(out)
    assert [u.error for u in seen] == ["llm_declined"] and seen[0].input_tokens == 10


async def test_r20_the_model_sees_the_answer_it_must_correct() -> None:
    good = json.dumps({"checks": []})
    out, bodies, _ = await asked(
        lambda n, b: said('{"verdict": 3}' if n == 1 else good), VERIFY_SCHEMA
    )
    assert out == {"checks": []}
    assert [m["role"] for m in bodies[1]["messages"]] == ["system", "user", "assistant", "user"]
    assert bodies[1]["messages"][2]["content"] == '{"verdict": 3}'


async def test_r22_an_answer_cut_twice_gets_a_last_try() -> None:
    out, bodies, _ = await asked(
        lambda n, b: said('{"checks": [', "length") if n < 3 else said('{"checks": []}'),
        VERIFY_SCHEMA,
    )
    assert out == {"checks": []}
    assert [b["max_tokens"] for b in bodies] == [1000, 2000, 4000]
    out, bodies, _ = await asked(lambda n, b: said('{"checks": [', "length"), VERIFY_SCHEMA)
    assert (out.code, out.detail, len(bodies)) == ("llm_bad_answer", "cut before the end", 3)


def test_r24_harmless_differences_are_put_right() -> None:
    """The list alone, a number in quotes, a capital, an explanation left out, a key too many."""
    given = [{"statement": "1", "verdict": "Supported"},
             {"statement": 2, "verdict": "partly", "reason": None, "note": "x"}]  # fmt: skip
    assert tidy(given, VERIFY_SCHEMA) == {"checks": [
        {"statement": 1, "verdict": "supported", "reason": ""},
        {"statement": 2, "verdict": "partly", "reason": ""},
    ]}  # fmt: skip


def test_r24_what_is_missing_is_never_invented() -> None:
    schema = obj(answer=STR, findings=arr(obj(text=STR)))
    assert tidy({"findings": [{}]}, schema) == {"findings": [{}]}
    assert tidy({"checks": [{"statement": True, "verdict": "maybe"}]}, VERIFY_SCHEMA) == {
        "checks": [{"statement": True, "verdict": "maybe", "reason": ""}]
    }


async def test_r24_one_bad_item_does_not_lose_the_others() -> None:
    good = {"title": "A", "summary": "B", "items": [1, 2]}
    answer = json.dumps({"groups": [good, {"title": "C", "summary": "D", "items": ["two"]}]})
    out, bodies, _ = await asked(lambda n, b: said(answer), GROUP_SCHEMA, partial=True)
    assert out == {"groups": [good]} and len(bodies) == 2  # asked again first
    out, _, _ = await asked(lambda n, b: said(answer), GROUP_SCHEMA)
    assert out.code == "llm_bad_answer"  # where a part would pass for the whole
    bad = json.dumps({"groups": [{"title": "C"}]})
    out, _, _ = await asked(lambda n, b: said(bad), GROUP_SCHEMA, partial=True)
    assert out.code == "llm_bad_answer"  # nothing left: a failure, not an empty result


# ---- in a research ----


async def test_r36_a_check_that_misses_a_finding_says_so(h: Harness) -> None:
    def refuse(step: str, _: str) -> httpx.Response | None:
        checks = [{"statement": 1, "verdict": "supported", "reason": ""},
                  {"statement": 2, "verdict": "supported", "reason": ""},
                  {"statement": 3, "verdict": "I do not know", "reason": ""}]  # fmt: skip
        return said(json.dumps({"checks": checks})) if step == "verify" else None

    h.world.refuse = refuse
    r = await h.research()
    assert [f["check"] for f in r["report"]["findings"]] == ["supported", None]
    assert {"code": "verify_partial", "done": 1, "total": 2} in r["warnings"]


async def test_r23_a_page_that_the_model_refuses_does_not_lose_its_neighbours(h: Harness) -> None:
    def refuse(step: str, user: str) -> httpx.Response | None:
        bad = step == "read" and "cheap-shop" in user
        return said(None, refusal="No.") if bad else None

    h.world.refuse = refuse
    r = await h.research()
    assert r["report"] and h.store.value(
        "SELECT count(*) FROM sources WHERE research_id = ? AND status = 'used'", r["id"]
    )
    assert any(w["code"] == "analysis_failed" and w["error"] == "llm_declined" for w in r["warnings"])  # fmt: skip


@pytest.mark.parametrize(("step", "code"), [("group", "group_failed"), ("verify", "verify_failed")])
async def test_r25_a_warning_says_why(h: Harness, step: str, code: str) -> None:
    h.world.llm_broken = {step}
    r = await h.research(profile="pain_points")
    warning = next(w for w in r["warnings"] if w["code"] == code)
    assert warning["error"] == "llm_bad_answer" and "no JSON" in warning["detail"]
    text = (await h.http.get(f"/api/researches/{r['id']}/report")).text
    assert "(réponse de l'IA inutilisable)" in text


async def test_r25_an_older_warning_without_a_reason_stays_readable(h: Harness) -> None:
    r = await h.research()
    h.store.update(r["id"], warnings=[{"code": "group_failed"}])
    text = (await h.http.get(f"/api/researches/{r['id']}/report")).text
    assert "Le regroupement des données a échoué\n" in text and "{error}" not in text


# ---- brief report ----


async def test_r55_the_brief_report_leaves_out_the_data(h: Harness) -> None:
    r = await h.research()
    url = f"/api/researches/{r['id']}/report"
    full = (await h.http.get(url)).text
    brief = (await h.http.get(url, params={"format": "brief"})).text
    assert "| Offre" not in brief and "\n|" in full and "\n|" not in brief
    assert r["report"]["answer"] in brief and r["report"]["body"] not in brief
    for finding in r["report"]["findings"]:
        assert finding["text"] in brief
    assert "## Limites et hypothèses" in full and "## Limites et hypothèses" in brief
    total = h.store.value("SELECT count(*) FROM records WHERE research_id = ?", r["id"])
    assert total and "get_records" in brief and 'format="markdown"' in brief
    cited = {n for f in r["report"]["findings"] for n in f["sources"]}
    listed = brief.split("## Sources")[1]
    assert all(f"\n{n}. [" in listed for n in cited)
    assert len(brief) < len(full)


# ---- certificate ----

REFUSED = "[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed: self-signed certificate"


def untrusted(request: httpx.Request) -> httpx.Response:
    raise httpx.ConnectError(REFUSED)


async def test_r26_a_refused_certificate_is_named_for_a_model() -> None:
    def reply(n: int, body: dict[str, Any]) -> httpx.Response:
        raise httpx.ConnectError(REFUSED)

    out, bodies, seen = await asked(reply, VERIFY_SCHEMA)
    assert out.code == "llm_certificate" and is_down(out)  # R-81: the backup takes over
    assert len(bodies) == 1 and seen[0].cost_usd == 0  # trying again changes nothing
    async with httpx.AsyncClient(transport=httpx.MockTransport(untrusted)) as client:
        with pytest.raises(LLMError) as e:
            await LLM(client).models("https://llm.example.test/v1", "k")
    assert e.value.code == "llm_certificate"


async def test_r26_a_refused_certificate_is_named_for_an_engine() -> None:
    tries: list[int] = []

    def handle(request: httpx.Request) -> httpx.Response:
        tries.append(1)
        return untrusted(request)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
        with pytest.raises(EngineError) as e:
            await call(client, "GET", "https://searxng.example.test/search")
    assert e.value.code == "engine_certificate" and len(tries) == 1


async def test_r26_the_real_error_of_python_is_recognised(tmp_path: Path) -> None:
    """A real server on this machine, with a certificate that nobody signed."""
    import asyncio
    import subprocess

    key, cert = tmp_path / "k.pem", tmp_path / "c.pem"
    subprocess.run(  # noqa: S603
        ["/usr/bin/openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes", "-days", "2", "-keyout", key,
         "-out", cert, "-subj", "/CN=localhost", "-addext", "subjectAltName=DNS:localhost"],
        check=True, capture_output=True,
    )  # fmt: skip
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(cert, key)
    server = await asyncio.start_server(lambda r, w: w.close(), "localhost", 0, ssl=context)
    port = server.sockets[0].getsockname()[1]
    async with server, service_client(tmp_path / "none.crt") as client:
        with pytest.raises(LLMError) as e:
            await LLM(client).models(f"https://localhost:{port}/v1", "k")
        assert e.value.code == "llm_certificate"
    server = await asyncio.start_server(lambda r, w: w.close(), "localhost", 0, ssl=context)
    port = server.sockets[0].getsockname()[1]
    async with server, service_client(cert) as client:
        with pytest.raises(LLMError) as e:
            await LLM(client).models(f"https://localhost:{port}/v1", "k")
        assert e.value.code == "llm_unreachable"  # trusted: another problem, not this one
