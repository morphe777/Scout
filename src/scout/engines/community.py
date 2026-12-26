"""Communities, code and apps: Reddit, Hacker News, Stack Exchange, GitHub, App Store, Wikipedia."""

import html
import re
import time
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, unquote

from scout.domain.clock import now
from scout.domain.errors import EngineError
from scout.domain.urls import in_domains
from scout.engines.base import Engine, Hit, Query, Service, call, get_json


def _strip(text: Any) -> str:
    return html.unescape(re.sub(r"<[^>]+>", " ", str(text or ""))).strip()


def _day(ts: float | None) -> str | None:
    return datetime.fromtimestamp(ts, UTC).date().isoformat() if ts else None


_reddit_token: dict[str, tuple[str, float]] = {}


async def reddit_headers(service: Service) -> dict[str, str]:
    """App-only access: Reddit refuses anonymous calls."""
    app = service.config["client_id"]
    token, until = _reddit_token.get(app, ("", 0.0))
    if time.monotonic() >= until:
        response = await call(
            service.client,
            "POST",
            "https://www.reddit.com/api/v1/access_token",
            data={"grant_type": "client_credentials"},
            auth=(app, service.config["client_secret"]),
        )
        data = response.json()
        if "access_token" not in data:
            raise EngineError("engine_refused")
        token, until = data["access_token"], time.monotonic() + data.get("expires_in", 3600) - 60
        _reddit_token[app] = (token, until)
    return {"Authorization": f"Bearer {token}"}


async def reddit_thread(service: Service, url: str) -> str | None:
    """A post and its best comments, through the API."""
    m = re.search(r"reddit\.com/r/([^/]+)/comments/(\w+)", url)
    if not m:
        return None
    data = await get_json(
        service.client,
        f"https://oauth.reddit.com/r/{m[1]}/comments/{m[2]}",
        params={"limit": 60, "depth": 3, "sort": "top", "raw_json": 1},
        headers=await reddit_headers(service),
    )
    post = data[0]["data"]["children"][0]["data"]
    lines = [f"Post in r/{m[1]}: {post.get('title', '')}", str(post.get("selftext") or "")]

    def walk(children: list[Any]) -> None:
        for c in children:
            d = c.get("data", {})
            if c.get("kind") == "t1" and d.get("body"):
                lines.append(f"Comment (score {d.get('score', 0)}): {d['body']}")
                replies = d.get("replies")
                if isinstance(replies, dict):
                    walk(replies["data"]["children"])

    walk(data[1]["data"]["children"])
    return "\n\n".join(lines)


class Reddit(Engine):
    id = "reddit"
    connector = "reddit"
    hint = "Reddit posts: first-person problems and opinions. Few words, everyday language."

    async def search(self, service: Service, query: Query) -> list[Hit]:
        days = query.max_age_days or 99999
        span = "month" if days <= 31 else "year" if days <= 366 else "all"
        data = await get_json(
            service.client,
            "https://oauth.reddit.com/search",
            params={
                "q": query.text,
                "limit": query.limit,
                "sort": "relevance",
                "t": span,
                "raw_json": 1,
            },
            headers=await reddit_headers(service),
        )
        return [
            Hit(
                f"https://www.reddit.com{p['permalink']}",
                f"r/{p['subreddit']}: {p['title']}",
                str(p.get("selftext") or "")[:400],
                published=_day(p.get("created_utc")),
            )
            for p in (c["data"] for c in data.get("data", {}).get("children", []))
            if p.get("permalink")
        ]


class HackerNews(Engine):
    id = "hackernews"
    connector = "hackernews"
    hint = "Hacker News discussions: technology, start-ups, software. 1 to 4 English words."

    async def search(self, service: Service, query: Query) -> list[Hit]:
        params: dict[str, Any] = {
            "query": query.text,
            "hitsPerPage": query.limit,
            "tags": "(story,comment)",
        }
        if query.max_age_days:
            params["numericFilters"] = f"created_at_i>{int(now() - query.max_age_days * 86400)}"
        data = await get_json(service.client, "https://hn.algolia.com/api/v1/search", params=params)
        hits = []
        for h in data.get("hits", []):
            text = _strip(h.get("comment_text") or h.get("story_text"))
            title = h.get("title") or f"Comment on: {h.get('story_title') or 'Hacker News'}"
            page = f"https://news.ycombinator.com/item?id={h['objectID']}"
            hits.append(
                Hit(page, title, text[:300], f"{title}\n\n{text}" if len(text) > 200 else None,
                    (h.get("created_at") or "")[:10] or None)
            )  # fmt: skip
            if h.get("url"):
                hits.append(Hit(h["url"], title, f"{h.get('points', 0)} points on Hacker News"))
        return hits


