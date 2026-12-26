"""Long texts: which passages the model reads.

R-42  A text longer than the limit is not cut blindly at its beginning: the start is kept, then
      the passages that hold most of the words looked for, in their order. The reader of the
      report is told that the page was read in part. Acronyms written in capitals in the request
      count as words, however short.
"""

import re
import unicodedata
from collections import Counter

PASSAGE = 1500
GAP = "\n[...]\n"


def fold(text: object) -> str:
    """Without accents nor capitals."""
    plain = unicodedata.normalize("NFKD", str(text or "")).casefold()
    return "".join(c for c in plain if not unicodedata.combining(c))


def words(text: str) -> list[str]:
    return [w for w in re.findall(r"\w+", fold(text)) if len(w) > 3 or w.isdigit()]


def acronyms(text: str) -> set[str]:
    """« TVA », « DPE », "API": short, but often the very thing looked for."""
    return {fold(w) for w in re.findall(r"\b(?=\w*[A-Z])[A-Z0-9]{2,3}\b", text)}


def _split(text: str, size: int = PASSAGE) -> list[str]:
    out = [""]
    for line in text.splitlines(keepends=True):
        while len(line) > size:
            out.append(line[:size])
            line = line[size:]
        if len(out[-1]) + len(line) > size:
            out.append("")
        out[-1] += line
    return [p for p in out if p.strip()]


def _scores(parts: list[str], looked_for: str) -> list[float]:
    """A word present everywhere says little; several different words say more than one repeated."""
    short = acronyms(looked_for)
    wanted = {*words(looked_for), *short}
    found = [Counter(w for w in re.findall(r"\w+", fold(p)) if w in wanted) for p in parts]
    spread = Counter(w for f in found for w in f)
    return [sum(min(n, 3) / spread[w] for w, n in f.items()) for f in found]


def closest(text: str, looked_for: str, size: int = 700, count: int = 2) -> str:
    """The few passages of a page that are the nearest to a statement, in their order."""
    parts = _split(text, size)
    score = _scores(parts, looked_for)
    best = sorted(range(len(parts)), key=lambda i: -score[i])[:count]
    return GAP.join(parts[i].strip() for i in sorted(best))


def best_passages(text: str, looked_for: str, limit: int) -> tuple[str, bool]:
    """(text to read, whether something was left out)."""
    if len(text) <= limit:
        return text, False
    parts = _split(text)
    score = _scores(parts, looked_for)
    room = limit
    chosen: set[int] = set()
    start = max(1, limit // PASSAGE // 5)
    ranked = sorted(range(len(parts)), key=lambda i: (i >= start, -score[i] if i >= start else i))
    for i in ranked:
        if len(parts[i]) + len(GAP) <= room:
            chosen.add(i)
            room -= len(parts[i]) + len(GAP)
    out = ""
    last = -1
    for i in sorted(chosen):
        out += (GAP if i != last + 1 else "") + parts[i]
        last = i
    return out, True
