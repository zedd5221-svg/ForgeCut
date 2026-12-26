"""Transitions: how one picture becomes the next.

A transition draws both pictures (`both`), or only the one that is seen at that moment, with something that hides
the cut. A missing picture is black. The oldest five are drawn by `render/look.py` itself, straight on the planes.
"""

import math
from collections.abc import Callable
from dataclasses import dataclass
from functools import lru_cache

import cv2
import numpy as np

from ..plan.schema import EffectSettings, TransitionSettings
from .glitch import glitch as glitched
from .glitch import split_colors, squares
from .kinds import KINDS as EFFECTS
from .kinds import Knob, Now
from .tools import (
    BLACK, as_mask, bent, bgr, clouds, coarse, contrast, dragged, grid, inked, masked, mix, painted, screen, shifted, smooth, soft, solid, streaked, tint, unit, view, wobble,
)  # fmt: skip

GROUPS = {"fade": "Fades", "move": "Moves", "shape": "Shapes", "camera": "Camera", "light": "Light and glitch"}
LABELS = {"way": "Moves to the", "strength": "Strength", "soft": "Soft edge", "color": "Color"}


@dataclass(frozen=True)
class Pass:
    id: str
    name: str
    group: str
    about: str
    draw: Callable | None  # None: `render/look.py` does it
    knobs: dict[str, Knob]
    both: bool
    geometry: bool  # it moves or cuts the pictures, and the person in them too
    long: float  # seconds of a new one
    chance: bool  # another number gives another pattern
    words: str


KINDS: dict[str, Pass] = {}


def passing(id: str, name: str, group: str, about: str, *, both: bool = True, geometry: bool = True, long: float = 0.6, chance: bool = False, words: str = "", **knobs):
    """Above a function that gets both pictures, the settings and how far it is; or, without `both`, only the picture that is seen."""

    def add(draw):
        mine = {}
        for key, value in knobs.items():
            normal, label = value if isinstance(value, tuple) else (value, LABELS[key])
            mine[key] = Knob(key, label, normal)
        KINDS[id] = Pass(id, name, group, about, draw, mine, both, geometry, long, chance, words)
        return draw

    return add


def defaults(kind: str, **more) -> dict:
    """The settings of a new one."""
    return TransitionSettings(kind=kind, **{k.name: k.normal for k in KINDS[kind].knobs.values()}, **more).model_dump()


passing("crossfade", "Crossfade", "fade", "One picture fades into the next", words="dissolve mix soft")(None)
passing("fade_black", "Fade through black", "fade", "Dark for a moment", both=False, geometry=False, long=0.8, words="fade out")(None)
passing("fade_white", "Fade through white", "fade", "White for a moment", both=False, geometry=False, long=0.8, words="flash fade")(None)
passing("slide", "Slide", "move", "The new picture pushes the old one away", way="left", words="push swipe")(None)
passing("whip", "Whip pan", "move", "A slide as quick as a turn of the head, with a blur", long=0.4, way="left", words="swipe pan fast swish")(None)


# Ways to move. Everything is drawn as if it moved to the left; the pictures are turned before and after.


def turned(p: np.ndarray, way: str) -> np.ndarray:
    """So that what should move to this side moves to the left. Doing it twice gives the same picture again."""
    if way == "left":
        return p
    if way == "right":
        return cv2.flip(p, 1)
    t = cv2.transpose(p)  # up becomes left
    return t if way == "up" else cv2.transpose(cv2.flip(p, 0))


def back(p: np.ndarray, way: str) -> np.ndarray:
    return cv2.flip(cv2.transpose(p), 0) if way == "down" else turned(p, way)


def one_way(draw):
    """For a drawing that knows only the way to the left."""

    def any_way(a, b, s, t):
        if s.way == "left":
            return draw(a, b, s, t)
        return np.ascontiguousarray(back(draw(turned(a, s.way), turned(b, s.way), s, t), s.way))

    return any_way


def _beside(a: np.ndarray, b: np.ndarray, at: float) -> np.ndarray:
    """`b` right of `a`, moved to the left by this share of the picture."""
    wide = a.shape[1]
    by = at * wide
    whole = min(wide, max(0, int(by)))
    out = np.concatenate([a[:, whole:], b[:, :whole]], axis=1)
    return shifted(out, -(by - whole), 0, cv2.BORDER_REPLICATE) if by - whole > 0.02 and whole < wide else out


