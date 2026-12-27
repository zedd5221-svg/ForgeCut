"""The little films on the cards of the effects and transitions. They use the painted scenes of the genre cards, and
the same code as a real video, so a card always shows what the effect does."""

import math
from functools import lru_cache

import cv2
import numpy as np

from ..genres.sample import HIGH, WIDE, _speaker, scene
from ..plan.curves import settled
from ..plan.schema import Comp, Curve, EffectSettings, Mark, TransitionSettings
from ..render.look import _passing
from .draw import Struck, on_picture
from .kinds import KINDS, defaults
from .passing import KINDS as PASSINGS
from .tools import bgr

SCENES = {
    "glitch": "street", "light": "stage", "camera": "cafe", "blur": "street", "lens": "cafe", "art": "cafe", "color": "sea", "weather": "forest", "frame": "cafe", "person": "studio",
    "studio": "cafe", "title": "sea", "shape": "sea", "graphic": "street", "space": "stage", "story": "street",
}  # fmt: skip
OTHER = {"glass": "street", "butterflies": "hills", "leaves": "hills", "rain": "street", "snow": "hills", "sun_rays": "hills"}
PAIRS = {"fade": ("cafe", "sea"), "move": ("street", "hills"), "shape": ("sea", "stage"), "camera": ("hills", "street"), "light": ("stage", "cafe")}
STILL = {"zoom": 1.0, "move_x": 0.0, "move_y": 0.0, "angle": 0.0, "tilt_x": 0.0, "tilt_y": 0.0, "curves": ()}
MOVING = tuple(Curve(name=name, marks=tuple(Mark(at=at, value=value) for at, value in marks)) for name, marks in {
    "zoom": ((0, 1), (0.6, 0.72), (1.4, 0.72), (2, 1.5), (2.6, 1)), "tilt_y": ((0, 0), (0.6, 38), (1.4, -38), (2, 0)), "angle": ((1.2, 0), (2, -8), (2.6, 0)),
}.items())  # fmt: skip
HOLD = 0.55  # seconds that a picture stands still before and after a transition


def length(settings: EffectSettings | TransitionSettings) -> float:
    """Seconds; then it starts again."""
    if isinstance(settings, TransitionSettings):
        return PASSINGS[settings.kind].long + 2 * HOLD
    if settings.comp is not None or settings.kind == "transform":
        return 2.6
    return min(3.2, max(1.4, KINDS[settings.kind].long)) if settings.kind in KINDS else 1.4


def _small(picture: np.ndarray, wide: int) -> np.ndarray:
    return picture if wide == picture.shape[1] else cv2.resize(picture, (wide, round(wide * HIGH / WIDE)), interpolation=cv2.INTER_AREA if wide < WIDE else cv2.INTER_LINEAR)


def picture(settings: EffectSettings | TransitionSettings, t: float, wide: int = WIDE, plain: bool = False) -> np.ndarray:
    """One moment of the film: blue, green, red, nothing. `plain` is without the effect."""
    long = length(settings)
    t %= long
    if isinstance(settings, TransitionSettings):
        first, second = (_small(scene(name, 1 + t), wide) for name in PAIRS[PASSINGS[settings.kind].group])
        share = (t - HOLD) / (long - 2 * HOLD)
        out = first if share <= 0 else second if share >= 1 else _passing(settings, share, [first], [second], False, False)[0]
        return _solid(out)
    kind = KINDS.get(settings.kind)
    name = OTHER.get(settings.kind, SCENES[kind.group]) if kind else "cafe"
    if settings.kind == "transform" and not settings.curves and settings == settings.model_copy(update=STILL):
        settings = settings.model_copy(update={"curves": MOVING})
    one = Struck(settled(settings, t), t, long - t, settled(settings, max(0.0, t - 1 / 30)) if settings.curves else None)
    mask = motion = None
    if one.needs_person:
        name = "studio"
        mask = _small(scene(name, 1 + t, only=lambda p, _: _speaker(p, 1 + t))[..., 3], wide)
    base = cv2.cvtColor(_small(scene(name, 1 + t), wide), cv2.COLOR_BGRA2BGR) if settings.kind != "green_screen" else _green_wall(t, wide, round(wide * HIGH / WIDE), settings.color)
    if one.needs_motion and not plain:  # as if the camera turned quickly
        motion = np.zeros((*base.shape[:2], 2), np.float32)
        motion[..., 0] = 0.09 * wide * math.cos(t * 2 * math.pi / long)
    films = _films(settings.comp, t, base.shape[1], base.shape[0]) if settings.comp and not plain else None
    return _solid(cv2.cvtColor(base if plain else on_picture(base, one, mask, motion, films), cv2.COLOR_BGR2BGRA))


def _films(comp: Comp, t: float, wide: int, high: int) -> dict[str, np.ndarray]:
    """Painted pictures for the boxes that wait for a file of the user: someone before a green wall, or else glowing dust."""
    boxes = [n for n in comp.nodes if n.kind == "media" and not n.settings.media_id]
    if not boxes:
        return {}
    if any(n.kind == "key" for n in comp.nodes):
        colors = _green_wall(t, wide, high, "#00C030")
    else:
        colors = np.zeros((high, wide, 3), np.uint8)
        for kind, more in (("smoke", {"strength": 0.7, "color": "#C08050", "color2": "#402010"}), ("embers", {"strength": 1, "amount": 0.9, "size": 0.8})):
            colors = on_picture(colors, Struck(EffectSettings.model_validate(defaults(kind) | more), 1 + t, 3))
    film = cv2.cvtColor(colors, cv2.COLOR_BGR2BGRA)
    return {f"/{n.id}": film for n in boxes}


def _green_wall(t: float, wide: int, high: int, color: str) -> np.ndarray:
    """Someone before a wall in this color."""
    made = cv2.resize(scene("studio", 1 + t, only=lambda p, _: _speaker(p, 1 + t)), (wide, high), interpolation=cv2.INTER_AREA)
    there = made[..., 3:].astype(np.float32) / 255
    return (made[..., :3] + np.float32(bgr(color)) * (1 - there)).clip(0, 255).astype(np.uint8)  # it is painted with its colors already as weak as it is thin


def _solid(picture: np.ndarray) -> np.ndarray:
    picture = np.ascontiguousarray(picture)
    if not picture.flags.writeable:
        picture = picture.copy()
    picture[..., 3] = 255
    return picture


@lru_cache(maxsize=600)
def _still(settings: str, transition: bool, wide: int) -> np.ndarray:
    this = (TransitionSettings if transition else EffectSettings).model_validate_json(settings)
    if transition:
        return picture(this, HOLD + 0.42 * (length(this) - 2 * HOLD), wide)
    long, best = length(this), None
    for share in (0.05, 0.3, 0.55, 0.8):  # where the most happens, but not where the whole picture is one color
        now, base = picture(this, long * share, wide), picture(this, long * share, wide, plain=True)
        change = float(cv2.absdiff(now, base).mean()) * min(1.0, float(now[..., :3].std()) / 30)
        if best is None or change > best[0] * 1.15:
            best = change, now
    return best[1]


def still(settings: EffectSettings | TransitionSettings, wide: int = WIDE) -> np.ndarray:
    """The picture of a card while nothing plays."""
    return _still(settings.model_dump_json(), isinstance(settings, TransitionSettings), wide)
