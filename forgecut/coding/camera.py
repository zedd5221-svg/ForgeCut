"""How the camera moves. It follows the cursor, takes another angle for every line, and feels the beat.

The whole way is worked out once, `RATE` times a second, so any moment can be drawn at any time and always looks the same."""

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass

import numpy as np

from ..plan.schema import CodeSong
from .typed import Typing

RATE = 60
HIGH = 2.05  # how high a line is, in widths of a letter
LEAD = 0.07  # seconds that the camera is ahead of the cursor
STYLES = {
    "follow": "Follows the cursor", "drift": "Floats around", "snap": "Jumps to new angles", "dive": "Dives into each line", "swing": "Swings from side to side", "flat": "Straight, without angles",
}  # fmt: skip
SMOOTH = {"follow": (0.12, 0.14, 0.22), "drift": (0.17, 0.2, 0.7), "snap": (0.08, 0.06, 0.05), "dive": (0.12, 0.13, 0.16), "swing": (0.13, 0.15, 0.3), "flat": (0.12, 0.13, 0.3)}  # seconds: along, up and down, angles


@dataclass
class Way:
    """Where the camera looks, in letters from the left and lines from the top, and how it is turned."""

    begin: float
    points: np.ndarray  # x, y, tilt back, turned to the side, leaning, how close
    beats: np.ndarray
    power: np.ndarray  # of each beat, the first of four counts double

    def at(self, t: float) -> np.ndarray:
        place = min(max(0.0, (t - self.begin) * RATE), len(self.points) - 1.001)
        first = int(place)
        return self.points[first] + (self.points[first + 1] - self.points[first]) * (place - first)

    def pulse(self, t: float, fades: float = 0.13) -> float:
        """From 1, right on a strong beat, to 0."""
        n = int(np.searchsorted(self.beats, t + 0.004, side="right")) - 1
        return float(self.power[n] * math.exp(-max(0.0, t - self.beats[n]) / fades)) if n >= 0 else 0.0


def _smoothed(line: np.ndarray, seconds: float) -> np.ndarray:
    wide = seconds * RATE
    reach = max(1, math.ceil(wide * 3))
    if len(line) < 2 or wide < 0.3:
        return line
    bell = np.exp(-0.5 * (np.arange(-reach, reach + 1) / wide) ** 2)
    return np.convolve(np.pad(line, reach, mode="edge"), bell / bell.sum(), mode="valid")


def first_of_four(power: Sequence[float]) -> int:
    """Which beats are the strong ones: every fourth, starting with this one."""
    if len(power) < 8:
        return 0
    return max(range(4), key=lambda n: (round(float(np.mean(power[n::4])), 4), -n))


