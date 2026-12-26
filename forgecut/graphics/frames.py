"""The other looks of an overlay: an instant photo, a circle, a neon sign, a window, a phone, a comic panel, or only the picture.

`behind` paints what lies under the picture and `over` what lies on it. The picture itself comes in between, in the
shape of `shape_of`. Sizes are in units of the short side of the video.
"""

import math
from dataclasses import dataclass

import cv2
import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPen

from ..plan.schema import OverlaySettings
from .paper import INK, fitted_text, pixels

LETTERS = "Segoe UI"


@dataclass(frozen=True)
class Measure:
    """In units, from the middle of the overlay."""

    width: float
    height: float
    picture: QRectF
    word: QRectF | None
    edge: float


@dataclass(frozen=True)
class Frame:
    """Shares of its size."""

    edge: float
    word: float  # room for a word below the picture
    head: float = 0.0  # more room above the picture
    foot: float = 0.0  # and below it, when there is no word
    ratio: tuple[float, float] = (0.2, 5.0)  # the picture is cut to fit between these
    stand_in: float = 1.0  # the shape of a stand-in


FRAMES = {
    "plain": Frame(0.0, 0.17),
    "polaroid": Frame(0.05, 0.17, foot=0.11, ratio=(0.85, 1.2)),
    "circle": Frame(0.03, 0.17, ratio=(1.0, 1.0)),
    "neon": Frame(0.06, 0.17),
    "window": Frame(0.012, 0.15, head=0.085, stand_in=1.45),
    "phone": Frame(0.03, 0.17, head=0.025, foot=0.0, ratio=(0.47, 0.6), stand_in=0.55),
    "comic": Frame(0.022, 0.16, stand_in=1.15),
}


def light(color: str, share: float) -> str:
    """This much of the color, and the rest white."""
    return "#" + "".join(f"{round(int(color[n : n + 2], 16) * share + 255 * (1 - share)):02X}" for n in (1, 3, 5))


def measure(s: OverlaySettings, ratio: float, word: bool) -> Measure:
    """Its longest side is `size`, with everything around the picture."""
    this = FRAMES[s.look]
    ratio = this.stand_in if s.stand_in else min(max(ratio, this.ratio[0]), this.ratio[1])
    edge = (this.edge * s.edge if s.look != "window" else this.edge) * s.size
    head, below = this.head * s.size, (this.word if word else this.foot) * s.size
    wide, high = min(1.0, ratio), min(1.0, 1 / ratio)
    share = min((s.size - 2 * edge) / wide, (s.size - 2 * edge - head - below) / high)
    w, h = share * wide, share * high
    broad, tall = w + 2 * edge, h + 2 * edge + head + below
    if word:  # a narrow picture still has room for its word
        broad = max(broad, 0.5 * s.size)
    top = -tall / 2
    at = QRectF(-broad / 2, tall / 2 - below, broad, below) if word else None
    return Measure(broad, tall, QRectF(-w / 2, top + edge + head, w, h), at, edge)


def inside(m: Measure, ratio: float, unit: float) -> tuple[int, int]:
    """The size of the picture, so that nothing of its place stays empty."""
    wide, high = m.picture.width() * unit, m.picture.height() * unit
    if abs(wide / max(1e-6, high) - ratio) > 0.02 * ratio:
        by = max(wide / ratio, high)
        wide, high = by * ratio, by
    return max(2, round(wide)), max(2, round(high))


def _box(m: Measure, unit: float) -> QRectF:
    p = m.picture
    return QRectF(p.x() * unit, p.y() * unit, p.width() * unit, p.height() * unit)


def _body(m: Measure, unit: float) -> QRectF:
    """The picture with its edge, without the word."""
    p, e = m.picture, m.edge
    return QRectF((p.x() - e) * unit, -m.height / 2 * unit, (p.width() + 2 * e) * unit, (p.bottom() + e + m.height / 2) * unit)


def _whole(m: Measure, unit: float) -> QRectF:
    return QRectF(-m.width / 2 * unit, -m.height / 2 * unit, m.width * unit, m.height * unit)


def _round(box: QRectF, radius: float) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(box, radius, radius)
    return path


def shape_of(s: OverlaySettings, m: Measure, unit: float) -> QPainterPath:
    """Where the picture is seen."""
    box = _box(m, unit)
    if s.look == "circle":
        path = QPainterPath()
        path.addEllipse(box)
        return path
    return _round(box, {"neon": 0.045, "phone": 0.05, "plain": 0.012}.get(s.look, 0.0) * s.size * unit)


def behind(painter: QPainter, s: OverlaySettings, m: Measure, unit: float, cut_out: bool) -> None:
    body, whole, shape, side = _body(m, unit), _whole(m, unit), shape_of(s, m, unit), s.size * unit
    if s.look == "plain":
        if s.stand_in or not cut_out:
            painter.fillPath(shape, QColor(light(s.color, 0.55)))
        return
    if s.look == "polaroid":
        painter.fillPath(_round(QRectF(whole.x(), whole.y(), whole.width(), whole.height()), 0.012 * side), QColor(s.edge_color))
    elif s.look == "circle":
        ring = QPainterPath()
        ring.addEllipse(body)
        painter.fillPath(ring, QColor(s.edge_color))
    elif s.look == "neon":
        painter.fillPath(_round(whole if m.word else body, 0.09 * side), QColor("#12101C"))
    elif s.look == "window":
        painter.fillPath(_round(whole, 0.03 * side), QColor("#F7F7FA"))
    elif s.look == "phone":
        painter.fillPath(_round(body, 0.08 * side), QColor("#16171B"))
    elif s.look == "comic":
        painter.fillRect(body, QColor(INK))
    painter.fillPath(shape, QColor("#211D33" if s.look == "neon" else light(s.color, 0.55)))
    if cut_out and s.look == "comic":
        _rays(painter, shape, light(s.color, 0.95))


