"""Changing the video track by hand. Every function gives back a new plan.

A part that is taken away becomes a Cut, so it stays visible between the clips and can be
brought back. Subtitles and other layers follow their part of the video.
"""

from collections.abc import Iterable
from dataclasses import dataclass

from .curves import replaced
from .layers import settle
from .schema import TINY, WITH_FILE, Clip, ClipSettings, Cut, CutSettings, EditPlan, Kept, LayerEdit, MadeBy, new_id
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
    return Clip(id=edit.id, media_id=edit.media_id, start=edit.start, end=edit.end, locked=edit.locked, settings=edit.settings.clip or ClipSettings())


def _removed(clip: Clip, start: float, end: float, reason: str, **more) -> Cut:
    """It remembers the speed, volume and so on of its clip."""
    settings = CutSettings(clip=None if clip.settings == ClipSettings() else clip.settings)
    return Cut(media_id=clip.media_id, start=start, end=end, reason=reason, locked=True, settings=settings, **more)


def _without(cuts: Iterable[Clip | Cut], media_id: str, start: float, end: float) -> list[Clip | Cut]:
    """This part of the file plays again, so no removed part covers it any more."""
    done: list[Clip | Cut] = []
    for edit in cuts:
        if plays(edit) or edit.media_id != media_id or edit.start >= end - TINY or edit.end <= start + TINY:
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
        before = _add_cut(before, _removed(old, old.start, start, "Trimmed"), at_end=True)
        kept = _forget(kept, old.media_id, old.start, start)
    if end < old.end - TINY:
        after = _add_cut(after, _removed(old, end, old.end, "Trimmed"), at_end=False)
        kept = _forget(kept, old.media_id, end, old.end)
    for a, b in ((start, old.start), (old.end, end)):
        if b - a > TINY:
            before, after = _without(before, old.media_id, a, b), _without(after, old.media_id, a, b)
            kept = _remember(kept, old.media_id, a, b)
    return _use(plan, (*before, old.model_copy(update={"start": start, "end": end}), *after), kept=kept)


def _add_cut(edits: list[Clip | Cut], cut: Cut, at_end: bool) -> list[Clip | Cut]:
    """Trimming twice makes one removed part, not two."""
    beside = edits[-1 if at_end else 0] if edits else None
    if beside is not None and beside.type == "cut" and beside.enabled and (beside.reason, beside.media_id, beside.settings) == (cut.reason, cut.media_id, cut.settings):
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
            video.append(_removed(edit, edit.start, edit.end, "Deleted", id=edit.id))
            kept = _forget(kept, edit.media_id, edit.start, edit.end)
    layers = tuple(l for l in plan.layers if l.id not in ids and l.clip_id not in gone)
    return _use(plan, video, layers=layers, kept=kept)


def restore(plan: EditPlan, ids: Iterable[str]) -> EditPlan:
    """Removed parts play again, in their old place. A cut stays in the plan, turned off."""
    ids = set(ids)
    done = []
    for edit in plan.video:
        if edit.id in ids and not plays(edit):
            edit = edit.model_copy(update={"enabled": edit.type == "clip", "locked": True})
        done.append(edit)
    return _use(plan, done)


def take_away(plan: EditPlan, ids: Iterable[str]) -> EditPlan:
    """As if these edits were never made: removed parts play again, clips get their normal settings, layers go."""
    ids = set(ids)
    video, kept = [], plan.kept
    for edit in plan.video:
        if edit.id in ids:
            if not plays(edit):
                kept = _remember(kept, edit.media_id, edit.start, edit.end)
            settings = _clip_from(edit).settings if edit.type == "cut" else ClipSettings()  # the settings of the clip around a cut stay
            edit = _clip_from(edit).model_copy(update={"enabled": True, "settings": settings, "made_by": MadeBy.MANUAL, "agent": None, "reason": "", "locked": False})
        video.append(edit)
    return _use(plan, video, layers=tuple(l for l in plan.layers if l.id not in ids), kept=kept)


