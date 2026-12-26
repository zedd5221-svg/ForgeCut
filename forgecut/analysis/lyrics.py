"""Lyrics as text: reading what the user pasted, also with times like [01:23.45], and finding the same words again."""

import re
import unicodedata
from dataclasses import dataclass
from functools import lru_cache

TIME = re.compile(r"[\[<](\d{1,3}):(\d{1,2}(?:[.:]\d{1,3})?)[\]>]")
NAMES = re.compile(r"^\s*\[[a-zA-Z#]+:[^\]]*\]\s*$")  # "[ar:Name]" in a file with times
PARTS = re.compile(r"^\s*[\[(](intro|verse|chorus|pre-?chorus|post-?chorus|bridge|outro|hook|refrain|instrumental|interlude|solo|break|drop|koro|part)\b[^\])]*[\])]\s*:?\s*$", re.IGNORECASE)
LONG_WORD = 60
CLOSE = 0.7  # how much two words must look the same: "going" and "goin'"


@dataclass(frozen=True)
class Given:
    """A line of the user."""

    words: tuple[str, ...]
    at: float | None = None  # when it starts, if that was written there
    times: tuple[float | None, ...] = ()  # the same for each word


def read_lyrics(text: str) -> list[Given]:
    """Titles of parts, such as [Chorus], are not sung. A line with several times is sung several times."""
    found, timed = [], False
    for row in text.splitlines():
        if NAMES.match(row) or PARTS.match(row):
            continue
        starts = []
        while m := re.match(r"\s*" + TIME.pattern, row):
            starts.append(_seconds(m))
            row = row[m.end() :]
        words, times, now = [], [], None
        for piece in re.split(r"(<\d{1,3}:\d{1,2}(?:[.:]\d{1,3})?>)|\s+", row):
            if not piece:
                continue
            if m := TIME.fullmatch(piece):
                now = _seconds(m)
            elif plain(piece):
                words.append(piece[:LONG_WORD])
                times.append(now)
                now = None
            elif words:  # a dash or a quote mark of its own
                words[-1] = (words[-1] + piece)[:LONG_WORD]
        if words:
            timed = timed or bool(starts)
            own = tuple(times) if any(t is not None for t in times) and len(starts) < 2 else ()
            found += [Given(tuple(words), at, own) for at in starts or [None]]
    return sorted(found, key=lambda g: g.at) if timed and all(g.at is not None for g in found) else found


def _seconds(m: re.Match) -> float:
    return int(m[1]) * 60 + float(m[2].replace(":", "."))


@lru_cache(maxsize=4096)
def plain(word: str) -> str:
    """Only its letters and numbers, without accents, so it can be compared."""
    flat = unicodedata.normalize("NFKD", word.casefold())
    return "".join(c for c in flat if c.isalnum())


@lru_cache(maxsize=65536)
def alike(a: str, b: str) -> float:
    """From 0 to 1, for two plain words."""
    if a == b:
        return 1.0
    if not a or not b or a[0] != b[0] and a[-1] != b[-1]:
        return 0.0
    from difflib import SequenceMatcher

    return SequenceMatcher(None, a, b, False).ratio()


def matched(a: list[str], b: list[str]) -> list[tuple[int, int]]:
    """Which words of two texts are the same, in order. Both are plain. As many as possible, and the best ones."""
    rows, wide = len(a), len(b)
    if not rows or not wide:
        return []
    best = [[0.0] * (wide + 1) for _ in range(rows + 1)]
    for i in range(rows - 1, -1, -1):
        now, below = best[i], best[i + 1]
        for j in range(wide - 1, -1, -1):
            same = alike(a[i], b[j])
            now[j] = max(below[j], now[j + 1], below[j + 1] + same * min(1.0, 0.5 + 0.1 * len(a[i])) if same >= CLOSE else 0.0)
    pairs, i, j = [], 0, 0
    while i < rows and j < wide:
        same = alike(a[i], b[j])
        if same >= CLOSE and abs(best[i][j] - best[i + 1][j + 1] - same * min(1.0, 0.5 + 0.1 * len(a[i]))) < 1e-9:
            pairs.append((i, j))
            i, j = i + 1, j + 1
        elif best[i][j] == best[i + 1][j]:
            i += 1
        else:
            j += 1
    return pairs