def _rays(painter: QPainter, shape: QPainterPath, color: str) -> None:
    box = shape.boundingRect()
    middle, far = box.center(), box.width() + box.height()
    rays = QPainterPath()
    for number in range(12):
        a, b = (math.tau * (number + part) / 12 for part in (0.0, 0.5))
        rays.moveTo(middle)
        rays.lineTo(middle + QPointF(math.cos(a), math.sin(a)) * far)
        rays.lineTo(middle + QPointF(math.cos(b), math.sin(b)) * far)
        rays.closeSubpath()
    painter.save()
    painter.setClipPath(shape)
    painter.fillPath(rays, QColor(color))
    painter.restore()


def over(painter: QPainter, s: OverlaySettings, m: Measure, unit: float, word: str, cut_out: bool) -> None:
    body, side, shape = _body(m, unit), s.size * unit, shape_of(s, m, unit)
    painter.setBrush(Qt.BrushStyle.NoBrush)
    at = QRectF(m.word.x() * unit, m.word.y() * unit, m.word.width() * unit, m.word.height() * unit) if m.word else None
    if s.look == "neon":
        line = max(1.0, m.edge * unit * 0.3)
        ring = _round((at.united(body) if at else body).adjusted(line * 1.6, line * 1.6, -line * 1.6, -line * 1.6), 0.075 * side)
        for wide, there in ((4.5, 46), (2.6, 90), (1.0, 255)):
            color = QColor(s.color)
            color.setAlpha(there)
            painter.setPen(QPen(color, line * wide))
            painter.drawPath(ring)
        painter.setPen(QPen(QColor(light(s.color, 0.25)), line * 0.45))
        painter.drawPath(ring)
        if at:
            fitted_text(painter, word, LETTERS, at.adjusted(at.width() * 0.12, 0, -at.width() * 0.12, -at.height() * 0.46), light(s.color, 0.6))
        return
    if s.look == "window":
        bar, dot = QRectF(body.x(), body.y(), body.width(), (m.picture.y() + m.height / 2) * unit), 0.013 * side
        for number, color in enumerate(("#FF5F57", "#FEBC2E", "#28C840")):
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(color))
            painter.drawEllipse(QPointF(bar.x() + dot * (3 + 3.4 * number), bar.center().y()), dot, dot)
        painter.setBrush(QColor("#E4E4EA"))
        line = QRectF(bar.x() + dot * 14, bar.center().y() - dot * 1.3, bar.width() - dot * 18, dot * 2.6)
        if line.width() > dot * 4:
            painter.drawRoundedRect(line, dot * 1.3, dot * 1.3)
    elif s.look == "phone":
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor("#16171B"))
        wide, tall = m.picture.width() * unit * 0.3, 0.022 * side
        painter.drawRoundedRect(QRectF(-wide / 2, _box(m, unit).y() + tall * 0.7, wide, tall), tall / 2, tall / 2)
        painter.setPen(QPen(QColor(255, 255, 255, 60), max(1.0, 0.004 * side)))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPath(_round(body.adjusted(1, 1, -1, -1), 0.078 * side))
    elif s.look == "polaroid":
        painter.setPen(QPen(QColor(0, 0, 0, 40), max(1.0, 0.004 * side)))
        painter.drawPath(shape)
    elif s.look == "comic":
        painter.setPen(QPen(QColor(INK), max(1.0, m.edge * unit * 0.8)))
        painter.drawRect(_box(m, unit))
    if at is None:
        return
    if s.look == "polaroid":  # written by hand
        fitted_text(painter, word, "Segoe Print", at.adjusted(at.width() * 0.08, at.height() * 0.12, -at.width() * 0.08, -at.height() * 0.2), "#2B2B33")
    elif s.look == "window":
        fitted_text(painter, word, LETTERS, at.adjusted(at.width() * 0.08, at.height() * 0.24, -at.width() * 0.08, -at.height() * 0.26), INK)
    elif s.look == "comic":
        box = at.adjusted(at.width() * 0.04, at.height() * 0.14, -at.width() * 0.04, -at.height() * 0.04)
        painter.setPen(QPen(QColor(INK), max(1.0, 0.012 * side)))
        painter.setBrush(QColor(light(s.color, 0.85)))
        painter.drawRect(box)
        fitted_text(painter, word.upper(), "Comic Sans MS", box.adjusted(box.width() * 0.07, box.height() * 0.2, -box.width() * 0.07, -box.height() * 0.2), INK)
    else:  # on a label
        high = at.height() * 0.86
        tag = QRectF(at.x() + at.width() * 0.04, at.bottom() - high, at.width() * 0.92, high)
        painter.fillPath(_round(tag, high * 0.34), QColor(s.edge_color))
        tag = tag.adjusted(high * 0.09, high * 0.09, -high * 0.09, -high * 0.09)
        painter.fillPath(_round(tag, high * 0.27), QColor(s.color))
        fitted_text(painter, word, LETTERS, tag.adjusted(high * 0.28, high * 0.17, -high * 0.28, -high * 0.17), INK)


def glow(image: QImage, unit: float, color: str) -> None:
    """Light of this color around it, where other looks have a shadow."""
    now, paint = pixels(image), QColor(color)
    there = now[..., 3].copy()
    around = cv2.GaussianBlur(there, (0, 0), max(0.5, 0.022 * unit)).astype(np.float32) * 0.75 * (1 - there / 255.0)
    for channel, part in enumerate((paint.blue(), paint.green(), paint.red())):
        now[..., channel] = np.clip(now[..., channel] + around * part / 255, 0, 255)
    now[..., 3] = np.clip(there + around * 0.8, 0, 255)
