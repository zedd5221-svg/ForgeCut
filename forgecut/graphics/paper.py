"""Paints torn paper, tape, marker strokes and big letters. Nothing here is a photo or someone's artwork.

All sizes are in units of the short side of the video, and all chance comes from the seed, so a piece looks
the same in the small preview and in the finished video.
"""

import math
import threading
from dataclasses import dataclass
from functools import lru_cache

import cv2
import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen, QTransform

INK = "#171512"
WHITE = "#FBFAF5"
STEP = 0.007  # between two points of a torn edge
SHADOW = 0.02  # how far a shadow is soft
FALL = (0.007, 0.013)  # where the shadow falls
LATIN = (
    "lorem ipsum dolor sit amet consectetur adipiscing elit sed do eiusmod tempor incididunt ut labore et dolore magna aliqua "
    "enim ad minim veniam quis nostrud exercitation ullamco laboris nisi aliquip ex ea commodo consequat duis aute irure"
).split()


@dataclass(frozen=True)
class Look:
    """What a piece looks like. `width` and `height` are its size before it is turned."""

    kind: str  # paper, tape, marker, words, arrow, spark
    width: float
    height: float
    turn: float = 0  # degrees
    color: str = WHITE
    pattern: str = "plain"  # of paper: plain, grid, lines, news
    torn: str = "ltrb"  # the sides that are torn: left, top, right, bottom. The others are cut
    text: str = ""
    font: str = "Impact"
    ink: str = INK
    seed: int = 0
    shadow: float = 0.42


_one_at_a_time = threading.Lock()


def painted(look: Look, unit: float) -> QImage:
    """With its middle in the middle of the picture. `unit` is the short side of the video in pixels."""
    with _one_at_a_time:  # two threads would paint the same one twice
        return _painted(look, unit)


