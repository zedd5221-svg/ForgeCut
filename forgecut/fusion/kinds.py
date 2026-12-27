"""What every box is, and which settings it uses."""

from dataclasses import dataclass

from ..fx.kinds import KINDS, name_of
from ..fx.shapes import called
from ..plan import naming
from ..plan.schema import EffectNode, Node, NodeSettings


@dataclass(frozen=True)
class Box:
    name: str
    about: str
    icon: str
    track: str  # its color is the one of this track
    knobs: tuple[str, ...] = ()  # the settings it uses, in their order


BOXES: dict[str, Box] = {
    "video": Box("Video", "The picture that comes in", "film", "video"),
    "result": Box("Result", "What goes into this box is seen in the video", "export", "video"),
    "merge": Box("Put together", "Lays the second picture over the first one", "layers", "overlays", ("blend", "opacity", "x", "y", "zoom", "angle")),
    "mask": Box("Mask", "Says where something is seen: a circle, a box, only the person, or only what is bright", "frame", "graphics", ("shape", "x", "y", "wide", "high", "angle", "amount", "soft", "invert")),
    "media": Box("Picture or clip", "A file of your own, such as smoke, light or a logo", "picture", "overlays", ("media_id", "fit", "source_start", "loop")),
    "color": Box("Color", "One color, or from one color to another", "color", "look", ("way", "color", "color2", "angle")),
    "text": Box("Text", "Words in any font", "words", "subtitles", ("text", "font", "color", "size", "x", "y")),
    "key": Box("Green screen", "Takes one color away, so what is behind it is seen", "drop", "effects", ("color", "amount", "soft")),
    "sound": Box("Sound", "Is heard when the effect starts", "sound", "sounds", ("media_id", "volume", "delay", "source_start", "fade_in", "fade_out")),
}  # fmt: skip
PORT_NAMES = {"in": "Picture", "over": "On top", "mask": "Mask", "sound": "Sounds"}
SHAPES = {"circle": "Circle", "box": "Box", "stripe": "Stripe", "person": "The person", "light": "What is bright"}
COLOR_WAYS = {"plain": "One color", "down": "From the top to the bottom", "right": "From left to right", "around": "From the middle to the outside"}


def title(node: Node) -> str:
    if isinstance(node, EffectNode):
        return node.settings.text or "Fusion effect" if node.settings.comp else called(node.settings) if node.settings.kind == "shape" else name_of(node.settings.kind)
    if node.kind == "text":
        return " ".join(node.settings.text.split()) or "Text"
    return BOXES[node.kind].name


def knobs_of(node: Node) -> tuple[str, ...]:
    """The settings that do something now."""
    if isinstance(node, EffectNode):
        known = KINDS.get(node.settings.kind)
        return tuple(known.knobs) if known else ()
    knobs, s = BOXES[node.kind].knobs, node.settings
    if node.kind == "mask":
        away = {"person": {"x", "y", "wide", "high", "angle", "amount"}, "light": {"x", "y", "wide", "high", "angle"}, "stripe": {"wide", "amount"}}.get(s.shape, {"amount"})
        return tuple(k for k in knobs if k not in away)
    if node.kind == "color":
        away = {"plain": {"color2", "angle"}, "around": {"angle"}}.get(s.way, set())
        return tuple(k for k in knobs if k not in away)
    return knobs


def moves(node: Node | None) -> list[str]:
    """What can change over time."""
    if node is None:
        return []
    if isinstance(node, EffectNode):
        return naming.can_move(node.settings)
    return [k for k in knobs_of(node) if k in NodeSettings.MOVES]
