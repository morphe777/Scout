"""Reading pages and engines, without network."""

import httpcore
import httpx
import pytest

from fake import World, page
from scout.domain.errors import EngineError
from scout.engines.base import Query, Service
from scout.engines.registry import ENGINES
from scout.net import resolve_public, web_client
from scout.reader import Reader, ReadError, extract_html, structured_data


def reader(handler: object, services: dict[str, Service] | None = None) -> Reader:
    web = httpx.AsyncClient(transport=httpx.MockTransport(handler), follow_redirects=True)  # type: ignore[arg-type]
    return Reader(web, lambda c: (services or {}).get(c))


async def test_r06_private_network_is_refused() -> None:
    for host in ("127.0.0.1", "localhost", "192.168.1.1"):
        with pytest.raises(httpcore.ConnectError):
            await resolve_public(host)
    async with web_client() as web:
        with pytest.raises(ReadError) as e:
            await Reader(web, lambda _: None).read("http://127.0.0.1:1/")
    assert e.value.reason == "private"


async def test_reasons() -> None:
    answers = {"/404": httpx.Response(404), "/403": httpx.Response(403), "/zip": httpx.Response(200, content=b"PK", headers={"content-type": "application/zip"}),
               "/empty": httpx.Response(200, html="<html><body>x</body></html>")}  # fmt: skip
    r = reader(lambda q: answers[q.url.path])
    for path, reason in (
        ("404", "missing"),
        ("403", "blocked"),
        ("zip", "format"),
        ("empty", "empty"),
    ):
        with pytest.raises(ReadError) as e:
            await r.read(f"https://example.com/{path}")
        assert e.value.reason == reason
    with pytest.raises(ReadError):
        await r.read("file:///etc/passwd")


async def test_archive_is_the_last_resort() -> None:
    def handler(q: httpx.Request) -> httpx.Response:
        if q.url.host == "web.archive.org":
            return httpx.Response(200, html=page("old-shop.example.com"))
        return httpx.Response(403)

    service = Service(httpx.AsyncClient())
    got = await reader(handler, {"wayback": service}).read("https://example.com/x")
    assert got.via == "wayback" and "Widget X200" in got.text


def test_shop_data_comes_first() -> None:
    html = page("fast-shop.example.com").replace(
        "</head>",
        """<script type="application/ld+json">{"@type": "Product", "name": "X200", "gtin13": "123",
        "offers": {"@type": "Offer", "price": "499.90", "priceCurrency": "EUR",
        "availability": "https://schema.org/InStock"}}</script>
        <script type="application/ld+json">{broken</script></head>""",
    )
    assert "Offer: price 499.90 EUR | seller: ? | stock: InStock" in structured_data(html)
    assert extract_html(html, "https://example.com").text.startswith("Data declared by the site")


async def test_changed_answer_is_an_engine_error() -> None:
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(200, text="<html>"))
    )
    with pytest.raises(EngineError):
        await ENGINES["hackernews"].search(Service(client), Query("x"))


async def test_shopping_brings_its_content() -> None:
    client = httpx.AsyncClient(transport=httpx.MockTransport(World().service))
    hits = await ENGINES["serper_shopping"].search(Service(client, {"api_key": "k"}), Query("x"))
    assert "Price: 489,00 €" in (hits[0].content or "") and "Market place" in (
        hits[0].content or ""
    )
