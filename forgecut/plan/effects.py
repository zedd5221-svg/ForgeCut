"""Changing zooms, framing, overlays, music, sound effects and the sound cleanup by hand. Every function gives back a new plan.

Times here are seconds of the finished video. The plan itself keeps them in the way `schema.py` explains.
"""

from collections.abc import Iterable

from ..fusion.editing import chained
from ..fx import KINDS as EFFECTS
from ..fx import defaults
from ..fx.kinds import LONG
from ..fx.passing import KINDS as PASSINGS
from ..fx.passing import defaults as passing_defaults
from .curves import in_source, replaced, shifted
from .layers import path_at, path_between
from .schema import OWN_LENGTH, TINY, WHOLE, Bars, Camera, Cleanup, Color, EditPlan, Effect, EffectSettings, Follow, Format, FramePoint, Graphic, LayerEdit, MadeBy, Moving, Music, Null, Overlay, Reframe, Sound, Transition, Zoom
from .stack import level_of, order_of
from .timing import Arrangement, Placed, passage_of, span

SHORTEST = 0.2  # seconds
ZOOM = 1.6  # seconds; a new zoom
PASSING = 0.6  # seconds; most transitions
PAGE = 4.0  # seconds; a new graphic
SEEN = 2.4  # seconds; a new overlay
ROOM_LONG = 5.0  # seconds; a new null or camera
AROUND = 0.8  # seconds; a frame that is placed by hand changes the way before and after it


def set_layers(plan: EditPlan, ids: Iterable[str], changes: dict, **maker) -> EditPlan:
    """The settings of these layers. A setting that a layer doesn't have is left out. `maker` says who changed it."""
    ids, maker = set(ids), {"made_by": MadeBy.MANUAL, "agent": None, "locked": True} | maker

    def changed(layer: LayerEdit) -> LayerEdit:
        if layer.id not in ids:
            return layer
        mine = {name: value for name, value in changes.items() if name in type(layer.settings).model_fields}
        settings = type(layer.settings).model_validate(layer.settings.model_dump() | (replaced(layer.settings, mine) if isinstance(layer.settings, Moving) else mine))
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
    if layer.type == "transition":
        return _place_transition(plan, layer, start, end, order)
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
    if layer.type in ("graphic", "overlay", "effect", "null", "camera") and layer.clip_id:
        if moved or abs(end - now[1]) < 0.002:  # what is after the end of the video stays
            end = (start if moved else now[0]) + layer.end - layer.start
        if layer.type == "graphic" and not moved and abs(start - now[0]) > 0.002:  # its texts still come when they are said
            texts = tuple(t.model_copy(update={"at": round(max(0.0, t.at + now[0] - start), 3)}) for t in layer.settings.texts)
            changes["settings"] = layer.settings.model_copy(update={"texts": texts})
    if layer.type in ("color", "bars", "effect", "overlay", "null", "camera") and layer.clip_id is None:
        if moved:
            start = min(start, max(0.0, order.length - (now[1] - now[0])))
            end = start + now[1] - now[0]
        changes |= {"start": min(start, max(0.0, order.length - SHORTEST)), "end": WHOLE if end >= order.length - 0.02 else end}
    elif layer.clip_id is None:
        changes |= {"start": start, "end": end}
    elif layer.type in OWN_LENGTH:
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
    if isinstance(layer.settings, Moving) and layer.settings.curves:
        settings = changes.get("settings", layer.settings)
        if in_source(layer):  # the marks go along with a zoom
            changes["settings"] = shifted(settings, changes["start"] - layer.start) if moved else settings
        elif not moved and (there := span(layer.model_copy(update=changes), order)):  # the marks stay at their moments when the start moves
            changes["settings"] = shifted(settings, now[0] - there[0])
    new = layer.model_copy(update={**changes, "made_by": MadeBy.MANUAL, "agent": None, "locked": True})
    return plan.changed(layers=tuple(new if l.id == layer_id else l for l in plan.layers))


def _inside(clip: Placed, start: float, end: float) -> tuple[float, float]:
    a, b = min(max(start, clip.at), clip.until - min(SHORTEST, clip.length)), min(end, clip.until)
    return a, max(b, a + min(SHORTEST, clip.length))


