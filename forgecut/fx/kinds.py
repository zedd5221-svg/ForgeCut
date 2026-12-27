"""What an effect is, and the list of all of them."""

import math
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from ..plan.schema import EffectSettings

GROUPS = {
    "glitch": "Glitch and retro", "light": "Light", "camera": "Camera moves", "blur": "Blur and focus", "lens": "Lens and mirrors",
    "art": "Cartoon and art", "color": "Color", "weather": "Weather and party", "frame": "Frames and text", "person": "Around the person",
    "studio": "Studio: bend, wrap, break",
    "title": "Titles", "shape": "Shapes", "graphic": "Motion graphics", "space": "3D", "story": "Documentary",
}  # fmt: skip
DRAWN = ("title", "shape", "graphic", "space", "story")  # these are things of their own, and not a change of the picture
POINTS = ("callout", "arrow_drawn", "circle_drawn", "burst_pop", "pointer_3d")  # of these, the ones that show a place in the picture
SLIDERS = ("zoom", "move_x", "move_y", "strength", "size", "amount", "speed", "angle", "tilt_x", "tilt_y", "turn_x", "turn_y", "x", "y", "blur",
           "wide", "high", "count", "corner", "morph", "border", "begin", "until", "shift", "shadow", "glow")  # fmt: skip
CHOICES = ("shape", "becomes", "skin", "line", "tip", "way")  # settings with a list to choose from
LABELS = {
    "strength": "Strength", "amount": "How much", "size": "Size", "speed": "Speed", "angle": "Direction", "x": "Left, right", "y": "Up, down",
    "color": "Color", "color2": "Second color", "text": "Text", "zoom": "Zoom", "move_x": "Left, right", "move_y": "Up, down", "tilt_x": "Tilt back", "tilt_y": "Tilt to the side",
    "blur": "Motion blur", "edge": "Around the picture", "turn_x": "Tilt back", "turn_y": "Turn around", "color3": "Third color", "font": "Font", "way": "How it comes and goes",
    "skin": "Made of", "shape": "Shape", "media_id": "Your file", "wide": "Width", "high": "Height", "corner": "Round corners", "count": "Corners", "morph": "How far it changed",
    "border": "Border", "begin": "Drawn from", "until": "Drawn to", "shift": "Moved along", "shadow": "Shadow", "glow": "Glow", "becomes": "Turns into", "line": "Line", "tip": "Ends",
}  # fmt: skip


@dataclass(frozen=True)
class Now:
    """The moment of the effect."""

    at: float  # seconds after it started
    left: float  # seconds until it ends
    person: np.ndarray | None = None  # where the person is, from 0 to 255, as large as the picture
    motion: np.ndarray | None = None  # where everything comes from since the picture before, see `render/motion.py`
    past: EffectSettings | None = None  # what the settings were one picture earlier, when they change
    song: float | None = None  # where the song of a coding edit is now, in seconds of its file
    film: object = None  # the file of the user in it: a picture (blue, green, red, how solid it is), or a `Mesh` of a 3D model

    @property
    def length(self) -> float:
        return self.at + self.left

    @property
    def share(self) -> float:
        return min(1.0, max(0.0, self.at / max(1e-6, self.length)))


Draw = Callable[[np.ndarray, EffectSettings, Now], np.ndarray]


@dataclass(frozen=True)
class Knob:
    name: str
    label: str
    normal: float | str
    options: tuple[tuple[str, str], ...] = ()  # to choose from, each with its name
    many_lines: bool = False  # a text that can have several lines


@dataclass(frozen=True)
class Kind:
    id: str
    name: str
    group: str
    about: str
    draw: Draw
    knobs: dict[str, Knob]
    long: float  # seconds of a new one
    whole: bool  # it is usually for the whole video
    mixes: bool  # it draws all of itself, and the strength says how much of that is seen
    person: bool  # it needs to know where the person is
    sides: bool  # it can also be only on the person, or only behind
    fades: tuple[float, float]
    words: str  # more to search for
    motion: bool = False  # it needs to know how the picture moves
    alone: bool = False  # it needs to know where the person is, but is also seen when nobody is there
    where: str = "all"  # of a new one
    only: tuple[tuple[str, tuple[str, tuple[str, ...]]], ...] = ()  # settings that do something only with some choices
    parts: tuple[tuple[str, tuple[str, ...]], ...] = ()  # its settings under headings, when there are many
    timed: bool = False  # it comes and goes in a way of its own, in the seconds of `fade_in` and `fade_out`

    def uses(self, name: str, settings: dict) -> bool:
        """Whether this setting does something now. The color of a gold thing doesn't."""
        if name == "text" and settings.get("code"):  # it types the words of a song
            return False
        if name not in self.knobs:
            return False
        needs = dict(self.only).get(name)
        return needs is None or any(settings.get(other) in needs[1] and self.uses(other, settings) for other in needs[0].split())


