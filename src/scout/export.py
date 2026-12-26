"""A research as Markdown (for people and agents) or CSV (its data table)."""

import csv
import io
import re
from typing import Any

from scout import prompts
from scout.domain.profile import RecordSpec
from scout.domain.urls import domain_of

WORDS = {
    "fr": {
        "answer": "Réponse", "findings": "Points clés", "contradictions": "Contradictions",
        "gaps": "Ce qui reste inconnu", "next": "Pour aller plus loin", "sources": "Sources",
        "groups": "Regroupements", "partial": "Recherche écourtée : résultats partiels.",
        "high": "confiance forte", "medium": "confiance moyenne", "low": "confiance faible",
        "trust": "fiabilité", "count": "source(s)", "unverified": "non retrouvé dans la page",
        "more": "lignes de plus. Agents : outil get_records", "without": "sans",
        "limits": "Limites et hypothèses", "assumption": "Hypothèse",
        "abstract": "résumé seulement", "excerpts": "lue en partie", "archived": "copie archivée",
        "engines_off": "Moteurs du profil non branchés : {engines}",
        "engine_failed": "{engine} n'a pas répondu à une requête ({error})",
        "pass_failed": "Aucun moteur n'a répondu au passage {iteration}",
        "analysis_failed": "Des pages n'ont pas pu être analysées ({error})",
        "group_failed": "Le regroupement des données a échoué",
        "group_partial": "Seule une partie des données a été regroupée",
        "findings_removed": "{count} affirmation(s) sans source retirée(s)",
        "budget_research": "Plafond de la recherche atteint",
        "budget_month": "Plafond du mois atteint",
        "budget_token": "Plafond du jeton atteint",
        "budget_project": "Plafond du projet atteint",
        "pages_not_analysed": "{failed} pages sur {total} n'ont pas pu être analysées",
        "queries_failed": "{failed} requêtes sur {total} sont restées sans réponse",
        "resume_failed": "La dernière reprise a échoué ({error}) : rapport d'avant",
        "stopped_by_user": "Recherche conclue avant la fin, à la demande",
        "stopped_too_long": "Durée maximale atteinte",
    },
    "en": {
        "answer": "Answer", "findings": "Key findings", "contradictions": "Contradictions",
        "gaps": "What remains unknown", "next": "Going further", "sources": "Sources",
        "groups": "Groups", "partial": "Research cut short: partial results.",
        "high": "high confidence", "medium": "medium confidence", "low": "low confidence",
        "trust": "trust", "count": "source(s)", "unverified": "not found in the page",
        "more": "more rows. Agents: tool get_records", "without": "without",
        "limits": "Limits and assumptions", "assumption": "Assumption",
        "abstract": "abstract only", "excerpts": "read in part", "archived": "archived copy",
        "engines_off": "Engines of the profile not connected: {engines}",
        "engine_failed": "{engine} did not answer a query ({error})",
        "pass_failed": "No engine answered during pass {iteration}",
        "analysis_failed": "Some pages could not be analysed ({error})",
        "group_failed": "Grouping the data failed",
        "group_partial": "Only part of the data was grouped",
        "findings_removed": "{count} statement(s) without source removed",
        "budget_research": "Cap of the research reached",
        "budget_month": "Cap of the month reached",
        "budget_token": "Cap of the token reached",
        "budget_project": "Cap of the project reached",
        "pages_not_analysed": "{failed} pages out of {total} could not be analysed",
        "queries_failed": "{failed} queries out of {total} had no answer",
        "resume_failed": "The last resumption failed ({error}): report from before",
        "stopped_by_user": "Research concluded early, on request",
        "stopped_too_long": "Maximum duration reached",
    },
}  # fmt: skip


def _cell(value: Any) -> str:
    return re.sub(r"\s+", " ", str("" if value is None else value)).replace("|", "\\|")


