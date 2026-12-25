"""Changing the video track by hand. Every function gives back a new plan.

A part that is taken away becomes a Cut, so it stays visible between the clips and can be
brought back. Subtitles and other layers follow their part of the video.
"""

from collections.abc import Iterable
from dataclasses import dataclass

from .layers import settle
from .schema import TINY, Clip, ClipSettings, Cut, CutSettings, EditPlan, Kept, LayerEdit, MadeBy, new_id
from .timing import Arrangement, plays

SHORTEST = 0.1  # seconds; a clip can't get smaller


@dataclass(frozen=True)
class Copied:
    """A clip on the clipboard, with its subtitles."""

    clip: Clip
    layers: tuple[LayerEdit, ...]


def _use(plan: EditPlan, video: Iterable[Clip | Cut], **more) -> EditPlan:
    video = tuple(video)
    return plan.changed(video=video, layers=settle(more.pop("layers", plan.layers), plan.video, video), **more)


def _place(plan: EditPlan, edit_id: str) -> int:
    return next(n for n, edit in enumerate(plan.video) if edit.id == edit_id)


def _clip_from(edit: Clip | Cut) -> Clip:
    """A cut that was turned off plays, and becomes a real clip when it is changed."""
    if edit.type == "clip":
        return edit
    return Clip(id=edit.id, media_id=edit.media_id, start=edit.start, end=edit.end, locked=edit.locked)


def _removed(media_id: str, start: float, end: float, reason: str, **more) -> Cut:
    return Cut(media_id=media_id, start=start, end=end, reason=reason, locked=True, **more)


def _without(cuts: Iterable[Clip | Cut], media_id: str, start: float, end: float) -> list[Clip | Cut]:
    """This part of the file plays again, so no cut covers it any more."""
    done: list[Clip | Cut] = []
    for edit in cuts:
        if edit.type != "cut" or plays(edit) or edit.media_id != media_id or edit.start >= end - TINY or edit.end <= start + TINY:
            done.append(edit)
            continue
        first = True
        for a, b in ((edit.start, start), (end, edit.end)):
            if b - a > TINY:
                done.append(edit.model_copy(update={"start": a, "end": b} | ({} if first else {"id": new_id()})))
                first = False
    return done


def split(plan: EditPlan, clip_id: str, at: float) -> EditPlan:
    """`at` is a moment of the source."""
    place = _place(plan, clip_id)
    clip = _clip_from(plan.video[place])
    if at - clip.start < SHORTEST / 2 or clip.end - at < SHORTEST / 2:
        return plan
    halves = clip.model_copy(update={"end": at}), clip.model_copy(update={"id": new_id(), "start": at})
    return _use(plan, (*plan.video[:place], *halves, *plan.video[place + 1 :]))


def limits(plan: EditPlan, clip_id: str, duration: float) -> tuple[float, float]:
    """How far the edges of a clip can go. It stops at a neighbour that plays the next part of the same
    file, so nothing plays twice."""
    order = Arrangement(plan)
    place = next(n for n, clip in enumerate(order.clips) if clip.id == clip_id)
    this = order.clips[place].edit
    low, high = 0.0, max(duration, this.end)
    before = order.clips[place - 1].edit if place else None
    after = order.clips[place + 1].edit if place + 1 < len(order.clips) else None
    if before and before.media_id == this.media_id and before.end <= this.start + TINY:
        low = before.end
    if after and after.media_id == this.media_id and after.start >= this.end - TINY:
        high = after.start
    return low, high


def trim(plan: EditPlan, clip_id: str, start: float, end: float, duration: float) -> EditPlan:
    """Move the edges of a clip. What it loses becomes a removed part beside it; what it gets back
    is taken from the removed parts."""
    low, high = limits(plan, clip_id, duration)
    place = _place(plan, clip_id)
    old = _clip_from(plan.video[place])
    least = min(SHORTEST, old.end - old.start)
    start, end = max(low, start), min(high, end)
    if start > old.start:
        start = max(old.start, min(start, old.end - least))  # it stays on the part it had
    if end < old.end:
        end = min(old.end, max(end, old.start + least))
    if end - start < least:
        end = start + least
    if abs(start - old.start) < TINY and abs(end - old.end) < TINY:
        return plan
    before, after = list(plan.video[:place]), list(plan.video[place + 1 :])
    kept = plan.kept
    if start > old.start + TINY:
        before = _add_cut(before, _removed(old.media_id, old.start, start, "Trimmed"), at_end=True)
        kept = _forget(kept, old.media_id, old.start, start)
    if end < old.end - TINY:
        after = _add_cut(after, _removed(old.media_id, end, old.end, "Trimmed"), at_end=False)
        kept = _forget(kept, old.media_id, end, old.end)
    for a, b in ((start, old.start), (old.end, end)):
        if b - a > TINY:
            before, after = _without(before, old.media_id, a, b), _without(after, old.media_id, a, b)
            kept = _remember(kept, old.media_id, a, b)
    return _use(plan, (*before, old.model_copy(update={"start": start, "end": end}), *after), kept=kept)


