"""Marks (keyframes) in a plan: which settings can have them, where they are in the finished video, and changing them.

A `Target` is an edit, or a box inside a Fusion effect. `curves.py` has the curve itself.
"""

from dataclasses import dataclass

from . import curves
from .schema import Clip, ClipSettings, Cut, EditPlan, LayerEdit, MadeBy, Mark, Moving
from .timing import Arrangement, mark_out, mark_time, span


@dataclass(frozen=True)
class Target:
    edit: str
    node: str = ""


def edit_of(plan: EditPlan, target: Target) -> Clip | Cut | LayerEdit | None:
    return next((e for e in (*plan.video, *plan.layers) if e.id == target.edit), None)


def settings_of(plan: EditPlan, target: Target) -> Moving | None:
    """None when it has no settings that can have marks."""
    edit = edit_of(plan, target)
    if edit is None:
        return None
    settings = (edit.settings.clip or ClipSettings()) if edit.type == "cut" else edit.settings
    if target.node:
        comp = getattr(settings, "comp", None)
        node = comp.node(target.node) if comp else None
        settings = node.settings if node else None
    return settings if isinstance(settings, Moving) else None


def with_settings(plan: EditPlan, target: Target, settings: Moving) -> EditPlan:
    """By hand, so it is locked, except for a clip."""
    if target.node:
        whole = Target(target.edit)
        comp = settings_of(plan, whole).comp
        nodes = tuple(n.model_copy(update={"settings": settings}) if n.id == target.node else n for n in comp.nodes)
        return with_settings(plan, whole, settings_of(plan, whole).model_copy(update={"comp": comp.model_copy(update={"nodes": nodes})}))
    maker = {"made_by": MadeBy.MANUAL, "agent": None}
    if any(l.id == target.edit for l in plan.layers):
        return plan.changed(layers=tuple(l.model_copy(update={"settings": settings, "locked": True, **maker}) if l.id == target.edit else l for l in plan.layers))
    from .edits import set_clips  # it needs the layers, and they need this

    return set_clips(plan, [target.edit], {name: getattr(settings, name) for name in type(settings).model_fields})


def reach_of(plan: EditPlan, target: Target, order: Arrangement | None = None) -> tuple[float, float] | None:
    """From when until when it plays, in the seconds of its marks."""
    edit, order = edit_of(plan, target), order or Arrangement(plan)
    if edit is None:
        return None
    if edit.type in ("clip", "cut"):
        return (edit.start, edit.end) if order.clip(edit.id) else None
    there = span(edit, order)
    if there is None:
        return None
    if curves.in_source(edit):
        return edit.start, edit.end
    return 0.0, there[1] - there[0]


def edit_now(plan: EditPlan, edit: Clip | Cut | LayerEdit, out: float, order: Arrangement) -> Clip | Cut | LayerEdit:
    """The same edit with the settings that it has at this moment of the finished video."""
    if not getattr(edit.settings, "curves", ()):
        return edit
    at = time_at(plan, Target(edit.id), out, order)
    return edit if at is None else edit.model_copy(update={"settings": curves.settled(edit.settings, at)})


def time_at(plan: EditPlan, target: Target, out: float, order: Arrangement | None = None) -> float | None:
    """A moment of the finished video in the seconds of its marks. Before its start and after its end it is the first or last one."""
    edit, order = edit_of(plan, target), order or Arrangement(plan)
    there = reach_of(plan, target, order)
    at = mark_time(edit, order, out) if there else None
    return None if at is None else min(max(at, there[0]), there[1])


def out_at(plan: EditPlan, target: Target, at: float, order: Arrangement | None = None) -> float | None:
    """The other way."""
    edit = edit_of(plan, target)
    return mark_out(edit, order or Arrangement(plan), at) if edit else None


def near_of(plan: EditPlan, target: Target, out: float, fps: float, order: Arrangement | None = None) -> float:
    """How close to a mark still counts as on it: about half a frame, in the seconds of the marks."""
    edit, order = edit_of(plan, target), order or Arrangement(plan)
    clip = order.clip(edit.id if edit.type in ("clip", "cut") else edit.clip_id) if curves.in_source(edit) else None
    return 0.6 / fps * (clip.speed_at(clip.to_source(out)) if clip else 1.0)


def changed(settings: Moving, changes: dict, at: float | None, reach: float) -> dict:
    """The same changes, but a setting that has marks gets this value at this moment, instead of everywhere."""
    if "curves" in changes or at is None or not settings.curves:
        return changes
    plain, marked = {}, settings
    for name, value in changes.items():
        if curves.curve_of(settings, name) and isinstance(value, (int, float)) and not isinstance(value, bool):
            marked = curves.put_mark(marked, name, at, float(value), reach)
        else:
            plain[name] = value
    return plain | {"curves": marked.curves} if marked is not settings else plain


# Ready-made speeds: shares of the clip, and how fast it is there

RAMPS: dict[str, tuple[str, tuple[tuple[float, float], ...]]] = {
    "bullet": ("Bullet time: fast, almost still, fast", ((0, 2.2), (0.36, 2.2), (0.46, 0.2), (0.6, 0.2), (0.7, 2.2), (1, 2.2))),
    "hero": ("Hero: normal, slow, normal", ((0, 1), (0.3, 1), (0.42, 0.3), (0.62, 0.3), (0.74, 1), (1, 1))),
    "montage": ("Montage: fast and slow in turns", ((0, 2.5), (0.2, 2.5), (0.3, 0.45), (0.42, 0.45), (0.52, 2.5), (0.66, 2.5), (0.76, 0.45), (1, 0.45))),
    "rush_in": ("Rush in: fast, then slow", ((0, 3.5), (0.45, 3.5), (0.62, 0.5), (1, 0.5))),
    "rush_out": ("Rush out: slow, then fast", ((0, 0.5), (0.4, 0.5), (0.58, 3.5), (1, 3.5))),
    "flash": ("Quick jump: normal, very fast, normal", ((0, 1), (0.38, 1), (0.46, 6), (0.56, 6), (0.64, 1), (1, 1))),
    "breathe": ("Breathing: slowly up and down", ((0, 1), (0.25, 0.55), (0.5, 1.3), (0.75, 0.55), (1, 1))),
}  # fmt: skip


def ramp(edit: Clip | Cut, kind: str) -> tuple[Mark, ...]:
    long = edit.end - edit.start
    return tuple(Mark(at=round(edit.start + share * long, 4), value=speed) for share, speed in RAMPS[kind][1])
