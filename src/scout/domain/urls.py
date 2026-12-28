"""Addresses: one key per page, domains, and what must never be fetched."""

import base64
import ipaddress
import re
from contextlib import suppress
from urllib.parse import parse_qsl, unquote, urlencode, urlsplit

_TRACKING = re.compile(
    r"^(utm_.*|gclid|fbclid|msclkid|srsltid|mc_[ce]id|igshid|ref_src|_hs\w+|yclid|dclid)$", re.I
)


def domain_of(url: str) -> str:
    return (urlsplit(url).hostname or "").lower().removeprefix("www.")


def site_of(text: str) -> str:
    """The first domain in a text written by a model or a person; empty if there is none."""
    m = re.search(r"(?:[a-z0-9](?:[a-z0-9-]*[a-z0-9])?\.)+[a-z]{2,}(?![a-z0-9-])", text.lower())
    return m.group().removeprefix("www.") if m else ""


def page_key(url: str) -> str:
    """R-05: two addresses of the same page give the same key (scheme, www, tracking, anchor)."""
    p = urlsplit(url.strip())
    query = urlencode(sorted((k, v) for k, v in parse_qsl(p.query, True) if not _TRACKING.match(k)))
    port = f":{p.port}" if p.port and p.port not in (80, 443) else ""
    path = unquote(p.path).rstrip("/")
    if thread := re.match(
        r"(?:\w+\.)?reddit\.com(?:/r/\w+)?/comments/(\w+)", domain_of(url) + path
    ):
        return f"reddit.com/comments/{thread[1]}"  # one thread, whatever its title or language
    return f"{domain_of(url)}{port}{path}" + (f"?{query}" if query else "")


def is_web(url: str) -> bool:
    try:
        p = urlsplit(url)
        _ = p.port
    except ValueError:
        return False
    return p.scheme in ("http", "https") and bool(p.hostname) and not p.username


_GOOGLE = re.compile(r"google\.(com|[a-z]{2,3})(\.[a-z]{2})?")


def redirect_target(url: str) -> str | None:
    """R-48. None: an ordinary address. Otherwise it belongs to an engine and sends elsewhere: the
    address written in it, or empty when only the engine knows it."""
    try:
        p = urlsplit(url)
        host, path = domain_of(url), p.path
        query = dict(parse_qsl(p.query))
    except ValueError:
        return None
    found = ""
    if _GOOGLE.fullmatch(host) and path in ("/url", "/goto", "/aclk"):
        found = next((query[k] for k in ("url", "q", "adurl") if is_web(query.get(k, ""))), "")
    elif host == "bing.com" and path.startswith(("/ck/", "/aclick")):
        code = query.get("u", "")
        with suppress(ValueError):
            found = base64.urlsafe_b64decode(code[2:] + "=" * (-len(code[2:]) % 4)).decode()
    elif host == "duckduckgo.com" and path.startswith("/l/"):
        found = query.get("uddg", "")
    elif host.endswith("search.yahoo.com") and (m := re.search(r"/RU=([^/]+)", path)):
        found = unquote(m[1])
    elif not (
        (host == "news.google.com" and re.match(r"/(rss/)?(articles|read)/", path))
        or (host == "vertexaisearch.cloud.google.com" and "redirect" in path)
    ):
        return None
    return found if is_web(found) else ""


def asks_robot(url: str) -> bool:
    """The engine wants a person: a page to agree to, or a test for robots."""
    host = domain_of(url)
    return host.startswith("consent.") or (
        bool(_GOOGLE.fullmatch(host)) and urlsplit(url).path.startswith("/sorry")
    )


def in_domains(url: str, domains: list[str]) -> bool:
    host = domain_of(url)
    return any(
        host == d or host.endswith("." + d)
        for d in (x.lower().strip().removeprefix("www.") for x in domains)
        if d
    )


def public_ip(address: str) -> bool:
    """R-06: only public addresses are read (no home network, no loopback, no metadata)."""
    try:
        ip = ipaddress.ip_address(address.split("%")[0])
    except ValueError:
        return False
    mapped = getattr(ip, "ipv4_mapped", None)
    if mapped is not None:
        ip = mapped
    return ip.is_global and not ip.is_multicast
