"""Puts a graphic over a frame, for the preview (one plane) and for the export (yuv420p, three planes).

What lies still is painted once and kept, so only the frames in which something moves take time.
"""

import math
import threading
from collections import OrderedDict
from dataclasses import dataclass

import cv2
import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPolygonF, QTransform

from ..plan.schema import Format, GraphicSettings
from .layout import BORDER, COVERED, FRAME, POP, SHRINK, SLIDE, TILT, Piece, pieces_of
from .paper import WHITE, painted, pixels

Planes = list[np.ndarray]
FLASH = 0.2  # seconds of white when a page appears
AWAY = 0.28  # seconds in which the pieces leave

# From blue, green, red and how much of it (all from 0 to 255, colors already times that) to the values of the export
_TO_YUV = np.float32([
    [0.0722 * 219 / 255, 0.7152 * 219 / 255, 0.2126 * 219 / 255, 16 / 255],
    [0.5 * 224 / 255, -0.7152 / 1.8556 * 224 / 255, -0.2126 / 1.8556 * 224 / 255, 128 / 255],
    [-0.0722 / 1.5748 * 224 / 255, -0.7152 / 1.5748 * 224 / 255, 0.5 * 224 / 255, 128 / 255],
])  # fmt: skip


@dataclass(frozen=True)
class Moment:
    """A graphic at one time."""

    settings: GraphicSettings
    at: float  # seconds after it started
    left: float  # seconds until it ends
    comes: bool = True  # False: another graphic was there until now, or the video starts with it
    leaves: bool = True  # False: another one follows at once, or the video ends

    @property
    def needs_person(self) -> bool:
        return self.settings.kind == "behind"


@dataclass(frozen=True)
class _Layer:
    """Pieces that are painted on nothing. `colors` are planes like those of the video, already times `there`."""

    colors: Planes
    there: Planes  # how much of the layer is there, in the size (and with the channels) of every plane
    empty: bool


class Stage:
    """Can be used from several threads."""

    MOST = 6

    def __init__(self):
        self._layers: OrderedDict[tuple, _Layer] = OrderedDict()
        self._still: OrderedDict[tuple, QImage] = OrderedDict()  # the lowest pieces, those that lie still already
        self._lock = threading.Lock()

    def show(self, planes: Planes, now: Moment, shape: Format, person: np.ndarray | None = None) -> Planes:
        """`person` is the mask of the one who stays in front of the paper."""
        high, wide = planes[0].shape[:2]
        pieces, kind = pieces_of(now.settings, shape.width, shape.height), now.settings.kind
        back, front = (self._layer([p for p in pieces if p.front == side], now, planes, shape, side) for side in (False, True))
        if kind == "list":
            out = _over(planes, back)
        elif kind == "frame":
            out = _over(planes, back)
            share = _shrunk(now)
            out = _laid(out, planes, share)
        else:
            out = _behind(planes, back, person, _lowered(now) * high)
        out = _over(out, front)
        if (light := _flash(now)) > 0:
            out = [cv2.addWeighted(p, 1 - light, p, 0, c * light) for p, c in zip(out, (255,) if len(out) == 1 else (235, 128, 128))]
        return out

    def _layer(self, pieces: list[Piece], now: Moment, planes: Planes, shape: Format, front: bool) -> _Layer:
        high, wide = planes[0].shape[:2]
        placed = [(piece, state) for piece in pieces if (state := _state(piece, now, shape))]
        outline = _outline(now, wide, high) if now.settings.kind == "frame" and not front else None
        key = (len(planes), wide, high, front, now.settings, tuple(state for _, state in placed), None if outline is None else tuple(outline.reshape(-1).round(2)))
        if (known := self._known(self._layers, key)) is None:
            count = next((n for n, (_, state) in enumerate(placed) if state != REST), len(placed))
            below = key[:5], count, tuple(piece.at for piece, _ in placed[:count])
            if (still := self._known(self._still, below)) is None:
                still = self._keep(self._still, below, _painted(_empty(wide, high), placed[:count], None))
            image = _painted(still.copy(), placed[count:], outline)
            known = self._keep(self._layers, key, _Layer(*as_planes(pixels(image).copy(), len(planes)), not placed and outline is None))
        return known

    def _known(self, kept: OrderedDict, key: tuple):
        with self._lock:
            if key in kept:
                kept.move_to_end(key)
            return kept.get(key)

    def _keep(self, kept: OrderedDict, key: tuple, new):
        with self._lock:
            kept[key] = new
            while len(kept) > self.MOST:
                kept.popitem(last=False)
        return new


