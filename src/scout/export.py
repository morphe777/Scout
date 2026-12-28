"""A research as Markdown (for people and agents) or CSV (its data table)."""

import csv
import io
import re
from typing import Any

from scout import prompts
from scout.domain.profile import RecordSpec
from scout.domain.urls import domain_of

WORDS: dict[str, dict[str, Any]] = {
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
        "group_failed": "Le regroupement des données a échoué ({error})",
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
        "sources_left_out": "{count} source(s) lue(s) mais laissée(s) hors du rapport, faute de place",
        "verify_failed": "Le rapport n'a pas pu être comparé à ses sources ({error})",
        "verify_partial": "{done} point(s) clé(s) sur {total} comparé(s) à leurs sources",
        "brief": "Version courte. Rapport complet : get_report avec format=\"markdown\"",
        "table": "{count} ligne(s) de données : outil get_records",
        "findings_doubtful": "{count} point(s) clé(s) non confirmé(s) par les sources citées",
        "answer_doubtful": "La réponse n'est pas confirmée par les sources citées",
        "partly": "confirmé en partie", "unsupported": "non confirmé par ses sources",
        "only_vendors": "affirmé seulement par des vendeurs", "copy": "même texte que",
        "snippet": "extrait du moteur seulement", "old": "hors période",
        "retracted": "signalée comme rétractée", "method": "Méthode",
        "counts": "{queries} requêtes en {passes} passage(s), {found} résultats, {read} pages lues, {used} retenues ({copies} copie(s), {excerpts} extrait(s) seulement), {discarded} hors sujet, {failed} illisibles",
        "select_failed": "Le choix des pages par l'IA a échoué ({error}) : ordre des moteurs utilisé",
        "report_without_ai": "Rapport rédigé sans IA, faute d'argent : les faits des sources, sans synthèse",
        "hidden": "adresse du moteur, page d'origine inconnue",
        "stop": "Fin de la collecte au passage {pass} sur {passes} : {reason}",
        "reasons": {
            "passes": "tous les passages prévus sont faits",
            "enough": "la relecture juge les éléments suffisants",
            "saturated": "le dernier passage n'apportait presque rien de nouveau",
            "no_query": "plus aucune requête nouvelle à faire",
            "stopped_by_user": "arrêt demandé",
            "stopped_too_long": "durée maximale atteinte",
            "budget_research": "plafond de la recherche atteint",
            "budget_month": "plafond du mois atteint",
            "budget_token": "plafond du jeton atteint",
            "budget_project": "plafond du projet atteint",
        },
        "independent": "source(s) indépendante(s)",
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
        "group_failed": "Grouping the data failed ({error})",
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
        "sources_left_out": "{count} source(s) read but left out of the report, for lack of room",
        "verify_failed": "The report could not be compared with its sources ({error})",
        "verify_partial": "{done} key finding(s) out of {total} compared with their sources",
        "brief": "Short version. Full report: get_report with format=\"markdown\"",
        "table": "{count} row(s) of data: tool get_records",
        "findings_doubtful": "{count} key finding(s) not confirmed by the sources cited",
        "answer_doubtful": "The answer is not confirmed by the sources cited",
        "partly": "confirmed in part", "unsupported": "not confirmed by its sources",
        "only_vendors": "said only by sellers", "copy": "same text as",
        "snippet": "search excerpt only", "old": "out of the period",
        "retracted": "marked as retracted", "method": "Method",
        "counts": "{queries} queries in {passes} pass(es), {found} results, {read} pages read, {used} kept ({copies} copies, {excerpts} excerpts only), {discarded} off topic, {failed} unreadable",
        "select_failed": "The choice of the pages by the AI failed ({error}): order of the engines used",
        "report_without_ai": "Report written without AI, for lack of money: the facts of the sources, no synthesis",
        "hidden": "address of the search engine, original page unknown",
        "stop": "Collection ended at pass {pass} of {passes}: {reason}",
        "reasons": {
            "passes": "every planned pass was made",
            "enough": "the review found the elements sufficient",
            "saturated": "the last pass brought almost nothing new",
            "no_query": "no new query left to make",
            "stopped_by_user": "stop asked",
            "stopped_too_long": "maximum duration reached",
            "budget_research": "cap of the research reached",
            "budget_month": "cap of the month reached",
            "budget_token": "cap of the token reached",
            "budget_project": "cap of the project reached",
        },
        "independent": "independent source(s)",
    },
}  # fmt: skip
# The codes that a warning gives as its cause. The others are shown as they are.
CAUSES = {
    "fr": {
        "engine_closed": "connexion refusée : service éteint, mauvais port ou pare-feu",
        "engine_dns": "adresse introuvable", "engine_timeout": "pas de réponse à temps",
        "engine_certificate": "certificat refusé", "engine_refused": "clé ou accès refusé",
        "engine_busy": "service occupé", "engine_unreachable": "service injoignable",
        "engine_unexpected": "un autre service répond à cette adresse",
        "engine_error": "erreur du service", "engine_off": "moteur débranché",
        "llm_error": "erreur du fournisseur d'IA", "llm_timeout": "IA trop lente",
        "llm_busy": "fournisseur d'IA occupé", "llm_unreachable": "fournisseur d'IA injoignable",
        "llm_bad_answer": "réponse de l'IA inutilisable", "llm_declined": "l'IA a refusé de répondre",
        "llm_rejected": "demande refusée par le fournisseur d'IA",
        "llm_certificate": "certificat du fournisseur d'IA refusé",
        "budget_research": "plafond de la recherche atteint", "budget_month": "plafond du mois atteint",
        "budget_token": "plafond du jeton atteint", "budget_project": "plafond du projet atteint",
        "cancelled": "annulée", "nothing_found": "rien trouvé",
    },
    "en": {
        "engine_closed": "connection refused: service off, wrong port or firewall",
        "engine_dns": "address not found", "engine_timeout": "no answer in time",
        "engine_certificate": "certificate refused", "engine_refused": "key or access refused",
        "engine_busy": "service busy", "engine_unreachable": "service unreachable",
        "engine_unexpected": "another service answers at this address",
        "engine_error": "error of the service", "engine_off": "engine not connected",
        "llm_error": "error of the AI provider", "llm_timeout": "AI too slow",
        "llm_busy": "AI provider busy", "llm_unreachable": "AI provider unreachable",
        "llm_bad_answer": "unusable answer of the AI", "llm_declined": "the AI refused to answer",
        "llm_rejected": "request refused by the AI provider",
        "llm_certificate": "certificate of the AI provider refused",
        "budget_research": "cap of the research reached", "budget_month": "cap of the month reached",
        "budget_token": "cap of the token reached", "budget_project": "cap of the project reached",
        "cancelled": "cancelled", "nothing_found": "nothing found",
    },
}  # fmt: skip


