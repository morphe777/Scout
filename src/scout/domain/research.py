"""Rules of a research: depth, states, order of the pages to read, citations.

R-30  Depth: quick = one pass, half the volume; standard = the profile; deep = one more pass and
      double the volume.
R-31  A page is read once per research, whatever the number of engines that found it.
R-32  At most a third of the pages of a pass come from one site (at least 3), half for a preferred
      site as long as others wait; the content brought by an engine is not concerned. At most half
      come from the citations of the papers found, at most 3 from the links of the pages read.
R-33  Every finding cites at least one source of the research; a citation to an unknown source
      is removed, a finding left without source is not delivered.
R-33b A report left without any sourced finding is asked again once, then the research fails.
R-37  The model that chooses the pages is shown the results of every query in turn, and those it has
      already turned down come last: an original angle is not crushed by the popular ones.
R-38  « Enough » is not only an opinion: a sub-question without any source gets one more pass, once;
      a pass that brought less than 2 new sources is the last one.
R-44  A query without any result is made again once, with fewer words.
R-44b A query on a site and a period that brings nothing is first made again without the period: the
      site matters more, and what is too old is marked. The whole web, after that, keeps the period.
R-45  A page that refuses to be read is replaced by the lines the search engine gave, if any; the
      reader of the report is told, and their trust is limited.
R-46  A site that refused three readings in a row is not tried again for 30 days, unless the
      requester gave the address.
R-47  A link followed was really in the page that gave it; Browserless never opens it.
R-48  An address that belongs to a search engine is replaced by the one of the page it leads to. If
      it cannot be found, the source is marked « hidden ».
R-34  A research is « partial » when it ended before its plan (cap, stop asked, failures).
R-83  It keeps why no other pass was made: all of them done, enough, nothing new, no new query, a
      cap, the maximum duration, or a stop asked.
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
SHOWN = 120  # results shown at most to the model that chooses
LINKS = 3
NEW_SOURCES = 2  # R-38


def volume(profile: Profile, depth: Depth) -> tuple[int, int, int]:
    """R-30: (passes, queries per pass, pages per pass)."""
    if depth == "quick":
        return 1, max(2, ceil(profile.queries / 2)), max(3, ceil(profile.pages / 2))
    if depth == "deep":
        return profile.iterations + 1, min(40, profile.queries * 2), min(100, profile.pages * 2)
    return profile.iterations, profile.queries, profile.pages


def narrower(queries: int, profile: Profile) -> int:
    """After the first pass the target is known: half the queries, except to explore."""
    return queries if profile.lateral else max(2, ceil(queries / 2))


def widen(text: str) -> str:
    """R-44: the same query without operators nor quotes, down to its three longest words."""
    plain = re.sub(r"-?\b(site|filetype|intitle|inurl):\S+|\b(OR|AND|NOT)\b|[()\"«»“”]", " ", text)
    words = [w for w in plain.split() if re.search(r"\w", w)]
    if len(words) > 3:
        long = sorted(range(len(words)), key=lambda i: (-len(words[i]), i))[:3]
        words = [words[i] for i in sorted(long)]
    return " ".join(words)


def order(candidates: list[dict[str, Any]], profile: Profile) -> list[dict[str, Any]]:
    """Found by several queries first, then preferred sites, then engine rank."""

    def score(c: dict[str, Any]) -> float:
        value: float = 1.0 / (1 + (c["score"] or 0)) + 0.5 * (c["hits"] - 1)
        value += 1.0 if in_domains(c["url"], profile.preferred_domains) else 0
        value += 0.3 if c["content"] else 0
        # Only a title: most often a paper that cannot be read. A link has its own words.
        value -= 0.0 if c["content"] or c["snippet"] or "link" in c["engines"] else 1.0
        # Older than what the profile asks (an unknown date is not an old one), or a site that
        # refused the last readings.
        value -= sum(1.0 for f in ("old", "unreadable") if f in c.get("flags", ""))
        return value

    return sorted(candidates, key=score, reverse=True)


def shortlist(
    candidates: list[dict[str, Any]], found_by: dict[int, list[int]], profile: Profile,
    size: int = SHOWN,
) -> list[dict[str, Any]]:  # fmt: skip
    """R-37. found_by: source id -> the queries that found it."""
    ranked = order(candidates, profile)
    lines: dict[int, list[dict[str, Any]]] = {}
    for c in ranked:
        if not c["shown"]:
            for q in found_by.get(c["id"], [0]):
                lines.setdefault(q, []).append(c)
    out: dict[int, dict[str, Any]] = {}
    waiting = [iter(lines[q]) for q in sorted(lines)]
    while waiting:
        still = []
        for line in waiting:
            for c in line:
                if c["id"] not in out:
                    out[c["id"]] = c
                    still.append(line)
                    break
        waiting = still
    return [*out.values(), *(c for c in ranked if c["shown"])][:size]


def pick(ranked: list[dict[str, Any]], pages: int, profile: Profile) -> list[dict[str, Any]]:
    """R-32: the best pages without letting one site take all the room."""
    third, half = max(3, ceil(pages / 3)), max(3, ceil(pages / 2))
    per_site: Counter[str] = Counter()
    taken: Counter[str] = Counter()
    out: list[dict[str, Any]] = []
    waiting = []
    for c in ranked:
        engines = c.get("engines") or ""
        way = next((e for e in ("citations", "link") if engines == f'["{e}"]'), "")
        if way and taken[way] >= (LINKS if way == "link" else half):
            continue
        site = domain_of(c["url"])
        preferred = in_domains(c["url"], profile.preferred_domains)
        if not c["content"] and per_site[site] >= (half if preferred else third):
            if preferred:
                waiting.append(c)
            continue
        taken[way] += 1
        per_site[site] += 1
        out.append(c)
        if len(out) == pages:
            break
    return [*out, *waiting][:pages]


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