SE = "https://api.stackexchange.com/2.3"
SE_SITES = (
    "stackoverflow.com", "superuser.com", "serverfault.com", "askubuntu.com", "mathoverflow.net",
    "stackexchange.com",
)  # fmt: skip


def _se_params(service: Service, site: str, **params: Any) -> dict[str, Any]:
    key = service.config.get("api_key")
    return {"site": site, "filter": "withbody", **params, **({"key": key} if key else {})}


async def stackexchange_thread(service: Service, url: str) -> str | None:
    """A question and its best answers, on any site of the network."""
    m = re.match(r"https?://([\w.-]+)/(?:questions|q)/(\d+)", url)
    if not m:
        return None
    site = m[1].removeprefix("www.")
    question = await get_json(
        service.client, f"{SE}/questions/{m[2]}", params=_se_params(service, site)
    )
    answers = await get_json(
        service.client, f"{SE}/questions/{m[2]}/answers",
        params=_se_params(service, site, order="desc", sort="votes", pagesize=10),
    )  # fmt: skip
    q = question["items"][0]
    lines = [
        f"Question on {site} (score {q['score']}, {q.get('view_count', '?')} views, "
        f"{_day(q.get('creation_date'))}): {_strip(q['title'])}",
        _strip(q.get("body")),
    ]
    for a in answers.get("items", []):
        head = f"Answer (score {a['score']}{', accepted' if a.get('is_accepted') else ''}, {_day(a.get('creation_date'))})"
        lines.append(f"{head}: {_strip(a.get('body'))}")
    return "\n\n".join(lines)


class StackExchange(Engine):
    id = "stackexchange"
    connector = "stackexchange"
    hint = (
        "Questions and answers of practitioners, on 180 sites. `site`: one of them, for instance "
        "stackoverflow.com (code), superuser.com, serverfault.com, freelancing.stackexchange.com, "
        "money.stackexchange.com, diy.stackexchange.com, academia.stackexchange.com, "
        "workplace.stackexchange.com; null = Stack Overflow. 1 to 4 English words."
    )
    site_search = True

    async def search(self, service: Service, query: Query) -> list[Hit]:
        site = query.site if in_domains(f"https://{query.site}", list(SE_SITES)) else ""
        params = _se_params(
            service, site or service.config.get("site") or "stackoverflow",
            q=query.text, pagesize=query.limit, order="desc", sort="relevance",
        )  # fmt: skip
        if query.max_age_days:
            params["fromdate"] = int(now() - query.max_age_days * 86400)
        data = await get_json(service.client, f"{SE}/search/advanced", params=params)
        return [
            Hit(
                q["link"],
                _strip(q.get("title")),
                f"{q.get('answer_count', 0)} answers, score {q.get('score', 0)}, tags {', '.join(q.get('tags', []))}. "
                f"{_strip(q.get('body'))[:400]}",
                published=_day(q.get("creation_date")),
            )
            for q in data.get("items", [])
        ]


class GitHub(Engine):
    id = "github"
    connector = "github"
    hint = "GitHub repositories. 1 to 4 English keywords, or a project name."
    delay_s = 2.0

    async def search(self, service: Service, query: Query) -> list[Hit]:
        headers = {"Accept": "application/vnd.github+json"}
        if token := service.config.get("api_key"):
            headers["Authorization"] = f"Bearer {token}"
        data = await get_json(
            service.client,
            "https://api.github.com/search/repositories",
            params={"q": query.text, "per_page": query.limit},
            headers=headers,
        )
        hits = []
        for r in data.get("items", []):
            facts = (
                f"{r['stargazers_count']} stars, {r['open_issues_count']} open issues, licence "
                f"{(r.get('license') or {}).get('spdx_id') or 'unknown'}, last push {r['pushed_at'][:10]}, "
                f"language {r.get('language')}{', ARCHIVED' if r.get('archived') else ''}"
            )
            hits.append(
                Hit(
                    r["html_url"],
                    r["full_name"],
                    f"{r.get('description') or ''} ({facts})",
                    published=r["pushed_at"][:10],
                )
            )
        return hits


