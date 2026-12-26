"""Draws a piece of the world: sea, land with its mountains, and borders. Quick enough for every picture of a flight."""

from dataclasses import dataclass
from functools import lru_cache

import cv2
import numpy as np

from .atlas import FOLDER, down, outlines

FLAT = 206  # the grey of flat land in the pictures of the mountains
ROWS, COLUMNS, SIDE = 4, 8, 2025  # the large picture of the mountains is in tiles
SMALL_WIDE, LARGE_WIDE = 4096, 16200
CLOSE = 34.0  # degrees across: closer than this the finer outlines of the provinces are used
SHIFT = 4


@dataclass(frozen=True)
class Look:
    """The colors of a map, as blue, green, red."""

    sea: tuple[int, int, int]
    shore: tuple[int, int, int]  # the sea near land
    land: tuple[int, int, int]
    border: tuple[int, int, int]
    hills: float  # how much of the mountains is seen
    paper: float = 0.0  # stains and fibers


def _rgb(color: str) -> tuple[int, int, int]:
    return int(color[5:7], 16), int(color[3:5], 16), int(color[1:3], 16)


LOOKS = {
    "night": Look(_rgb("#0B1D22"), _rgb("#17363B"), _rgb("#35534A"), _rgb("#0F2428"), 1.15),
    "blue": Look(_rgb("#2A5B86"), _rgb("#5E93B8"), _rgb("#D9DDD8"), _rgb("#8C99A0"), 1.0),
    "light": Look(_rgb("#DDE3E6"), _rgb("#EEF1F2"), _rgb("#FBFBF8"), _rgb("#B4BCC0"), 0.9),
    "paper": Look(_rgb("#CDB98C"), _rgb("#B9A270"), _rgb("#E9DBB4"), _rgb("#8A7348"), 0.95, 1.0),
    "dark": Look(_rgb("#101216"), _rgb("#1B1E25"), _rgb("#363B45"), _rgb("#15181D"), 1.0),
}


@dataclass(frozen=True)
class Camera:
    """Where it looks. `high` is a height on the map (see `atlas.up`), `across` how many degrees the picture is wide."""

    lon: float
    high: float
    across: float

    def scale(self, wide: int) -> float:
        return wide / self.across

    def on(self, lon, high, wide: int, tall: int):
        """The pixel of a place."""
        by = self.scale(wide)
        return (lon - self.lon) * by + wide / 2, tall / 2 - (high - self.high) * by


@lru_cache(maxsize=1)
def _small() -> np.ndarray:
    return _read("hills.jpg")


@lru_cache(maxsize=10)
def _tile(row: int, column: int) -> np.ndarray:
    return _read(f"hills_{row}_{column}.jpg")


def _read(name: str) -> np.ndarray:
    return cv2.imdecode(np.frombuffer((FOLDER / name).read_bytes(), np.uint8), cv2.IMREAD_GRAYSCALE)


@lru_cache(maxsize=2)
def _patch(top: int, bottom: int, left: int, right: int) -> np.ndarray:
    """Some tiles beside each other. Columns can go around the world."""
    return np.vstack([np.hstack([_tile(row, column % COLUMNS) for column in range(left, right + 1)]) for row in range(top, bottom + 1)])


