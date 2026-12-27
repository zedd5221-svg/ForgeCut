"""What a genre is: the feeling of an edit, as numbers. Every genre is one JSON file, so a new one needs no code.

A genre never sets the shape of the video. What the user chooses in a window, or changes by hand, wins.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from ..plan.schema import CaptionStyle, ColorSettings, EffectSettings, Fraction, GenreUse, HexColor, Loop, OverlayLook, Seconds, Signed, TransitionKind, Way

LEVELS = {"light": 0.6, "normal": 1.0, "strong": 1.4}
STRENGTHS = ("light", "normal", "aggressive")
Id = Annotated[str, Field(pattern=r"^[a-z0-9_]{1,64}$")]


class Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Cutting(Model):
    strength: Literal["light", "normal", "aggressive"] = "normal"
    shots: float | None = Field(default=None, ge=0.8, le=60, description="Seconds of one shot at the start, for a video without speech. None leaves the scenes as long as they are")
    ending: float = Field(default=1, ge=0.3, le=3, description="How long the shots and the time between effects are at the end, compared with the start")
    punchline: Seconds = Field(default=0, le=2, description="Seconds of the pause before a punchline that stay")
    slow: float = Field(default=1, ge=0.25, le=1, description="The speed of slow motion, for shots without speech. 1 is none")
    scare: bool = Field(default=False, description="A sudden cut and a hard zoom at the strongest moment")


class Zooms(Model):
    words: bool = Field(default=True, description="A quick zoom on important words")
    action: bool = Field(default=False, description="A quick zoom where the most happens, when nobody talks")
    slow: Literal["never", "without_speech", "always"] = Field(default="without_speech", description="Slowly closer in long shots")
    strength: float = Field(default=1.18, ge=1, le=2)
    slow_strength: float = Field(default=1.12, ge=1, le=2)
    every: float = Field(default=4.5, ge=2.5, le=60, description="Seconds at least from one zoom to the next. A reel gets them faster")
    opening: float = Field(default=1, ge=1, le=2.5, description="How close the first picture is. It goes back at once. 1 is not at all")


class Transitions(Model):
    kinds: dict[TransitionKind, Annotated[float, Field(gt=0, le=1)]] = Field(default={}, description="How often each kind is used. None means hard cuts")
    share: Fraction = Field(default=1, description="How many of the scene changes get one")
    every: Seconds = Field(default=2.5, description="Seconds at least between two")
    length: float = Field(default=0.6, ge=0.1, le=5)
    opening: TransitionKind | None = Field(default=None, description="How the video starts")
    closing: TransitionKind | None = Field(default=None, description="How the video ends")
    edge_length: float = Field(default=1, ge=0.1, le=5)


class Effects(Model):
    """Video effects, by the names from `fx/`. One that is not known there is left out."""

    kinds: dict[Id, Annotated[float, Field(gt=0, le=1)]] = Field(default={}, description="How often each is used, on important words, with the zooms and at new scenes")
    every: float = Field(default=8, ge=2.5, le=120, description="Seconds at least from one to the next")
    strength: float = Field(default=1, ge=0.1, le=2, description="Compared with the normal strength of each")
    words: bool = Field(default=False, description="What is said can bring its own effect, such as snow")
    whole: dict[Id, Fraction] = Field(default={}, description="Over the whole video, with how strong each is")
    settings: dict[Id, EffectSettings] = Field(default={}, description="All settings of those that are not as usual")


class Graphics(Model):
    """Paper that moves into the picture, with words of the speaker on it."""

    style: Literal["none", "paper"] = "none"
    long: float = Field(default=5, ge=2.5, le=20, description="Seconds that one stays")
    gap: float = Field(default=3, ge=0, le=60, description="Seconds of the plain video between two")
    opening: bool = Field(default=True, description="The video is seen for a moment before the first one")
    lists: bool = Field(default=True, description="What is counted up gets a page")
    ending: bool = Field(default=True, description="At the end the video becomes a picture on the page")
    color: HexColor = "#FFD93B"
    accent: HexColor = "#2FA39B"
    paper: HexColor = "#EFE9DB"
    font: str = Field(default="Impact", max_length=60)


class Overlays(Model):
    """Pictures of what is said: the user's own, or a stand-in for the user to replace."""

    style: Literal["none", OverlayLook] = "none"
    every: float = Field(default=7, ge=2, le=120, description="Seconds at least from one to the next")
    long: float = Field(default=2.4, ge=1, le=20, description="Seconds that one stays")
    size: float = Field(default=0.42, ge=0.1, le=1, description="Its longest side, compared with the short side of the video")
    enter: Way = "pop"
    leave: Literal["same", Way] = "same"
    loop: Loop = Field(default="none", description="What it does while it is there")
    loop_strength: Fraction = 0.5
    label: bool = Field(default=False, description="The word is also below the user's own pictures")
    color: HexColor = "#FFD93B"
    accent: HexColor = "#7CD5F3"