def _shadow(out: np.ndarray, edge: float, wide: float, much: float, left: bool) -> np.ndarray:
    """Dark on one side of an edge."""
    x = np.arange(out.shape[1], dtype=np.float32)
    much *= min(1.0, 8 * max(0.0, 1 - abs(2 * edge / out.shape[1] - 1)))  # none at the start and the end
    off = (edge - x) if left else (x - edge)
    dark = np.where(off >= 0, 1 - much * np.exp(-off / max(1.0, wide)), 1.0)
    return cv2.multiply(out, cv2.merge([cv2.repeat((dark * 255).astype(np.uint8)[None], out.shape[0], 1)] * 3), scale=1 / 255)


@passing("cover", "Cover", "move", "The new picture slides over the old one", way="left", words="slide over in")
@one_way
def cover(a, b, s, t):
    edge = a.shape[1] * (1 - smooth(t))
    under = _shadow(shifted(a, -0.25 * (a.shape[1] - edge), 0, cv2.BORDER_REPLICATE), edge, 0.09 * unit(a), 0.6, True)
    whole = min(a.shape[1], max(0, round(edge)))
    return np.concatenate([under[:, :whole], b[:, : a.shape[1] - whole]], axis=1)


@passing("reveal", "Uncover", "move", "The old picture slides away from the new one", way="left", words="slide out")
@one_way
def reveal(a, b, s, t):
    edge = a.shape[1] * (1 - smooth(t))
    under = _shadow(shifted(b, 0.25 * edge, 0, cv2.BORDER_REPLICATE), edge, 0.09 * unit(a), 0.6, False)
    whole = min(a.shape[1], max(0, round(edge)))
    return np.concatenate([a[:, a.shape[1] - whole :], under[:, whole:]], axis=1)


@passing("bounce", "Drop", "move", "The new picture falls in and bounces", long=0.9, way="down", strength=(0.5, "Bounce"), words="fall gravity ball")
@one_way
def bounce(a, b, s, t):
    fall = min(1.0, t / 0.45) ** 2
    if t > 0.45:
        for start, end, share in ((0.45, 0.75, 0.22), (0.75, 0.92, 0.08), (0.92, 1.0, 0.025)):
            if start <= t < end:
                part = (t - start) / (end - start)
                fall = 1 - 4 * part * (1 - part) * share * 1.6 * s.strength
    whole = round(a.shape[1] * (1 - fall))
    under = cv2.convertScaleAbs(a, alpha=1 - 0.5 * min(1.0, t / 0.45))
    return np.concatenate([under[:, :whole], b[:, : a.shape[1] - whole]], axis=1)


