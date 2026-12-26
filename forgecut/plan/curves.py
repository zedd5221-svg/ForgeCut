"""Settings that change over time: what they are at a moment, and how marks are put, moved and taken away.

`schema.py` explains which seconds the marks of an edit use. `clock` turns a moment of the finished video into them.
"""

import math
from functools import lru_cache
from typing import TypeVar

import numpy as np

from .schema import OWN_LENGTH, SMOOTH, TINY, Clip, Cut, Curve, LayerEdit, Mark, Moving

M = TypeVar("M", bound=Moving)
STEPS = 129  # points of one bend
FINE = 0.01  # seconds; the steps in which the speed of a time remap is added up
STRAIGHT = (0.0, 0.0, 1.0, 1.0)
BENDS = {  # the ready-made ones: name, and the two handles
    "smooth": ("Smooth", SMOOTH),
    "straight": ("Straight", STRAIGHT),
    "soft_start": ("Starts slowly", (0.55, 0.0, 1.0, 1.0)),
    "soft_end": ("Ends slowly", (0.0, 0.0, 0.45, 1.0)),
    "strong": ("Slow, fast, slow", (0.85, 0.0, 0.15, 1.0)),
    "sudden": ("Quick at first", (0.1, 0.9, 0.2, 1.0)),
    "over": ("Goes too far and comes back", (0.34, 1.6, 0.64, 1.0)),
    "back": ("Takes a run-up", (0.36, 0.0, 0.66, -0.56)),
}


@lru_cache(maxsize=256)
def _bend(bend: tuple[float, float, float, float]) -> tuple[np.ndarray, np.ndarray]:
    """The way of a curve from 0 to 1: shares of the time, and shares of the distance."""
    t = np.linspace(0, 1, STEPS)
    x1, y1, x2, y2 = bend
    a, b, c = 3 * (1 - t) ** 2 * t, 3 * (1 - t) * t**2, t**3
    return np.maximum.accumulate(a * x1 + b * x2 + c), a * y1 + b * y2 + c


@lru_cache(maxsize=128)
def limits(model: type[Moving], name: str) -> tuple[float, float]:
    """The lowest and the highest value that this setting may have."""
    low, high = -math.inf, math.inf
    for rule in model.model_fields[name].metadata:
        low = max(low, getattr(rule, "ge", None) if getattr(rule, "ge", None) is not None else -math.inf, getattr(rule, "gt", None) + 1e-4 if getattr(rule, "gt", None) is not None else -math.inf)
        high = min(high, getattr(rule, "le", None) if getattr(rule, "le", None) is not None else math.inf)
    return low, high


def values_at(curve: Curve, moments: np.ndarray) -> np.ndarray:
    """The curve itself, not yet inside the limits of its setting."""
    marks = curve.marks
    at = np.array([m.at for m in marks])
    values = np.array([m.value for m in marks], np.float64)
    moments = np.asarray(moments, np.float64)
    out = np.full(moments.shape, values[-1])
    out[moments < at[-1]] = values[0]
    place = np.searchsorted(at, moments, "right") - 1
    for n in np.unique(place[(place >= 0) & (place < len(marks) - 1)]):
        here = place == n
        if marks[n].hold:
            out[here] = values[n]
            continue
        x, y = _bend(marks[n].bend)
        out[here] = values[n] + (values[n + 1] - values[n]) * np.interp((moments[here] - at[n]) / (at[n + 1] - at[n]), x, y)
    return out


def value_at(curve: Curve, moment: float) -> float:
    marks = curve.marks
    if moment <= marks[0].at:
        return marks[0].value
    if moment >= marks[-1].at:
        return marks[-1].value
    n = next(n for n in range(len(marks) - 1) if moment < marks[n + 1].at)
    a, b = marks[n], marks[n + 1]
    if a.hold:
        return a.value
    x, y = _bend(a.bend)
    return a.value + (b.value - a.value) * float(np.interp((moment - a.at) / (b.at - a.at), x, y))


def curve_of(settings: Moving, name: str) -> Curve | None:
    return next((c for c in settings.curves if c.name == name), None)


def value_of(settings: Moving, name: str, moment: float) -> float:
    """What this setting is then."""
    curve = curve_of(settings, name) if settings.curves else None
    if curve is None:
        return getattr(settings, name)
    low, high = limits(type(settings), name)
    return min(high, max(low, value_at(curve, moment)))


def settled(settings: M, moment: float) -> M:
    """The settings of one moment, without curves."""
    if not settings.curves:
        return settings
    return settings.model_copy(update={"curves": (), **{c.name: value_of(settings, c.name, moment) for c in settings.curves}})


def most_of(settings: Moving, name: str) -> float:
    """The highest value that this setting gets."""
    curve = curve_of(settings, name)
    if curve is None:
        return getattr(settings, name)
    low, high = limits(type(settings), name)
    return float(np.clip(values_at(curve, np.linspace(curve.marks[0].at, curve.marks[-1].at, 200)), low, high).max())


def still_at(settings: Moving, moment: float, reach: float = 0.05) -> bool:
    """No curve changes anything around this moment."""
    return not settings.curves or settled(settings, moment - reach) == settled(settings, moment + reach)


# Changing them


