"""Pictures and clips that lie over the video: the user's own, or a stand-in that is drawn here.

A stand-in shows the same thing with an emoji of Windows and its word below, so the video is finished also when nobody
replaces it. `Overlays` gets them ready for a frame, one frame after another, because clips are read from their
files. `lay` then puts them over the frame: for the preview (one plane) and the export (yuv420p, three planes).

Sizes are in units of the short side of the video.
"""

import logging
import math
from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, replace
from functools import lru_cache
from pathlib import Path

import av
import cv2
import numpy as np
from PySide6.QtCore import QPointF, QRectF, QSize, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QImage, QPainter, QPainterPath, QPen

from ..media.probe import picture_reader
from ..media.reader import MATRIX, Reader
from ..fusion.draw import Film
from ..fx.blend import together
from ..fx.keying import taken_out
from ..fx.pixels import as_before, as_colors, as_picture
from ..plan.curves import most_of, settled
from ..plan.schema import Format, OverlaySettings
from ..plan.timing import TIE
from ..project.model import MediaItem
from ..render.room import Seen, carried
from ..space.models import load
from . import frames, paper
from .frames import Measure, light
from .paper import INK, WHITE, fitted_text, pixels
from .moves import Pose, pose
from .stage import Planes, as_planes

log = logging.getLogger(__name__)

EMOJI = "Segoe UI Emoji"
LETTERS = "Segoe UI"
NOTHING = object()  # a 3D model that can't be read
MOST_ART, MOST_LAID, MOST_FILES = 10, 16, 4
STILL = {name: OverlaySettings.model_fields[name].default for name in ("leave", "come", "go", "loop", "loop_speed", "loop_strength", "opacity", "source_start", "blend")} | {"enter": "none"}


@dataclass(frozen=True)
class Shown:
    """An overlay at one time."""

    id: str
    settings: OverlaySettings
    at: float  # seconds after it came
    left: float  # seconds until it goes
    comes: bool = True  # False: it is there from the first picture of the video
    leaves: bool = True
    place: tuple = ()  # in the stack
    seen: Seen | None = None  # by the camera


@dataclass(frozen=True)
class Laid:
    """An overlay in the size of the video, with its left top corner. `colors` are already times `there`."""

    colors: Planes
    there: Planes
    x: int
    y: int
    blend: str = "normal"
    place: tuple = ()


# Its size and place


def word_of(s: OverlaySettings) -> str:
    return s.shows.strip() if s.label or s.stand_in else ""


def ratio_of(s: OverlaySettings, item: MediaItem | None) -> float:
    """The width of the picture for a height of 1."""
    return item.width / item.height if item and not s.stand_in and item.width and item.height else 1.0


def measure(s: OverlaySettings, ratio: float) -> Measure:
    """Its longest side is `size`, with the edge and the word."""
    if s.look in frames.FRAMES:
        return frames.measure(s, ratio, bool(word_of(s)))
    edge = {"sticker": 0.035 * s.edge, "card": 0.0 if not s.stand_in else 0.09, "paper": 0.055, "full": 0.0}[s.look] * s.size
    word = {"sticker": 0.17, "card": 0.19, "paper": 0.2, "full": 0.0}[s.look] * s.size if word_of(s) else 0.0
    wide, high = min(1.0, ratio), min(1.0, 1 / ratio)
    share = min((s.size - 2 * edge) / wide, (s.size - 2 * edge - word) / high)
    w, h = share * wide, share * high
    broad, tall = w + 2 * edge, h + 2 * edge + word
    if word:  # a narrow picture still has room for its word
        broad = max(broad, 0.62 * s.size)
    top = -tall / 2
    below = QRectF(-broad / 2, tall / 2 - word - (edge * 0.4 if s.look != "sticker" else 0), broad, word) if word else None
    return Measure(broad, tall, QRectF(-w / 2, top + edge, w, h), below, edge)


def corners(s: OverlaySettings, ratio: float, shape: Format) -> list[tuple[float, float]]:
    """Of the overlay on the video, as shares of its width and height."""
    if s.look == "full":
        return [(0, 0), (1, 0), (1, 1), (0, 1)]
    m, unit, turn = measure(s, ratio), min(shape.width, shape.height), math.radians(s.turn)
    done = []
    for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1)):
        x, y = x * m.width / 2 * unit, y * m.height / 2 * unit
        done.append((s.x + (x * math.cos(turn) - y * math.sin(turn)) / shape.width, s.y + (x * math.sin(turn) + y * math.cos(turn)) / shape.height))
    return done


# What is on it. All pictures are blue, green, red and how much of it is there, with the colors already times that.


