"""General web search: SearXNG (self-hosted), Serper (Google), Perplexity Search."""

import html
import re
from datetime import timedelta
from typing import Any

from scout.domain.clock import today
from scout.domain.errors import EngineError
from scout.engines.base import Engine, Hit, Hits, Query, Service, call, get_json, with_site


def _text(value: Any) -> str:
    return html.unescape(str(value or "")).strip()


def _whole(url: str) -> str:
    """R-48: since December 2026 Google gives its results as « /url?... », which SearXNG makes into
    an address without a site."""
    cut = re.match(r"(?:https?://)?(/(?:url|goto)\?.+)", url)
    return f"https://www.google.com{cut[1]}" if cut else url


class SearXNG(Engine):
    id = "searxng"
    connector = "searxng"
    hint = "General web search (several engines at once). Accepts quotes and a site restriction."
    site_search = True

    async def search(self, service: Service, query: Query) -> list[Hit]:
        params: dict[str, Any] = {
            "q": with_site(query),
            "format": "json",
            "language": query.language,
        }
        if engines := service.config.get("engines", "").strip():
            params["engines"] = engines
        if query.max_age_days:
            days = query.max_age_days
            params["time_range"] = "month" if days <= 31 else "year" if days <= 366 else ""
        base = service.config["url"].rstrip("/")
        data = await get_json(service.client, f"{base}/search", params=params)
        if not data.get("results") and data.get("unresponsive_engines"):
            # « Nothing found » would be false: the engines behind SearXNG did not answer.
            names = ", ".join(str(e[0]) for e in data["unresponsive_engines"][:5])
            raise EngineError("engine_busy", f"no answer from {names}")
        hits = [
            Hit(
                _whole(r["url"]),
                _text(r.get("title")),
                _text(r.get("content")),
                published=r.get("publishedDate"),
            )
            for r in data.get("results", [])[: query.limit]
            if r.get("url")
        ]
        return Hits(hits, [_text(x) for x in data.get("suggestions") or []])


class _Serper(Engine):
    connector = "serper"
    path = "search"

    async def fetch(self, service: Service, query: Query, text: str) -> dict[str, Any]:
        body: dict[str, Any] = {"q": text, "gl": query.country, "hl": query.language}
        if query.max_age_days and self.path in ("search", "news"):
            d = query.max_age_days
            if d <= 31:
                body["tbs"] = "qdr:w" if d <= 7 else "qdr:m"
            elif d <= 366:
                body["tbs"] = "qdr:y"
        response = await call(
            service.client,
            "POST",
            f"https://google.serper.dev/{self.path}",
            json=body,
            headers={"X-API-KEY": service.config["api_key"]},
        )
        data = response.json()
        if not isinstance(data, dict):
            raise EngineError("engine_error", "unexpected answer")
        return data


class Serper(_Serper):
    id = "serper"
    hint = "Google web results. Accepts Google operators, quotes and a site restriction."
    site_search = True

    async def search(self, service: Service, query: Query) -> list[Hit]:
        data = await self.fetch(service, query, with_site(query))
        hits = [
            Hit(r["link"], _text(r.get("title")), _text(r.get("snippet")), published=r.get("date"))
            for r in data.get("organic", [])[: query.limit]
            if r.get("link")
        ]
        # Questions and searches of real people, already paid for.
        asked = [_text(x.get("question")) for x in data.get("peopleAlsoAsk") or []]
        near = [_text(x.get("query")) for x in data.get("relatedSearches") or []]
        return Hits(hits, [*asked, *near])


class SerperNews(_Serper):
    id = "serper_news"
    path = "news"
    hint = "Google News: recent press articles."

    async def search(self, service: Service, query: Query) -> list[Hit]:
        data = await self.fetch(service, query, with_site(query))
        return [
            Hit(r["link"], _text(r.get("title")), _text(r.get("snippet")), published=r.get("date"))
            for r in data.get("news", [])[: query.limit]
            if r.get("link")
        ]


class SerperShopping(_Serper):
    id = "serper_shopping"
    path = "shopping"
    units = 2
    hint = (
        "Google Shopping: offers with price and seller. Write only the product name or reference."
    )

    async def search(self, service: Service, query: Query) -> list[Hit]:
        data = await self.fetch(service, query, query.text)
        hits = []
        for r in data.get("shopping", [])[: query.limit * 2]:
            if not r.get("link") or not r.get("price"):
                continue
            lines = [
                f"Offer seen today on Google Shopping: {_text(r.get('title'))}",
                f"Seller: {_text(r.get('source'))}",
                f"Price: {_text(r.get('price'))}",
                f"Delivery: {_text(r.get('delivery')) or 'not given'}",
            ]
            if r.get("rating"):
                lines.append(f"Rating: {r['rating']} ({r.get('ratingCount', '?')} reviews)")
            title = f"{_text(r.get('title'))} - {_text(r.get('source'))}"
            hits.append(Hit(r["link"], title, lines[2], content="\n".join(lines)))
        return hits


class SerperScholar(_Serper):
    id = "serper_scholar"
    path = "scholar"
    hint = "Google Scholar: papers and theses. Technical terms, no sentences."

    async def search(self, service: Service, query: Query) -> list[Hit]:
        data = await self.fetch(service, query, query.text)
        return [
            Hit(
                r.get("pdfUrl") or r["link"],
                _text(r.get("title")),
                f"{_text(r.get('publicationInfo'))}. Cited by {r.get('citedBy', 0)}. "
                f"{_text(r.get('snippet'))}",
                published=str(r["year"]) if r.get("year") else None,
            )
            for r in data.get("organic", [])[: query.limit]
            if r.get("link")
        ]


class Perplexity(Engine):
    id = "perplexity"
    connector = "perplexity"
    hint = "Semantic web search: understands a full question in natural language."
    site_search = True

    async def search(self, service: Service, query: Query) -> list[Hit]:
        # A question in words: the operators of the other engines mean nothing here.
        text = re.sub(r"-?\b(site|filetype|intitle|inurl):\S+|\bOR\b|[()\"]", " ", query.text)
        body: dict[str, Any] = {
            "query": " ".join(text.split()) or query.text,
            "max_results": min(query.limit, 20),
            "max_tokens_per_page": 600,  # same price; it is all that is left of a page that blocks
            "country": query.country.upper(),
        }
        if query.max_age_days:
            since = today() - timedelta(days=query.max_age_days)
            body["search_after_date_filter"] = since.strftime("%m/%d/%Y")
        if query.site:
            body["search_domain_filter"] = [query.site]
        response = await call(
            service.client,
            "POST",
            "https://api.perplexity.ai/search",
            json=body,
            headers={"Authorization": f"Bearer {service.config['api_key']}"},
        )
        return [
            Hit(
                r["url"],
                _text(r.get("title")),
                _text(r.get("snippet"))[:2000],
                published=r.get("date"),
            )
            for r in response.json().get("results", [])
            if r.get("url")
        ]