@passing("strips", "Strips", "move", "Strips of the new picture come from both sides", way="left", strength=(0.4, "How many"), words="bars blinds slices")
@one_way
def strips(a, b, s, t):
    many, (high, wide), out = round(4 + 14 * s.strength), a.shape[:2], a.copy()
    for k in range(many):
        part = slice(high * k // many, high * (k + 1) // many)
        by = round(wide * smooth(min(1.0, max(0.0, t * 1.5 - 0.5 * k / many))))
        if k % 2:
            out[part] = np.concatenate([b[part][:, wide - by :], a[part][:, : wide - by]], axis=1)
        else:
            out[part] = np.concatenate([a[part][:, by:], b[part][:, :by]], axis=1)
    return out


@passing("split", "Open", "move", "The old picture breaks in the middle and opens", way="left", words="split half door apart")
@one_way
def split(a, b, s, t):
    wide = a.shape[1]
    by, half = round(wide / 2 * smooth(t)), wide // 2
    out = view(b, 1.12 - 0.12 * smooth(t))
    dark = 0.5 * min(1.0, 5 * (1 - t))
    out = _shadow(_shadow(out, half - by, 0.07 * unit(a), dark, False), half + by, 0.07 * unit(a), dark, True)
    out[:, : half - by] = a[:, by:half]
    out[:, half + by :] = a[:, half : wide - by]
    return out


@passing("film", "Film roll", "move", "Runs through a few pictures, like a roll of film", long=0.7, way="up", strength=(0.5, "Blur"), words="reel scroll slot machine")
@one_way
def film(a, b, s, t):
    place = 3 * smooth(t)  # a, b, a, b
    at = int(place)
    now, then = ((a, b), (b, a), (a, b), (b, b))[min(3, at)]
    speed = 18 * t * (1 - t)
    return dragged(_beside(now, then, place - at), 0, 0.075 * speed * s.strength * a.shape[1])


@passing("stretch", "Squeeze", "move", "The new picture squeezes the old one away", way="left", words="squash resize elastic")
@one_way
def stretch(a, b, s, t):
    high, wide = a.shape[:2]
    whole = min(wide, max(0, round(wide * (1 - smooth(t)))))
    parts = [cv2.resize(p, (w, high), interpolation=cv2.INTER_AREA) for p, w in ((a, whole), (b, wide - whole)) if w > 0]
    return np.concatenate(parts, axis=1)


# Shapes: a map says when the new picture comes to every place, from 0 to 1


def _uncovered(a: np.ndarray, b: np.ndarray, when: np.ndarray, t: float, edge: float) -> np.ndarray:
    return masked(a, b, _part(when, t, edge))


def _part(when: np.ndarray, t: float, edge: float) -> np.ndarray:
    """White where the new picture is already."""
    edge = max(edge, 1.5 / max(when.shape))
    return np.clip((t * (1 + edge) - when) * (255 / edge), 0, 255).astype(np.uint8)


def _soft(s) -> float:
    return 0.004 + 0.75 * s.soft**1.6


@lru_cache(maxsize=10)
def _map(name: str, high: int, wide: int, way: str = "left", many: int = 0, seed: int = 0) -> np.ndarray:
    x, y = grid(high, wide)
    x, y = (x + 0.5) / wide, (y + 0.5) / high  # from 0 to 1
    along = {"left": 1 - x, "right": x, "up": 1 - y, "down": y}[way]
    across = y if way in ("left", "right") else x
    side = min(high, wide)
    a, b = (x - 0.5) * wide / side, (y - 0.5) * high / side
    if name == "wipe":
        when = along
    elif name == "diagonal":
        when = (along + across) / 2
    elif name == "clock":
        when = (np.arctan2(a, -b) / (2 * math.pi)) % 1
        when = 1 - when if way == "left" else when
    elif name == "circle":
        when = np.hypot(a, b)
    elif name == "diamond":
        when = np.abs(a) + np.abs(b)
    elif name in ("heart", "star"):
        when = np.hypot(a, b) / _reach(name, np.arctan2(b, a))
    elif name == "doors":
        when = np.abs(along - 0.5) * 2
    elif name == "blinds":
        when = (along * many) % 1
    elif name == "checker":
        size = side / many
        u, v = np.floor(x * wide / size), np.floor(y * high / size)
        when = ((u + v) % 2 + (along * (wide if way in ("left", "right") else high) / size) % 1) / 2
    elif name == "squares":
        size = side / many
        rows, columns = math.ceil(high / size), math.ceil(wide / size)
        chance = np.random.default_rng((seed, 61)).random((rows, columns)).astype(np.float32)
        when = chance[np.minimum((y * high / size).astype(int), rows - 1), np.minimum((x * wide / size).astype(int), columns - 1)]
    elif name == "grains":
        small = max(1.0, side / 260)
        chance = np.random.default_rng((seed, 62)).random((max(2, round(high / small)), max(2, round(wide / small)))).astype(np.float32)
        when = cv2.resize(chance, (wide, high), interpolation=cv2.INTER_NEAREST)
    elif name == "burn":
        cloud = clouds(high, wide, seed + 21, cells=3.2, most=300) + 0.1 * clouds(high, wide, seed + 22, cells=30, most=300)
        when = cv2.resize(cloud, (wide, high), interpolation=cv2.INTER_CUBIC)
    elif name == "ink":
        cloud = clouds(high, wide, seed + 3, cells=4.5, most=300) * 0.75 + clouds(high, wide, seed + 8, cells=22, most=300) * 0.25
        when = cv2.resize(cloud, (wide, high), interpolation=cv2.INTER_CUBIC) + 0.22 * np.hypot(a, b)
    else:  # torn paper
        rough = clouds(high, wide, seed + 5, cells=7, most=300) - 0.5 + 0.35 * (clouds(high, wide, seed + 6, cells=36, most=300) - 0.5)
        when = along + 0.16 * cv2.resize(rough, (wide, high), interpolation=cv2.INTER_CUBIC)
    low, high_ = float(when.min()), float(when.max())
    return ((when - low) / max(1e-6, high_ - low)).astype(np.float32)


def _reach(name: str, angle: np.ndarray) -> np.ndarray:
    """How far the shape goes in this direction."""
    if name == "star":
        part = np.abs((angle + math.pi / 2 + math.pi / 5) % (2 * math.pi / 5) - math.pi / 5) / (math.pi / 5)  # 0 at a tip, 1 between two
        return 1 / ((1 - part) + part / 0.45)
    t = np.linspace(0, 2 * math.pi, 721)
    x, y = 16 * np.sin(t) ** 3, -(13 * np.cos(t) - 5 * np.cos(2 * t) - 2 * np.cos(3 * t) - np.cos(4 * t)) - 0.5
    turn, far = np.arctan2(y, x), np.hypot(x, y) / 17
    order = np.argsort(turn)
    return np.interp(angle, turn[order], far[order], period=2 * math.pi).astype(np.float32)


@passing("wipe", "Wipe", "shape", "An edge runs over the picture", way="right", soft=0.2, words="line swipe")
def wipe(a, b, s, t):
    return _uncovered(a, b, _map("wipe", *a.shape[:2], s.way), smooth(t), _soft(s))


@passing("diagonal", "Diagonal wipe", "shape", "An edge runs from corner to corner", way="right", soft=0.15, words="corner line")
def diagonal(a, b, s, t):
    return _uncovered(a, b, _map("diagonal", *a.shape[:2], s.way), smooth(t), _soft(s))


@passing("clock", "Clock", "shape", "Turns like the hand of a clock", long=0.8, soft=0.1, way=("right", "Turns to the"), words="radial circle time")
def clock(a, b, s, t):
    return _uncovered(a, b, _map("clock", *a.shape[:2], "left" if s.way in ("left", "up") else "right"), smooth(t), _soft(s))


@passing("circle", "Circle", "shape", "A circle grows from the middle", soft=0.15, words="iris round open")
def circle(a, b, s, t):
    return _uncovered(a, b, _map("circle", *a.shape[:2]), smooth(t), _soft(s))


@passing("circle_close", "Closing circle", "shape", "A circle closes to the middle, like at the end of old cartoons", soft=0.05, words="iris round cartoon end")
def circle_close(a, b, s, t):
    return _uncovered(a, b, 1 - _map("circle", *a.shape[:2]), smooth(t), _soft(s))


@passing("diamond", "Diamond", "shape", "A diamond grows from the middle", soft=0.08, words="square rhombus")
def diamond(a, b, s, t):
    return _uncovered(a, b, _map("diamond", *a.shape[:2]), smooth(t), _soft(s))


@passing("heart", "Heart", "shape", "A heart grows from the middle", long=0.8, soft=0.0, words="love wedding valentine")
def heart(a, b, s, t):
    return _uncovered(a, b, _map("heart", *a.shape[:2]), smooth(t) ** 1.5, _soft(s))


@passing("star", "Star", "shape", "A star grows from the middle", long=0.7, soft=0.0, words="kids magic")
def star(a, b, s, t):
    return _uncovered(a, b, _map("star", *a.shape[:2]), smooth(t) ** 1.5, _soft(s))


@passing("doors", "Doors", "shape", "Opens from the middle to both sides", way="left", soft=0.1, words="barn open curtain")
def doors(a, b, s, t):
    return _uncovered(a, b, _map("doors", *a.shape[:2], s.way), smooth(t), _soft(s))


@passing("blinds", "Blinds", "shape", "Opens like blinds at a window", way="down", strength=(0.4, "How many"), soft=0.0, words="venetian window stripes")
def blinds(a, b, s, t):
    return _uncovered(a, b, _map("blinds", *a.shape[:2], s.way, round(3 + 17 * s.strength)), smooth(t), _soft(s))


@passing("checker", "Chessboard", "shape", "Squares take turns", way="right", strength=(0.35, "How many"), soft=0.0, words="checkerboard tiles")
def checker(a, b, s, t):
    return _uncovered(a, b, _map("checker", *a.shape[:2], s.way, round(3 + 13 * s.strength)), smooth(t), _soft(s))


@passing("squares", "Squares", "shape", "Squares appear here and there", strength=(0.4, "How many"), soft=0.15, chance=True, words="random tiles blocks mosaic")
def random_squares(a, b, s, t):
    return _uncovered(a, b, _map("squares", *a.shape[:2], many=round(4 + 22 * s.strength), seed=s.seed), t, _soft(s))


@passing("tear", "Torn paper", "shape", "The old picture is torn away", long=0.7, way="left", color=("#F6F1E6", "Paper"), chance=True, words="rip collage paper")
def tear(a, b, s, t):
    when = _map("tear", *a.shape[:2], s.way, seed=s.seed)
    now = smooth(t) * 1.08 - 0.04
    paper, new = _part(when, now + 0.035, 0.004), _part(when, now, 0.004)
    out = inked(a, soft(_part(when, now + 0.045, 0.03), 0.012 * unit(a)), "#000000", 0.45)
    return masked(inked(out, paper, s.color), b, new)


# Fades


@passing("fade_color", "Fade through a color", "fade", "One color for a moment", both=False, geometry=False, long=0.8, color="#FF3B6B", words="fade tint")
def fade_color(p, s, t):
    return tint(p, s.color, 1 - abs(2 * t - 1))


@passing("dissolve", "Grains", "fade", "Appears in fine grains", soft=0.05, chance=True, words="dissolve noise dots sand")
def dissolve(a, b, s, t):
    return _uncovered(a, b, _map("grains", *a.shape[:2], seed=s.seed), t, _soft(s))


@passing("luma", "Bright parts first", "fade", "Bright parts change first, dark ones last", soft=0.5, words="luma light fade")
def luma(a, b, s, t):
    light = cv2.cvtColor(soft(a, 0.006 * unit(a)), cv2.COLOR_BGR2GRAY)
    edge = max(0.05, s.soft)
    return masked(a, b, cv2.LUT(light, np.clip((t * (1 + edge) - (1 - np.arange(256) / 255)) * 255 / edge, 0, 255).astype(np.uint8)))


@passing("blur", "Blur", "fade", "Out of focus, and sharp again", strength=0.5, words="defocus soft")
def blur(a, b, s, t):
    much = 0.11 * s.strength * math.sin(math.pi * t) ** 1.5 * unit(a)
    return soft(mix(a, b, smooth((t - 0.25) * 2)), much)


@passing("ink", "Ink", "fade", "The new picture spreads like ink in water", long=0.9, soft=0.12, chance=True, words="liquid organic smoke")
def ink(a, b, s, t):
    return _uncovered(a, b, _map("ink", *a.shape[:2], seed=s.seed), smooth(t), _soft(s))


# The camera


def _changing(t: float, wide: float = 0.24) -> float:
    """Which picture is seen: the change takes only a short time in the middle."""
    return smooth((t - 0.5) / wide + 0.5)


@passing("zoom_in", "Zoom in", "camera", "Flies into the old picture and out of the new one", long=0.5, strength=0.5, words="zoom blur punch fast")
def zoom_in(a, b, s, t):
    return _flown(a, b, s, t, True)


@passing("zoom_out", "Zoom out", "camera", "Flies backwards into the new picture", long=0.5, strength=0.5, words="zoom blur pull back")
def zoom_out(a, b, s, t):
    return _flown(a, b, s, t, False)


def _flown(a: np.ndarray, b: np.ndarray, s, t: float, near: bool) -> np.ndarray:
    far, now, speed = 1 + 1.6 * s.strength, _changing(t), math.sin(math.pi * t) ** 2
    before, after = (2 * t) ** 3 if t < 0.5 else 1.0, (2 * (1 - t)) ** 3 if t > 0.5 else 1.0
    out = None
    if now < 1:
        out = view(a, 1 + (far - 1) * before) if near else view(a, 1 - (1 - 1 / far) * before)
    if now > 0:
        new = view(b, 1 - (1 - 1 / far) * after) if near else view(b, 1 + (far - 1) * after)
        out = new if out is None else mix(out, new, now)
    return streaked(out, 0.5, 0.5, 0.35 * s.strength * speed)


@passing("spin", "Spin", "camera", "Both pictures turn around", long=0.6, strength=0.5, way=("right", "Turns to the"), words="rotate roll twist")
def spin(a, b, s, t):
    turn = (1 if s.way in ("left", "up") else -1) * (60 + 200 * s.strength)
    now, speed = _changing(t), math.sin(math.pi * t) ** 2
    before, after = (2 * min(t, 0.5)) ** 2.4 / 2, (2 * min(1 - t, 0.5)) ** 2.4 / 2
    out = None
    if now < 1:
        out = view(a, 1 + 0.7 * before, turn * before)
    if now > 0:
        new = view(b, 1 + 0.7 * after, -turn * after)
        out = new if out is None else mix(out, new, now)
    return streaked(out, 0.5, 0.5, 0, (1 if turn > 0 else -1) * 30 * s.strength * speed)


@passing("swirl", "Swirl", "camera", "The picture runs together like in a drain", long=0.9, strength=0.5, words="twirl vortex spiral")
def swirl(a, b, s, t):
    far = EffectSettings.model_construct(strength=min(1.0, 1.4 * s.strength * math.sin(math.pi * t)), x=0.5, y=0.5, size=0.95, speed=0.0)
    return EFFECTS["swirl"].draw(mix(a, b, smooth((t - 0.2) / 0.6)), far, Now(0, 0))


def _tilted(p: np.ndarray, angle: float, from_x: float, to_x: float, deep: float) -> np.ndarray:
    """A wall that stands between these two places (in pixels), seen from the front. `deep` for each side: how much smaller it is there."""
    high, wide = p.shape[:2]
    return cv2.warpPerspective(p, cv2.getPerspectiveTransform(np.float32([[0, 0], [wide, 0], [wide, high], [0, high]]), np.float32([
        [from_x, high / 2 * (1 - angle)], [to_x, high / 2 * (1 - deep)], [to_x, high / 2 * (1 + deep)], [from_x, high / 2 * (1 + angle)],
    ])), (wide, high), flags=cv2.INTER_LINEAR, borderMode=BLACK)  # fmt: skip


@passing("flip", "Flip", "camera", "The picture turns over like a card", long=0.7, way="left", color=("#000000", "Behind it"), words="card turn 3d page")
@one_way
def flip(a, b, s, t):
    p = a if t < 0.5 else b
    turn = math.pi * (smooth(t) if t < 0.5 else smooth(t) - 1)
    wide, half = p.shape[1], p.shape[1] / 2 * math.cos(turn)
    near = 0.42 * math.sin(turn)  # the side that comes to us is larger
    sizes = 1 / (1 + near), 1 / (1 - near)
    mask = _tilted(np.full(p.shape[:2], 255, np.uint8), sizes[0], wide / 2 - half * sizes[0], wide / 2 + half * sizes[1], sizes[1])
    light = cv2.convertScaleAbs(_tilted(p, sizes[0], wide / 2 - half * sizes[0], wide / 2 + half * sizes[1], sizes[1]), alpha=0.55 + 0.45 * math.cos(turn))
    return masked(solid(p, s.color), light, mask)


@passing("cube", "Cube", "camera", "The pictures are on the sides of a turning cube", long=0.8, way="left", color=("#000000", "Behind it"), words="3d box rotate")
@one_way
def cube(a, b, s, t):
    wide, out = a.shape[1], solid(a, s.color)
    turn = math.pi / 2 * smooth(t)

    def place(angle: float) -> tuple[float, float]:
        """Where a corner of the cube is seen, and how large."""
        x, deep = math.sin(angle) * math.sqrt(0.5), 0.5 - math.cos(angle) * math.sqrt(0.5)
        size = 1 / (1 + 0.75 * deep)
        return wide * (0.5 + x * size), size

    for p, first in ((a, -math.pi / 4 - turn), (b, math.pi / 4 - turn)):
        (left, one), (right, two) = place(first), place(first + math.pi / 2)
        if right - left > 1:
            mask = _tilted(np.full(p.shape[:2], 255, np.uint8), one, left, right, two)
            out = masked(out, cv2.convertScaleAbs(_tilted(p, one, left, right, two), alpha=max(0.25, math.cos(first + math.pi / 4) ** 0.6 if math.cos(first + math.pi / 4) > 0 else 0)), mask)
    return out


@passing("lens", "Magnifier", "camera", "The new picture comes through a round lens", long=0.7, strength=(0.5, "Bend"), words="bulge circle glass")
def lens(a, b, s, t):
    x, y = coarse(*a.shape[:2], 180)
    far = np.hypot(x, y)
    size = smooth(t) * (float(far.max()) + 0.35) + 1e-3
    near = np.clip(far / size, 0, 1)
    pull = np.where(near < 1, near**6 * 0.5 * s.strength, 0).astype(np.float32)
    inside = bent(b, x * pull, y * pull)
    edge = as_mask(np.clip((size - far) / 0.02, 0, 1), a)
    return screen(masked(a, inside, edge), painted(as_mask(np.exp(-(((far - size) / 0.02) ** 2)) * 0.35, a), "#FFFFFF"))


@passing("ripple", "Ripple", "camera", "Waves run through both pictures", long=0.9, strength=0.5, words="water wave drop")
def ripple(a, b, s, t):
    x, y = coarse(*a.shape[:2], 200)
    far = np.hypot(x, y) + 1e-4
    move = np.sin(far * 26 - t * 22) * 0.05 * s.strength * math.sin(math.pi * t)
    return bent(mix(a, b, smooth((t - 0.2) / 0.6)), x / far * move, y / far * move)


@passing("shake", "Shake", "camera", "A hard shake hides the cut", both=False, long=0.4, strength=0.5, chance=True, words="earthquake hit impact")
def shake(p, s, t):
    much = s.strength * (1 - abs(2 * t - 1)) ** 1.3
    x, y, turn = (wobble(t, 6, s.seed, k) for k in range(3))
    out = view(p, 1 + 0.35 * much, 6 * much * turn, 0.13 * much * x * unit(p), 0.13 * much * y * unit(p))
    return dragged(out, math.degrees(math.atan2(y, x)), 0.09 * much * unit(p))


# Light and broken signals


@passing("flash", "Flash", "light", "A flash hides the cut", both=False, geometry=False, long=0.35, color="#FFFFFF", strength=0.9, words="camera photo white beat")
def flash(p, s, t):
    near = (1 - abs(2 * t - 1)) ** (2.2 if t < 0.5 else 1.4)
    return tint(cv2.convertScaleAbs(p, alpha=1 + s.strength * near), s.color, s.strength * near)


@passing("light_leak", "Light leak", "light", "Warm light runs over the cut", both=False, geometry=False, long=0.9, color="#FF7A1F", strength=0.8, way="right", words="film burn orange analog sun")
def light_leak(p, s, t):
    x, y = coarse(*p.shape[:2])
    u, v = (x, y) if s.way in ("left", "right") else (y, x)
    u = -u if s.way in ("left", "up") else u
    reach = float(np.abs(u).max())
    near = 1 - abs(2 * t - 1)
    at = (2 * t - 1) * reach * 1.7
    glow = np.exp(-(((u - at - 0.18 * np.sin(v * 3 + 1)) / (0.35 + 0.9 * near)) ** 2)) * (0.45 + 0.9 * near)
    light = glow[..., None] * np.array(bgr(s.color), np.float32) + (glow**3)[..., None] * 210
    return screen(p, cv2.resize(np.clip(light * s.strength, 0, 255).astype(np.uint8), p.shape[1::-1], interpolation=cv2.INTER_LINEAR))


@passing("burn", "Burns away", "light", "The old picture burns like film", long=0.9, color=("#FF6A00", "Fire"), chance=True, words="fire film hole paper")
def burn(a, b, s, t):
    when = _map("burn", *a.shape[:2], seed=s.seed)
    now = smooth(t) * 1.16 - 0.08
    new, hot, dark = _part(when, now, 0.012), _part(when, now + 0.03, 0.03), _part(when, now + 0.1, 0.08)
    out = inked(a, dark, "#160A04", 0.85)
    glow = cv2.subtract(hot, new)
    out = screen(out, cv2.add(painted(glow, s.color), painted(contrast(glow, 2.2, -90), "#FFF0B0")))
    out = masked(out, b, new)
    return screen(out, cv2.convertScaleAbs(painted(soft(glow, 0.02 * unit(a)), s.color), alpha=0.9))


@passing("glitch", "Glitch", "light", "The signal breaks at the cut", both=False, long=0.45, strength=0.7, chance=True, words="digital error broken")
def glitch(p, s, t):
    near = 1 - abs(2 * t - 1)
    broken = EffectSettings.model_construct(strength=min(1.0, 1.5 * s.strength * near), speed=0.6, amount=1.0, size=0.4, seed=s.seed)
    return glitched(p, broken, Now(t * 0.6 + 0.1, 1))


@passing("rgb", "Color split", "light", "Red, green and blue change one after another", long=0.5, strength=0.5, way="left", words="chromatic aberration rgb")
def rgb(a, b, s, t):
    x, y = {"left": (-1, 0), "right": (1, 0), "up": (0, -1), "down": (0, 1)}[s.way]
    far = 0.14 * s.strength * math.sin(math.pi * t) ** 2 * unit(a)
    parts = [cv2.split(split_colors(p, x * far, y * far)) for p in (a, b)]
    return cv2.merge([cv2.addWeighted(one, 1 - now, two, now, 0) for one, two, now in zip(*parts, (_changing(t + by, 0.3) for by in (-0.12, 0, 0.12)))])


@passing("pixels", "Pixels", "light", "Gets coarse and clear again", both=False, long=0.6, strength=0.5, words="mosaic pixelate 8-bit")
def pixels(p, s, t):
    size = 0.22 * s.strength * (1 - abs(2 * t - 1)) ** 2 * unit(p)
    return squares(p, size) if size > 1.5 else p


@passing("tv_off", "Switched off", "light", "Falls into a bright line, like an old TV", both=False, long=0.6, color=("#EAF6FF", "Light"), words="crt retro shut down")
def tv_off(p, s, t):
    open_ = abs(2 * t - 1)
    high, wide = p.shape[:2]
    tall, across = max(0.006, min(1.0, (open_ - 0.28) / 0.72) ** 1.5 if open_ > 0.28 else 0), 1.0 if open_ > 0.28 else (open_ / 0.28) ** 0.7
    size = max(1, round(wide * across)), max(2, round(high * tall))
    out = np.zeros_like(p)
    small = tint(cv2.resize(p, size, interpolation=cv2.INTER_AREA), s.color, (1 - tall) ** 3)
    top, left = (high - size[1]) // 2, (wide - size[0]) // 2
    out[top : top + size[1], left : left + size[0]] = small
    return screen(out, cv2.convertScaleAbs(soft(out, 0.02 * unit(p)), alpha=1.2 * (1 - tall))) if tall < 0.9 else out


def seen(before: np.ndarray | None, after: np.ndarray | None, s: TransitionSettings, t: float, opens: bool = False, closes: bool = False) -> np.ndarray:
    """One moment. `t` goes from 0 to 1, with the cut in the middle. A picture that isn't there is black. When the
    video `opens` or `closes` with it, a transition of one picture shows only its second or its first half."""
    kind = KINDS[s.kind]
    black = np.zeros_like(before if before is not None else after)
    if not kind.both:
        t = 0.5 + t / 2 if opens else t / 2 if closes else t
        now = after if opens or (t >= 0.5 and not closes) else before
        return kind.draw(black if now is None else now, s, t)
    return kind.draw(black if before is None else before, black if after is None else after, s, t)


def person(before: np.ndarray, after: np.ndarray, s: TransitionSettings, t: float) -> np.ndarray:
    """The person moves with the picture. Light doesn't change where they are."""
    kind = KINDS[s.kind]
    if kind.draw is None or not kind.geometry or kind.group == "light":
        return cv2.addWeighted(before, 1 - t, after, t, 0) if kind.both else (before if t < 0.5 else after)
    plain = s.model_copy(update={"color": "#000000"})
    return seen(cv2.merge([before] * 3), cv2.merge([after] * 3), plain, t)[..., 0].copy()
