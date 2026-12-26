"""Templates of the documentary: how it looks and sounds, which scenes it likes, and an example text.

One template is one JSON file. The ones in `templates` come with the app, so a new one needs no code. The user's own are
in the data folder, and a file of someone else can be brought in: it holds only choices, never code or files.
"""

import json
import logging
import re
import zlib
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..core.paths import documentaries_dir
from ..fx.documentary import PATTERNS, PRINTS
from . import MAP_GROUND
from .director import KINDS, LOOKS
from .make import MOST, SHAPES, Wishes
from .sounds import MOODS
from .speak import LONGEST
from .voice import NORMAL

PRESETS = Path(__file__).parent / "templates"
OWN = "my_"  # how the ids of the user's templates start
LARGEST = 200_000  # bytes
SUFFIX = ".json"
FINE = ("page", "other", "land", "map", "font", "pattern", "print", "often", "never")
STYLE = ("look", "accent", *FINE, "captions", "cover")  # what it shares with `Wishes`

log = logging.getLogger(__name__)
Color = Annotated[str, Field(pattern=r"^(#[0-9A-Fa-f]{6})?$")]
Kind = Literal[tuple(k for k in KINDS if k != "speaker")]


class TemplateError(Exception):
    """The message is written for the user."""


class Template(BaseModel):
    """What is empty is left to chance, so every documentary is another one."""

    model_config = ConfigDict(extra="ignore", frozen=True, allow_inf_nan=False)

    id: str = Field(default="", pattern=r"^[a-z0-9_]{0,64}$")
    name: str = Field(min_length=1, max_length=40)
    about: str = Field(default="", max_length=120)
    look: Literal[("", *LOOKS)] = ""  # the colors to begin with
    accent: Color = ""  # the strong color
    page: Color = ""
    other: Color = Field(default="", description="The page that comes now and then")
    land: Color = Field(default="", description="A marked land on a map")
    map: Literal[("", *MAP_GROUND)] = ""
    font: str = Field(default="", max_length=60, description="Of titles, names and numbers. Another one is taken when the PC doesn't have it")
    pattern: Literal[("", *PATTERNS)] = ""
    print: Literal[("", *PRINTS)] = ""
    often: tuple[Kind, ...] = Field(default=(), max_length=20, description="Scenes that come more often")
    never: tuple[Kind, ...] = Field(default=(), max_length=20)
    captions: bool = True
    cover: Literal[tuple(MOST)] = "normal"
    shape: Literal[tuple(SHAPES)] = "9:16"
    music: Literal[("", *MOODS)] = "curious"
    sounds: bool = True
    voice: str = Field(default=NORMAL, max_length=120)
    speed: float = Field(default=1.0, ge=0.7, le=1.35)
    text: str = Field(default="", max_length=LONGEST, description="An example, that shows what this template is good at")

    def wishes(self, seed: int = 1, title: str = "", source: str = "") -> Wishes:
        return Wishes(seed=seed, title=title, source=source, **{name: getattr(self, name) for name in STYLE})


def read(file: Path) -> Template:
    try:
        if file.stat().st_size > LARGEST:
            raise TemplateError("This file is too large for a template.")
        return Template.model_validate_json(file.read_bytes())
    except OSError as e:
        raise TemplateError("This file can't be read.") from e
    except ValidationError as e:
        log.warning("Not a template: %s: %s", file.name, "; ".join(f"{'.'.join(map(str, x['loc']))}: {x['msg']}" for x in e.errors()[:5]))
        raise TemplateError("This file is not a template of a documentary, or it was made by a newer ForgeCut.") from e


def all_templates() -> list[Template]:
    """The user's own come last."""
    found: dict[str, Template] = {}
    for folder in (PRESETS, documentaries_dir()):
        for file in sorted(folder.glob(f"*{SUFFIX}")):
            try:
                one = read(file)
            except TemplateError as e:
                log.warning("Can't use the template %s: %s", file.name, e)
                continue
            if one.id == file.stem and one.id not in found and is_own(one.id) == (folder != PRESETS):
                found[one.id] = one
            else:
                log.warning("The id of the template %s doesn't fit its name", file.name)
    return list(found.values())


def is_own(template_id: str) -> bool:
    return template_id.startswith(OWN)


def save_own(template: Template, name: str, about: str = "") -> Template:
    """One with the same name is replaced."""
    name = " ".join(name.split())[:40]
    if not name:
        raise TemplateError("Give the template a name.")
    word = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    template = template.model_copy(update={"id": (OWN + (word or f"template_{zlib.crc32(name.encode())}"))[:64], "name": name, "about": " ".join(about.split())[:120]})
    write(template, documentaries_dir() / f"{template.id}{SUFFIX}")
    return template


def write(template: Template, file: Path) -> None:
    """A file that can be given to others, or kept."""
    draft = file.with_suffix(".part")
    try:
        draft.write_text(json.dumps(template.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        draft.replace(file)
    except OSError as e:
        log.warning("The template can't be saved: %s", e)
        raise TemplateError("The template could not be saved. The drive may be full.") from e


def bring(file: Path) -> Template:
    """A file from someone else becomes one of the user's own. It never takes the place of another one."""
    template = read(file)
    taken, name, number = {t.name.lower() for t in all_templates()}, template.name, 2
    while name.lower() in taken:
        name, number = f"{template.name[:36]} {number}", number + 1
    return save_own(template, name, template.about)


def delete_own(template_id: str) -> None:
    if is_own(template_id) and re.fullmatch(r"[a-z0-9_]{1,64}", template_id):
        (documentaries_dir() / f"{template_id}{SUFFIX}").unlink(missing_ok=True)