def limits(research: dict[str, Any], w: dict[str, str]) -> list[str]:
    """What the reader must know: what went wrong, what was assumed."""
    out = []
    for warning in research["warnings"]:
        if text := w.get(warning["code"]):
            for k, v in warning.items():
                text = text.replace(f"{{{k}}}", ", ".join(v) if isinstance(v, list) else str(v))
            out.append(text)
    return out + [f"{w['assumption']}: {a}" for a in research["plan"].get("assumptions", [])]


def markdown(
    research: dict[str, Any],
    sources: list[dict[str, Any]],
    records: list[dict[str, Any]],
    groups: list[dict[str, Any]],
    spec: RecordSpec | None,
) -> str:
    w = WORDS.get(research["params"]["language"], WORDS["en"])
    report = research["report"]
    out = [f"# {research['plan']['title']}", f"> {research['query']}"]
    if research["status"] == "partial":
        out.append(f"**{w['partial']}**")
    out += [f"## {w['answer']}", report["answer"], f"## {w['findings']}"]
    out.append(
        "\n".join(
            f"- {f['text']} {''.join(f'[{n}]' for n in f['sources'])} ({w[f['confidence']]})"
            for f in report["findings"]
        )
    )
    out.append(report["body"])
    if groups:
        out.append(f"## {w['groups']}")
        out.append(
            "\n".join(
                f"- **{g['title']}** ({g['sources']} {w['count']}) {g['summary']}" for g in groups
            )
        )
    if records and spec:
        out.append(f"## {spec.name}")
        head = [f.label for f in spec.fields] + [w["sources"]]
        lines = ["| " + " | ".join(map(_cell, head)) + " |", "|" + "---|" * len(head)]
        for r in records[:60]:
            cells = [
                _cell(prompts.plain(r["data"].get(f.key)))
                + (" (?)" if f.key in r["unverified"] else "")
                + (
                    f" ({w['without']} {', '.join(r['missing'][f.key])})"
                    if f.key in r["missing"]
                    else ""
                )
                for f in spec.fields
            ]
            lines.append(
                "| "
                + " | ".join([*cells, "".join(f"[{n}]" for n in (r["number"], *r["also"]))])
                + " |"
            )
        out.append("\n".join(lines))
        if any(r["unverified"] for r in records[:60]):
            out.append(f"(?) {w['unverified']}")
        if len(records) > 60:
            out.append(f"+ {len(records) - 60} {w['more']}")
    for key, label in (("contradictions", w["contradictions"]), ("gaps", w["gaps"]), ("next_steps", w["next"])):  # fmt: skip
        if report[key]:
            out += [f"## {label}", "\n".join(f"- {x}" for x in report[key])]
    if known := limits(research, w):
        out += [f"## {w['limits']}", "\n".join(f"- {x}" for x in known)]
    out.append(f"## {w['sources']}")
    out.append(
        "\n".join(
            f"{s['number']}. [{_cell(s['title']) or domain_of(s['url'])}]({s['url']}) "
            f"({', '.join(x for x in (domain_of(s['url']), s['published']) if x)}, {w['trust']} {s['trust']}/100"
            f"{', ' + w[s['partial']] if s['partial'] else ''})"
            for s in sources
            if s["number"]
        )
    )
    if research["project"]:
        out.insert(2, f"_{_cell(research['project'])}_")
    return "\n\n".join(x for x in out if x) + "\n"


def to_csv(records: list[dict[str, Any]], spec: RecordSpec, language: str) -> str:
    """Opens in Excel: byte order mark, « ; » and decimal comma in French."""
    french = language == "fr"
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=";" if french else ",")
    writer.writerow([*(f.label for f in spec.fields), "Source", "URL"])
    for r in records:
        row = []
        for f in spec.fields:
            v = r["data"].get(f.key)
            if isinstance(v, int | float):
                v = prompts.plain(v)
                v = v.replace(".", ",") if french else v
            elif isinstance(v, str) and v[:1] in "=+-@\t\r":
                v = "'" + v  # text of the web: never a formula
            row.append("" if v is None else v)
        writer.writerow([*row, " ".join(map(str, (r["number"], *r["also"]))), r["url"]])
    return "\ufeff" + buffer.getvalue()
