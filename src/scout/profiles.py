"""Built-in profiles: structure here, words in i18n/profiles.<language>.json.

A built-in profile the user has not changed follows the app: its language and its updates.
"""

import json
from functools import cache
from pathlib import Path
from typing import Any

from scout.domain.profile import Profile

WEB = ["searxng", "serper", "perplexity"]

# field: (type, options)
STRUCTURE: dict[str, dict[str, Any]] = {
    "general": {
        "engines": [*WEB, "wikipedia"],
        "look_first": True,
        "links": True,
        "iterations": 2,
        "queries": 8,
        "pages": 12,
    },
    "exploration": {
        "engines": [*WEB, "reddit", "stackexchange", "hackernews", "wikipedia"],
        "lateral": True,
        "look_first": True,
        "iterations": 3,
        "queries": 15,
        "pages": 20,
        "records": {
            "fields": {
                "idea": ["text", "required"],
                "who": ["text"],
                "surprise": ["text"],
                "quote": ["quote"],
            },
            "key_fields": ["idea"],
            "group": True,
        },
    },
    "academic": {
        "engines": [
            "openalex",
            "semanticscholar",
            "europepmc",
            "arxiv",
            "crossref",
            "serper_scholar",
        ],
        "languages": ["en"],
        "look_first": True,
        "citations": True,
        "iterations": 2,
        "queries": 12,
        "pages": 20,
        "records": {
            "fields": {
                "title": ["text", "required"],
                "authors": ["text"],
                "year": ["number"],
                "design": ["text"],
                "sample": ["text"],
                "result": ["text", "required"],
                "limits": ["text"],
                "citations": ["number"],
                "doi": ["text"],
            },
            "key_fields": ["title"],
            "sort_by": "citations",
            "sort_dir": "desc",
        },
    },
    "best_price": {
        "engines": ["serper_shopping", *WEB],
        "languages": ["fr"],
        "max_age_days": 60,
        "cache_days": 0,  # a price is read the day it is given
        "iterations": 2,
        "queries": 12,
        "pages": 25,
        "preferred_domains": [
            "idealo.fr",
            "ledenicheur.fr",
            "dealabs.com",
            "leboncoin.fr",
            "backmarket.fr",
        ],
        "records": {
            "fields": {
                "product": ["text", "required"],
                "seller": ["text", "required"],
                "price": ["price", "required"],
                "shipping": ["price"],
                "total": ["price", "sum:price+shipping"],
                "currency": ["text"],
                "condition": ["text"],
                "availability": ["text"],
                "warranty": ["text"],
                "seen_on": ["date"],
            },
            "key_fields": ["product", "seller", "condition", "price"],
            "sort_by": "total",
        },
    },
    "customer_reviews": {
        "engines": [*WEB, "reddit", "appstore"],
        "max_age_days": 1095,
        "look_first": True,
        "iterations": 2,
        "queries": 12,
        "pages": 25,
        "preferred_domains": [
            "trustpilot.com",
            "quechoisir.org",
            "lesnumeriques.com",
            "reddit.com",
            "amazon.fr",
        ],
        "records": {
            "fields": {
                "theme": ["text", "required"],
                "sentiment": ["text", "required"],
                "quote": ["quote"],
                "rating": ["rating"],
                "usage": ["text"],
                "date": ["date"],
            },
            "key_fields": ["theme", "quote"],
            "group": True,
        },
    },
    "pain_points": {
        "engines": [*WEB, "reddit", "hackernews", "stackexchange", "appstore"],
        "max_age_days": 1825,
        "look_first": True,
        "iterations": 3,
        "queries": 15,
        "pages": 25,
        "preferred_domains": ["reddit.com"],
        "records": {
            "fields": {
                "pain": ["text", "required"],
                "who": ["text"],
                "quote": ["quote"],
                "workaround": ["text"],
                "tools": ["text"],
                "intensity": ["text"],
                "willing_to_pay": ["text"],
                "date": ["date"],
            },
            "key_fields": ["pain", "quote"],
            "group": True,
        },
    },
    "market": {
        "engines": [*WEB, "companies", "appstore", "hackernews", "github"],
        "max_age_days": 1095,
        "look_first": True,
        "iterations": 2,
        "queries": 14,
        "pages": 20,
        "preferred_domains": ["producthunt.com", "alternativeto.net", "g2.com", "capterra.fr"],
        "records": {
            "fields": {
                "name": ["text", "required"],
                "offer": ["text", "required"],
                "target": ["text"],
                "pricing": ["text"],
                "strengths": ["text"],
                "weaknesses": ["text"],
                "traction": ["text"],
                "website": ["text"],
            },
            "key_fields": ["name"],
            "sort_by": "name",
        },
    },
    "tech": {
        "engines": ["github", "stackexchange", "hackernews", *WEB],
        "languages": ["en"],
        "max_age_days": 1095,
        "look_first": True,
        "iterations": 2,
        "queries": 12,
        "pages": 18,
        "records": {
            "fields": {
                "name": ["text", "required"],
                "purpose": ["text", "required"],
                "license": ["text"],
                "maintenance": ["text"],
                "stars": ["number"],
                "strengths": ["text"],
                "weaknesses": ["text"],
                "website": ["text"],
            },
            "key_fields": ["name"],
            "sort_by": "stars",
            "sort_dir": "desc",
        },
    },
    "news": {
        "engines": ["serper_news", *WEB, "hackernews"],
        "max_age_days": 30,
        "cache_days": 0,
        "iterations": 1,
        "queries": 12,
        "pages": 20,
        "records": {
            "fields": {
                "event": ["text", "required"],
                "date": ["date"],
                "who": ["text"],
                "impact": ["text"],
            },
            "key_fields": ["event"],
            "group": True,
            "sort_by": "date",
            "sort_dir": "desc",
        },
    },
    "app_reviews": {
        "engines": ["appstore", *WEB, "reddit"],
        "iterations": 2,
        "queries": 10,
        "pages": 25,
        "max_age_days": 1095,
        "records": {
            "fields": {
                "app": ["text", "required"],
                "complaint": ["text", "required"],
                "quote": ["quote"],
                "wanted": ["text"],
                "rating": ["rating"],
                "version": ["text"],
                "date": ["date"],
            },
            "key_fields": ["app", "complaint", "quote"],
            "group": True,
        },
    },
    "rules": {
        "engines": [*WEB, "wikipedia"],
        "languages": ["fr"],
        "look_first": True,
        "links": True,
        "iterations": 2,
        "queries": 8,
        "pages": 12,
        "preferred_domains": [
            "service-public.fr",
            "legifrance.gouv.fr",
            "economie.gouv.fr",
            "impots.gouv.fr",
            "urssaf.fr",
            "anil.org",
        ],
        "records": {
            "fields": {
                "rule": ["text", "required"],
                "condition": ["text"],
                "amount": ["text"],
                "deadline": ["text"],
                "reference": ["text"],
                "in_force": ["text"],
            },
            "key_fields": ["rule", "reference"],
        },
    },
    "fact_check": {
        "engines": [*WEB, "wikipedia", "openalex"],
        "look_first": True,
        "links": True,
        "iterations": 2,
        "queries": 10,
        "pages": 15,
        "records": {
            "fields": {
                "evidence": ["text", "required"],
                "side": ["text", "required"],
                "quote": ["quote"],
                "origin": ["text"],
                "date": ["date"],
            },
            "key_fields": ["evidence", "origin"],
            "sort_by": "side",
        },
    },
}


def _spec(structure: dict[str, Any], words: dict[str, Any]) -> dict[str, Any]:
    fields = []
    for key, (kind, *options) in structure["fields"].items():
        text = words["fields"][key]
        label, help_text = text if isinstance(text, list) else (text, "")
        total: list[str] = next((o[4:].split("+") for o in options if o.startswith("sum:")), [])
        fields.append(
            {
                "key": key,
                "type": kind,
                "label": label,
                "help": help_text,
                "required": "required" in options,
                "sum_of": total,
            }
        )
    return {
        **structure,
        "fields": fields,
        "name": words["name"],
        "instructions": words.get("instructions", ""),
    }


@cache
def builtins(language: str) -> dict[str, Profile]:
    path = Path(__file__).parent / "i18n" / f"profiles.{language}.json"
    words = json.loads(path.read_text(encoding="utf-8"))
    out = {}
    for pid, structure in STRUCTURE.items():
        data = {**structure, **words[pid]}
        if "records" in structure:
            data["records"] = _spec(structure["records"], words[pid]["records"])
        out[pid] = Profile.model_validate(data)
    return out
