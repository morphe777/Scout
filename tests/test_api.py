"""Access, settings, tokens, MCP."""

import json
from datetime import timedelta
from typing import Any

import httpx
import pytest

from conftest import PASSWORD, Harness
from scout import auth
from scout.access import ACCESS, PUBLIC, UI, WRITE
from scout.domain.clock import now, today
from scout.mcp_server import build_mcp
from scout.vault import Vault


def routes(app: Any) -> set[tuple[str, str]]:
    return {
        (m, r.path)
        for r in app.state.api.routes
        for m in (getattr(r, "methods", None) or [])
        if r.path.startswith("/api/") and r.path != "/api/{rest:path}" and m != "HEAD"
    }


async def test_r50_every_route_is_declared_and_enforced(h: Harness) -> None:
    assert routes(h.app) == set(ACCESS)
    _, read = h.store.create_token("reader", "read", None, None)
    _, write = h.store.create_token("writer", "write", None, None)
    params = {"research_id": "none", "profile_id": "none", "connector_id": "none",
              "provider_id": "999", "token_id": "999", "watch_id": "999"}  # fmt: skip
    async with h.client() as nobody, h.client(read) as reader, h.client(write) as writer:
        nobody.headers["X-Scout"] = "1"
        for (method, path), level in ACCESS.items():
            url = path.format(**params)

            async def refused(client: httpx.AsyncClient, m: str = method, u: str = url) -> bool:
                r = await client.request(m, u, json={})
                return r.status_code in (401, 403) and r.json()["detail"] in (
                    "not_authenticated", "token_not_allowed", "not_declared",
                )  # fmt: skip

            assert await refused(nobody) is (level != PUBLIC), path
            assert await refused(reader) is (level in (WRITE, UI)), path
            assert await refused(writer) is (level == UI), path


async def test_csrf_header(h: Harness) -> None:
    del h.http.headers["X-Scout"]
    r = await h.http.put("/api/settings", json={"month_cap_eur": None})
    assert (r.status_code, r.json()["detail"]) == (403, "missing_header")


async def test_first_launch(raw: Harness, caplog: pytest.LogCaptureFixture) -> None:
    c = raw.http
    assert (await c.get("/api/public")).json()["setup_required"] is True
    assert (await c.get("/api/settings")).status_code == 401
    bad = await c.post("/api/setup", json={"code": "nope", "password": PASSWORD})
    assert bad.status_code == 403
    code = next(
        cell.cell_contents["setup_code"]
        for r in raw.app.state.api.routes if getattr(r, "path", "") == "/api/setup"
        for cell in r.endpoint.__closure__
        if isinstance(cell.cell_contents, dict) and "setup_code" in cell.cell_contents
    )  # fmt: skip
    short = await c.post("/api/setup", json={"code": code, "password": "short"})
    assert short.json()["detail"] == "password_length"
    assert (
        await c.post("/api/setup", json={"code": code, "password": PASSWORD})
    ).status_code == 200
    assert (await c.get("/api/info")).status_code == 200
    await c.post("/api/logout")
    assert (await c.get("/api/info")).status_code == 401
    for _ in range(auth.MAX_FAILURES - 1):
        assert (await c.post("/api/login", json={"password": "wrong"})).status_code == 401
    r = await c.post("/api/login", json={"password": PASSWORD})
    assert r.status_code == 200


async def test_tokens(h: Harness) -> None:
    body = {"name": "Agent", "access": "write", "expires_on": today().isoformat()}
    r = await h.http.post("/api/tokens", json=body)
    token = r.json()["token"]
    async with h.client(token) as c:
        assert (await c.get("/api/me")).json()["name"] == "Agent"
        assert token not in (await h.http.get("/api/tokens")).text
        assert token not in json.dumps([dict(x) for x in h.store.all("SELECT * FROM tokens")])
        assert (await h.http.post("/api/tokens", json=body)).json()["detail"] == "name_taken"
        await h.http.delete(f"/api/tokens/{r.json()['id']}")
        assert (await c.get("/api/me")).status_code == 401
    past = {"name": "Old", "expires_on": (today() - timedelta(days=1)).isoformat()}
    assert (await h.http.post("/api/tokens", json=past)).json()["detail"] == "date_past"
    assert (await h.http.post("/api/tokens", json={"name": "admin"})).status_code == 422
    _, expired = h.store.create_token("Expired", "read", now() - 1, None)
    assert h.store.check_token(expired) is None


