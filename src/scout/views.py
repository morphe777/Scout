"""What the API shows of a research."""

import json
from typing import Any

from scout.domain.calls import TYPE_OF
from scout.domain.clock import iso
from scout.domain.profile import Profile
from scout.domain.research import volume
from scout.domain.urls import domain_of
from scout.pipeline import coverage, research_records
from scout.store import SUM_USD, Store


def sources(store: Store, research_id: str) -> list[dict[str, Any]]:
    rows = store.all(
        """SELECT id, number, url, title, status, reason, via, engines, angle, published, relevance,
           trust, trust_reason, kind, bias, extract, iteration, partial, facts, flags,
           answers, copy_of FROM sources
           WHERE research_id = ? AND status <> 'found'
           ORDER BY number IS NULL, number, id""",
        research_id,
    )
    for r in rows:
        r["domain"] = domain_of(r["url"])
        r["engines"] = json.loads(r["engines"])
        for key in ("bias", "facts", "flags", "answers"):
            r[key] = json.loads(r[key])
    return rows


def method(store: Store, r: dict[str, Any]) -> dict[str, Any]:
    """How the research was led, counted by the program: what a reader needs to judge it."""
    found = store.one(
        """SELECT count(*) AS found, coalesce(sum(status IN ('used', 'discarded', 'failed')), 0) AS read,
           coalesce(sum(status = 'used'), 0) AS used,
           coalesce(sum(status = 'discarded'), 0) AS discarded,
           coalesce(sum(status = 'failed'), 0) AS failed,
           coalesce(sum(status = 'used' AND copy_of IS NOT NULL), 0) AS copies,
           coalesce(sum(status = 'used' AND partial = 'snippet'), 0) AS excerpts
           FROM sources WHERE research_id = ?""",
        r["id"],
    )
    asked = store.one(
        """SELECT count(*) AS queries, coalesce(sum(results = 0), 0) AS empty,
           coalesce(sum(widened IS NOT NULL), 0) AS widened FROM queries WHERE research_id = ?""",
        r["id"],
    )
    kinds = store.all(
        "SELECT kind, count(*) AS n FROM sources WHERE research_id = ? AND status = 'used'"
        " AND copy_of IS NULL GROUP BY kind ORDER BY n DESC, kind",
        r["id"],
    )
    return {
        **(found or {}),
        **(asked or {}),
        "passes": r["iteration"],
        "planned": volume(Profile.model_validate(r["profile"]), r["params"]["depth"])[0],
        "kinds": {k["kind"] or "other": k["n"] for k in kinds},
        "coverage": coverage(store, r["id"]),
    }


def groups(store: Store, research_id: str) -> list[dict[str, Any]]:
    """The most frequent first; frequency = number of different sources."""
    return store.all(
        """SELECT g.id, g.title, g.summary, count(r.id) AS items, count(DISTINCT r.source_id) AS sources
           FROM groups g JOIN records r ON r.group_id = g.id WHERE g.research_id = ?
           GROUP BY g.id ORDER BY sources DESC, items DESC, g.id""",
        research_id,
    )


def records(store: Store, r: dict[str, Any]) -> dict[str, Any]:
    profile = Profile.model_validate(r["profile"])
    rows = research_records(store, r["id"], profile)
    return {
        "spec": None if profile.records is None else profile.records.model_dump(),
        "rows": rows,
        "groups": groups(store, r["id"]),
    }


def _progress(store: Store, r: dict[str, Any]) -> dict[str, Any]:
    passes, _, _ = volume(Profile.model_validate(r["profile"]), r["params"]["depth"])
    counts = store.one(
        """SELECT count(*) AS found, coalesce(sum(status <> 'found'), 0) AS selected,
           coalesce(sum(status IN ('used', 'discarded', 'failed')), 0) AS read,
           coalesce(sum(status = 'used'), 0) AS used,
           coalesce(sum(status = 'failed'), 0) AS failed
           FROM sources WHERE research_id = ?""",
        r["id"],
    )
    queries = store.one(
        "SELECT count(*) AS queries, coalesce(sum(status <> 'pending'), 0) AS queries_done"
        " FROM queries WHERE research_id = ?",
        r["id"],
    )
    return {"passes": passes, "pass": r["iteration"], **(counts or {}), **(queries or {})}


