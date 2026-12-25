"""Fitting a video into a target length, such as 30 seconds.

Without an AI key this can't know what a video is about. It looks for one connected part
that starts and ends with a whole sentence, moves along quickly, and opens well. Videos
without speech get the liveliest part of every scene instead.
"""

import re
from dataclasses import dataclass

import numpy as np

from ..analysis.result import MOTION_STEP, Analysis, Line
from .cutter import best_window, has_speech, scenes
from .speech import plain

STRONG = {"important", "secret", "never", "always", "best", "worst", "first", "biggest", "why", "how", "what", "because", "free", "mistake", "stop",
          "tip", "tips", "easy", "amazing", "crazy", "you", "importante", "sikreto", "dapat", "huwag", "wag", "paano", "bakit", "pinaka", "grabe", "ikaw", "kayo"}  # fmt: skip
WEAK_START = {"and", "but", "so", "because", "or", "then", "um", "uh", "at", "pero", "kaya", "kasi", "tapos", "o", "which", "that"}
GREETING = re.compile(r"(hi|hey|hello|yo|what'?s up|good (morning|afternoon|evening|day)|welcome|kumusta|kamusta|magandang (umaga|hapon|gabi|araw)|mabuhay|"
                      r"my name is|i'?m [a-z]+ and|ako (po )?si|it'?s me|in this video|today (we|i)'?(re|m| are| am)|sa video na (ito|to))\b")
Kept = tuple[float, float]


@dataclass(frozen=True)
class Piece:
    """A part that would play, before fitting the length."""

    media_id: str
    start: float
    end: float

    @property
    def length(self) -> float:
        return self.end - self.start


def fit_length(pieces: list[Piece], found: dict[str, Analysis], target: float) -> list[list[Kept]]:
    """For every piece, the parts of it to keep."""
    if sum(p.length for p in pieces) <= target * 1.02:
        return [[(p.start, p.end)] for p in pieces]
    if any(p.media_id in found and has_speech(found[p.media_id]) for p in pieces):
        return _best_talk(pieces, found, target)
    return _best_scenes(pieces, found, target)


# With speech


@dataclass(frozen=True)
class _Moment:
    piece: int
    start: float
    end: float
    score: float
    opens: float  # how good it is as the first sentence
    closes: bool  # the sentence is over


def _best_talk(pieces: list[Piece], found: dict[str, Analysis], target: float) -> list[list[Kept]]:
    moments = _moments(pieces, found)
    best, choice = -1.0, None
    lengths = np.array([m.end - m.start for m in moments])
    scores = np.array([m.score for m in moments]) * lengths
    for first, opening in enumerate(moments):
        total = score = 0.0
        for last in range(first, len(moments)):
            total += lengths[last]
            score += scores[last]
            if total > target * 1.03:
                break
            if total < target * 0.5:
                continue
            value = score / total + 0.6 * opening.opens + 0.3 * moments[last].closes + 0.8 * min(1, total / target)
            if value > best:
                best, choice = value, (first, last)
    if choice is None:  # one very long sentence: its first seconds are all that fits
        first = max(range(len(moments)), key=lambda n: moments[n].score + 0.6 * moments[n].opens)
        kept, room = [[] for _ in pieces], target
        for moment in moments[first:]:
            if room > 0.3:
                kept[moment.piece].append((moment.start, _word_end(found.get(pieces[moment.piece].media_id), moment, room)))
                room -= moment.end - moment.start
        return [_merge(k) for k in kept]
    kept = [[] for _ in pieces]
    for moment in moments[choice[0] : choice[1] + 1]:
        kept[moment.piece].append((moment.start, moment.end))
    return [_merge(k) for k in kept]


def _moments(pieces: list[Piece], found: dict[str, Analysis]) -> list[_Moment]:
    """Every piece divided where one sentence ends and the next starts."""
    moments = []
    for number, piece in enumerate(pieces):
        analysis = found.get(piece.media_id)
        lines = [line for line in (analysis.transcript.lines if analysis and analysis.transcript else ()) if line.end > piece.start and line.start < piece.end]
        if not lines:
            moments.append(_Moment(number, piece.start, piece.end, 0.3, 0, True))
            continue
        edges = [piece.start, *((a.end + b.start) / 2 for a, b in zip(lines, lines[1:])), piece.end]
        for line, start, end in zip(lines, edges, edges[1:]):
            if end - start > 0.05:
                moments.append(_Moment(number, start, end, _score(line), _opening(line), line.text.endswith((".", "?", "!"))))
    return moments


