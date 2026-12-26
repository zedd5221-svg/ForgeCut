"""How titles, motion graphics and 3D things come and go. Everything is worked out from the time, so any moment can be drawn alone."""

import math

from .kinds import Now

COMES, LEAVES = 0.65, 0.4  # seconds, less in a short one
SPREAD = 0.55  # seconds between the first and the last of several things


def clamp(t: float) -> float:
    return min(1.0, max(0.0, t))


def out(t: float) -> float:
    """Quick, then slower."""
    return 1 - (1 - clamp(t)) ** 3


def both(t: float) -> float:
    """Slow, quick, slow."""
    t = clamp(t)
    return 4 * t**3 if t < 0.5 else 1 - (2 - 2 * t) ** 3 / 2


def back(t: float, much: float = 1.6) -> float:
    """A little too far, and back."""
    t = clamp(t) - 1
    return 1 + (much + 1) * t**3 + much * t**2


def spring(t: float) -> float:
    t = clamp(t)
    return 1.0 if t >= 1 else 1 - math.exp(-6.2 * t) * math.cos(11.5 * t)


def bounce(t: float) -> float:
    """Like a ball that falls."""
    t = clamp(t)
    for width, middle, low in ((1 / 2.75, 0, 0), (2 / 2.75, 1.5 / 2.75, 0.75), (2.5 / 2.75, 2.25 / 2.75, 0.9375), (1, 2.625 / 2.75, 0.984375)):
        if t <= width:
            return min(1.0, 7.5625 * (t - middle) ** 2 + low)
    return 1.0


def _short(n: Now) -> float:
    return min(1.0, n.length / 2.4)


def coming(n: Now, place: float = 0.0, seconds: float = COMES, spread: float = SPREAD) -> float:
    """From 0 to 1 while it comes. `place` from 0 to 1 is when it is its turn among others."""
    k = _short(n)
    return clamp((n.at + 1 / 60 - place * spread * k) / (seconds * k))


def staying(n: Now, seconds: float = LEAVES) -> float:
    """1 until it goes away, then down to 0 at the end."""
    return clamp((n.left + 1 / 60) / (seconds * _short(n)))


def there(n: Now, place: float = 0.0, seconds: float = COMES, spread: float = SPREAD) -> float:
    """How much of it is there: it comes, stays and goes."""
    return min(out(coming(n, place, seconds, spread)), both(staying(n)))