def _place_transition(plan: EditPlan, layer: Transition, start: float, end: float, order: Arrangement) -> EditPlan:
    """An edge changes how long it is, on both sides of the cut. As a whole it goes to the nearest other cut."""
    now, changes = passage_of(layer, order), {}
    if abs((end - start) - (now.end - now.start)) < 0.002:
        to = now.cut + start - now.start
        edges = [*((c.at, c, "start") for c in order.clips), (order.length, order.clips[-1], "end")]
        _, clip, at = min(edges, key=lambda e: abs(e[0] - to))
        if (clip.id, at) == (layer.clip_id, layer.settings.at) or transition_of(plan, clip.id, at):
            return plan
        edge = clip.edit.start if at == "start" else clip.edit.end
        changes = {"clip_id": clip.id, "start": edge, "end": edge + layer.end - layer.start, "settings": layer.settings.model_copy(update={"at": at})}
    else:
        one, two = now.cut - start, end - now.cut
        moved = one if abs(start - now.start) > abs(end - now.end) else two
        long = moved * 2 if now.before and now.after else moved
        changes = {"end": layer.start + min(max(long, 0.1), longest_transition(now))}
    new = layer.model_copy(update={**changes, "made_by": MadeBy.MANUAL, "agent": None, "locked": True})
    return plan.changed(layers=tuple(new if l.id == layer.id else l for l in plan.layers))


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


def graphic_at(plan: EditPlan, at: float, long: float = PAGE, settings: dict | None = None, **maker) -> tuple[EditPlan, str] | None:
    """It belongs to the clip that plays then, moves with it, and can go on over the next ones."""
    return _with_clip(plan, Graphic, at, long, settings, maker)


def overlay_at(plan: EditPlan, at: float, long: float = SEEN, settings: dict | None = None, **maker) -> tuple[EditPlan, str] | None:
    """Like a graphic. Without a file in the `settings` it is a stand-in."""
    return _with_clip(plan, Overlay, at, long, settings, maker)


def effect_at(plan: EditPlan, at: float, kind: str, long: float | None = None, settings: dict | None = None, whole: bool = False, **maker) -> tuple[EditPlan, str] | None:
    """A video effect. It moves with the clip that plays then, like a graphic, or lies over the `whole` video."""
    long = (EFFECTS[kind].long if kind in EFFECTS else LONG) if long is None else long
    settings = _new(kind) | (settings or {})
    if not whole:
        return _with_clip(plan, Effect, at, long, settings, maker)
    if not Arrangement(plan).clips:
        return None
    layer = Effect(start=0, end=WHOLE, settings=settings, **({"locked": True} | maker))
    return add(plan, layer), layer.id


def _new(kind: str) -> dict:
    """The settings of a new effect. A Fusion effect brings its own."""
    return defaults(kind) if kind in EFFECTS else EffectSettings(kind=kind).model_dump()


def spread(plan: EditPlan, ids: Iterable[str], whole: bool, at: float, **maker) -> EditPlan:
    """These effects over the whole video; or only for a moment again, from `at`."""
    ids, order = set(ids), Arrangement(plan)
    maker = {"made_by": MadeBy.MANUAL, "agent": None, "locked": True} | maker
    clip = order.clip_at(at)

    def changed(layer: LayerEdit) -> LayerEdit:
        if layer.id not in ids or layer.type not in ("effect", "null", "camera") or clip is None or whole == (layer.clip_id is None):
            return layer
        there = span(layer, order)
        was = there[0] if there else 0.0
        if whole:
            return layer.model_copy(update={"clip_id": None, "start": 0.0, "end": WHOLE, "settings": shifted(layer.settings, was), **maker})
        start = min(max(clip.to_source(at), clip.edit.start), clip.edit.end - 0.01)
        return layer.model_copy(update={"clip_id": clip.id, "settings": shifted(layer.settings, was - clip.to_out(start)), "start": start, "end": start + _long(layer), **maker})

    return plan.changed(layers=tuple(map(changed, plan.layers)))


def _long(layer: LayerEdit) -> float:
    if layer.type == "effect":
        return EFFECTS[layer.settings.kind].long if layer.settings.kind in EFFECTS else 2.0
    return ROOM_LONG


def as_kind(plan: EditPlan, ids: Iterable[str], kind: str, settings: dict | None = None, **maker) -> EditPlan:
    """Another effect in the same place. It starts with the settings of a new one."""
    ids = [l.id for l in plan.layers if l.id in set(ids) and l.type == "effect"]
    return set_layers(plan, ids, _new(kind) | (settings or {}), **maker)