def _score(line: Line) -> float:
    words = [plain(w.text) for w in line.words]
    pace = min(1, len(words) / max(0.5, line.end - line.start) / 3.5)
    strong = min(1, sum(w in STRONG for w in words) / 3)
    sure = sum(w.sure for w in line.words) / len(words)
    return 0.5 * pace + 0.3 * strong + 0.2 * sure


def _opening(line: Line) -> float:
    words = [plain(w.text) for w in line.words]
    value = 0.4 * ("?" in line.text) + 0.3 * any(w in STRONG for w in words[:6]) + 0.2 * any(w.isdigit() for w in words) + 0.1 * line.text[:1].isupper()
    return value - 0.6 * (words[0] in WEAK_START)


def hook(found: Analysis, start: float, end: float) -> float | None:
    """Where a stronger sentence starts, when the first one only says hello. None when the start is fine."""
    lines = [l for l in (found.transcript.lines if found.transcript else ()) if l.start >= start - 0.05 and l.end <= end + 0.05][:6]
    if len(lines) < 3 or not GREETING.match(lines[0].text.lower().strip()):
        return None
    soon = [(a, b) for a, b in zip(lines, lines[1:]) if b.start - start < 10 and not GREETING.match(b.text.lower().strip())]
    if not soon or _opening(max(soon, key=lambda p: _opening(p[1]))[1]) < _opening(lines[0]) + 0.05:
        return None
    before, best = max(soon, key=lambda p: _opening(p[1]))
    return max(before.end + min(0.05, (best.start - before.end) / 2), best.start - 0.15)


def _word_end(found: Analysis | None, moment: _Moment, room: float) -> float:
    if moment.end - moment.start <= room:
        return moment.end
    words = found.transcript.words if found and found.transcript else []
    rooms = [min(b.start - a.end, 0.1) / 2 for a, b in zip(words, words[1:])] + [0.05]
    ends = [w.end + max(0, extra) for w, extra in zip(words, rooms) if moment.start < w.end + extra <= moment.start + room]
    return ends[-1] if ends else moment.start + room


def _merge(parts: list[Kept]) -> list[Kept]:
    done: list[Kept] = []
    for a, b in parts:
        if done and a - done[-1][1] < 0.01:
            done[-1] = (done[-1][0], b)
        else:
            done.append((a, b))
    return done


# Without speech


def _best_scenes(pieces: list[Piece], found: dict[str, Analysis], target: float) -> list[list[Kept]]:
    options = [(number, a, b) for number, piece in enumerate(pieces) for a, b in _scenes_of(piece, found, target)]
    most = max(1, int(target / 1.5))  # shorter than this is hard to watch
    if len(options) > most:
        options = sorted(sorted(options, key=lambda o: -_motion(found[pieces[o[0]].media_id], o[1], o[2]))[:most])
    kept: list[list[Kept]] = [[] for _ in pieces]
    room, left = target, sorted(options, key=lambda o: o[2] - o[1])  # short scenes first: what they don't use goes to the others
    for count, (number, a, b) in zip(range(len(left), 0, -1), left):
        a, b = best_window(found[pieces[number].media_id], a, b, max(0.5, room / count))
        kept[number].append((a, b))
        room -= b - a
    return [_merge(sorted(k)) for k in kept]


def _scenes_of(piece: Piece, found: dict[str, Analysis], target: float) -> list[Kept]:
    """A very long scene counts as several, so one of them doesn't fill the whole video."""
    parts = []
    for a, b in scenes(found[piece.media_id], piece.start, piece.end) if piece.media_id in found else [(piece.start, piece.end)]:
        count = max(1, round((b - a) / max(8.0, target / 3)))
        parts += [(a + (b - a) * n / count, a + (b - a) * (n + 1) / count) for n in range(count)]
    return parts


def _motion(found: Analysis, start: float, end: float) -> float:
    part = (found.motion or (0.0,))[int(start / MOTION_STEP) : int(end / MOTION_STEP) + 1]
    return sum(part) / len(part) if part else 0.0


