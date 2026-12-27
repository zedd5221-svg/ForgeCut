"""The little films on the genre cards. The scenes are painted here, so no footage of anyone is used. What a genre
does with them, its cuts, transitions, zooms, colors and subtitles, is done by the same code as in a real video."""

import math
from collections.abc import Callable
from functools import lru_cache

import cv2
import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QPainter

from ..auto.dress import pick
from ..auto.fx import settings_for
from ..captions.layout import lay_out, paint
from ..captions.look import look_for, style_of
from ..fx import KINDS
from ..fx.draw import Struck, on_picture
from ..fx.passing import defaults
from ..graphics.stage import Moment, Stage
from ..plan.schema import CaptionSettings, ColorSettings, EffectSettings, Format, GraphicSettings, TransitionSettings
from ..render.colors import Grader
from ..render.geometry import smooth
from ..render.look import _grade, _grain, _passing, _vignette
from .genre import Genre
from .scenes import HIGH, SCENES, WIDE, _hills, _speaker

LENGTH = 6.0  # seconds; then it starts again
WORDS = {
    "street": ["This", "is", "my", "city"], "cafe": ["Best", "coffee", "in", "town"], "stage": ["Turn", "it", "up"], "hills": ["Somewhere", "far", "away"],
    "sea": ["We", "kept", "on", "going"], "room": ["And", "then", "he", "fell"], "forest": ["Did", "you", "hear", "that?"], "hall": ["Don't", "open", "it"], "desk": ["Step", "one:", "click", "here"],
    "studio": ["Say", "it", "with", "paper"], "summit": ["Never", "give", "up"], "campfire": ["So", "I", "opened", "the", "door"], "chase": ["Go", "go", "go!"], "couple": ["It", "was", "always", "you"],
    "rain": ["I", "should", "have", "stayed"], "archive": ["Nobody", "knew", "the", "way"], "retro": ["Press", "play"], "beach": ["Seven", "islands", "to", "see"], "kitchen": ["Now", "add", "the", "garlic"],
    "game": ["One", "more", "try!"], "field": ["What", "a", "goal!"], "runway": ["Three", "ways", "to", "wear", "it"], "neon": ["All", "night", "long"], "wedding": ["The", "best", "day", "ever"],
    "podcast": ["What", "did", "you", "learn?"], "product": ["New.", "And", "yours."], "classroom": ["This", "is", "our", "project"],
}  # fmt: skip


def scene(name: str, t: float, zoom: float = 1.0, only: Callable[[QPainter, float], None] | None = None) -> np.ndarray:
    """One picture: height, width, and blue, green, red, nothing. `only` draws just a part of it, and then the last value says where that is."""
    image = QImage(WIDE, HIGH, QImage.Format.Format_ARGB32_Premultiplied if only else QImage.Format.Format_RGB32)
    image.fill(0)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    draw = SCENES.get(name, _hills)
    if zoom > 1.001:
        x, y = _focus(draw, t)
        x, y = (min(max(at, size / zoom / 2), size - size / zoom / 2) for at, size in ((x, WIDE), (y, HIGH)))
        painter.translate(WIDE / 2, HIGH / 2)
        painter.scale(zoom, zoom)
        painter.translate(-x, -y)
    (only or draw)(painter, t)
    painter.end()
    return np.frombuffer(image.constBits(), np.uint8).reshape(HIGH, WIDE, 4).copy()


def _focus(draw, t: float) -> tuple[float, float]:
    empty = QImage(1, 1, QImage.Format.Format_RGB32)
    painter = QPainter(empty)
    painter.setPen(Qt.PenStyle.NoPen)
    spot = draw(painter, t)
    painter.end()
    return spot


# What the genre does with them


def _shots(genre: Genre) -> tuple[float, ...]:
    """Where the shots start. They get shorter or longer towards the end, like in the genre."""
    long = min(3.0, max(0.9, (genre.cutting.shots or 3.6) * 0.55))
    count = max(2, round(LENGTH / long / 2) * 2)  # two scenes, and then the first one again
    sizes = [1 + (genre.cutting.ending - 1) * n / (count - 1) for n in range(count)]
    return tuple(LENGTH * sum(sizes[:n]) / sum(sizes) for n in range(count + 1))


def picture(genre: Genre, t: float, grader: Grader) -> np.ndarray:
    """One moment of the film on the card."""
    if genre.graphics.style != "none":
        return _on_paper(genre, t % LENGTH, grader)
    t, shots = t % LENGTH, _shots(genre)
    number = next(n for n in range(len(shots) - 1) if t < shots[n + 1])
    share, kind = 0.0, pick(genre.transitions.kinds, number) if genre.transitions.kinds else ""
    main, other = _shot(genre, number, t, shots), None
    half = min(genre.transitions.length, 1.0) / 2
    after, before = shots[number + 1] - t < half and number + 2 < len(shots), t - shots[number] < half and number > 0
    out = [main]
    if kind and (after or before):
        there = number + 1 if after else number - 1
        kind = pick(genre.transitions.kinds, number if before else number + 1)
        share = 0.5 - 0.5 * (shots[number + 1] - t) / half if after else 0.5 + 0.5 * (t - shots[number]) / half
        other = _shot(genre, there, t, shots)
        out = _passing(TransitionSettings(**defaults(kind)), share, [main if after else other], [other if after else main], False, False)
    for edge, dark in ((genre.transitions.opening, t / 0.7), (genre.transitions.closing, (LENGTH - t) / 0.7)):
        if edge and dark < 1:
            out = _passing(TransitionSettings(**defaults(edge)), max(0.0, dark), None, out, True, False)
    out = [_struck(genre, out[0], number, t, shots)]
    out = _grade(out, (genre.colors,), grader)
    if genre.colors.vignette:
        out = _vignette(out, genre.colors.vignette)
    if genre.colors.grain:
        out = _grain(out, genre.colors.grain, int(t * 24), Format(width=1280, height=720, fps=24))
    return _subtitled(genre, out[0], number, t - shots[number], shots[number + 1] - shots[number])


