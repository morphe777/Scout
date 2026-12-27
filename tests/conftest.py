import asyncio
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio

from fake import LLM, SEARXNG, World
from scout.app import create_app
from scout.config import Settings
from scout.db import migrate, open_database
from scout.engines.base import Engine
from scout.services import Services
from scout.store import Store
from scout.vault import Vault

PASSWORD = "correct horse battery"


def make_services(settings: Settings, world: World) -> Services:
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    migrate(settings.database)
    store = Store(open_database(settings.database), Vault(settings.secret_key))
    return Services(
        settings,
        store,
        httpx.AsyncClient(transport=httpx.MockTransport(world.service)),
        httpx.AsyncClient(transport=httpx.MockTransport(world.web), follow_redirects=True),
        pause=0,
    )


class Harness:
    def __init__(self, app: Any, services: Services, world: World) -> None:
        self.app, self.services, self.world = app, services, world
        self.store = services.store
        self.http = self.client()
        self.http.headers["X-Scout"] = "1"

    def client(self, token: str = "") -> httpx.AsyncClient:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=self.app), base_url="http://scout", headers=headers
        )

    def configure(self, free: bool = False, serper: bool = True) -> None:
        self.store.run(
            "INSERT INTO providers (name, base_url, api_key, free) VALUES ('Fake', ?, 'k', ?)",
            LLM, int(free),
        )  # fmt: skip
        price = {"input_usd": 1.0, "output_usd": 1.0}
        self.store.save_settings(
            {
                "fast_model": {"provider_id": 1, "model": "fast-1", **price},
                "smart_model": {"provider_id": 1, "model": "smart-1", **price},
                "usd_eur": 1.0,
                "rate_auto": False,
            }
        )
        self.store.save_connector("searxng", True, {"url": SEARXNG}, 0)
        if serper:
            self.store.save_connector("serper", True, {"api_key": "s"}, 0.001)
        for off in ("hackernews", "stackexchange", "github", "appstore", "wikipedia"):
            self.store.save_connector(off, False, {}, 0)

    async def wait(self, research_id: str) -> dict[str, Any]:
        for _ in range(1000):
            r = self.store.research(research_id)
            if r["status"] not in ("queued", "running"):
                return r
            await asyncio.sleep(0.01)
        raise AssertionError(f"still {r['status']} at {r['stage']}")

    async def research(self, **body: Any) -> dict[str, Any]:
        body = {"query": "Where to buy the Widget X200?", "profile": "best_price", **body}
        r = await self.http.post("/api/researches", json=body)
        assert r.status_code == 202, r.text
        return await self.wait(r.json()["id"])


@pytest.fixture(autouse=True)
def no_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    for cls in Engine.__subclasses__():
        monkeypatch.setattr(cls, "delay_s", 0.0)


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        data_dir=tmp_path / "data",
        secret_key="test",
        secure_cookies=False,
        web_dir=tmp_path / "none",
    )


@pytest.fixture
def world() -> World:
    return World()


@pytest_asyncio.fixture
async def raw(settings: Settings, world: World) -> AsyncIterator[Harness]:
    """App without password nor settings."""
    services = make_services(settings, world)
    app = create_app(settings, services)
    async with AsyncExitStack() as stack:
        await stack.enter_async_context(app.router.lifespan_context(app))
        yield Harness(app, services, world)


@pytest_asyncio.fixture
async def h(raw: Harness) -> Harness:
    """App with an open session, models and engines."""
    from scout import auth

    raw.store.run("UPDATE app SET password_hash = 'x'")
    raw.http.cookies.set("scout_session", auth.open_session(raw.store.conn))
    raw.configure()
    return raw
