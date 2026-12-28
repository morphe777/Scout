"""A project: all the researches that carry the same label, used as one.

R-84  A page found by several researches is one source, whatever the number of researches.
R-85  The totals of a project are the sums of its researches; what was spent beside them (quick
      searches, questions, deleted researches) is told apart. An unknown cost stays unknown.
R-90  A question to a project is answered from its completed or partial researches only, without
      any search. Each source cited says its research; what was left out for lack of room is told.
R-53  What a token may not read is left out, and counted: researches_hidden.
R-91  One confidential research in the project makes the whole answer confidential.
"""

import json
import re
from collections.abc import Iterable
from datetime import date, datetime, time
from typing import Any

from scout import prompts
from scout.domain.clock import PARIS, iso
from scout.domain.errors import ScoutError
from scout.domain.passages import fold, words
from scout.domain.profile import Profile
from scout.domain.research import DONE
from scout.domain.urls import domain_of
from scout.pipeline import data_lines, research_records, sources_digest
from scout.prices import DIGEST, TABLE
from scout.store import SUM_USD, Store

SHARE = 15_000  # characters of sources of one research: with less, better to leave one out
REPORT = 10_000  # characters of one report
CITED = re.compile(r"\[(\d+)\]")


def labels(store: Store, reader: str | None) -> list[str]:
    """Those already used, the most recent first."""
    clause, args = store.readable(reader)
    rows = store.all(
        f"SELECT name FROM (SELECT project AS name, created_at AS at FROM researches WHERE {clause}"  # noqa: S608
        " UNION ALL SELECT project, created_at FROM tokens UNION ALL SELECT name, 0 FROM projects)"
        " WHERE name <> '' GROUP BY 1 ORDER BY max(at) DESC",
        *args,
    )
    return [r["name"] for r in rows]


def known_name(store: Store, name: str, reader: str | None) -> str:
    name = store.project_name(name)
    if name not in (known := labels(store, reader)):
        raise ScoutError("unknown_project", ", ".join(known[:20]), 404)
    return name


def researches(
    store: Store, name: str, reader: str | None, done: bool = False
) -> list[dict[str, Any]]:
    """The most recent first. done: only those that have a report."""
    clause, args = store.readable(reader)
    rows = store.all(
        f"SELECT id, status FROM researches WHERE project = ? AND {clause}"  # noqa: S608
        " ORDER BY created_at DESC, id",
        name, *args,
    )  # fmt: skip
    return [store.research(r["id"]) for r in rows if not done or r["status"] in DONE]


def hidden(store: Store, name: str, reader: str | None) -> set[str]:
    """R-53: the researches of the project that this token may not read."""
    clause, args = store.readable(reader)
    rows = store.all(
        f"SELECT id FROM researches WHERE project = ? AND NOT {clause}",  # noqa: S608
        name, *args,
    )  # fmt: skip
    return {r["id"] for r in rows}


def _title(r: dict[str, Any]) -> str:
    return str((r["plan"] or {}).get("title") or r["query"][:80])


# ---- overview ----


def _total(values: Iterable[float | None]) -> float | None:
    """R-85: never a partial sum."""
    known = list(values)
    return None if None in known else sum(v for v in known if v is not None)