class Captions(Model):
    style: CaptionStyle = "highlight"
    size: float = Field(default=1, ge=0.5, le=2, description="Compared with the normal size of the style")
    share: Fraction = Field(default=1, description="How many of the lines are shown: the important ones")


class Music(Model):
    moods: tuple[str, ...] = Field(default=(), description="Words to look for in the names of the user's own songs and folders")
    volume: float = Field(default=0.3, ge=0, le=1)
    duck: Fraction = 0.6


class Sounds(Model):
    volume: float = Field(default=0.35, ge=0, le=1)
    every: float = Field(default=4.5, ge=2.5, le=60)


class Suits(Model):
    """For which videos it is good. From -1 (the opposite) to 1."""

    speech: Signed = 0
    motion: Signed = 0
    faces: Signed = 0
    scenes: Signed = Field(default=0, description="Many scene changes")
    words: tuple[str, ...] = Field(default=(), description="Words that point to this genre when they are said")
    why: str = Field(default="", max_length=120, description="What it does for such a video")
    shape: Literal["", "reel"] = Field(default="", description="The shape it looks best in. The Auto Edit window then starts with it")


class Genre(Model):
    version: Literal[1] = 1
    id: Id
    name: str = Field(min_length=1, max_length=40)
    about: str = Field(default="", max_length=100)
    group: Literal["", "social", "film", "topic", "work"] = Field(default="", description="The button of the gallery that shows it")
    sample: tuple[str, ...] = Field(default=("hills", "street"), min_length=1, max_length=4, description="The painted scenes of the card")
    cutting: Cutting = Cutting()
    zooms: Zooms = Zooms()
    transitions: Transitions = Transitions()
    effects: Effects = Effects()
    graphics: Graphics = Graphics()
    overlays: Overlays = Overlays()
    colors: ColorSettings = ColorSettings()
    captions: Captions = Captions()
    music: Music = Music()
    sounds: Sounds = Sounds()
    suits: Suits = Suits()


CLEAN = Genre(id="clean", name="Clean", about="Simple cuts and calm zooms, with the colors as they are", overlays=Overlays(style="card", every=8, enter="fade"))


def _between(a: float, b: float, share: float) -> float:
    return round(a * share + b * (1 - share), 4)


