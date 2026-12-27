"""Pieces of an edit that the user keeps to use again: clips with all that is on them, or titles, effects, pictures and sounds
by themselves. A piece belongs to no edit: `take` copies it out of one, and `put` places it in one."""

import json
import re
from collections.abc import Iterable

from pydantic import Field, model_validator

from .curves import in_source, shifted
from .edits import Copied, copied, paste, retied
from .effects import SHORTEST, _with_clip, add, zoom_at
from .schema import WHOLE, Clip, EditPlan, LayerEdit, MadeBy, Model, Moving, new_id
from .timing import Arrangement, plays, span

CAN_STAY = ("zoom", "effect", "graphic", "overlay", "null", "camera", "sound", "music")  # the other layers mean nothing without their edit
FRESH = {"made_by": MadeBy.MANUAL, "agent": None, "reason": "", "locked": True, "enabled": True}


class KeptClip(Model):
    clip: Clip
    layers: tuple[LayerEdit, ...] = Field(default=(), max_length=5000)


class KeptLayer(Model):
    layer: LayerEdit = Field(description="It has no clip, and starts at 0")
    after: float = Field(default=0, ge=0, description="Seconds after the first one of the piece")
    long: float = Field(gt=0, description="Seconds of the finished video")
    whole: bool = Field(default=False, description="It lies over the whole video")


class Piece(Model):
    clips: tuple[KeptClip, ...] = Field(default=(), max_length=500)
    layers: tuple[KeptLayer, ...] = Field(default=(), max_length=500)

    @model_validator(mode="after")
    def _has_something(self):
        if not self.clips and not self.layers:
            raise ValueError("a piece has a clip or a layer")
        return self

    @property
    def length(self) -> float:
        """Seconds of the finished video. 0 when it goes over the whole video."""
        if self.clips:
            return Arrangement(EditPlan(video=tuple(c.clip for c in self.clips))).length
        return max((l.after + l.long for l in self.layers if not l.whole), default=0.0)

    @property
    def media_ids(self) -> set[str]:
        return {c.clip.media_id for c in self.clips} | EditPlan(layers=tuple(_loose(l) for c in self.clips for l in c.layers) + tuple(k.layer for k in self.layers)).media_ids()

    def with_files(self, new: dict[str, str]) -> "Piece":
        """The same with other ids for its files."""
        text = self.model_dump_json()
        for old, other in new.items():
            text = text.replace(json.dumps(old), json.dumps(other))
        return Piece.model_validate_json(text)


def _loose(layer: LayerEdit) -> LayerEdit:
    return layer.model_copy(update={"clip_id": None, "id": new_id()})


def take(plan: EditPlan, ids: Iterable[str]) -> Piece | None:
    """The clips with these ids, and everything on them. Without a clip, the layers with these ids, as far apart as they are."""
    ids, order = set(ids), Arrangement(plan)
    if clips := copied(plan, ids):
        return Piece(clips=tuple(KeptClip(clip=c.clip, layers=c.layers) for c in clips))
    there = [(at, layer) for layer in plan.layers if layer.id in ids and layer.type in CAN_STAY and (at := span(layer, order))]
    if not there:
        return None
    starts = [at[0] for at, layer in there if layer.end < WHOLE]
    first, kept, names = min(starts, default=0.0), [], {layer.id: new_id() for _, layer in there}
    for (start, end), layer in there:
        whole = layer.end >= WHOLE
        long = end - start if layer.type == "zoom" or whole else layer.end - layer.start  # also the part after the end of the video
        settings = shifted(layer.settings, -layer.start) if in_source(layer) else layer.settings
        alone = retied(layer, names).model_copy(update={"id": names[layer.id], "clip_id": None, "start": 0.0, "end": WHOLE if whole else long, "settings": settings})
        kept.append(KeptLayer(layer=alone, after=0.0 if whole else max(0.0, start - first), long=max(0.01, long), whole=whole))
    return Piece(layers=tuple(kept))


def put(plan: EditPlan, piece: Piece, at: float, to: int) -> tuple[EditPlan, list[str]]:
    """Its clips before the clip with number `to`, or its layers from the moment `at` of the finished video. Also gives the new ids."""
    if piece.clips:
        return paste(plan, [Copied(c.clip, c.layers) for c in piece.clips], to)
    order, new, names = Arrangement(plan), [], {}
    if not order.clips:
        return plan, []
    at = min(max(0.0, at), max(0.0, order.length - min(SHORTEST, order.length)))
    for one in piece.layers:
        if (made := _put_layer(plan, one, at + one.after)) is not None:
            plan, layer_id = made
            new.append(layer_id)
            names[one.layer.id] = layer_id
    of = {one.layer.id: one.layer for one in piece.layers}
    more = {names[i]: {"follows": retied(l, names).follows, "flat": l.flat} for i, l in of.items() if i in names and (l.follows or l.flat)}
    there = {l.id for l in plan.layers}
    more = {i: c | ({"follows": None} if c["follows"] and c["follows"].id not in there else {}) for i, c in more.items()}  # its null was not taken along
    return (plan.changed(layers=tuple(l.model_copy(update=more[l.id]) if l.id in more else l for l in plan.layers)) if more else plan), new


def _put_layer(plan: EditPlan, one: KeptLayer, at: float) -> tuple[EditPlan, str] | None:
    layer = one.layer
    if one.whole or layer.type == "music":
        placed = layer.model_copy(update={"id": new_id(), "start": 0.0 if one.whole else at, "end": WHOLE if one.whole else at + one.long, **FRESH})
        return add(plan, placed), placed.id
    if at >= Arrangement(plan).length:  # after the end of the video
        return None
    if layer.type != "zoom":
        return _with_clip(plan, type(layer), at, one.long, layer.settings.model_dump(), FRESH)
    made = zoom_at(plan, at, one.long, layer.settings.model_dump(), **FRESH)
    if made is None or not (isinstance(layer.settings, Moving) and layer.settings.curves):
        return made
    plan, new = made
    layers = tuple(l.model_copy(update={"settings": shifted(l.settings, l.start)}) if l.id == new else l for l in plan.layers)
    return plan.changed(layers=layers), new


def name_of(plan: EditPlan, ids: Iterable[str], name: str) -> str:
    """A short name for a new piece. `name` is what the first edit is called."""
    ids = set(ids)
    clips = sum(plays(e) for e in plan.video if e.id in ids)
    many = clips or sum(l.id in ids and l.type in CAN_STAY for l in plan.layers)
    name = re.sub(r"\s+", " ", name).strip() or "Piece"
    return (f"{name[:44]} and {many - 1} more" if many > 1 else name)[:60]
