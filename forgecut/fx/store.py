"""What the browser offers: every effect and transition with its normal settings, the Fusion effects to start from, and the ones the user saved."""

import json
import logging
import re
import zlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from pydantic import ValidationError

from ..core.paths import effects_dir
from ..fusion.ready import ready, settings_of
from ..plan.schema import EffectSettings, TransitionSettings
from . import passing, shapes
from .kinds import GROUPS, KINDS, defaults

What = Literal["effect", "transition"]
OWN = "my_"  # how the ids of the user's own start
FUSION = "fusion_"  # and those of the Fusion effects to start from
SHAPE = "shape_"  # and of the shapes: all of them are one effect
LARGEST = 400_000  # bytes. A Fusion effect has many boxes
MODELS = {"effect": EffectSettings, "transition": TransitionSettings}

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Preset:
    id: str
    what: What
    name: str
    about: str
    group: str
    words: str  # more to search for
    settings: dict = field(hash=False)

    @property
    def kind(self) -> str:
        return self.settings["kind"]

    @property
    def own(self) -> bool:
        return self.id.startswith(OWN)

    @property
    def group_name(self) -> str:
        return groups(self.what)[self.group]

    def matches(self, text: str) -> bool:
        there = f"{self.name} {self.about} {self.group_name} {self.words}".lower()
        return all(word in there for word in text.lower().split())


def groups(what: What) -> dict[str, str]:
    return GROUPS | {"fusion": "Fusion"} if what == "effect" else passing.GROUPS


def kinds(what: What) -> dict:
    return KINDS if what == "effect" else passing.KINDS


def normal(what: What, kind: str) -> dict:
    """The settings of a new one."""
    return defaults(kind) if what == "effect" else passing.defaults(kind)


def built_in(what: What) -> list[Preset]:
    order = list(groups(what))
    found = sorted(kinds(what).values(), key=lambda k: order.index(k.group))
    plain = [Preset(k.id, what, k.name, k.about, k.group, k.words, normal(what, k.id)) for k in found if k.id != "shape"]
    if what == "effect":
        at = next(n for n, k in enumerate(found) if k.id == "shape")
        plain[at:at] = [Preset(f"{SHAPE}{r.id}", what, r.name, r.about, "shape", "shape form figure motion graphic", shapes.settings_of(r)) for r in shapes.READY]
    return plain + [Preset(f"{FUSION}{r.id}", what, r.name, r.about, "fusion", f"fusion {r.words}", settings_of(r)) for r in ready()] if what == "effect" else plain


def id_of(settings: dict) -> str:
    """The card of the browser that belongs to an effect or a transition."""
    return f"{SHAPE}{shapes.closest(settings['shape'])}" if settings["kind"] == "shape" else settings["kind"]


def read(file: Path) -> Preset | None:
    try:
        if file.stat().st_size > LARGEST:
            raise ValueError("too large for an effect")
        data = json.loads(file.read_bytes())
        what, name = data["what"], " ".join(str(data["name"]).split())[:40]
        settings = MODELS[what].model_validate(data["settings"]).model_dump()
        if not name or not file.stem.startswith(OWN):
            raise ValueError("it has no name")
        if settings.get("comp"):
            return Preset(file.stem, what, name, "My own Fusion effect", "fusion", "fusion", settings | {"text": name})
        kind = kinds(what)[settings["kind"]]
        source = shapes.called(MODELS[what].model_validate(settings)) if kind.id == "shape" else kind.name
        return Preset(file.stem, what, name, f"My own, made from {source}", kind.group, kind.name, settings)
    except (OSError, ValueError, KeyError, TypeError, ValidationError) as e:
        log.warning("Can't use the effect %s: %s", file.name, e)
        return None


def own(what: What) -> list[Preset]:
    found = [preset for file in sorted(effects_dir().glob(f"{OWN}*.json")) if (preset := read(file)) and preset.what == what]
    return sorted(found, key=lambda p: p.name.lower())


def presets(what: What) -> list[Preset]:
    """The user's own come first."""
    return own(what) + built_in(what)


def save_own(what: What, name: str, settings: dict) -> Preset:
    """One with the same name is replaced."""
    name = " ".join(name.split())[:40]
    if not name:
        raise ValueError("an effect needs a name")
    settings = MODELS[what].model_validate(settings)
    if what == "effect":  # files belong to a project
        settings = settings.without_file().model_copy(update={"text": name} if settings.comp else {})
    boxes = {"comp": settings.comp.model_dump()} if getattr(settings, "comp", None) else {}  # all of it: a box says what it is by one of its normal values
    settings = settings.model_dump(exclude_defaults=True) | {"kind": settings.kind} | boxes
    if what == "transition":
        settings["at"] = "start"
    word = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_") or f"{what}_{zlib.crc32(name.encode())}"
    file = effects_dir() / f"{OWN}{what[0]}_{word[:50]}.json"
    draft = file.with_suffix(".part")
    draft.write_text(json.dumps({"what": what, "name": name, "settings": settings}, indent=2, ensure_ascii=False), encoding="utf-8")
    draft.replace(file)
    return read(file)


def delete_own(preset_id: str) -> None:
    if re.fullmatch(OWN + r"[a-z0-9_]{1,60}", preset_id):
        (effects_dir() / f"{preset_id}.json").unlink(missing_ok=True)