def _add_cut(edits: list[Clip | Cut], cut: Cut, at_end: bool) -> list[Clip | Cut]:
    """Trimming twice makes one removed part, not two."""
    beside = edits[-1 if at_end else 0] if edits else None
    if beside is not None and beside.type == "cut" and beside.enabled and beside.reason == cut.reason and beside.media_id == cut.media_id:
        if at_end and abs(beside.end - cut.start) < TINY:
            return [*edits[:-1], beside.model_copy(update={"end": cut.end})]
        if not at_end and abs(beside.start - cut.end) < TINY:
            return [beside.model_copy(update={"start": cut.start}), *edits[1:]]
    return [*edits, cut] if at_end else [cut, *edits]


def _remember(kept: tuple[Kept, ...], media_id: str, start: float, end: float) -> tuple[Kept, ...]:
    beside = [k for k in kept if k.media_id == media_id and k.start <= end + TINY and k.end >= start - TINY]
    joined = Kept(media_id=media_id, start=min([start, *(k.start for k in beside)]), end=max([end, *(k.end for k in beside)]))
    return (*(k for k in kept if k not in beside), joined)


def _forget(kept: tuple[Kept, ...], media_id: str, start: float, end: float) -> tuple[Kept, ...]:
    done = []
    for keep in kept:
        if keep.media_id != media_id or keep.start >= end - TINY or keep.end <= start + TINY:
            done.append(keep)
            continue
        done += [Kept(media_id=media_id, start=a, end=b) for a, b in ((keep.start, start), (end, keep.end)) if b - a > TINY]
    return tuple(done)


def delete(plan: EditPlan, ids: Iterable[str]) -> EditPlan:
    """Clips become removed parts. A copy just goes away, because its part still plays elsewhere.
    Subtitles are really deleted."""
    ids = set(ids)
    video, kept, gone = [], plan.kept, set()
    left = [edit for edit in plan.video if plays(edit) and edit.id not in ids]
    for edit in plan.video:
        if edit.id not in ids or not plays(edit):
            video.append(edit)
        elif edit.type == "cut":  # it was brought back; now it is removed again
            video.append(edit.model_copy(update={"enabled": True}))
        elif any(o.media_id == edit.media_id and o.start <= edit.start + TINY and o.end >= edit.end - TINY for o in left):
            gone.add(edit.id)
        else:
            video.append(_removed(edit.media_id, edit.start, edit.end, "Deleted", id=edit.id, settings=CutSettings(kind="other")))
            kept = _forget(kept, edit.media_id, edit.start, edit.end)
    layers = tuple(l for l in plan.layers if l.id not in ids and l.clip_id not in gone)
    return _use(plan, video, layers=layers, kept=kept)


def restore(plan: EditPlan, ids: Iterable[str]) -> EditPlan:
    """Removed parts play again, in their old place. The cut stays in the plan, turned off."""
    ids = set(ids)
    done = []
    for edit in plan.video:
        if edit.id in ids and edit.type == "cut" and edit.enabled:
            edit = edit.model_copy(update={"enabled": False, "locked": True})
        done.append(edit)
    return _use(plan, done)


def give_back(plan: EditPlan, cut_ids: Iterable[str], seconds: float, from_start: bool) -> EditPlan:
    """Bring back only a part of what was removed between two clips: its first or its last seconds.
    `cut_ids` are the cuts between them, in order."""
    order = [edit for edit in plan.video if edit.id in set(cut_ids)]
    video = list(plan.video)
    kept = plan.kept
    for cut in order if from_start else reversed(order):
        take = min(seconds, cut.end - cut.start)
        if take < TINY:
            break
        seconds -= take
        a, b = (cut.start, cut.start + take) if from_start else (cut.end - take, cut.end)
        place = next(n for n, edit in enumerate(video) if edit.id == cut.id)
        clip = _touching(video, place, cut, from_start)
        rest = [] if cut.end - cut.start - take < SHORTEST / 2 else [cut.model_copy(update={"start": b} if from_start else {"end": a})]
        if not rest:
            a, b = cut.start, cut.end
        if clip is None:
            if b - a < SHORTEST and rest:
                break  # not worth a clip of its own
            new = [Clip(media_id=cut.media_id, start=a, end=b)]
            video[place : place + 1] = [*new, *rest] if from_start else [*rest, *new]
        else:
            video[clip] = _clip_from(video[clip]).model_copy(update={"end": b} if from_start else {"start": a})
            video[place : place + 1] = rest
        kept = _remember(kept, cut.media_id, a, b)
    return _use(plan, video, kept=kept)


