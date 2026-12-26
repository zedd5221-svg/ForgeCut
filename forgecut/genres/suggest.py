"""Which genres suit a video. It only uses what the analysis found, on this PC."""

import math
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from ..analysis.result import Analysis
from ..auto.speech import plain
from .genre import Genre

CALM, MOVING = 0.15, 6.0  # how much the picture changes in a talking head, and in sports


@dataclass(frozen=True)
class Traits:
    """What a video is like. Each from -1 to 1, and None when it isn't known."""

    speech: float | None
    motion: float | None
    faces: float | None
    scenes: float | None
    words: tuple[str, ...] = ()


@dataclass(frozen=True)
class Suggestion:
    genre: Genre
    reason: str
    score: float


SAYS = {
    ("speech", True): "Someone talks most of the time", ("speech", False): "There is little talking", ("motion", True): "A lot is moving",
    ("motion", False): "The picture is calm", ("faces", True): "Someone is in the picture most of the time", ("faces", False): "It shows places more than people",
    ("scenes", True): "The scene changes often", ("scenes", False): "The shots are long",
}  # fmt: skip


def traits(videos: Sequence[tuple[float, Analysis | None]]) -> Traits:
    """`videos` are the length of each file, and what is known about it."""
    known = [(length, found) for length, found in videos if found and length > 0]

    def usual(part) -> float | None:
        values = [(length, v) for length, found in known if (v := part(length, found)) is not None]
        return max(-1.0, min(1.0, sum(l * v for l, v in values) / sum(l for l, _ in values))) if values else None

    def speech(length, found):
        if found.transcript is None:
            return None if found.sound else -1.0 if found.cuts is not None else None
        talking = sum(min(1.5, w.end - w.start + 0.1) for w in found.transcript.words)
        return min(1.0, talking / length / 0.3 - 1)

    def motion(_, found):
        if not found.motion:
            return None
        middle = max(0.02, float(np.median(found.motion)))
        return 2 * (math.log(middle) - math.log(CALM)) / (math.log(MOVING) - math.log(CALM)) - 1

    def faces(_, found):
        return 2 * sum(bool(now) for now in found.faces) / len(found.faces) - 1 if found.faces else None

    def scenes(length, found):
        return None if found.cuts is None else min(1.0, len(found.cuts) / length * 60 / 6 - 1)  # six a minute is in the middle

    words = tuple(plain(w.text) for _, found in known if found.transcript for w in found.transcript.words)
    return Traits(usual(speech), usual(motion), usual(faces), usual(scenes), words)


def suggest(genres: Sequence[Genre], video: Traits, most: int = 3) -> list[Suggestion]:
    """The best first, each with a short reason."""
    done = []
    for genre in genres:
        suits, parts = genre.suits, {}
        for name in ("speech", "motion", "faces", "scenes"):
            here, wanted = getattr(video, name), getattr(suits, name)
            if here is not None and wanted:
                parts[name] = here * wanted
        said = [w for w in suits.words if w in video.words]
        times = sum(video.words.count(w) for w in said)
        score = sum(parts.values()) / math.sqrt(1 + sum(abs(getattr(suits, n)) for n in parts)) + (min(0.6, 25 * times / len(video.words)) if video.words else 0)
        best = max(parts, key=parts.get, default="")
        reasons = [SAYS[best, getattr(video, best) > 0]] if best and parts[best] > 0.1 else []
        if len(said) >= 2:
            words = " and ".join(f"“{w}”" for w in sorted(said, key=lambda w: -video.words.count(w))[:2])
            reasons = [f"Words like {words} are said"] if not reasons or times / len(video.words) > 0.02 else reasons
        first = reasons[0] if reasons else "It works with most videos"
        done.append(Suggestion(genre, f"{first}: {suits.why}." if suits.why else f"{first}.", score))
    return sorted(done, key=lambda s: -s.score)[:most]
