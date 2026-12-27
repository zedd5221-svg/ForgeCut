"""What the effects are made with. Pictures are blue, green, red, with 8 bits each. Nothing here changes the picture it gets.

Every size is a share of the picture and every chance comes from `dice`, so the small preview and the large
export show the same thing.
"""

import math
from collections.abc import Callable
from functools import lru_cache

import cv2
import numpy as np

REFLECT, BLACK = cv2.BORDER_REFLECT_101, cv2.BORDER_CONSTANT


def unit(p: np.ndarray) -> int:
    """The short side."""
    return min(p.shape[:2])


def between(low: float, high: float, share: float) -> float:
    return low + (high - low) * share


def pace(low: float, high: float, share: float) -> float:
    """Like `between`, but every step makes it the same number of times faster."""
    return low * (high / low) ** share


def dice(seed: int, step: int = 0, salt: int = 0) -> np.random.Generator:
    return np.random.default_rng((seed, max(0, int(step)), salt))


def smooth(share: float) -> float:
    share = min(1.0, max(0.0, share))
    return share * share * (3 - 2 * share)


def wobble(at: float, rate: float, seed: int = 0, salt: int = 0) -> float:
    """Moves without a pattern between -1 and 1, about `rate` times in a second."""
    turns = dice(seed, salt, 91).uniform(0, 2 * math.pi, 4)
    angle = 2 * math.pi * rate * at
    return (math.sin(angle + turns[0]) + 0.7 * math.sin(angle * 1.71 + turns[1]) + 0.5 * math.sin(angle * 2.63 + turns[2]) + 0.3 * math.sin(angle * 0.47 + turns[3])) / 2.1


def bgr(color: str) -> tuple[int, int, int]:
    return int(color[5:7], 16), int(color[3:5], 16), int(color[1:3], 16)


# Putting pictures together


def mix(a: np.ndarray, b: np.ndarray, share: float) -> np.ndarray:
    """This much of `b`."""
    if share <= 0:
        return a
    return b if share >= 1 else cv2.addWeighted(a, 1 - share, b, share, 0)


def tint(p: np.ndarray, color: str, share: float) -> np.ndarray:
    """This much of one color over it."""
    b, g, r = (c * share for c in bgr(color))
    return cv2.convertScaleAbs(p, alpha=1 - share) if not (b or g or r) else cv2.add(cv2.convertScaleAbs(p, alpha=1 - share), (b, g, r, 0))


def screen(p: np.ndarray, light: np.ndarray) -> np.ndarray:
    """Light on top of it: it only gets brighter."""
    return cv2.add(p, cv2.multiply(light, cv2.bitwise_not(p), scale=1 / 255))


def times(p: np.ndarray, mask: np.ndarray) -> np.ndarray:
    return cv2.multiply(p, mask if mask.ndim == 3 else cv2.merge([mask] * 3), scale=1 / 255)


def masked(a: np.ndarray, b: np.ndarray, mask: np.ndarray) -> np.ndarray:
    """`b` where the mask is white, `a` where it is black."""
    three = cv2.merge([mask] * 3)
    return cv2.add(cv2.multiply(b, three, scale=1 / 255), cv2.multiply(a, cv2.bitwise_not(three), scale=1 / 255))


def painted(mask: np.ndarray, color: str) -> np.ndarray:
    """One color, as bright as the mask."""
    return cv2.merge([cv2.convertScaleAbs(mask, alpha=c / 255) for c in bgr(color)])


def inked(p: np.ndarray, mask: np.ndarray, color: str, share: float = 1.0) -> np.ndarray:
    """One color, as solid as the mask."""
    if share < 1:
        mask = cv2.convertScaleAbs(mask, alpha=share)
    return cv2.add(times(p, cv2.bitwise_not(mask)), painted(mask, color))


def solid(p: np.ndarray, color: str) -> np.ndarray:
    new = np.empty_like(p)
    new[0] = bgr(color)
    new[1:] = new[0]  # row by row is ten times quicker
    return new


