"""How an overlay comes, goes, and moves while it is there.

`pose` says where it is at one time, compared with its own place. Coming and going use the same ways: what is drawn
depends only on the time, so the preview and the export show the same.
"""

import math
from dataclasses import dataclass

from ..fx.tools import dice
from ..plan.schema import Format, OverlaySettings
from .stage import out_fast, pop_in

FLICKER = (1, 0, 0, 1, 0, 1, 1, 0, 1, 1)


@dataclass(frozen=True)
class Pose:
    x: float = 0.0  # how far it is from its place, as shares of the video
    y: float = 0.0
    size: float = 1.0
    there: float = 1.0  # how much of it is seen
    turn: float = 0.0  # degrees
    wide: float = 1.0  # squeezed
    high: float = 1.0
    shown: float = 1.0  # up to where a wipe is
    blur: float = 0.0  # from 0 to 1
    fine: bool = False  # it moves slowly: its place needs parts of a pixel

    @property
    def bent(self) -> bool:
        """It is more than larger, smaller or in another place."""
        return self.fine or bool(self.turn) or self.wide != 1 or self.high != 1 or self.shown < 1 or self.blur > 0


REST = Pose()


def settled(share: float) -> float:
    """Slow at both ends."""
    return share * share * (3 - 2 * share)


def elastic(share: float) -> float:
    """Too far, back, and again."""
    return 1.0 if share >= 1 else 1 - 2 ** (-9 * share) * math.cos(share * math.tau * 1.75)


def fallen(share: float) -> float:
    """Like a ball that is let go: it jumps up again twice."""
    for start, length, top in ((0.0, 0.45, 0.0), (0.45, 0.32, 0.16), (0.77, 0.23, 0.04)):
        if share < start + length:
            here = (share - start) / length
            return here * here if not start else 1 - top * 4 * here * (1 - here)
    return 1.0


def _outside(s: OverlaySettings, shape: Format) -> tuple[float, float, float]:
    """How far it is to the left or right, to the top, and to the bottom, until nothing of it is seen."""
    if s.look == "full":
        return (-1.0 if s.x < 0.5 else 1.0), -1.0, 1.0
    short = min(shape.width, shape.height)
    side, up = s.size * 0.75 * short / shape.width, s.size * 0.75 * short / shape.height
    return (-(s.x + side) if s.x < 0.5 else 1 - s.x + side), -(s.y + up), 1 - s.y + up


def _hung(angle: float, s: OverlaySettings, shape: Format) -> tuple[float, float]:
    """How far its middle moves when it turns around the middle of its top."""
    half, turn, short = s.size / 2, math.radians(angle), min(shape.width, shape.height)
    return -half * math.sin(turn) * short / shape.width, half * (math.cos(turn) - 1) * short / shape.height


def _way(how: str, share: float, leaves: bool, s: OverlaySettings, shape: Format) -> dict:
    """`share` is 0 when nothing of it is there, and 1 when it is in its place."""
    far = (1 - share) ** 2 if leaves else 1 - out_fast(share)
    side, top, bottom = _outside(s, shape)
    if how == "pop":
        return {"size": 1 - far if leaves else pop_in(share)}
    if how == "fade":
        return {"there": share}
    if how == "slide":
        return {"y": far} if s.look == "full" else {"x": side * far}
    if how == "rise":
        return {"y": bottom * (far if leaves else 1 - pop_in(share))}
    if how == "drop":
        return {"y": bottom * far if leaves else top * (1 - fallen(share))}
    if how == "grow":
        return {"size": settled(share), "there": min(1.0, share * 3)}
    if how == "slam":
        return {"size": 1 + (0.7 if leaves else 1.8) * far, "there": share if leaves else min(1.0, share * 2.2)}
    if how == "spin":
        return {"size": 1 - far, "turn": (220 if leaves else -260) * far}
    if how == "flip":
        return {"wide": max(0.02, math.sin(math.pi / 2 * (share if leaves else min(1.0, out_fast(share))))), "there": min(1.0, share * 4)}
    if how == "swing":
        angle = -75 * far if leaves else 70 * math.cos(share * math.tau * 1.25) * (1 - share) ** 1.6
        x, y = _hung(angle, s, shape)
        return {"turn": angle, "x": x, "y": y, "there": min(1.0, share * 4)}
    if how == "bounce":
        return {"size": 1 - far if leaves else max(0.0, elastic(share))}
    if how == "roll":
        return {"x": side * far, "turn": math.copysign(320, side) * far}
    if how == "wipe":
        return {"shown": settled(share)}
    if how == "blur":
        return {"blur": 1 - settled(share), "there": min(1.0, share * 1.6), "size": 1 + 0.12 * (1 - settled(share))}
    if how == "flicker":
        return {"there": float(FLICKER[min(len(FLICKER) - 1, int(share * len(FLICKER)))])}
    return {}


