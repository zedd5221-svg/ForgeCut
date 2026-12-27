"""Style templates: how an edit looks and sounds, saved to use it for other videos. It never holds the videos, their words or names of files."""

from collections import Counter
from statistics import median
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..auto.edit import Options
from ..auto.effects import Effect, Song
from ..auto.overlays import Own
from ..auto.reframe import shape_now
from ..captions.look import look_for
from ..core.paths import styles_dir
from ..core.shelf import Shelf
from ..genres.genre import CLEAN, Genre
from ..genres.learn import from_plan
from ..plan.brand import LOGO, apart, has_brand
from ..plan.effects import cleanup_of
from ..plan.schema import CaptionStyle, CleanupSettings, EditPlan, Format, Fraction, GenreUse, HexColor
from .brand import Kit


class Words(BaseModel):
    """How the subtitles look, exactly. Their size and place are those of a wide or of a `tall` video."""

    model_config = ConfigDict(frozen=True, extra="ignore", allow_inf_nan=False)

    style: CaptionStyle = "highlight"
    font: str = Field(default="Arial", min_length=1, max_length=60)
    size: float = Field(default=0.05, ge=0.015, le=0.3)
    color: HexColor = "#FFFFFF"
    highlight: HexColor = "#FFD24A"
    outline: HexColor = "#000000"
    x: Fraction = 0.5
    y: Fraction = 0.8
    tall: bool = False

    def over(self, look: dict, tall: bool) -> dict:
        """The look for a video of this shape. In the other shape, the size and the place come from what is normal there."""
        mine = {"style": self.style, "font": self.font, "color": self.color, "highlight": self.highlight, "outline": self.outline}
        if tall == self.tall:
            return look | mine | {"size": self.size, "x": self.x, "y": self.y}
        there, here = look_for(self.style, self.tall), look_for(self.style, tall)
        size = min(0.3, max(0.015, here["size"] * self.size / there["size"]))
        same_side = (self.y < 0.5) == (there["y"] < 0.5)  # somebody who puts them at the top wants that in every shape
        return look | here | mine | {"size": round(size, 4), "x": self.x, "y": here["y"] if same_side else self.y}


class Style(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore", allow_inf_nan=False)

    version: Literal[1] = 1
    id: str = Field(default="", pattern=r"^[a-z0-9_]{0,64}$")
    name: str = Field(min_length=1, max_length=40)
    about: str = Field(default="", max_length=120)
    genre: Genre  # how it is cut, its colors, zooms, transitions, effects, and how loud the music is
    use: GenreUse | None = None  # what the edit remembers
    shape: Literal["same", "original", "reel", "cinema", "wide"] = "same"
    length: int | None = Field(default=None, ge=5, le=3600)
    cut: bool = True
    subtitles: bool = True
    words: Words | None = None
    zooms: bool = True
    transitions: bool = True
    graphics: bool = True
    overlays: bool = True
    video_effects: bool = True
    colors: bool = True
    cleanup: CleanupSettings | None = None
    music: bool = False  # a song from the user's folder
    sounds: bool = False  # sound effects from the user's folder
    brand: bool = False


STYLES = Shelf(Style, styles_dir, "style template")


def from_edit(plan: EditPlan, base: Genre, shape: Format, name: str = "My style") -> Style:
    """What can be seen and heard in this edit. `base` is the genre that it was made with."""
    logo, (plan, _) = has_brand(plan), apart(plan)
    on = {l.type for l in plan.layers if l.enabled}
    lines = [l.settings for l in plan.layers if l.type == "caption" and l.enabled]
    genre, words, tall = from_plan(plan, base, shape), None, shape.height > shape.width
    if lines:
        most = lambda field: Counter(getattr(s, field) for s in lines).most_common(1)[0][0]  # noqa: E731
        numbers = {field: round(median(getattr(s, field) for s in lines), 4) for field in ("size", "x", "y")}
        words = Words(**{field: most(field) for field in ("style", "font", "color", "highlight", "outline")}, **numbers, tall=tall)
    cleanup = cleanup_of(plan)
    return Style(
        name=name, genre=genre, use=plan.genre, shape=shape_now(plan) or "same", cut=any(e.type == "cut" and e.enabled for e in plan.video) or base.id != "clean",
        subtitles=bool(lines), words=words, zooms="zoom" in on, transitions="transition" in on, graphics="graphic" in on,
        overlays=any(l.type == "overlay" and l.enabled and l.reason != LOGO for l in plan.layers), video_effects="effect" in on, colors="color" in on,
        cleanup=cleanup.settings if cleanup and cleanup.enabled else None, music="music" in on, sounds="sound" in on, brand=logo,
    )  # fmt: skip


def options_of(style: Style, song: Song | None = None, effects: tuple[Effect, ...] = (), own: tuple[Own, ...] = (), kit: Kit | None = None, **changes) -> Options:
    """For `auto_edit`. The files were found before: `song` and `effects` in the user's folders."""
    genre = style.genre
    return Options(**{
        "cut": style.cut, "strength": genre.cutting.strength, "target": style.length, "subtitles": style.subtitles, "style": style.words.style if style.words else genre.captions.style,
        "shape": style.shape, "zooms": style.zooms, "transitions": style.transitions, "graphics": style.graphics, "overlays": style.overlays, "video_effects": style.video_effects,
        "colors": style.colors, "cleanup": style.cleanup is not None, "cleaning": style.cleanup, "music": song if style.music else None, "effects": effects if style.sounds else (),
        "own": own, "genre": genre, "use": style.use, "words": style.words.over if style.words else None, "brand": kit if style.brand else None,
    } | changes)  # fmt: skip


def of_genre(genre: Genre, shape: str = "same") -> Style:
    """A genre as a template, with everything it has."""
    use = None if genre.id == CLEAN.id else GenreUse(id=genre.id, name=genre.name)
    return Style(name=genre.name, about=genre.about[:120], genre=genre, use=use, shape=genre.suits.shape or shape, cleanup=CleanupSettings())


def simple(shape: str = "same") -> Style:
    """For somebody who has no template yet."""
    genre = CLEAN.model_copy(update={"captions": CLEAN.captions.model_copy(update={"style": "bold_reel"})}) if shape == "reel" else CLEAN
    return Style(name="Simple", about="Cuts, subtitles and calm zooms", genre=genre, shape=shape, transitions=False, graphics=False, overlays=False, video_effects=False, colors=False, cleanup=CleanupSettings())


def told(style: Style) -> str:
    """What is in it, in a line for the user."""
    shapes = {"reel": "vertical", "cinema": "16:9", "wide": "2.39:1"}
    parts = [style.use.name if style.use else "", shapes.get(style.shape, "")]
    parts += [name for name, on in (("cuts", style.cut), ("subtitles", style.subtitles), ("zooms", style.zooms), ("transitions", style.transitions), ("effects", style.video_effects), ("paper graphics", style.graphics),
              ("overlays", style.overlays), ("colors", style.colors), ("music", style.music), ("sound effects", style.sounds), ("clean sound", style.cleanup is not None), ("your brand", style.brand)) if on]  # fmt: skip
    line = ", ".join(p for p in parts if p)
    return line[:1].upper() + line[1:]