def _touching(video: list[Clip | Cut], place: int, cut: Cut, before: bool) -> int | None:
    """The clip that ends where the cut starts, or starts where it ends, if they are neighbours."""
    near = place - 1 if before else place + 1
    if not 0 <= near < len(video) or not plays(video[near]) or video[near].media_id != cut.media_id:
        return None
    gap = video[near].end - cut.start if before else video[near].start - cut.end
    return near if abs(gap) < 0.001 else None


def move(plan: EditPlan, ids: Iterable[str], to: int) -> EditPlan:
    """`to` counts the clips that are not moved: 0 is before all of them."""
    ids = set(ids)
    moving = [edit for edit in plan.video if edit.id in ids and plays(edit)]
    ids = {edit.id for edit in moving}
    rest = [edit for edit in plan.video if edit.id not in ids]
    places = [n for n, edit in enumerate(rest) if plays(edit)]
    at = places[to] if to < len(places) else len(rest)
    return _use(plan, (*rest[:at], *moving, *rest[at:]))


def copied(plan: EditPlan, ids: Iterable[str]) -> list[Copied]:
    ids = set(ids)
    return [Copied(_clip_from(edit), tuple(l for l in plan.layers if l.clip_id == edit.id)) for edit in plan.video if edit.id in ids and plays(edit)]


def paste(plan: EditPlan, copies: list[Copied], to: int) -> tuple[EditPlan, list[str]]:
    """Before the clip with number `to`. Also gives the ids of the new clips."""
    clips, layers = [], []
    for copy in copies:
        clip = copy.clip.model_copy(update={"id": new_id(), "made_by": MadeBy.MANUAL, "agent": None, "reason": "", "locked": False})
        clips.append(clip)
        layers += [layer.model_copy(update={"id": new_id(), "clip_id": clip.id}) for layer in copy.layers]
    places = [n for n, edit in enumerate(plan.video) if plays(edit)]
    at = places[to] if to < len(places) else len(plan.video)
    return plan.changed(video=(*plan.video[:at], *clips, *plan.video[at:]), layers=(*plan.layers, *layers)), [clip.id for clip in clips]


def duplicate(plan: EditPlan, ids: Iterable[str]) -> tuple[EditPlan, list[str]]:
    """Right after the last one of them."""
    ids = set(ids)
    numbers = [n for n, clip in enumerate(Arrangement(plan).clips) if clip.id in ids]
    return paste(plan, copied(plan, ids), numbers[-1] + 1) if numbers else (plan, [])


def add_media(plan: EditPlan, media_id: str, duration: float, to: int | None = None) -> tuple[EditPlan, str]:
    """A whole file, at the end or before the clip with number `to`."""
    clip = Clip(media_id=media_id, start=0, end=duration, settings=ClipSettings())
    places = [n for n, edit in enumerate(plan.video) if plays(edit)]
    at = places[to] if to is not None and to < len(places) else len(plan.video)
    return plan.changed(video=(*plan.video[:at], clip, *plan.video[at:])), clip.id


def drop_media(plan: EditPlan, media_id: str) -> EditPlan:
    """The file leaves the project: also its removed parts and what belongs to them."""
    gone = {edit.id for edit in plan.video if edit.media_id == media_id}
    return plan.changed(
        video=tuple(edit for edit in plan.video if edit.id not in gone),
        layers=tuple(l for l in plan.layers if l.clip_id not in gone and not (l.type in ("sound", "music") and l.settings.media_id == media_id)),
        kept=tuple(keep for keep in plan.kept if keep.media_id != media_id),
    )


def used_by_clips(plan: EditPlan) -> set[str]:
    """The files that play in the edit. A file of which everything was removed is not in it."""
    playing = {edit.media_id for edit in plan.video if plays(edit)}
    return playing | {l.settings.media_id for l in plan.layers if l.type in ("sound", "music")}


@dataclass(frozen=True)
class Gap:
    """What was removed between two clips. `index` is the number of the clip after it."""

    index: int
    cuts: tuple[Cut, ...]

    @property
    def length(self) -> float:
        return sum(cut.end - cut.start for cut in self.cuts)

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(cut.id for cut in self.cuts)


def gaps(plan: EditPlan) -> list[Gap]:
    found, now, index = [], [], 0
    for edit in plan.video:
        if plays(edit):
            if now:
                found.append(Gap(index, tuple(now)))
                now = []
            index += 1
        elif edit.type == "cut":
            now.append(edit)
    return [*found, Gap(index, tuple(now))] if now else found
