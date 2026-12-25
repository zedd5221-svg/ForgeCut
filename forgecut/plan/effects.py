"""Changing zooms, framing, music, sound effects and the sound cleanup by hand. Every function gives back a new plan.

Times here are seconds of the finished video. The plan itself keeps them in the way `schema.py` explains.
"""

from collections.abc import Iterable

from .layers import path_at, path_between
from .schema import TINY, Cleanup, EditPlan, Format, FramePoint, LayerEdit, MadeBy, Music, Reframe, Sound, Zoom
from .timing import Arrangement, Placed, span

SHORTEST = 0.2  # seconds
ZOOM = 1.6  # seconds; a new zoom
AROUND = 0.8  # seconds; a frame that is placed by hand changes the way before and after it


def set_layers(plan: EditPlan, ids: Iterable[str], changes: dict, **maker) -> EditPlan:
    """The settings of these layers. A setting that a layer doesn't have is left out. `maker` says who changed it."""
    ids, maker = set(ids), {"made_by": MadeBy.MANUAL, "agent": None, "locked": True} | maker

    def changed(layer: LayerEdit) -> LayerEdit:
        if layer.id not in ids:
            return layer
        mine = {name: value for name, value in changes.items() if name in type(layer.settings).model_fields}
        settings = type(layer.settings).model_validate(layer.settings.model_dump() | mine)
        return layer if settings == layer.settings else layer.model_copy(update={"settings": settings, **maker})

    return plan.changed(layers=tuple(map(changed, plan.layers)))


def place(plan: EditPlan, layer_id: str, start: float, end: float, media_length: float | None = None) -> EditPlan:
    """Move a layer, or one of its edges. A zoom stays inside one clip. When the start of music moves, its sound
    stays where it was, like the edge of a clip."""
    layer = next(l for l in plan.layers if l.id == layer_id)
    order = Arrangement(plan)
    now = span(layer, order)
    if now is None or not order.clips:
        return plan
    start = max(0.0, start)
    end = max(end, start + SHORTEST)
    moved = abs((end - start) - (now[1] - now[0])) < 0.002  # as a whole, and not only an edge
    changes: dict = {}
    if layer.type in ("music", "sound"):
        begin, long = layer.settings.source_start, layer.end - layer.start
        if moved:
            end = start + long  # also the part after the end of the video
        else:
            begin = begin + start - now[0]
            if begin < 0:
                start, begin = start - begin, 0.0
            if abs(end - now[1]) < 0.002:  # only the start moved: what is after the end of the video stays
                end = now[0] + long
            if media_length:
                end = min(end, start + media_length - begin)
            end = max(end, start + SHORTEST)
        changes["settings"] = layer.settings.model_copy(update={"source_start": round(begin, 4)})
    if layer.clip_id is None:
        changes |= {"start": start, "end": end}
    elif layer.type == "sound":
        clip = order.clip_at(min(start, order.length - TINY))
        at = min(max(clip.to_source(start), clip.edit.start), clip.edit.end - 0.01)
        changes |= {"clip_id": clip.id, "start": at, "end": at + end - start}
    else:
        clip = order.clip_at((start + end) / 2) if moved else order.clip(layer.clip_id)
        a, b = _inside(clip, start, end)
        if moved:  # it keeps its length when it is pushed against the end of the clip
            long = min(end - start, clip.length)
            a = min(max(a, clip.at), clip.until - long)
            b = a + long
        changes |= {"clip_id": clip.id, "start": max(clip.edit.start, clip.to_source(a)), "end": min(clip.edit.end, clip.to_source(b))}
    new = layer.model_copy(update={**changes, "made_by": MadeBy.MANUAL, "agent": None, "locked": True})
    return plan.changed(layers=tuple(new if l.id == layer_id else l for l in plan.layers))


def _inside(clip: Placed, start: float, end: float) -> tuple[float, float]:
    a, b = min(max(start, clip.at), clip.until - min(SHORTEST, clip.length)), min(end, clip.until)
    return a, max(b, a + min(SHORTEST, clip.length))


def add(plan: EditPlan, layer: LayerEdit) -> EditPlan:
    return plan.changed(layers=(*plan.layers, layer))


def zoom_at(plan: EditPlan, at: float, long: float = ZOOM, settings: dict | None = None, **maker) -> tuple[EditPlan, str] | None:
    """A zoom around this moment, inside its clip. None when there is one already."""
    order = Arrangement(plan)
    clip = order.clip_at(at)
    if clip is None:
        return None
    a, b = _inside(clip, at, at + long)
    if b - a < min(long, clip.length) - TINY:  # near the end of the clip: earlier
        a = max(clip.at, b - long)
    taken = [s for l in plan.layers if l.type == "zoom" and l.enabled and (s := span(l, order))]
    if any(x <= at < y for x, y in taken):
        return None
    if any(x < b - TINY and a < y - TINY for x, y in taken):
        before = max((y for x, y in taken if x <= at), default=clip.at)
        after = min((x for x, y in taken if x > at), default=clip.until)
        a, b = max(a, before), min(b, after)
        if b - a < SHORTEST:
            return None
    layer = Zoom(clip_id=clip.id, start=max(clip.edit.start, clip.to_source(a)), end=min(clip.edit.end, clip.to_source(b)), **({"locked": True} | maker))
    if settings:
        layer = layer.model_copy(update={"settings": type(layer.settings).model_validate(settings)})
    return add(plan, layer), layer.id


