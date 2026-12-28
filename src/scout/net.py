"""HTTP clients: one for services chosen by the user, one for pages of the open web."""

import asyncio
import ipaddress
import socket
import ssl
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import httpcore
import httpx

from scout.domain.urls import public_ip

AGENT = "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/138.0 Safari/537.36"
API_AGENT = "scout-research/1.0"


def bad_certificate(e: Exception) -> bool:
    """R-26: signed by an authority that is not known here. Trying again changes nothing."""
    return "CERTIFICATE_VERIFY_FAILED" in str(e)


def no_answer(e: BaseException) -> str:
    """R-27: why a service gave no answer, as an error code. The cause is deep in the chain."""
    if bad_certificate(e if isinstance(e, Exception) else Exception()):
        return "engine_certificate"
    if isinstance(e, httpx.TimeoutException):
        return "engine_timeout"
    seen: list[BaseException] = []
    left: list[BaseException | None] = [e]
    while left:
        cause = left.pop()
        if cause is None or cause in seen:
            continue
        if isinstance(cause, socket.gaierror):
            return "engine_dns"
        if isinstance(cause, ConnectionRefusedError):
            return "engine_closed"
        seen.append(cause)
        left += [cause.__cause__, cause.__context__]
        if isinstance(cause, BaseExceptionGroup):
            left += cause.exceptions
    return "engine_unreachable"


def ssl_context(ca_file: Path) -> ssl.SSLContext:
    context = ssl.create_default_context()
    if ca_file.is_file():
        context.load_verify_locations(ca_file)
    return context


def service_client(ca_file: Path) -> httpx.AsyncClient:
    """APIs and services whose address the user typed in the admin."""
    return httpx.AsyncClient(
        verify=ssl_context(ca_file), timeout=30, headers={"User-Agent": API_AGENT}
    )


async def resolve_public(host: str) -> str:
    """R-06: the address to connect to; refuses a name that leads to a private network."""
    try:
        ipaddress.ip_address(host)
        found = [host]
    except ValueError:
        infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
        found = [str(i[4][0]) for i in infos]
    if not found or not all(public_ip(ip) for ip in found):
        raise httpcore.ConnectError(f"private address refused: {host}")
    return found[0]


class _PublicOnly(httpcore.AsyncNetworkBackend):
    """Resolves, checks, then connects to that very address: no second resolution to abuse."""

    def __init__(self) -> None:
        self._inner = httpcore.AnyIOBackend()

    async def connect_tcp(
        self,
        host: str,
        port: int,
        timeout: float | None = None,
        local_address: str | None = None,
        socket_options: Iterable[Any] | None = None,
    ) -> httpcore.AsyncNetworkStream:
        try:
            address = await resolve_public(host)
        except OSError as e:
            raise httpcore.ConnectError(str(e)) from e
        return await self._inner.connect_tcp(address, port, timeout, local_address, socket_options)

    async def connect_unix_socket(
        self, path: str, timeout: float | None = None, socket_options: Iterable[Any] | None = None
    ) -> httpcore.AsyncNetworkStream:
        raise httpcore.ConnectError("unix sockets are refused")

    async def sleep(self, seconds: float) -> None:
        await self._inner.sleep(seconds)


def web_client() -> httpx.AsyncClient:
    transport = httpx.AsyncHTTPTransport()
    transport._pool = httpcore.AsyncConnectionPool(
        ssl_context=ssl.create_default_context(),
        max_connections=20,
        network_backend=_PublicOnly(),
    )
    return httpx.AsyncClient(
        transport=transport,
        timeout=httpx.Timeout(20, connect=10),
        follow_redirects=True,
        max_redirects=6,
        trust_env=False,
        headers={
            "User-Agent": AGENT,
            "Accept": "text/html,application/xhtml+xml,application/pdf;q=0.9,*/*;q=0.8",
            "Accept-Language": "fr-FR,fr;q=0.9,en;q=0.8",
        },
    )