def _hills(camera: Camera, wide: int, tall: int) -> np.ndarray:
    """How the light falls on the mountains; 206 is flat."""
    by = camera.scale(wide)
    lons = camera.lon + (np.arange(wide) + 0.5 - wide / 2) / by
    lats = down(camera.high - (np.arange(tall) + 0.5 - tall / 2) / by)
    fine = max(0.0, min(1.0, (by - 13) / 8))  # the large picture comes in softly
    parts = []
    if fine < 1:
        size = SMALL_WIDE / 360
        x, y = (lons + 180) * size - 0.5, (90 - lats) * size - 0.5
        parts.append((1 - fine, cv2.remap(_small(), *_grid(x, y), cv2.INTER_LINEAR, borderMode=cv2.BORDER_WRAP)))
    if fine > 0:
        size = LARGE_WIDE / 360
        x, y = (lons + 180) * size - 0.5, np.clip((90 - lats) * size - 0.5, 0, LARGE_WIDE // 2 - 1)
        top, bottom = (int(np.clip(v // SIDE, 0, ROWS - 1)) for v in (y.min() - 2, y.max() + 2))
        left, right = int((x.min() - 2) // SIDE), int((x.max() + 2) // SIDE)
        patch = _patch(top, bottom, left, right)
        parts.append((fine, cv2.remap(patch, *_grid(x - left * SIDE, y - top * SIDE), cv2.INTER_CUBIC if by > 60 else cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)))
    return parts[0][1] if len(parts) == 1 else cv2.addWeighted(parts[0][1], parts[0][0], parts[1][1], parts[1][0], 0)


def _grid(x: np.ndarray, y: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    return np.repeat(x.astype(np.float32)[None], len(y), 0), np.repeat(y.astype(np.float32)[:, None], len(x), 1)


def shapes(which: str, camera: Camera, wide: int, tall: int, owners=None) -> list[np.ndarray]:
    """The rings in the picture, as points for OpenCV with `SHIFT` more bits."""
    every, by = outlines(which), camera.scale(wide)
    left, right, low, high = camera.lon - camera.across / 2, camera.lon + camera.across / 2, camera.high - tall / 2 / by, camera.high + tall / 2 / by
    b, found = every.boxes, []
    mine = np.ones(len(b), bool) if owners is None else np.isin(every.owners, np.asarray(list(owners), int))
    large = np.maximum(b[:, 2] - b[:, 0], b[:, 3] - b[:, 1]) * by > (0.7 if owners is None else 0.2)  # smaller ones are not seen
    for turn in (-360, 0, 360):
        seen = np.flatnonzero(mine & large & (b[:, 0] + turn < right) & (b[:, 2] + turn > left) & (b[:, 1] < high) & (b[:, 3] > low))
        if len(seen):
            long = every.starts[seen + 1] - every.starts[seen]
            ends = np.cumsum(long)
            points = every.points[np.arange(ends[-1]) + np.repeat(every.starts[seen] - ends + long, long)]  # of all of them at once
            points = (points - np.array([camera.lon - turn, camera.high], np.float32)) * np.array([by, -by], np.float32) + np.array([wide / 2, tall / 2], np.float32)
            found += np.split(np.round(points * (1 << SHIFT)).astype(np.int32), ends[:-1])
    return found


def filled(rings: list[np.ndarray], wide: int, tall: int) -> np.ndarray:
    mask = np.zeros((tall, wide), np.uint8)
    if rings:
        cv2.fillPoly(mask, rings, 255, cv2.LINE_AA, SHIFT)
    return mask


def lines(rings: list[np.ndarray], wide: int, tall: int, thick: float) -> np.ndarray:
    mask = np.zeros((tall, wide), np.uint8)
    if rings:
        cv2.polylines(mask, rings, True, 255, max(1, round(thick)), cv2.LINE_AA, SHIFT)
    return cv2.convertScaleAbs(mask, alpha=thick) if thick < 1 else mask


def _between(one: tuple[int, int, int], other: tuple[int, int, int], mask: np.ndarray) -> np.ndarray:
    """A picture that goes from one color to another where the mask is."""
    share = np.arange(256, dtype=np.float32)[:, None] / 255
    table = np.array(one, np.float32) * (1 - share) + np.array(other, np.float32) * share
    return cv2.LUT(cv2.merge([mask] * 3), np.round(table).astype(np.uint8)[None])


def _over(picture: np.ndarray, page: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """A picture over another one, where the mask is."""
    much = cv2.merge([mask] * 3)
    return cv2.add(cv2.multiply(picture, cv2.bitwise_not(much), scale=1 / 255), cv2.multiply(page, much, scale=1 / 255))


def _only(picture: np.ndarray, color: tuple[int, int, int], mask: np.ndarray) -> np.ndarray:
    """One color over a part of the picture. Only the box around the mask is touched, in the picture itself."""
    x, y, wide, high = cv2.boundingRect(mask)
    if wide and high:
        part = picture[y : y + high, x : x + wide]
        page = np.empty_like(part)
        page[:] = color
        part[:] = _over(part, page, mask[y : y + high, x : x + wide])
    return picture


@lru_cache(maxsize=3)
def _grains(wide: int, tall: int) -> tuple[np.ndarray, np.ndarray]:
    """A very fine unrest, so a dark sea has no visible steps."""
    noise = np.random.default_rng(7).integers(-2, 3, (tall, wide), np.int8)
    return cv2.merge([np.maximum(noise, 0).astype(np.uint8)] * 3), cv2.merge([np.maximum(-noise, 0).astype(np.uint8)] * 3)


def _area(which: str, owners: tuple[int, ...], much: float, camera: Camera, wide: int, tall: int) -> np.ndarray:
    own = shapes(which, camera, wide, tall, owners)
    return cv2.convertScaleAbs(cv2.max(filled(own, wide, tall), lines(own, wide, tall, 1)), alpha=min(1.0, much))


def draw(camera: Camera, wide: int, tall: int, look: Look, areas: list[tuple[str, tuple[int, ...], tuple[int, int, int], float]] = (), borders: float = 1.0) -> np.ndarray:
    """The map. `areas` are countries or provinces with a color of their own, and how much of it there is."""
    side, close = min(wide, tall), camera.across * min(1.0, tall / wide) < CLOSE
    land = shapes("provinces" if close else "countries", camera, wide, tall)
    mask = filled(land, wide, tall)
    mask = cv2.max(mask, lines(land, wide, tall, 1))  # no gaps between neighbours
    by = max(2, side // 90)
    small = cv2.resize(mask, (max(8, wide // by), max(8, tall // by)), interpolation=cv2.INTER_AREA)
    near = cv2.resize(cv2.addWeighted(cv2.GaussianBlur(small, (0, 0), 3.2), 0.9, cv2.GaussianBlur(small, (0, 0), 9), 0.9, 0), (wide, tall), interpolation=cv2.INTER_LINEAR)
    sea = _between(look.sea, look.shore, near)
    own = [(color, _area(which, owners, much, camera, wide, tall)) for which, owners, color, much in areas if much > 0.003]
    ground = _between(look.land, *own[0]) if own else np.full_like(sea, look.land)
    for color, one in own[1:]:
        _only(ground, color, one)
    table = np.clip(255 * (np.arange(256) / FLAT) ** (1.5 * look.hills) * 0.78, 0, 255).astype(np.uint8)
    light = cv2.LUT(_hills(camera, wide, tall), table)
    edge = side / 900
    if borders > 0:  # they are darker land, also where it has a color
        dark = borders * (1 - sum(look.border) / sum(look.land))
        if close:
            light = cv2.multiply(light, cv2.LUT(lines(land, wide, tall, max(0.5, 0.8 * edge)), np.round(255 - np.arange(256) * 0.4 * dark).astype(np.uint8)), scale=1 / 255)
            land = shapes("countries", camera, wide, tall)
        line = lines(land, wide, tall, max(0.7, 1.3 * edge))
        light = cv2.multiply(light, cv2.LUT(line, np.round(255 - np.arange(256) * 0.9 * dark).astype(np.uint8)), scale=1 / 255)
    ground = cv2.multiply(ground, cv2.merge([light] * 3), scale=1 / (255 * 0.78))
    more, less = _grains(wide, tall)
    return cv2.subtract(cv2.add(_over(sea, ground, mask), more), less)


def fit(box: tuple[float, float, float, float], wide: int, tall: int, room: float = 1.35, least: float = 3.5) -> Camera:
    """Looks at a box (degrees: left, bottom, right, top) with some room around it."""
    from .atlas import up

    left, low, right, high = box[0], float(up(box[1])), box[2], float(up(box[3]))
    across = max((right - left) * room, (high - low) * room * wide / tall, least * max(1.0, wide / tall))
    return Camera((left + right) / 2, (low + high) / 2, across)


def between(a: Camera, b: Camera, share: float) -> Camera:
    """On the way from one to the other: as quick for the eye when it is close as when it is far."""
    across = a.across * (b.across / a.across) ** share
    turn = b.lon - a.lon
    turn -= 360 * round(turn / 360)
    gone = share if abs(a.across - b.across) < 1e-3 * a.across else (a.across - across) / (a.across - b.across)  # so the goal stays in its place while the camera comes closer
    return Camera(a.lon + turn * gone, a.high + (b.high - a.high) * gone, across)


def inside(camera: Camera, wide: int, tall: int) -> Camera:
    """Never beyond the ends of the map."""
    from .atlas import TOP, up

    most = float(up(TOP)) * 0.93
    across = min(camera.across, 360.0, 2 * most * wide / tall)
    half = across * tall / wide / 2
    return Camera(camera.lon, min(max(camera.high, -most + half), most - half), across)
