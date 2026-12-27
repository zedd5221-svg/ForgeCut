"""Every edit in a few plain words, for the edit list, the review and the live view."""

from dataclasses import dataclass

from ..fx import name_of
from ..fx.passing import KINDS as PASSINGS
from ..fx.shapes import called
from .brand import INTRO, OUTRO, is_brand
from .cameras import MOVES as CAMERA_MOVES
from .schema import CameraSettings, CleanupSettings, Clip, ClipSettings, ColorSettings, Crop, Cut, EditPlan, EffectSettings, Format, GraphicSettings, LayerEdit, MadeBy, OverlaySettings
from .timing import Arrangement, plays, span

KINDS = {
    "cut": "Cuts", "clip": "Clips", "caption": "Subtitles", "zoom": "Zooms", "reframe": "Framing",
    "music": "Music", "sound": "Sound effects", "cleanup": "Sound cleanup", "transition": "Transitions", "effect": "Effects", "graphic": "Graphics", "overlay": "Overlays", "color": "Colors", "bars": "Letterbox",
    "camera": "Camera", "null": "Nulls",
}  # fmt: skip
KINDS_ONE = {
    "cut": "Cut", "clip": "Clip", "caption": "Subtitle", "zoom": "Zoom", "reframe": "Framing",
    "music": "Music", "sound": "Sound effect", "cleanup": "Sound cleanup", "transition": "Transition", "effect": "Effect", "graphic": "Graphic", "overlay": "Overlay", "color": "Color", "bars": "Letterbox",
    "camera": "Camera", "null": "Null",
}  # fmt: skip
CUT_NAMES = {
    "silence": "Silence", "pause": "Long pause", "filler": "Filler word", "repeat": "Repeated words", "mistake": "Mistake",
    "boring": "Slow part", "off_topic": "Off topic", "other": "Removed part",
}  # fmt: skip
TRANSITIONS = {kind.id: kind.name for kind in PASSINGS.values()}
WHERE = {"all": "", "person": "only the person", "behind": "behind the person"}
ZOOMS = {"punch": "Punch-in", "push": "Slow push-in", "pull": "Pull-out"}
GRAPHICS = {"behind": "Paper behind the person", "list": "Page with a list", "frame": "Video on a page"}
OVERLAYS = {
    "sticker": "Sticker", "card": "Card", "paper": "On paper, with tape", "plain": "Only the picture", "polaroid": "Instant photo", "circle": "Circle",
    "neon": "Neon sign", "window": "Window of a computer", "phone": "On a phone", "comic": "Comic panel", "full": "Over the whole video",
}  # fmt: skip
WAYS = {
    "pop": "Pop", "slide": "Slide from the side", "fade": "Fade", "rise": "From below", "drop": "Fall from above", "grow": "Grow", "slam": "Slam from large", "bounce": "Bounce like rubber",
    "spin": "Spin", "roll": "Roll", "flip": "Turn around like a card", "swing": "Swing", "wipe": "Wipe", "blur": "Out of a blur", "flicker": "Flicker", "none": "At once",
}  # fmt: skip
LOOPS = {
    "none": "Stands still", "float": "Floats", "wiggle": "Wiggles", "pulse": "Pulses", "heartbeat": "Beats like a heart", "swing": "Swings", "spin": "Spins", "shake": "Shakes",
    "bounce": "Bounces", "orbit": "Moves in a circle", "jelly": "Like jelly", "drift": "Slowly gets larger", "blink": "Blinks",
}  # fmt: skip
LOOKS = {"none": "No look", "teal_orange": "Teal and orange", "warm_film": "Warm film", "moody": "Moody", "black_white": "Black and white", "custom": "My own (.cube)"}
SHAPES = {(9, 16): "vertical reel, 9:16", (16, 9): "wide, 16:9", (1, 1): "square, 1:1"}
MAKERS = {MadeBy.AUTO: "Auto", MadeBy.AI: "AI", MadeBy.MANUAL: "Manual"}


@dataclass(frozen=True)
class EditRow:
    id: str
    kind: str
    at: float  # in seconds of the finished video
    text: str
    maker: MadeBy
    reason: str
    on: bool
    locked: bool
    until: float = 0.0