@lru_cache(maxsize=72)
def _painted(look: Look, unit: float) -> QImage:
    wide, high = look.width * unit, look.height * unit
    turn = math.radians(look.turn)
    room = (3 * SHADOW + max(FALL) + 0.02) * unit if look.kind == "paper" else 0.02 * unit
    size = (
        2 * math.ceil((abs(wide * math.cos(turn)) + abs(high * math.sin(turn))) / 2 + room),
        2 * math.ceil((abs(wide * math.sin(turn)) + abs(high * math.cos(turn))) / 2 + room),
    )
    image = QImage(*size, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
    painter.translate(size[0] / 2, size[1] / 2)
    painter.rotate(look.turn)
    try:
        _KINDS[look.kind](painter, look, unit)
    finally:
        painter.end()
    if look.kind == "paper":
        _lit(image, look, unit)
    return image


def pixels(image: QImage) -> np.ndarray:
    """The memory of the picture itself: blue, green, red and how much of it is there."""
    return np.frombuffer(image.bits(), np.uint8).reshape(image.height(), image.bytesPerLine() // 4, 4)[:, : image.width()]


def _chance(seed: int, *more: int) -> np.random.Generator:
    return np.random.default_rng([seed, *more])


# Paper


def _wave(chance: np.random.Generator, count: int) -> np.ndarray:
    """A line that goes up and down like a tear, about from -1 to 1."""
    out = np.zeros(count)
    for step, much in ((40, 0.55), (13, 0.3), (4, 0.22), (1, 0.13)):
        points = chance.normal(0, 1, count // step + 3)
        out += much * np.interp(np.arange(count) / step, np.arange(len(points)), points)
    return np.clip(out, -1.6, 1.6)


def _outline(look: Look, unit: float) -> tuple[QPainterPath, QPainterPath]:
    """The edge of the paper, and that of its printed side. Between them the white inside of the paper is seen."""
    w, h = look.width / 2, look.height / 2
    corners = [(-w, -h), (w, -h), (w, h), (-w, h)]
    outer, inner = [], []
    for number, side in enumerate("trbl"):
        (ax, ay), (bx, by) = corners[number], corners[(number + 1) % 4]
        long = math.hypot(bx - ax, by - ay)
        count = max(3, round(long / STEP)) if side in look.torn else 2
        along = np.linspace(0, 1, count, endpoint=False)
        nx, ny = -(by - ay) / long, (bx - ax) / long  # to the inside
        chance = _chance(look.seed, number)
        out = (_wave(chance, count) * 0.0065 + 0.004) if side in look.torn else np.zeros(count)
        into = out + (0.0035 + 0.016 * np.clip(np.abs(_wave(chance, count)) - 0.15, 0, 1) ** 1.4 if side in look.torn else 0)
        x, y = ax + (bx - ax) * along, ay + (by - ay) * along
        outer.append(np.stack([x + nx * out, y + ny * out], axis=1))
        inner.append(np.stack([x + nx * into, y + ny * into], axis=1))
    return tuple(_closed(np.concatenate(points) * unit) for points in (outer, inner))


def _closed(points: np.ndarray) -> QPainterPath:
    path = QPainterPath(QPointF(*points[0]))
    for x, y in points[1:]:
        path.lineTo(x, y)
    path.closeSubpath()
    return path


def _paper(painter: QPainter, look: Look, unit: float) -> None:
    outer, inner = _outline(look, unit)
    painter.fillPath(outer, QColor(WHITE))
    painter.save()
    painter.setClipPath(inner)
    box = QRectF(-look.width / 2 * unit, -look.height / 2 * unit, look.width * unit, look.height * unit)
    painter.fillRect(box, QColor(look.color))
    if look.pattern in ("grid", "lines"):
        _ruled(painter, box, look, unit)
    elif look.pattern == "news":
        _printed(painter, box, look, unit)
    painter.restore()
    if look.text:
        margin = min(0.04 * unit, 0.24 * box.height())
        fitted_text(painter, look.text, look.font, box.adjusted(margin, margin, -margin, -margin * 0.85), look.ink)


def _ruled(painter: QPainter, box: QRectF, look: Look, unit: float) -> None:
    line = QColor(look.ink)
    line.setAlphaF(0.13)
    painter.setPen(QPen(line, max(0.6, 0.0016 * unit)))
    gap = 0.052 * unit
    for n in range(1, math.ceil(box.height() / gap)):
        painter.drawLine(QPointF(box.left(), box.top() + n * gap), QPointF(box.right(), box.top() + n * gap))
    if look.pattern == "grid":
        for n in range(1, math.ceil(box.width() / gap)):
            painter.drawLine(QPointF(box.left() + n * gap, box.top()), QPointF(box.left() + n * gap, box.bottom()))


def _printed(painter: QPainter, box: QRectF, look: Look, unit: float) -> None:
    """Columns of a newspaper, in words that mean nothing. Laid out for one size, so the words are the same in every other."""
    chance, size = _chance(look.seed, 9), 1000
    painter.scale(unit / size, unit / size)
    box, unit = QRectF(box.x() * size / unit, box.y() * size / unit, box.width() * size / unit, box.height() * size / unit), size
    ink = QColor(look.ink)
    ink.setAlphaF(0.72)
    painter.setPen(ink)
    column, gap = 0.21 * unit, 0.018 * unit
    small, large = QFont("Georgia"), QFont("Georgia")
    small.setPixelSize(17)
    large.setPixelSize(42)
    large.setBold(True)
    for font in (small, large):
        font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    x = box.left() + 0.02 * unit
    while x < box.right():
        y = box.top() + chance.uniform(-0.04, 0.03) * unit
        while y < box.bottom():
            head = chance.random() < 0.3
            font = large if head else small
            painter.setFont(font)
            metrics = QFontMetricsF(font)
            for _ in range(int(chance.integers(1, 3)) if head else int(chance.integers(5, 11))):
                line = ""
                while metrics.horizontalAdvance(line) < column * (0.8 if head else 0.96):
                    line += str(chance.choice(LATIN)) + " "
                painter.save()
                painter.setClipRect(QRectF(x, y, column, metrics.height()), Qt.ClipOperation.IntersectClip)
                painter.drawText(QPointF(x, y + metrics.ascent()), line.capitalize() if head else line)
                painter.restore()
                y += metrics.height() * (0.95 if head else 1.02)
            y += 0.012 * unit
        x += column + gap


@lru_cache(maxsize=24)
def _relief(seed: int, reach: float, wide: int, high: int, unit: int) -> np.ndarray:
    """How the light falls on paper that isn't flat: around 1. `reach` is larger than the paper, in every size of video."""
    chance = _chance(seed, 5)
    out = np.ones((high, wide), np.float32)
    for size, much in ((0.5, 0.020), (0.16, 0.012), (0.012, 0.005)):
        count = math.ceil(reach / size) + 2
        small = chance.normal(0, 1, (count, count)).astype(np.float32)[: math.ceil(high / unit / size) + 2, : math.ceil(wide / unit / size) + 2]
        out += much * cv2.resize(small, None, fx=size * unit, fy=size * unit, interpolation=cv2.INTER_CUBIC)[:high, :wide]
    y, x = np.mgrid[0:high, 0:wide].astype(np.float32) / unit
    for _ in range(2 if min(wide, high) > 0.35 * unit else 0):  # it was folded once
        angle = chance.uniform(0, math.pi)
        far = (x - chance.uniform(0.2, 0.8) * wide / unit) * math.cos(angle) + (y - chance.uniform(0.2, 0.8) * high / unit) * math.sin(angle)
        out += np.where(far > 0, -0.05, 0.03) * np.exp(-np.abs(far) / 0.035)
    return np.clip(out, 0.8, 1.12)


def _lit(image: QImage, look: Look, unit: float) -> None:
    """Light and shadow on the paper, and its shadow on what is below it."""
    now = pixels(image)
    high, wide = now.shape[:2]
    light = _relief(look.seed, look.width + look.height + 0.4, wide, high, max(1, round(unit)))
    there = now[..., 3].copy()
    colors = np.minimum(now[..., :3] * light[..., None], there[..., None])
    dark = cv2.GaussianBlur(there, (0, 0), max(0.5, SHADOW * unit * 0.55)).astype(np.float32)
    move = np.float32([[1, 0, FALL[0] * unit], [0, 1, FALL[1] * unit]])
    dark = cv2.warpAffine(dark, move, (wide, high)) * look.shadow
    now[..., :3] = np.round(colors)
    now[..., 3] = np.round(there + dark * (1 - there / 255.0))


# The other things


def _tape(painter: QPainter, look: Look, unit: float) -> None:
    chance = _chance(look.seed, 3)
    w, h = look.width / 2 * unit, look.height / 2 * unit
    teeth = 7
    left = [QPointF(-w + chance.uniform(0, 0.007) * unit * (n % 2 * 2), -h + 2 * h * n / teeth) for n in range(teeth + 1)]
    right = [QPointF(w - chance.uniform(0, 0.007) * unit * (n % 2 * 2), h - 2 * h * n / teeth) for n in range(teeth + 1)]
    path = _closed(np.array([(p.x(), p.y()) for p in (*left[::-1], *right[::-1])]))
    color = QColor(look.color)
    color.setAlphaF(0.86)
    painter.fillPath(path, color)
    painter.setClipPath(path)
    for n in range(4):
        shine = QColor("white" if n % 2 else "black")
        shine.setAlphaF(0.06)
        y = chance.uniform(-1, 0.8) * h
        painter.fillRect(QRectF(-w, y, 2 * w, chance.uniform(0.1, 0.4) * h), shine)


def _marker(painter: QPainter, look: Look, unit: float) -> None:
    """A highlighter: a wide stroke with streaks, and ends that aren't straight."""
    chance = _chance(look.seed, 4)
    w, h, rows = look.width / 2 * unit, look.height * unit, 26
    ends = _wave(chance, rows) * 0.012 * unit
    more = _wave(chance, rows) * 0.012 * unit
    for n in range(rows):
        color = QColor(look.color)
        color.setAlphaF(float(np.clip(0.93 + chance.normal(0, 0.05), 0.72, 1)))
        bend = 0.08 * h * math.sin(n / rows * 3)
        painter.fillRect(QRectF(-w + ends[n] + bend, -h / 2 + h * n / rows, 2 * w - ends[n] + more[n] - bend, h / rows + 0.7), color)


def _words(painter: QPainter, look: Look, unit: float) -> None:
    fitted_text(painter, look.text, look.font, QRectF(-look.width / 2 * unit, -look.height / 2 * unit, look.width * unit, look.height * unit), look.ink)


def fitted_text(painter: QPainter, text: str, font: str, box: QRectF, ink: str) -> None:
    """As large as it can be in the box, in its middle."""
    path = letters(text, font)
    there = path.boundingRect()
    if there.isEmpty():
        return
    scale = min(box.width() / there.width(), box.height() / there.height())
    to = QTransform().translate(box.center().x(), box.center().y()).scale(scale, scale).translate(-there.center().x(), -there.center().y())
    painter.fillPath(to.map(path), QColor(ink))


@lru_cache(maxsize=128)
def letters(text: str, font: str) -> QPainterPath:
    """In letters 100 high. A new line in the text is one here too."""
    this = QFont(font)
    this.setPixelSize(100)
    this.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    if font != "Impact":  # it is as bold as it can be already
        this.setBold(True)
    metrics, path = QFontMetricsF(this), QPainterPath()
    lines = text.split("\n")
    widths = [metrics.horizontalAdvance(line) for line in lines]
    for number, (line, wide) in enumerate(zip(lines, widths)):
        path.addText(QPointF((max(widths) - wide) / 2, number * 100 * 1.02), this, line)
    return path


def _arrow(painter: QPainter, look: Look, unit: float) -> None:
    """Drawn by hand: a curve and two short lines, from the top left to the bottom right."""
    chance = _chance(look.seed, 6)
    w, h = look.width / 2 * unit, look.height / 2 * unit
    pen = QPen(QColor(look.color), 0.014 * unit, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    painter.setPen(pen)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    path = QPainterPath(QPointF(-w * 0.9, -h * 0.75))
    path.cubicTo(QPointF(-w * 0.1, -h * (1 + chance.uniform(0, 0.2))), QPointF(w * 0.75, -h * 0.5), QPointF(w * 0.72, h * 0.8))
    painter.drawPath(path)
    head = QPainterPath(QPointF(w * 0.30, h * 0.35))
    head.lineTo(w * 0.72, h * 0.84)
    head.lineTo(w * 0.97, h * 0.22)
    painter.drawPath(head)


def _spark(painter: QPainter, look: Look, unit: float) -> None:
    """Three short strokes beside something that matters."""
    pen = QPen(QColor(look.color), 0.013 * unit, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap)
    painter.setPen(pen)
    size = min(look.width, look.height) / 2 * unit
    for angle in (-150, -112, -74):
        x, y = math.cos(math.radians(angle)), math.sin(math.radians(angle))
        painter.drawLine(QPointF(x * size * 0.45, y * size * 0.45), QPointF(x * size, y * size))


_KINDS = {"paper": _paper, "tape": _tape, "marker": _marker, "words": _words, "arrow": _arrow, "spark": _spark}
