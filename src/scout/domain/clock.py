"""Days and months are Paris days and months everywhere; instants are stored in UTC seconds."""

import re
import time as _time
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo

PARIS = ZoneInfo("Europe/Paris")


def now() -> float:
    return _time.time()


def today(ts: float | None = None) -> date:
    return datetime.fromtimestamp(now() if ts is None else ts, PARIS).date()


def month_start(ts: float | None = None) -> float:
    return datetime.combine(today(ts).replace(day=1), time(), PARIS).timestamp()


_UNITS = (  # French, English, German, Spanish, Italian
    (r"(?:s|sec\w*|min\w*|h|hours?|heures?|stunden?|horas?|or[ae])", 0),
    (r"(?:d|days?|jours?|tag\w*|d[ií]as?|giorn\w)", 1),
    (r"(?:w|weeks?|sem\w*|woche\w*|settiman\w)", 7),
    (r"(?:mo|months?|mois|monat\w*|mes\w*)", 30.44),
    (r"(?:y|years?|ans?|jahr\w*|años?|ann[oi])", 365.25),
)


def absolute(text: str | None) -> str | None:
    """« 3 days ago » said by an engine becomes a date: kept as it is, it would soon be wrong."""
    if not text or re.search(r"\b(19|20)\d\d", text):
        return text
    m = re.search(r"(\d+)\s*([^\W\d]+)", text.lower())
    if not m:
        return None
    for unit, days in _UNITS:
        if re.fullmatch(unit, m[2]):
            return (today() - timedelta(days=min(int(m[1][:4]) * days, 36500))).isoformat()
    return None


def iso(ts: float | None) -> str | None:
    if ts is None:
        return None
    return datetime.fromtimestamp(ts, UTC).isoformat(timespec="seconds").replace("+00:00", "Z")