def summary(store: Store, r: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": r["id"],
        "title": (r["plan"] or {}).get("title") or r["query"][:80],
        "query": r["query"],
        "profile_id": r["profile_id"],
        # Empty until Scout has chosen.
        "profile_name": r["profile"]["name"] if r["profile_id"] else "",
        "project": r["project"],
        "watch_id": r["watch_id"],
        "caller": r["caller"],
        "status": r["status"],
        "stage": r["stage"],
        # R-83: why no other pass was made. Null: not over, or not known.
        "stop_reason": r["stop_reason"],
        "depth": r["params"]["depth"],
        "confidential": bool(r["params"].get("confidential")),
        "created_at": iso(r["created_at"]),
        "finished_at": iso(r["finished_at"]),
        "active_s": round(r["active_s"]),
        "cost_eur": store.spent(r["id"]),
        # Null: made before the dollars were kept.
        "cost_usd": store.spent_usd(r["id"]),
        "error": r["error"],
        "error_detail": r["error_detail"],
        "answer": (r["report"] or {}).get("answer"),
    }


def watch(store: Store, w: dict[str, Any], reader: str | None = None) -> dict[str, Any]:
    clause, args = store.readable(reader)
    runs = store.all(
        f"SELECT id FROM researches WHERE watch_id = ? AND {clause}"  # noqa: S608
        " ORDER BY created_at DESC LIMIT 5",
        w["id"], *args,
    )  # fmt: skip
    return {
        **{k: w[k] for k in ("id", "name", "every", "hour", "day", "error")},
        "request": json.loads(w["request"]),
        "enabled": bool(w["enabled"]),
        "next_at": iso(w["next_at"]) if w["enabled"] else None,
        "retry_at": iso(w["retry_at"]) if w["enabled"] else None,
        "runs": [summary(store, store.research(r["id"])) for r in runs],
    }


def detail(store: Store, r: dict[str, Any]) -> dict[str, Any]:
    events = store.all(
        "SELECT id, at, level, code, data FROM events WHERE research_id = ? ORDER BY id", r["id"]
    )
    questions = store.all(
        "SELECT id, at, caller, question, status, answer, enough, error FROM questions"
        " WHERE research_id = ?"
        " ORDER BY id",
        r["id"],
    )
    return {
        **summary(store, r),
        "context": r["context"],
        "params": r["params"],
        "progress": _progress(store, r),
        "method": method(store, r),
        "questions": r["questions"] if r["status"] == "needs_input" else [],
        "plan": r["plan"],
        "report": r["report"],
        "warnings": r["warnings"],
        "queries": store.all(
            "SELECT id, iteration, engine, text, angle, status, results, error, widened, undated FROM queries"
            " WHERE research_id = ? ORDER BY id",
            r["id"],
        ),
        "syntheses": [
            {"iteration": s["iteration"], **json.loads(s["data"])}
            for s in store.all(
                "SELECT * FROM syntheses WHERE research_id = ? ORDER BY iteration", r["id"]
            )
        ],
        "events": [{**e, "at": iso(e["at"]), "data": json.loads(e["data"])} for e in events],
        "follow_ups": [{**q, "at": iso(q["at"]), "enough": bool(q["enough"])} for q in questions],
        "costs": [
            {**c, "type": TYPE_OF.get(c["step"])}
            for c in store.all(
                f"""SELECT kind, service, model, step, count(*) AS calls,
                   sum(input_tokens) AS input_tokens, sum(output_tokens) AS output_tokens,
                   sum(cost_eur) AS eur, {SUM_USD} AS usd, sum(ms) AS ms, sum(error IS NOT NULL) AS errors
                   FROM calls WHERE research_id = ?
                   GROUP BY kind, service, model, step ORDER BY eur DESC, calls DESC""",  # noqa: S608
                r["id"],
            )
        ],
    }
