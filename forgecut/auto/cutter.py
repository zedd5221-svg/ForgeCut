"""Auto Cut: decides which parts of a file to remove, and why.

It never cuts inside a word, and leaves a little room around speech. The times are
seconds in the source file.
"""

from collections.abc import Sequence
from dataclasses import dataclass, replace

import numpy as np

from ..analysis.result import MOTION_STEP, Analysis, Word
from .speech import Slip, find_fillers, find_mistakes, find_punchlines, find_repeats

SMALLEST_CUT = 0.15
SMALLEST_CLIP = 0.35  # a shorter rest without words is only a flash
WORD_ROOM = 0.03  # kept around a word even when the sound seems quiet there


@dataclass(frozen=True)
class Strength:
    silence: float  # shorter silences stay
    room: float  # left around speech
    repeats: bool
    phrases: bool = False
    tight: bool = False
    pause: float | None = None  # a stretch without words this long goes too, even when it isn't silent
    still: float = 3  # without speech: a picture that doesn't move for this long
    longest: float | None = None  # without speech: of one scene


STRENGTHS = {
    "light": Strength(silence=1.0, room=0.2, repeats=False, still=5),
    "normal": Strength(silence=0.6, room=0.12, repeats=True),
    "aggressive": Strength(silence=0.4, room=0.08, repeats=True, phrases=True, tight=True, pause=1.5, still=1.5, longest=5),
}


@dataclass(frozen=True)
class Pace:
    """What a genre changes about cutting. `first` and `last` say which part of the video this is, from 0 to 1."""

    shots: float | None = None  # seconds of one shot at the start of the video, without speech
    ending: float = 1  # how long shots are at the end, compared with the start
    punchline: float = 0  # seconds of the pause before it that stay
    first: float = 0
    last: float = 1

    def shot(self, share: float) -> float:
        return self.shots * (1 + (self.ending - 1) * (self.first + (self.last - self.first) * share))


@dataclass(frozen=True)
class Removal:
    start: float
    end: float
    kind: str
    reason: str

    @property
    def length(self) -> float:
        return self.end - self.start


def has_speech(found: Analysis) -> bool:
    return bool(found.transcript and len(found.transcript.words) >= 3)


def find_removals(found: Analysis, start: float, end: float, strength: str, pace: Pace = Pace()) -> list[Removal]:
    """What to remove between `start` and `end` of the file."""
    rules = STRENGTHS[strength]
    parts = _in_speech(found, start, end, rules) if has_speech(found) else _without_speech(found, start, end, rules, pace)
    if pace.punchline and has_speech(found):
        parts = _with_timing(parts, found.transcript.words, pace.punchline)
    words = found.transcript.words if found.transcript else []
    return _tidy(parts, words, start, end)


def _in_speech(found: Analysis, start: float, end: float, rules: Strength) -> list[Removal]:
    words = found.transcript.words
    parts = []
    for quiet in found.sound.silences if found.sound else ():
        if quiet.length >= rules.silence:
            # No room is needed at the very start and end of the file.
            a = quiet.start if quiet.start <= start else quiet.start + rules.room
            b = quiet.end if quiet.end >= end else quiet.end - rules.room
            parts += [Removal(x, y, "silence", "") for x, y in _around_words(a, b, words)]
    slips = find_fillers(words, rules.phrases, rules.tight)
    if rules.repeats:
        slips += find_repeats(words) + find_mistakes(found.transcript.lines)
    parts += [_cut_words(words, slip, rules.room, start, end) for slip in slips]
    if rules.pause:
        edges = [start, *(t for w in words for t in (w.start, w.end)), end]
        for a, b in zip(edges[::2], edges[1::2]):
            if b - a >= rules.pause:
                parts.append(Removal(a + rules.room, b - rules.room, "pause", ""))
    return parts


def _with_timing(parts: list[Removal], words: list[Word], keep: float) -> list[Removal]:
    """The pause before a punchline makes it funny, so this much of it stays."""
    starts = [words[first].start for first, _ in find_punchlines(words)]
    done = []
    for part in parts:
        if part.kind in ("silence", "pause") and any(-0.05 <= s - part.end < 0.4 for s in starts):
            part = replace(part, end=max(part.start, part.end - keep))
        if part.length > 0:
            done.append(part)
    return done


def _around_words(start: float, end: float, words: list[Word]) -> list[tuple[float, float]]:
    """The model can hear a word that we measured as quiet. Keep it."""
    free, at = [], start
    for word in words:
        if word.end + WORD_ROOM > start and word.start - WORD_ROOM < end:
            free.append((at, word.start - WORD_ROOM))
            at = max(at, word.end + WORD_ROOM)
    free.append((at, end))
    return [(a, b) for a, b in free if b - a > 0]