KINDS: dict[str, Kind] = {}
LONG = 3.0  # seconds of a new Fusion effect


def effect(id: str, name: str, group: str, about: str, *, long: float = 2.0, whole: bool = False, mixes: bool = False, person: bool = False, sides: bool = True,
           fades: tuple[float, float] = (0.0, 0.0), words: str = "", motion: bool = False, alone: bool = False, where: str = "all",
           only: dict[str, tuple[str, tuple[str, ...]]] | None = None, parts: dict[str, tuple[str, ...]] | None = None, timed: bool = False, **knobs):  # fmt: skip
    """`only` says which settings need a choice to do something, such as `{"color": ("skin", ("clay", "metal"))}`. Of several names one is enough: `"shape becomes"`. `knobs` are the settings it uses, each with its normal value, or with that and a name of its own, and for `CHOICES` a list."""

    def add(draw: Draw) -> Draw:
        mine = {}
        for key, value in knobs.items():
            normal, label, options = (*value, {})[:3] if isinstance(value, tuple) else (value, LABELS[key], {})
            mine[key] = Knob(key, label, normal, tuple(options.items()), key == "text" and group in DRAWN)
        KINDS[id] = Kind(id, name, group, about, draw, mine, long, whole, mixes, person, sides and not person, fades, words, motion, alone, where, tuple((only or {}).items()), tuple((parts or {}).items()), timed)
        return draw

    return add


def defaults(kind: str) -> dict:
    """The settings of a new one."""
    this = KINDS[kind]
    given = {k.name: k.normal for k in this.knobs.values()}
    if "strength" not in given and this.mixes:
        given["strength"] = 1.0
    return EffectSettings(kind=kind, fade_in=this.fades[0], fade_out=this.fades[1], where=this.where, **given).model_dump()


def name_of(kind: str) -> str:
    return KINDS[kind].name if kind in KINDS else "Fusion effect" if kind == "fusion" else "Unknown effect"


FLASHING = {"strobe": (1.0, 8.0), "siren": (0.5, 3.0), "flicker": (2.0, 12.0)}  # flashes in a second, at the lowest and the highest speed
SAFE_FLASHES = 3  # in a second; more can give some people a seizure


def safe_speed(kind: str) -> float:
    """The highest speed that doesn't flash too often."""
    low, high = FLASHING[kind]
    return math.floor(min(1.0, max(0.0, math.log(SAFE_FLASHES / low) / math.log(high / low))) * 100) / 100


def flashes(settings: EffectSettings) -> float:
    """How many times in a second the whole picture flashes."""
    if settings.comp is not None:
        return max((flashes(n.settings) for n in settings.comp.nodes if n.kind == "effect" and n.on), default=0.0)
    if settings.kind not in FLASHING or _most(settings, "strength") < 0.35 or settings.where != "all":
        return 0.0
    low, high = FLASHING[settings.kind]
    return low * (high / low) ** min(1.0, _most(settings, "speed"))


def _most(settings: EffectSettings, name: str) -> float:
    """The highest value that this setting ever has."""
    marks = next((c.marks for c in settings.curves if c.name == name), ())
    return max((m.value for m in marks), default=getattr(settings, name))


def calmer(settings: EffectSettings) -> EffectSettings:
    """The same effect, and in a Fusion effect the same boxes, but nothing flashes too often."""
    if settings.comp is not None:
        nodes = tuple(n.model_copy(update={"settings": calmer(n.settings)}) if n.kind == "effect" else n for n in settings.comp.nodes)
        return settings.model_copy(update={"comp": settings.comp.model_copy(update={"nodes": nodes})})
    if flashes(settings) <= SAFE_FLASHES + 0.05:
        return settings
    return settings.model_copy(update={"speed": safe_speed(settings.kind), "curves": tuple(c for c in settings.curves if c.name != "speed")})
