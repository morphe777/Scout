"""Real researches on fixed questions, to compare two versions or two pairs of models.

Never run with the tests: it calls the real engines and models of a running Scout, and spends.
    SCOUT_TOKEN=... python tests/bench.py --url http://localhost:4640 --out new.json [--only science]
    python tests/bench.py --compare old.json new.json
"""

import argparse
import asyncio
import json
import os
import re
from pathlib import Path
from typing import Any

import httpx

QUESTIONS = Path(__file__).with_name("bench.json")


def score(
    question: dict[str, Any], report: dict[str, Any], detail: dict[str, Any]
) -> dict[str, Any]:
    r = report["report"]
    text = "\n".join([r["answer"], r["body"], *(f["text"] for f in r["findings"])])
    cited = {n for f in r["findings"] for n in f["sources"]}
    sites = {re.sub(r"^https?://(www\.)?([^/]+).*", r"\2", s["url"]) for s in report["sources"] if s["number"] in cited}  # fmt: skip
    checks = [f.get("check") for f in r["findings"]]
    return {
        "id": question["id"],
        "status": detail["status"],
        "expected": sum(bool(re.search(p, text, re.I)) for p in question["expect"]),
        "of": len(question["expect"]),
        "findings": len(r["findings"]),
        "unsupported": checks.count("unsupported"),
        "sources": len(report["sources"]),
        "sites_cited": len(sites),
        "seconds": detail["active_s"],
        "eur": round(detail["cost_eur"], 3),
        "warnings": [w["code"] for w in report["warnings"]],
        "types": by_type(detail["costs"]),
    }


def by_type(costs: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """What each type of call cost, with the models that served."""
    out: dict[str, dict[str, Any]] = {}
    for c in costs:
        if not c.get("type"):  # a search, or a version older than 0.3
            continue
        t = out.setdefault(c["type"], {"eur": 0.0, "seconds": 0.0, "calls": 0, "errors": 0, "models": []})  # fmt: skip
        t["eur"] = round(t["eur"] + c["eur"], 4)
        t["seconds"] = round(t["seconds"] + c["ms"] / 1000, 1)
        t["calls"] += c["calls"]
        t["errors"] += c["errors"]
        t["models"] = sorted({*t["models"], c["model"]})
    return out


def show_types(rows: list[dict[str, Any]]) -> None:
    """All the questions together, one line per type of call."""
    total: dict[str, list[dict[str, Any]]] = {}
    for r in rows:
        for name, t in r.get("types", {}).items():
            total.setdefault(name, []).append(t)
    if total:
        print("\ntype | eur | seconds per call | calls | errors | models")
    for name, parts in total.items():
        calls = sum(t["calls"] for t in parts)
        seconds = sum(t["seconds"] for t in parts) / max(1, calls)
        models = sorted({m for t in parts for m in t["models"]})
        eur, errors = sum(t["eur"] for t in parts), sum(t["errors"] for t in parts)
        print(f"{name} | {eur:.3f} | {seconds:.1f} | {calls} | {errors} | {', '.join(models)}")


async def one(client: httpx.AsyncClient, question: dict[str, Any], depth: str) -> dict[str, Any]:
    body = {"query": question["query"], "profile": question["profile"], "depth": depth, "project": "bench"}  # fmt: skip
    made = await client.post("/api/researches", json=body)
    made.raise_for_status()
    path = f"/api/researches/{made.json()['id']}"
    while True:
        detail = (await client.get(path, params={"wait": 50})).json()
        if detail["status"] not in ("queued", "running"):
            break
    if not detail["report"]:
        return {"id": question["id"], "status": detail["status"], "error": detail["error"]}
    report = (await client.get(f"{path}/report", params={"format": "json"})).json()
    return score(question, report, detail) | {"answer": report["report"]["answer"]}


async def run(url: str, only: list[str], depth: str) -> list[dict[str, Any]]:
    questions = [q for q in json.loads(QUESTIONS.read_text()) if not only or q["id"] in only]
    headers = {"Authorization": f"Bearer {os.environ['SCOUT_TOKEN']}"}
    async with httpx.AsyncClient(base_url=url, headers=headers, timeout=90) as client:
        return list(await asyncio.gather(*(one(client, q, depth) for q in questions)))


def show(rows: list[dict[str, Any]]) -> None:
    keys = ["id", "status", "expected", "of", "findings", "unsupported", "sources", "sites_cited", "seconds", "eur"]  # fmt: skip
    print(" | ".join(keys))
    for r in rows:
        print(" | ".join(str(r.get(k, "-")) for k in keys), r.get("error") or "")
    show_types(rows)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--url", default="http://localhost:4640")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--only", nargs="*", default=[])
    parser.add_argument("--depth", default="standard", choices=["quick", "standard", "deep"])
    parser.add_argument("--compare", nargs="+", type=Path)
    args = parser.parse_args()
    if args.compare:
        for path in args.compare:
            print(f"\n{path}")
            show(json.loads(path.read_text()))
        return
    rows = asyncio.run(run(args.url, args.only, args.depth))
    show(rows)
    if args.out:
        args.out.write_text(json.dumps(rows, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