def clip_text(settings: ClipSettings) -> str:
    """What is special about a clip."""
    parts, moving = [], {c.name for c in settings.curves}
    if "speed" in moving:
        parts.append("speed changes")
    elif settings.speed != 1:
        parts.append(f"speed {settings.speed:g}x")
    if settings.between != "none":
        parts.append("frames generated" if settings.between == "make" else "frames mixed")
    if settings.motion_blur or "motion_blur" in moving:
        parts.append("motion blur")
    if "volume" in moving:
        parts.append("volume changes")
    elif settings.volume != 1:
        parts.append("muted" if not settings.volume else f"volume {settings.volume:.0%}")
    if settings.fade_in or settings.fade_out:
        parts.append("sound fades")
    if settings.crop != Crop():
        parts.append("cropped")
    if moving & {"scale", "x", "y", "rotation"}:
        parts.append("moves")
    if settings.scale != 1 and "scale" not in moving:
        parts.append(f"size {settings.scale:.0%}")
    if (settings.x or settings.y) and not moving & {"x", "y"}:
        parts.append("moved")
    if settings.rotation and "rotation" not in moving:
        parts.append(f"turned {settings.rotation:g}°")
    text = ", ".join(parts) or "Clip"
    return text[0].upper() + text[1:]


def cut_text(cut: Cut) -> str:
    return f"{CUT_NAMES[cut.settings.kind]}, {cut.end - cut.start:.1f} s"


def cleanup_text(settings: CleanupSettings) -> str:
    parts = [text for text, on in (("less noise", settings.noise), ("even voice", settings.even), (f"{settings.loudness or 0:g} LUFS", settings.loudness is not None)) if on]
    text = ", ".join(parts) or "nothing"
    return text[0].upper() + text[1:]


def color_text(settings: ColorSettings) -> str:
    parts = []
    if settings.look != "none" and settings.intensity:
        name = settings.lut.removesuffix(".cube") or "Own look" if settings.look == "custom" else LOOKS[settings.look]
        parts.append(name + (f" {settings.intensity:.0%}" if settings.intensity < 1 else ""))
    for name in ("brightness", "contrast", "saturation", "temperature"):
        if value := getattr(settings, name):
            parts.append(f"{name} {value * 100:+.0f}")
    parts += [name for name in ("vignette", "grain") if getattr(settings, name)]
    if settings.curves:
        parts.append("changes over time")
    text = ", ".join(parts) or "No change"
    return text[0].upper() + text[1:]


def graphic_text(settings: GraphicSettings) -> str:
    """What is written on it comes first: that is what people know it by."""
    shown = settings.texts if settings.kind == "list" else settings.texts[:1]
    said = ", ".join(t.text for t in shown)
    return f"“{said}”, {GRAPHICS[settings.kind][0].lower()}{GRAPHICS[settings.kind][1:]}" if said else GRAPHICS[settings.kind]


def overlay_text(settings: OverlaySettings, name: str = "") -> str:
    """`name` is of its file."""
    if settings.stand_in:
        return f"{settings.shows or 'Picture'}, stand-in"
    return settings.shows or name or "Missing file"


def transition_text(kind: str, at: str, length: float, first: bool = False) -> str:
    """`first` is for a transition into the first clip of the video."""
    name = TRANSITIONS[kind]
    if at == "end" or first:
        way, color = "to" if at == "end" else "from", {"fade_white": "white", "fade_color": "a color"}.get(kind, "black")
        if kind.startswith("fade") or kind == "crossfade":
            name = f"Fade {way} {color}"
        else:
            name = f"{name} {way} black" if PASSINGS[kind].both else f"{name} at the {'end' if at == 'end' else 'start'}"
    return f"{name}, {length:.1f} s"


def effect_text(settings: EffectSettings) -> str:
    if settings.kind == "fusion":
        return settings.text or "Fusion effect"
    if settings.code:
        return f"{name_of(settings.kind)} of “{settings.code.title or 'a song'}”"
    return ", ".join(part for part in (called(settings) if settings.kind == "shape" else name_of(settings.kind), WHERE[settings.where]) if part)


def camera_text(settings: CameraSettings) -> str:
    if settings.move in CAMERA_MOVES and settings.move != "free":
        return f"Camera, {CAMERA_MOVES[settings.move].name.lower()}"
    return "Camera, moves" if settings.curves else "Camera"


def shape_text(shape: Format | None) -> str:
    """To go after "a " or "Now "."""
    for (wide, high), name in SHAPES.items():
        if shape and abs(shape.width * high - shape.height * wide) <= 2 * max(wide, high):
            return name
    return ""


