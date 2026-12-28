"""Search engines. Each one turns a query into hits; some also bring the content itself."""

import asyncio
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any, ClassVar

import httpx

from scout.domain.errors import EngineError
from scout.net import no_answer


@dataclass(frozen=True)
class Query:
    text: str
    site: str = ""
    language: str = "fr"
    country: str = "fr"
    max_age_days: int | None = None
    limit: int = 10
    # What the research is about, for the engines that must sort by themselves.
    about: str = ""


@dataclass
class Hit:
    url: str
    title: str = ""
    snippet: str = ""
    # Full content brought by the engine (paper abstract, offer, app reviews): nothing to fetch.
    content: str | None = None
    published: str | None = None
    # Free full text (PDF) of a paper whose abstract is in `content`.
    full_url: str | None = None
    retracted: bool = False
    # R-48: the address is one of the engine, the page behind it is not known.
    hidden: bool = False


class Hits(list[Hit]):
    """Results, with the questions and searches that the engine suggests beside them."""

    def __init__(self, hits: Iterable[Hit] = (), related: Iterable[str] = ()) -> None:
        super().__init__(hits)
        self.related = [r.strip()[:120] for r in related if r and r.strip()][:10]


@dataclass(frozen=True)
class Option:
    """A setting of a connector. secret: encrypted at rest, never sent back."""

    key: str
    secret: bool = False
    required: bool = False


@dataclass
class Service:
    """What an engine needs to work: a client and the settings of its connector."""

    client: httpx.AsyncClient
    config: dict[str, str] = field(default_factory=dict)


class Engine:
    id: ClassVar[str]
    connector: ClassVar[str]
    # For the planner: what this engine is good at and how to write for it.
    hint: ClassVar[str]
    site_search: ClassVar[bool] = False
    delay_s: ClassVar[float] = 0.0
    units: ClassVar[int] = 1

    async def search(self, service: Service, query: Query) -> list[Hit]:
        raise NotImplementedError


class Pace:
    """One call at a time per engine that asks for it, spaced by its delay."""

    def __init__(self) -> None:
        self._locks: dict[str, asyncio.Lock] = {}
        self._last: dict[str, float] = {}

    async def wait(self, engine: Engine) -> None:
        if not engine.delay_s:
            return
        async with self._locks.setdefault(engine.id, asyncio.Lock()):
            left = self._last.get(engine.id, 0) + engine.delay_s - time.monotonic()
            if left > 0:
                await asyncio.sleep(left)
            self._last[engine.id] = time.monotonic()


async def call(client: httpx.AsyncClient, method: str, url: str, **kwargs: Any) -> httpx.Response:
    """One request, tried again on a busy service. Errors never carry the key."""
    for attempt in range(3):
        try:
            response = await client.request(method, url, **kwargs)
        except httpx.HTTPError as e:
            code = no_answer(e)
            if attempt == 2 or code == "engine_certificate":
                detail = type(e).__name__ if code == "engine_unreachable" else ""
                raise EngineError(code, detail) from None
        else:
            if response.status_code < 400:
                return response
            if response.status_code in (401, 403):
                raise EngineError("engine_refused", f"HTTP {response.status_code}")
            if response.status_code not in (429, 500, 502, 503, 504):
                raise EngineError("engine_error", f"HTTP {response.status_code}")
            if attempt == 2:
                code = "engine_busy" if response.status_code == 429 else "engine_error"
                raise EngineError(code, f"HTTP {response.status_code}")
        await asyncio.sleep(1.5 * 3**attempt)
    raise EngineError("engine_error")


async def get_json(client: httpx.AsyncClient, url: str, **kwargs: Any) -> Any:
    response = await call(client, "GET", url, **kwargs)
    try:
        return response.json()
    except ValueError:
        raise EngineError("engine_error", "not JSON") from None


def with_site(query: Query) -> str:
    return f"{query.text} site:{query.site}" if query.site else query.text