def mix(a: Genre, b: Genre, share: float) -> Genre:
    """This much of `a`, and the rest of `b`. Numbers meet in between. What can't be halved comes from the larger part."""
    main, other = (a, b) if share >= 0.5 else (b, a)
    part = max(share, 1 - share)

    def numbers(name: str, *fields: str) -> dict:
        x, y = getattr(main, name), getattr(other, name)
        return {field: _between(getattr(x, field), getattr(y, field), part) for field in fields}

    shots = (main.cutting.shots, other.cutting.shots)
    kinds = {kind: _between(main.transitions.kinds.get(kind, 0), other.transitions.kinds.get(kind, 0), part) for kind in (*main.transitions.kinds, *other.transitions.kinds)}
    one, two = main.transitions, other.transitions
    has = [t for t in (one, two) if t.kinds]
    passing = {name: getattr(has[0], name) if len(has) == 1 else _between(getattr(one, name), getattr(two, name), part) for name in ("every", "length")} if has else {}
    fx = [g.effects for g in (main, other) if g.effects.kinds]
    weights = {kind: _between(main.effects.kinds.get(kind, 0), other.effects.kinds.get(kind, 0), part) for kind in (*main.effects.kinds, *other.effects.kinds)}
    effects = main.effects.model_copy(update=(numbers("effects", "every", "strength") if len(fx) > 1 else {name: getattr(fx[0], name) for name in ("every", "strength")} if fx else {}) | {
        "kinds": weights, "settings": other.effects.settings | main.effects.settings, "words": main.effects.words or other.effects.words and part <= 0.6,
    })  # fmt: skip
    paper = main.graphics if main.graphics.style != "none" or part > 0.6 else other.graphics
    shown = [g.overlays for g in (main, other) if g.overlays.style != "none"]
    over = numbers("overlays", "every", "long", "size") if len(shown) > 1 else {}
    colors = numbers("colors", "brightness", "contrast", "saturation", "temperature", "vignette", "grain")
    if main.colors.look == other.colors.look:
        colors |= numbers("colors", "intensity")
    elif main.colors.look != "none":
        colors["intensity"] = round(main.colors.intensity * part, 4)
    return main.model_copy(update={
        "id": a.id, "name": f"{a.name} + {b.name}"[:40],
        "cutting": main.cutting.model_copy(update=numbers("cutting", "ending", "punchline", "slow") | {"shots": _between(*shots, part) if all(shots) else shots[0]}),
        "zooms": main.zooms.model_copy(update=numbers("zooms", "strength", "slow_strength", "every", "opening")),
        "graphics": paper, "effects": effects,
        "overlays": (shown[0] if shown and (part <= 0.6 or main.overlays.style != "none") else main.overlays).model_copy(update=over),
        "transitions": one.model_copy(update=numbers("transitions", "edge_length") | passing | {"kinds": kinds, "share": _between(one.share * bool(one.kinds), two.share * bool(two.kinds), part)}),
        "colors": main.colors.model_copy(update=colors),
        "captions": main.captions.model_copy(update=numbers("captions", "size", "share")),
        "music": main.music.model_copy(update=numbers("music", "volume", "duck") | {"moods": tuple(dict.fromkeys((*main.music.moods, *other.music.moods)))}),
        "sounds": main.sounds.model_copy(update=numbers("sounds", "volume", "every")),
    })  # fmt: skip


def with_level(genre: Genre, level: str) -> Genre:
    """The same feeling, but less or more of it."""
    much = LEVELS[level]
    if much == 1:
        return genre
    cut, zooms, colors = genre.cutting, genre.zooms, genre.colors
    faster = much**0.6
    step = STRENGTHS.index(cut.strength) + (1 if much > 1 else -1)
    share = lambda value, top=1.0: round(min(top, value * much), 4)  # noqa: E731
    signed = {name: round(max(-1, min(1, getattr(colors, name) * much)), 4) for name in ("brightness", "contrast", "saturation", "temperature")}
    return genre.model_copy(update={
        "cutting": cut.model_copy(update={
            "strength": STRENGTHS[min(2, max(0, step))], "shots": round(max(0.8, cut.shots / faster), 3) if cut.shots else None,
            "punchline": share(cut.punchline, 2), "slow": round(max(0.25, 1 - (1 - cut.slow) * much), 4),
        }),
        "zooms": zooms.model_copy(update={
            "strength": round(min(2, 1 + (zooms.strength - 1) * much), 4), "slow_strength": round(min(2, 1 + (zooms.slow_strength - 1) * much), 4),
            "every": round(max(2.5, zooms.every / faster), 3), "opening": round(min(2.5, 1 + (zooms.opening - 1) * much), 4),
        }),
        "effects": genre.effects.model_copy(update={
            "every": round(min(120, max(2.5, genre.effects.every / much)), 3), "strength": round(min(2, max(0.1, genre.effects.strength * faster)), 4),
            "whole": {kind: share(value) for kind, value in genre.effects.whole.items()},
        }),
        "graphics": genre.graphics.model_copy(update={"gap": round(min(60, genre.graphics.gap / much**1.5), 3)}),
        "overlays": genre.overlays.model_copy(update={"every": round(min(120, max(2, genre.overlays.every / much)), 3)}),
        "transitions": genre.transitions.model_copy(update={"share": share(genre.transitions.share)}),
        "colors": colors.model_copy(update=signed | {name: share(getattr(colors, name)) for name in ("intensity", "vignette", "grain")}),
        "sounds": genre.sounds.model_copy(update={"volume": share(genre.sounds.volume), "every": round(max(2.5, genre.sounds.every / faster), 3)}),
    })  # fmt: skip


def used(genre: Genre, level: str = "normal", other: Genre | None = None, share: float = 1.0) -> GenreUse:
    """How the edit remembers it."""
    name = f"{genre.name} {share:.0%} + {other.name} {1 - share:.0%}" if other else genre.name
    return GenreUse(id=genre.id, name=name[:80], level=level, other=other.id if other else "", share=share if other else 1)