def combine(plan: EditPlan, ids: Iterable[str], **maker) -> tuple[EditPlan, str] | None:
    """These effects as one Fusion effect, in the order of the stack. Everything looks as before."""
    order = Arrangement(plan)
    there = [(l, at) for l in plan.layers if l.id in set(ids) and l.type == "effect" and l.enabled and (at := span(l, order))]
    if not there:
        return None
    there.sort(key=lambda one: order_of(one[0], *one[1]))
    start, end = min(at[0] for _, at in there), max(at[1] for _, at in there)
    whole = any(l.clip_id is None for l, _ in there)
    comp = chained([(l.settings, at[0] - start, at[1] - start) for l, at in there], end - start)
    top, gone = level_of(there[-1][0]), {l.id for l, _ in there}
    settings = EffectSettings(kind="fusion", text=there[0][0].settings.text if len(there) == 1 and there[0][0].settings.comp else "My effect", comp=comp)
    made = effect_at(plan.changed(layers=tuple(l for l in plan.layers if l.id not in gone)), start + 1e-4, "fusion", end - start, settings.model_dump(), whole, **maker)
    if made is None:
        return None
    plan, new = made
    first = there[0][0] if there[0][1][0] == start else min(there, key=lambda one: one[1][0])[0]

    def exact(layer: LayerEdit) -> LayerEdit:
        """In its place in the stack, and to the very moment of the first one: chance comes from the time since then."""
        changes = {"level": top} if level_of(layer) != top else {}
        if layer.clip_id and layer.clip_id == first.clip_id and abs(layer.start - first.start) < 0.01:
            changes |= {"start": first.start, "end": first.start + end - start}
        return layer.model_copy(update=changes)

    return plan.changed(layers=tuple(exact(l) if l.id == new else l for l in plan.layers)), new


# Nulls and the camera


def null_at(plan: EditPlan, at: float, long: float = ROOM_LONG, settings: dict | None = None, whole: bool = False, **maker) -> tuple[EditPlan, str] | None:
    return _in_room(plan, Null, at, long, settings, whole, maker)


def camera_at(plan: EditPlan, at: float, long: float = ROOM_LONG, settings: dict | None = None, whole: bool = False, **maker) -> tuple[EditPlan, str] | None:
    return _in_room(plan, Camera, at, long, settings, whole, maker)


def _in_room(plan: EditPlan, kind: type[Null | Camera], at: float, long: float, settings: dict | None, whole: bool, maker: dict) -> tuple[EditPlan, str] | None:
    """Either moves with the clip that plays then, like a graphic, or is there for the `whole` video."""
    if not whole:
        return _with_clip(plan, kind, at, long, settings, maker)
    if not Arrangement(plan).clips:
        return None
    layer = kind(start=0, end=WHOLE, settings=settings or {}, **({"locked": True} | maker))
    return add(plan, layer), layer.id


def can_follow(layer: LayerEdit) -> bool:
    return layer.type in ("overlay", "effect", "null", "camera")


def followers(plan: EditPlan, null_id: str) -> list[LayerEdit]:
    return [l for l in plan.layers if l.follows and l.follows.id == null_id]


def would_circle(plan: EditPlan, layer_id: str, null_id: str) -> bool:
    """The null follows this layer already, so the layer can't follow it."""
    layers, now = {l.id: l for l in plan.layers}, null_id
    for _ in range(len(layers) + 1):
        if now == layer_id:
            return True
        above = layers[now].follows if now in layers else None
        if above is None:
            return False
        now = above.id
    return True


def follow(plan: EditPlan, ids: Iterable[str], tie: Follow | None, **maker) -> EditPlan:
    """These layers follow a null from now on, or nobody. See `Room.tie`."""
    maker = {"made_by": MadeBy.MANUAL, "agent": None, "locked": True} | maker
    ids = {l.id for l in plan.layers if l.id in set(ids) and can_follow(l) and (tie is None or not would_circle(plan, l.id, tie.id))}
    return plan.changed(layers=tuple(l.model_copy(update={"follows": tie, **maker}) if l.id in ids and l.follows != tie else l for l in plan.layers))


def set_flat(plan: EditPlan, ids: Iterable[str], flat: bool, **maker) -> EditPlan:
    """They stay on the screen, or the camera moves them like everything else."""
    ids, maker = set(ids), {"made_by": MadeBy.MANUAL, "agent": None, "locked": True} | maker
    return plan.changed(layers=tuple(l.model_copy(update={"flat": flat, **maker}) if l.id in ids and l.flat != flat else l for l in plan.layers))


def as_passing(plan: EditPlan, ids: Iterable[str], kind: str, settings: dict | None = None, **maker) -> EditPlan:
    """Another transition at the same cuts, as long as they were."""
    ids = [l.id for l in plan.layers if l.id in set(ids) and l.type == "transition"]
    changes = passing_defaults(kind) | (settings or {})
    changes.pop("at", None)
    return set_layers(plan, ids, changes, **maker)