def grey(p: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(p, cv2.COLOR_BGR2GRAY)


def three(mask: np.ndarray) -> np.ndarray:
    return cv2.cvtColor(mask, cv2.COLOR_GRAY2BGR)


def saturated(p: np.ndarray, much: float) -> np.ndarray:
    """0 is grey, 1 is as it was."""
    return cv2.addWeighted(p, much, three(grey(p)), 1 - much, 0)


def contrast(p: np.ndarray, much: float, light: float = 0) -> np.ndarray:
    """1 is as it was. The middle grey stays, plus `light`."""
    steps = np.arange(256, dtype=np.float32)
    return cv2.LUT(p, np.clip((steps - 128) * much + 128 + light, 0, 255).astype(np.uint8))


@lru_cache(maxsize=64)
def _ramp(dark: str, light: str, middle: str) -> np.ndarray:
    points = [bgr(c) for c in (dark, *([middle] if middle else []), light)]
    at = np.linspace(0, 255, len(points))
    return np.stack([np.interp(np.arange(256), at, [p[n] for p in points]) for n in range(3)], axis=-1).round().astype(np.uint8).reshape(256, 1, 3)


def two_colors(light: np.ndarray, dark_color: str, light_color: str, middle: str = "") -> np.ndarray:
    """A grey picture in shades from one color to another."""
    return cv2.LUT(three(light), _ramp(dark_color, light_color, middle))


# Blur


def soft(p: np.ndarray, much: float) -> np.ndarray:
    """`much` in pixels. A strong blur is done in a small picture, where it is quick."""
    if much < 0.3:
        return p
    by = 1
    while much / by > 5:
        by *= 2
    if by == 1:
        return cv2.GaussianBlur(p, (0, 0), much, borderType=cv2.BORDER_REPLICATE)
    high, wide = p.shape[:2]
    small = cv2.resize(p, (max(2, round(wide / by)), max(2, round(high / by))), interpolation=cv2.INTER_AREA)
    small = cv2.GaussianBlur(small, (0, 0), much / by, borderType=cv2.BORDER_REPLICATE)
    return cv2.resize(small, (wide, high), interpolation=cv2.INTER_CUBIC if by < 4 else cv2.INTER_LINEAR)


def streaked(p: np.ndarray, x: float, y: float, much: float, turn: float = 0.0, steps: int = 4) -> np.ndarray:
    """Blurred away from a point, like a quick zoom, or around it by `turn` degrees. In half the size: the streaks hide that."""
    if much < 0.004 and abs(turn) < 0.2:
        return p
    high, wide = p.shape[:2]
    out = cv2.resize(p, (max(2, wide // 2), max(2, high // 2)), interpolation=cv2.INTER_AREA)
    middle = x * out.shape[1], y * out.shape[0]
    for step in range(steps):  # every time twice as many pictures
        part = 0.5 ** (step + 1)
        moved = cv2.warpAffine(out, cv2.getRotationMatrix2D(middle, turn * part, 1 + much * part), out.shape[1::-1], flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        out = cv2.addWeighted(out, 0.5, moved, 0.5, 0)
    return cv2.resize(out, (wide, high), interpolation=cv2.INTER_LINEAR)


def dragged(p: np.ndarray, angle: float, long: float) -> np.ndarray:
    """Blurred in one direction, over so many pixels."""
    if long < 1:
        return p
    x, y = math.cos(math.radians(angle)) * long, math.sin(math.radians(angle)) * long
    if abs(y) < 0.5:
        return cv2.blur(p, (max(1, round(abs(x))), 1), borderType=cv2.BORDER_REPLICATE)
    if abs(x) < 0.5:
        return cv2.blur(p, (1, max(1, round(abs(y)))), borderType=cv2.BORDER_REPLICATE)
    size = 2 * math.ceil(max(abs(x), abs(y)) / 2) + 1
    line = np.zeros((size, size), np.float32)
    c = size / 2 - 0.5
    cv2.line(line, (round((c - x / 2) * 16), round((c - y / 2) * 16)), (round((c + x / 2) * 16), round((c + y / 2) * 16)), 1.0, 1, cv2.LINE_AA, 4)
    return cv2.filter2D(p, -1, line / line.sum(), borderType=cv2.BORDER_REPLICATE)


# Moving the picture


def view(p: np.ndarray, zoom: float = 1.0, turn: float = 0.0, x: float = 0.0, y: float = 0.0, middle: tuple[float, float] = (0.5, 0.5), border: int = REFLECT) -> np.ndarray:
    """Through a camera that comes closer, turns (in degrees) and moves (in pixels)."""
    high, wide = p.shape[:2]
    to = cv2.getRotationMatrix2D((middle[0] * wide, middle[1] * high), turn, zoom)
    to[0, 2] += x
    to[1, 2] += y
    return cv2.warpAffine(p, to, (wide, high), flags=cv2.INTER_LINEAR, borderMode=border)


def covering(p: np.ndarray, turn: float) -> float:
    """How close the camera has to be, so that no edge is seen when it is turned."""
    high, wide = p.shape[:2]
    angle = math.radians(abs(turn))
    return math.cos(angle) + math.sin(angle) * max(wide / high, high / wide)


def shifted(p: np.ndarray, x: float, y: float, border: int = REFLECT) -> np.ndarray:
    return cv2.warpAffine(p, np.float32([[1, 0, x], [0, 1, y]]), p.shape[1::-1], flags=cv2.INTER_LINEAR, borderMode=border)


@lru_cache(maxsize=4)
def grid(high: int, wide: int) -> tuple[np.ndarray, np.ndarray]:
    """The place of every pixel."""
    x, y = np.meshgrid(np.arange(wide, dtype=np.float32), np.arange(high, dtype=np.float32))
    return x, y


def byte(share: np.ndarray, times: float = 1.0, plus: float = 0.0) -> np.ndarray:
    """A pattern from 0 to 1 as a mask: every place times this, and more. Much quicker than with numpy."""
    return cv2.addWeighted(np.ascontiguousarray(share, np.float32), 255 * times, _nothing(*share.shape), 0, 255 * plus, dtype=cv2.CV_8U)


@lru_cache(maxsize=4)
def _nothing(high: int, wide: int) -> np.ndarray:
    return np.zeros((high, wide), np.float32)


def looked_up(mask: np.ndarray, what: Callable[[np.ndarray], np.ndarray]) -> np.ndarray:
    """What this makes of every value from 0 to 1, for a whole mask at once."""
    return cv2.LUT(mask, np.clip(what(np.arange(256, dtype=np.float32) / 255) * 255, 0, 255).astype(np.uint8))


def slope(high: int, wide: int, angle: float, by: float = 1.0) -> np.ndarray:
    """How far every pixel is in this direction (in degrees) from the middle, in units, times `by`."""
    x, y = grid(high, wide)
    a, b = (f(math.radians(angle)) * by / min(high, wide) for f in (math.cos, math.sin))
    return cv2.addWeighted(x, a, y, b, -a * (wide / 2 - 0.5) - b * (high / 2 - 0.5))


COARSE = 96  # places on the long side; enough for a soft wave


@lru_cache(maxsize=4)
def coarse(high: int, wide: int, most: int = COARSE) -> tuple[np.ndarray, np.ndarray]:
    """A few places all over the picture, in units of its short side, from its middle."""
    by, side = max(high, wide), min(high, wide)
    rows, columns = max(2, round(most * high / by)), max(2, round(most * wide / by))
    x = ((np.arange(columns, dtype=np.float32) + 0.5) / columns - 0.5) * wide / side
    y = ((np.arange(rows, dtype=np.float32) + 0.5) / rows - 0.5) * high / side
    return np.meshgrid(x, y)


def bent(p: np.ndarray, x: np.ndarray, y: np.ndarray, border: int = REFLECT) -> np.ndarray:
    """Every pixel comes from this far away, in units. `x` and `y` can be small, such as those of `coarse`."""
    high, wide = p.shape[:2]
    a, b = grid(high, wide)
    far = [cv2.add(place, cv2.resize(np.ascontiguousarray(move, np.float32), (wide, high), interpolation=cv2.INTER_LINEAR) * unit(p)) for place, move in ((a, x), (b, y))]
    return cv2.remap(p, *far, cv2.INTER_LINEAR, borderMode=border)


def rows_moved(p: np.ndarray, by: np.ndarray, border: int = REFLECT) -> np.ndarray:
    """Every row to the side. `by` has a number for some or all rows, in units."""
    high, wide = p.shape[:2]
    x, y = grid(high, wide)
    move = cv2.resize(by.astype(np.float32).reshape(-1, 1), (1, high), interpolation=cv2.INTER_NEAREST) * unit(p)
    return cv2.remap(p, x - move, y, cv2.INTER_LINEAR, borderMode=border)


def pushed(p: np.ndarray, top: int, bottom: int, by: int) -> None:
    """These rows to the side, in the picture itself. What goes out on one side comes in on the other."""
    p[top:bottom] = np.roll(p[top:bottom], by, axis=1)


# Patterns


def specks(p: np.ndarray, seed: int, step: int, across: float) -> np.ndarray:
    """Another noise for every step, with so many grains on the short side."""
    high, wide = p.shape[:2]
    by = unit(p) / max(4.0, across)
    small = dice(seed, step, 7).integers(0, 256, (max(2, round(high / by)), max(2, round(wide / by))), np.uint8)
    return cv2.resize(small, (wide, high), interpolation=cv2.INTER_NEAREST if by > 1 else cv2.INTER_AREA)


def clouds(high: int, wide: int, seed: int, x: float = 0.0, y: float = 0.0, cells: float = 3.0, most: int = 160) -> np.ndarray:
    """Soft noise from 0 to 1 that drifts by `x` and `y`, in a small picture."""
    by = min(high, wide) / most if min(high, wide) > most else 1
    rows, columns = max(2, round(high / by)), max(2, round(wide / by))
    done = np.zeros((rows, columns), np.float32)
    for n, share in enumerate((0.6, 0.27, 0.13)):
        many = cells * 2**n
        done += share * _tile(seed + n, rows, columns, many, x * 2**n * 0.8, y * 2**n * 0.8)
    return done


@lru_cache(maxsize=16)
def _pattern(seed: int) -> np.ndarray:
    return dice(seed, 0, 13).random((32, 32)).astype(np.float32)


def _tile(seed: int, rows: int, columns: int, cells: float, x: float, y: float) -> np.ndarray:
    side = min(rows, columns)
    a = ((np.arange(columns, dtype=np.float32) + 0.5) / side * cells + x) % 32
    b = ((np.arange(rows, dtype=np.float32) + 0.5) / side * cells + y) % 32
    pattern = cv2.copyMakeBorder(_pattern(seed), 2, 34, 2, 34, cv2.BORDER_WRAP)
    ease = lambda v: np.floor(v) + (v - np.floor(v)) ** 2 * (3 - 2 * (v - np.floor(v)))  # noqa: E731
    u, v = np.meshgrid(ease(a) + 2, ease(b) + 2)
    return cv2.remap(pattern, u, v, cv2.INTER_LINEAR)


def as_mask(share: np.ndarray, like: np.ndarray) -> np.ndarray:
    """A small pattern from 0 to 1, as a mask for this picture."""
    small = np.clip(share * 255, 0, 255).astype(np.uint8)
    return cv2.resize(small, like.shape[1::-1], interpolation=cv2.INTER_LINEAR)


def around(p: np.ndarray, x: float, y: float) -> np.ndarray:
    """How far every place is from this one, in units. In a small picture."""
    a, b = coarse(*p.shape[:2])
    high, wide, side = *p.shape[:2], unit(p)
    return np.hypot(a - (x - 0.5) * wide / side, b - (y - 0.5) * high / side)


def spot(p: np.ndarray, x: float, y: float, size: float, edge: float) -> np.ndarray:
    """White around this place, black further away. `size` and `edge` in units."""
    return as_mask(np.clip((size + edge - around(p, x, y)) / max(1e-3, edge), 0, 1) ** 1.5, p)


def corners_dark(p: np.ndarray, much: float) -> np.ndarray:
    a, b = coarse(*p.shape[:2])
    far = np.hypot(a / a.max(), b / b.max()) / math.sqrt(2)
    return times(p, as_mask(1 - much * np.clip((far - 0.4) / 0.6, 0, 1) ** 1.6, p))


def mask_ring(mask: np.ndarray, wide: float) -> np.ndarray:
    """The mask, larger by so many pixels on all sides."""
    if wide < 0.5:
        return mask
    by = max(1, round(wide / 4))  # a large one is made in a small picture, where it is quick
    small = cv2.resize(mask, (max(2, mask.shape[1] // by), max(2, mask.shape[0] // by)), interpolation=cv2.INTER_AREA) if by > 1 else mask
    reach = max(1, round(wide / by))
    small = cv2.dilate(small, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * reach + 1, 2 * reach + 1)))
    return cv2.max(mask, cv2.resize(small, mask.shape[1::-1], interpolation=cv2.INTER_CUBIC)) if by > 1 else small


@lru_cache(maxsize=16)
def lines(high: int, wide: int, many: float, dark: float) -> np.ndarray:
    """Dark lines from side to side, so many from top to bottom of a square."""
    y = np.arange(high) / min(high, wide) * many
    thick = many / min(high, wide)
    wave = np.clip(0.5 + 0.5 * np.cos(2 * math.pi * y), 0, 1) if thick < 0.5 else np.full(high, 0.5)  # too fine for this picture: only a little darker
    return np.repeat(np.round(255 * (1 - dark * wave)).astype(np.uint8)[:, None], wide, axis=1)


@lru_cache(maxsize=8)
def cells(high: int, wide: int, many: int, seed: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Pieces without a pattern, like broken glass: the number of the piece of every pixel, the lines between them, and their middles (in shares)."""
    small = 360 / min(high, wide) if min(high, wide) > 360 else 1.0
    rows, columns = round(high * small), round(wide * small)
    points = dice(seed, 0, 17).random((many, 2))
    ground = np.full((rows, columns), 255, np.uint8)
    ground[np.minimum((points[:, 1] * rows).astype(int), rows - 1), np.minimum((points[:, 0] * columns).astype(int), columns - 1)] = 0
    _, found = cv2.distanceTransformWithLabels(ground, cv2.DIST_L2, 5, labelType=cv2.DIST_LABEL_PIXEL)
    found = cv2.resize(found.astype(np.float32), (wide, high), interpolation=cv2.INTER_NEAREST).astype(np.int32)
    edge = np.zeros((high, wide), np.uint8)
    edge[:, 1:] |= (found[:, 1:] != found[:, :-1]).astype(np.uint8)
    edge[1:] |= (found[1:] != found[:-1]).astype(np.uint8)
    count = np.maximum(1, np.bincount(found.ravel(), minlength=many + 1))
    x, y = grid(high, wide)
    middles = np.stack([np.bincount(found.ravel(), place.ravel(), minlength=many + 1) / count for place in (x, y)], axis=-1)
    return found, edge * 255, middles


# Small pictures on the picture


def put(p: np.ndarray, sprite: np.ndarray, x: float, y: float, size: float, turn: float = 0.0, there: float = 1.0, squeeze: float = 1.0) -> None:
    """A square picture (blue, green, red already times how much of it is there, and that) in the picture itself. `x`, `y` and `size` in pixels."""
    side = math.ceil(size * 1.45) + 2
    left, top = math.floor(x - side / 2), math.floor(y - side / 2)
    a, b, c, d = max(0, left), max(0, top), min(p.shape[1], left + side), min(p.shape[0], top + side)
    if c <= a or d <= b or size < 1 or there <= 0:
        return
    scale, half = size / sprite.shape[0], sprite.shape[0] / 2
    source = sprite
    while scale < 0.45 and source.shape[0] > 8:  # a clean small picture
        source = cv2.resize(source, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
        scale, half = size / source.shape[0], source.shape[0] / 2
    angle = math.radians(turn)
    cos, sin = math.cos(angle) * scale, math.sin(angle) * scale
    to = np.float32([[cos * squeeze, -sin, 0], [sin * squeeze, cos, 0]])
    to[:, 2] = np.array([x - left, y - top]) - to[:, :2] @ np.array([half, half])
    new = cv2.warpAffine(source, to, (side, side), flags=cv2.INTER_LINEAR)[b - top : d - top, a - left : c - left]
    if there < 1:
        new = cv2.convertScaleAbs(new, alpha=there)
    room = p[b:d, a:c]
    p[b:d, a:c] = cv2.add(cv2.multiply(room, cv2.merge([cv2.bitwise_not(new[..., 3])] * 3), scale=1 / 255), new[..., :3])


def laid(p: np.ndarray, image: np.ndarray) -> np.ndarray:
    """A painted picture of the same size over it, with its colors already times how much of it is there."""
    return cv2.add(cv2.multiply(p, cv2.merge([cv2.bitwise_not(image[..., 3])] * 3), scale=1 / 255), image[..., :3])


@lru_cache(maxsize=48)
def shape_of(name: str, color: str, size: int = 128) -> np.ndarray:
    """A heart, a star and so on, for `put`."""
    mask = np.zeros((size * 4, size * 4), np.uint8)
    t = np.linspace(0, 2 * math.pi, 90, endpoint=False)
    if name == "heart":
        x, y = 16 * np.sin(t) ** 3, -(13 * np.cos(t) - 5 * np.cos(2 * t) - 2 * np.cos(3 * t) - np.cos(4 * t))
        points = np.stack([x / 17.5, (y - 1) / 17.5], axis=-1)
    elif name == "star":
        a = np.arange(10) * math.pi / 5 - math.pi / 2
        points = np.stack([np.cos(a), np.sin(a)], axis=-1) * np.where(np.arange(10) % 2, 0.45, 0.97)[:, None]
    elif name == "petal":
        x = np.cos(t) * 0.52 * (1 + 0.25 * np.sin(t))
        points = np.stack([x, np.sin(t) * 0.92 + 0.1 * np.cos(2 * t)], axis=-1)
    elif name == "leaf":
        x = np.sin(t) * 0.5 * np.abs(np.sin(t / 2)) ** 0.5
        points = np.stack([x, -np.cos(t) * 0.95], axis=-1)
    else:  # a sheet of confetti
        points = np.array([[-0.45, -0.8], [0.45, -0.8], [0.45, 0.8], [-0.45, 0.8]])
    cv2.fillPoly(mask, [np.round((points * 0.5 + 0.5) * size * 4).astype(np.int32)], 255)
    mask = cv2.resize(mask, (size, size), interpolation=cv2.INTER_AREA)
    shine = np.clip(1.12 - 0.3 * np.linspace(0, 1, size)[:, None], 0, 1.12).astype(np.float32)
    done = [np.clip(mask * (c / 255) * shine, 0, mask).astype(np.uint8) for c in bgr(color)]
    if name == "leaf":
        cv2.line(mask, (size // 2, size // 8), (size // 2, size - size // 8), 255, 1)
    return cv2.merge([*done, mask])


@lru_cache(maxsize=16)
def bubble(color: str, size: int = 160) -> np.ndarray:
    y, x = np.mgrid[0:size, 0:size].astype(np.float32)
    far = np.hypot(x - size / 2 + 0.5, y - size / 2 + 0.5) / (size / 2)
    rim = np.clip(1 - np.abs(far - 0.9) / 0.09, 0, 1) * 0.8 + np.clip(far, 0, 1) ** 5 * 0.35 * (far < 0.95)
    glint = np.exp(-(((x / size - 0.33) / 0.09) ** 2 + ((y / size - 0.28) / 0.05) ** 2)) * 0.9
    there = np.clip(rim + glint, 0, 1) * (far < 1)
    white = glint / np.maximum(there, 1e-3)
    return np.dstack([*((there * (c * (1 - white) + 255 * white)) for c in bgr(color)), there * 255]).clip(0, 255).astype(np.uint8)