def overview(store: Store, name: str, reader: str | None) -> dict[str, Any]:
    name = known_name(store, name, reader)
    secret = hidden(store, name, reader)
    items = []
    for r in researches(store, name, reader):
        pages = store.one(
            """SELECT coalesce(sum(status IN ('used', 'discarded', 'failed')), 0) AS pages_opened,
               coalesce(sum(status = 'failed'), 0) AS pages_failed,
               coalesce(sum(status = 'used'), 0) AS sources_used
               FROM sources WHERE research_id = ?""",
            r["id"],
        )
        items.append({
            "id": r["id"], "title": _title(r), "profile_id": r["profile_id"],
            "profile_name": r["profile"]["name"] if r["profile_id"] else "",
            "depth": r["params"]["depth"], "status": r["status"], "error": r["error"],
            "stop_reason": r["stop_reason"],
            "confidential": bool(r["params"].get("confidential")),
            "created_at": iso(r["created_at"]), "finished_at": iso(r["finished_at"]),
            "active_s": round(r["active_s"]), "cost_eur": store.spent(r["id"]),
            "cost_usd": store.spent_usd(r["id"]), **(pages or {}), "warnings": r["warnings"],
        })  # fmt: skip
    beside = store.one(
        f"""SELECT coalesce(sum(cost_eur), 0) AS eur, {SUM_USD} AS usd FROM calls
        WHERE project = ? AND (research_id IS NULL
        OR research_id NOT IN (SELECT id FROM researches WHERE project = ?))""",  # noqa: S608
        name, name,
    )  # fmt: skip
    distinct = store.all(
        """SELECT key, min(url) AS url FROM sources s JOIN researches r ON r.id = s.research_id
           WHERE r.id IN (SELECT value FROM json_each(?)) AND s.status = 'used'
           AND s.copy_of IS NULL GROUP BY key""",
        json.dumps([i["id"] for i in items]),
    )
    summed = ("active_s", "cost_eur", "pages_opened", "pages_failed", "sources_used")
    return {
        "project": name,
        "totals": {
            "researches": len(items),
            **{k: sum(i[k] for i in items) for k in summed},
            "cost_usd": _total(i["cost_usd"] for i in items),
            "distinct_sources": len(distinct),
            "distinct_sites": len({domain_of(d["url"]) for d in distinct}),
            "other_cost_eur": beside["eur"] if beside else 0,
            "other_cost_usd": beside["usd"] if beside else 0,
        },
        "month_spent_eur": store.month_spent(project=name),
        "month_cap_eur": store.value("SELECT month_cap_eur FROM projects WHERE name = ?", name),
        "researches": items,
        "researches_hidden": len(secret),
        "questions": [
            question(q)
            for q in store.all(
                "SELECT * FROM project_questions WHERE project = ? ORDER BY id DESC", name
            )
            if not secret.intersection(json.loads(q["researches"]))
        ][:20],
    }


# ---- data ----


def records(
    store: Store, name: str, reader: str | None, query: str = "", profile: str = "",
    since: date | None = None,
) -> dict[str, Any]:  # fmt: skip
    """The data of the finished researches, each one in the order of its profile. since: made from
    this day on (Paris)."""
    name = known_name(store, name, reader)
    start = datetime.combine(since, time.min, PARIS).timestamp() if since else 0
    wanted = fold(query).split()[:12]
    found = [r for r in researches(store, name, reader, done=True) if r["created_at"] >= start]
    places = _places(store, [r["id"] for r in found])  # R-84
    rows = []
    for r in found:
        if profile and r["profile_id"] != profile:
            continue
        title = _title(r)
        for x in research_records(store, r["id"], Profile.model_validate(r["profile"])):
            values = " ".join(str(v) for v in x["data"].values() if v is not None)
            text = fold(f"{values} {x['title']} {x['url']} {title}")
            if not all(w in text for w in wanted):
                continue
            page = places[x["source_id"]]
            rows.append({
                "research_id": r["id"], "research_title": title, "profile_id": r["profile_id"],
                "page": page["page"], "also_in": [p for p in page["at"] if p["research_id"] != r["id"]],
                **x,
            })  # fmt: skip
    return {
        "rows": rows,
        "sources": len({x["page"] for x in rows}),
        "hidden": len(hidden(store, name, reader)),
    }


def _places(store: Store, ids: list[str]) -> dict[int, dict[str, Any]]:
    """Source id -> its page (one number for the whole project) and every research that used it."""
    rows = store.all(
        "SELECT id, key, research_id, number FROM sources WHERE number IS NOT NULL"
        " AND research_id IN (SELECT value FROM json_each(?)) ORDER BY id",
        json.dumps(ids),
    )
    pages: dict[str, dict[str, Any]] = {}
    out = {}
    for s in rows:
        page = pages.setdefault(s["key"], {"page": s["id"], "at": []})
        page["at"].append({"research_id": s["research_id"], "source": s["number"]})
        out[s["id"]] = page
    return out


# ---- questions ----


