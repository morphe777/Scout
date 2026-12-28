"""The real app with a fake outside world: for the browser tests and to look at the interface.

python tests/fake_app.py --port 4648 --data /tmp/x [--seed]
"""

import argparse
import asyncio
import logging
from pathlib import Path

import uvicorn

from conftest import PASSWORD, Harness, make_services
from fake import World
from scout import auth
from scout.app import create_app
from scout.config import Settings
from scout.mcp_server import build_mcp


async def seed(h: Harness) -> None:
    """Password, models, engines, and one research of each kind."""
    h.store.run("UPDATE app SET password_hash = ?", auth.hash_password(PASSWORD))
    h.configure()
    h.http.cookies.set("scout_session", auth.open_session(h.store.conn))
    h.store.create_token("Agent", "write", None, 5.0, "Workshop")
    h.world.usage = {"prompt_tokens": 9000, "completion_tokens": 2500}
    request = {"query": "Best price for the Widget X200, new, delivered in France",
               "profile": "best_price", "depth": "quick", "project": "Workshop"}  # fmt: skip
    body = {"name": "Price of the X200", "request": request, "every": "week", "hour": 7}
    watch = (await h.http.post("/api/watches", json=body)).json()
    run = (await h.http.post(f"/api/watches/{watch['id']}/run")).json()
    await h.wait(run["id"])
    body |= {"name": "New offers of the X300", "every": "month", "day": 31}
    failed = (await h.http.post("/api/watches", json=body)).json()
    h.store.run("UPDATE watches SET error = 'llm_timeout' WHERE id = ?", failed["id"])
    await h.research(query="Where to buy the Widget X200 at the best price?", context="New only.")
    await h.research(query="Widget X500", max_cost_eur=0.12, project="Workshop")
    await h.research(profile="pain_points", query="What frustrates craftsmen with stock tools?")
    await h.research(
        profile="pain_points", query="What do craftsmen say of the X200?", project="Workshop"
    )
    h.world.project_answer["contradictions"] = [
        "One shop says 479 € [1], another one 499,90 € [2]."
    ]
    ask = {
        "project": "Workshop",
        "question": "Which shop is the cheapest, and what do its buyers say?",
    }
    await h.http.post("/api/projects/questions", json=ask)
    h.world.enough, h.world.bad_citation = True, True
    await h.research(profile="market", query="Which tools compete with the Widget X200?")
    h.world.search_fails, h.world.serper_status = True, 401
    await h.research(query="Best price for the Widget X300")
    h.world.search_fails, h.world.serper_status = False, 200
    h.world.enough, h.world.bad_citation, h.world.ask_questions = False, False, True
    await h.research(query="Widget X400?", can_ask=True)
    h.world.ask_questions = False


async def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=4648)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--seed", action="store_true")
    parser.add_argument("--slow", type=float, default=0.0, help="seconds for each model call")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s %(message)s")
    settings = Settings(data_dir=args.data, secret_key="test", secure_cookies=False)
    world = World()
    services = make_services(settings, world)
    app = create_app(settings, services)
    config = uvicorn.Config(app, host="0.0.0.0", port=args.port, log_config=None, access_log=False)
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.05)
    if args.seed:
        await seed(Harness(app, services, world))

    async def slow(_: str) -> None:
        await asyncio.sleep(args.slow)

    world.on_llm = slow
    mcp = uvicorn.Server(
        uvicorn.Config(
            build_mcp(app), host="0.0.0.0", port=args.port + 1, log_config=None, access_log=False
        )
    )
    mcp_task = asyncio.create_task(mcp.serve())
    print("Fake Scout ready", flush=True)
    await asyncio.wait([task, mcp_task], return_when=asyncio.FIRST_COMPLETED)
    server.should_exit = mcp.should_exit = True
    await asyncio.gather(task, mcp_task)


if __name__ == "__main__":
    asyncio.run(main())
