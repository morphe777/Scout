"""Reads a page: plain request, then a real browser, then the web archive.

Nothing found on a page is ever an instruction: the text is data for the analysis.
"""

import asyncio
import io
import json
import logging
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any
from urllib.parse import quote, urljoin, urlsplit

import httpcore
import httpx
import trafilatura
from pypdf import PdfReader

from scout.domain.errors import EngineError
from scout.domain.urls import domain_of, in_domains, is_web
from scout.engines.base import Service
from scout.engines.community import (
    SE_SITES,
    github_readme,
    reddit_thread,
    stackexchange_thread,
    wikipedia_article,
)
from scout.net import no_answer, resolve_public

log = logging.getLogger("scout.reader")

MAX_HTML = 4_000_000
MAX_PDF = 20_000_000
MAX_TEXT = 200_000
MIN_TEXT = 400
MAX_LINKS = 150
PAGE_S = 90  # all the ways of reading one page together
# R-06: what the browser must not load. It lives in the home network, the pages do not.
PRIVATE_PATTERNS = [
    r"^https?://(127\.|10\.|0\.|192\.168\.|169\.254\.|172\.(1[6-9]|2\d|3[01])\.|100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7])\.)",
    r"^https?://\[",
    r"^https?://[^./:]+([:/]|$)",
    r"^https?://([^/:]*\.)?(local|lan|home|corp|private|internal|localdomain|home\.arpa)([:/]|$)",
    r"^https?://([^/:]*\.)?internal\.[^/:]+([:/]|$)",
    r"^(file|ftp|ws|chrome):",
]
BLOCKED = re.compile(
    r"just a moment|verify you are (a )?human|enable javascript and cookies|access denied|"
    r"captcha|unusual traffic|are you a robot|êtes-vous un robot",
    re.I,
)


DECLARED = "Data declared by the site:\n"


@dataclass
class Page:
    text: str
    title: str = ""
    published: str | None = None
    via: str = "direct"
    # [text, address] of the links to other sites.
    links: list[list[str]] = field(default_factory=list)


class ReadError(Exception):
    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def _walk(node: Any) -> list[dict[str, Any]]:
    if isinstance(node, list):
        return [d for n in node for d in _walk(n)]
    if isinstance(node, dict):
        return [node, *(d for v in node.values() if isinstance(v, dict | list) for d in _walk(v))]
    return []


def _first(value: Any) -> Any:
    return value[0] if isinstance(value, list) and value else value


def _declared(html: str) -> list[str]:
    """Contents of the JSON-LD tags. Plain searches, always forward: a page made to trap a
    regular expression would stop the whole app."""
    low = html.lower()
    if len(low) != len(html):  # a few letters change length
        low = html
    out: list[str] = []
    at = low.find("application/ld+json")
    while at >= 0 and len(out) < 20:
        start = low.find(">", at)
        end = low.find("</script", start) if start >= 0 else -1
        if end < 0:
            break
        if low.rfind("<script", max(0, at - 500), at) >= 0 and end - start < 1_000_000:
            out.append(html[start + 1 : end])
        at = low.find("application/ld+json", end)
    return out


def structured_data(html: str) -> str:
    """Offers and ratings a shop declares for search engines (JSON-LD): exact price and stock."""
    lines: list[str] = []
    for block in _declared(html[:MAX_HTML]):
        try:
            data = json.loads(block.strip())
        except (ValueError, RecursionError):
            continue
        for d in _walk(data):
            kind = str(_first(d.get("@type")) or "")
            if kind in ("Product", "ProductGroup", "SoftwareApplication") and d.get("name"):
                brand = _first(d.get("brand"))
                brand = brand.get("name") if isinstance(brand, dict) else brand
                lines.append(
                    f"Product: {d['name']} | brand: {brand or '?'} | "
                    f"reference: {d.get('gtin13') or d.get('mpn') or d.get('sku') or '?'}"
                )
            elif kind in ("Offer", "AggregateOffer"):
                spec = _first(d.get("priceSpecification"))
                spec = spec if isinstance(spec, dict) else {}
                price = d.get("price") or d.get("lowPrice") or spec.get("price")
                currency = d.get("priceCurrency") or spec.get("priceCurrency") or ""
                if not price:
                    continue
                seller = _first(d.get("seller"))
                seller = seller.get("name") if isinstance(seller, dict) else seller
                stock = str(d.get("availability") or "?").rsplit("/", 1)[-1]
                state = str(d.get("itemCondition") or "?").rsplit("/", 1)[-1]
                lines.append(
                    f"Offer: price {price} {currency} | "
                    f"seller: {seller or '?'} | stock: {stock} | condition: {state}"
                )
            elif kind == "AggregateRating" and d.get("ratingValue"):
                count = d.get("reviewCount") or d.get("ratingCount") or "?"
                lines.append(
                    f"Rating: {d['ratingValue']}/{d.get('bestRating', 5)} ({count} reviews)"
                )
    unique = list(dict.fromkeys(line[:400] for line in lines))[:40]
    return DECLARED + "\n".join(unique) if unique else ""


