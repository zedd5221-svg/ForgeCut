"""The stack: what lies on top of what.

Every type of layer has its normal place. The user can move a layer to another one; then its `level` says where.
Colors that belong to one clip, the framing and the zooms are part of the picture of the clip, and the subtitles
are always on top.
"""

from collections.abc import Sequence

from .schema import EditPlan, EffectSettings, LayerEdit, MadeBy

LOWEST, PERSON, GRAPHIC, OVERLAY, EFFECT, GRAIN, BARS = 0.0, 20.0, 30.0, 40.0, 50.0, 60.0, 70.0
STEP = 0.01  # between layers that had the same place
MOVABLE = ("effect", "graphic", "overlay", "color", "bars")


def needs_person(settings: EffectSettings) -> bool:
    """It is drawn around the person, or only on them, or it is a Fusion that does one of these."""
    if settings.comp is not None:
        return any((n.kind == "effect" and needs_person(n.settings)) or (n.kind == "mask" and n.settings.shape == "person") for n in settings.comp.nodes if n.on)
    from ..fx import KINDS  # it needs the plan itself

    kind = KINDS.get(settings.kind)
    return kind is not None and (kind.person or (kind.sides and settings.where != "all"))


def can_move(layer: LayerEdit) -> bool:
    return layer.type in MOVABLE and not (layer.type == "color" and layer.clip_id)


def level_of(layer: LayerEdit) -> float:
    if layer.level is not None:
        return layer.level
    if layer.type == "effect":
        return PERSON if needs_person(layer.settings) else EFFECT
    return {"graphic": GRAPHIC, "overlay": OVERLAY, "bars": BARS}.get(layer.type, LOWEST)


def order_of(layer: LayerEdit, start: float, end: float) -> tuple:
    """To sort by: the lowest one first. At the same level the one that comes later is on top."""
    return level_of(layer), start, end, layer.settings.kind if layer.type == "effect" else ""


def restack(plan: EditPlan, layer_id: str, stack: Sequence[str]) -> EditPlan:
    """`stack` are the ids of all layers that can move, the lowest one first, with this one in its new place.
    The others keep their order. They only get a number of their own when they need one to tell them apart."""
    layers = {l.id: l for l in plan.layers}
    ids = [i for i in stack if i in layers]
    place = ids.index(layer_id)
    levels = {i: level_of(layers[i]) for i in ids}
    below = levels[ids[place - 1]] if place else None
    above = levels[ids[place + 1]] if place + 1 < len(ids) else None
    new: dict[str, float] = {}
    if below is None or above is None or above - below > STEP / 1000:
        new[layer_id] = above - 1 if below is None and above is not None else below + 1 if above is None and below is not None else (below + above) / 2 if below is not None else 0.0
    else:  # it goes between two that have the same place
        same = [i for i in ids if i == layer_id or levels[i] == below]
        middle = (len(same) - 1) / 2
        others = [v for i, v in levels.items() if i not in same]
        room = min([abs(v - below) for v in others], default=1.0)
        step = min(STEP, room / (len(same) + 1))
        new = {i: below + (n - middle) * step for n, i in enumerate(same)}
    by_hand = {"made_by": MadeBy.MANUAL, "agent": None, "locked": True}
    return plan.changed(layers=tuple(l.model_copy(update={"level": round(new[l.id], 6), **(by_hand if l.id == layer_id else {})}) if l.id in new else l for l in plan.layers))
