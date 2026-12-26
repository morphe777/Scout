"""Long texts: which passages the model reads.

R-42  A text longer than the limit is not cut blindly at its beginning: the start is kept, then
      the passages that hold most of the words looked for, in their order. The reader of the
      report is told that the page was read in part.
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


def _split(text: str) -> list[str]:
    out = [""]
    for line in text.splitlines(keepends=True):
        while len(line) > PASSAGE:
            out.append(line[:PASSAGE])
            line = line[PASSAGE:]
        if len(out[-1]) + len(line) > PASSAGE:
            out.append("")
        out[-1] += line
    return [p for p in out if p.strip()]


def best_passages(text: str, looked_for: str, limit: int) -> tuple[str, bool]:
    """(text to read, whether something was left out)."""
    if len(text) <= limit:
        return text, False
    parts = _split(text)
    wanted = set(words(looked_for))
    found = [Counter(w for w in words(p) if w in wanted) for p in parts]
    spread = Counter(w for f in found for w in f)
    # A word present everywhere says little; several different words say more than one repeated.
    score = [sum(min(n, 3) / spread[w] for w, n in f.items()) for f in found]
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