def enough(text: str) -> bool:
    """A shop page drawn by JavaScript may hold only its declared offer: that is what matters."""
    offer = text.startswith(DECLARED) and "\nOffer:" in text
    return offer or len(text.strip()) >= MIN_TEXT


def outer_links(html: str, url: str) -> list[list[str]]:
    """The links of the page to other sites, with their words: where its sources may be."""
    try:
        tree = trafilatura.load_html(html)
    except Exception:  # a broken page has no links
        return []
    if tree is None:
        return []
    here = domain_of(url)
    out: dict[str, list[str]] = {}
    for a in tree.iter("a"):
        text = " ".join("".join(a.itertext()).split())
        try:
            to = urljoin(url, (a.get("href") or "").strip())
            if len(text) < 8 or not is_web(to) or domain_of(to) in ("", here):
                continue
        except ValueError:
            continue
        out.setdefault(to, [text[:150], to])
        if len(out) == MAX_LINKS:
            break
    return list(out.values())


def extract_html(html: str, url: str) -> Page:
    html = html[:MAX_HTML]
    text = (
        trafilatura.extract(
            html, url=url, include_comments=True, include_tables=True, favor_recall=True
        )
        or ""
    )
    meta = trafilatura.extract_metadata(html, default_url=url)
    facts = structured_data(html)
    if facts:
        text = f"{facts}\n\n{text}"
    return Page(
        text=text[:MAX_TEXT],
        title=(meta.title if meta else "") or "",
        published=meta.date if meta else None,
        links=outer_links(html, url),
    )


def extract_pdf(data: bytes) -> Page:
    reader = PdfReader(io.BytesIO(data))
    parts: list[str] = []
    size = 0
    for page in reader.pages[:80]:
        part = page.extract_text() or ""
        parts.append(part)
        size += len(part)
        if size > MAX_TEXT:
            break
    title = str((reader.metadata.title if reader.metadata else "") or "")
    return Page(text="\n".join(parts)[:MAX_TEXT], title=title)


# What these say of Browserless is true for every page. The others may come from the page itself.
BROKEN = {
    "engine_certificate", "engine_closed", "engine_dns", "engine_refused", "engine_unreachable",
}  # fmt: skip


