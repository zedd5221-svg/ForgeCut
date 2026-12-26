"""Shapes made of triangles. The largest side of most of them is 1, their middle is at 0, x goes to the right, y up and z to us."""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache

import cv2
import numpy as np
from PySide6.QtCore import QPointF
from PySide6.QtGui import QFont, QFontMetricsF, QPainterPath

from ..core.fonts import font_of

EM = 200  # pixels in which letters are measured
SHARP = math.radians(38)  # two sides with a smaller angle between them look like one round side


@dataclass(frozen=True, eq=False)
class Mesh:
    points: np.ndarray  # n × 3
    faces: np.ndarray  # m × 3, the numbers of the points; seen from outside they go against the clock
    normals: np.ndarray  # n × 3
    parts: np.ndarray  # n, which skin: 0 the front, 1 the sides and the back
    places: np.ndarray | None = None  # n × 2, where a point is in the picture on it, from 0 to 1
    colors: np.ndarray | None = None  # n × 3, blue, green, red from 0 to 1: its own colors
    texture: np.ndarray | None = None  # its own picture

    @property
    def size(self) -> np.ndarray:
        return self.points.max(0) - self.points.min(0) if len(self.points) else np.zeros(3)


def made(points, faces, normals=None, parts=0, places=None, colors=None, texture=None) -> Mesh:
    points, faces = np.asarray(points, np.float32).reshape(-1, 3), np.asarray(faces, np.int32).reshape(-1, 3)
    if normals is None:
        normals = flat_normals(points, faces)
    parts = np.full(len(points), parts, np.float32) if np.isscalar(parts) else np.asarray(parts, np.float32)
    return Mesh(points, faces, np.asarray(normals, np.float32).reshape(-1, 3), parts, places, colors, texture)


def flat_normals(points: np.ndarray, faces: np.ndarray) -> np.ndarray:
    """For every point the middle of the directions of its triangles."""
    a, b, c = (points[faces[:, n]] for n in range(3))
    across = np.cross(b - a, c - a)
    total = np.zeros_like(points, dtype=np.float64)
    for n in range(3):
        for axis in range(3):
            total[:, axis] += np.bincount(faces[:, n], across[:, axis], len(points))
    return total / np.maximum(1e-12, np.linalg.norm(total, axis=1, keepdims=True))


