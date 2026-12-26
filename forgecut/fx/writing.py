"""Text for titles and motion graphics: set letter by letter, so each of them can move, and painted sharp in any size."""

import math
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache

import cv2
import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, QTextBoundaryFinder
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QTransform

from ..core.fonts import PLAIN, font_of
from .letters import EMOJI, rows_in, sheet
from .tools import laid, screen, soft, unit

EM = 100  # pixels in which letters are measured
HEAVY = "Segoe UI Black"

Paint = Callable[[QPainter], None]


@lru_cache(maxsize=256)
def _font(family: str) -> QFont:
    name, weight = font_of(family)
    made = QFont(name)
    made.setPixelSize(EM)
    made.setWeight(weight)
    made.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return made


@lru_cache(maxsize=4000)
def _glyph(sign: str, family: str) -> QPainterPath:
    path = QPainterPath()
    path.addText(QPointF(0, 0), _font(family), sign)
    return path


def _signs(text: str) -> list[str]:
    """What is one letter for the reader: ñ and 👩‍🚀 are one."""
    finder, done, start = QTextBoundaryFinder(QTextBoundaryFinder.BoundaryType.Grapheme, text), [], 0
    units = text.encode("utf-16-le")  # Qt counts in these
    while (end := finder.toNextBoundary()) != -1:
        done.append(units[start * 2 : end * 2].decode("utf-16-le"))
        start = end
    return done


def _is_picture(sign: str) -> bool:
    return any(0x1F000 <= ord(c) <= 0x1FAFF or 0x2600 <= ord(c) <= 0x27BF or ord(c) == 0xFE0F for c in sign)


@dataclass(frozen=True)
class Sign:
    text: str
    x: float  # from the start of its line, in heights of the letters
    wide: float
    row: int
    word: int  # among all words
    number: int  # among all letters


@dataclass(frozen=True)
class Row:
    text: str
    wide: float
    signs: tuple[Sign, ...]


@lru_cache(maxsize=128)
def _rows(text: str, family: str, apart: float) -> tuple[Row, ...]:
    sizes, done, word, number = QFontMetricsF(_font(family)), [], -1, 0
    for k, line in enumerate(rows_in(text)):
        so_far, x, signs, before = "", 0.0, [], " "
        for place, sign in enumerate(_signs(line)):
            so_far += sign
            wide = sizes.horizontalAdvance(so_far) / EM - x
            if not sign.isspace():
                word += before.isspace()
                signs.append(Sign(sign, x + apart * place, wide, k, word, number))
                number += 1
            before = sign
            x += wide
        done.append(Row(line, x + apart * place, tuple(signs)))
    return tuple(done)


@dataclass(frozen=True)
class Pose:
    """How a letter is moved away from its place, around its own middle."""

    x: float = 0.0  # in heights of the letters
    y: float = 0.0
    size: float = 1.0
    turn: float = 0.0
    there: float = 1.0
    wide: float = 1.0