def turn(plan: EditPlan, ids: Iterable[str], on: bool) -> EditPlan:
    """Edits can be turned off without losing them. A cut that is off plays; a clip that is off doesn't."""
    ids = set(ids)

    def turned(edit):
        return edit.model_copy(update={"enabled": on, "locked": True}) if edit.id in ids and edit.enabled != on else edit

    return plan.changed(video=tuple(map(turned, plan.video)), layers=tuple(map(turned, plan.layers)))


def lock(plan: EditPlan, ids: Iterable[str], locked: bool) -> EditPlan:
    """The AI and Auto Edit leave locked edits alone."""
    ids = set(ids)

    def changed(edit):
        return edit.model_copy(update={"locked": locked}) if edit.id in ids else edit

    return plan.changed(video=tuple(map(changed, plan.video)), layers=tuple(map(changed, plan.layers)))


def set_clips(plan: EditPlan, ids: Iterable[str], changes: dict, **maker) -> EditPlan:
    """Speed, volume, crop, place, size and turn of these clips. `maker` as in `remove_parts`."""
    ids, maker = set(ids), {"made_by": MadeBy.MANUAL, "agent": None} | maker
    video = []
    for edit in plan.video:
        if edit.id in ids and plays(edit):
            clip = _clip_from(edit)
            settings = ClipSettings.model_validate(clip.settings.model_dump() | replaced(clip.settings, changes))
            if settings != clip.settings:
                edit = clip.model_copy(update={"settings": settings, **maker})
        video.append(edit)
    return _use(plan, video)


def remove_parts(plan: EditPlan, parts: Iterable[tuple[str, float, float]], reason: str, **maker) -> EditPlan:
    """Takes parts out of clips: the clip, and the first and last moment in its file. `maker` is what the new
    cuts say about who made them; without it they are the user's own."""
    wanted: dict[str, list[tuple[float, float]]] = {}
    for clip_id, start, end in sorted(parts, key=lambda p: p[1]):
        wanted.setdefault(clip_id, []).append((start, end))
    kind = maker.pop("kind", "other")
    video: list[Clip | Cut] = []
    kept = plan.kept
    for edit in plan.video:
        if edit.id not in wanted or not plays(edit):
            video.append(edit)
            continue
        clip, joined = _clip_from(edit), []
        for start, end in wanted[edit.id]:
            start, end = max(start, edit.start), min(end, edit.end)
            if end - start < TINY:
                continue
            start = edit.start if start - edit.start < SHORTEST / 2 else start  # no crumbs
            end = edit.end if edit.end - end < SHORTEST / 2 else end
            if joined and start - joined[-1][1] < SHORTEST / 2:
                joined[-1][1] = max(end, joined[-1][1])
            else:
                joined.append([start, end])
        at, first = edit.start, True
        for start, end in (*joined, (edit.end, edit.end)):
            if start - at > TINY:
                video.append(clip.model_copy(update={"start": at, "end": start} | ({} if first else {"id": new_id()})))
                first = False
            if end - start > TINY:
                cut = _removed(clip, start, end, reason)
                video.append(cut.model_copy(update={"settings": cut.settings.model_copy(update={"kind": kind}), **maker}))
                kept = _forget(kept, edit.media_id, start, end)
            at = end
    return _use(plan, video, kept=kept)


def bring_back(plan: EditPlan, parts: Iterable[tuple[str, float, float]]) -> EditPlan:
    """The opposite: parts of what was removed play again. They join the clips they were taken from."""
    wanted: dict[str, list[tuple[float, float]]] = {}
    for edit_id, start, end in sorted(parts, key=lambda p: p[1]):
        wanted.setdefault(edit_id, []).append((start, end))
    video: list[Clip | Cut] = []
    kept, new = plan.kept, set()
    for edit in plan.video:
        if edit.id not in wanted or plays(edit):
            video.append(edit)
            continue
        clip = _clip_from(edit).model_copy(update={"enabled": True, "made_by": MadeBy.MANUAL, "agent": None, "reason": "", "locked": False})
        at, first = edit.start, True
        for start, end in (*wanted[edit.id], (edit.end, edit.end)):
            start, end = max(start, at), min(end, edit.end)
            if TINY < end - start < SHORTEST / 2:  # no crumbs
                start = max(at, end - SHORTEST / 2)
                end = min(edit.end, start + SHORTEST / 2)
            if start - at > TINY:
                video.append(edit.model_copy(update={"start": at, "end": start} | ({} if first else {"id": new_id()})))
                first = False
            if end - start > TINY:
                video.append(clip.model_copy(update={"id": new_id(), "start": start, "end": end}))
                new.add(video[-1].id)
                kept = _remember(kept, edit.media_id, start, end)
            at = max(at, end)
    return _use(plan, _joined(video, new), kept=kept)