def with_corners(points: np.ndarray, faces: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Every triangle gets points of its own, so its edges are sharp."""
    return points[faces].reshape(-1, 3), np.arange(len(faces) * 3, dtype=np.int32).reshape(-1, 3)


def joined(meshes: Sequence[Mesh]) -> Mesh:
    """Several as one. Pictures and own colors are left out."""
    starts = np.cumsum([0, *(len(m.points) for m in meshes)])
    return Mesh(
        np.concatenate([m.points for m in meshes]), np.concatenate([m.faces + s for m, s in zip(meshes, starts)]).astype(np.int32),
        np.concatenate([m.normals for m in meshes]), np.concatenate([m.parts for m in meshes]),
    )  # fmt: skip


def moved(mesh: Mesh, x: float = 0.0, y: float = 0.0, z: float = 0.0, by: float = 1.0) -> Mesh:
    return Mesh(mesh.points * by + np.float32((x, y, z)), mesh.faces, mesh.normals, mesh.parts, mesh.places, mesh.colors, mesh.texture)


def centered(mesh: Mesh, size: float = 1.0) -> Mesh:
    """Its middle at 0, and its largest side this long."""
    low, high = mesh.points.min(0), mesh.points.max(0)
    by = size / max(1e-9, float((high - low).max()))
    return Mesh((mesh.points - (low + high) / 2) * by, mesh.faces, mesh.normals, mesh.parts, mesh.places, mesh.colors, mesh.texture)


# Flat outlines made thick


def area(line: np.ndarray) -> float:
    """More than 0 when it goes against the clock, with y up."""
    x, y = line[:, 0], line[:, 1]
    return float(np.dot(x, np.roll(y, -1)) - np.dot(np.roll(x, -1), y)) / 2


def tidy(line: np.ndarray, near: float = 1e-4) -> np.ndarray:
    """Without points that are twice at the same place or in the middle of a straight line."""
    line = np.asarray(line, np.float64)
    if len(line) > 1:
        line = line[np.linalg.norm(line - np.roll(line, 1, axis=0), axis=1) > near]
    if len(line) > 3:
        a, b = line - np.roll(line, 1, axis=0), np.roll(line, -1, axis=0) - line
        bend = np.abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]) / np.maximum(1e-12, np.linalg.norm(a, axis=1) * np.linalg.norm(b, axis=1))
        ahead = (a * b).sum(1) > 0
        line = line[~((bend < 1e-3) & ahead)]
    return line


def _inside(point: np.ndarray, line: np.ndarray) -> bool:
    x, y = point
    a, b = line, np.roll(line, -1, axis=0)
    cross = (a[:, 1] > y) != (b[:, 1] > y)
    if not cross.any():
        return False
    a, b = a[cross], b[cross]
    return bool(np.count_nonzero(x < (b[:, 0] - a[:, 0]) * (y - a[:, 1]) / (b[:, 1] - a[:, 1]) + a[:, 0]) % 2)


def islands(lines: Sequence[np.ndarray]) -> list[tuple[np.ndarray, list[np.ndarray]]]:
    """Every outline with the holes in it. Outlines go against the clock, and holes with it."""
    lines = [l for l in (tidy(l) for l in lines) if len(l) >= 3 and abs(area(l)) > 1e-7]
    deep = [sum(n != m and _inside(l[0], other) for m, other in enumerate(lines)) for n, l in enumerate(lines)]
    found = {n: (l if area(l) > 0 else l[::-1], []) for n, (l, d) in enumerate(zip(lines, deep)) if d % 2 == 0}
    for n, (line, d) in enumerate(zip(lines, deep)):
        if d % 2:
            owners = [m for m in found if deep[m] == d - 1 and _inside(line[0], lines[m])]
            if owners:
                found[owners[0]][1].append(line if area(line) < 0 else line[::-1])
    return list(found.values())


def _bridged(outer: np.ndarray, holes: list[np.ndarray]) -> list[int]:
    """One line through all points of the outline and its holes: from the hole that is furthest to the right, a cut leads to the outline."""
    points = np.concatenate([outer, *holes]) if holes else outer
    ring, start = list(range(len(outer))), len(outer)
    numbers = []
    for hole in holes:
        numbers.append(list(range(start, start + len(hole))))
        start += len(hole)
    for hole in sorted(numbers, key=lambda h: -max(points[n][0] for n in h)):
        first = max(range(len(hole)), key=lambda k: points[hole[k]][0])
        here = points[hole[first]]
        there = points[ring]
        after = np.roll(there, -1, axis=0)
        cross = (there[:, 1] > here[1]) != (after[:, 1] > here[1])
        with np.errstate(divide="ignore", invalid="ignore"):
            x = np.where(cross, (after[:, 0] - there[:, 0]) * (here[1] - there[:, 1]) / (after[:, 1] - there[:, 1]) + there[:, 0], np.inf)
        x = np.where(x >= here[0] - 1e-9, x, np.inf)
        edge = int(np.argmin(x))
        if not np.isfinite(x[edge]):
            best = int(np.argmin(((there - here) ** 2).sum(1)))
        else:
            hit = np.array((x[edge], here[1]))
            best = edge if there[edge][0] > after[edge][0] else (edge + 1) % len(ring)
            corner = there[best]
            turn = lambda a, b, c: (b[..., 0] - a[..., 0]) * (c[..., 1] - a[..., 1]) - (b[..., 1] - a[..., 1]) * (c[..., 0] - a[..., 0])  # noqa: E731
            sides = np.stack([turn(here, hit, there), turn(hit, corner, there), turn(corner, here, there)])
            between = (np.all(sides >= -1e-12, 0) | np.all(sides <= 1e-12, 0)) & (np.abs(there - corner).sum(1) > 1e-9) & (np.abs(there - here).sum(1) > 1e-9)
            if between.any():  # another corner is in the way: the one with the smallest angle is seen from here
                some = np.flatnonzero(between)
                way = np.abs(there[some][:, 1] - here[1]) / np.maximum(1e-9, there[some][:, 0] - here[0])
                best = int(some[np.argmin(way + 1e-6 * (there[some][:, 0] - here[0]))])
        ring = [*ring[: best + 1], *hole[first:], *hole[: first + 1], *ring[best:]]
    return ring


def filled(outer: np.ndarray, holes: list[np.ndarray]) -> np.ndarray:
    """Triangles that fill an outline with holes, as numbers of their points: one corner after another is cut off."""
    points = np.concatenate([outer, *holes]) if holes else outer
    ring, found = _bridged(outer, holes), []
    x, y = points[:, 0], points[:, 1]
    at, missed = 0, 0
    before, after = np.roll(ring, 1), np.roll(ring, -1)
    inward = (x[ring] - x[before]) * (y[after] - y[before]) - (y[ring] - y[before]) * (x[after] - x[before]) <= 1e-12
    risky = np.array(ring, int)[inward]  # only these corners can lie in a triangle that is cut off, and there are never more
    while len(ring) > 3 and missed <= len(ring):
        a, b, c = ring[at - 1], ring[at % len(ring)], ring[(at + 1) % len(ring)]
        turn = (x[b] - x[a]) * (y[c] - y[a]) - (y[b] - y[a]) * (x[c] - x[a])
        ear = turn > 1e-12
        if ear:
            others = risky[(risky != a) & (risky != b) & (risky != c)]
            px, py = x[others], y[others]
            one = (x[b] - x[a]) * (py - y[a]) - (y[b] - y[a]) * (px - x[a])
            two = (x[c] - x[b]) * (py - y[b]) - (y[c] - y[b]) * (px - x[b])
            three = (x[a] - x[c]) * (py - y[c]) - (y[a] - y[c]) * (px - x[c])
            within = (one >= -1e-12) & (two >= -1e-12) & (three >= -1e-12)
            for corner in (a, b, c):  # a cut to a hole passes the same place twice
                within &= (np.abs(px - x[corner]) + np.abs(py - y[corner])) > 1e-9
            ear = not within.any()
        if ear or abs(turn) <= 1e-12:
            if ear:
                found.append((a, b, c))
            del ring[at % len(ring)]
            at, missed = at % len(ring) - 1 if at % len(ring) else 0, 0
        else:
            at, missed = (at + 1) % len(ring), missed + 1
    if len(ring) == 3:
        found.append(tuple(ring))
    return np.array(found, np.int32).reshape(-1, 3)


def _directions(line: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Of every edge, the one to the outside. And of every corner, how it moves when all edges move to the outside by 1."""
    along = np.roll(line, -1, axis=0) - line
    out = np.stack([along[:, 1], -along[:, 0]], -1) / np.maximum(1e-12, np.linalg.norm(along, axis=1, keepdims=True))
    before = np.roll(out, 1, axis=0)
    both = out + before
    return out, both / np.maximum(0.45, (both * out).sum(1, keepdims=True))


@dataclass(frozen=True, eq=False)
class Outline:
    """One outline with its holes, ready to be made as thick as wanted."""

    rings: list[np.ndarray]
    moves: list[tuple[np.ndarray, np.ndarray]]
    flat: np.ndarray  # the points of the front
    cut: np.ndarray  # and its triangles


def outlined(lines: Sequence[np.ndarray], bevel: float) -> list[Outline]:
    found = []
    for outer, holes in islands(lines):
        rings = [outer, *holes]
        moves = [_directions(r) for r in rings]
        inner = [r - m[1] * bevel for r, m in zip(rings, moves)]
        found.append(Outline(rings, moves, np.concatenate(inner), filled(outer, holes)))  # cut before the edges are made round, because thin parts can cross themselves after that
    return found


def thick(lines: Sequence[np.ndarray] | list[Outline], deep: float, bevel: float = 0.0, steps: int = 3, places: tuple[float, float, float, float] | None = None) -> Mesh:
    """Outlines with a front, a back and sides. `bevel` rounds the edges of the front and the back. `places` is the box (left,
    bottom, wide, high) of the picture that is on the front."""
    points, faces, normals, parts, count = [], [], [], [], 0
    if not lines or not isinstance(lines[0], Outline):
        bevel = min(bevel, deep * 0.48)
        lines = outlined(lines, bevel)
    down = min(bevel, deep * 0.48)  # how far the round edge goes down the side

    def add(p, f, n, part):
        nonlocal count
        points.append(p), faces.append(np.asarray(f, np.int32).reshape(-1, 3) + count), normals.append(n), parts.append(np.full(len(p), part, np.float32))
        count += len(p)

    for one in lines:
        rings, moves, flat, cut = one.rings, one.moves, one.flat, one.cut
        for z, way in ((deep / 2, 1), (-deep / 2, -1)):
            add(np.column_stack([flat, np.full(len(flat), z)]), cut if way > 0 else cut[:, ::-1], np.tile((0.0, 0.0, way), (len(flat), 1)), 0 if way > 0 else 1)
        profile = [(0.0, deep / 2, 0.0)] if bevel <= 0 else [(bevel * (1 - math.sin(t)), deep / 2 - down * (1 - math.cos(t)), t) for t in np.linspace(0, math.pi / 2, steps + 1)]
        # each step: how far inside, how high, and how much the side already looks to the outside
        profile = [(a, z, math.pi / 2 if bevel <= 0 else t) for a, z, t in profile]
        profile += [(a, -z, math.pi - t) for a, z, t in reversed(profile)]
        for ring, (out, corner) in zip(rings, moves):
            number = len(ring)
            before = np.roll(out, 1, axis=0)
            soft = (out * before).sum(1) > math.cos(SHARP)
            middle = out + before
            middle /= np.maximum(1e-9, np.linalg.norm(middle, axis=1, keepdims=True))
            first, last = np.where(soft[:, None], middle, out), np.roll(np.where(soft[:, None], middle, before), -1, axis=0)
            levels = [(ring - corner * a, z, t) for a, z, t in profile]
            for (p, pz, pt), (q, qz, qt) in zip(levels, levels[1:]):
                if abs(pz - qz) < 1e-9 and np.allclose(p, q):
                    continue
                after = np.roll(np.arange(number), -1)
                corners = np.concatenate([np.column_stack([r, np.full(number, z)]) for r, z in ((p, pz), (p[after], pz), (q, qz), (q[after], qz))])
                looks = np.concatenate([np.column_stack([d * math.sin(t), np.full(number, math.cos(t))]) for d, t in ((first, pt), (last, pt), (first, qt), (last, qt))])
                k = np.arange(number)
                f = np.concatenate([np.stack([k, k + 2 * number, k + number], -1), np.stack([k + number, k + 2 * number, k + 3 * number], -1)])
                add(corners, f, looks, 1)
    if not points:
        return made(np.zeros((3, 3)), [(0, 1, 2)], np.tile((0.0, 0.0, 1.0), (3, 1)))
    points = np.concatenate(points)
    where = None
    if places:
        left, bottom, wide, high = places
        where = np.stack([(points[:, 0] - left) / wide, 1 - (points[:, 1] - bottom) / high], -1).astype(np.float32)
    return made(points, np.concatenate(faces), np.concatenate(normals), np.concatenate(parts), where)


# Letters


def _outlines(path: QPainterPath) -> list[np.ndarray]:
    """With y up."""
    return [np.array([(p.x(), -p.y()) for p in shape][:-1]) for shape in path.simplified().toSubpathPolygons() if len(shape) > 3]


def _font(family: str) -> QFont:
    name, weight = font_of(family)
    made = QFont(name)
    made.setPixelSize(EM)
    made.setWeight(weight)
    made.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return made


@lru_cache(maxsize=400)
def _glyph(char: str, family: str, round_edges: float) -> list[Outline]:
    """One letter with its middle at 0, in units of the height of a line."""
    font = _font(family)
    path = QPainterPath()
    path.addText(QPointF(-QFontMetricsF(font).horizontalAdvance(char) / 2, 0), font, char)
    lines = [cv2.approxPolyDP(np.float32(l).reshape(-1, 1, 2), 0.22, True).reshape(-1, 2) for l in _outlines(path)]
    return outlined([l / EM for l in lines if len(l) >= 3], round_edges)


@dataclass(frozen=True, eq=False)
class Letter:
    mesh: Mesh  # its middle from side to side is at 0, and the foot of the line at y = 0
    x: float  # where its middle is
    y: float  # where its line is
    line: int
    number: int  # among all letters


@lru_cache(maxsize=32)
def letters(text: str, family: str, deep: float, round_edges: float) -> tuple[Letter, ...]:
    """Every letter as a shape of its own, in units of the height of a line. The middle of all is at 0."""
    font = _font(family)
    sizes = QFontMetricsF(font)
    found, rows = [], text.split("\n")
    tall = sizes.capHeight() or EM * 0.7
    for row, words in enumerate(rows):
        words = words.strip()
        wide, x = sizes.horizontalAdvance(words), 0.0
        for place, char in enumerate(words):
            along = sizes.horizontalAdvance(words[: place + 1]) - x
            if not char.isspace():
                shape = thick(_glyph(char, family, round_edges), deep, round_edges)
                y = ((len(rows) - 1) / 2 - row) * 1.08 - tall / EM / 2
                found.append(Letter(shape, (x + along / 2 - wide / 2) / EM, y, row, len(found)))
            x += along
    return tuple(found)


def spread(parts: Sequence[Letter]) -> tuple[float, float]:
    """How wide and how high all of them are together."""
    if not parts:
        return 1.0, 1.0
    left = min(p.x + p.mesh.points[:, 0].min() for p in parts)
    right = max(p.x + p.mesh.points[:, 0].max() for p in parts)
    low = min(p.y + p.mesh.points[:, 1].min() for p in parts)
    top = max(p.y + p.mesh.points[:, 1].max() for p in parts)
    return max(0.05, 2 * max(-left, right)), max(0.05, 2 * max(-low, top))


# Shapes


def _around(profile: Sequence[tuple[float, float]], steps: int = 64, sharp: bool = False) -> Mesh:
    """A line (how far from the middle, how high), from the top to the bottom, turned around the y axis."""
    line = np.array(profile, np.float64)
    turn = np.linspace(0, 2 * math.pi, steps + 1)
    along = np.diff(line, axis=0)
    out = np.stack([-along[:, 1], along[:, 0]], -1)
    out /= np.maximum(1e-9, np.linalg.norm(out, axis=1, keepdims=True))
    points, normals, faces = [], [], []
    for n, (a, b) in enumerate(zip(line, line[1:])):
        before = out[n] if n == 0 or sharp or out[n] @ out[n - 1] < math.cos(SHARP) else out[n] + out[n - 1]
        after = out[n] if n == len(out) - 1 or sharp or out[n] @ out[n + 1] < math.cos(SHARP) else out[n] + out[n + 1]
        start = len(points) * (steps + 1)
        for (far, y), look in ((a, before), (b, after)):
            look = look / max(1e-9, np.linalg.norm(look))
            points.append(np.stack([far * np.sin(turn), np.full_like(turn, y), far * np.cos(turn)], -1))
            normals.append(np.stack([look[0] * np.sin(turn), np.full_like(turn, look[1]), look[0] * np.cos(turn)], -1))
        k = np.arange(steps) + start
        faces += [np.stack([k, k + steps + 1, k + 1], -1), np.stack([k + 1, k + steps + 1, k + steps + 2], -1)]
    return made(np.concatenate(points), np.concatenate(faces), np.concatenate(normals))


def ball(steps: int = 48) -> Mesh:
    turn = np.linspace(0, math.pi, steps // 2 + 1)
    return _around([(0.5 * math.sin(t), 0.5 * math.cos(t)) for t in turn], steps)


def capsule(steps: int = 40) -> Mesh:
    turn = np.linspace(0, math.pi / 2, steps // 4 + 1)
    top = [(0.22 * math.sin(t), 0.28 + 0.22 * math.cos(t)) for t in turn]
    return _around([*top, *((x, -y) for x, y in reversed(top))], steps)


def ring(thick_: float = 0.15, steps: int = 72, across: int = 28) -> Mesh:
    turn = np.linspace(0, 2 * math.pi, across + 1)
    return moved(_around([(0.5 - thick_ + thick_ * math.sin(t), thick_ * math.cos(t)) for t in turn], steps))


def tipped(mesh: Mesh) -> Mesh:
    """What stood upright now looks at us."""
    to = np.float32(((1, 0, 0), (0, 0, -1), (0, 1, 0)))
    return Mesh(mesh.points @ to.T, mesh.faces, mesh.normals @ to.T, mesh.parts, mesh.places, mesh.colors, mesh.texture)


def coin(deep: float = 0.09, steps: int = 72) -> Mesh:
    """With a rim around it."""
    h, r = deep / 2, 0.5
    line = [(0.0, h * 0.72), (r * 0.84, h * 0.72), (r * 0.87, h), (r * 0.97, h), (r, h * 0.7), (r, -h * 0.7), (r * 0.97, -h), (r * 0.87, -h), (r * 0.84, -h * 0.72), (0.0, -h * 0.72)]
    return tipped(_around(line, steps))


def cone(steps: int = 56) -> Mesh:
    return _around([(0.0, 0.5), (0.42, -0.46), (0.40, -0.5), (0.0, -0.5)], steps)


def gem() -> Mesh:
    """A cut diamond: flat sides with sharp edges."""
    line, sides = [(0.27, 0.27), (0.5, 0.1), (0.0, -0.5)], 8
    points, faces = [(0.0, 0.27, 0.0)], []
    for row, (far, y) in enumerate(line[:2]):
        points += [(far * math.sin(2 * math.pi * (n + 0.5 * row) / sides), y, far * math.cos(2 * math.pi * (n + 0.5 * row) / sides)) for n in range(sides)]
    points.append((0.0, -0.5, 0.0))
    top, girdle, foot = 1, 1 + sides, 1 + 2 * sides
    for n in range(sides):
        m = (n + 1) % sides
        faces += [(0, top + n, top + m), (top + n, girdle + n, top + m), (top + m, girdle + n, girdle + m), (girdle + n, foot, girdle + m)]
    p, f = with_corners(np.float32(points), np.int32(faces))
    return made(p, f)


def pyramid() -> Mesh:
    points = np.float32([(0, 0.45, 0), *((x * 0.5, -0.4, z * 0.5) for x, z in ((-1, 1), (1, 1), (1, -1), (-1, -1)))])
    faces = np.int32([(0, 1, 2), (0, 2, 3), (0, 3, 4), (0, 4, 1), (1, 3, 2), (1, 4, 3)])
    return made(*with_corners(points, faces))


def _oval(n: int = 60) -> np.ndarray:
    t = np.linspace(0, 2 * math.pi, n, endpoint=False)
    return np.stack([np.cos(t), np.sin(t)], -1)


def _rounded(line: np.ndarray, far: float, steps: int = 5) -> np.ndarray:
    """An outline with round corners."""
    before, after, done = np.roll(line, 1, axis=0), np.roll(line, -1, axis=0), []
    for a, b, c in zip(before, line, after):
        one, two = (a - b) / np.linalg.norm(a - b), (c - b) / np.linalg.norm(c - b)
        start, end = b + one * min(far, np.linalg.norm(a - b) * 0.48), b + two * min(far, np.linalg.norm(c - b) * 0.48)
        done += [(1 - t) ** 2 * start + 2 * t * (1 - t) * b + t * t * end for t in np.linspace(0, 1, steps)]
    return np.array(done)


def box_line(wide: float, high: float, corner: float = 0.0) -> np.ndarray:
    line = np.array([(-wide / 2, -high / 2), (wide / 2, -high / 2), (wide / 2, high / 2), (-wide / 2, high / 2)])
    return _rounded(line, corner, 8) if corner > 0 else line


def _star(points: int = 5, inner: float = 0.46) -> np.ndarray:
    turn = np.arange(points * 2) * math.pi / points + math.pi / 2
    far = np.where(np.arange(points * 2) % 2, inner, 1.0) * 0.5
    return np.stack([np.cos(turn) * far, np.sin(turn) * far], -1)


def _heart() -> np.ndarray:
    """Two round halves that meet in a point."""
    t = np.linspace(0, 1, 26)[:, None]
    foot, a, b, middle = (np.array(q) for q in ((0.0, -0.46), (0.86, 0.02), (0.44, 0.74), (0.0, 0.26)))
    right = (1 - t) ** 3 * foot + 3 * t * (1 - t) ** 2 * a + 3 * t * t * (1 - t) * b + t**3 * middle
    return np.concatenate([right, right[-2:0:-1] * (-1, 1)])


def _arrow() -> np.ndarray:
    return np.array([(-0.5, 0.15), (0.05, 0.15), (0.05, 0.36), (0.5, 0.0), (0.05, -0.36), (0.05, -0.15), (-0.5, -0.15)])


def _bolt() -> np.ndarray:
    return np.array([(0.2, 0.5), (-0.02, 0.5), (-0.3, -0.04), (-0.06, -0.04), (-0.16, -0.5), (0.3, 0.12), (0.05, 0.12)])


def _check() -> np.ndarray:
    return np.array([(-0.5, 0.0), (-0.36, 0.14), (-0.14, -0.08), (0.36, 0.42), (0.5, 0.28), (-0.14, -0.36)])


def _plus() -> np.ndarray:
    a, b = 0.17, 0.5
    return np.array([(-a, b), (-a, a), (-b, a), (-b, -a), (-a, -a), (-a, -b), (a, -b), (a, -a), (b, -a), (b, a), (a, a), (a, b)])


def _bubble() -> np.ndarray:
    return np.array([(-0.42, 0.36), (-0.5, 0.28), (-0.5, -0.12), (-0.42, -0.2), (-0.26, -0.2), (-0.3, -0.42), (-0.04, -0.2), (0.42, -0.2), (0.5, -0.12), (0.5, 0.28), (0.42, 0.36)])


def _play() -> np.ndarray:
    return np.array([(-0.34, 0.46), (0.48, 0.0), (-0.34, -0.46)])


SHAPES = {
    "cube": "Cube", "ball": "Ball", "ring": "Ring", "star": "Star", "heart": "Heart", "gem": "Diamond", "coin": "Coin", "bolt": "Lightning", "arrow": "Arrow", "check": "Check mark",
    "plus": "Plus", "bubble": "Speech bubble", "play": "Play button", "pyramid": "Pyramid", "cone": "Cone", "capsule": "Capsule",
}  # fmt: skip


@lru_cache(maxsize=40)
def shape(name: str, coarse: bool = False) -> Mesh:
    """One of `SHAPES`. `coarse` has fewer sides, for many small ones."""
    outline = {"star": _star, "heart": _heart, "arrow": _arrow, "bolt": _bolt, "check": _check, "plus": _plus, "bubble": _bubble, "play": _play}.get(name)
    if outline:
        line = outline()
        return thick([line[:: 2 if coarse and len(line) > 60 else 1]], 0.24, 0.035, 1 if coarse else 4)
    if name == "cube":
        return thick([box_line(0.74, 0.74, 0.1)], 0.74, 0.045, 2 if coarse else 5)
    if name == "ball":
        return ball(24 if coarse else 64)
    if name == "ring":
        return tipped(ring(steps=32 if coarse else 96, across=14 if coarse else 36))
    if name == "coin":
        return coin(steps=32 if coarse else 96)
    return {"gem": gem, "pyramid": pyramid, "cone": cone, "capsule": capsule}.get(name, gem)()


def from_picture(there: np.ndarray, deep: float, round_edges: float) -> Mesh:
    """The outline of what is solid in a picture, made thick. The picture itself is on the front. Its longer side is 1."""
    high, wide = there.shape
    by = 640 / max(high, wide)
    small = cv2.resize(there, (max(2, round(wide * by)), max(2, round(high * by))), interpolation=cv2.INTER_AREA)
    small = cv2.copyMakeBorder(cv2.GaussianBlur(small, (0, 0), 1.1), 2, 2, 2, 2, cv2.BORDER_CONSTANT, value=0)
    found, _ = cv2.findContours((small > 110).astype(np.uint8), cv2.RETR_CCOMP, cv2.CHAIN_APPROX_NONE)
    lines = []
    for line in sorted(found, key=len, reverse=True)[:120]:
        if cv2.contourArea(line) < 30:
            continue
        line = cv2.approxPolyDP(line, 0.9, True).reshape(-1, 2).astype(np.float64)
        if len(line) >= 3:
            lines.append(np.stack([(line[:, 0] - 1.5) / by / wide - 0.5, 0.5 - (line[:, 1] - 1.5) / by / high], -1) * (wide, high) / max(high, wide))
    a, b = wide / max(high, wide), high / max(high, wide)
    return thick(lines, deep, round_edges, places=(-a / 2, -b / 2, a, b))