def _cell(value: Any) -> str:
    return re.sub(r"\s+", " ", str("" if value is None else value)).replace("|", "\\|")


def limits(
    research: dict[str, Any], w: dict[str, Any], method: dict[str, Any], lang: str
) -> list[str]:
    """What the reader must know: why it stopped, what went wrong, what was assumed."""
    out = []
    if reason := w["reasons"].get(research["stop_reason"]):  # R-83
        text = w["stop"].replace("{pass}", str(method["passes"]))
        out.append(text.replace("{passes}", str(method["planned"])).replace("{reason}", reason))
    causes = CAUSES.get(lang, CAUSES["en"])
    for warning in research["warnings"]:
        if text := w.get(warning["code"]):
            if "error" in warning:
                warning = {**warning, "error": causes.get(warning["error"], warning["error"])}
            for k, v in warning.items():
                text = text.replace(f"{{{k}}}", ", ".join(v) if isinstance(v, list) else str(v))
            out.append(text.replace(" ({error})", ""))  # older ones have no reason
    return out + [f"{w['assumption']}: {a}" for a in research["plan"].get("assumptions", [])]


def worth(finding: dict[str, Any], w: dict[str, Any]) -> list[str]:
    """The confidence, and what the check of the report found to say. Older reports have no check."""
    out = [w[finding["confidence"]]]
    out += [w[c] for c in (finding.get("check"),) if c in ("partly", "unsupported")]
    return out + ([w["only_vendors"]] if finding.get("only_vendors") else [])


def told(source: dict[str, Any], w: dict[str, Any]) -> str:
    out = [w[source["partial"]]] if source["partial"] else []
    out += [w[f] for f in ("old", "retracted", "hidden") if f in source["flags"]]
    out += [f"{w['copy']} [{source['copy_of']}]"] if source["copy_of"] else []
    return "".join(f", {x}" for x in out)


def markdown(
    research: dict[str, Any],
    sources: list[dict[str, Any]],
    records: list[dict[str, Any]],
    groups: list[dict[str, Any]],
    spec: RecordSpec | None,
    method: dict[str, Any],
    brief: bool = False,
) -> str:
    """brief (R-55): what an agent needs to answer, without the details, the data nor the sources
    that nothing cites. It says where to find them."""
    w = WORDS.get(research["params"]["language"], WORDS["en"])
    report = research["report"]
    out = [f"# {research['plan']['title']}", f"> {research['query']}"]
    if research["status"] == "partial":
        out.append(f"**{w['partial']}**")
    out += [f"## {w['answer']}", report["answer"], f"## {w['findings']}"]
    out.append(
        "\n".join(
            f"- {f['text']} {''.join(f'[{n}]' for n in f['sources'])} ({', '.join(worth(f, w))})"
            for f in report["findings"]
        )
    )
    if not brief:
        out.append(report["body"])
    if groups:
        out.append(f"## {w['groups']}")
        out.append(
            "\n".join(
                f"- **{g['title']}** ({g['sources']} {w['count']}) {g['summary']}" for g in groups
            )
        )
    if records and spec and not brief:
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
    if known := limits(research, w, method, research["params"]["language"]):
        out += [f"## {w['limits']}", "\n".join(f"- {x}" for x in known)]
    if brief:
        shown = {int(n) for n in re.findall(r"\[(\d+)\]", "\n".join(out))}
        shown |= {n for f in report["findings"] for n in f["sources"]}
        sources = [s for s in sources if s["number"] in shown]
        rows = [w["table"].replace("{count}", str(len(records)))] if records else []
        out.append("\n".join(f"- {x}" for x in (w["brief"], *rows)))
    counts = w["counts"].format(**{k: v for k, v in method.items() if isinstance(v, int)})
    covered = [f"- {c['question']} ({c['sources']} {w['independent']})" for c in method["coverage"]]
    if not brief:
        out += [f"## {w['method']}", "\n".join([f"- {counts}", *covered])]
    out.append(f"## {w['sources']}")
    out.append(
        "\n".join(
            f"{s['number']}. [{_cell(s['title']) or domain_of(s['url'])}]({s['url']}) "
            f"({', '.join(x for x in (domain_of(s['url']), s['published']) if x)}, {w['trust']} {s['trust']}/100"
            f"{told(s, w)})"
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
