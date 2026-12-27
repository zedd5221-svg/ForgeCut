"""How the settings that can change over time are called and shown, for the graph and the undo steps."""

from dataclasses import dataclass

from ..fx.kinds import DRAWN, KINDS, LABELS
from .schema import BarsSettings, CameraSettings, ClipSettings, ColorSettings, EffectSettings, Moving, NodeSettings, NullSettings, OverlaySettings, SoundSettings, ZoomSettings


@dataclass(frozen=True)
class Shown:
    name: str
    times: float = 100  # what one unit is on the screen
    unit: str = " %"
    decimals: int = 0

    def text(self, value: float) -> str:
        number = f"{value * self.times:.{self.decimals}f}"
        return ("0" if float(number) == 0 else number) + self.unit


DEGREES = dict(times=1, unit="°", decimals=1)
TILTS = {"tilt_x": Shown("Tilt back", **DEGREES), "tilt_y": Shown("Turn to the side", **DEGREES)}
NAMES: dict[type[Moving], dict[str, Shown]] = {
    ClipSettings: {
        "speed": Shown("Speed", 1, "x", 2), "volume": Shown("Volume"), "scale": Shown("Size"), "x": Shown("Left, right"), "y": Shown("Up, down"), "rotation": Shown("Turn", **DEGREES),
        "motion_blur": Shown("Motion blur"),
    },
    ZoomSettings: {"strength": Shown("Strength"), "focus_x": Shown("Left, right"), "focus_y": Shown("Up, down")},
    ColorSettings: {name: Shown(name.capitalize()) for name in ColorSettings.MOVES},
    BarsSettings: {"ratio": Shown("Width", 1, ":1", 2)},
    OverlaySettings: {
        "x": Shown("Left, right"), "y": Shown("Up, down"), "size": Shown("Size"), "turn": Shown("Turn", **DEGREES), "opacity": Shown("How solid"), "shadow": Shown("Shadow"), "edge": Shown("Edge"),
        "loop_strength": Shown("Strength of the movement"), "depth": Shown("Depth"), **TILTS,
    },
    NullSettings: {
        "x": Shown("Left, right"), "y": Shown("Up, down"), "size": Shown("Size"), "turn": Shown("Turn", **DEGREES), "depth": Shown("Depth"), "wiggle": Shown("Wiggle"), **TILTS,
    },
    CameraSettings: {
        "x": Shown("Left, right"), "y": Shown("Up, down"), "z": Shown("Forward"), "zoom": Shown("Zoom of the lens"), "turn": Shown("Roll", **DEGREES),
        "tilt_x": Shown("Around, up and down", **DEGREES), "tilt_y": Shown("Around, to the side", **DEGREES),
        "focus": Shown("Depth that is sharp"), "blur": Shown("Blur of the rest"), "shake": Shown("Shake"), "behind": Shown("Depth of the video"),
    },
    SoundSettings: {"volume": Shown("Volume")},
    NodeSettings: {
        "opacity": Shown("How solid"), "x": Shown("Left, right"), "y": Shown("Up, down"), "zoom": Shown("Size"), "angle": Shown("Turn", **DEGREES), "wide": Shown("Width"), "high": Shown("Height"),
        "soft": Shown("Soft edge"), "amount": Shown("How much"), "size": Shown("Size of the letters"), "volume": Shown("Volume"),
    },
}  # fmt: skip


def shown(settings: Moving, name: str) -> Shown:
    if isinstance(settings, EffectSettings):
        known = KINDS.get(settings.kind)
        text = known.knobs[name].label if known and name in known.knobs else {"opacity": "How solid", "depth": "Depth"}.get(name) or LABELS.get(name, name)
        return Shown(text, **DEGREES) if name in ("angle", "tilt_x", "tilt_y") else Shown(text)
    for model in type(settings).__mro__:
        if model in NAMES:
            return NAMES[model].get(name) or Shown(name.replace("_", " ").capitalize())
    return Shown(name.replace("_", " ").capitalize())


def can_move(settings: Moving) -> list[str]:
    """The names of what this can change over time. An effect only uses some of them."""
    if isinstance(settings, EffectSettings):
        known = KINDS.get(settings.kind)
        return [n for n in settings.MOVES if n == "opacity" or known and (n in known.knobs or n == "depth" and known.group in DRAWN)]
    if isinstance(settings, NodeSettings):
        return []  # `fusion/kinds.py` knows it for each box
    return list(settings.MOVES)