def sound_at(plan: EditPlan, media_id: str, at: float, long: float, volume: float = 0.7, **maker) -> tuple[EditPlan, str] | None:
    """It belongs to the clip that plays then, and moves with it."""
    clip = Arrangement(plan).clip_at(at)
    if clip is None:
        return None
    start = min(max(clip.to_source(at), clip.edit.start), clip.edit.end - 0.01)
    layer = Sound(clip_id=clip.id, start=start, end=start + max(0.05, long), settings={"media_id": media_id, "volume": volume}, **({"locked": True} | maker))
    return add(plan, layer), layer.id


def music_at(plan: EditPlan, media_id: str, at: float, long: float, **maker) -> tuple[EditPlan, str]:
    """`long` is the whole track. It stops where the video stops."""
    settings = {"media_id": media_id, "fade_in": 0.5 if at > 0.05 else 0, "fade_out": 1.5}
    layer = Music(start=at, end=at + max(0.05, long), settings=settings, **({"locked": True} | maker))
    return add(plan, layer), layer.id


# The sound cleanup


def cleanup_of(plan: EditPlan) -> Cleanup | None:
    """The one that counts."""
    return next((l for l in plan.layers if l.type == "cleanup" and l.enabled), None)


def set_cleanup(plan: EditPlan, changes: dict, **maker) -> tuple[EditPlan, str]:
    """Makes it when there is none."""
    now = next((l for l in plan.layers if l.type == "cleanup"), None)
    if now is None:
        now = Cleanup(start=0, end=max(1.0, Arrangement(plan).length), **({"locked": True} | maker))
        plan = add(plan, now)
    return set_layers(plan, [now.id], changes, **maker), now.id


# The shape of the video, and what part of the picture is in it


def frame_of(plan: EditPlan, clip_id: str) -> Reframe | None:
    return next((l for l in plan.layers if l.type == "reframe" and l.clip_id == clip_id), None)


def with_shape(plan: EditPlan, shape: Format | None, paths: dict[str, tuple[FramePoint, ...]], **maker) -> EditPlan:
    """`paths` are for the clips and cuts whose picture fills the new shape, by id. Framing by hand stays, as long as the shape does."""
    keep = shape is not None and plan.format is not None and (shape.width * plan.format.height == shape.height * plan.format.width)
    mine = {l.clip_id for l in plan.layers if keep and l.type == "reframe" and l.locked}
    layers = [l for l in plan.layers if l.type != "reframe" or l.clip_id in mine]
    for edit in plan.video:
        if edit.id in paths and edit.id not in mine:
            layers.append(Reframe(clip_id=edit.id, start=edit.start, end=edit.end, settings={"path": paths[edit.id]}, **maker))
    return plan.changed(format=shape, layers=tuple(layers))


def set_path(plan: EditPlan, clip_id: str, path: tuple[FramePoint, ...], **maker) -> EditPlan:
    """All of the framing of one clip."""
    edit = next(e for e in plan.video if e.id == clip_id)
    maker = {"made_by": MadeBy.MANUAL, "agent": None, "locked": True} | maker
    now = frame_of(plan, clip_id)
    if now is None:
        return add(plan, Reframe(clip_id=clip_id, start=edit.start, end=edit.end, settings={"path": path}, **maker))
    new = now.model_copy(update={"settings": type(now.settings)(path=path), "enabled": True, **maker})
    return plan.changed(layers=tuple(new if l.id == now.id else l for l in plan.layers))


def move_frame(plan: EditPlan, clip_id: str, moment: float, x: float, y: float) -> EditPlan:
    """The frame was dragged to another place at this moment of the source. A frame that stands still moves
    for the whole clip. One that follows someone goes there and then back on its way."""
    x, y = min(1.0, max(0.0, x)), min(1.0, max(0.0, y))
    now, edit = frame_of(plan, clip_id), next(e for e in plan.video if e.id == clip_id)
    if now is None or len(now.settings.path) == 1:
        return set_path(plan, clip_id, (FramePoint(time=edit.start, x=x, y=y),))
    path = now.settings.path
    before = path_between(path, min(path[0].time, edit.start), max(edit.start, moment - AROUND)) if moment - AROUND > edit.start else ()
    after = path_between(path, min(edit.end, moment + AROUND), max(path[-1].time, edit.end)) if moment + AROUND < edit.end else ()
    # `path_between` gives one point for a part that stands still. It also needs its end.
    if len(before) == 1:
        before = (before[0], before[0].model_copy(update={"time": max(edit.start, moment - AROUND)}))
    if len(after) == 1:
        after = (after[0], after[0].model_copy(update={"time": max(path[-1].time, edit.end)}))
    return set_path(plan, clip_id, (*before, FramePoint(time=moment, x=x, y=y), *after))


def frame_at(plan: EditPlan, clip_id: str, moment: float) -> tuple[float, float]:
    now = frame_of(plan, clip_id)
    return path_at(now.settings.path, moment) if now else (0.5, 0.5)