async def github_readme(service: Service, url: str) -> str | None:
    """Facts and README of a repository, cleaner than the page."""
    m = re.fullmatch(r"https?://github\.com/([\w.-]+)/([\w.-]+)/?", url)
    if not m or m[1] in ("topics", "orgs", "sponsors", "features", "collections"):
        return None
    headers = {}
    if token := service.config.get("api_key"):
        headers["Authorization"] = f"Bearer {token}"
    api = f"https://api.github.com/repos/{m[1]}/{m[2]}"
    repo = await get_json(service.client, api, headers=headers)
    readme = await call(
        service.client,
        "GET",
        f"{api}/readme",
        headers={**headers, "Accept": "application/vnd.github.raw+json"},
    )
    return (
        f"Repository {repo['full_name']}: {repo.get('description') or ''}\n"
        f"Stars: {repo['stargazers_count']}. Open issues: {repo['open_issues_count']}. "
        f"Licence: {(repo.get('license') or {}).get('spdx_id') or 'unknown'}. "
        f"Created: {repo['created_at'][:10]}. Last push: {repo['pushed_at'][:10]}. "
        f"Archived: {'yes' if repo.get('archived') else 'no'}.\n\nREADME:\n{readme.text}"
    )


REVIEW_PAGES = 4


class AppStore(Engine):
    id = "appstore"
    connector = "appstore"
    hint = "Apple App Store: finds iPhone apps and reads their latest user reviews. 1 to 3 words."
    delay_s = 1.0

    async def search(self, service: Service, query: Query) -> list[Hit]:
        data = await get_json(
            service.client,
            "https://itunes.apple.com/search",
            params={
                "term": query.text,
                "entity": "software",
                "country": query.country,
                "limit": min(query.limit, 6),
            },
        )
        hits = []
        for app in data.get("results", []):
            head = (
                f"App: {app['trackName']} by {app.get('artistName', '')}\n"
                f"Store rating: {round(app.get('averageUserRating') or 0, 2)} "
                f"({app.get('userRatingCount', 0)} ratings). Price: {app.get('formattedPrice', '')}. "
                f"Version {app.get('version', '')} of {str(app.get('currentVersionReleaseDate', ''))[:10]}\n"
                f"Description: {str(app.get('description', ''))[:1200]}"
            )
            reviews = await self._reviews(service, app["trackId"], query.country)
            # What does not work is told by the low marks: they come first, and it is said.
            low = [text for mark, text in reviews if mark <= 3]
            rest = [text for mark, text in reviews if mark > 3]
            text = head
            if reviews:
                text += (
                    f"\n\nUser reviews: the {len(reviews)} most recent ones, {len(low)} of them "
                    "with 1 to 3 stars, given first. This is not the usual proportion of the "
                    "marks: see the store rating.\n" + "\n\n".join([*low, *rest])
                )
            hits.append(
                Hit(
                    f"https://apps.apple.com/{query.country}/app/id{app['trackId']}",
                    app["trackName"],
                    f"{app.get('userRatingCount', 0)} ratings, {len(reviews)} reviews read",
                    content=text,
                    published=str(app.get("currentVersionReleaseDate", ""))[:10] or None,
                )
            )
        return hits

    async def _reviews(
        self, service: Service, app_id: int, country: str
    ) -> list[tuple[int, str]]:  # fmt: skip
        """(stars, text), the most recent first, 50 per page."""
        out: list[tuple[int, str]] = []
        for page in range(1, REVIEW_PAGES + 1):
            try:
                data = await get_json(
                    service.client,
                    f"https://itunes.apple.com/{country}/rss/customerreviews/page={page}/id={app_id}/sortby=mostrecent/json",
                )
            except EngineError:
                break
            entries = data.get("feed", {}).get("entry", [])
            found = [
                (
                    int(e["im:rating"]["label"]),
                    f"[{e['im:rating']['label']}/5, version {e['im:version']['label']}, "
                    f"{e['updated']['label'][:10]}] {e['title']['label']}: {e['content']['label'][:700]}",
                )
                for e in (entries if isinstance(entries, list) else [entries])
                if "im:rating" in e
            ]
            out += found
            if len(found) < 50:
                break
        return out


