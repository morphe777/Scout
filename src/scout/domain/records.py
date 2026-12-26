"""Records: the structured data a profile asks for on each page (offers, frustrations, papers...).

R-10  A quote is kept only if it is really in the page.
R-11  A price or a number that cannot be found in the page is kept but marked « unverified ».
R-12  Same key fields = same record, kept once; what the best source leaves empty comes from the others.
R-13  Sorting uses real values; an empty value always comes last.
R-14  A total made without one of its parts (unknown shipping) says so.
"""

import re
import unicodedata
from typing import Any

from scout.domain.profile import Field, RecordSpec

NUMERIC = ("number", "price", "rating")


def _plain(text: str) -> str:
    """Letters and digits only, without accents: quotes and dashes vary from page to page."""
    text = "".join(c for c in unicodedata.normalize("NFKD", text) if not unicodedata.combining(c))
    return re.sub(r"[\W_]+", " ", text.lower()).strip()


def number(value: Any) -> float | None:
    """« 1 299,90 € », "1,299.90", 1299.9 -> 1299.9"""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int | float):
        return float(value)
    m = re.search(r"-?\d[\d\s.,'\u00a0\u202f]*", str(value))
    if not m:
        return None
    s = re.sub(r"[\s'\u00a0\u202f]", "", m.group()).rstrip(".,")
    last = max(s.rfind(","), s.rfind("."))
    if last >= 0:
        sep, decimals = s[last], len(s) - last - 1
        both = "," in s and "." in s
        thousands = not both and (s.count(sep) > 1 or (decimals == 3 and s[:last] != "0"))
        whole = re.sub(r"[.,]", "", s[:last])
        s = whole + s[last + 1 :] if thousands else f"{whole}.{s[last + 1 :]}"
    try:
        return float(s)
    except ValueError:
        return None


def _in_page(value: float, page: str) -> bool:
    """The number as it may be written on a page: 1299.9 → 1 299,90 / 1,299.90 / 1299.9 / 1299€90."""
    whole, cents = f"{abs(value):.2f}".split(".")
    groups = f"{int(whole):,}".split(",")
    head = r"[\s.,'\u00a0\u202f]?".join(groups)
    if cents == "00":
        tail = r"(?:[.,]0{1,2})?(?!\d)(?![.,]\d)"
    else:
        tail = rf"\s?[.,€$£]\s?{cents[0]}" + (r"0?" if cents[1] == "0" else cents[1]) + r"(?!\d)"
    return re.search(rf"(?<!\d){head}{tail}", page) is not None


def quoted(quote: str, page: str) -> bool:
    """R-10, R-16: whether these words are really in the page."""
    plain = _plain(quote)
    return len(plain) >= 8 and plain in _plain(page)


def clean(raw: dict[str, Any], spec: RecordSpec, page: str) -> tuple[dict[str, Any], list[str]]:
    """Typed values of one record, and the fields that could not be checked against the page."""
    data: dict[str, Any] = {}
    unverified: list[str] = []
    plain_page = ""
    for f in spec.fields:
        if f.sum_of:
            continue
        value = raw.get(f.key)
        if isinstance(value, str):
            value = value.strip() or None
        if value is None:
            data[f.key] = None
            continue
        if f.type in NUMERIC:
            value = number(value)
            if (
                value is not None
                and value != 0
                and f.type != "rating"
                and not _in_page(value, page)
            ):
                unverified.append(f.key)
        elif f.type == "quote":
            plain_page = plain_page or _plain(page)
            quote = _plain(str(value))
            if len(quote) < 8 or quote not in plain_page:
                value = None
        else:
            value = str(value)[:1000]
        data[f.key] = value
    _add_up(data, spec)
    return data, unverified


def _add_up(data: dict[str, Any], spec: RecordSpec) -> None:
    for f in spec.fields:
        if f.sum_of:
            parts = [data.get(k) for k in f.sum_of]
            # The first part is mandatory; a missing extra (shipping) counts as unknown = 0.
            data[f.key] = (
                None if parts[0] is None else round(sum(p for p in parts if p is not None), 2)
            )


def missing_parts(data: dict[str, Any], spec: RecordSpec) -> dict[str, list[str]]:
    """R-14: {"total": ["Shipping"]} when the total leaves out an unknown part."""
    labels = {f.key: f.label for f in spec.fields}
    out = {}
    for f in spec.fields:
        lacking = [labels[k] for k in f.sum_of if data.get(k) is None]
        if lacking and data.get(f.key) is not None:
            out[f.key] = lacking
    return out


def useful(data: dict[str, Any], spec: RecordSpec) -> bool:
    required = [f.key for f in spec.fields if f.required]
    return all(data.get(k) is not None for k in required) and any(
        v is not None for v in data.values()
    )


def record_key(data: dict[str, Any], spec: RecordSpec, source_id: int) -> str:
    keys = spec.key_fields or [f.key for f in spec.fields]
    parts = [_plain(str(data.get(k) if data.get(k) is not None else "")) for k in keys]
    return "|".join(parts) if any(parts) else f"#{source_id}"


def sort_value(data: dict[str, Any], field: Field) -> Any:
    v = data.get(field.key)
    if v is None:
        return None
    return v if field.type in NUMERIC else _plain(str(v))


def _complete(kept: dict[str, Any], other: dict[str, Any], spec: RecordSpec) -> None:
    data, more = kept["data"], other["data"]
    number = other.get("number")
    if number is not None and number != kept.get("number") and number not in kept["also"]:
        kept["also"].append(number)
    prices = {f.key for f in spec.fields if f.type == "price"}
    priced = any(data.get(k) is not None for k in prices)
    # An amount without the currency it was written in would be wrong.
    other_money = priced and data.get("currency") != more.get("currency")
    for f in spec.fields:
        if f.sum_of or data.get(f.key) is not None or more.get(f.key) is None:
            continue
        if other_money and (f.key in prices or f.key == "currency"):
            continue
        data[f.key] = more[f.key]
        if f.key in other["unverified"]:
            kept["unverified"].append(f.key)
    if not priced and any(data.get(k) is not None for k in prices):
        data["currency"] = more.get("currency", data.get("currency"))
    _add_up(data, spec)


def arrange(rows: list[dict[str, Any]], spec: RecordSpec) -> list[dict[str, Any]]:
    """R-12 and R-13. rows: {"data", "unverified", "source_id", "number"}, best sources first.
    Adds `also`: the numbers of the other sources that hold the same record."""
    seen: dict[str, dict[str, Any]] = {}
    for row in rows:
        kept = seen.setdefault(record_key(row["data"], spec, row["source_id"]), row)
        if kept is row:
            row["also"] = []
        else:
            _complete(kept, row, spec)
    out = list(seen.values())
    field = next((f for f in spec.fields if f.key == spec.sort_by), None)
    if field is None:
        return out
    known = [r for r in out if sort_value(r["data"], field) is not None]
    unknown = [r for r in out if sort_value(r["data"], field) is None]
    # Amounts in another currency are not comparable: the most frequent currency comes first.
    currencies = [str(r["data"].get("currency") or "") for r in known]
    main = max(set(currencies), key=currencies.count) if currencies else ""
    known.sort(key=lambda r: sort_value(r["data"], field), reverse=spec.sort_dir == "desc")
    known.sort(key=lambda r: str(r["data"].get("currency") or "") != main)
    return known + unknown
