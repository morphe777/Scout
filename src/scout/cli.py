"""Command line: `scout serve`, `scout reset-password`."""

import argparse
import asyncio
import logging
import sys
from typing import Any

from scout import __version__
from scout.config import Settings
from scout.db import DataDirError, open_database


async def serve(settings: Settings, host: str, port: int, mcp_port: int) -> None:
    """Two addresses, one process: the interface and its API, and the MCP server."""
    import uvicorn

    from scout.app import create_app
    from scout.mcp_server import build_mcp

    app = create_app(settings)

    def server(target: Any, on: int, lifespan: Any) -> uvicorn.Server:
        return uvicorn.Server(
            uvicorn.Config(
                target,
                host=host,
                port=on,
                log_config=None,
                access_log=False,
                lifespan=lifespan,
                timeout_graceful_shutdown=2,
            )
        )

    servers = [server(app, port, "on"), server(build_mcp(app), mcp_port, "on")]
    tasks = [asyncio.create_task(s.serve()) for s in servers]
    await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    for s in servers:  # one without the other is useless: the container restarts
        s.should_exit = True
    await asyncio.gather(*tasks)


def main() -> int:
    parser = argparse.ArgumentParser(prog="scout", description=__doc__)
    parser.add_argument("--version", action="version", version=__version__)
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("serve", help="interface, API and MCP server")
    run.add_argument("--host", default="127.0.0.1")
    run.add_argument("--port", type=int, default=4640)
    run.add_argument("--mcp-port", type=int, default=4641)
    sub.add_parser("reset-password", help="forget the password; then restart to get a new code")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("trafilatura").setLevel(logging.CRITICAL)
    settings = Settings.from_env()
    try:
        if args.command == "reset-password":
            conn = open_database(settings.database)
            conn.execute("UPDATE app SET password_hash = NULL")
            conn.execute("DELETE FROM sessions")
            print("Password forgotten. Restart Scout: the new code is in its logs.")
            return 0
        asyncio.run(serve(settings, args.host, args.port, args.mcp_port))
    except DataDirError as e:
        logging.getLogger("scout").error("%s", e)
        return 2
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
