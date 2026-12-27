"""The brand kit: a logo, an intro and an outro, a font and colors. ForgeCut keeps copies of the files, so they stay when the user moves theirs."""

import hashlib
import json
import logging
import shutil
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..core.paths import brand_dir
from ..graphics.overlays import ratio_of
from ..media.probe import IMAGE_TYPES, VIDEO_TYPES, MediaError, probe
from ..plan.brand import INTRO, LOGO, OUTRO, Parts, together
from ..plan.schema import Agent, Clip, EditPlan, Format, MadeBy, Overlay, OverlaySettings
from ..plan.timing import format_of
from ..project.model import MediaItem

log = logging.getLogger(__name__)
PLACES = {
    "top_left": "Top left", "top": "Top", "top_right": "Top right", "left": "Left", "middle": "Middle", "right": "Right",
    "bottom_left": "Bottom left", "bottom": "Bottom", "bottom_right": "Bottom right",
}  # fmt: skip
FILES = {"logo": IMAGE_TYPES, "intro": VIDEO_TYPES, "outro": VIDEO_TYPES}
EDGE = 0.045  # of the short side: how far the logo is from the edge
TOP, LOW = 0.075, 0.19  # of the height of a reel: there the apps have their own buttons
Color = Annotated[str, Field(pattern=r"^(#[0-9A-Fa-f]{6})?$")]
Name = Annotated[str, Field(max_length=80, pattern=r"^[A-Za-z0-9_.\-]*$")]


class Brand(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore", allow_inf_nan=False)

    logo: Name = ""  # names of files in the folder of the brand
    intro: Name = ""
    outro: Name = ""
    font: str = Field(default="", max_length=60)
    color: Color = ""  # of the letters
    accent: Color = ""  # of what is strong
    place: Literal[tuple(PLACES)] = "top_right"
    size: float = Field(default=0.2, ge=0.05, le=0.8, description="The longest side of the logo, compared with the short side of the video")
    opacity: float = Field(default=0.9, ge=0.1, le=1)
    watermark: bool = True  # whether the logo is on the video

    def file(self, what: str) -> Path | None:
        name = getattr(self, what)
        path = brand_dir() / name if name else None
        return path if path and path.is_file() else None

    @property
    def look(self) -> dict:
        """What it changes about subtitles."""
        return {name: value for name, value in (("font", self.font), ("color", self.color), ("highlight", self.accent)) if value}

    def __bool__(self) -> bool:
        return bool(self.look or any(self.file(what) for what in FILES))


@dataclass(frozen=True)
class Kit:
    """The brand with its files opened, ready to put on an edit."""

    brand: Brand
    logo: MediaItem | None = None
    intro: MediaItem | None = None
    outro: MediaItem | None = None

    @property
    def items(self) -> list[MediaItem]:
        return [i for i in (self.logo, self.intro, self.outro) if i]


def load() -> Brand:
    try:
        return Brand.model_validate_json((brand_dir() / "brand.json").read_bytes())
    except FileNotFoundError:
        return Brand()
    except (OSError, ValidationError) as e:
        log.warning("The brand can't be read: %s", e)
        return Brand()


def save(brand: Brand) -> None:
    file = brand_dir() / "brand.json"
    draft = file.with_suffix(".part")
    draft.write_text(json.dumps(brand.model_dump(mode="json"), indent=2), encoding="utf-8")
    draft.replace(file)


def take_in(what: str, path: Path) -> str:
    """Copies a file of the user, and gives the name of the copy. It opens the file, so not in the window's thread. Raises MediaError.
    Older copies stay: a project may still use them."""
    if path.suffix.lower() not in FILES[what]:
        raise MediaError("A logo is a picture: PNG, JPG or WebP. A PNG without a background looks best." if what == "logo" else "This must be a video.")
    probe(path)  # it says in plain words what is wrong with it
    try:
        key = hashlib.sha256()
        with path.open("rb") as file:
            while piece := file.read(1024**2):
                key.update(piece)
        name = f"{what}-{key.hexdigest()[:8]}{path.suffix.lower()}"
        copy = brand_dir() / name
        if not copy.is_file():
            draft = copy.with_name(name + ".part")
            shutil.copyfile(path, draft)
            draft.replace(copy)
    except OSError as e:
        raise MediaError(f"{path.name} could not be copied. Check that there is free space.") from e
    return name


def open_kit(brand: Brand, known: Iterable[MediaItem] = ()) -> Kit:
    """It opens files, so not in the window's thread. Files that the project has already keep their id."""
    have, found = {str(i.path).lower(): i for i in known}, {}
    for what in FILES:
        path = brand.file(what)
        if path is None or what == "logo" and not brand.watermark:
            continue
        try:
            found[what] = have.get(str(path).lower()) or probe(path)
        except MediaError as e:
            log.warning("The %s of the brand can't be used: %s", what, e)
    return Kit(brand, **found)


def place_of(brand: Brand, ratio: float, shape: Format) -> tuple[float, float]:
    """The middle of the logo, as shares of the video."""
    short, tall = min(shape.width, shape.height), shape.height > shape.width
    wide, high = brand.size * min(1, ratio) * short / 2, brand.size * min(1, 1 / ratio) * short / 2
    edge = EDGE * short
    up, down = (max(edge, TOP * shape.height), max(edge, LOW * shape.height)) if tall else (edge, edge)
    x = edge + wide if "left" in brand.place else shape.width - edge - wide if "right" in brand.place else shape.width / 2
    y = up + high if "top" in brand.place else shape.height - down - high if "bottom" in brand.place else shape.height / 2
    return round(x / shape.width, 4), round(y / shape.height, 4)


def parts_of(kit: Kit, shape: Format) -> Parts:
    maker = {"made_by": MadeBy.MANUAL, "locked": True}
    clip = lambda item, reason: (Clip(media_id=item.id, start=0, end=item.duration, reason=reason, **maker),) if item else ()  # noqa: E731
    logos = ()
    if kit.logo:
        ratio = ratio_of(OverlaySettings(media_id=kit.logo.id), kit.logo)
        x, y = place_of(kit.brand, ratio, shape)
        settings = OverlaySettings(media_id=kit.logo.id, shows="Logo", look="plain", x=x, y=y, size=kit.brand.size, opacity=kit.brand.opacity, enter="fade", leave="fade", shadow=0, edge=0)
        logos = (Overlay(start=0, end=1, settings=settings, agent=Agent.EFFECTS, reason=LOGO, **maker),)
    return Parts(clip(kit.intro, INTRO), clip(kit.outro, OUTRO), logos)


def branded(plan: EditPlan, media: dict[str, MediaItem], kit: Kit) -> EditPlan:
    """The edit with this brand in place of the one that is there. The subtitles keep their look: see `Brand.look`."""
    shape = format_of(plan, media.get)
    if kit.intro and plan.format is None:  # without this, the first file would decide the shape, and that is the intro now
        plan = plan.changed(format=shape)
    return together(plan, parts_of(kit, shape))