def _loop(s: OverlaySettings, at: float, left: float, shape: Format) -> dict:
    """What it does while it is there. It starts softly."""
    much = 2 * s.loop_strength * min(1.0, at / 0.4 + 0.02)
    turns = 0.25 * 16**s.loop_speed * at  # from one in four seconds to four in a second
    wave, short = math.sin(math.tau * turns), min(shape.width, shape.height)
    if s.loop == "float":
        return {"y": -0.022 * much * wave * short / shape.height, "turn": 1.2 * much * math.sin(math.tau * turns * 0.5)}
    if s.loop == "wiggle":
        return {"turn": 5 * much * wave}
    if s.loop == "pulse":
        return {"size": 1 + 0.06 * much * wave}
    if s.loop == "heartbeat":
        here = turns % 1
        beat = math.exp(-(((here - 0.12) / 0.06) ** 2)) + 0.6 * math.exp(-(((here - 0.34) / 0.07) ** 2))
        return {"size": 1 + 0.14 * much * beat}
    if s.loop == "swing":
        angle = 9 * much * wave
        x, y = _hung(angle, s, shape)
        return {"turn": angle, "x": x, "y": y}
    if s.loop == "spin":
        return {"turn": 360 * turns}
    if s.loop == "shake":
        step = int(at * 24)
        chance = dice(s.seed, step)
        x, y, turn = (float(n) * 2 - 1 for n in chance.random(3))
        power = much * (0.4 + s.loop_speed)
        return {"x": 0.009 * power * x * short / shape.width, "y": 0.009 * power * y * short / shape.height, "turn": 1.6 * power * turn}
    if s.loop == "bounce":
        return {"y": -0.05 * much * abs(math.sin(math.pi * turns)) * short / shape.height}
    if s.loop == "orbit":
        return {"x": 0.025 * much * math.cos(math.tau * turns) * short / shape.width, "y": 0.025 * much * wave * short / shape.height}
    if s.loop == "jelly":
        return {"wide": 1 + 0.07 * much * wave, "high": 1 - 0.07 * much * wave}
    if s.loop == "drift":
        return {"size": 1 + 0.16 * 2 * s.loop_strength * at / max(0.1, at + left)}
    if s.loop == "blink":
        return {"there": 1.0 if turns % 1 < 0.6 else 1 - min(1.0, 2 * s.loop_strength)}
    return {}


def pose(s: OverlaySettings, at: float, left: float, comes: bool, leaves: bool, shape: Format) -> Pose:
    """`at` and `left` are seconds after it came, and until it goes."""
    come = min(1.0, at / s.come) if comes and s.enter != "none" else 1.0
    leave = s.enter if s.leave == "same" else s.leave
    stay = min(1.0, max(0.0, left / s.go)) if leaves and leave != "none" else 1.0
    parts = []
    for how, share, goes in ((s.enter, come, False), (leave, stay, True)):
        if share < 1:
            parts.append(_way("fade" if s.look == "full" and how == "pop" else how, share, goes, s, shape))
    if s.loop != "none" and s.loop_strength:
        parts.append(_loop(s, at, left, shape))
    if not parts:
        return REST if s.opacity == 1 else Pose(there=s.opacity)
    all_of = lambda name: math.prod(p.get(name, 1.0) for p in parts)  # noqa: E731
    sum_of = lambda name: sum(p.get(name, 0.0) for p in parts)  # noqa: E731
    return Pose(
        x=sum_of("x"), y=sum_of("y"), size=round(max(0.0, all_of("size")), 4), there=round(all_of("there") * s.opacity, 3), turn=round(sum_of("turn"), 3),
        wide=round(all_of("wide"), 4), high=round(all_of("high"), 4), shown=round(all_of("shown"), 3), blur=round(max(p.get("blur", 0.0) for p in parts), 3),
        fine=s.loop not in ("none", "blink") and bool(s.loop_strength),
    )  # fmt: skip