def _struck(genre: Genre, now: np.ndarray, number: int, t: float, shots: tuple[float, ...]) -> np.ndarray:
    """With the effects of the genre: with the zoom of every second shot, and those over the whole video."""
    fx, strikes = genre.effects, []
    can = {k: w for k, w in fx.kinds.items() if k in KINDS and not KINDS[k].person and "text" not in KINDS[k].knobs}
    start = shots[number] + (shots[number + 1] - shots[number]) * 0.3
    if can and number % 2 and start <= t:
        kind = pick(can, number // 2)
        long = min(KINDS[kind].long, shots[number + 1] - start)
        if t < start + long:
            strikes.append(Struck(EffectSettings(**settings_for(kind, fx) | {"seed": number}), t - start, start + long - t))
    strikes += [Struck(EffectSettings(**settings_for(k, fx, v)), t, LENGTH - t) for k, v in fx.whole.items() if k in KINDS and not KINDS[k].person]
    if not strikes:
        return now
    picture = cv2.cvtColor(now, cv2.COLOR_BGRA2BGR)
    for one in strikes:
        picture = on_picture(picture, one)
    return cv2.cvtColor(picture, cv2.COLOR_BGR2BGRA)


def _shot(genre: Genre, number: int, t: float, shots: tuple[float, ...]) -> np.ndarray:
    name, inside, long = genre.sample[number % len(genre.sample)], t - shots[number], shots[number + 1] - shots[number]
    zoom, style = 1.0, genre.zooms
    if (style.words or style.action) and (number % 2 or len(shots) < 4) and inside > long * 0.3:
        zoom = 1 + (style.strength - 1) * smooth(min(1.0, (inside - long * 0.3) / 0.16))
    elif style.slow == "always":
        zoom = 1 + (style.slow_strength - 1) * 1.6 * min(1.0, max(0.0, inside / long))
    if genre.cutting.scare and number == len(shots) - 2 and inside > long * 0.5:  # suddenly close
        zoom = 2.6 + 0.12 * math.sin(inside * 60)
    return scene(name, t * (0.5 if genre.cutting.slow < 0.9 else 1), zoom)


PAGES = (  # start, end, kind, texts and when they come
    (0.3, 2.7, "behind", (("Your idea", 0.7),)), (2.7, 4.4, "list", (("Cut", 0.2), ("Titles", 0.6), ("Music", 1.0))), (4.4, LENGTH, "frame", (("That's it", 0.5),)),
)  # fmt: skip
_stage = Stage()


def _on_paper(genre: Genre, t: float, grader: Grader) -> np.ndarray:
    zoom, style = 1 + (genre.zooms.opening - 1) * max(0.0, 1 - t / 0.7) ** 3, genre.graphics
    out = _grade([scene("studio", t, zoom)], (genre.colors,), grader)
    page = next((p for p in PAGES if p[0] <= t < p[1]), None)
    if page:
        start, end, kind, texts = page
        settings = GraphicSettings(kind=kind, texts=[{"text": text, "at": at} for text, at in texts], y=0.17, color=style.color, accent=style.accent, paper=style.paper, font=style.font, seed=3)
        person = scene("studio", t, zoom, _speaker)[..., 3]
        out = _stage.show(out, Moment(settings, t - start, end - t, start < 1, False), Format(width=1280, height=720, fps=24), person)
    if page and page[2] == "list":
        return out[0]
    return _subtitled(genre, out[0], 0, t % 3, 3)


OTHER_WORDS = {("tutorial", "room"): ["That", "is", "all", "you", "need"]}


def _subtitled(genre: Genre, picture: np.ndarray, number: int, inside: float, long: float) -> np.ndarray:
    if genre.captions.share < 0.6 and number % 2 == 0:
        return picture
    name = genre.sample[number % len(genre.sample)]
    words = OTHER_WORDS.get((genre.id, name)) or WORDS.get(name, ["Your", "words", "here"])
    style, spoken = style_of(genre.captions.style), min(len(words) - 1, int(inside / long * len(words) * 1.15))
    if style.most_words <= 3 and len(words) > 2:  # a few at a time
        first = spoken // 2 * 2
        words, spoken = words[first : first + 2], spoken - first
    look = look_for(style.id, False)
    settings = CaptionSettings.model_construct(**look | {"size": look["size"] * genre.captions.size * 1.45, "y": 0.84}, words=(), joined=False)
    image = QImage(picture.tobytes(), WIDE, HIGH, WIDE * 4, QImage.Format.Format_RGB32).copy()
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    block = lay_out(words, settings, WIDE, HIGH)
    paint(painter, block, settings, HIGH, spoken, frozenset({len(words) - 1}))
    painter.end()
    return np.frombuffer(image.constBits(), np.uint8).reshape(HIGH, WIDE, 4).copy()


def still(genre: Genre, grader: Grader) -> np.ndarray:
    """The picture of a card while nothing plays."""
    if genre.graphics.style != "none":
        return picture(genre, 1.9, grader)
    shots = _shots(genre)
    return picture(genre, shots[1] + (shots[2] - shots[1]) * 0.62, grader)


@lru_cache(maxsize=16)
def look_sample(look: str) -> np.ndarray:
    """What a color look does, for its button."""
    return _grade([scene("hills", 2.0)], (ColorSettings(look=look),), Grader())[0].copy()
