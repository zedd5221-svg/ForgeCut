"""The brand of the user in an edit: an intro before the video, an outro after it, and a logo over it.

They are an ordinary clip and an ordinary overlay, so they can be changed by hand like everything else. Their reason
tells that they belong to the brand. `apart` takes them out before something works on the video itself, such as Auto Edit,
and `together` puts them back in their places.
"""

from dataclasses import dataclass

from .schema import WHOLE, Clip, Cut, EditPlan, LayerEdit, Overlay
from .timing import Arrangement

INTRO, OUTRO, LOGO = "Brand: intro", "Brand: outro", "Brand: logo"
WHOLE_VIDEO = ("cleanup", "color", "bars")  # these lie over the intro too


@dataclass(frozen=True)
class Parts:
    """What belongs to the brand, and the layers that go with these clips."""

    intro: tuple[Clip | Cut, ...] = ()
    outro: tuple[Clip | Cut, ...] = ()
    logos: tuple[Overlay, ...] = ()
    layers: tuple[LayerEdit, ...] = ()

    def __bool__(self) -> bool:
        return bool(self.intro or self.outro or self.logos)


def is_brand(edit: Clip | Cut | LayerEdit) -> bool:
    return edit.reason in (INTRO, OUTRO, LOGO)


def has_brand(plan: EditPlan) -> bool:
    return any(is_brand(e) for e in (*plan.video, *plan.layers))


def _length(video: tuple[Clip | Cut, ...]) -> float:
    return Arrangement(EditPlan(video=video)).length


def _moved(layer: LayerEdit, by: float) -> LayerEdit:
    """What has its own place in the finished video goes along with the video, not with the intro."""
    if layer.clip_id is not None or layer.type in WHOLE_VIDEO or not by or (layer.start <= 0 and layer.end >= WHOLE):
        return layer
    start = max(0.0, layer.start + by)
    return layer.model_copy(update={"start": start, "end": WHOLE if layer.end >= WHOLE else max(start + 0.05, layer.end + by)})


def apart(plan: EditPlan) -> tuple[EditPlan, Parts]:
    """The edit without the brand."""
    if not has_brand(plan):
        return plan, Parts()
    intro, outro = (tuple(e for e in plan.video if e.reason == reason) for reason in (INTRO, OUTRO))
    ours = {e.id for e in (*intro, *outro)}
    logos = tuple(l for l in plan.layers if l.reason == LOGO)
    with_clips = tuple(l for l in plan.layers if l.clip_id in ours)
    gone = {l.id for l in (*logos, *with_clips)}
    first = _length(intro) if plan.video and plan.video[0].id in ours else 0.0
    rest = tuple(_moved(l, -first) for l in plan.layers if l.id not in gone)
    return plan.changed(video=tuple(e for e in plan.video if e.id not in ours), layers=rest), Parts(intro, outro, logos, with_clips)


def together(plan: EditPlan, parts: Parts) -> EditPlan:
    """The edit with this brand, and no other one."""
    plan, _ = apart(plan)
    if not parts or not plan.video:
        return plan
    first, whole = _length(parts.intro), Arrangement(plan).length
    layers = tuple(_moved(l, first) for l in plan.layers)
    end = first + whole if parts.outro else WHOLE  # the outro has a picture of its own
    logos = tuple(l.model_copy(update={"start": first, "end": max(first + 0.05, end)}) for l in parts.logos)
    return plan.changed(video=(*parts.intro, *plan.video, *parts.outro), layers=(*layers, *parts.layers, *logos))