@lru_cache(maxsize=64)
def emoji(text: str, low: bool = False) -> np.ndarray:
    """A drawing of Windows in a square: in its middle, or `low`, close to the word below it. The frame of a picture when there is none."""
    if not text or EMOJI not in QFontDatabase.families():
        return _empty_frame()
    image = QImage(720, 720, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    font = QFont(EMOJI)
    font.setPixelSize(512)
    painter = QPainter(image)
    painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
    painter.setFont(font)
    painter.setPen(QColor(INK))
    painter.drawText(QRectF(0, 0, 720, 720), Qt.AlignmentFlag.AlignCenter, text)
    painter.end()
    drawn = pixels(image).copy()
    rows, columns = np.where(drawn[..., 3].any(axis=1))[0], np.where(drawn[..., 3].any(axis=0))[0]
    if not len(rows):
        return _empty_frame()
    drawn = drawn[rows[0] : rows[-1] + 1, columns[0] : columns[-1] + 1]
    high, wide = drawn.shape[:2]
    side = max(high, wide)
    square = np.zeros((side, side, 4), np.uint8)
    top = side - high if low else (side - high) // 2
    square[top : top + high, (side - wide) // 2 : (side - wide) // 2 + wide] = drawn
    return square


@lru_cache(maxsize=1)
def _empty_frame() -> np.ndarray:
    """A frame with a hill and the sun, as programs show a picture."""
    image = QImage(512, 512, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    frame, box = QPainterPath(), QRectF(22, 62, 468, 388)
    frame.addRoundedRect(box, 46, 46)
    painter.fillPath(frame, QColor("#BFE3F2"))
    painter.save()
    painter.setClipPath(frame)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor("#FFC93C"))
    painter.drawEllipse(QPointF(150, 182), 46, 46)
    for color, points in (("#4DA48C", ((0, 470), (190, 250), (380, 470))), ("#2F7D6B", ((180, 470), (350, 210), (560, 470)))):
        hill = QPainterPath(QPointF(*points[0]))
        for point in points[1:]:
            hill.lineTo(*point)
        painter.fillPath(hill, QColor(color))
    painter.restore()
    painter.setPen(QPen(QColor(INK), 22))
    painter.setBrush(Qt.BrushStyle.NoBrush)
    painter.drawPath(frame)
    painter.end()
    return pixels(image).copy()


def read_picture(path: Path, wide: int, high: int) -> np.ndarray | None:
    """Upright, in this size."""
    reader = picture_reader(path)
    size = reader.size()
    if size.isEmpty():
        return None
    upright = QSize(wide, high)
    turned = (size.width() > size.height()) != (wide > high) and size.width() != size.height()
    if size.width() > 2 * max(wide, high) and size.height() > 2 * min(wide, high):  # large photos: not all of it in memory
        reader.setScaledSize(QSize(high * 2, wide * 2) if turned else QSize(wide * 2, high * 2))
    image = reader.read()
    if image.isNull():
        log.warning("Can't show %s: %s", path, reader.errorString())
        return None
    image = image.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)
    now = pixels(image)
    shrinks = image.width() > upright.width()
    return cv2.resize(now, (wide, high), interpolation=cv2.INTER_AREA if shrinks else cv2.INTER_CUBIC)


def is_cut_out(picture: np.ndarray) -> bool:
    """Whether something around it is left out, like in a sticker or a logo."""
    return bool((picture[..., 3] < 128).mean() > 0.015)


def _as_image(picture: np.ndarray) -> QImage:
    """It uses the same memory, so `picture` must stay as long as this."""
    high, wide = picture.shape[:2]
    return QImage(picture.data, wide, high, picture.strides[0], QImage.Format.Format_ARGB32_Premultiplied)


# Painting


@dataclass(frozen=True)
class Art:
    """The overlay at rest, with its middle in the middle. For a clip the place of its pictures is still empty."""

    image: np.ndarray
    hole: np.ndarray | None = None  # where the pictures of a clip go: how much of them is seen
    to: np.ndarray | None = None  # from such a picture to its place
    above: np.ndarray | None = None  # what lies on top of them
    inside: tuple[int, int] = (0, 0)  # the size of those pictures


def _canvas(m: Measure, turn: float, unit: float) -> QImage:
    angle, room = math.radians(turn), 0.1 * unit
    wide = abs(m.width * math.cos(angle)) + abs(m.height * math.sin(angle))
    high = abs(m.width * math.sin(angle)) + abs(m.height * math.cos(angle))
    image = QImage(2 * math.ceil(wide * unit / 2 + room), 2 * math.ceil(high * unit / 2 + room), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    return image


def _painter(image: QImage, turn: float) -> QPainter:
    painter = QPainter(image)
    painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
    painter.translate(image.width() / 2, image.height() / 2)
    painter.rotate(turn)
    return painter


def _scaled(box: QRectF, unit: float) -> QRectF:
    return QRectF(box.x() * unit, box.y() * unit, box.width() * unit, box.height() * unit)


def _round(box: QRectF, radius: float) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(box, radius, radius)
    return path


def paint_art(s: OverlaySettings, picture: np.ndarray | None, ratio: float, unit: float) -> Art:
    """`picture` is None for a clip: its pictures come later."""
    m = measure(s, ratio)
    if s.look in frames.FRAMES:
        return _framed(s, picture, ratio, m, unit)
    cut_out = picture is not None and is_cut_out(picture)
    image = _canvas(m, s.turn, unit)
    box, word = _scaled(m.picture, unit), word_of(s)
    whole = QRectF(-m.width / 2 * unit, -m.height / 2 * unit, m.width * unit, m.height * unit)
    radius = 0.0
    painter = _painter(image, s.turn)
    try:
        if s.look == "paper" and not (cut_out and not s.stand_in):
            painter.resetTransform()
            sheet = paper.painted(paper.Look("paper", m.width, m.height, s.turn, light(s.color, 0.16) if s.stand_in else WHITE, "grid" if s.stand_in else "plain", "b" if s.seed % 2 else "tb", seed=s.seed), unit)
            painter.drawImage(QPointF((image.width() - sheet.width()) / 2, (image.height() - sheet.height()) / 2), sheet)
            painter.translate(image.width() / 2, image.height() / 2)
            painter.rotate(s.turn)
        elif s.look == "card":
            radius = min(0.075 * s.size, 0.05) * unit
            painter.fillPath(_round(whole, radius), QColor(light(s.color, 0.55) if s.stand_in else s.edge_color))
        elif not cut_out:
            radius = min(0.09 * s.size, 0.06) * unit
            white = box.adjusted(-m.edge * unit, -m.edge * unit, m.edge * unit, m.edge * unit)
            painter.fillPath(_round(white, radius + m.edge * unit), QColor(s.edge_color))
        shape = _round(box, radius) if s.look != "card" or word else _round(whole, radius)
        if picture is None:
            painter.fillPath(shape, QColor("#000000"))
        else:
            if cut_out and s.look != "card" and not (s.look == "paper" and s.stand_in) and m.edge:
                edge = _cut_edge(picture, m.edge * unit * (1 if s.look == "sticker" else 0.55), box.width(), s.edge_color)
                painter.drawImage(_around(box, edge.shape, picture.shape), _as_image(edge), QRectF(0, 0, edge.shape[1], edge.shape[0]))
            painter.save()
            if not cut_out:
                painter.setClipPath(shape)
            painter.drawImage(box, _as_image(picture), QRectF(0, 0, picture.shape[1], picture.shape[0]))
            painter.restore()
        if word:
            _write(painter, s, word, _scaled(m.word, unit), unit)
    finally:
        painter.end()
    if s.look != "paper" or cut_out and not s.stand_in:
        _shade(image, unit, s.shadow)
    above = None
    if s.look == "paper" and not (cut_out and not s.stand_in):
        above = _tape(s, m, image, unit)
    done = pixels(image).copy()
    if picture is not None:
        return Art(_put_on(done, above) if above is not None else done)
    return _with_hole(s, image, done, above, box, shape, (max(2, round(box.width())), max(2, round(box.height()))))


def _framed(s: OverlaySettings, picture: np.ndarray | None, ratio: float, m: Measure, unit: float) -> Art:
    """The looks of `frames.py`: something behind the picture, the picture in its shape, and something over it."""
    image, over = _canvas(m, s.turn, unit), _canvas(m, s.turn, unit)
    box, shape = _scaled(m.picture, unit), frames.shape_of(s, m, unit)
    cut_out = picture is not None and is_cut_out(picture)
    painter = _painter(image, s.turn)
    try:
        frames.behind(painter, s, m, unit, cut_out)
        if picture is None:
            painter.fillPath(shape, QColor("#000000"))
        else:
            high, wide = picture.shape[:2]
            by = (min if cut_out else max)(box.width() / wide, box.height() / high) * (0.86 if cut_out and (s.stand_in or s.look != "plain") else 1)
            to = QRectF(0, 0, wide * by, high * by)
            to.moveCenter(box.center())
            painter.save()
            if not cut_out:
                painter.setClipPath(shape)
            painter.drawImage(to, _as_image(picture), QRectF(0, 0, wide, high))
            painter.restore()
    finally:
        painter.end()
    painter = _painter(over, s.turn)
    try:
        frames.over(painter, s, m, unit, word_of(s), cut_out)
    finally:
        painter.end()
    above = pixels(over).copy()
    if picture is not None:
        pixels(image)[:] = _put_on(pixels(image).copy(), above)
    (frames.glow if s.look == "neon" else _shade)(image, unit, *((s.color,) if s.look == "neon" else (s.shadow,)))
    done = pixels(image).copy()
    return Art(done) if picture is not None else _with_hole(s, image, done, above, box, shape, frames.inside(m, ratio, unit))


def _with_hole(s: OverlaySettings, image: QImage, done: np.ndarray, above: np.ndarray | None, box: QRectF, shape: QPainterPath, inside: tuple[int, int]) -> Art:
    """For a clip. `inside` is the size of its pictures, which can be larger than their place."""
    hole = QImage(image.size(), QImage.Format.Format_ARGB32_Premultiplied)
    hole.fill(Qt.GlobalColor.transparent)
    painter = _painter(hole, s.turn)
    painter.fillPath(shape, QColor("#FFFFFF"))
    painter.end()
    wide, high = inside
    angle = math.radians(s.turn)
    to = np.array([[math.cos(angle), -math.sin(angle)], [math.sin(angle), math.cos(angle)]])
    middle = np.array([image.width() / 2, image.height() / 2]) + to @ np.array([box.center().x(), box.center().y()])
    matrix = np.column_stack([to, middle - to @ np.array([wide / 2, high / 2])])
    return Art(done, pixels(hole)[..., 3].copy(), matrix, above, (wide, high))


def _cut_edge(picture: np.ndarray, edge: float, wide: float, color: str) -> np.ndarray:
    """Like cut out with scissors: its shape, but larger, in one color."""
    by = max(1, round(edge * picture.shape[1] / max(1.0, wide)))
    there = cv2.copyMakeBorder(picture[..., 3], by + 1, by + 1, by + 1, by + 1, cv2.BORDER_CONSTANT)
    there = cv2.dilate(there, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * by + 1, 2 * by + 1)))
    there = cv2.GaussianBlur(there, (0, 0), max(0.6, by / 9))
    paint = QColor(color)
    return cv2.merge([cv2.convertScaleAbs(there, alpha=part / 255) for part in (paint.blue(), paint.green(), paint.red())] + [there])