def way_of(code: CodeSong, typing: Typing, style: str, seed: int, across: float, tab: int) -> Way:
    """`across` is how many letters fit beside each other in the picture."""
    chance = random.Random(f"camera {seed}")
    begin, end = code.begin - 0.5, max(code.end, code.begin + 0.5) + 1.0
    t = begin + np.arange(math.ceil((end - begin) * RATE) + 2) / RATE
    now = np.searchsorted(typing.at, t + LEAD, side="right") - 1
    before = now < 0
    now = np.maximum(now, 0)
    row = typing.row[now]
    indent = np.array([r.line.depth * tab for r in typing.rows] or [0])[row]
    column = typing.column[now] + indent
    x = np.maximum(indent + across * 0.24, column - across * 0.13)
    y = row * HIGH
    x[before], y[before] = across * 0.24, 0.0
    many = max(1, len(typing.rows))
    # a new angle for each line, that goes on turning a little while it is typed
    wild = {"follow": 1.0, "drift": 0.85, "snap": 1.25, "dive": 0.9, "swing": 1.0, "flat": 0.0}[style]
    shots, side = [], chance.choice((-1, 1))
    for n in range(many):
        side = -side if style == "swing" or chance.random() < 0.72 else side
        turn = side * chance.uniform(14, 33) * wild
        back = chance.uniform(-20, 24) * wild
        lean = -side * chance.uniform(2, 9) * wild if style != "swing" else side * chance.uniform(7, 13)
        close = chance.uniform(0.9, 1.16)
        shots.append(((back, turn, lean, close), (back + chance.uniform(-7, 7) * wild, turn - side * chance.uniform(4, 14) * wild, lean + side * chance.uniform(1, 5) * wild, close * chance.uniform(1.02, 1.12))))
    comes = np.array([r.come for r in typing.rows] or [begin])
    leaves = np.array([r.done for r in typing.rows] or [end])
    share = np.clip((t - comes[row]) / np.maximum(0.6, leaves[row] - comes[row] + 0.3), 0, 1.4)
    if style == "drift":  # one slow turn that never stops
        a, b, c = (chance.uniform(0, 6.28) for _ in range(3))
        angles = [14 * np.sin(t * 0.43 + a), 24 * np.sin(t * 0.31 + b), 6 * np.sin(t * 0.37 + c), 1.0 + 0.1 * np.sin(t * 0.5 + a)]
    else:
        starts, ends = (np.array([s[k] for s in shots])[row] for k in (0, 1))
        angles = [starts[:, k] + (ends[:, k] - starts[:, k]) * share for k in range(4)]
    close = angles[3]
    if style == "dive":
        close = close * (0.62 + 0.52 * np.clip(share, 0, 1) ** 0.6)
    along, up, turning = SMOOTH[style]
    last = float(typing.at[-1]) if len(typing.at) else begin
    over = t > last + 0.3  # everything was typed: a look at all of it
    if over.any() and code.end - last > 0.5:
        close = np.where(over, 0.5, close)
        y = np.where(over, np.maximum(0, y - 2.2 * HIGH), y)
        x = np.where(over, across * 0.42, x)
    if typing.rows and typing.at[0] - code.begin > 0.8:  # it starts from further away, at the name of the file
        early = t < typing.at[0] - 0.35
        close = np.where(early, 0.66, close)
        y = np.where(early, -2.4 * HIGH, y)
    points = np.stack([_smoothed(x.astype(float), along), _smoothed(y.astype(float), up), *(_smoothed(a.astype(float), turning) for a in angles[:3]), _smoothed(close.astype(float), max(0.09, turning * 0.8))], 1)
    beats, power = np.array(code.beats, float), np.array(code.power[: len(code.beats)] or [0.6] * len(code.beats), float)
    if len(power) < len(beats):
        power = np.pad(power, (0, len(beats) - len(power)), constant_values=0.6)
    strong = first_of_four(power.tolist())
    count = np.where((np.arange(len(beats)) - strong) % 4 == 0, 1.0, 0.5)
    return Way(begin, points, beats, count * (0.35 + 0.65 * power))


def onto_screen(point: np.ndarray, letter: float, wide: int, high: int, much: float = 1.0, lean: float = 0.0) -> np.ndarray:
    """What takes a place on the page (letters from the left, letters from the top) to the picture. `letter` is how many
    pixels a letter is wide there, and `much` how strong the angles are."""
    x, y, back, turn, tilt, close = point
    a, b, c = (math.radians(v) for v in (back * much, turn * much, tilt * much + lean))
    ca, sa, cb, sb, cc, sc = math.cos(a), math.sin(a), math.cos(b), math.sin(b), math.cos(c), math.sin(c)
    turned = np.array([[cb, 0, sb], [0, 1, 0], [-sb, 0, cb]])
    leaned = np.array([[cc, -sc, 0], [sc, cc, 0], [0, 0, 1]])
    tilted = np.array([[1, 0, 0], [0, ca, -sa], [0, sa, ca]])
    r = leaned @ tilted @ turned
    size, far = letter * close, 1.25 * max(wide, high)
    h = np.zeros((3, 3))
    for n, (px, py) in enumerate(((1, 0), (0, 1))):
        h[:, n] = size * r[0, 0] * px + size * r[0, 1] * py, size * r[1, 0] * px + size * r[1, 1] * py, size * (r[2, 0] * px + r[2, 1] * py) / far
    h[:, 2] = 0, 0, 1
    away = np.eye(3)
    away[:2, 2] = -x, -y
    middle = np.eye(3)
    middle[:2, 2] = wide / 2, high / 2
    return middle @ h @ away
