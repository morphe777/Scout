"""What the page of the engines says: the true reason of a failure, and « ready » only once seen."""

import asyncio
import json
import socket
from collections.abc import Awaitable, Callable
from typing import Any

import httpx
import pytest

from conftest import Harness

PAGE = "<html><head><title>Example Domain</title></head><body><p>Example text.</p></body></html>"


@pytest.fixture
def h(h: Harness, monkeypatch: pytest.MonkeyPatch) -> Harness:
    async def public(host: str) -> str:
        return "93.184.216.34"

    monkeypatch.setattr("scout.reader.resolve_public", public)
    return h


async def state(h: Harness, connector: str) -> tuple[str, str | None]:
    rows = (await h.http.get("/api/connectors")).json()
    row = next(r for r in rows if r["id"] == connector)
    return row["state"], row["last_error"]


async def save(h: Harness, url: str, connector: str = "browserless") -> None:
    body = {"enabled": True, "config": {"url": url}, "cost_usd": 0}
    assert (await h.http.put(f"/api/connectors/{connector}", json=body)).status_code == 200


def browser(h: Harness, reply: Callable[[httpx.Request], httpx.Response]) -> None:
    h.services.client = httpx.AsyncClient(transport=httpx.MockTransport(reply))


async def tested(h: Harness, connector: str = "browserless") -> tuple[int, dict[str, Any]]:
    r = await h.http.post(f"/api/connectors/{connector}/test")
    return r.status_code, r.json()


@pytest.mark.parametrize(
    ("reply", "code"),
    [
        (httpx.Response(401, text="Bad or missing authentication."), "engine_refused"),
        (httpx.Response(429), "engine_busy"),
        (httpx.Response(502), "engine_error"),
        (httpx.Response(200, html="<h1>Congratulations!</h1>"), "engine_unexpected"),
    ],
    ids=["token", "busy", "proxy", "another service"],
)
async def test_r27_the_test_tells_the_true_reason(
    h: Harness, reply: httpx.Response, code: str
) -> None:
    await save(h, "http://b.example.test")
    browser(h, lambda _: reply)
    status, body = await tested(h)
    assert (status, body["detail"]) == (502, code)
    assert await state(h, "browserless") == ("failing", code)


async def test_r27_a_connection_that_fails_says_how(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Real connections on this machine: nothing is faked in the errors."""

    async def silent(_: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        await asyncio.sleep(5)
        writer.close()

    h.services.client = httpx.AsyncClient(trust_env=False)
    server = await asyncio.start_server(silent, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    h.services.reader.browser_s = 0.3
    await save(h, f"http://127.0.0.1:{port}")
    assert (await tested(h))[1]["detail"] == "engine_timeout"
    server.close()
    await save(h, f"http://127.0.0.1:{port}")
    assert (await tested(h))[1]["detail"] == "engine_closed"

    def unknown(*_: Any, **__: Any) -> None:
        raise socket.gaierror(-2, "Name or service not known")

    monkeypatch.setattr("socket.getaddrinfo", unknown)
    await save(h, "http://nowhere.invalid")
    assert (await tested(h))[1]["detail"] == "engine_dns"
    await h.services.client.aclose()


async def test_r27_the_same_for_a_search_engine(
    h: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def no_wait(_: float) -> None: ...

    monkeypatch.setattr("scout.engines.base.asyncio.sleep", no_wait)
    h.services.client = httpx.AsyncClient(trust_env=False)
    await save(h, "http://127.0.0.1:9", "searxng")
    assert (await tested(h, "searxng"))[1]["detail"] == "engine_closed"
    assert (await state(h, "searxng"))[0] == "failing"
    await h.services.client.aclose()


async def test_r28_ready_only_once_seen(h: Harness) -> None:
    assert (await state(h, "browserless"))[0] == "to_set"
    r = await h.http.put(
        "/api/connectors/browserless", json={"enabled": False, "config": {}, "cost_usd": 0}
    )
    assert r.status_code == 200 and (await state(h, "browserless"))[0] == "off"
    await save(h, "http://b.example.test")
    assert await state(h, "browserless") == ("untested", None)
    browser(h, lambda _: httpx.Response(200, html=PAGE))
    assert await tested(h) == (200, {"results": 1})
    assert await state(h, "browserless") == ("ready", None)
    await save(h, "http://other.example.test")  # another address: nothing is known of it
    assert (await state(h, "browserless"))[0] == "untested"


async def test_r28_the_searches_count_as_a_test(h: Harness) -> None:
    assert (await state(h, "searxng"))[0] == "untested"
    await h.research()
    assert await state(h, "searxng") == ("ready", None)
    await save(h, "http://searxng.example.test", "searxng")
    assert (await state(h, "searxng"))[0] == "untested"
    h.world.search_fails = True
    assert (await tested(h, "searxng"))[0] == 502
    assert await state(h, "searxng") == ("failing", "engine_error")


async def test_r28_reading_pages_tells_too(h: Harness) -> None:
    """Broken in the middle of the night: seen on the page, without a test by hand."""
    await save(h, "http://b.example.test")
    browser(h, lambda _: httpx.Response(200, html=PAGE))
    read: Callable[[str], Awaitable[Any]] = h.services.reader._browser
    assert await read("https://shop.example.com/")
    assert (await state(h, "browserless"))[0] == "ready"
    browser(h, lambda _: httpx.Response(400))  # one page that it cannot open says nothing of it
    assert await read("https://shop.example.com/") is None
    assert (await state(h, "browserless"))[0] == "ready"
    browser(h, lambda _: httpx.Response(401))
    assert await read("https://shop.example.com/") is None
    assert await state(h, "browserless") == ("failing", "engine_refused")


async def test_r28_a_failing_service_is_still_tried(h: Harness) -> None:
    """The badge informs: it never turns anything off."""
    await save(h, "http://b.example.test")
    browser(h, lambda _: httpx.Response(401))
    await tested(h)
    assert h.store.ready("browserless")


async def test_r27_an_archive_that_gives_nothing_is_not_a_success(h: Harness) -> None:
    r = await h.http.put(
        "/api/connectors/wayback", json={"enabled": True, "config": {}, "cost_usd": 0}
    )
    assert r.status_code == 200
    status, body = await tested(h, "wayback")  # the fake archive answers 404
    assert status == 502 and body["detail"] == "engine_error"
    assert (await state(h, "wayback"))[0] == "failing"


async def test_the_request_to_browserless_is_the_one_it_expects(h: Harness) -> None:
    seen: list[httpx.Request] = []

    def reply(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, html=PAGE)

    await h.http.put(
        "/api/connectors/browserless",
        json={"enabled": True, "config": {"url": "http://b.example.test/", "token": "t"}, "cost_usd": 0},
    )  # fmt: skip
    browser(h, reply)
    await tested(h)
    assert str(seen[0].url) == "http://b.example.test/content?token=t"
    assert json.loads(seen[0].content)["url"] == "https://example.com/"