def _around(box: QRectF, edge: tuple, picture: tuple) -> QRectF:
    """Where the picture with an edge lies, when the one without it is in `box`."""
    more = (edge[1] - picture[1]) / 2 * box.width() / picture[1]
    return box.adjusted(-more, -more, more, more)


def _write(painter: QPainter, s: OverlaySettings, word: str, box: QRectF, unit: float) -> None:
    if s.look == "sticker":  # on a label with a white edge
        high = box.height() * 0.86
        wide = min(box.width(), max(high * 1.6, paper.letters(word, LETTERS).boundingRect().width() / 100 * high * 0.62 + high * 0.9))
        tag = QRectF(-wide / 2, box.bottom() - high, wide, high)
        painter.fillPath(_round(tag, high * 0.34), QColor("#FFFFFF"))
        inside = tag.adjusted(high * 0.09, high * 0.09, -high * 0.09, -high * 0.09)
        painter.fillPath(_round(inside, high * 0.27), QColor(s.color))
        fitted_text(painter, word, LETTERS, inside.adjusted(high * 0.28, high * 0.17, -high * 0.28, -high * 0.17), INK)
    elif s.look == "card":
        fitted_text(painter, word, LETTERS, box.adjusted(box.width() * 0.08, box.height() * 0.22, -box.width() * 0.08, -box.height() * 0.24), INK)
    else:
        fitted_text(painter, word.upper(), "Impact", box.adjusted(box.width() * 0.07, box.height() * 0.1, -box.width() * 0.07, -box.height() * 0.1), INK)


