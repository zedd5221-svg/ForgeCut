"""The best moments of a long video, each long enough for a short of its own.

Without an AI this can't know what a video is about. It looks for parts that begin with something strong, end with a
whole sentence and move along quickly. In a video without speech it takes the liveliest scenes.
"""

import re
from collections import Counter
from dataclasses import dataclass

from ..analysis.result import MOTION_STEP, Analysis, Line, Transcript
from ..auto.best import GREETING, STRONG, _motion, _opening, _score
from ..auto.cutter import has_speech, scenes
from ..auto.speech import plain
from ..project.model import MediaItem

FEWEST, MOST = 3, 10
LENGTHS = (15, 30, 45, 60, 90)  # seconds that the user can choose, about
APART = 1.0  # seconds
QUESTIONS = {"why", "how", "what", "who", "when", "where", "which", "paano", "bakit", "ano", "sino", "saan", "kailan"}
PEOPLE = {"i", "my", "me", "we", "ako", "ko", "kami", "namin"}
ENDS = (".", "?", "!", "…")


@dataclass(frozen=True)
class Moment:
    """Seconds in the file. `score` is from 0 to 1."""

    media_id: str
    start: float
    end: float
    title: str
    reason: str
    score: float = 0.5
    by_ai: bool = False

    @property
    def length(self) -> float:
        return self.end - self.start


def find_moments(item: MediaItem, found: Analysis, length: float = 30, most: int = MOST) -> list[Moment]:
    """The best first. They never share a part of the video. Fewer than three when the video is too short for more."""
    options = _talk(item, found.transcript, length, found) if has_speech(found) else _lively(item, found, length)
    chosen: list[Moment] = []
    for one in sorted(options, key=lambda m: -m.score):
        if len(chosen) >= most:
            break
        if all(one.end + APART <= c.start or one.start >= c.end + APART for c in chosen):
            chosen.append(one)
    if len(chosen) > FEWEST:  # weak ones are left out
        chosen = [m for n, m in enumerate(chosen) if n < FEWEST or m.score >= chosen[0].score * 0.72]
    return chosen


# With speech


def sentences(text: Transcript) -> list[tuple[int, int]]:
    """The first and the last line of every sentence."""
    parts, first = [], 0
    for n, line in enumerate(text.lines):
        last = n + 1 == len(text.lines)
        if last or line.text.rstrip("\"'”’)").endswith(ENDS) or text.lines[n + 1].start - line.end > 1.2:
            parts.append((first, n))
            first = n + 1
    return parts


def edges_of(text: Transcript, first: int, last: int, duration: float) -> tuple[float, float]:
    """With a little room around the words, but none of the words beside them."""
    lines = text.lines
    before = lines[first - 1].end if first else 0.0
    after = lines[last + 1].start if last + 1 < len(lines) else duration
    start, end = lines[first].start, lines[last].end
    return max(0.0, start - min(0.25, max(0.0, start - before) / 2)), min(duration, end + min(0.45, max(0.0, after - end) / 2))


def _talk(item: MediaItem, text: Transcript, length: float, found: Analysis) -> list[Moment]:
    lines, parts, options = text.lines, sentences(text), []
    for a in range(len(parts)):
        first = parts[a][0]
        if GREETING.match(lines[first].text.lower().strip()):
            continue
        best = None
        for b in range(a, len(parts)):
            last = parts[b][1]
            long = lines[last].end - lines[first].start
            if long > length * 1.35:
                break
            if long < length * 0.45:
                continue
            score = _worth(lines[first : last + 1], long, length) + 0.12 * _alive(found, lines[first].start, lines[last].end)
            pause = lines[last + 1].start - lines[last].end if last + 1 < len(lines) else 2.0
            score += 0.05 * min(1.0, pause / 1.5)  # the story is over
            if best is None or score > best[0]:
                best = score, last
        if best:
            start, end = edges_of(text, first, best[1], item.duration)
            some = lines[first : best[1] + 1]
            options.append(Moment(item.id, start, end, title_of(some), why(some, end - start), min(1.0, max(0.0, best[0]))))
    if not options and lines:  # everything is one short talk
        start, end = edges_of(text, 0, len(lines) - 1, item.duration)
        end = min(end, start + length * 1.35)
        some = [l for l in lines if l.start < end]
        options.append(Moment(item.id, start, end, title_of(some), why(some, end - start), 0.4))
    return options


def _worth(lines: tuple[Line, ...], long: float, length: float) -> float:
    average = sum(_score(l) * (l.end - l.start) for l in lines) / max(0.1, sum(l.end - l.start for l in lines))
    opening = max(0.0, min(1.0, _opening(lines[0]) + 0.1))
    whole = lines[-1].text.rstrip("\"'”’)").endswith(ENDS)
    fits = 1 - min(1.0, abs(long - length) / length)
    return 0.42 * average + 0.26 * opening + 0.08 * whole + 0.12 * fits


