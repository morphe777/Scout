"""Addresses: one key per page, domains, and what must never be fetched."""

import ipaddress
import re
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