class Text:
    """Lines of text in their place. All numbers are pixels of the picture."""

    def __init__(self, rows: tuple[Row, ...], family: str, tall: float, step: float, left: float, middle: float, align: str):
        self.rows, self.family, self.tall, self.step, self.align = rows, family, tall, step, align
        self.wide = max(r.wide for r in rows) * tall
        self.left = left
        self.cap = QFontMetricsF(_font(family)).capHeight() / EM * tall or 0.7 * tall
        self.first = middle - (len(rows) - 1) / 2 * step  # the middle of the first line

    @property
    def signs(self) -> list[Sign]:
        return [s for r in self.rows for s in r.signs]

    @property
    def words(self) -> int:
        return max((s.word for r in self.rows for s in r.signs), default=-1) + 1

    def x_of(self, row: int) -> float:
        free = self.wide - self.rows[row].wide * self.tall
        return self.left + free * {"left": 0.0, "center": 0.5, "right": 1.0}[self.align]

    def base(self, row: int) -> float:
        return self.first + row * self.step + self.cap / 2

    def box_of(self, row: int, room: float = 0.0) -> QRectF:
        """Around the capital letters of a line. `room` in heights of the letters."""
        far = room * self.tall
        return QRectF(self.x_of(row) - far, self.base(row) - self.cap - far, self.rows[row].wide * self.tall + 2 * far, self.cap + 2 * far)

    @property
    def box(self) -> QRectF:
        """Around everything, also what hangs below the lines."""
        return QRectF(self.left - 0.1 * self.tall, self.base(0) - self.cap - 0.35 * self.tall, self.wide + 0.2 * self.tall, (len(self.rows) - 1) * self.step + self.cap + 0.7 * self.tall)

    def place(self, sign: Sign, pose: Pose = Pose()) -> QTransform:
        """From the letter in the size `EM` to the picture."""
        x, y = self.x_of(sign.row) + (sign.x + sign.wide / 2) * self.tall, self.base(sign.row) - self.cap / 2
        to = QTransform()
        to.translate(x + pose.x * self.tall, y + pose.y * self.tall)
        to.rotate(pose.turn)
        to.scale(self.tall / EM * pose.size * pose.wide, self.tall / EM * pose.size)
        to.translate(-sign.wide / 2 * EM, self.cap / 2 / self.tall * EM)
        return to

    def path(self, sign: Sign, pose: Pose = Pose()) -> QPainterPath:
        return self.place(sign, pose).map(_glyph(sign.text, self.family))

    def write(self, q: QPainter, fill, row: int | None = None, move: Callable[[Sign], Pose] | None = None, edge: QPen | None = None) -> None:
        """`fill` is a color, a brush, or says the color of each letter. `move` says where a letter is. With `edge` only its line is drawn."""
        for sign in self.signs if row is None else self.rows[row].signs:
            pose = move(sign) if move else Pose()
            if pose.there <= 0.004 or pose.size <= 0.004:
                continue
            q.setOpacity(min(1.0, pose.there))
            if _is_picture(sign.text):
                if edge is None:
                    self._picture(q, sign, pose)
                continue
            path = self.path(sign, pose)
            if edge is not None:
                q.strokePath(path, edge)
            else:
                color = fill(sign) if callable(fill) else fill
                q.fillPath(path, color if isinstance(color, QBrush) else QBrush(QColor(color)))
        q.setOpacity(1.0)

    def _picture(self, q: QPainter, sign: Sign, pose: Pose) -> None:
        letters = QFont(EMOJI)
        letters.setPixelSize(EM)
        q.save()
        q.setTransform(self.place(sign, pose) * q.transform())
        q.setFont(letters)
        q.setPen(QColor("#FFFFFF"))
        q.drawText(QRectF(-EM, -EM * 1.05, EM * 2 + sign.wide * EM, EM * 1.35), Qt.AlignmentFlag.AlignCenter, sign.text)
        q.restore()


def text_in(p: np.ndarray, text: str, family: str, size: float, x: float = 0.5, y: float = 0.5, align: str = "center", most_wide: float = 0.9, most_high: float = 0.86,
            gap: float = 1.16, apart: float = 0.0) -> Text | None:  # fmt: skip
    """Lines of text with their middle at `x`, `y` (shares of the picture). `size` is a share of the short side: smaller
    when the longest line would not fit. None when there is no text."""
    rows = _rows(text, family or PLAIN, round(apart, 3))
    if not rows or not any(r.signs for r in rows):
        return None
    side, (high, wide) = unit(p), p.shape[:2]
    tall = max(4.0, min(size * side, most_wide * wide / max(r.wide for r in rows), most_high * high / (len(rows) * gap)))
    left = x * wide - max(r.wide for r in rows) * tall / 2 if align == "center" else x * wide - (max(r.wide for r in rows) * tall if align == "right" else 0)
    return Text(rows, family or PLAIN, tall, tall * gap, left, y * high, align)


