"""A profile: how to lead one kind of research. Everything here is editable in the admin.

One engine runs every profile; the profile brings the method, the search engines, the sites,
the way to write keywords, the data to collect on each page and the shape of the report.
"""

import re
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, StringConstraints, model_validator
from pydantic import Field as F

from scout.domain.calls import CallType, ModelChoice

Text = Annotated[str, StringConstraints(strip_whitespace=True, max_length=6000)]
Short = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=80)]
Key = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,30}$")]
Domain = Annotated[
    str,
    StringConstraints(strip_whitespace=True, to_lower=True, pattern=r"^[a-z0-9.-]+\.[a-z]{2,}$"),
]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Field(Strict):
    key: Key
    label: Short
    type: Literal["text", "number", "price", "rating", "date", "quote"] = "text"
    help: Text = ""
    required: bool = False
    sum_of: list[Key] = []


class RecordSpec(Strict):
    """What to collect on each page, one line per item."""

    name: Short
    instructions: Text = ""
    fields: list[Field] = F(min_length=1, max_length=20)
    key_fields: list[Key] = []
    sort_by: str = ""
    sort_dir: Literal["asc", "desc"] = "asc"
    # Group similar records and count them (pain points, complaints).
    group: bool = False

    @model_validator(mode="after")
    def _known_keys(self) -> "RecordSpec":
        keys = [f.key for f in self.fields]
        if len(set(keys)) != len(keys):
            raise ValueError("two fields have the same key")
        used = [*self.key_fields, *(k for f in self.fields for k in f.sum_of)]
        used += [self.sort_by] if self.sort_by else []
        if unknown := [k for k in used if k not in keys]:
            raise ValueError(f"unknown field: {unknown[0]}")
        return self


class Profile(Strict):
    name: Short
    # Read by agents to choose a profile.
    description: Text
    method: Text
    query_guide: Text = ""
    trust_guide: Text = ""
    report_guide: Text = ""
    engines: list[str] = F(min_length=1)
    preferred_domains: list[Domain] = []
    excluded_domains: list[Domain] = []
    languages: list[Annotated[str, StringConstraints(pattern=r"^[a-z]{2}$")]] = ["fr", "en"]
    country: Annotated[str, StringConstraints(pattern=r"^[a-z]{2}$")] = "fr"
    max_age_days: int | None = F(default=None, ge=1, le=36500)
    # Pages already read are used again for so many days; null = the general setting.
    cache_days: int | None = F(default=None, ge=0, le=365)
    lateral: bool = False
    # Ways of searching beside keywords.
    look_first: bool = False  # a few broad queries before the plan, to learn the words
    citations: bool = False  # what the best papers cite, and what cites them
    links: bool = False  # the primary sources that the pages link to
    verify: bool = True  # the report is compared with its sources
    iterations: int = F(default=2, ge=1, le=6)
    queries: int = F(default=10, ge=1, le=40)
    pages: int = F(default=15, ge=1, le=100)
    max_cost_eur: float | None = F(default=None, gt=0)
    records: RecordSpec | None = None
    # Exceptions: for these types of call, this model instead of the general one.
    models: dict[CallType, ModelChoice] = {}


# Languages of the queries when a request changes the country and says nothing more.
LANGUAGES_OF = {
    "fr": ["fr"], "de": ["de"], "at": ["de"], "es": ["es"], "it": ["it"], "pt": ["pt"],
    "nl": ["nl"], "be": ["fr", "nl"], "ch": ["de", "fr"], "lu": ["fr", "de"], "pl": ["pl"],
    "se": ["sv"], "dk": ["da"], "no": ["no"], "fi": ["fi"], "cz": ["cs"], "gr": ["el"],
    "ro": ["ro"], "hu": ["hu"], "jp": ["ja"], "kr": ["ko"], "cn": ["zh"], "br": ["pt"],
    "mx": ["es"], "ca": ["en", "fr"], "gb": ["en"], "uk": ["en"], "us": ["en"], "ie": ["en"],
    "au": ["en"],
}  # fmt: skip


def for_request(p: Profile, params: dict[str, Any]) -> Profile:
    """The profile with what this one request asks: period, country, languages, sites."""
    changes = {k: params[k] for k in ("max_age_days", "country") if params.get(k)}
    country = changes.get("country", p.country)
    if country != p.country:
        # The sites of the usual country; all of them when the list is mostly of this country.
        away = [d for d in p.preferred_domains if not d.endswith(f".{p.country}")]
        changes["preferred_domains"] = away if len(away) * 2 > len(p.preferred_domains) else []
        if local := LANGUAGES_OF.get(country):
            changes["languages"] = list(dict.fromkeys([*local, "en"]))
    if params.get("languages"):
        changes["languages"] = params["languages"]
    if params.get("sites"):
        changes["preferred_domains"] = params["sites"]
    return Profile.model_validate({**p.model_dump(), **changes})


def slug(name: str) -> str:
    import unicodedata

    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "_", plain).strip("_")[:40] or "profile"