async def test_keys_are_encrypted_and_never_sent_back(h: Harness) -> None:
    config = {"api_key": "sk-very-secret"}
    await h.http.put(
        "/api/connectors/serper", json={"enabled": True, "config": config, "cost_usd": 0.001}
    )
    assert "sk-very-secret" not in (await h.http.get("/api/connectors")).text
    raw = h.store.value("SELECT config FROM connectors WHERE id = 'serper'")
    assert "sk-very-secret" not in raw
    # Saving again without the key keeps it.
    await h.http.put(
        "/api/connectors/serper", json={"enabled": True, "config": {"api_key": None}, "cost_usd": 0}
    )
    assert h.store.connector("serper")["config"]["api_key"] == "sk-very-secret"
    assert Vault("other").open(json.loads(raw)["api_key"]) == ""
    p = {"name": "P", "base_url": "http://llm.example.test/v1", "api_key": "sk-hidden"}
    assert (await h.http.post("/api/providers", json=p)).status_code == 201
    text = (await h.http.get("/api/providers")).text
    assert "sk-hidden" not in text and '"has_key":true' in text


async def test_settings_caps(h: Harness) -> None:
    s = (await h.http.put("/api/settings", json={"month_cap_eur": None})).json()
    assert s["month_cap_eur"] is None and s["research_cap_eur"] == 1.0
    assert (await h.http.put("/api/settings", json={"month_cap_eur": 0})).status_code == 422
    model = {"provider_id": 1, "model": "x"}
    r = await h.http.put("/api/settings", json={"fast_model": model})
    assert r.json()["detail"] == "price_needed"
    assert (await h.http.delete("/api/providers/1")).json()["detail"] == "provider_used"


async def test_profiles(h: Harness) -> None:
    p = (await h.http.get("/api/profiles/best_price")).json()
    assert p["builtin"] and not p["modified"]
    changed = {**p["profile"], "pages": 7}
    r = await h.http.put("/api/profiles/best_price", json={"profile": changed})
    assert r.json()["modified"] and r.json()["profile"]["pages"] == 7
    await h.http.put("/api/profiles/best_price/enabled", json={"enabled": False})
    p2 = (await h.http.get("/api/profiles/best_price")).json()
    assert not p2["enabled"] and p2["profile"]["pages"] == 7
    r = await h.http.post("/api/researches", json={"query": "test", "profile": "best_price"})
    assert r.json()["detail"] == "profile_off"
    await h.http.delete("/api/profiles/best_price")
    assert (await h.http.get("/api/profiles/best_price")).json() == p
    new = {"profile": {**p["profile"], "name": "Vélos d'occasion"}}
    r = await h.http.post("/api/profiles", json=new)
    assert r.json()["id"] == "velos_d_occasion" and not r.json()["builtin"]
    bad = {"profile": {**p["profile"], "engines": ["nope"]}}
    assert (await h.http.post("/api/profiles", json=bad)).json()["detail"] == "unknown_engine"
    # Unchanged built-in profiles follow the language.
    await h.http.put("/api/settings/language", json={"language": "en"})
    assert (await h.http.get("/api/profiles/best_price")).json()["profile"]["name"] == "Best price"


async def test_not_configured(raw: Harness) -> None:
    _, token = raw.store.create_token("a", "write", None, None)
    async with raw.client(token) as c:
        r = await c.post("/api/researches", json={"query": "test", "profile": "general"})
        assert (r.status_code, r.json()["detail"]) == (409, "llm_not_set")
        r = await c.post("/api/search", json={"query": "test", "engines": ["serper"]})
        assert r.json()["detail"] == "no_engine"


async def test_search_and_list(h: Harness) -> None:
    r = await h.http.post("/api/search", json={"query": "widget", "engines": ["searxng"]})
    assert len(r.json()["results"]) == 3
    await h.research(depth="quick")
    found = (await h.http.get("/api/researches", params={"q": "Cheap shop"})).json()
    assert found["total"] == 1
    assert (await h.http.get("/api/researches", params={"q": "100%"})).json()["total"] == 0
    d = (await h.http.get("/api/dashboard")).json()
    assert d["month_researches"] == 1 and len(d["recent"]) == 1


