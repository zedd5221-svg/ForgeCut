"""Every edit in a few plain words, for the edit list, the review and the live view."""

from dataclasses import dataclass

from .schema import CleanupSettings, Clip, ClipSettings, Crop, Cut, EditPlan, LayerEdit, MadeBy
from .timing import Arrangement, plays, span

KINDS = {
    "cut": "Cuts", "clip": "Clips", "caption": "Subtitles", "zoom": "Zooms", "reframe": "Framing",
    "music": "Music", "sound": "Sound effects", "cleanup": "Sound cleanup", "transition": "Transitions", "color": "Colors",
}  # fmt: skip
KINDS_ONE = {
    "cut": "Cut", "clip": "Clip", "caption": "Subtitle", "zoom": "Zoom", "reframe": "Framing",
    "music": "Music", "sound": "Sound effect", "cleanup": "Sound cleanup", "transition": "Transition", "color": "Color",
}  # fmt: skip
CUT_NAMES = {
    "silence": "Silence", "pause": "Long pause", "filler": "Filler word", "repeat": "Repeated words", "mistake": "Mistake",
    "boring": "Slow part", "off_topic": "Off topic", "other": "Removed part",
}  # fmt: skip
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
    parts = []
    if settings.speed != 1:
        parts.append(f"speed {settings.speed:g}x")
    if settings.volume != 1:
        parts.append("muted" if not settings.volume else f"volume {settings.volume:.0%}")
    if settings.fade_in or settings.fade_out:
        parts.append("sound fades")
    if settings.crop != Crop():
        parts.append("cropped")
    if settings.scale != 1:
        parts.append(f"size {settings.scale:.0%}")
    if settings.x or settings.y:
        parts.append("moved")
    if settings.rotation:
        parts.append(f"turned {settings.rotation:g}°")
    text = ", ".join(parts) or "Clip"
    return text[0].upper() + text[1:]


def cut_text(cut: Cut) -> str:
    return f"{CUT_NAMES[cut.settings.kind]}, {cut.end - cut.start:.1f} s"


def cleanup_text(settings: CleanupSettings) -> str:
    parts = [text for text, on in (("less noise", settings.noise), ("even voice", settings.even), (f"{settings.loudness or 0:g} LUFS", settings.loudness is not None)) if on]
    text = ", ".join(parts) or "nothing"
    return text[0].upper() + text[1:]


def layer_text(layer: LayerEdit, names: dict[str, str]) -> str:
    """`names` are of the media files, by id."""
    settings = layer.settings
    if layer.type == "caption":
        return " ".join(word.text for word in settings.words)
    if layer.type == "zoom":
        return f"{'Punch-in' if settings.style == 'punch' else 'Slow push-in'}, {settings.strength:.0%}"
    if layer.type == "cleanup":
        return cleanup_text(settings)
    if layer.type == "reframe":
        return "Follows the person" if len(settings.path) > 1 else "Keeps this part of the picture"
    if layer.type in ("music", "sound"):
        return names.get(settings.media_id, "Missing file")
    return {"transition": "Transition", "color": "Color"}[layer.type]


def edit_text(edit: Clip | Cut | LayerEdit, names: dict[str, str]) -> str:
    if edit.type == "cut":
        return cut_text(edit)
    if edit.type == "clip":
        return clip_text(edit.settings)
    return layer_text(edit, names)


def edit_rows(plan: EditPlan, names: dict[str, str]) -> list[EditRow]:
    """In the order of the finished video. Clips only when something about them was changed,
    and nothing that lies in a removed part."""
    order = Arrangement(plan)
    rows, at = [], 0.0
    for edit in plan.video:
        placed = order.clip(edit.id)
        if edit.type == "cut" or not edit.enabled or edit.settings != ClipSettings():
            rows.append(EditRow(edit.id, edit.type, at, edit_text(edit, names), edit.made_by, edit.reason, edit.enabled, edit.locked, placed.until if placed else at))
        if placed:
            at = placed.until
    for layer in plan.layers:
        there = span(layer, order)
        if there is None:
            continue
        start, until = there
        rows.append(EditRow(layer.id, layer.type, start, layer_text(layer, names), layer.made_by, layer.reason, layer.enabled, layer.locked, until))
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
        if layer.type in ("zoom", "transition", "sound", "music") and new(layer) and (layer.clip_id is None or order.clip(layer.clip_id)):
            stops.append((when(plan, layer.id), (layer.id,)))
    return [ids for _, ids in sorted(stops, key=lambda stop: stop[0])]