async def wikipedia_article(service: Service, url: str) -> str | None:
    """The text of an article: its pages refuse the programs that read many, its API does not."""
    m = re.match(r"https?://(\w+)(?:\.m)?\.wikipedia\.org/wiki/([^?#]+)", url)
    if not m:
        return None
    data = await get_json(
        service.client,
        f"https://{m[1]}.wikipedia.org/w/api.php",
        params={
            "action": "query", "prop": "extracts", "explaintext": 1, "redirects": 1,
            "titles": unquote(m[2]).replace("_", " "), "format": "json", "formatversion": 2,
        },
    )  # fmt: skip
    return str(data["query"]["pages"][0].get("extract") or "") or None


class Wikipedia(Engine):
    id = "wikipedia"
    connector = "wikipedia"
    hint = "Wikipedia articles: definitions, context, figures. Name of the subject."

    async def search(self, service: Service, query: Query) -> list[Hit]:
        base = f"https://{query.language}.wikipedia.org"
        data = await get_json(
            service.client,
            f"{base}/w/api.php",
            params={
                "action": "query",
                "list": "search",
                "srsearch": query.text,
                "format": "json",
                "srlimit": min(query.limit, 5),
            },
        )
        return [
            Hit(
                f"{base}/wiki/{quote(r['title'].replace(' ', '_'))}",
                r["title"],
                _strip(r.get("snippet")),
            )
            for r in data.get("query", {}).get("search", [])
        ]


# Size of the staff, as the register codes it.
STAFF = {
    "NN": "none", "00": "none", "01": "1-2", "02": "3-5", "03": "6-9", "11": "10-19",
    "12": "20-49", "21": "50-99", "22": "100-199", "31": "200-249", "32": "250-499",
    "41": "500-999", "42": "1000-1999", "51": "2000-4999", "52": "5000-9999", "53": "10000+",
}  # fmt: skip


class Companies(Engine):
    id = "companies"
    connector = "companies"
    hint = (
        "Official register of French companies: age, staff, activity, published accounts. "
        "Write only the name of a company."
    )

    async def search(self, service: Service, query: Query) -> list[Hit]:
        data = await get_json(
            service.client,
            "https://recherche-entreprises.api.gouv.fr/search",
            params={"q": query.text, "per_page": min(query.limit, 3)},
        )
        hits = []
        for c in data.get("results", []):
            seat = c.get("siege") or {}
            accounts = "; ".join(
                f"{year}: turnover {a.get('ca', '?')} EUR, net result {a.get('resultat_net', '?')} EUR"
                for year, a in sorted((c.get("finances") or {}).items(), reverse=True)[:3]
            )
            facts = [
                f"Company: {c['nom_complet']} (SIREN {c['siren']})",
                f"State: {'active' if c.get('etat_administratif') == 'A' else 'closed'}",
                f"Created: {c.get('date_creation') or 'unknown'}",
                f"Staff: {STAFF.get(c.get('tranche_effectif_salarie') or '', 'unknown')} "
                f"(year {c.get('annee_tranche_effectif_salarie') or 'unknown'})",
                f"Activity code (NAF): {c.get('activite_principale') or 'unknown'}",
                f"Seat: {seat.get('code_postal') or ''} {seat.get('libelle_commune') or ''}",
                f"Published accounts: {accounts or 'none'}",
            ]
            text = "\n".join(facts)
            page = f"https://annuaire-entreprises.data.gouv.fr/entreprise/{c['siren']}"
            hits.append(Hit(page, c["nom_complet"], ". ".join(facts[1:5]), content=text))
        return hits


__all__ = [
    "SE_SITES", "AppStore", "Companies", "GitHub", "HackerNews", "Reddit", "StackExchange",
    "Wikipedia", "github_readme", "reddit_thread", "stackexchange_thread",
    "wikipedia_article",
]  # fmt: skip
