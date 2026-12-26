"""Where every word of a subtitle goes on the picture.

The preview paints this with Qt, and the export writes the same places into an ASS file
for FFmpeg. Everything is measured in pixels of the finished video, so both look the same.
"""

import struct
from dataclasses import dataclass
from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QFont, QFontMetricsF, QPainter, QPainterPath, QPen, QRawFont

from ..plan.schema import CaptionSettings
from .look import style_of, written
from .shown import Shown

SAFE = 0.05  # nothing is closer to the edge than this share of the picture
WIDEST = 0.86  # of the picture
MOST_LINES = 2


@dataclass(frozen=True)
class Face:
    """A font at one size. `tall` is the height of a line, the way FFmpeg's subtitles count it."""

    font: QFont
    metrics: QFontMetricsF
    up: float
    tall: float

    def width(self, text: str) -> float:
        return self.metrics.horizontalAdvance(text)


@lru_cache(maxsize=64)
def face(family: str, pixels: int, bold: bool, italic: bool) -> Face:
    font = QFont(family)
    font.setPixelSize(pixels)
    font.setBold(bold)
    font.setItalic(italic)
    font.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    font.setStyleStrategy(QFont.StyleStrategy.PreferAntialias)
    metrics = QFontMetricsF(font)
    raw = QRawFont.fromFont(font)
    os2, head = raw.fontTable("OS/2").data(), raw.fontTable("head").data()
    if len(os2) >= 78 and len(head) >= 20:  # libass uses these numbers, and Qt uses others
        up, down = struct.unpack(">HH", os2[74:78])
        units = struct.unpack(">H", head[18:20])[0]
        if up + down and units:
            return Face(font, metrics, up * pixels / units, (up + down) * pixels / units)
    return Face(font, metrics, metrics.ascent(), metrics.ascent() + metrics.descent())


def face_for(settings: CaptionSettings, height: int) -> Face:
    style = style_of(settings.style)
    return face(settings.font, max(6, round(settings.size * height)), style.bold, style.italic)


def border_of(settings: CaptionSettings, height: int) -> float:
    return max(1.0, settings.size * height * style_of(settings.style).border)


@dataclass(frozen=True)
class Line:
    words: tuple[int, ...]  # their numbers in the caption
    text: str
    x: float  # left edge of the text
    y: float  # top of the line
    offsets: tuple[float, ...]  # of every word, from x
    starts: tuple[int, ...]  # of every word, as a place in the text


@dataclass(frozen=True)
class Block:
    lines: tuple[Line, ...]
    face: Face
    rect: QRectF  # around all of the text


def break_lines(texts: list[str], settings: CaptionSettings, width: int, height: int) -> list[list[int]]:
    """Fill the lines, then move words down so both are about as wide."""
    this = face_for(settings, height)
    room = width * WIDEST
    texts = [written(t, settings) for t in texts]

    def wide(numbers: list[int]) -> float:
        return this.width(" ".join(texts[n] for n in numbers))

    lines: list[list[int]] = [[]]
    for number in range(len(texts)):
        if lines[-1] and wide([*lines[-1], number]) > room:
            lines.append([])
        lines[-1].append(number)
    if len(lines) == 2:
        everything = lines[0] + lines[1]
        options = [(everything[:n], everything[n:]) for n in range(1, len(everything))]
        # A longer second line looks calmer than a longer first one.
        fitting = [o for o in options if wide(o[0]) <= room and wide(o[1]) <= room]
        if fitting:
            lines = list(min(fitting, key=lambda o: max(wide(o[0]) * 1.05, wide(o[1]))))
    return [line for line in lines if line]


def fits(texts: list[str], settings: CaptionSettings, width: int, height: int) -> bool:
    lines = break_lines(texts, settings, width, height)
    return len(lines) <= (1 if style_of(settings.style).most_words <= 3 and len(texts) > 1 else MOST_LINES)


def lay_out(texts: list[str], settings: CaptionSettings, width: int, height: int) -> Block:
    this = face_for(settings, height)
    texts = [written(t, settings) for t in texts]
    lines = break_lines(texts, settings, width, height)
    rows = [" ".join(texts[n] for n in line) for line in lines]
    widths = [this.width(row) for row in rows]
    block_width, block_height = max(widths, default=0), this.tall * len(rows)
    middle_x = _inside(settings.x * width, block_width, width)
    top = _inside(settings.y * height, block_height, height) - block_height / 2
    done = []
    for number, (line, row) in enumerate(zip(lines, rows)):
        starts, at = [], 0
        for n in line:
            starts.append(at)
            at += len(texts[n]) + 1
        offsets = tuple(this.width(row[:start]) for start in starts)
        done.append(Line(tuple(line), row, middle_x - widths[number] / 2, top + number * this.tall, offsets, tuple(starts)))
    return Block(tuple(done), this, QRectF(middle_x - block_width / 2, top, block_width, block_height))


def _inside(middle: float, size: float, whole: float) -> float:
    """Keeps the text in the safe area, whatever place was chosen."""
    low, high = whole * SAFE + size / 2, whole * (1 - SAFE) - size / 2
    return whole / 2 if low > high else min(max(middle, low), high)


def lay_out_shown(shown: Shown, width: int, height: int) -> Block:
    return lay_out([word.text for word in shown.words], shown.settings, width, height)


def marked_words(settings: CaptionSettings, spoken: int, strong: frozenset[int]) -> frozenset[int]:
    """The words in the highlight color."""
    style = style_of(settings.style)
    return (frozenset((spoken,)) if style.marks_word else frozenset()) | (strong if style.marks_strong else frozenset())


def paint(painter: QPainter, block: Block, settings: CaptionSettings, height: int, spoken: int, strong: frozenset[int] = frozenset()) -> None:
    """Draws on a painter that uses the pixels of the finished video. `spoken` is the word that is said now."""
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    marks = marked_words(settings, spoken, strong)
    plain, marked = QPainterPath(), QPainterPath()
    for line in block.lines:
        base = line.y + block.face.up
        for number, offset, start in zip(line.words, line.offsets, line.starts):
            text = line.text[start:].split(" ", 1)[0]
            (marked if number in marks else plain).addText(QPointF(line.x + offset, base), block.face.font, text)
    both = QPainterPath(plain)
    both.addPath(marked)
    pen = QPen(QColor(settings.outline), 2 * border_of(settings, height), Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin)
    painter.strokePath(both, pen)
    painter.fillPath(plain, QBrush(QColor(settings.color)))
    painter.fillPath(marked, QBrush(QColor(settings.highlight)))
