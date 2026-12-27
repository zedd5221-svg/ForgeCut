"""Puts effects on a frame: one plane with blue, green, red and nothing (the preview), or the three of yuv420p (the export)."""

from collections.abc import Sequence
from dataclasses import dataclass, replace
from typing import TYPE_CHECKING

import cv2
import numpy as np

from ..plan.schema import EffectSettings
from ..plan.stack import needs_person
from . import KINDS
from .blend import together
from .kinds import Now
from .pixels import Planes, as_before, as_picture
from .tools import masked

if TYPE_CHECKING:
    from ..render.room import Seen

SOMEONE = 150  # the mask has to be at least this sure somewhere, or nobody is there
WHOLE_LOOK = ("Strength", "How solid")  # a slider with this name can take the effect from nothing to all of it


@dataclass(frozen=True)
class Struck:
    """An effect at one time."""

    settings: EffectSettings
    at: float  # seconds after it started
    left: float  # seconds until it ends
    past: EffectSettings | None = None  # what the settings were one picture earlier, when they change
    place: tuple = ()  # in the stack
    id: str = ""  # of its layer
    step: float = 1 / 30  # seconds between two pictures
    song: float | None = None  # where the song of a coding edit is now, in seconds of its file
    seen: "Seen | None" = None  # how the camera sees it, when it draws something of its own

    @property
    def needs_person(self) -> bool:
        return needs_person(self.settings)

    @property
    def needs_motion(self) -> bool:
        return needs_motion(self.settings)


def needs_motion(settings: EffectSettings) -> bool:
    """It has to know how the picture moves."""
    if settings.comp is not None:
        return any(n.kind == "effect" and n.on and needs_motion(n.settings) for n in settings.comp.nodes)
    kind = KINDS.get(settings.kind)
    return kind is not None and kind.motion


def on_picture(p: np.ndarray, one: Struck, person: np.ndarray | None = None, motion: np.ndarray | None = None, films: dict[str, np.ndarray] | None = None) -> np.ndarray:
    """`person` is as large as the picture. `films` are the pictures that the boxes of a Fusion effect need, see `wanted`
    in `fusion/draw.py`. The picture itself is never changed."""
    if one.seen is not None:
        return _carried(p, one, person, motion, films)
    kind, s = KINDS.get(one.settings.kind), one.settings
    if s.comp is not None:
        from ..fusion.draw import fused  # it needs this

        share = _faded(s, one) * s.opacity
        return together(p, fused(p, s.comp, one, person, motion, films or {}), s.blend, min(1.0, share)) if share > 0 else p
    if kind is None:  # of a newer ForgeCut
        return p
    share = _faded(s, one) * s.opacity
    if share <= 0:
        return p
    if one.needs_person and (person is None or int(person.max()) < SOMEONE):
        if kind.person and not kind.alone or s.where == "person":
            return p
        person = None
    knob, much = kind.knobs.get("strength"), 1.0
    if kind.mixes:
        much = share * (s.strength if knob else 1.0)
    elif knob and knob.label in WHOLE_LOOK:
        if s.strength <= 0:
            return p
        s = s.model_copy(update={"strength": s.strength * share}) if share < 1 else s
    else:
        much = share
    if much <= 0:
        return p
    out = together(p, kind.draw(p, s, Now(float(one.at), float(one.left), person, motion, one.past, one.song, (films or {}).get(one.id))), s.blend, min(1.0, much))
    if person is not None and kind.sides and s.where != "all":
        out = masked(p, out, person if s.where == "person" else cv2.bitwise_not(person))
    return out


def _carried(p: np.ndarray, one: Struck, person: np.ndarray | None, motion: np.ndarray | None, films: dict[str, np.ndarray] | None) -> np.ndarray:
    """What it draws, seen by the camera. It is drawn over black and over white: that tells its colors, and how much is
    seen of what is below it. The person stays in the picture of the video, so they are cut out afterwards."""
    from ..render.room import lifted  # it needs the tools of the effects

    where = one.settings.where
    here = replace(one, seen=None, settings=one.settings.model_copy(update={"where": "all"}) if where != "all" else one.settings)
    black, white = (on_picture(np.full_like(p, value), here, person, motion, films) for value in (0, 255))
    colors, clear = lifted(black, white, one.seen)
    out = cv2.add(cv2.multiply(p, clear, scale=1 / 255), colors)
    if where != "all" and person is not None and int(person.max()) >= SOMEONE:
        return masked(p, out, person if where == "person" else cv2.bitwise_not(person))
    return p if where == "person" else out


def _faded(s: EffectSettings, one: Struck) -> float:
    if s.kind in KINDS and KINDS[s.kind].timed and s.way != "fade":
        return 1.0
    half = 1 / 60  # so the first picture already shows a little of it
    comes = min(1.0, (one.at + half) / s.fade_in) if s.fade_in > 0 else 1.0
    leaves = min(1.0, (one.left + half) / s.fade_out) if s.fade_out > 0 else 1.0
    return max(0.0, comes * leaves)


def strike(planes: Planes, effects: Sequence[Struck], person: np.ndarray | None = None, motion: np.ndarray | None = None, films: dict[str, np.ndarray] | None = None) -> Planes:
    """All of them, one on top of the other. `person` can be a small mask. `motion` is the one of `render/motion.py`."""
    if not effects:
        return planes
    p = as_picture(planes)
    if person is not None and person.shape != p.shape[:2]:
        person = cv2.resize(person, p.shape[1::-1], interpolation=cv2.INTER_LINEAR)
    for one in effects:
        p = on_picture(p, one, person, motion, films)
    return as_before(p, len(planes))
