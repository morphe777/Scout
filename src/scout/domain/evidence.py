"""What a statement is worth: copies, nature of the sources, confidence.

R-16  A fact kept from a page comes with its exact passage; a passage that is not in the page is
      dropped, and the fact with it.
R-17  Pages that carry the same text count as one source.
R-35  The confidence said by the model is a ceiling, never a floor: « high » needs two independent
      sources of fair trust, or one first-hand source; what rests on excerpts only is « low ».
R-36  Every finding and the answer are compared with the passages of the sources they cite. What
      is not supported is marked and lowered, never removed: the judge may be wrong too.
R-39  Sources of one nature stay visible: a finding that only sellers support says so.
"""

import re
import zlib
from typing import Any

from scout.domain.passages import fold

# Nature of a page, chosen by the reader in this closed list.
NATURES = (
    "official", "study", "data", "press", "reference", "vendor", "testimony", "other",
)  # fmt: skip
FIRST_HAND = ("official", "study", "data")
LEVELS = ("low", "medium", "high")
CHECKS = ("supported", "partly", "unsupported")
FAIR = 60  # trust from which a source counts for « high »
SOLID = 75  # trust from which one first-hand source is enough
EXCERPT_TRUST = 40  # a page seen only through a search engine is never trusted more

SHINGLE = 5  # words
SKETCH = 64
SAME = 0.5
SHORT = 60  # shingles: below, two pages may look alike by chance


def sketch(text: str) -> list[int]:
    """A small print of a text: the lowest hashes of its runs of five words."""
    words = re.findall(r"\w+", fold(text))
    runs = {" ".join(words[i : i + SHINGLE]) for i in range(len(words) - SHINGLE + 1)}
    if len(runs) < SHORT:
        return []
    return sorted(zlib.crc32(r.encode()) for r in runs)[:SKETCH]


def same_text(a: list[int], b: list[int]) -> bool:
    """R-17, from the two prints only."""
    if not a or not b:
        return False
    lowest = sorted({*a, *b})[:SKETCH]
    both = {*a} & {*b}
    return sum(x in both for x in lowest) / len(lowest) >= SAME


def confidence(said: str, sources: list[dict[str, Any]], check: str | None = None) -> str:
    """R-35. sources: {"number", "trust", "kind", "partial", "copy_of", "flags"}."""
    read = [s for s in sources if s["partial"] != "snippet" and "retracted" not in s["flags"]]
    fair = {s["copy_of"] or s["number"] for s in read if (s["trust"] or 0) >= FAIR}
    first = any(s["kind"] in FIRST_HAND and (s["trust"] or 0) >= SOLID for s in read)
    best = "high" if len(fair) >= 2 or first else "medium" if read else "low"
    if check == "unsupported":
        best = "low"
    elif check == "partly" and best == "high":
        best = "medium"
    return min(said, best, key=LEVELS.index)


def only_vendors(sources: list[dict[str, Any]]) -> bool:
    """R-39."""
    return bool(sources) and all(s["kind"] == "vendor" for s in sources)
