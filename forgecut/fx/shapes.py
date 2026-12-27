"""Shapes: rectangles, circles, arrows, stars and what the user draws with the pen.

Every shape is a row of `Knot`s, points with handles like those of a drawing program, in a box that goes from -1 to 1.
From them come many short lines in pixels (`Outline`), so every shape can be drawn bit by bit, get dashes, and turn into
any other one. Its place is counted from the middle of the picture, and its sizes are shares of the short side.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass, replace
from functools import lru_cache
from typing import NamedTuple

import cv2
import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QLinearGradient, QPainterPath, QPen, QPolygonF, QRadialGradient

from ..plan.schema import EffectSettings, PathPoint
from .cards import _inside
from .kinds import defaults, effect
from .letters import sheet, stand_in
from .moves import back, both, clamp, out
from .tools import between, dice, laid, screen, soft, unit

ROUND = 0.5523  # how long the handles of a quarter of a circle are
FLAT = 14  # short lines in one bend, at least
OPEN = ("line", "wave", "arc", "check")  # these are lines and have no inside
SHAPES = {
    "rect": "Rectangle", "circle": "Circle", "triangle": "Triangle", "polygon": "Polygon", "star": "Star", "heart": "Heart", "bubble": "Speech bubble", "arrow": "Arrow",
    "line": "Line", "wave": "Wavy line", "arc": "Part of a circle", "check": "Check mark", "plus": "Plus", "bolt": "Lightning", "drop": "Drop", "cloud": "Cloud", "own": "My own drawing",
}  # fmt: skip
CLOSED = tuple(k for k in SHAPES if k not in OPEN)
CORNERS = ("rect", "triangle", "polygon", "star", "bubble", "arrow", "plus", "bolt", "check", "own")  # what can get round corners
FILLS = {"color": "One color", "two": "Two colors, top to bottom", "side": "Two colors, side by side", "slant": "Two colors, corner to corner", "round": "Two colors, from the middle",
         "file": "Your picture or clip", "none": "Nothing"}  # fmt: skip
TWO = ("two", "side", "slant", "round")
LINES = {"": "Solid", "dash": "Dashed", "dots": "Dotted", "long": "Long and short", "hand": "Drawn by hand"}
DASHES = {"dash": (2.6, 1.8), "dots": (0.02, 1.9), "long": (4.5, 1.6, 1.2, 1.6)}  # in widths of the line
TIPS = {"": "Round", "flat": "Flat", "arrow": "Arrow at the end", "both": "Arrows at both ends", "dot": "Dot at the end", "dots": "Dots at both ends"}
WAYS = {"grow": "Pops up", "fade": "Fades in", "draw": "Draws itself", "wipe": "Opens from the left", "turn": "Turns in", "left": "Comes from the left", "right": "Comes from the right",
        "up": "Comes from above", "down": "Comes from below", "none": "Is there at once"}  # fmt: skip
SIDES = {"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}


class Knot(NamedTuple):
    x: float
    y: float
    in_x: float = 0.0
    in_y: float = 0.0
    out_x: float = 0.0
    out_y: float = 0.0
    soft: float = 1.0  # how much of the round corners it gets


@dataclass(frozen=True)
class Outline:
    points: np.ndarray  # x and y in pixels, from the middle of the shape. The first point is not repeated at the end
    closed: bool
    solid: float = 1.0  # how much of its inside is there: a line has none

    @property
    def way(self) -> np.ndarray:
        """All points, and for a closed one the first again."""
        return np.concatenate([self.points, self.points[:1]]) if self.closed else self.points


# The shapes


def _circle(begin: float = 0.0, turn: float = 360.0) -> list[Knot]:
    """A part of a circle that starts above, in degrees."""
    parts = max(1, math.ceil(turn / 90 - 1e-6))
    step = math.radians(turn / parts)
    far, done = 4 / 3 * math.tan(step / 4), []
    for k in range(parts + 1):
        a = math.radians(begin - 90) + k * step
        x, y = math.cos(a), math.sin(a)
        done.append(Knot(x, y, y * far if k else 0, -x * far if k else 0, -y * far if k < parts else 0, x * far if k < parts else 0))
    if turn < 360:
        return done
    first, last = done[0], done.pop()
    return [first._replace(in_x=last.in_x, in_y=last.in_y), *done[1:]]


def _cloud() -> list[Knot]:
    spots = ((-0.62, 1.0), (-0.86, 0.12), (-0.38, -0.55), (0.42, -0.6), (0.84, 0.16), (0.62, 1.0))
    bulge = ((-0.52, 0.02, -0.5, -0.02), (-0.24, -0.62, -0.2, -0.36), (0.02, -0.62, 0.0, -0.6), (0.4, -0.12, 0.46, -0.02), (0.36, 0.16, 0.42, 0.0))
    done = [Knot(x, y) for x, y in spots]
    for k, (ax, ay, bx, by) in enumerate(bulge):  # what stands out between two of them
        done[k] = done[k]._replace(out_x=ax, out_y=ay)
        done[k + 1] = done[k + 1]._replace(in_x=bx, in_y=by)
    return done


def _fitted(knots: Sequence[Knot], closed: bool = True) -> tuple[Knot, ...]:
    """So large that it just fills its box, from -1 to 1."""
    line = _flat(knots, closed)
    (x, y), (a, b) = ((v.tolist()) for v in ((line.max(axis=0) + line.min(axis=0)) / 2, np.ptp(line, axis=0) / 2))
    return tuple(Knot((k.x - x) / a, (k.y - y) / b, k.in_x / a, k.in_y / b, k.out_x / a, k.out_y / b) for k in knots)


@lru_cache(maxsize=256)
def _knots(shape: str, sides: int, form: float) -> tuple[Knot, ...]:
    if shape == "circle":
        return tuple(_circle())
    if shape == "triangle":
        return Knot(0, -1), Knot(1, 1), Knot(-1, 1)
    if shape in ("polygon", "star"):
        deep, done = between(0.72, 0.05, form), []
        for k in range(sides * (2 if shape == "star" else 1)):
            a = 2 * math.pi * k / (sides * (2 if shape == "star" else 1)) - math.pi / 2
            far = deep if shape == "star" and k % 2 else 1.0
            done.append(Knot(math.cos(a) * far, math.sin(a) * far))
        return tuple(done)
    if shape == "heart":
        return _fitted((Knot(0, -0.5, -0.1, -0.29, 0.1, -0.29), Knot(0.53, -0.97, -0.25, 0, 0.27, 0), Knot(1, -0.4, 0, -0.32, 0, 0.42), Knot(0, 1, 0.34, -0.4, -0.34, -0.4),
                Knot(-1, -0.4, 0, 0.42, 0, -0.32), Knot(-0.53, -0.97, -0.27, 0, 0.25, 0)))  # fmt: skip
    if shape == "bubble":
        low = 1 - between(0.08, 0.8, form)
        return Knot(-1, -1), Knot(1, -1), Knot(1, low), Knot(-0.12, low, soft=0.3), Knot(-0.56, 1, soft=0.2), Knot(-0.52, low, soft=0.3), Knot(-1, low)
    if shape == "arrow":
        back_at, half = 1 - 2 * between(0.12, 0.8, form), 0.42
        return Knot(-1, -half), Knot(back_at, -half), Knot(back_at, -1), Knot(1, 0), Knot(back_at, 1), Knot(back_at, half), Knot(-1, half)
    if shape == "plus":
        t = between(0.08, 0.64, form)
        return tuple(Knot(x, y) for x, y in ((-t, -1), (t, -1), (t, -t), (1, -t), (1, t), (t, t), (t, 1), (-t, 1), (-t, t), (-1, t), (-1, -t), (-t, -t)))
    if shape == "bolt":
        return _fitted([Knot(x, y) for x, y in ((0.3, -1), (0.08, -0.22), (0.8, -0.22), (-0.35, 1), (-0.06, 0.12), (-0.8, 0.12))])
    if shape == "drop":
        return _fitted((Knot(0, -1, -0.16, 0.42, 0.16, 0.42), Knot(0.76, 0.26, 0, -0.42, 0, 0.41), Knot(0, 1, 0.42, 0, -0.42, 0), Knot(-0.76, 0.26, 0, 0.41, 0, -0.42)))
    if shape == "cloud":
        return _fitted(_cloud())
    if shape == "line":
        return Knot(-1, 0), Knot(1, 0)
    if shape == "wave":
        step = 2 / sides
        return tuple(Knot(-1 + k * step, -1 if k % 2 else 1, -step * 0.45 if k else 0, 0, step * 0.45 if k < sides else 0, 0) for k in range(sides + 1))
    if shape == "arc":
        return tuple(_circle(0, between(30, 359.9, form)))
    if shape == "check":
        return Knot(-1, 0.14), Knot(-0.32, 1), Knot(1, -1)
    return Knot(-1, -1), Knot(1, -1), Knot(1, 1), Knot(-1, 1)


OWN = tuple(PathPoint(x=x, y=y, in_x=-a, in_y=-b, out_x=a, out_y=b) for x, y, a, b in ((-0.1, -1, 0.5, 0), (1, -0.2, 0, 0.5), (0.2, 1, -0.45, 0), (-1, 0.3, 0, -0.45)))  # until the user draws


def knots_of(s: EffectSettings, shape: str) -> tuple[tuple[Knot, ...], bool]:
    """The points of a shape, and whether it goes back to the first one."""
    if shape != "own":
        return _knots(shape, max(3, round(s.count)), round(s.amount, 4)), shape not in OPEN
    path = s.path or OWN
    return tuple(Knot(p.x, p.y, p.in_x, p.in_y, p.out_x, p.out_y) for p in path), s.closed or not s.path


def as_path(s: EffectSettings) -> dict:
    """The settings that make a drawing of the user out of this shape. It looks the same, and its points can be moved."""
    knots, closed = knots_of(s, s.shape)
    return {"shape": "own", "path": [dict(zip(PathPoint.model_fields, k)) for k in knots], "closed": closed}


# Points that were moved or drawn


def large_knots(s: EffectSettings) -> tuple[list[Knot], bool]:
    """The points of the shape in short sides from its middle, with its size, but before it is turned."""
    knots, closed = knots_of(s, s.shape)
    a, b = s.wide * s.zoom / 2, s.high * s.zoom / 2
    return [Knot(k.x * a, k.y * b, k.in_x * a, k.in_y * b, k.out_x * a, k.out_y * b) for k in knots], closed


def _in_box(knots: Sequence[Knot], a: float, b: float, x: float = 0.0, y: float = 0.0) -> list[dict]:
    """The other way: into a box with these halves around `x` and `y`."""

    def share(value: float, half: float) -> float:
        return round(min(20.0, max(-20.0, value / half)), 5) if half > 1e-5 else 0.0

    return [dict(zip(PathPoint.model_fields, (share(k.x - x, a), share(k.y - y, b), share(k.in_x, a), share(k.in_y, b), share(k.out_x, a), share(k.out_y, b)))) for k in knots]


def with_points(s: EffectSettings, shape, knots: Sequence[Knot], closed: bool, fit: bool = True) -> dict:
    """The settings with these points, counted like those of `large_knots`. The box is made to `fit` around them, and
    nothing on the picture moves. When the box has marks it stays as it is."""
    if not fit:
        return {"path": _in_box(knots, s.wide * s.zoom / 2, s.high * s.zoom / 2), "closed": closed}
    line = _flat(knots, closed)
    low, high = line.min(axis=0), line.max(axis=0)
    (x, y), (wide, tall) = ((float(v) for v in both_) for both_ in ((low + high) / 2, high - low))
    right, down = spot_of(s, shape, x, y)
    return {
        "path": _in_box(knots, wide / 2, tall / 2, x, y), "closed": closed, "wide": min(6.0, wide / s.zoom), "high": min(6.0, tall / s.zoom),
        "move_x": min(3.0, max(-3.0, right - 0.5)), "move_y": min(3.0, max(-3.0, down - 0.5)),
    }  # fmt: skip


def halved(a: Knot, b: Knot, t: float) -> tuple[Knot, Knot, Knot]:
    """One more point on the line between two of them. The line stays the same."""
    if _straight(a, b):
        return a, Knot(a.x + (b.x - a.x) * t, a.y + (b.y - a.y) * t), b
    p = np.float64([(a.x, a.y), (a.x + a.out_x, a.y + a.out_y), (b.x + b.in_x, b.y + b.in_y), (b.x, b.y)])
    q = p[:-1] + (p[1:] - p[:-1]) * t
    r = q[:-1] + (q[1:] - q[:-1]) * t
    at = r[0] + (r[1] - r[0]) * t
    new = Knot(*at.tolist(), *(r[0] - at).tolist(), *(r[1] - at).tolist())
    return a._replace(out_x=float(q[0, 0]) - a.x, out_y=float(q[0, 1]) - a.y), new, b._replace(in_x=float(q[2, 0]) - b.x, in_y=float(q[2, 1]) - b.y)


def bent_at(knots: Sequence[Knot], k: int, closed: bool) -> Knot:
    """This point with handles, so the line goes through it in a bend."""
    at, many = knots[k], len(knots)
    before, after = knots[k - 1] if closed or k else at, knots[(k + 1) % many] if closed or k < many - 1 else at
    x, y = after.x - before.x, after.y - before.y
    long = math.hypot(x, y)
    if long < 1e-6:
        return at
    a, b = (0.33 * math.hypot(other.x - at.x, other.y - at.y) / long for other in (before, after))
    return Knot(at.x, at.y, -x * a, -y * a, x * b, y * b)


SHAPE_BOX = {"wide", "high", "move_x", "move_y", "angle", "zoom"}  # when one of these has marks, the box stays as it is
NEAR = 0.07  # short sides. A drawing that ends this close to its start is closed


def from_drawing(points: Sequence[tuple[float, float]]) -> tuple[list[Knot], bool]:
    """What was drawn with the mouse button down, as few points with bends. In short sides."""
    way = np.float32(points)
    if len(way) < 3:
        return [Knot(float(x), float(y)) for x, y in way], False
    far = float(np.abs(np.diff(way, axis=0)).sum())
    closed = far > 4 * NEAR and float(np.hypot(*(way[0] - way[-1]))) < NEAR
    few = cv2.approxPolyDP(way[:-1] if closed else way, 0.008, closed)[:, 0].astype(float)
    knots = [Knot(x, y) for x, y in few.tolist()][:200]
    if len(knots) < 3:
        return knots, False
    done = []
    for k, at in enumerate(knots):
        ends = not closed and k in (0, len(knots) - 1)
        a, b = knots[k - 1], knots[(k + 1) % len(knots)]
        turn = math.degrees(math.atan2((at.x - a.x) * (b.y - at.y) - (at.y - a.y) * (b.x - at.x), (at.x - a.x) * (b.x - at.x) + (at.y - a.y) * (b.y - at.y)))
        done.append(at if ends or abs(turn) > 70 else bent_at(knots, k, closed))
    return done, closed


# From points to lines


def _straight(a: Knot, b: Knot) -> bool:
    return max(abs(a.out_x), abs(a.out_y), abs(b.in_x), abs(b.in_y)) < 1e-6


def _rounded(knots: Sequence[Knot], closed: bool, much: float) -> list[Knot]:
    """Corners between two straight lines become a part of a circle. The knots are in pixels already."""
    many, done = len(knots), []
    if much <= 0 or many < 3:
        return list(knots)
    for k, at in enumerate(knots):
        a, b = knots[k - 1], knots[(k + 1) % many]
        if not closed and k in (0, many - 1) or not (_straight(a, at) and _straight(at, b)):
            done.append(at)
            continue
        ax, ay, bx, by = a.x - at.x, a.y - at.y, b.x - at.x, b.y - at.y
        long_a, long_b = math.hypot(ax, ay), math.hypot(bx, by)
        if min(long_a, long_b) < 1e-6:
            done.append(at)
            continue
        far = much * at.soft * min(long_a, long_b) / 2
        ax, ay, bx, by = ax / long_a, ay / long_a, bx / long_b, by / long_b
        inside = math.acos(min(1.0, max(-1.0, ax * bx + ay * by)))  # the angle of the corner
        reach = 4 / 3 * math.tan((math.pi - inside) / 4) * far * math.tan(inside / 2)
        done.append(Knot(at.x + ax * far, at.y + ay * far, 0, 0, -ax * reach, -ay * reach))
        done.append(Knot(at.x + bx * far, at.y + by * far, -bx * reach, -by * reach, 0, 0))
    return done


def _flat(knots: Sequence[Knot], closed: bool) -> np.ndarray:
    """As points with straight lines between them."""
    done = []
    for a, b in zip(knots, [*knots[1:], knots[0]] if closed else knots[1:]):
        done.append(np.float64([[a.x, a.y]]))
        if not _straight(a, b):
            p = np.float64([(a.x, a.y), (a.x + a.out_x, a.y + a.out_y), (b.x + b.in_x, b.y + b.in_y), (b.x, b.y)])
            steps = int(min(90, max(FLAT, np.abs(np.diff(p, axis=0)).sum() ** 0.5 * 1.6)))
            t = (np.arange(1, steps) / steps)[:, None]
            done.append((1 - t) ** 3 * p[0] + 3 * (1 - t) ** 2 * t * p[1] + 3 * (1 - t) * t**2 * p[2] + t**3 * p[3])
    if not closed:
        done.append(np.float64([[knots[-1].x, knots[-1].y]]))
    return np.concatenate(done)


def outline(s: EffectSettings, shape: str, wide: float, high: float) -> Outline:
    """`wide` and `high` are pixels."""
    knots, closed = knots_of(s, shape)
    a, b = wide / 2, high / 2
    large = [Knot(k.x * a, k.y * b, k.in_x * a, k.in_y * b, k.out_x * a, k.out_y * b, k.soft) for k in knots]
    return Outline(_flat(_rounded(large, closed, s.corner), closed), closed, float(closed))


def _measured(way: np.ndarray) -> np.ndarray:
    """How far each point is along the line, from 0 to its length."""
    return np.concatenate([[0.0], np.cumsum(np.hypot(*np.diff(way, axis=0).T))])


def _places(way: np.ndarray, far: np.ndarray, where: np.ndarray) -> np.ndarray:
    return np.stack([np.interp(where, far, way[:, k]) for k in (0, 1)], axis=1)


def _area(points: np.ndarray) -> float:
    x, y = points.T
    return float(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))) / 2


TRIES = 72  # where the second shape can start


def turned_into(a: Outline, b: Outline, share: float) -> Outline:
    """Between two shapes. Each place of the first goes to the nearest place of the second, all in the same order, and
    the corners of both stay sharp at the ends."""
    if share <= 0 or share >= 1:
        return a if share <= 0 else b
    if b.closed and not a.closed or a.closed == b.closed and len(a.points) > len(b.points) and not a.closed:
        return turned_into(b, a, 1 - share)
    first, ring = a.way, b.way
    far_a, far_b = _measured(first), _measured(ring)
    if far_a[-1] < 1e-6 or far_b[-1] < 1e-6:
        return a if share < 0.5 else b
    even = np.arange(TRIES) / TRIES if a.closed else np.linspace(0, 1, TRIES)
    starts = (np.arange(TRIES)[:, None] + np.arange(TRIES)) % TRIES if a.closed else np.arange(TRIES)[None]  # a closed one can start anywhere
    goal, best = None, None
    ways = (ring, ring[::-1]) if not b.closed or abs(_area(a.points)) < 1e-6 or abs(_area(b.points)) < 1e-6 else (ring,) if _area(a.points) * _area(b.points) > 0 else (ring[::-1],)
    here = _places(first, far_a, even * far_a[-1])[starts]
    for way in ways:
        far = _measured(way)
        miles = ((here - _places(way, far, even * far[-1])) ** 2).sum(axis=(1, 2))
        start = int(miles.argmin())
        if best is None or miles[start] < best - 1e-6:
            best, goal = miles[start], (way, far, start / TRIES)
    way, far, begin = goal
    steps = np.unique(np.concatenate([(far_a / far_a[-1] - begin) % 1 if a.closed else far_a / far_a[-1], far / far[-1], np.linspace(0, 1, 121)]).round(7))
    mine = _places(first, far_a, ((steps + begin) % 1 if a.closed else steps) * far_a[-1])
    if a.closed and not begin:
        mine[-1] = first[0]
    points = mine + (_places(way, far, steps * far[-1]) - mine) * share
    closed = a.closed and b.closed
    return Outline(points[:-1] if closed else points, closed, a.solid + (b.solid - a.solid) * share)


def by_hand(line: Outline, much: float, seed: int, step: int) -> Outline:
    """A little beside its place everywhere, and a little different in every `step`, like a drawing that moves."""
    way = line.way
    far = _measured(way)
    if far[-1] < 1e-6:
        return line
    many = int(min(260, max(40, far[-1] / max(1.0, much * 1.5))))
    where = np.unique(np.concatenate([far, np.linspace(0, far[-1], many)]))
    turn, share = dice(seed, step, 57), where / far[-1] * 2 * math.pi
    off = np.zeros((len(where), 2))
    for wave in (1, 2, 3, 5, 7, 11):
        size, begin = turn.normal(0, 1, 2) / wave**0.5, turn.uniform(0, 2 * math.pi, 2)
        off += size * np.sin(wave * share[:, None] + begin)
    points = _places(way, far, where) + off * much * 0.42
    return replace(line, points=points[:-1] if line.closed else points)


def piece(line: Outline, begin: float, until: float, shift: float) -> Outline:
    """Only a part of the line. For a closed one it can go on over the place where it starts."""
    begin, until = min(begin, until), max(begin, until)
    long = until - begin
    if long >= 0.9995:
        return line
    way = line.way
    far = _measured(way)
    if long <= 1e-5 or far[-1] < 1e-6:
        return Outline(way[:0], False, line.solid)
    begin += shift
    if not line.closed:
        begin, until = max(0.0, begin), min(1.0, begin + long)
        if until - begin <= 1e-5:
            return Outline(way[:0], False, line.solid)
        long = until - begin
    else:
        begin %= 1
    whole = far[-1]
    where = np.concatenate([far, far[1:] + whole]) if line.closed else far
    inside = where[(where > begin * whole + 1e-6) & (where < (begin + long) * whole - 1e-6)]
    where = np.concatenate([[begin * whole], inside, [(begin + long) * whole]])
    return Outline(_places(way, far, np.where(where > whole, where - whole, where)), False, line.solid)


def path_of(points: np.ndarray, closed: bool) -> QPainterPath:
    path = QPainterPath()
    if len(points) > 1:
        path.addPolygon(QPolygonF([QPointF(x, y) for x, y in points.tolist()]))
        if closed:
            path.closeSubpath()
    return path


# Painting


def called(s: EffectSettings) -> str:
    """What the user calls it."""
    name = SHAPES.get(s.shape, "Shape")
    return f"{name} to {SHAPES[s.becomes].lower()}" if s.becomes in SHAPES else name


def size_of(s: EffectSettings, side: float) -> tuple[float, float]:
    """How wide and high the box of the shape is, in pixels."""
    return s.wide * s.zoom * side, s.high * s.zoom * side


def corners_of(s: EffectSettings, shape) -> list[tuple[float, float]]:
    """The four corners of its box, as shares of the video, for the handles. `shape` is the format of the video."""
    side = min(shape.width, shape.height)
    a, b = (v / 2 for v in size_of(s, side))
    return [spot_of(s, shape, x * a / side, y * b / side) for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1))]


def spot_of(s: EffectSettings, shape, x: float, y: float) -> tuple[float, float]:
    """A place of the shape as shares of the video. `x` and `y` are short sides from its middle, before it is turned."""
    side, turn = min(shape.width, shape.height), math.radians(s.angle)
    right, down = x * math.cos(turn) - y * math.sin(turn), x * math.sin(turn) + y * math.cos(turn)
    return 0.5 + s.move_x + right * side / shape.width, 0.5 + s.move_y + down * side / shape.height


def back_from(s: EffectSettings, shape, x: float, y: float) -> tuple[float, float]:
    """The other way round."""
    side, turn = min(shape.width, shape.height), math.radians(-s.angle)
    right, down = (x - 0.5 - s.move_x) * shape.width / side, (y - 0.5 - s.move_y) * shape.height / side
    return right * math.cos(turn) - down * math.sin(turn), right * math.sin(turn) + down * math.cos(turn)


def _brush(s: EffectSettings, wide: float, high: float) -> QBrush:
    first, second = QColor(s.color), QColor(s.color2)
    if s.skin not in TWO:
        return QBrush(first)
    a, b = max(1.0, wide) / 2, max(1.0, high) / 2
    ends = {"two": (0, -b, 0, b), "side": (-a, 0, a, 0), "slant": (-a, -b, a, b)}.get(s.skin)
    shade = QLinearGradient(*ends) if ends else QRadialGradient(QPointF(0, 0), max(a, b))
    shade.setColorAt(0, first)
    shade.setColorAt(1, second)
    return QBrush(shade)


def _pen(s: EffectSettings, line: Outline, thick: float) -> QPen:
    ends = Qt.PenCapStyle.FlatCap if s.tip == "flat" or s.line in ("dash", "long") else Qt.PenCapStyle.RoundCap
    corners = Qt.PenJoinStyle.RoundJoin if s.line == "hand" or not line.closed and s.tip != "flat" or s.corner > 0 else Qt.PenJoinStyle.MiterJoin
    made = QPen(QColor(s.color3), thick, Qt.PenStyle.SolidLine, ends, corners)
    if s.line in DASHES:
        dashes, long = np.array(DASHES[s.line]), float(_measured(line.way)[-1]) / thick
        if s.line == "dots":
            made.setCapStyle(Qt.PenCapStyle.RoundCap)
        if line.closed:  # so that the last one ends where the first one begins
            dashes = dashes * long / max(1, round(long / dashes.sum())) / dashes.sum()
        made.setDashPattern([max(0.01, float(d)) for d in dashes])
        made.setDashOffset(-s.shift * long)
    return made


def _tip(points: np.ndarray, thick: float) -> tuple[np.ndarray, np.ndarray] | None:
    """An arrow at the last point: its three corners, and the line that ends inside it."""
    far = _measured(points)
    long = min(3.6 * thick, 0.75 * far[-1])
    if long < 0.5:
        return None
    end, before = points[-1], _places(points, far, np.array([far[-1] - long]))[0]
    way = (end - before) / max(1e-6, float(np.hypot(*(end - before))))
    side = np.array([-way[1], way[0]]) * long * 0.52
    foot = end - way * long
    stop = far[-1] - long * 0.7
    rest = np.concatenate([points[far < stop], _places(points, far, np.array([stop]))])
    return np.stack([end, foot + side, foot - side]), rest


@effect(
    "shape", "Shape", "shape", "A rectangle, a circle, a star, an arrow or your own drawing, with a fill and a line", long=4.0, fades=(0.5, 0.35), timed=True,
    words="form figure rectangle square box circle ring ellipse triangle polygon star heart speech bubble arrow line pen draw vector motion graphic",
    shape=("rect", "Shape", SHAPES), becomes=("", "Turns into", {"": "Stays as it is"} | {k: v for k, v in SHAPES.items() if k != "own"}), morph=1.0,
    wide=0.6, high=0.6, corner=0.0, count=(5.0, "Corners"), amount=(0.5, "Form"),
    skin=("color", "Filled with", FILLS), color=("#FFC83D", "Fill"), color2=("#FF5C8A", "Second color"), media_id=("", "Your file"),
    border=(0.012, "Line width"), color3=("#FFFFFF", "Line color"), line=("", "Line", LINES), tip=("", "Its ends", TIPS), begin=0.0, until=1.0, shift=0.0,
    move_x=0.0, move_y=0.0, zoom=(1.0, "Size"), angle=(0.0, "Turn"), shadow=0.0, glow=0.0, way=("grow", "How it comes and goes", WAYS),
    only={
        "morph": ("becomes", tuple(k for k in reversed(SHAPES) if k != "own")), "high": ("shape becomes", tuple(k for k in SHAPES if k != "line")), "corner": ("shape becomes", CORNERS),
        "count": ("shape becomes", ("polygon", "star", "wave")), "amount": ("shape becomes", ("star", "bubble", "arrow", "plus", "arc")), "skin": ("shape becomes", CLOSED),
        "color": ("skin", ("color", *TWO)), "color2": ("skin", TWO), "media_id": ("skin", ("file",)), "tip": ("shape", (*OPEN, "own")),
    },
    parts={
        "Shape": ("shape", "becomes", "morph", "wide", "high", "count", "corner", "amount"), "Fill": ("skin", "color", "color2", "media_id"),
        "Line": ("border", "color3", "line", "tip", "begin", "until", "shift"), "Place": ("move_x", "move_y", "zoom", "angle"), "Shadow and glow": ("shadow", "glow"),
        "Comes and goes": ("way", "fade_in", "fade_out"),
    },
)  # fmt: skip
def shape(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    comes = clamp((n.at + 1 / 60) / s.fade_in) if s.fade_in > 0 else 1.0
    goes = clamp((n.left + 1 / 60) / s.fade_out) if s.fade_out > 0 else 1.0
    size, turn, begin, until, inside, x, y = 1.0, s.angle, s.begin, s.until, 1.0, (0.5 + s.move_x) * wide, (0.5 + s.move_y) * high
    if s.way == "grow":
        size = max(0.0, back(comes)) * both(goes)
    elif s.way == "turn":
        size, turn = out(comes) * both(goes), s.angle - 200 * (1 - out(comes)) + 120 * (1 - both(goes))
    elif s.way == "draw":  # first its line, and then what is in it
        a, b = both(1 - goes), both(comes)
        begin, until = s.begin + (s.until - s.begin) * a, s.begin + (s.until - s.begin) * b
        inside = clamp(2.2 * comes - 1.2) * clamp(2.2 * goes - 1.2)
    a, b = size_of(s, side * size)
    if a + b < 0.5 or until <= begin and s.way == "draw" and inside <= 0:
        return p
    line = outline(s, s.shape if s.shape in SHAPES else "rect", a, b)
    if s.becomes in SHAPES and s.morph > 0:
        line = turned_into(line, outline(s, s.becomes, a, b), s.morph)
    thick = s.border * s.zoom * size * side
    if s.line == "hand":
        line = by_hand(line, 0.35 * thick + 0.0025 * side, s.seed, int(n.at * 8))
    if s.way in SIDES:  # from beside the picture, and back there
        reach = float(np.hypot(*np.abs(line.points).max(axis=0))) + 2 * thick + 0.1 * side
        far, (right, down) = 1 - out(comes) * both(goes), SIDES[s.way]
        x += right * far * (reach + (x if right < 0 else wide - x))
        y += down * far * (reach + (y if down < 0 else high - y))
    drawn = piece(line, begin, until, s.shift)
    way, ends = drawn.points, []
    if not drawn.closed and s.tip in ("arrow", "both") and len(way) > 1:
        for again in (False, True) if s.tip == "both" else (False,):
            if made := _tip(way[::-1] if again else way, thick):
                ends.append(made[0])
                way = made[1][::-1] if again else made[1]
    fill, full = line.solid * inside if s.skin != "none" else 0.0, path_of(line.points, True)
    cos, sin = math.cos(math.radians(turn)), math.sin(math.radians(turn))
    everything = np.concatenate([line.points, *ends]) @ np.array([[cos, sin], [-sin, cos]])
    room = thick * 2.2 + 2 + side * (0.16 if s.glow > 0 else 0.075 if s.shadow > 0 else 0)
    left, top = max(0, math.floor(everything[:, 0].min() + x - room)), max(0, math.floor(everything[:, 1].min() + y - room))
    right, bottom = min(wide, math.ceil(everything[:, 0].max() + x + room)), min(high, math.ceil(everything[:, 1].max() + y + room))
    if right - left < 1 or bottom - top < 1:
        return p

    def paint(q):
        q.translate(x - left, y - top)
        q.rotate(turn)
        if s.way == "wipe":
            low, up = line.points.min(axis=0) - 2.2 * thick - 1, line.points.max(axis=0) + 2.2 * thick + 1
            from_x, to_x = low[0] + (up[0] - low[0]) * both(1 - goes), low[0] + (up[0] - low[0]) * both(comes)
            q.setClipRect(QRectF(from_x, low[1], max(0.0, to_x - from_x), up[1] - low[1]))
        if fill > 0.003:
            q.setOpacity(fill)
            if s.skin == "file":
                _inside(q, full, n.film if isinstance(n.film, np.ndarray) else stand_in("YOUR PICTURE", False))
            else:
                q.fillPath(full, _brush(s, a, b))
            q.setOpacity(1.0)
        if thick < 0.05 or len(way) < 2:
            return
        color = QColor(s.color3)
        q.strokePath(path_of(way, drawn.closed), _pen(s, Outline(way, drawn.closed), thick))
        for three in ends:
            q.fillPath(path_of(three, True), color)
        if not drawn.closed and s.tip in ("dot", "dots"):
            q.setPen(Qt.PenStyle.NoPen)
            q.setBrush(color)
            for spot in (way[-1], way[0])[: 2 if s.tip == "dots" else 1]:
                q.drawEllipse(QPointF(*spot), 1.7 * thick, 1.7 * thick)

    image = sheet(right - left, bottom - top, paint)
    done = p.copy()
    part = done[top:bottom, left:right]
    if s.shadow > 0:
        part[:] = _shaded(part, image[..., 3], s.shadow, side)
    if s.glow > 0:
        part[:] = screen(part, _shining(image, s.glow, side))
    part[:] = laid(part, image)
    return done


def _shining(image: np.ndarray, much: float, side: float) -> np.ndarray:
    """The light around it: a close one and a wide one. Both are made in a small picture, where it is quick."""
    high, wide = image.shape[:2]
    by = max(1, round(side * 0.012 / 3))
    small = cv2.cvtColor(image, cv2.COLOR_BGRA2BGR)
    if by > 1:
        small = cv2.resize(small, (max(2, round(wide / by)), max(2, round(high / by))), interpolation=cv2.INTER_AREA)
    light = cv2.addWeighted(soft(small, side * 0.012 / by), 0.9 * much, soft(small, side * 0.042 / by), 1.5 * much, 0)
    return cv2.resize(light, (wide, high), interpolation=cv2.INTER_LINEAR) if by > 1 else light


def _shaded(p: np.ndarray, there: np.ndarray, much: float, side: float) -> np.ndarray:
    """A soft shadow, a little below."""
    down = min(round(side * 0.014), there.shape[0] - 1)
    dark = cv2.copyMakeBorder(there[: there.shape[0] - down], down, 0, 0, 0, cv2.BORDER_CONSTANT, value=0) if down else there
    left = cv2.bitwise_not(cv2.convertScaleAbs(soft(dark, side * 0.018), alpha=0.85 * much))
    return cv2.multiply(p, cv2.merge([left] * 3), scale=1 / 255)


# Ready-made ones, for the menu and the browser


@dataclass(frozen=True)
class Ready:
    id: str
    name: str
    about: str
    changes: dict
    moves: bool = False  # it is a little animation, and not just a shape


def _marks(name: str, *marks: tuple[float, float], straight: bool = False) -> dict:
    return {"name": name, "marks": [{"at": at, "value": value} | ({"bend": (0, 0, 1, 1)} if straight else {}) for at, value in marks]}


def _bow(*points: tuple[float, ...]) -> dict:
    """An open line through these points."""
    return {"shape": "own", "closed": False, "skin": "none", "path": [dict(zip(PathPoint.model_fields, p)) for p in points]}


PLAIN, RING = {"border": 0.0}, {"shape": "circle", "skin": "none"}
READY = (
    Ready("rect", "Rectangle", "A rectangle in one color", PLAIN | {"wide": 0.8, "high": 0.45}),
    Ready("rounded", "Round rectangle", "A rectangle with round corners", PLAIN | {"wide": 0.8, "high": 0.4, "corner": 0.5}),
    Ready("circle", "Circle", "A circle in one color", PLAIN | {"shape": "circle"}),
    Ready("triangle", "Triangle", "Three corners", PLAIN | {"shape": "triangle", "high": 0.52}),
    Ready("polygon", "Polygon", "With as many corners as you want", PLAIN | {"shape": "polygon", "count": 6}),
    Ready("star", "Star", "With as many points as you want", PLAIN | {"shape": "star"}),
    Ready("heart", "Heart", "A red heart", PLAIN | {"shape": "heart", "color": "#FF3B5C"}),
    Ready("bubble", "Speech bubble", "Put a title on it for what somebody says", PLAIN | {"shape": "bubble", "wide": 0.8, "high": 0.5, "corner": 0.4, "color": "#FFFFFF"}),
    Ready("arrow", "Arrow", "A thick arrow", PLAIN | {"shape": "arrow", "wide": 0.65, "high": 0.4}),
    Ready("line", "Line", "A straight line that draws itself", {"shape": "line", "border": 0.02, "way": "draw", "fade_in": 0.6}),
    Ready("line_arrow", "Line with an arrow", "Points at something", {"shape": "line", "border": 0.02, "tip": "arrow", "way": "draw", "fade_in": 0.6}),
    Ready("wave", "Wavy line", "With as many waves as you want", {"shape": "wave", "count": 9, "wide": 0.8, "high": 0.08, "border": 0.016, "way": "draw", "fade_in": 0.8}),
    Ready("arc", "Part of a circle", "A round line, from a short piece to all of it", {"shape": "arc", "border": 0.03, "way": "draw", "fade_in": 0.8}),
    Ready("check", "Check mark", "Draws itself", {"shape": "check", "wide": 0.42, "high": 0.28, "border": 0.05, "color3": "#3DDC84", "way": "draw", "fade_in": 0.45}),
    Ready("plus", "Plus", "Turn it for a cross", PLAIN | {"shape": "plus", "wide": 0.5, "high": 0.5}),
    Ready("bolt", "Lightning", "A sign for energy", PLAIN | {"shape": "bolt", "wide": 0.48}),
    Ready("drop", "Drop", "Of water, or a pin on a map when you turn it", PLAIN | {"shape": "drop", "wide": 0.46, "color": "#39A9FF"}),
    Ready("cloud", "Cloud", "A cloud in one color", PLAIN | {"shape": "cloud", "wide": 0.82, "high": 0.5, "color": "#FFFFFF"}),
    Ready("own", "Free shape", "Pull at its points until it is what you need", PLAIN | {"shape": "own"}),
    Ready("around", "Circle around something", "Drawn by hand, around what you want to show", RING | {"wide": 0.6, "high": 0.42, "border": 0.014, "color3": "#FF3B3B", "line": "hand", "way": "draw", "fade_in": 0.7}, True),
    Ready("under", "Line under a word", "A quick line by hand", {"shape": "line", "wide": 0.7, "border": 0.018, "line": "hand", "color3": "#FFC83D", "way": "draw", "move_y": 0.12}, True),
    Ready("points", "Arrow drawn by hand", "A bow with an arrow at its end", _bow((-1, 0.7, 0, 0, 0.3, -1.4), (1, 0.8, -0.6, -1.6, 0, 0)) | {"wide": 0.6, "high": 0.3, "border": 0.018, "line": "hand", "tip": "arrow", "way": "draw", "fade_in": 0.7}, True),
    Ready("route", "Dotted way", "A way from here to there, dot by dot", _bow((-1, 0.8, 0, 0, 0.6, -1.6), (0, 0, -0.35, 0.5, 0.35, -0.5), (1, -0.8, -0.6, 1.6, 0, 0)) | {"wide": 1.0, "high": 0.45, "border": 0.016, "line": "dots", "tip": "dot", "way": "draw", "fade_in": 1.6}, True),
    Ready("band", "Band for a title", "Dark, and it opens from the left. Put a title on it", PLAIN | {"wide": 1.1, "high": 0.2, "corner": 0.3, "color": "#14161C", "opacity": 0.85, "move_y": 0.3, "way": "wipe"}, True),
    Ready("panel", "Colored panel", "Comes in from the side and covers a part of the picture", PLAIN | {"wide": 0.7, "high": 1.2, "skin": "slant", "color": "#6A5BFF", "color2": "#22C7D6", "move_x": -0.32, "way": "left"}, True),
    Ready("morph", "Circle to star", "One shape that turns into another", PLAIN | {"shape": "circle", "becomes": "star", "curves": [_marks("morph", (1.2, 0), (2.0, 1)), _marks("angle", (1.2, 0), (2.0, 72))]}, True),
    Ready("pulse", "Rings that grow", "For a place, or in time with the music", RING | {"border": 0.02, "way": "none", "fade_in": 0, "fade_out": 0, "curves": [
        _marks("zoom", *((k + a, v) for k in range(4) for a, v in ((0, 0.15), (0.98, 1.7)))), _marks("opacity", *((k + a, v) for k in range(4) for a, v in ((0, 1), (0.98, 0))))]}, True),
    Ready("loading", "Ring that turns", "As if something loads", RING | {"wide": 0.4, "high": 0.4, "border": 0.03, "until": 0.28, "way": "fade", "curves": [_marks("shift", (0, 0), (4, 4), straight=True)]}, True),
    Ready("ants", "Moving dashes", "A frame of dashes that run around", {"skin": "none", "wide": 0.9, "high": 0.5, "corner": 0.2, "border": 0.014, "line": "dash", "way": "fade", "curves": [_marks("shift", (0, 0), (4, 0.5), straight=True)]}, True),
    Ready("glowing", "Glowing ring", "A ring of light that draws itself", RING | {"border": 0.014, "color3": "#4DE8FF", "glow": 1.0, "way": "draw", "fade_in": 0.8}, True),
    Ready("window", "Picture in a circle", "Your own picture or clip, with a white edge", {"shape": "circle", "skin": "file", "border": 0.02, "shadow": 0.7}, True),
)  # fmt: skip


def settings_of(ready: Ready) -> dict:
    """All settings of a new one."""
    return EffectSettings.model_validate(defaults("shape") | ready.changes).model_dump()


PALETTE = ("#FFC83D", "#FF5C8A", "#39A9FF", "#3DDC84", "#A78BFA", "#FF8A3D")


def another_color(settings: dict, number: int) -> dict:
    """The next shape in an edit has another color than the one before, when it has none of its own."""
    return settings | {"color": PALETTE[number % len(PALETTE)]} if settings["color"] == PALETTE[0] else settings


def drawn_new(changes: dict) -> dict:
    """A new shape with what the user drew. A closed one is filled, and a line draws itself."""
    look = PLAIN if changes["closed"] else {"skin": "none", "border": 0.016, "way": "draw", "fade_in": 0.7}
    return EffectSettings.model_validate(defaults("shape") | look | changes | {"shape": "own"}).model_dump()


def closest(shape: str) -> str:
    """The id of the ready-made one with this shape."""
    return next((r.id for r in READY if r.changes.get("shape", "rect") == shape), "rect")