def with_marks(settings: M, name: str, marks: tuple[Mark, ...]) -> M:
    """Without any marks the setting stands still again."""
    others = [c for c in settings.curves if c.name != name]
    low, high = limits(type(settings), name)
    marks = tuple(m if low <= m.value <= high else m.model_copy(update={"value": min(high, max(low, m.value))}) for m in sorted(marks, key=lambda m: m.at))
    curves = tuple(sorted([*others, *([Curve(name=name, marks=marks)] if marks else [])], key=lambda c: c.name))
    return type(settings).model_validate({field: getattr(settings, field) for field in type(settings).model_fields} | {"curves": curves})


def replaced(settings: Moving, changes: dict) -> dict:
    """A plain value takes the place of a curve, when nothing is said about the curve."""
    if "curves" in changes or not settings.curves or not any(c.name in changes for c in settings.curves):
        return changes
    return changes | {"curves": tuple(c for c in settings.curves if c.name not in changes)}


def near(curve: Curve | None, at: float, reach: float) -> int | None:
    """The number of the mark that is here."""
    if curve is None:
        return None
    best = min(range(len(curve.marks)), key=lambda n: abs(curve.marks[n].at - at))
    return best if abs(curve.marks[best].at - at) <= reach else None


def put_mark(settings: M, name: str, at: float, value: float, reach: float = 0.01) -> M:
    """The setting has this value then. A mark that is there already changes, and otherwise a new one comes."""
    curve = curve_of(settings, name)
    here = near(curve, at, reach)
    if here is not None:
        marks = tuple(m.model_copy(update={"value": value}) if n == here else m for n, m in enumerate(curve.marks))
        return with_marks(settings, name, marks)
    before = [m for m in curve.marks if m.at < at] if curve else []
    new = Mark(at=at, value=value, bend=before[-1].bend if before else curve.marks[0].bend if curve else SMOOTH)
    return with_marks(settings, name, (*(curve.marks if curve else ()), new))


def drop_mark(settings: M, name: str, number: int) -> M:
    """After the last mark is gone the setting keeps its value."""
    curve = curve_of(settings, name)
    marks = tuple(m for n, m in enumerate(curve.marks) if n != number)
    done = with_marks(settings, name, marks)
    return done if marks else done.model_copy(update={name: value_of(settings, name, curve.marks[number].at)})


def stand_still(settings: M, name: str, moment: float) -> M:
    """No marks any more: the setting keeps the value of this moment."""
    value = value_of(settings, name, moment)
    return with_marks(settings, name, ()).model_copy(update={name: value})


def shifted(settings: M, seconds: float) -> M:
    """All marks this much later."""
    if not settings.curves or abs(seconds) < TINY:
        return settings
    curves = tuple(c.model_copy(update={"marks": tuple(m.model_copy(update={"at": m.at + seconds}) for m in c.marks)}) for c in settings.curves)
    return settings.model_copy(update={"curves": curves})


# The seconds that marks use


def in_source(edit: Clip | Cut | LayerEdit) -> bool:
    """Whether its marks are at seconds of the source file."""
    return edit.type in ("clip", "cut") or (edit.clip_id is not None and edit.type not in OWN_LENGTH)


# A time remap


def _along(x, xs: np.ndarray, ys: np.ndarray, first: float, last: float):
    """From one clock to the other. Before the first and after the last point the speed stays the same."""
    if isinstance(x, np.ndarray):
        return np.where(x <= xs[0], ys[0] + (x - xs[0]) * first, np.where(x >= xs[-1], ys[-1] + (x - xs[-1]) * last, np.interp(x, xs, ys)))
    if x <= xs[0]:
        return float(ys[0] + (x - xs[0]) * first)
    if x >= xs[-1]:
        return float(ys[-1] + (x - xs[-1]) * last)
    return float(np.interp(x, xs, ys))


class Pace:
    """How long it takes to play the source with a speed that changes. Both ways use the same points, so they always fit."""

    def __init__(self, curve: Curve, low: float, high: float):
        self._curve, self._limits = curve, (low, high)
        points = [np.array([curve.marks[0].at])]
        for a, b in zip(curve.marks, curve.marks[1:]):
            points.append(np.linspace(a.at, b.at, min(20_000, max(24, math.ceil((b.at - a.at) / FINE))) + 1)[1:])
        self.source = np.concatenate(points)
        middles = (self.source[1:] + self.source[:-1]) / 2
        speeds = np.clip(values_at(curve, middles), low, high)
        self.out = np.concatenate([[0.0], np.cumsum(np.diff(self.source) / speeds)])
        self._first, self._last = (min(high, max(low, m.value)) for m in (curve.marks[0], curve.marks[-1]))

    def out_of(self, source):
        """Seconds of the finished video after the first mark."""
        return _along(source, self.source, self.out, 1 / self._first, 1 / self._last)

    def source_of(self, out):
        return _along(out, self.out, self.source, self._first, self._last)

    def speed(self, source: float) -> float:
        low, high = self._limits
        return min(high, max(low, value_at(self._curve, source)))


@lru_cache(maxsize=512)
def _pace(curve: Curve, low: float, high: float) -> Pace:
    return Pace(curve, low, high)


def pace_of(settings: Moving) -> Pace | None:
    """None when the speed of the clip stays the same."""
    if not settings.curves or (curve := curve_of(settings, "speed")) is None:
        return None
    return _pace(curve, *limits(type(settings), "speed"))