# When things move


def out_fast(share: float) -> float:
    """Fast at first, then it settles."""
    share = min(1.0, max(0.0, share))
    return 1 - (1 - share) ** 3


def pop_in(share: float) -> float:
    """A little too large, and then right."""
    share = min(1.0, max(0.0, share)) - 1
    return 1 + 2.4 * share**3 + 1.4 * share**2


def _going(now: Moment) -> float:
    """From 0 to 1 while the pieces leave."""
    return max(0.0, 1 - now.left / AWAY) if now.leaves and now.settings.kind != "list" else 0.0


REST = 0.0, 0.0, 1.0, 1.0


def _state(piece: Piece, now: Moment, shape: Format) -> tuple[float, float, float, float] | None:
    """How far it is from its place (in units), its size, and how much of it can be seen from the left. None before it comes."""
    long = {"pop": POP, "wipe": SLIDE, "still": 1}.get(piece.how, SLIDE)
    share = 1.0 if piece.how == "still" else (now.at - piece.at) / long
    if share <= 0:
        return None
    gone = _going(now)
    if share >= 1 and gone == 0 or piece.how == "still":
        return REST
    if piece.how == "pop":
        size = pop_in(share) * (1 - gone**2)
        return (0.0, 0.0, round(size, 4), 1.0) if size > 0.02 else None
    if piece.how == "wipe":
        return 0.0, 0.0, 1.0, round(out_fast(share) * (1 - gone), 4)
    far = max(1 - out_fast(share), gone**2)
    unit = min(shape.width, shape.height)
    wide, high = shape.width / unit, shape.height / unit
    room = 0.12 + (piece.look.width + piece.look.height * 0.1) / 2, 0.12 + (piece.look.height + piece.look.width * 0.1) / 2
    x, y = {"left": (-piece.x - room[0], 0), "right": (wide - piece.x + room[0], 0), "top": (0, -piece.y - room[1]), "bottom": (0, high - piece.y + room[1])}.get(piece.how, (0, 0))
    return round(x * far, 5), round(y * far, 5), 1.0, 1.0


def _lowered(now: Moment) -> float:
    """How far the person is down, as a share of the height. Only while paper covers what was above."""
    if not now.settings.lower:
        return 0.0
    share = min((now.at - COVERED) / 0.45, (now.left - AWAY) / 0.3 if now.leaves else 1)
    return now.settings.lower * _smooth(share)


def _shrunk(now: Moment) -> float:
    share = out_fast(now.at / SHRINK) if now.comes else 1.0
    return min(share, _smooth(now.left / 0.3)) if now.leaves else share


def _flash(now: Moment) -> float:
    if now.settings.kind != "list":
        return 0.0
    light = max(0.0, 1 - now.at / FLASH) ** 1.5
    return max(light, max(0.0, 1 - now.left / 0.08) * 0.9 if now.leaves else 0)


def _smooth(share: float) -> float:
    share = min(1.0, max(0.0, share))
    return share * share * (3 - 2 * share)


# The picture that lies on the page


