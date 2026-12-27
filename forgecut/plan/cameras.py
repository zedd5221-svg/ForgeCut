"""Ready-made moves of the camera, and nulls that are useful at once. They are ordinary settings with marks: everything
can be changed afterwards."""

from collections.abc import Callable
from dataclasses import dataclass

from .curves import limits
from .schema import CameraSettings, Curve, Mark, NullSettings

EASE = (0.42, 0.0, 0.58, 1.0)
SLOWS = (0.12, 0.72, 0.24, 1.0)  # starts at once, and arrives slowly
SPEEDS_UP = (0.7, 0.0, 0.84, 0.0)
EVEN = (0.33, 0.33, 0.67, 0.67)


@dataclass(frozen=True)
class Move:
    id: str
    name: str
    about: str
    long: float  # seconds
    make: Callable[[float, float], dict]  # of its length, and how much it moves: 1 is normal


MOVES: dict[str, Move] = {}
NULLS: dict[str, Move] = {}


def _kept(where: dict[str, Move], name: str, title: str, about: str, long: float):
    def keep(make):
        where[name] = Move(name, title, about, long, make)
        return make

    return keep


def _way(name: str, *points: tuple[float, float], bend: tuple = EASE) -> Curve:
    """`points` are moments in seconds and values."""
    marks, last = [], -1.0
    for at, value in points:
        at = max(at, last + 0.02)
        marks.append(Mark(at=round(at, 4), value=round(value, 5), bend=bend))
        last = at
    return Curve(name=name, marks=tuple(marks))


def camera(move: str, long: float | None = None, much: float = 1.0) -> CameraSettings:
    """`long` is how many seconds it has."""
    this = MOVES[move]
    settings = this.make(max(0.3, long or this.long), much)
    curves = tuple(sorted(settings.pop("curves", ()), key=lambda c: c.name))
    return CameraSettings.model_validate({"move": move, **settings, "curves": curves})


def null(kind: str = "still", long: float | None = None, much: float = 1.0, name: str = "Null") -> NullSettings:
    this = NULLS[kind]
    settings = this.make(max(0.3, long or this.long), much)
    curves = tuple(sorted(settings.pop("curves", ()), key=lambda c: c.name))
    return NullSettings.model_validate({"name": name, **settings, "curves": curves})


def times(settings: CameraSettings | NullSettings, much: float) -> CameraSettings | NullSettings:
    """The same move, softer or stronger."""
    calm = type(settings)()
    ends = {name: limits(type(settings), name) for name in settings.MOVES}

    def changed(name: str, value: float) -> float:
        if name in ("focus", "behind", "depth"):
            return value
        rest = getattr(calm, name)
        new = max(1e-6, value / rest) ** much * rest if name in ("size", "zoom") else rest + (value - rest) * much
        low, high = ends[name]
        return round(min(high, max(low, new)), 5)

    new = {name: changed(name, getattr(settings, name)) for name in settings.MOVES}
    curves = tuple(c.model_copy(update={"marks": tuple(m.model_copy(update={"value": changed(c.name, m.value)}) for m in c.marks)}) for c in settings.curves)
    return settings.model_copy(update=new | {"curves": curves})


# The camera


@_kept(MOVES, "free", "Camera", "Stands still. Move it by hand, and put marks", 5.0)
def _(long, much):
    return {}


@_kept(MOVES, "push_in", "Push in", "Slowly comes closer, through the depth", 5.0)
def _(long, much):
    return {"curves": (_way("z", (0, 0), (long, 0.75 * much)),)}


@_kept(MOVES, "pull_back", "Pull back", "Starts close and goes back", 5.0)
def _(long, much):
    return {"curves": (_way("z", (0, 0.85 * much), (long, 0), bend=SLOWS),)}


@_kept(MOVES, "slide_right", "Slide to the right", "What is near passes quicker than what is far", 5.0)
def _(long, much):
    return {"z": 0.25, "curves": (_way("x", (0, 0.5 - 0.17 * much), (long, 0.5 + 0.17 * much)),)}


@_kept(MOVES, "slide_left", "Slide to the left", "What is near passes quicker than what is far", 5.0)
def _(long, much):
    return {"z": 0.25, "curves": (_way("x", (0, 0.5 + 0.17 * much), (long, 0.5 - 0.17 * much)),)}


@_kept(MOVES, "crane_up", "Crane", "Rises and looks down", 5.0)
def _(long, much):
    return {"z": 0.3, "curves": (_way("y", (0, 0.5 + 0.12 * much), (long, 0.5 - 0.1 * much)), _way("tilt_x", (0, -9 * much), (long, 11 * much)))}


@_kept(MOVES, "orbit", "Orbit", "Goes around the picture", 6.0)
def _(long, much):
    return {"z": 0.35, "curves": (_way("tilt_y", (0, -17 * much), (long, 17 * much)),)}