def text_at(text: str, family: str, tall: float, left: float, middle: float, align: str = "left", wide: float | None = None, gap: float = 1.2) -> Text | None:
    """The same in pixels. `wide` is the most it can have: a longer text gets smaller."""
    rows = _rows(text, family or PLAIN, 0.0)
    if not rows or not any(r.signs for r in rows):
        return None
    most = max(r.wide for r in rows)
    if wide is not None:
        tall = min(tall, wide / most)
    left = left - most * tall * {"left": 0.0, "center": 0.5, "right": 1.0}[align]
    return Text(rows, family or PLAIN, max(3.0, tall), max(3.0, tall) * gap, left, middle, align)


def wrapped(text: str, family: str, tall: float, wide: float) -> str:
    """With new lines where a line would be too long."""
    done = []
    for line in rows_in(text):
        now = ""
        for word in line.split():
            longer = f"{now} {word}".strip()
            if now and _rows(longer, family or PLAIN, 0.0)[0].wide * tall > wide:
                done.append(now)
                now = word
            else:
                now = longer
        done.append(now)
    return "\n".join(done)


# Onto the picture


def lay(p: np.ndarray, paint: Paint, box: QRectF | None = None, shadow: float = 0.0, there: float = 1.0, glow: float = 0.0) -> np.ndarray:
    """Paints over the picture, as a new one. The painter counts in its pixels. `box` is where something is painted at most."""
    out = p.copy()
    if there <= 0.003:
        return out
    side, (high, wide) = unit(p), p.shape[:2]
    room = side * (0.07 if glow else 0.045 if shadow else 0.004) + 2
    a, b, c, d = 0, 0, wide, high
    if box is not None:
        a, b = max(0, math.floor(box.left() - room)), max(0, math.floor(box.top() - room))
        c, d = min(wide, math.ceil(box.right() + room)), min(high, math.ceil(box.bottom() + room))
    if c - a < 1 or d - b < 1:
        return out
    image = sheet(c - a, d - b, lambda q: (q.translate(-a, -b), paint(q)))
    if there < 1:
        image = cv2.convertScaleAbs(image, alpha=there)
    part = out[b:d, a:c]
    if shadow > 0:
        fall = min(round(side * 0.007), d - b - 1)
        dark = image[..., 3]
        dark = cv2.copyMakeBorder(dark[: d - b - fall], fall, 0, 0, 0, cv2.BORDER_CONSTANT, value=0) if fall else dark
        left = cv2.convertScaleAbs(cv2.bitwise_not(cv2.convertScaleAbs(soft(dark, side * 0.011), alpha=min(1.0, 1.15 * shadow))))
        part[:] = cv2.multiply(part, cv2.merge([left] * 3), scale=1 / 255)
    if glow > 0:
        part[:] = screen(part, cv2.addWeighted(soft(image[..., :3], side * 0.01), 0.9 * glow, soft(image[..., :3], side * 0.032), 1.2 * glow, 0))
    part[:] = laid(part, image)
    return out


def around(*boxes: QRectF) -> QRectF:
    done = QRectF(boxes[0])
    for box in boxes[1:]:
        done = done.united(box)
    return done


def pen(color: str | QColor, wide: float, round_ends: bool = True) -> QPen:
    cap, join = (Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin) if round_ends else (Qt.PenCapStyle.FlatCap, Qt.PenJoinStyle.MiterJoin)
    return QPen(QColor(color), max(0.5, wide), Qt.PenStyle.SolidLine, cap, join)


def clear(color: str, share: float) -> QColor:
    """A color that is only partly there."""
    made = QColor(color)
    made.setAlphaF(min(1.0, max(0.0, share)))
    return made


def ink_on(color: str) -> str:
    """Black or white: what can be read on this color."""
    c = QColor(color)
    return "#14161C" if 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue() > 150 else "#FFFFFF"


def drawn_until(path: QPainterPath, share: float) -> QPainterPath:
    """The first part of a line, for one that is drawn. Any path: it becomes many short pieces."""
    long = path.length()
    if share >= 1 or long <= 0:
        return path
    done = QPainterPath(path.pointAtPercent(0))
    steps = max(2, min(160, int(long * share / 4)))
    for k in range(1, steps + 1):
        done.lineTo(path.pointAtPercent(min(1.0, share * k / steps)))
    return done