def _picture_matrix(share: float, wide: int, high: int) -> np.ndarray:
    """From the whole frame to where the picture lies. All of its width is seen, and what is too much of its height is cut off below."""
    left, top, right, _ = FRAME
    size = 1 + (right - left - 1) * share
    turn = math.radians(TILT * share)
    x, y = (left + right) / 2 * wide, (FRAME[1] + FRAME[3]) / 2 * high
    middle = np.array([wide / 2 + (x - wide / 2) * share, high / 2 + (y - high / 2) * share])
    # The point of the picture that lies there: the middle of the part that is seen.
    seen = np.array([wide / 2, high / 2 + ((FRAME[3] - FRAME[1]) / (right - left) * high / 2 - high / 2) * share])
    to = np.array([[math.cos(turn), -math.sin(turn)], [math.sin(turn), math.cos(turn)]]) * size
    return np.column_stack([to, middle - to @ seen])


def _corners(share: float, wide: int, high: int, more: float = 0) -> np.ndarray:
    """Of the picture on the page."""
    left, top, right, bottom = FRAME
    part = 1 + ((bottom - top) / (right - left) - 1) * share  # of its height that is seen
    size = 1 + (right - left - 1) * share
    m = more / size
    points = np.array([[-m, -m], [wide + m, -m], [wide + m, high * part + m], [-m, high * part + m]])
    to = _picture_matrix(share, wide, high)
    return points @ to[:, :2].T + to[:, 2]


def _outline(now: Moment, wide: int, high: int) -> np.ndarray:
    share = _shrunk(now)
    return _corners(share, wide, high, BORDER * min(wide, high) * share)


