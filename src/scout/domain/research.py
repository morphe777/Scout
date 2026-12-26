"""Rules of a research: depth, states, order of the pages to read, citations.

R-30  Depth: quick = one pass, half the volume; standard = the profile; deep = one more pass and
      double the volume.
R-31  A page is read once per research, whatever the number of engines that found it.
R-32  At most a third of the pages of a pass come from one site (at least 3), except from the
      preferred sites and the content brought by an engine.
R-33  Every finding cites at least one source of the research; a citation to an unknown source
      is removed, a finding left without source is not delivered.
R-33b A report left without any sourced finding is asked again once, then the research fails.
R-34  A research is « partial » when it ended before its plan (cap, stop asked, failures).
"""

import re
from collections import Counter
from math import ceil
from typing import Any, Literal

from scout.domain.profile import Profile
from scout.domain.urls import domain_of, in_domains

Depth = Literal["quick", "standard", "deep"]
ACTIVE = ("queued", "running")
DONE = ("completed", "partial")
RELEVANT = 35  # below, a page read is not used


def volume(profile: Profile, depth: Depth) -> tuple[int, int, int]:
    """R-30: (passes, queries per pass, pages per pass)."""
    if depth == "quick":
        return 1, max(2, ceil(profile.queries / 2)), max(3, ceil(profile.pages / 2))
    if depth == "deep":
        return profile.iterations + 1, min(40, profile.queries * 2), min(100, profile.pages * 2)
    return profile.iterations, profile.queries, profile.pages


def order(candidates: list[dict[str, Any]], profile: Profile) -> list[dict[str, Any]]:
    """Found by several queries first, then preferred sites, then engine rank."""

    def score(c: dict[str, Any]) -> float:
        value: float = 1.0 / (1 + (c["score"] or 0)) + 0.5 * (c["hits"] - 1)
        value += 1.0 if in_domains(c["url"], profile.preferred_domains) else 0
        value += 0.3 if c["content"] else 0
        return value

    return sorted(candidates, key=score, reverse=True)


def pick(ranked: list[dict[str, Any]], pages: int, profile: Profile) -> list[dict[str, Any]]:
    """R-32: the best pages without letting one site take all the room."""
    limit = max(3, ceil(pages / 3))
    per_site: Counter[str] = Counter()
    out: list[dict[str, Any]] = []
    for c in ranked:
        site = domain_of(c["url"])
        free = bool(c["content"]) or in_domains(c["url"], profile.preferred_domains)
        if not free and per_site[site] >= limit:
            continue
        per_site[site] += 1
        out.append(c)
        if len(out) == pages:
            break
    return out


_CITATION = re.compile(r"\[(\d+(?:\s*[,;]\s*\d+)*)\]")


def fix_citations(text: str, known: set[int]) -> str:
    """R-33: « [3, 99] » becomes « [3] » when source 99 does not exist."""

    def keep(m: re.Match[str]) -> str:
        numbers = [int(n) for n in re.findall(r"\d+", m[1])]
        return "".join(f"[{n}]" for n in numbers if n in known)

    return re.sub(r" +([.,;])", r"\1", _CITATION.sub(keep, text))


def check_report(report: dict[str, Any], known: set[int]) -> tuple[dict[str, Any], int]:
    """R-33. Returns the report and the number of findings removed."""
    kept = []
    for f in report["findings"]:
        sources = list(dict.fromkeys(n for n in f["sources"] if n in known))
        if sources:
            kept.append({**f, "text": fix_citations(f["text"], known), "sources": sources})
    removed = len(report["findings"]) - len(kept)
    return {
        **report,
        "answer": fix_citations(report["answer"], known),
        "body": fix_citations(report["body"], known),
        **{
            k: [fix_citations(x, known) for x in report[k]]
            for k in ("contradictions", "gaps", "next_steps")
        },
        "findings": kept,
    }, removed