def _with_clip(plan: EditPlan, kind: type[Graphic | Overlay | Effect | Null | Camera], at: float, long: float, settings: dict | None, maker: dict) -> tuple[EditPlan, str] | None:
    clip = Arrangement(plan).clip_at(at)
    if clip is None:
        return None
    start = min(max(clip.to_source(at), clip.edit.start), clip.edit.end - 0.01)
    layer = kind(clip_id=clip.id, start=start, end=start + max(SHORTEST, long), settings=settings or {}, **({"locked": True} | maker))
    return add(plan, layer), layer.id


def replace_overlays(plan: EditPlan, ids: Iterable[str], media_id: str, **maker) -> EditPlan:
    """A file of the user in the place of these. They keep their place, size and times."""
    return set_layers(plan, ids, {"media_id": media_id, "source_start": 0}, **maker)


def music_at(plan: EditPlan, media_id: str, at: float, long: float, **maker) -> tuple[EditPlan, str]:
    """`long` is the whole track. It stops where the video stops."""
    settings = {"media_id": media_id, "fade_in": 0.5 if at > 0.05 else 0, "fade_out": 1.5}
    layer = Music(start=at, end=at + max(0.05, long), settings=settings, **({"locked": True} | maker))
    return add(plan, layer), layer.id


# Transitions, colors and black bars


def transition_of(plan: EditPlan, clip_id: str, at: str = "start") -> Transition | None:
    return next((l for l in plan.layers if l.type == "transition" and l.clip_id == clip_id and l.settings.at == at), None)


def longest_transition(passage) -> float:
    """Half of the clips beside it, at most."""
    sides = [clip.length for clip in (passage.before, passage.after) if clip]
    return min(sides) if len(sides) == 2 else sides[0] / 2


def transition_at(plan: EditPlan, clip_id: str, kind: str = "crossfade", at: str = "start", long: float | None = None, settings: dict | None = None, **maker) -> tuple[EditPlan, str]:
    """Into this clip, or out of it. The one that is there already is replaced."""
    long = PASSINGS[kind].long if long is None else long
    edit = next(e for e in plan.video if e.id == clip_id)
    edge = edit.start if at == "start" else edit.end
    layer = Transition(clip_id=clip_id, start=edge, end=edge + max(0.1, long), settings=passing_defaults(kind) | (settings or {}) | {"at": at}, **({"locked": True} | maker))
    old = transition_of(plan, clip_id, at)
    return add(plan.changed(layers=tuple(l for l in plan.layers if l is not old)), layer), layer.id


def with_length(plan: EditPlan, ids: Iterable[str], long: float, **maker) -> EditPlan:
    """How many seconds these transitions take. As far as the clips beside them allow."""
    ids, order = set(ids), Arrangement(plan)
    maker = {"made_by": MadeBy.MANUAL, "agent": None, "locked": True} | maker

    def changed(layer: LayerEdit) -> LayerEdit:
        if layer.id not in ids or layer.type != "transition":
            return layer
        there = passage_of(layer, order)
        most = longest_transition(there) if there else long
        end = layer.start + max(0.1, min(long, most))
        return layer if abs(end - layer.end) < TINY else layer.model_copy(update={"end": end, **maker})

    return plan.changed(layers=tuple(map(changed, plan.layers)))


def color_of(plan: EditPlan, clip_id: str | None = None) -> Color | None:
    """The colors of a clip, or those over the whole video."""
    return next((l for l in plan.layers if l.type == "color" and l.clip_id == clip_id), None)


def set_color(plan: EditPlan, changes: dict, clip_id: str | None = None, **maker) -> tuple[EditPlan, str]:
    """Of one clip, or of the whole video. Makes them when there are none."""
    now = color_of(plan, clip_id)
    if now is None:
        edit = next((e for e in plan.video if e.id == clip_id), None)
        now = Color(clip_id=clip_id, start=edit.start if edit else 0, end=edit.end if edit else WHOLE, **({"locked": True} | maker))
        plan = add(plan, now)
    return set_layers(plan, [now.id], changes, **maker), now.id


def bars_of(plan: EditPlan) -> Bars | None:
    return next((l for l in plan.layers if l.type == "bars"), None)


def set_bars(plan: EditPlan, ratio: float | None, **maker) -> tuple[EditPlan, str]:
    """Black bars over the whole video. None takes them away."""
    now = bars_of(plan)
    if ratio is None:
        return plan.changed(layers=tuple(l for l in plan.layers if l.type != "bars")), ""
    if now is None:
        now = Bars(start=0, end=WHOLE, **({"locked": True} | maker))
        plan = add(plan, now)
    return set_layers(plan, [now.id], {"ratio": ratio}, **maker), now.id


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