def layer_text(layer: LayerEdit, names: dict[str, str], first: bool = False) -> str:
    """`names` are of the media files, by id. `first`: it belongs to the first clip."""
    settings = layer.settings
    if layer.type == "caption":
        return " ".join(word.text for word in settings.words)
    if layer.type == "zoom":
        return f"{ZOOMS[settings.style]}, {settings.strength:.0%}"
    if layer.type == "graphic":
        return graphic_text(settings)
    if layer.type == "effect":
        return effect_text(settings)
    if layer.type == "overlay":
        return overlay_text(settings, names.get(settings.media_id, ""))
    if layer.type == "cleanup":
        return cleanup_text(settings)
    if layer.type == "reframe":
        return "Follows the person" if len(settings.path) > 1 else "Keeps this part of the picture"
    if layer.type in ("music", "sound"):
        return names.get(settings.media_id, "Missing file")
    if layer.type == "transition":
        return transition_text(settings.kind, settings.at, layer.end - layer.start, first)
    if layer.type == "bars":
        return f"Black bars, {settings.ratio:g}:1"
    if layer.type == "null":
        return settings.name.strip() or "Null"
    if layer.type == "camera":
        return camera_text(settings)
    return color_text(settings)


def edit_text(edit: Clip | Cut | LayerEdit, names: dict[str, str]) -> str:
    if edit.type == "cut":
        return cut_text(edit)
    if edit.type == "clip":
        own = {INTRO: "Your intro", OUTRO: "Your outro"}.get(edit.reason, "")
        return clip_text(edit.settings) if not own else own if edit.settings == ClipSettings() else f"{own}, {clip_text(edit.settings)}"
    return layer_text(edit, names)


def edit_rows(plan: EditPlan, names: dict[str, str]) -> list[EditRow]:
    """In the order of the finished video. Clips only when something about them was changed,
    and nothing that lies in a removed part."""
    order = Arrangement(plan)
    rows, at = [], 0.0
    for edit in plan.video:
        placed = order.clip(edit.id)
        if edit.type == "cut" or not edit.enabled or edit.settings != ClipSettings() or is_brand(edit):
            rows.append(EditRow(edit.id, edit.type, at, edit_text(edit, names), edit.made_by, edit.reason, edit.enabled, edit.locked, placed.until if placed else at))
        if placed:
            at = placed.until
    for layer in plan.layers:
        there = span(layer, order)
        if there is None:
            continue
        start, until = there
        first = bool(order.clips) and layer.clip_id == order.clips[0].id
        rows.append(EditRow(layer.id, layer.type, start, layer_text(layer, names, first), layer.made_by, layer.reason, layer.enabled, layer.locked, until))
    return sorted(rows, key=lambda row: row.at)


def when(plan: EditPlan, edit_id: str) -> float | None:
    """The moment of the finished video where an edit is. None when it isn't in the plan."""
    order, at = Arrangement(plan), 0.0
    owners = {}
    for edit in plan.video:
        placed = order.clip(edit.id)
        owners[edit.id] = at
        if edit.id == edit_id:
            return at
        at = placed.until if placed else at
    layer = next((l for l in plan.layers if l.id == edit_id), None)
    if layer is None:
        return None
    if layer.clip_id is None:
        return 0.0 if layer.type == "cleanup" else layer.start
    clip = order.clip(layer.clip_id)
    return clip.to_out(min(max(layer.start, clip.edit.start), clip.edit.end)) if clip else owners[layer.clip_id]


def reviewable(plan: EditPlan, again: bool = False) -> list[tuple[str, ...]]:
    """What the user looks at one by one: every cut between two clips, and every effect. Subtitles are not
    in it, because there are hundreds. Only what Auto Edit or the AI made and the user has not kept yet,
    or everything they made when `again`."""

    def new(edit) -> bool:
        return edit.made_by != MadeBy.MANUAL and edit.enabled and (again or not edit.locked)

    order, stops, now, index = Arrangement(plan), [], [], 0
    for edit in plan.video:
        if plays(edit):
            if now:
                stops.append((order.clips[index].at, tuple(now)))
                now = []
            index += 1
        elif edit.type == "cut" and new(edit):
            now.append(edit.id)
    if now:
        stops.append((order.length, tuple(now)))
    for layer in plan.layers:
        if layer.type in ("zoom", "transition", "effect", "graphic", "overlay", "color", "bars", "null", "camera", "sound", "music") and new(layer) and (layer.clip_id is None or order.clip(layer.clip_id)):
            stops.append((when(plan, layer.id), (layer.id,)))
    return [ids for _, ids in sorted(stops, key=lambda stop: stop[0])]
