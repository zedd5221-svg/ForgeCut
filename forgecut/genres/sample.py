"""The little films on the genre cards. The scenes are painted here, so no footage of anyone is used. What a genre
does with them, its cuts, transitions, zooms, colors and subtitles, is done by the same code as in a real video."""

import math
from collections.abc import Callable
from functools import lru_cache

import cv2
import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF, QRadialGradient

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

WIDE, HIGH = 320, 180
LENGTH = 6.0  # seconds; then it starts again
WORDS = {
    "street": ["This", "is", "my", "city"], "cafe": ["Best", "coffee", "in", "town"], "stage": ["Turn", "it", "up"], "hills": ["Somewhere", "far", "away"],
    "sea": ["We", "kept", "on", "going"], "room": ["And", "then", "he", "fell"], "forest": ["Did", "you", "hear", "that?"], "hall": ["Don't", "open", "it"], "desk": ["Step", "one:", "click", "here"],
    "studio": ["Say", "it", "with", "paper"],
}  # fmt: skip


# The scenes. `t` is in seconds, and the picture is always WIDE x HIGH.


def _sky(p: QPainter, top: str, bottom: str) -> None:
    fill = QLinearGradient(0, 0, 0, HIGH)
    fill.setColorAt(0, QColor(top))
    fill.setColorAt(1, QColor(bottom))
    p.fillRect(QRectF(0, 0, WIDE, HIGH), fill)


def _light(p: QPainter, x: float, y: float, size: float, color: str, strength: int = 255) -> None:
    glow = QRadialGradient(QPointF(x, y), size)
    first, last = QColor(color), QColor(color)
    first.setAlpha(strength)
    last.setAlpha(0)
    glow.setColorAt(0, first)
    glow.setColorAt(1, last)
    p.fillRect(QRectF(x - size, y - size, size * 2, size * 2), glow)


def _shape(p: QPainter, color: str, *points: tuple[float, float]) -> None:
    p.setBrush(QColor(color))
    p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in points]))


def _box(p: QPainter, color: str, x: float, y: float, w: float, h: float, r: float = 0) -> None:
    p.setBrush(QColor(color))
    p.drawRoundedRect(QRectF(x, y, w, h), r, r)


def _dot(p: QPainter, color: str, x: float, y: float, r: float, high: float | None = None) -> None:
    p.setBrush(QColor(color))
    p.drawEllipse(QPointF(x, y), r, high or r)


def _wave(p: QPainter, color: str, level: float, height: float, length: float, shift: float) -> None:
    path = QPainterPath(QPointF(0, HIGH))
    for x in range(0, WIDE + 8, 8):
        path.lineTo(x, level + height * math.sin((x + shift) / length) + height * 0.4 * math.sin((x + shift) / length * 2.3))
    path.lineTo(WIDE, HIGH)
    p.setBrush(QColor(color))
    p.drawPath(path)


def _person(p: QPainter, x: float, y: float, size: float, shirt: str, t: float, hair: str = "#2B1D18", skin: str = "#D79A72", wave: float = 0.0, dark: bool = False) -> None:
    """`y` is the chin, and `size` the height of the head."""
    s = size
    if dark:
        shirt = hair = skin = "#0A0C10"
    _box(p, shirt, x - s * 0.95, y + s * 0.18, s * 1.9, s * 2.6, s * 0.55)
    _box(p, skin, x - s * 0.18, y - s * 0.1, s * 0.36, s * 0.45, s * 0.1)
    if wave:
        pen = QPen(QColor(skin), s * 0.26)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        up = math.sin(t * 7) * 0.25
        p.drawLine(QPointF(x + s * 0.8, y + s * 0.7), QPointF(x + s * (1.35 + up), y - s * wave))
        p.setPen(Qt.PenStyle.NoPen)
    _dot(p, hair, x, y - s * 0.62, s * 0.47, s * 0.55)
    _dot(p, skin, x, y - s * 0.5, s * 0.39, s * 0.5)
    _shape(p, hair, (x - s * 0.44, y - s * 0.62), (x - s * 0.3, y - s * 1.08), (x + s * 0.3, y - s * 1.1), (x + s * 0.46, y - s * 0.62), (x + s * 0.2, y - s * 0.84), (x - s * 0.2, y - s * 0.8))
    if not dark:
        for side in (-1, 1):
            _dot(p, "#221A18", x + side * s * 0.15, y - s * 0.52, s * 0.045)
        talk = 0.03 + 0.07 * abs(math.sin(t * 9))
        _dot(p, "#7A2F2A", x, y - s * 0.22, s * 0.11, s * talk)