def _alive(found: Analysis, start: float, end: float) -> float:
    """How much the picture moves here, compared with the whole video."""
    if not found.motion:
        return 0.0
    whole = sum(found.motion) / len(found.motion)
    here = _motion(found, start, end)
    return min(1.0, here / (2 * whole)) if whole > 0.01 else 0.0


def title_of(lines) -> str:
    """The strongest short sentence, in the words of the speaker."""
    def value(n: int, line: Line) -> float:
        words = len(line.words)
        return _opening(line) + 0.4 * _score(line) - 0.05 * n - (0.3 if words < 3 else 0.0) - 0.03 * max(0, words - 10)

    line = max(enumerate(lines[:8]), key=lambda p: value(*p))[1]
    return shorten(line.text, 60)


def shorten(text: str, most: int) -> str:
    text = " ".join(text.split()).strip(" ,;:-–")
    if len(text) > most:
        text = text[: most + 1].rsplit(" ", 1)[0].rstrip(" ,;:-–.") + "…"
    text = text[:-1] if text.endswith(".") and not text.endswith("..") else text
    return text[:1].upper() + text[1:]


def why(lines, long: float) -> str:
    """The reason, in plain words. Only what is true for this part."""
    words = [plain(w.text) for l in lines for w in l.words]
    first, reasons = lines[0].text, []
    if "?" in first or words[:1] and words[0] in QUESTIONS:
        reasons.append("begins with a question")
    elif strong := next((w for w in words[:8] if w in STRONG and w not in ("you", "what", "how", "why", "first")), None):
        reasons.append(f"begins with a strong word, “{strong}”")
    numbers = [w for w in words if any(c.isdigit() for c in w)]
    if numbers:
        reasons.append("has numbers in it" if len(numbers) > 1 else f"has a number in it, {numbers[0]}")
    counts = Counter(w for w in words if w in STRONG and w != "you")
    if counts.total() >= 3 and not any("strong" in r for r in reasons):
        reasons.append(f"has strong words, such as “{counts.most_common(1)[0][0]}”")
    if len(words) / max(1.0, long) > 2.7:
        reasons.append("is told quickly")
    if len(reasons) < 2 and sum(w in PEOPLE for w in words) >= max(3, len(words) * 0.05):
        reasons.append("tells something personal")
    if not reasons:
        reasons.append("is a part with a clear beginning and end")
    text = " and ".join(reasons[:2]) if len(reasons) < 3 else f"{reasons[0]}, {reasons[1]}, and {reasons[2]}"
    return f"It {text}."


# Without speech


def _lively(item: MediaItem, found: Analysis, length: float) -> list[Moment]:
    """Windows of whole scenes, as long as wanted. Those in which the most happens are the best."""
    cuts = [0.0, *(a for a, _ in scenes(found, 0, item.duration)), item.duration]
    edges = sorted({round(c, 3) for c in cuts})
    starts = [e for e in edges if e <= item.duration - min(length * 0.5, item.duration)] or [0.0]
    if len(starts) < 12 and item.duration > length:  # long scenes are divided
        starts = sorted({*starts, *(n * length / 2 for n in range(int((item.duration - length * 0.5) / (length / 2)) + 1))})
    top, options = max(found.motion or (1.0,)) or 1.0, []
    for start in starts:
        limit = min(item.duration, start + length)
        end = max((e for e in edges if start + length * 0.5 <= e <= limit), default=limit)
        moves, inside = _motion(found, start, end), sum(start < c < end for c in edges)
        peak = max((found.motion or (0.0,))[int(start / MOTION_STEP) : int(end / MOTION_STEP) + 1], default=0.0)
        score = min(1.0, 0.55 * moves / top * 2 + 0.25 * peak / top + 0.2 * min(1.0, inside / 6))
        what = [f"{inside + 1} scenes" if inside else "one long shot", "the most movement of the video" if peak >= top * 0.999 else "a lot of movement" if moves > top * 0.3 else "calm pictures"]
        minutes = int(start // 60)
        options.append(Moment(item.id, start, end, f"At {minutes}:{int(start % 60):02}", f"It has {' and '.join(what)}.", score))
    return options


def as_lines(text: Transcript) -> str:
    """The transcript for the AI: a number for every line, its time and its words."""
    return "\n".join(f"{n} ({line.start:.0f}s) {line.text}" for n, line in enumerate(text.lines, 1))


def from_lines(item: MediaItem, text: Transcript, picks: list[tuple[int, int, str, str]], most: int = MOST) -> list[Moment]:
    """What the AI chose, by the numbers of the lines. What can't be right is left out."""
    done: list[Moment] = []
    for first, last, title, reason in picks:
        if not 1 <= first <= last <= len(text.lines):
            continue
        start, end = edges_of(text, first - 1, last - 1, item.duration)
        if end - start < 3 or any(start < d.end and end > d.start for d in done):
            continue
        title = shorten(re.sub(r"\s+", " ", title), 80) or title_of(text.lines[first - 1 : last])
        done.append(Moment(item.id, start, end, title, " ".join(reason.split())[:240], 1 - 0.05 * len(done), True))
    return done[:most]