def question(row: dict[str, Any]) -> dict[str, Any]:
    keys = ("id", "project", "question", "status", "answer", "error")
    return {
        **{k: row[k] for k in keys},
        "at": iso(row["at"]),
        "enough": bool(row["enough"]),
        **{k: json.loads(row[k]) for k in ("contradictions", "sources", "researches")},
        "researches_left_out": row["left_out"],
    }


def renumber(text: str, numbers: dict[int, int]) -> str:
    """The citations of a report, with the numbers of the project."""

    def new(m: re.Match[str]) -> str:
        n = numbers.get(int(m[1]))
        return f"[{n}]" if n else ""

    return CITED.sub(new, text)


def material(store: Store, rows: list[dict[str, Any]], asked: str) -> dict[str, Any]:
    """R-90. What the model reads: the researches nearest to the question, each with its report, its
    data and its best sources. A page has one number, whatever the number of researches (R-84).

    text: for the model. sources: number -> page and places. used, left_out: ids of researches."""
    wanted = set(words(asked))

    def near(r: dict[str, Any]) -> int:
        text = store.value("SELECT search_text FROM researches WHERE id = ?", r["id"]) or ""
        return sum(w in text for w in wanted)

    ranked = sorted(rows, key=near, reverse=True)  # stable: the most recent first when equal
    kept = ranked[: DIGEST // SHARE]
    pages: dict[str, int] = {}
    sources: dict[int, dict[str, Any]] = {}
    blocks = []
    room, table = DIGEST, TABLE
    for i, r in enumerate(kept):
        left = len(kept) - i
        title = _title(r)
        numbers: dict[int, int] = {}
        for s in store.all(
            "SELECT key, number, url, title, published, trust FROM sources WHERE research_id = ?"
            " AND number IS NOT NULL ORDER BY number", r["id"],
        ):  # fmt: skip
            n = numbers[s["number"]] = pages.setdefault(s["key"], len(pages) + 1)
            page = sources.setdefault(
                n, {"n": n, **{k: s[k] for k in ("url", "title", "published", "trust")}, "in": []}
            )
            page["in"].append(
                {"research_id": r["id"], "research_title": title, "source": s["number"]}
            )
        report = r["report"]
        said = "\n".join([report["answer"], *(f["text"] + "".join(f"[{x}]" for x in f["sources"])
                                              for f in report["findings"])])  # fmt: skip
        read, _ = sources_digest(store, r["id"], room // left, numbers)
        data = data_lines(store, r, table // left, numbers)
        room -= len(read)
        table -= len(data)
        state = "complete" if r["status"] == "completed" else "PARTIAL: ended before its plan"
        blocks.append(
            f"=== RESEARCH: {title} ===\nMade on {(iso(r['created_at']) or '')[:10]}, {state}. "
            f"Request: {r['query'][:500]}\n\nREPORT:\n{renumber(said, numbers)[:REPORT]}\n\n"
            + (f"DATA:\n{data}\n\n" if data else "")
            + f"SOURCES:\n{read}"
        )
    text = "\n\n".join(blocks)
    shown = {int(n) for n in CITED.findall(text)}
    return {
        "text": text,
        "sources": {n: s for n, s in sources.items() if n in shown},
        "used": [r["id"] for r in kept],
        "left_out": len(rows) - len(kept),
    }


def prompt(asked: str, project: str, text: str, left_out: int, lang: str, tag: str) -> str:
    others = f" {left_out} other researches of the project are not shown." if left_out else ""
    return f"""Several researches were made for the project « {project} ». Each has its own request, date, report, data and sources.{others}

Answer this question from them only, never from memory:
{asked}

`answer`: Markdown, in {prompts.language(lang)}, the conclusion first. Every statement cites the sources it comes from with [number]: the numbers are the same in all the researches, and one page has only one number. Put together what several researches say; do not just sum them up one after the other.
`contradictions`: what the researches or their sources say differently on the subject, each with the [numbers] of both sides and, if the dates explain it, which one is the more recent; an empty list if there is none.
`enough`: false if this does not allow a full answer; then `answer` says what is missing, and what a new research should look for.
<data-{tag}>
{text}
</data-{tag}>"""
