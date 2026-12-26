"""Text and drawings of Windows for the effects, painted once and kept. Needs a QGuiApplication."""

import math
import re
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache

import cv2
import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QLinearGradient, QPainter, QPainterPath

from ..core.fonts import font_of
from ..graphics.paper import pixels
from .tools import laid

EMOJI = "Segoe UI Emoji"


def font(family: str, size: float, bold: bool = False, spacing: float = 0.0) -> QFont:
    name, weight = font_of(family) if family != EMOJI else (family, QFont.Weight.Normal)
    made = QFont(name)
    made.setPixelSize(max(1, round(size)))
    made.setWeight(weight if name != family else QFont.Weight.Bold if bold else QFont.Weight.Normal)
    if spacing:
        made.setLetterSpacing(QFont.SpacingType.AbsoluteSpacing, spacing)
    return made


def sheet(wide: int, high: int, paint: Callable[[QPainter], None]) -> np.ndarray:
    """An empty picture with something painted on it: blue, green, red (times how much is there) and how much is there."""
    image = QImage(wide, high, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
    try:
        paint(painter)
    finally:
        painter.end()
    return pixels(image).copy()


def as_page(p: np.ndarray, size: float, narrow: float) -> tuple[int, int, int, int, Callable[[np.ndarray], np.ndarray]]:
    """A page of letters over the picture, with as many of them in every size of it: rows, columns, the pixels of
    one letter (high, wide), and what makes a page of these letters as large as the picture. `size` is a share of the short side."""
    high, wide = p.shape[:2]
    side = min(high, wide)
    down, along = high / side / size, wide / side / size / narrow
    tall, across = max(6, math.ceil(size * side)), max(4, math.ceil(size * side * narrow))

    def whole(page: np.ndarray) -> np.ndarray:
        return cv2.resize(page[: max(1, round(down * tall)), : max(1, round(along * across))], (wide, high), interpolation=cv2.INTER_AREA)

    return math.ceil(down), math.ceil(along), tall, across, whole


@lru_cache(maxsize=12)
def marks(text: str, family: str, wide: int, high: int, fill: float = 0.95) -> np.ndarray:
    """Every letter in a small box of its own: their masks, one after another."""
    letters = font(family, high * fill, True)
    done = [sheet(wide, high, lambda p, c=c: (p.setFont(letters), p.setPen(QColor("#FFFFFF")), p.drawText(QRectF(-wide, 0, wide * 3, high), Qt.AlignmentFlag.AlignCenter, c)))[..., 3] for c in text]
    return np.stack(done)


@lru_cache(maxsize=12)
def line(text: str, family: str, high: int, color: str, bold: bool = True) -> np.ndarray:
    """A line of text, as wide as it is."""
    letters = font(family, high * 0.72, bold)
    wide = max(2, math.ceil(QFontMetricsF(letters).horizontalAdvance(text)) + 4)
    return sheet(wide, high, lambda p: (p.setFont(letters), p.setPen(QColor(color)), p.drawText(QRectF(0, 0, wide, high), Qt.AlignmentFlag.AlignCenter, text)))


@lru_cache(maxsize=24)
def drawing(text: str, size: int = 160) -> np.ndarray:
    """An emoji or a letter in a square."""
    letters = font(EMOJI, size * 0.74)
    return sheet(size, size, lambda p: (p.setFont(letters), p.setPen(QColor("#FFFFFF")), p.drawText(QRectF(-size, 0, size * 3, size), Qt.AlignmentFlag.AlignCenter, text)))


@lru_cache(maxsize=8)
def note(sign: str, color: str, size: int = 160) -> np.ndarray:
    """A banknote of no country, in a square."""

    def paint(p: QPainter) -> None:
        dark, light = QColor(color).darker(190), QColor(color).lighter(135)
        paper = QRectF(size * 0.03, size * 0.28, size * 0.94, size * 0.44)
        p.setPen(QColor(dark))
        p.setBrush(QColor(color))
        p.drawRoundedRect(paper, size * 0.02, size * 0.02)
        p.setBrush(Qt.BrushStyle.NoBrush)
        inner = paper.adjusted(size * 0.035, size * 0.035, -size * 0.035, -size * 0.035)
        p.drawRect(inner)
        p.setBrush(light)
        p.drawEllipse(paper.center(), size * 0.14, size * 0.14)
        letters = font("Segoe UI", size * (0.2 if len(sign) == 1 else 0.11), True)
        p.setFont(letters)
        p.drawText(paper, Qt.AlignmentFlag.AlignCenter, sign)

    return sheet(size, size, paint)


# Text of the user with several lines


def rows_in(text: str) -> list[str]:
    return [" ".join(row.split()) for row in text.split("\n") if row.strip()]


NUMBER = re.compile(r"[-+]?\d[\d ,.]*")


@dataclass(frozen=True)
class Amount:
    """A number as it was written, so it can be shown with other digits: $1,200 or 45 %."""

    name: str
    value: float
    before: str = ""
    after: str = ""
    decimals: int = 0
    comma: str = ""  # between thousands

    def at(self, share: float) -> str:
        """The number on its way from 0."""
        now = f"{self.value * share:,.{self.decimals}f}"
        now = now.replace(",", "\0").replace(".", "," if self.comma == "." else ".").replace("\0", self.comma)
        return self.before + (now[1:] if now.startswith("-") and not float(now[1:].replace(",", "").replace(".", "").replace(" ", "") or 0) else now) + self.after


def amount_in(row: str) -> Amount | None:
    """The last number in a line, and what is written around it. What isn't part of the number is its name."""
    found = [m for m in NUMBER.finditer(row) if any(c.isdigit() for c in m.group())]
    if not found:
        return None
    m = found[-1]
    if len(found) > 1 and row[found[-2].end() : m.start()].strip() == "/":  # 4.8/5
        m = found[-2]
    digits, start = m.group().rstrip(" ,."), m.start()
    if " " in digits and not re.fullmatch(r"[-+]?\d{1,3}( \d{3})+([,.]\d+)?", digits):  # two numbers, such as a year and an amount
        start, digits = start + digits.rindex(" ") + 1, digits[digits.rindex(" ") + 1 :]
    comma, plain = "", digits
    if parts := re.fullmatch(r"([-+]?\d{1,3})((?:[ ,.]\d{3})+)([,.]\d+)?", digits):  # 1,200 or 1.200,50
        marks = {c for c in parts[2] if not c.isdigit()}
        if len(marks) == 1:
            comma = marks.pop()
            plain = parts[1] + re.sub(r"\D", "", parts[2]) + (parts[3] or "").replace(",", ".")
    plain = plain.replace(" ", "")
    if plain.count(",") == 1 and "." not in plain:
        plain = plain.replace(",", ".")
    try:
        value = float(plain.replace(",", ""))
    except ValueError:
        return None
    left, right = row[:start], row[start + len(digits) :]
    before = re.search(r"[^\s\w]*$", left)[0]
    before = before if before not in (":", "-", "=", "|") else ""
    after = re.match(r"\s?/\s?\d+|\s?[^\s\w]+[A-Za-z]{0,2}|[A-Za-z]{1,3}(?!\w)", right)
    after = after[0] if after else ""
    name = " ".join((left[: len(left) - len(before)] + " " + right[len(after) :]).split()).rstrip(" :-=|")
    return Amount(name, max(-1e12, min(1e12, value)), before, after, len(plain.partition(".")[2]) if "." in plain else 0, comma)


def onto(p: np.ndarray, left: float, top: float, wide: float, high: float, paint: Callable[[QPainter], None], there: float = 1.0) -> None:
    """Paints on a part of the picture itself. The painter counts in pixels of the whole picture."""
    a, b = max(0, math.floor(left)), max(0, math.floor(top))
    c, d = min(p.shape[1], math.ceil(left + wide)), min(p.shape[0], math.ceil(top + high))
    if c - a < 1 or d - b < 1 or there <= 0.003:
        return
    image = sheet(c - a, d - b, lambda q: (q.translate(-a, -b), paint(q)))
    if there < 1:
        image = cv2.convertScaleAbs(image, alpha=there)
    p[b:d, a:c] = laid(p[b:d, a:c], image)


@lru_cache(maxsize=4)
def stand_in(words: str, cut_out: bool, high: int = 480) -> np.ndarray:
    """What is seen until the user gives a file: blue, green, red and how solid it is."""
    wide = high if cut_out else high * 4 // 3

    def paint(q: QPainter) -> None:
        shade = QLinearGradient(0, 0, wide, high)
        shade.setColorAt(0, QColor("#7A6BFF"))
        shade.setColorAt(1, QColor("#22C7D6"))
        q.setPen(Qt.PenStyle.NoPen)
        q.setBrush(shade)
        if cut_out:
            path, middle = QPainterPath(), high / 2
            for n in range(6):
                turn = math.pi / 3 * n + math.pi / 6
                place = QPointF(middle + math.cos(turn) * high * 0.47, middle + math.sin(turn) * high * 0.47)
                path.lineTo(place) if n else path.moveTo(place)
            path.closeSubpath()
            q.drawPath(path)
        else:
            q.drawRect(QRectF(0, 0, wide, high))
        letters = font("Segoe UI", high * 0.13, True)
        q.setFont(letters)
        q.setPen(QColor("#FFFFFF"))
        q.drawText(QRectF(0, 0, wide, high), Qt.AlignmentFlag.AlignCenter, words)

    return sheet(wide, high, paint)
