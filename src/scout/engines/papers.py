"""Scientific papers. The abstract comes with the result: no page to fetch."""

import re
import xml.etree.ElementTree as ET
from datetime import timedelta
from typing import Any

from scout.domain.clock import today
from scout.engines.base import Engine, Hit, Query, Service, call, get_json


def _paper(
    title: str,
    authors: str,
    year: Any,
    venue: str,
    citations: Any,
    doi: str,
    abstract: str,
    kind: str = "",
) -> str:
    lines = [
        f"Title: {title}",
        f"Authors: {authors}",
        f"Year: {year or 'unknown'}",
        f"Published in: {venue or 'unknown'}" + (f" ({kind})" if kind else ""),
        f"Citations: {citations if citations is not None else 'unknown'}",
        f"DOI: {doi or 'none'}",
        f"Abstract: {abstract}",
    ]
    return "\n".join(lines)


def _clean(text: str | None) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", text or "")).strip()


def _since(query: Query) -> int | None:
    return None if not query.max_age_days else (today() - timedelta(days=query.max_age_days)).year


class OpenAlex(Engine):
    id = "openalex"
    connector = "openalex"
    hint = "Papers of every field, with citation counts. 2 to 6 English technical terms."

    async def search(self, service: Service, query: Query) -> list[Hit]:
        params: dict[str, Any] = {
            "search": query.text,
            "per-page": query.limit,
            "select": "id,doi,title,publication_year,publication_date,cited_by_count,type,"
            "authorships,primary_location,best_oa_location,abstract_inverted_index",
        }
        if since := _since(query):
            params["filter"] = f"from_publication_date:{since}-01-01"
        if key := service.config.get("api_key"):
            params["api_key"] = key
        data = await get_json(service.client, "https://api.openalex.org/works", params=params)
        hits = []
        for w in data.get("results", []):
            words = [
                (i, word)
                for word, at in (w.get("abstract_inverted_index") or {}).items()
                for i in at
            ]
            abstract = " ".join(word for _, word in sorted(words))
            names = [
                a["author"]["display_name"] for a in w.get("authorships", [])[:6] if a.get("author")
            ]
            venue = ((w.get("primary_location") or {}).get("source") or {}).get(
                "display_name"
            ) or ""
            title = _clean(w.get("title"))
            content = _paper(
                title, ", ".join(names), w.get("publication_year"), venue,
                w.get("cited_by_count"), w.get("doi") or "", abstract, w.get("type") or "",
            )  # fmt: skip
            hits.append(
                Hit(
                    w.get("doi") or w["id"],
                    title,
                    abstract[:300],
                    content=content if abstract else None,
                    published=w.get("publication_date"),
                    full_url=(w.get("best_oa_location") or {}).get("pdf_url"),
                )
            )
        return hits


class SemanticScholar(Engine):
    id = "semanticscholar"
    connector = "semanticscholar"
    hint = "Papers of every field, with influence. 2 to 6 English technical terms."
    delay_s = 1.2

    async def search(self, service: Service, query: Query) -> list[Hit]:
        params: dict[str, Any] = {
            "query": query.text,
            "limit": query.limit,
            "fields": "title,abstract,year,venue,citationCount,url,authors,externalIds,publicationTypes,"
            "openAccessPdf",
        }
        if since := _since(query):
            params["year"] = f"{since}-"
        key = service.config.get("api_key")
        data = await get_json(
            service.client,
            "https://api.semanticscholar.org/graph/v1/paper/search",
            params=params,
            headers={"x-api-key": key} if key else {},
        )
        hits = []
        for p in data.get("data") or []:
            doi = (p.get("externalIds") or {}).get("DOI") or ""
            abstract = _clean(p.get("abstract"))
            content = _paper(
                p.get("title") or "", ", ".join(a["name"] for a in (p.get("authors") or [])[:6]),
                p.get("year"), p.get("venue") or "", p.get("citationCount"), doi, abstract,
                ", ".join(p.get("publicationTypes") or []),
            )  # fmt: skip
            hits.append(
                Hit(
                    f"https://doi.org/{doi}" if doi else p.get("url") or "",
                    p.get("title") or "",
                    abstract[:300],
                    content=content if abstract else None,
                    published=str(p["year"]) if p.get("year") else None,
                    full_url=(p.get("openAccessPdf") or {}).get("url") or None,
                )
            )
        return [h for h in hits if h.url]