def _cut_words(words: list[Word], slip: Slip, room: float, start: float, end: float) -> Removal:
    """From the word before to the word after, but never into them."""
    first, last = words[slip.first], words[slip.last]
    if slip.first:
        before = words[slip.first - 1].end
        a = max(before, min(before + room, first.start))
    else:
        a = start if first.start - start < 1 else first.start - room
    if slip.last + 1 < len(words):
        after = words[slip.last + 1].start
        b = min(after, max(after - room, last.end))
    else:
        b = end if end - last.end < 1 else last.end + room
    return Removal(a, max(a, b), slip.kind, slip.reason)


def _without_speech(found: Analysis, start: float, end: float, rules: Strength, pace: Pace) -> list[Removal]:
    motion = np.array(found.motion or ())
    if not len(motion):
        return []
    parts = []
    moving = np.percentile(motion, 80)
    still = motion < max(0.05, moving * 0.12)
    edges = np.flatnonzero(np.diff(np.concatenate(([0], still.astype(np.int8), [0]))))
    for a, b in zip(edges[::2] * MOTION_STEP, edges[1::2] * MOTION_STEP):
        if b - a >= rules.still and b - a < (end - start) * 0.9:
            parts.append(Removal(a + 0.5, b - 0.5, "boring", f"Nothing moves for {b - a:.1f} s"))
    if pace.shots:
        for a, b in scenes(found, start, end):
            long = pace.shot((a - start) / (end - start))
            if b - a > long * 1.3:  # a long scene gives several shots
                many = max(1, round((b - a) / (long * 2)))
                for n in range(many):
                    x, y = a + (b - a) * n / many, a + (b - a) * (n + 1) / many
                    keep = best_window(found, x, y, long)
                    parts += [Removal(p, q, "boring", "Kept the liveliest part of this scene") for p, q in ((x, keep[0]), (keep[1], y)) if q > p]
    elif rules.longest:
        for a, b in scenes(found, start, end):
            if b - a > rules.longest * 1.3:
                keep = best_window(found, a, b, rules.longest)
                parts += [Removal(x, y, "boring", "Kept the liveliest part of this scene") for x, y in ((a, keep[0]), (keep[1], b))]
    return parts


def scenes(found: Analysis, start: float, end: float) -> list[tuple[float, float]]:
    edges = [start, *(c for c in found.cuts or () if start + 0.2 < c < end - 0.2), end]
    return list(zip(edges, edges[1:]))


def best_window(found: Analysis, start: float, end: float, length: float) -> tuple[float, float]:
    """The part of this length with the most movement, starting and ending on the beat when there is music."""
    if end - start <= length:
        return start, end
    motion = np.array(found.motion or (0.0,))
    options = [start + n * MOTION_STEP for n in range(int((end - start - length) / MOTION_STEP) + 1)]
    beats = [b for b in found.beats or () if start <= b <= end - length * 0.6]
    if beats:
        options = beats

    def moves(at: float) -> float:
        part = motion[int(at / MOTION_STEP) : max(int(at / MOTION_STEP) + 1, int((at + length) / MOTION_STEP))]
        return float(part.mean()) if len(part) else 0.0

    a = max(options, key=moves)
    b = min(end, a + length)
    if beats:
        b = min((x for x in (*found.beats, end) if a < x <= end), key=lambda x: abs(x - b), default=b)
    return a, b


def _tidy(parts: list[Removal], words: list[Word], start: float, end: float) -> list[Removal]:
    """Joins removals that touch, and those with only a flash between them."""
    done: list[Removal] = []
    for part in sorted(parts, key=lambda p: p.start):
        part = replace(part, start=max(start, part.start), end=min(end, part.end))
        if part.length <= 0:
            continue
        if done and (part.start <= done[-1].end or (part.start - done[-1].end < SMALLEST_CLIP and not _speaks(words, done[-1].end, part.start))):
            done[-1] = _join(done[-1], part)
        else:
            done.append(part)
    if done and done[0].start - start < SMALLEST_CLIP and not _speaks(words, start, done[0].start):
        done[0] = replace(done[0], start=start)
    if done and end - done[-1].end < SMALLEST_CLIP and not _speaks(words, done[-1].end, end):
        done[-1] = replace(done[-1], end=end)
    return [_explain(part) for part in done if part.length >= SMALLEST_CUT]


def _speaks(words: Sequence[Word], start: float, end: float) -> bool:
    return any(w.end > start + 0.01 and w.start < end - 0.01 for w in words)


def _join(a: Removal, b: Removal) -> Removal:
    """The words are more interesting to read about than the silence around them."""
    main = max((a, b), key=lambda r: (r.kind not in ("silence", "pause"), r.length))
    reasons = list(dict.fromkeys(r.reason for r in (a, b) if r.reason and r.kind == main.kind))
    return Removal(a.start, max(a.end, b.end), main.kind, ". ".join(reasons)[:250])


def _explain(part: Removal) -> Removal:
    if part.kind == "silence":
        return replace(part, reason=f"Removed {part.length:.1f} s of silence")
    if part.kind == "pause":
        return replace(part, reason=f"Removed {part.length:.1f} s without speech")
    return part