@_kept(MOVES, "dolly_zoom", "Dolly zoom", "The middle keeps its size while everything behind it grows: the feeling of falling", 3.0)
def _(long, much):
    far = 50 * 1.6 / 36
    back = min(1.35, 0.95 * much)
    # Closer, while the lens shows as much less: what is at the usual depth stays as large as it is.
    steps = [(n / 6, back * (n / 6) ** 1.0) for n in range(7)]
    return {"behind": 2.2, "curves": (_way("z", *((t * long, z) for t, z in steps), bend=EVEN), _way("zoom", *((t * long, (far - z) / far) for t, z in steps), bend=EVEN))}


@_kept(MOVES, "fly_through", "Fly through", "Flies past everything that lies in front, to the video", 4.0)
def _(long, much):
    return {"behind": 2.5, "trail": 0.5, "curves": (_way("z", (0, -0.6 * much), (long * 0.35, 0.1), (long, 3.0)),)}


@_kept(MOVES, "rack_focus", "Change the focus", "First the video is sharp, then what lies in front of it", 3.5)
def _(long, much):
    return {"z": 0.15, "blur": min(1.0, 0.6 * much), "curves": (_way("focus", (long * 0.3, 1.0), (long * 0.62, 0.0)),)}


@_kept(MOVES, "handheld", "Handheld", "Small moves, like filmed by hand", 6.0)
def _(long, much):
    return {"z": 0.12, "shake": min(1.0, 0.32 * much), "shake_speed": 0.25}


@_kept(MOVES, "quake", "Quake", "Shakes hard and calms down", 1.2)
def _(long, much):
    return {"z": 0.25, "shake_speed": 0.85, "trail": 0.6, "curves": (_way("shake", (0, min(1.0, 0.95 * much)), (long, 0), bend=SLOWS),)}


@_kept(MOVES, "whip", "Whip pan", "Races in from the side with a lot of blur", 0.7)
def _(long, much):
    return {"trail": 1.0, "curves": (_way("x", (0, 0.5 - 1.6 * much), (long * 0.75, 0.52), (long, 0.5), bend=SLOWS),)}


@_kept(MOVES, "drone", "Drone", "Comes down from above and turns level", 5.0)
def _(long, much):
    return {
        "curves": (
            _way("z", (0, -0.9 * much), (long, 0.25), bend=SLOWS), _way("tilt_x", (0, min(60, 34 * much)), (long, 0), bend=SLOWS),
            _way("tilt_y", (0, -14 * much), (long, 0), bend=SLOWS), _way("turn", (0, 7 * much), (long, 0), bend=SLOWS),
        )
    }  # fmt: skip


@_kept(MOVES, "roll_in", "Roll in", "Turns level while it comes closer", 2.0)
def _(long, much):
    return {"trail": 0.6, "curves": (_way("turn", (0, -95 * much), (long, 0), bend=SLOWS), _way("z", (0, -1.4 * much), (long, 0), bend=SLOWS))}


@_kept(MOVES, "hit", "Punch in", "Jumps closer on a beat and stays", 1.0)
def _(long, much):
    return {"trail": 0.6, "shake_speed": 0.8, "curves": (_way("z", (0, 0), (min(0.16, long / 3), 0.8 * much), (long, 0.62 * much), bend=SLOWS), _way("shake", (0, min(1.0, 0.7 * much)), (long, 0), bend=SLOWS))}


# Nulls


@_kept(NULLS, "still", "Null", "What follows it moves, grows and turns together", 5.0)
def _(long, much):
    return {}


@_kept(NULLS, "spins", "Null that spins", "Everything that follows it goes around it", 4.0)
def _(long, much):
    return {"curves": (_way("turn", (0, 0), (long, 360 * much), bend=EVEN),)}


@_kept(NULLS, "grows", "Null that grows", "Everything that follows it comes out of it", 1.2)
def _(long, much):
    long = min(long, 1.2)
    return {"curves": (_way("size", (0, 0.02), (long * 0.7, 1 + 0.09 * much), (long, 1), bend=SLOWS),)}


@_kept(NULLS, "wiggles", "Null that wiggles", "Everything that follows it wiggles the same way", 5.0)
def _(long, much):
    return {"wiggle": min(1.0, 0.45 * much)}


@_kept(NULLS, "swings", "Null that swings", "Everything that follows it swings from side to side", 4.0)
def _(long, much):
    steps = max(2, round(long / 0.9))
    return {"y": 0.0, "curves": (_way("turn", *((n * long / steps, 11 * much * (1 if n % 2 else -1)) for n in range(steps + 1))),)}


@_kept(NULLS, "turns", "Null that turns in 3D", "Everything that follows it turns like one sign", 4.0)
def _(long, much):
    return {"curves": (_way("tilt_y", (0, -42 * much), (long / 2, 42 * much), (long, -42 * much)),)}