def _street(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#7FB6E6", "#F6D9B4")
    _light(p, 250, 62, 90, "#FFE3AE", 200)
    for number, (x, w, h, color) in enumerate(((-10, 52, 96, "#7388A8"), (40, 38, 74, "#8E9BB5"), (76, 56, 112, "#5F7596"), (200, 50, 88, "#8A94AE"), (246, 44, 118, "#667B9B"), (288, 50, 80, "#7F8FAC"))):
        x = (x - t * 9 + 60) % 400 - 60
        _box(p, color, x, 138 - h, w, h + 10)
        for row in range(int(h // 18)):
            for column in range(int(w // 13)):
                if (row * 3 + column * 5 + number) % 4:
                    _box(p, "#F7E2A8", x + 5 + column * 12, 146 - h + row * 17, 6, 8)
    _box(p, "#4C525E", 0, 138, WIDE, 42)
    for n in range(6):
        _box(p, "#E9E4D4", (n * 70 - t * 90) % 420 - 60, 164, 34, 4)
    x = (t * 78 + 40) % 460 - 80
    _box(p, "#D8543F", x, 128, 62, 20, 7)
    _box(p, "#F0B7A8", x + 14, 117, 32, 15, 6)
    for wheel in (13, 48):
        _dot(p, "#1D1F25", x + wheel, 148, 7)
    _person(p, 118, 104, 32, "#2F8F83", t, wave=0.6)
    return 118, 88


def _cafe(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#8A5A3C", "#C98F5E")
    for x in (40, 130, 268):
        _box(p, "#3E2718", x - 0.8, 0, 1.6, 30)
        _light(p, x, 38, 46, "#FFD98F", 190)
        _dot(p, "#FFF0C9", x, 36, 6)
    _box(p, "#5B3823", 0, 60, WIDE, 4)
    for n in range(9):
        _box(p, ("#D9C3A5", "#A44A3B", "#4F7F78")[n % 3], 10 + n * 37, 44, 13, 16, 2)
    _person(p, 128, 104, 36, "#E3B23C", t, hair="#4A2A1A", skin="#E8B38C")
    _box(p, "#3B2316", 0, 146, WIDE, 34)
    _box(p, "#F4EDE2", 214, 124, 34, 26, 6)
    p.setPen(QPen(QColor("#F4EDE2"), 4))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QPointF(251, 136), 7, 8)
    for n in range(3):
        steam = QPainterPath(QPointF(222 + n * 9, 120))
        for y in range(0, 34, 4):
            steam.lineTo(222 + n * 9 + 4 * math.sin(y / 7 + t * 3 + n), 120 - y)
        p.setPen(QPen(QColor(255, 255, 255, 70), 3))
        p.drawPath(steam)
    p.setPen(Qt.PenStyle.NoPen)
    return 128, 86


def _stage(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#160B33", "#4A1650")
    beat = 0.5 + 0.5 * math.cos(t * math.tau * 2)
    for n, color in enumerate(("#FF4FA0", "#38D6FF", "#FFD23F", "#7C5BFF")):
        turn = math.sin(t * 2.4 + n * 1.6) * 70
        soft = QColor(color)
        soft.setAlpha(70 + int(70 * beat))
        x = 44 + n * 78
        p.setBrush(soft)
        p.drawPolygon(QPolygonF([QPointF(x, 0), QPointF(x + turn - 30, HIGH), QPointF(x + turn + 30, HIGH)]))
        _dot(p, "#FFFFFF", x, 3, 5)
    _light(p, 160, 90, 90, "#FF8AD0", int(60 + 90 * beat))
    jump = abs(math.sin(t * math.tau)) * 14
    _person(p, 160, 92 - jump, 30, "#F2F2F7", t * 2, hair="#111018", skin="#B9775A", wave=1.1)
    for n in range(12):
        bounce = abs(math.sin(t * math.tau + n * 0.9)) * 9
        _dot(p, "#0B0714", 10 + n * 28, 168 - bounce, 11)
        if n % 2:
            _box(p, "#0B0714", 14 + n * 28, 138 - bounce, 5, 28, 2)
    return 160, 74


def _hills(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#5D8CC4", "#F9C98B")
    _light(p, 214, 78, 88, "#FFF1C4", 230)
    _dot(p, "#FFF6DC", 214, 78, 13)
    for n, x in enumerate((30, 130, 280)):
        for part in range(3):
            _dot(p, "#FCE9D2", (x + part * 15 + t * (3 + n)) % 380 - 30, 34 + n * 11 - part % 2 * 4, 14, 6)
    _shape(p, "#7D90B8", (-10, 130), (50, 66), (96, 104), (150, 52), (206, 112), (262, 74), (340, 130))
    _shape(p, "#C9D3E8", (150, 52), (136, 65), (148, 70), (156, 64), (166, 69))
    _wave(p, "#5C7F63", 122, 9, 44, t * 6)
    _wave(p, "#3E6249", 140, 8, 31, 90 + t * 12)
    _wave(p, "#24402F", 158, 6, 23, 30 + t * 22)
    x = 96 + t * 5
    _dot(p, "#12201A", x, 133, 3.4)
    _box(p, "#12201A", x - 3, 136, 6, 15, 2.5)
    return x, 130


def _sea(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#24446E", "#F0A16B")
    _light(p, 90, 92, 100, "#FFD9A0", 220)
    _dot(p, "#FFEFC8", 90, 90, 17)
    _box(p, "#2E5C78", 0, 98, WIDE, 82)
    for n in range(11):
        wide = 50 - n * 3
        _box(p, "#F7C68E", 90 - wide / 2 + 7 * math.sin(t * 2 + n), 101 + n * 6, wide, 1.8, 1)
    x, tilt = 206 + t * 4, math.sin(t * 1.6) * 3
    p.save()
    p.translate(x, 106)
    p.rotate(tilt)
    _shape(p, "#F6EFE3", (0, -52), (0, -6), (30, -6))
    _shape(p, "#D9CDBB", (-3, -44), (-3, -6), (-20, -6))
    _shape(p, "#5A2E22", (-26, -3), (36, -3), (26, 8), (-18, 8))
    p.restore()
    _wave(p, "#24506B", 126, 4, 26, t * 24)
    _wave(p, "#183C54", 150, 5, 21, 40 + t * 40)
    return x, 80


def _room(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#E9DCC6", "#D7C3A3")
    _box(p, "#A9D5E8", 22, 18, 66, 60, 3)
    _box(p, "#FFFFFF", 53, 18, 3, 60)
    _box(p, "#C46A4A", 226, 22, 58, 40, 2)
    _dot(p, "#F3D27A", 255, 42, 12)
    _box(p, "#9C7B57", 0, 138, WIDE, 42)
    _box(p, "#4E7C94", 176, 100, 122, 50, 12)
    _box(p, "#5B8DA8", 168, 118, 18, 34, 8)
    lean = math.sin(t * 2.2) * 4
    _person(p, 116 + lean, 98, 40, "#D9604C", t, hair="#5A3A22", skin="#F0C19B", wave=0.4)
    return 116, 78


def _forest(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#1F2E44", "#5E7188")
    _light(p, 212, 46, 74, "#DCE6F2", 190)
    _dot(p, "#EEF3F8", 212, 46, 13)
    for depth, (color, step, wide) in enumerate((("#46586C", 27, 7), ("#2A3A4A", 43, 11), ("#141D28", 74, 19))):
        for n in range(-1, 14):
            x = n * step - (t * (3 + depth * 5)) % step + (n * 37 % 11)
            _shape(p, color, (x, HIGH), (x + wide * 0.25, 0), (x + wide * 0.75, 0), (x + wide, HIGH))
            _shape(p, color, (x + wide * 0.5, 50 + n * 13 % 40), (x + wide * 1.9, 24 + n * 13 % 40), (x + wide * 0.6, 60 + n * 13 % 40))
    for n in range(4):
        soft = QColor("#AFC0D2")
        soft.setAlpha(34)
        p.setBrush(soft)
        p.drawEllipse(QPointF((n * 110 + t * 14) % 430 - 50, 146 + n % 2 * 12), 96, 15)
    _person(p, 164, 118, 15, "", t, dark=True)
    for side in (-1, 1):
        _dot(p, "#F3F7FF", 164 + side * 2.6, 110, 1.1)
    return 164, 112


def _hall(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#2B2620", "#191613")
    for n in range(5):  # the walls of a corridor
        a, b = n / 5, (n + 1) / 5
        shade = 74 - n * 11
        for x0, x1 in ((160 - 160 * (1 - a * 0.8), 160 - 160 * (1 - b * 0.8)), (160 + 160 * (1 - a * 0.8), 160 + 160 * (1 - b * 0.8))):
            _shape(p, QColor(shade, int(shade * 0.88), int(shade * 0.72)).name(), (x0, 90 - 90 * (1 - a * 0.8)), (x1, 90 - 90 * (1 - b * 0.8)), (x1, 90 + 90 * (1 - b * 0.8)), (x0, 90 + 90 * (1 - a * 0.8)))
    _box(p, "#3A2A1C", 146, 74, 28, 34, 1)
    flicker = 0.35 + 0.65 * (math.sin(t * 11) + math.sin(t * 27) > -0.4)
    _light(p, 160, 66, 70, "#FFD68A", int(190 * flicker))
    _box(p, "#FFF2D0", 152, 60, 16, 3, 1)
    _box(p, "#0B0906", 156, 78 - 2, 9, 32)
    _dot(p, "#E8C96A", 170, 92, 1.4)
    return 160, 88


def _desk(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#DCE6EE", "#C2D0DC")
    _box(p, "#B08A62", 0, 150, WIDE, 30)
    _box(p, "#23282F", 50, 16, 220, 126, 7)
    _box(p, "#FFFFFF", 56, 22, 208, 114, 2)
    _box(p, "#3E6FB8", 56, 22, 208, 13)
    _box(p, "#23282F", 144, 142, 32, 12)
    for n in range(5):
        _box(p, "#C9D3DE", 64, 44 + n * 16, 52 - n * 5 % 19, 6, 2)
    pressed = t % 3 > 1.6
    _box(p, "#EAF0F7", 130, 44, 124, 60, 3)
    _box(p, "#2E9E6B" if pressed else "#E9873C", 164, 108, 58, 18, 5)
    share = smooth(min(1.0, (t % 3) / 1.5))
    x, y = 136 + 58 * share, 60 + 58 * share
    if pressed:
        ring = QColor("#2E9E6B")
        ring.setAlpha(max(0, int(200 - (t % 3 - 1.6) * 260)))
        p.setPen(QPen(ring, 2.5))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(194, 118), 8 + (t % 3 - 1.6) * 34, 8 + (t % 3 - 1.6) * 34)
        p.setPen(Qt.PenStyle.NoPen)
    _shape(p, "#14181E", (x, y), (x, y + 17), (x + 4.5, y + 13), (x + 8, y + 20), (x + 11, y + 18.5), (x + 7.5, y + 12), (x + 13, y + 11.5))
    return 194, 112


def _speaker(p: QPainter, t: float) -> None:
    _person(p, 160, 132 + math.sin(t * 2.4) * 1.5, 50, "#27406B", t, wave=0.35)


def _studio(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#4B4038", "#2E2824")
    _box(p, "#7FA6C4", 22, 18, 64, 74, 2)
    _box(p, "#4B4038", 52, 18, 4, 74)
    _box(p, "#6B4A35", 236, 40, 70, 5)
    for n, color in enumerate(("#C96F4A", "#D9B36A", "#5F8C7C", "#A9B7C6")):
        _box(p, color, 242 + n * 13, 18 + n % 2 * 5, 10, 22 - n % 2 * 5, 1)
    _light(p, 274, 92, 66, "#FFC981", 210)
    _box(p, "#F3D8A6", 262, 80, 24, 24, 4)
    _speaker(p, t)
    return 160, 104


SCENES: dict[str, Callable[[QPainter, float], tuple[float, float]]] = {
    "street": _street, "cafe": _cafe, "stage": _stage, "hills": _hills, "sea": _sea, "room": _room, "forest": _forest, "hall": _hall, "desk": _desk, "studio": _studio,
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