def _joined(video: list[Clip | Cut], new: set[str]) -> list[Clip | Cut]:
    """A new clip that goes on where its neighbour stops becomes a part of it. Other clips stay apart,
    because the user can have split them on purpose."""
    done: list[Clip | Cut] = []
    grown = False
    for edit in video:
        last = done[-1] if done else None
        if (
            last and (grown or edit.id in new) and edit.type == last.type == "clip" and edit.enabled and last.enabled
            and edit.media_id == last.media_id and abs(edit.start - last.end) < TINY and edit.settings == last.settings
        ):  # fmt: skip
            done[-1] = last.model_copy(update={"end": edit.end, "locked": last.locked or edit.locked})
            grown = edit.id in new
        else:
            done.append(edit)
            grown = edit.id in new
    return done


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
            new = [_clip_from(cut).model_copy(update={"id": new_id(), "start": a, "end": b, "enabled": True, "locked": False})]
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
        names = {layer.id: new_id() for layer in copy.layers}
        layers += [retied(layer, names).model_copy(update={"id": names[layer.id], "clip_id": clip.id}) for layer in copy.layers]
    places = [n for n, edit in enumerate(plan.video) if plays(edit)]
    at = places[to] if to < len(places) else len(plan.video)
    return plan.changed(video=(*plan.video[:at], *clips, *plan.video[at:]), layers=(*plan.layers, *layers)), [clip.id for clip in clips]


def retied(layer: LayerEdit, names: dict[str, str]) -> LayerEdit:
    """A copy follows the copy of its null, when that was copied too. `names` are the new ids by the old ones."""
    if layer.follows is None or layer.follows.id not in names:
        return layer
    return layer.model_copy(update={"follows": layer.follows.model_copy(update={"id": names[layer.follows.id]})})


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
        layers=tuple(_without_file(l, media_id) for l in plan.layers if l.clip_id not in gone and not (l.type in WITH_FILE and l.settings.media_id == media_id) and not _types(l, media_id)),
        kept=tuple(keep for keep in plan.kept if keep.media_id != media_id),
    )


def _types(layer: LayerEdit, media_id: str) -> bool:
    """Whether it is the coding edit of this song."""
    return layer.type == "effect" and layer.settings.code is not None and layer.settings.code.media_id == media_id


def _without_file(layer: LayerEdit, media_id: str) -> LayerEdit:
    """An effect stays, but it has no file any more."""
    if layer.type != "effect" or media_id not in layer.settings.files():
        return layer
    return layer.model_copy(update={"settings": layer.settings.without_file(media_id)})


def used_by_clips(plan: EditPlan) -> set[str]:
    """The files that play in the edit. A file of which everything was removed is not in it."""
    playing = {edit.media_id for edit in plan.video if plays(edit)}
    fused = {m for l in plan.layers if l.type == "effect" for m in l.settings.files()}
    return playing | fused | {l.settings.media_id for l in plan.layers if l.type in WITH_FILE and l.settings.media_id}


@dataclass(frozen=True)
class Gap:
    """What doesn't play between two clips: cuts, and clips that were turned off. `index` is the number of the clip after it."""

    index: int
    cuts: tuple[Clip | Cut, ...]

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
        else:
            now.append(edit)
    return [*found, Gap(index, tuple(now))] if now else found