async def test_tests_of_the_settings(h: Harness) -> None:
    model = {"provider_id": 1, "model": "fast-1", "input_usd": 1, "output_usd": 1}
    assert (await h.http.post("/api/models/test", json=model)).json()["cost_eur"] > 0
    assert (await h.http.post("/api/connectors/searxng/test")).json()["results"] == 3
    models = (await h.http.get("/api/providers/1/models")).json()
    assert models[1] == {"id": "smart-1", "input_usd": 3.0, "output_usd": 15.0, "context": 200000}


async def rpc(client: httpx.AsyncClient, method: str, params: dict[str, Any]) -> dict[str, Any]:
    body = {"jsonrpc": "2.0", "id": 1, "method": method, "params": params}
    r = await client.post("/", json=body, headers={"Accept": "application/json, text/event-stream"})
    assert r.status_code == 200, r.text
    out: dict[str, Any] = r.json()
    return out


async def test_mcp(h: Harness) -> None:
    mcp = build_mcp(h.app)
    _, write = h.store.create_token("agent", "write", None, None)
    _, read = h.store.create_token("watcher", "read", None, None)

    def client(token: str) -> httpx.AsyncClient:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        return httpx.AsyncClient(
            transport=httpx.ASGITransport(app=mcp), base_url="http://mcp", headers=headers
        )

    from asgi_lifespan import LifespanManager

    async with LifespanManager(mcp):
        async with client("") as c:
            assert (await c.post("/", json={})).status_code == 401
            assert (await c.get("/health")).status_code == 200
        async with client("wrong") as c:
            assert (await c.post("/mcp", json={})).status_code == 401
        async with client(write) as c:
            tools = (await rpc(c, "tools/list", {}))["result"]["tools"]
            assert {"start_research", "get_report", "list_profiles"} <= {t["name"] for t in tools}
            assert all(t["description"] for t in tools)

            async def tool(name: str, **args: Any) -> Any:
                out = (await rpc(c, "tools/call", {"name": name, "arguments": args}))["result"]
                return out.get("isError"), out["content"][0]["text"]

            _, text = await tool("start_research", query="Widget X200", profile="best_price")
            rid = json.loads(text)["id"]
            await h.wait(rid)
            h.store.update(rid, project="Workshop")
            _, text = await tool("get_project", project="workshop")
            assert json.loads(text)["researches"][0]["id"] == rid
            _, text = await tool("ask_project", project="Workshop", question="Which shop?")
            assert json.loads(text)["sources"][0]["in"][0]["research_id"] == rid
            _, text = await tool(
                "get_records", project="Workshop", query="cheap", since="2026-01-01"
            )
            assert json.loads(text)["records"][0]["research_id"] == rid
            _, text = await tool("get_records", research_id=rid, limit=1)
            assert len(json.loads(text)["records"]) == 1
            for wrong in (
                {},
                {"research_id": rid, "project": "x"},
                {"research_id": rid, "query": "x"},
            ):
                assert (await tool("get_records", **wrong))[0]
            error, text = await tool("get_project", project="none")
            assert error and "unknown_project" in text and "Workshop" in text
            error, text = await tool(
                "start_research", query="Widget", profile="best_price", max_cost_eur=0.01
            )
            assert error and "cap_too_low" in text and "nothing was spent" in text
            _, text = await tool("get_research", research_id=rid, wait_seconds=5)
            assert json.loads(text)["status"] == "completed"
            assert json.loads(text)["stop_reason"] == "passes"
            _, text = await tool("get_report", research_id=rid)
            assert "Cheap shop" in text
            assert h.store.research(rid)["caller"] == "agent"
            error, text = await tool("get_report", research_id="none")
            assert error and "unknown_research" in text
        async with client(read) as c:
            body = {"name": "start_research", "arguments": {"query": "Widget"}}
            out = (await rpc(c, "tools/call", body))["result"]
            assert out["isError"] and "token_not_allowed" in out["content"][0]["text"]
