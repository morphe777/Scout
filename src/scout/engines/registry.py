"""Every engine and connector known to the app. A new engine = one class + one line here."""

from dataclasses import dataclass

from scout.engines.base import Engine, Option
from scout.engines.community import (
    AppStore,
    Companies,
    GitHub,
    HackerNews,
    Reddit,
    StackExchange,
    Wikipedia,
)
from scout.engines.papers import (
    Arxiv,
    Citations,
    Crossref,
    EuropePMC,
    OpenAlex,
    SemanticScholar,
)
from scout.engines.web import (
    Perplexity,
    SearXNG,
    Serper,
    SerperNews,
    SerperScholar,
    SerperShopping,
)


@dataclass(frozen=True)
class Connector:
    """A service to set up once; it may bring several engines."""

    id: str
    name: str
    options: tuple[Option, ...] = ()
    # Price of one call in USD, editable in the admin.
    cost_usd: float = 0.0
    enabled: bool = True


KEY = Option("api_key", secret=True)
CONNECTORS = {
    c.id: c
    for c in (
        Connector("searxng", "SearXNG", (Option("url", required=True), Option("engines"))),
        Connector("serper", "Serper (Google)", (Option("api_key", True, True),), 0.001),
        Connector("perplexity", "Perplexity Search", (Option("api_key", True, True),), 0.005),
        Connector(
            "reddit",
            "Reddit",
            (Option("client_id", required=True), Option("client_secret", True, True)),
        ),
        Connector("hackernews", "Hacker News"),
        Connector("stackexchange", "Stack Exchange", (Option("site"), KEY)),
        Connector("github", "GitHub", (KEY,)),
        Connector("appstore", "App Store"),
        Connector("openalex", "OpenAlex", (KEY,)),
        Connector("semanticscholar", "Semantic Scholar", (KEY,)),
        Connector("europepmc", "Europe PMC"),
        Connector("crossref", "Crossref"),
        Connector("arxiv", "arXiv"),
        Connector("wikipedia", "Wikipedia"),
        Connector("companies", "Annuaire des entreprises (France)"),
        # Not search engines: they help reading pages.
        Connector(
            "browserless", "Browserless", (Option("url", required=True), Option("token", True))
        ),
        Connector("wayback", "Wayback Machine"),
    )
}

ENGINES: dict[str, Engine] = {
    e.id: e
    for e in (
        SearXNG(),
        Serper(),
        SerperNews(),
        SerperShopping(),
        SerperScholar(),
        Perplexity(),
        Reddit(),
        HackerNews(),
        StackExchange(),
        GitHub(),
        AppStore(),
        Wikipedia(),
        OpenAlex(),
        SemanticScholar(),
        EuropePMC(),
        Crossref(),
        Arxiv(),
        Companies(),
    )
}

# Used by the program itself, never offered to the planner nor in a profile.
INTERNAL: dict[str, Engine] = {"citations": Citations()}

# General web engines, the free one first: any of them does the work of the others.
WEB = ["searxng", "serper", "perplexity"]