def _laid(page: Planes, picture: Planes, share: float) -> Planes:
    if share <= 0:
        return picture
    high, wide = page[0].shape[:2]
    to = _picture_matrix(share, wide, high)
    mask = np.zeros((high, wide), np.uint8)
    cv2.fillConvexPoly(mask, np.round(_corners(share, wide, high) * 16).astype(np.int32), 255, cv2.LINE_AA, 4)
    out = []
    for plane, below in zip(picture, page):
        part = plane.shape[1] / wide
        here = to.copy()
        here[:, 2] = to[:, 2] * part + (to[:, :2] @ [0.5, 0.5]) - 0.5
        moved = cv2.warpAffine(np.ascontiguousarray(plane), here, (plane.shape[1], plane.shape[0]), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        out.append(_mixed(moved, below, _sized(mask, plane)))
    return out


# Painting


def _empty(wide: int, high: int) -> QImage:
    image = QImage(wide, high, QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    return image


def _painted(image: QImage, placed: list[tuple[Piece, tuple]], outline: np.ndarray | None) -> QImage:
    """These pieces, over what is there already."""
    unit = min(image.width(), image.height())
    painter = QPainter(image)
    try:
        for piece, (x, y, size, seen) in placed:
            _paint(painter, piece, (piece.x + x) * unit, (piece.y + y) * unit, size, seen, unit)
        if outline is not None:
            _paint_border(painter, outline, unit)
    finally:
        painter.end()
    return image


def as_planes(layer: np.ndarray, planes: int) -> tuple[Planes, Planes]:
    """A painted picture like the planes of the video, and how much of it is there in each of them."""
    there = np.ascontiguousarray(layer[..., 3])
    high, wide = there.shape
    if planes == 1:
        return [layer], [cv2.merge([there] * 4)]
    y, u, v = cv2.split(cv2.transform(layer, _TO_YUV))
    half = (wide // 2, high // 2)
    small = cv2.resize(there, half, interpolation=cv2.INTER_AREA)
    return [y, *(cv2.resize(c, half, interpolation=cv2.INTER_AREA) for c in (u, v))], [there, small, small]


def _paint(painter: QPainter, piece: Piece, x: float, y: float, size: float, seen: float, unit: float) -> None:
    image = painted(piece.look, unit)
    painter.save()
    if size == 1:
        x, y = round(x), round(y)  # no blur, and quicker
    else:
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.setTransform(QTransform().translate(x, y).scale(size, size).translate(-x, -y))
    corner = QPointF(x - image.width() / 2, y - image.height() / 2)
    if seen < 1:
        part = QRectF(0, 0, image.width() * seen, image.height())
        painter.drawImage(corner, image, part)
    else:
        painter.drawImage(corner, image)
    painter.restore()


def _paint_border(painter: QPainter, corners: np.ndarray, unit: float) -> None:
    """The white edge of the picture on the page, with a soft shadow."""
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    middle = corners.mean(axis=0)
    for n in range(9, 0, -1):
        dark = QColor(0, 0, 0, 11)
        grown = middle + (corners - middle) * (1 + 0.0045 * n) + np.array([0.006, 0.012]) * unit
        painter.setBrush(dark)
        painter.drawPolygon(QPolygonF([QPointF(*p) for p in grown]))
    painter.setBrush(QColor(WHITE))
    painter.drawPolygon(QPolygonF([QPointF(*p) for p in corners]))


# Bringing it together


def _sized(mask: np.ndarray, plane: np.ndarray) -> np.ndarray:
    """In the size of this plane, and with as many channels."""
    high, wide = plane.shape[:2]
    if mask.shape != (high, wide):
        mask = cv2.resize(mask, (wide, high), interpolation=cv2.INTER_AREA if mask.shape[1] > wide else cv2.INTER_LINEAR)
    return cv2.merge([mask] * 4) if plane.ndim == 3 else mask


def _times(a: np.ndarray, share: np.ndarray) -> np.ndarray:
    return cv2.multiply(a, share, scale=1 / 255)


def _without(share: np.ndarray) -> np.ndarray:
    return cv2.bitwise_not(share)


def _mixed(top: np.ndarray, below: np.ndarray, mask: np.ndarray) -> np.ndarray:
    return cv2.add(_times(top, mask), _times(below, _without(mask)))


def _over(planes: Planes, layer: _Layer) -> Planes:
    if layer.empty:
        return planes
    return [cv2.add(_times(p, _without(a)), c) for p, c, a in zip(planes, layer.colors, layer.there)]


def _behind(planes: Planes, layer: _Layer, person: np.ndarray | None, down: float) -> Planes:
    """The paper lies between the person and the room, and gets their shadow."""
    if layer.empty:
        return planes
    if person is None:
        return _over(planes, layer)
    small = person
    if down:
        by = round(down / planes[0].shape[0] * len(person))
        small = np.zeros_like(person)
        small[by:] = person[: len(person) - by]
        down = by / len(person) * planes[0].shape[0]
    shade = _shadow_of(small)
    out = []
    for number, (plane, color, there) in enumerate(zip(planes, layer.colors, layer.there)):
        if down:
            plane = _moved(plane, down * plane.shape[0] / planes[0].shape[0])
        free, dark = _without(_sized(small, plane)), _sized(shade, plane)
        shown = _times(there, free)  # how much of the paper is seen here
        paper = _times(_times(color, _without(dark)), free)
        if len(planes) == 3:  # black isn't 0 there
            paper = cv2.add(paper, cv2.multiply(shown, dark, scale=(16 if number == 0 else 128) / 255 / 255))
        out.append(cv2.add(_times(plane, _without(shown)), paper))
    return out


def _shadow_of(person: np.ndarray) -> np.ndarray:
    """Soft, and a little to the right and lower. In a quarter of the size: nobody sees that."""
    high, wide = person.shape
    small = cv2.resize(person, (wide // 4, high // 4), interpolation=cv2.INTER_AREA)
    unit = min(small.shape)
    soft = cv2.GaussianBlur(small, (0, 0), 0.03 * unit)
    soft = cv2.warpAffine(soft, np.float32([[1, 0, 0.014 * unit], [0, 1, 0.016 * unit]]), small.shape[::-1])
    return cv2.resize(cv2.convertScaleAbs(soft, alpha=0.5), (wide, high), interpolation=cv2.INTER_LINEAR)


def _moved(plane: np.ndarray, down: float) -> np.ndarray:
    by, new = round(down), plane.copy()
    if by > 0:
        new[by:] = plane[: len(plane) - by]
    return new