class EuropePMC(Engine):
    id = "europepmc"
    connector = "europepmc"
    hint = "Biomedical and life sciences papers (PubMed included). English medical terms."

    async def search(self, service: Service, query: Query) -> list[Hit]:
        text = query.text
        if since := _since(query):
            text += f" AND FIRST_PDATE:[{since}-01-01 TO 3000-01-01]"
        data = await get_json(
            service.client,
            "https://www.ebi.ac.uk/europepmc/webservices/rest/search",
            params={"query": text, "format": "json", "pageSize": query.limit, "resultType": "core"},
        )
        hits = []
        for r in data.get("resultList", {}).get("result", []):
            abstract = _clean(r.get("abstractText"))
            doi = r.get("doi") or ""
            url = (
                f"https://doi.org/{doi}"
                if doi
                else f"https://europepmc.org/article/{r['source']}/{r['id']}"
            )
            kinds = ", ".join((r.get("pubTypeList") or {}).get("pubType", []))
            venue = ((r.get("journalInfo") or {}).get("journal") or {}).get("title") or ""
            title = _clean(r.get("title"))
            content = _paper(
                title, r.get("authorString") or "", r.get("pubYear"), venue,
                r.get("citedByCount"), doi, abstract, kinds,
            )  # fmt: skip
            hits.append(
                Hit(
                    url,
                    title,
                    abstract[:300],
                    content if abstract else None,
                    r.get("firstPublicationDate"),
                )
            )
        return hits


class Crossref(Engine):
    id = "crossref"
    connector = "crossref"
    hint = "Register of published papers and books. Useful to find an exact reference."

    async def search(self, service: Service, query: Query) -> list[Hit]:
        params: dict[str, Any] = {
            "query": query.text,
            "rows": query.limit,
            "select": "DOI,title,author,issued,container-title,is-referenced-by-count,abstract,type",
        }
        if since := _since(query):
            params["filter"] = f"from-pub-date:{since}"
        data = await get_json(service.client, "https://api.crossref.org/works", params=params)
        hits = []
        for w in data.get("message", {}).get("items", []):
            abstract = _clean(w.get("abstract"))
            title = _clean((w.get("title") or [""])[0])
            year = ((w.get("issued") or {}).get("date-parts") or [[None]])[0][0]
            names = [
                f"{a.get('given', '')} {a.get('family', '')}".strip()
                for a in w.get("author", [])[:6]
            ]
            content = _paper(
                title, ", ".join(names), year, (w.get("container-title") or [""])[0],
                w.get("is-referenced-by-count"), w["DOI"], abstract, w.get("type") or "",
            )  # fmt: skip
            hits.append(
                Hit(
                    f"https://doi.org/{w['DOI']}",
                    title,
                    abstract[:300],
                    content if abstract else None,
                    str(year) if year else None,
                )
            )
        return hits


class Arxiv(Engine):
    id = "arxiv"
    connector = "arxiv"
    hint = "Preprints: computer science, physics, mathematics. English technical terms."
    delay_s = 3.0

    async def search(self, service: Service, query: Query) -> list[Hit]:
        words = [
            w for w in re.findall(r"[\w-]+", query.text) if w.upper() not in ("AND", "OR", "NOT")
        ]
        response = await call(
            service.client,
            "GET",
            "https://export.arxiv.org/api/query",
            params={
                "search_query": " AND ".join(f"all:{w}" for w in words[:8]),
                "max_results": query.limit,
                "sortBy": "relevance",
            },
        )
        ns = {"a": "http://www.w3.org/2005/Atom"}
        hits = []
        # No DTD in this feed; ElementTree does not load external entities.
        for e in ET.fromstring(response.text).findall("a:entry", ns):  # noqa: S314
            url = (e.findtext("a:id", "", ns)).replace("http://", "https://")
            title = _clean(e.findtext("a:title", "", ns))
            abstract = _clean(e.findtext("a:summary", "", ns))
            date = e.findtext("a:published", "", ns)[:10]
            if (since := _since(query)) and date[:4] < str(since):
                continue
            names = [a.findtext("a:name", "", ns) for a in e.findall("a:author", ns)[:6]]
            content = _paper(
                title, ", ".join(names), date[:4], "arXiv", None, "", abstract, "preprint"
            )
            pdf = url.replace("/abs/", "/pdf/")
            hits.append(Hit(url, title, abstract[:300], content, date, pdf))
        return hits