def _tape(s: OverlaySettings, m: Measure, under: QImage, unit: float) -> np.ndarray:
    image = QImage(under.size(), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    lean = (-7, 5, -3, 8)[s.seed % 4]
    strip = paper.painted(paper.Look("tape", max(0.09, 0.34 * s.size), max(0.03, 0.105 * s.size), s.turn + lean, s.color, seed=s.seed), unit)
    painter = _painter(image, s.turn)
    top = painter.transform().map(QPointF(0, -m.height / 2 * unit))
    painter.resetTransform()
    painter.drawImage(QPointF(top.x() - strip.width() / 2, top.y() - strip.height() / 2), strip)
    painter.end()
    return pixels(image).copy()


def _shade(image: QImage, unit: float, much: float = 0.42) -> None:
    """A soft shadow on what is below it."""
    if not much:
        return
    now = pixels(image)
    high, wide = now.shape[:2]
    there = now[..., 3].copy()
    dark = cv2.GaussianBlur(there, (0, 0), max(0.5, 0.014 * unit)).astype(np.float32)
    dark = cv2.warpAffine(dark, np.float32([[1, 0, 0.004 * unit], [0, 1, 0.012 * unit]]), (wide, high)) * much
    now[..., 3] = np.round(there + dark * (1 - there / 255.0))


def _put_on(below: np.ndarray, top: np.ndarray) -> np.ndarray:
    return cv2.add(cv2.multiply(below, cv2.merge([cv2.bitwise_not(top[..., 3])] * 4), scale=1 / 255), top)


def _filled(art: Art, picture: np.ndarray) -> np.ndarray:
    """The overlay with this picture of the clip in it."""
    high, wide = art.image.shape[:2]
    moved = cv2.warpAffine(picture, art.to, (wide, high), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    hole = cv2.merge([art.hole] * 4)
    done = cv2.add(cv2.multiply(moved, hole, scale=1 / 255), cv2.multiply(art.image, cv2.bitwise_not(hole), scale=1 / 255))
    return _put_on(done, art.above) if art.above is not None else done


# Over the whole video


def _cover(ratio: float, wide: int, high: int) -> tuple[int, int]:
    """The size of a picture that leaves nothing of the video free."""
    by = max(wide / ratio, high)
    return max(wide, round(by * ratio)), max(high, round(by))


def _middle(picture: np.ndarray, wide: int, high: int, s: OverlaySettings) -> np.ndarray:
    left, top = round((picture.shape[1] - wide) * s.x), round((picture.shape[0] - high) * s.y)
    return np.ascontiguousarray(picture[top : top + high, left : left + wide])


def _keyed(s: OverlaySettings, picture: np.ndarray) -> np.ndarray:
    """Without its green wall."""
    return taken_out(picture, s.key_color, s.key_amount, s.key_soft) if s.key else picture


def _paint_full(s: OverlaySettings, picture: np.ndarray | None, wide: int, high: int) -> np.ndarray:
    """A stand-in, or a picture that is only partly there, lies on a color. Not one whose ground the user took out."""
    image = QImage(wide, high, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent if s.key and picture is not None else QColor(light(s.color, 0.55)))
    painter, unit = QPainter(image), min(wide, high)
    painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
    if s.stand_in:
        drawn, word = emoji(s.icon), word_of(s)
        side, tall = 0.46 * unit, 0.2 * unit  # the word is above the drawing: subtitles are below it
        top = 0.42 * high - (side + (tall if word else 0)) / 2
        if word:
            fitted_text(painter, word.upper(), "Impact", QRectF(0.08 * wide, top, 0.84 * wide, 0.17 * unit), INK)
            top += tall
        painter.drawImage(QRectF((wide - side) / 2, top, side, side), _as_image(drawn), QRectF(0, 0, drawn.shape[1], drawn.shape[0]))
    elif picture is not None:
        painter.drawImage(0, 0, _as_image(picture))
    if word_of(s) and not s.stand_in:
        painter.end()
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(wide / 2, 0)
        _write(painter, s.model_copy(update={"look": "sticker"}), word_of(s), QRectF(-0.4 * unit, high * 0.12, 0.8 * unit, 0.13 * unit), unit)
    painter.end()
    return pixels(image).copy()


# When it moves


class Overlays:
    """Gets them ready, one frame after another. For one thread."""

    def __init__(self, media: Callable[[str], MediaItem | None], files: dict[str, Path] | None = None):
        """`files` are copies that can be read more quickly, by media id."""
        self.media, self.files = media, files or {}
        self._art: OrderedDict[tuple, Art] = OrderedDict()
        self._laid: OrderedDict[tuple, tuple[Planes, Planes]] = OrderedDict()
        self._readers: OrderedDict[str, tuple[Path, Reader | None]] = OrderedDict()  # by the id of the overlay

    def ready(self, shown: Sequence[Shown], wide: int, high: int, planes: int, shape: Format) -> list[Laid]:
        """In this size of the video, for so many planes."""
        done = [(now, laid) for now in shown if (laid := self._one(now, wide, high, planes, shape))]
        return [replace(laid, blend=now.settings.blend, place=now.place) for now, laid in done]

    def _one(self, now: Shown, wide: int, high: int, planes: int, shape: Format) -> Laid | None:
        s, unit = now.settings, min(wide, high)
        item = self.media(s.media_id) if s.media_id else None
        if s.media_id and (item is None or not item.flat):
            s = s.model_copy(update={"media_id": ""})  # never nothing: the stand-in comes back
            item = None
        now_at = pose(settled(now.settings, now.at), now.at, now.left, now.comes, now.leaves, shape)
        if s.curves:  # it is painted once, and then moved, turned and resized
            place, paints = settled(s, now.at), s.model_copy(update={"curves": tuple(c for c in s.curves if c.name in ("shadow", "edge"))})
            large = min(2.0, most_of(s, "size"))
            now_at = replace(now_at, size=now_at.size * place.size / large, turn=now_at.turn + place.turn - s.turn, fine=now_at.fine or any(c.name in ("x", "y", "size", "turn") for c in s.curves))
            s = settled(paints, now.at).model_copy(update={"size": large, "x": place.x, "y": place.y})
        if min(now_at.size, now_at.wide, now_at.high) < 0.02 or now_at.there <= 0 or now_at.shown <= 0:
            return None
        look = s.model_copy(update=STILL if s.look == "full" else STILL | {"x": 0.5, "y": 0.5})
        key = (look, item and (item.path, item.modified), unit, *((wide, high) if s.look == "full" else ()))
        moves = item is not None and item.kind == "video"
        middle_x, middle_y = ((0.5, 0.5) if s.look == "full" else (s.x, s.y))
        x, y = (middle_x + now_at.x) * wide, (middle_y + now_at.y) * high
        image = lambda: self._with(s, item, key, self._picture(now, item, *self._inside(s, item, key, wide, high, unit), shape.fps), wide, high, unit) if moves else self._still(s, item, key, wide, high, unit)  # noqa: E731
        if now.seen is not None:
            made, to = _posed(image(), now_at, x, y, unit)
            there = carried(made, to, now.seen, wide, high, s.look == "full" and not now_at.bent and now_at.size == 1)
            return Laid(*_layer(there[0], planes, 1, now_at.there), *there[1:]) if there else None
        if now_at.bent:
            bent, left, top = _bent(image(), now_at, x, y, unit)
            return Laid(*_layer(bent, planes, 1, now_at.there), left, top)
        whole = (key, planes, now_at.size, now_at.there)
        if moves:
            layer = _layer(image(), planes, now_at.size, now_at.there)
        elif (layer := _known(self._laid, whole)) is None:
            layer = _keep(self._laid, whole, _layer(image(), planes, now_at.size, now_at.there), MOST_LAID)
        colors, much = layer
        tall, broad = colors[0].shape[:2]
        x, y = x - broad / 2, y - tall / 2
        return Laid(colors, much, *((2 * round(x / 2), 2 * round(y / 2)) if planes > 1 else (round(x), round(y))))

    def films(self, wanted: Sequence[Film], wide: int, high: int, fps: float) -> dict[str, np.ndarray]:
        """The pictures and clips in the boxes of Fusion effects: as large as the video, and empty beside them. The file of
        an effect itself keeps its own shape, and can also be a 3D model."""
        done = {}
        for film in wanted:
            item = self.media(film.media_id)
            if item is not None and item.kind == "model" and film.fit == "own":
                key = ("model", item.path, item.modified)
                if (found := _known(self._art, key)) is None:
                    found = _keep(self._art, key, load(item) or NOTHING, MOST_ART)
                if found is not NOTHING:
                    done[film.key] = found
                continue
            if item is None or not item.flat:
                continue
            ratio = item.width / max(1, item.height)
            cover = _cover(ratio, wide, high)
            own = (min(wide, high), max(1, round(min(wide, high) / ratio))) if ratio > 1 else (max(1, round(min(wide, high) * ratio)), min(wide, high))
            size = own if film.fit == "own" else cover if film.fit == "cover" else (wide, max(1, round(wide / ratio))) if ratio > wide / high else (max(1, round(high * ratio)), high)
            if item.kind == "video":
                left = max(0.05, item.duration - film.start)
                at = film.start + (film.at % left if film.loop else min(film.at, left))
                picture = self._read(film.key, item, at, *size, fps)
            else:
                key = ("film", item.path, item.modified, size)
                if (kept := _known(self._art, key)) is None:
                    found = _straight(read_picture(item.path, *size))
                    kept = _keep(self._art, key, Art(found), MOST_ART) if found is not None else None
                picture = kept.image if kept else None
            if picture is not None:
                done[film.key] = picture if film.fit == "own" else _in_the_middle(picture, wide, high)
        return done

    # What stands still

    def _still(self, s: OverlaySettings, item: MediaItem | None, key: tuple, wide: int, high: int, unit: int) -> np.ndarray:
        if (art := _known(self._art, key)) is None:
            ratio = ratio_of(s, item)
            if s.look == "full":
                picture = read_picture(item.path, *_cover(ratio, wide, high)) if item else None
                if item and picture is None:
                    s = s.model_copy(update={"media_id": ""})
                if picture is not None and s.mirror:
                    picture = np.ascontiguousarray(picture[:, ::-1])
                picture = _middle(_keyed(s, picture), wide, high, s) if picture is not None else None
                art = Art(_paint_full(s, picture, wide, high))
            else:
                m = measure(s, ratio)
                picture = read_picture(item.path, *frames.inside(m, ratio, unit)) if item else None
                if picture is None:
                    s, ratio = s.model_copy(update={"media_id": ""}), 1.0
                    box = measure(s, ratio).picture
                    side = max(2, round(min(box.width(), box.height()) * unit))
                    picture = cv2.resize(emoji(s.icon, s.look == "sticker"), (side, side), interpolation=cv2.INTER_AREA)
                else:
                    picture = _keyed(s, np.ascontiguousarray(picture[:, ::-1]) if s.mirror else picture)
                art = paint_art(s, picture, ratio, unit)
            _keep(self._art, key, art, MOST_ART)
        return art.image

    # A clip

    def _inside(self, s: OverlaySettings, item: MediaItem, key: tuple, wide: int, high: int, unit: int) -> tuple[int, int]:
        """The size its pictures need."""
        if s.look == "full":
            return _cover(ratio_of(s, item), wide, high)
        if (art := _known(self._art, key)) is None:
            art = _keep(self._art, key, paint_art(s, None, ratio_of(s, item), unit), MOST_ART)
        return art.inside

    def _with(self, s: OverlaySettings, item: MediaItem, key: tuple, picture: np.ndarray | None, wide: int, high: int, unit: int) -> np.ndarray:
        if picture is None:  # it can't be read
            alone = s.model_copy(update={"media_id": ""})
            return self._still(alone, None, (alone, *key[1:], "alone"), wide, high, unit)
        if s.mirror:
            picture = np.ascontiguousarray(picture[:, ::-1])
        picture = _keyed(s, picture)
        if s.look == "full":
            picture = _middle(picture, wide, high, s)
            return _paint_full(s, picture, wide, high) if word_of(s) else picture
        return _filled(_known(self._art, key) or paint_art(s, None, ratio_of(s, item), unit), picture)

    def _picture(self, now: Shown, item: MediaItem, wide: int, high: int, fps: float) -> np.ndarray | None:
        return self._read(now.id, item, now.settings.source_start + now.at, wide, high, fps)

    def _read(self, key: str, item: MediaItem, moment: float, wide: int, high: int, fps: float) -> np.ndarray | None:
        """The same rule as for the clips of the video: the last picture that starts before half a frame later."""
        path = self.files.get(item.id, item.path)
        if key not in self._readers or self._readers[key][0] != path:
            self._close(key)
            try:
                self._readers[key] = path, Reader(path)
            except (av.error.FFmpegError, OSError, StopIteration) as e:
                log.warning("Can't show %s: %s", path, e)
                self._readers[key] = path, None
        self._readers.move_to_end(key)
        while len(self._readers) > MOST_FILES:
            self._close(next(iter(self._readers)))
        reader = self._readers[key][1]
        if reader is None:
            return None
        try:
            frame = reader.before(moment + 0.5 / fps - TIE)
        except (av.error.FFmpegError, OSError) as e:
            log.warning("Can't read %s: %s", path, e)
            self._readers[key] = path, None
            return None
        if frame is None:
            return None
        copy = item.id in self.files
        turn = 0 if copy else item.rotation
        size = (high, wide) if turn in (90, 270) else (wide, high)
        small = frame.reformat(*size, "bgra", src_colorspace=MATRIX["bt709" if copy else item.colors], dst_colorspace="DEFAULT", interpolation="AREA" if frame.width > size[0] else "BICUBIC")
        plane = small.planes[0]
        picture = np.frombuffer(memoryview(plane), np.uint8).reshape(size[1], plane.line_size // 4, 4)[:, : size[0]]
        picture = np.ascontiguousarray(np.rot90(picture, -(turn // 90)) if turn else picture).copy()
        picture[..., 3] = 255
        return picture

    def _close(self, layer_id: str) -> None:
        _, reader = self._readers.pop(layer_id, (None, None))
        if reader:
            reader.close()

    def close(self) -> None:
        """Lets go of the files."""
        for layer_id in list(self._readers):
            self._close(layer_id)


def _straight(picture: np.ndarray | None) -> np.ndarray | None:
    """With colors that don't get darker where less of it is there."""
    if picture is None or int(picture[..., 3].min()) == 255:
        return picture
    much = picture[..., 3]
    return cv2.merge([*cv2.split(cv2.divide(picture[..., :3], cv2.merge([much] * 3), scale=255)), much])


def _in_the_middle(picture: np.ndarray, wide: int, high: int) -> np.ndarray:
    """Cut off, or with nothing beside it."""
    tall, broad = picture.shape[:2]
    if (broad, tall) == (wide, high):
        return picture
    left, top = (broad - wide) // 2, (tall - high) // 2
    part = picture[max(0, top) : max(0, top) + high, max(0, left) : max(0, left) + wide]
    if part.shape[:2] == (high, wide):
        return part
    out = np.zeros((high, wide, 4), np.uint8)
    out[max(0, -top) : max(0, -top) + part.shape[0], max(0, -left) : max(0, -left) + part.shape[1]] = part
    return out


def _known(kept: OrderedDict, key: tuple):
    if key in kept:
        kept.move_to_end(key)
    return kept.get(key)


def _keep(kept: OrderedDict, key: tuple, new, most: int):
    kept[key] = new
    while len(kept) > most:
        kept.popitem(last=False)
    return new


def _posed(image: np.ndarray, now: Pose, x: float, y: float, unit: int) -> tuple[np.ndarray, np.ndarray]:
    """Wiped and blurred, and the matrix that turns, squeezes and moves it, with its middle at this place."""
    image = _wiped(image, now, unit)
    high, wide = image.shape[:2]
    across, down, turn = now.size * now.wide, now.size * now.high, math.radians(now.turn)
    to = np.array([[math.cos(turn) * across, -math.sin(turn) * down, x], [math.sin(turn) * across, math.cos(turn) * down, y], [0, 0, 1.0]])
    return image, to @ np.array([[1, 0, -wide / 2], [0, 1, -high / 2], [0, 0, 1.0]])


def _wiped(image: np.ndarray, now: Pose, unit: int) -> np.ndarray:
    high, wide = image.shape[:2]
    if now.shown < 1:
        image, edge = image.copy(), round(wide * now.shown)
        image[:, edge:] = 0
    if now.blur > 0:
        soft = now.blur * 0.05 * unit
        by = min(1.0, 3 / max(1.0, soft))
        small = cv2.resize(image, (max(2, round(wide * by)), max(2, round(high * by))), interpolation=cv2.INTER_AREA)
        image = cv2.resize(cv2.GaussianBlur(small, (0, 0), max(0.3, soft * by)), (wide, high), interpolation=cv2.INTER_LINEAR)
    return image


def _bent(image: np.ndarray, now: Pose, x: float, y: float, unit: int) -> tuple[np.ndarray, int, int]:
    """Turned, squeezed, wiped or blurred, with its middle at this place: a new picture and its left top corner."""
    image = _wiped(image, now, unit)
    high, wide = image.shape[:2]
    across, down, turn = now.size * now.wide, now.size * now.high, math.radians(now.turn)
    if min(across, down) < 0.5:  # first smaller, or it gets rough
        image = cv2.resize(image, (max(2, round(wide * min(1.0, across * 1.5))), max(2, round(high * min(1.0, down * 1.5)))), interpolation=cv2.INTER_AREA)
        across, down = across * wide / image.shape[1], down * high / image.shape[0]
        high, wide = image.shape[:2]
    to = np.array([[math.cos(turn) * across, -math.sin(turn) * down], [math.sin(turn) * across, math.cos(turn) * down]])
    room = np.abs(to) @ np.array([wide, high]) / 2 + 2
    left, top = (2 * math.floor((at - half) / 2) for at, half in zip((x, y), room))
    size = tuple(2 * math.ceil((at + half - low) / 2) for at, half, low in zip((x, y), room, (left, top)))
    matrix = np.column_stack([to, np.array([x - left, y - top]) - to @ np.array([wide / 2, high / 2])])
    matrix[:, 2] += to @ np.array([0.5, 0.5]) - 0.5  # the middle of a pixel stays the middle
    return cv2.warpAffine(image, matrix, size, flags=cv2.INTER_LINEAR), left, top


def _layer(image: np.ndarray, planes: int, size: float, there: float) -> tuple[Planes, Planes]:
    if size != 1:
        high, wide = (max(2, 2 * round(n * size / 2)) for n in image.shape[:2])
        image = cv2.resize(image, (wide, high), interpolation=cv2.INTER_AREA if size < 1 else cv2.INTER_LINEAR)
    colors, much = as_planes(image, planes)
    if there < 1:
        colors, much = ([cv2.convertScaleAbs(p, alpha=there) for p in part] for part in (colors, much))
    return colors, much


def lay(planes: Planes, laid: Sequence[Laid]) -> Planes:
    """The first one is the lowest. `planes` stay as they are."""
    for one in laid:
        if one.blend != "normal":
            planes = _blended(planes, one)
            continue
        done, whole = [], planes[0].shape[1]
        for plane, color, there in zip(planes, one.colors, one.there):
            x, y = (at * plane.shape[1] // whole for at in (one.x, one.y))
            left, top = max(0, x), max(0, y)
            right, bottom = min(plane.shape[1], x + color.shape[1]), min(plane.shape[0], y + color.shape[0])
            new = plane.copy()
            if right > left and bottom > top:
                part = slice(top - y, bottom - y), slice(left - x, right - x)
                room = new[top:bottom, left:right]
                new[top:bottom, left:right] = cv2.add(cv2.multiply(room, cv2.bitwise_not(there[part]), scale=1 / 255), color[part])
            done.append(new)
        planes = done
    return planes


def _blended(planes: Planes, one: Laid) -> Planes:
    """In blue, green and red, where the colors of both come together."""
    p = as_picture(planes)
    x, y = one.x, one.y
    left, top = max(0, x), max(0, y)
    right, bottom = min(p.shape[1], x + one.there[0].shape[1]), min(p.shape[0], y + one.there[0].shape[0])
    if right <= left or bottom <= top:
        return planes
    part = slice(top - y, bottom - y), slice(left - x, right - x)
    there = one.there[0][part] if one.there[0].ndim == 2 else one.there[0][part][..., 3]
    if len(planes) == 1:
        colors = one.colors[0][part][..., :3]
    else:  # those of the export are times how much of it is there, also the lift of black
        size = one.colors[0].shape[1::-1]
        whole = cv2.merge([one.colors[0], *(cv2.resize(c, size, interpolation=cv2.INTER_LINEAR) for c in one.colors[1:])])[part]
        black = cv2.merge([cv2.bitwise_not(there)] * 3)
        colors = as_colors(cv2.add(whole, cv2.multiply(black, np.array([16, 128, 128, 0], np.float64), scale=1 / 255)))
    much = cv2.merge([there] * 3)
    room = p[top:bottom, left:right]
    solid = cv2.divide(colors, much, scale=255)  # as if all of it was there
    p = p.copy()
    p[top:bottom, left:right] = together(room, solid, one.blend, 1.0, there)
    return as_before(p, len(planes))