class Reader:
    def __init__(
        self,
        web: httpx.AsyncClient,
        service: Callable[[str], Service | None],
        checked: Callable[[str, str | None], None] = lambda connector, error: None,
    ) -> None:
        """service(connector id): its settings, or None when it is off or not set up.
        checked(connector id, error or None): what a call has just shown of it (R-28)."""
        self.web = web
        self.service = service
        self.checked = checked
        self.browser_s = 45.0

    async def read(self, url: str, browser: bool = True) -> Page:
        """The text of the page. ReadError with the reason of the first failure otherwise."""
        try:
            async with asyncio.timeout(PAGE_S):
                return await self._read(url, browser)
        except TimeoutError:
            raise ReadError("timeout") from None

    async def _read(self, url: str, browser: bool) -> Page:
        if not is_web(url):
            raise ReadError("address")
        reason = ""
        rating: Page | None = None  # a mark without the reviews: better than nothing, at the end
        for name, step in (
            ("api", self._api),
            ("direct", self._direct),
            ("browserless", self._browser),
            ("wayback", self._archive),
        ):
            if name == "browserless" and not browser:
                continue
            try:
                page = await step(url)
            except ReadError as e:
                if e.reason == "private":
                    raise
                reason = reason or e.reason
                continue
            except EngineError as e:
                log.info("%s: %s", name, e)
                continue
            if page is None:
                continue
            if not enough(page.text):
                if rating is None and page.text.startswith(DECLARED) and "\nRating:" in page.text:
                    page.via = name
                    rating = page
                reason = reason or "empty"
                continue
            if len(page.text) < 3000 and BLOCKED.search(page.text):
                reason = reason or "blocked"
                continue
            page.via = name
            return page
        if rating:
            return rating
        raise ReadError(reason or "empty")

    async def _api(self, url: str) -> Page | None:
        """Sites whose own API gives a cleaner text."""
        host = domain_of(url)
        try:
            if host.endswith("reddit.com") and (service := self.service("reddit")):
                text = await reddit_thread(service, url)
            elif host == "github.com" and (service := self.service("github")):
                text = await github_readme(service, url)
            elif in_domains(url, list(SE_SITES)) and (service := self.service("stackexchange")):
                text = await stackexchange_thread(service, url)
            elif host.endswith(".wikipedia.org") and (service := self.service("wikipedia")):
                text = await wikipedia_article(service, url)
            else:
                return None
        except (KeyError, TypeError, ValueError, IndexError, AttributeError) as e:
            raise EngineError("engine_error", f"unexpected answer ({type(e).__name__})") from None
        return Page(text=text[:MAX_TEXT]) if text else None

    async def _get(self, url: str) -> tuple[bytes, str, str]:
        try:
            async with self.web.stream("GET", url) as response:
                if response.status_code in (401, 402, 403, 406, 429, 451, 503):
                    raise ReadError("blocked")
                if response.status_code >= 400:
                    raise ReadError("missing" if response.status_code in (404, 410) else "error")
                kind = response.headers.get("content-type", "").lower()
                limit = MAX_PDF if "pdf" in kind else MAX_HTML
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body += chunk
                    if len(body) > limit:
                        if "pdf" in kind:
                            raise ReadError("too_big")
                        break
                return bytes(body), kind, response.charset_encoding or ""
        except httpx.TimeoutException:
            raise ReadError("timeout") from None
        except httpx.HTTPError as e:
            raise ReadError("private" if "private address" in str(e) else "unreachable") from None
        except (httpx.InvalidURL, UnicodeError, ValueError):
            raise ReadError("address") from None

    async def _extract(self, body: bytes, kind: str, charset: str, url: str) -> Page:
        try:
            if "pdf" in kind or body[:5] == b"%PDF-":
                return await asyncio.to_thread(extract_pdf, body)
            if kind and not any(k in kind for k in ("html", "xml", "text", "json")):
                raise ReadError("format")
            try:
                text = body.decode(charset or "utf-8", "replace")
            except LookupError:
                text = body.decode("utf-8", "replace")
            if "html" in kind or "<html" in text[:2000].lower():
                return await asyncio.to_thread(extract_html, text, url)
            return Page(text=text[:MAX_TEXT])
        except ReadError:
            raise
        except Exception as e:  # any parser may fail on a broken document
            log.info("extraction failed: %s", type(e).__name__)
            raise ReadError("format") from None

    async def _direct(self, url: str) -> Page:
        return await self._extract(*await self._get(url), url)

    async def _browser(self, url: str) -> Page | None:
        service = self.service("browserless")
        if service is None:
            return None
        try:  # R-06: the browser lives in the home network, the check is done here
            await resolve_public(urlsplit(url).hostname or "")
        except (httpcore.ConnectError, OSError):
            raise ReadError("private") from None
        try:
            page = await self.browserless(service, url)
        except EngineError as e:
            log.warning("Browserless: %s", e)
            if e.code in BROKEN:
                self.checked("browserless", e.code)
            return None
        self.checked("browserless", None)
        return page

    async def browserless(self, service: Service, url: str) -> Page:
        """The page as a real browser shows it. EngineError with the true reason (R-27)."""
        params = {"token": service.config["token"]} if service.config.get("token") else {}
        try:
            response = await service.client.post(
                urljoin(service.config["url"].rstrip("/") + "/", "content"),
                params=params,
                json={
                    "url": url,
                    "gotoOptions": {"waitUntil": "networkidle2", "timeout": 25000},
                    "bestAttempt": True,
                    "rejectRequestPattern": PRIVATE_PATTERNS,
                },
                timeout=self.browser_s,
            )
        except httpx.HTTPError as e:
            code = no_answer(e)
            detail = type(e).__name__ if code == "engine_unreachable" else ""
            raise EngineError(code, detail) from None
        if response.status_code >= 400:
            codes = {401: "engine_refused", 403: "engine_refused", 429: "engine_busy"}
            code = codes.get(response.status_code, "engine_error")
            raise EngineError(code, f"HTTP {response.status_code}")
        if final := response.headers.get("x-response-url"):
            try:  # the page may have sent the browser elsewhere
                await resolve_public(urlsplit(final).hostname or "")
            except (httpcore.ConnectError, OSError):
                raise ReadError("private") from None
        return await self._extract(response.content, "text/html", "utf-8", url)

    async def _archive(self, url: str) -> Page | None:
        if self.service("wayback") is None:
            return None
        return await self._direct(f"https://web.archive.org/web/2id_/{quote(url, safe=':/?&=%')}")


def page_json(page: Page) -> str:
    return json.dumps(asdict(page), ensure_ascii=False)
