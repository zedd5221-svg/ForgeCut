"""Keeping subtitles, zooms and sound effects with the part of the video they belong to.

Every word of a caption belongs to the Clip or Cut that holds its moment of the source.
After the video track changed, `settle` gives each word to its new owner. A caption
that ends up in two of them is divided, and the later part is marked `joined`. The framing of
a vertical video is divided too, so every part keeps its own. Other layers stay whole.
"""

from bisect import bisect_right

from .schema import TINY, Caption, Clip, Cut, FramePoint, LayerEdit, Reframe, Word, new_id


def settle(layers: tuple[LayerEdit, ...], before: tuple[Clip | Cut, ...], after: tuple[Clip | Cut, ...]) -> tuple[LayerEdit, ...]:
    """`before` is the video track these layers belonged to, `after` the new one."""
    old = {edit.id: (number, edit) for number, edit in enumerate(before)}
    now = {edit.id: edit for edit in after}
    done: list[LayerEdit] = []
    for layer in layers:
        if layer.clip_id is None:
            done.append(layer)
            continue
        place, owner = old[layer.clip_id]
        mine = now.get(layer.clip_id)
        if mine and mine.start <= owner.start and mine.end >= owner.end:
            done.append(layer)  # nothing was taken from it
            continue

        def owner_of(moment: float) -> Clip | Cut | None:
            if mine and mine.start <= moment < mine.end:
                return mine
            holding = [(n, edit) for n, edit in enumerate(after) if edit.media_id == owner.media_id and edit.start <= moment < edit.end]
            # The same part can be in the video twice. It goes to the one that didn't have this moment before.
            return min(holding, key=lambda p: (_had(old, p[1].id, moment), abs(p[0] - place)))[1] if holding else mine

        if layer.type == "reframe":
            done += _divide_frame(layer, owner.media_id, after, owner_of)
            continue
        if layer.type != "caption":
            if found := owner_of(layer.start if layer.type == "sound" else (layer.start + layer.end) / 2):
                done.append(layer if found.id == layer.clip_id else layer.model_copy(update={"clip_id": found.id}))
            continue
        done += _divide(layer, owner_of)
    homes = {layer.id: layer.clip_id for layer in layers}
    return _once(homes, _one_frame(homes, done))


def _divide_frame(frame: Reframe, media_id: str, after: tuple[Clip | Cut, ...], owner_of) -> list[Reframe]:
    """For every clip or cut that has a part of it now, the framing of that part."""
    edges = {frame.start, frame.end} | {t for e in after if e.media_id == media_id for t in (e.start, e.end) if frame.start < t < frame.end}
    parts: list[list] = []
    marks = sorted(edges)
    for start, end in zip(marks, marks[1:]):
        found = owner_of((start + end) / 2) if end - start > TINY else None
        if found is None:
            continue
        if parts and parts[-1][0] == found.id and start - parts[-1][2] < TINY:
            parts[-1][2] = end
        else:
            parts.append([found.id, start, end])
    done, used = [], False
    for owner, start, end in parts:
        keeps = owner == frame.clip_id or (not used and all(p[0] != frame.clip_id for p in parts))
        used |= keeps
        settings = frame.settings.model_copy(update={"path": path_between(frame.settings.path, start, end)})
        done.append(frame.model_copy(update={"id": frame.id if keeps else new_id(), "clip_id": owner, "start": start, "end": end, "settings": settings}))
    ids: set[str] = set()
    for number, part in enumerate(done):  # the same clip can have two parts of it
        if part.id in ids:
            done[number] = part.model_copy(update={"id": new_id()})
        ids.add(part.id)
    return done


def path_at(path: tuple[FramePoint, ...], moment: float) -> tuple[float, float]:
    """The point of the picture that is in the middle of the frame."""
    after = bisect_right(path, moment, key=lambda p: p.time)
    if after == 0 or after == len(path):
        point = path[0 if after == 0 else -1]
        return point.x, point.y
    a, b = path[after - 1], path[after]
    part = (moment - a.time) / max(1e-6, b.time - a.time)
    return a.x + (b.x - a.x) * part, a.y + (b.y - a.y) * part


def path_between(path: tuple[FramePoint, ...], start: float, end: float) -> tuple[FramePoint, ...]:
    """Only this part of the way, exactly as it was."""
    inside = [p for p in path if start < p.time < end]
    ends = []
    for moment in (start, end):
        x, y = path_at(path, moment)
        ends.append(FramePoint(time=moment, x=x, y=y))
    if len({(p.x, p.y) for p in (*inside, *ends)}) == 1:
        return (ends[0],)
    return (ends[0], *inside, ends[1])


def _one_frame(homes: dict[str, str | None], layers: list[LayerEdit]) -> list[LayerEdit]:
    """A part that came back can bring its framing to a clip that has one. They become one again."""
    mine: dict[str, list[Reframe]] = {}
    for layer in layers:
        if layer.type == "reframe":
            mine.setdefault(layer.clip_id, []).append(layer)
    if all(len(frames) == 1 for frames in mine.values()):
        return layers
    joined: dict[str, Reframe] = {}
    for owner, frames in mine.items():
        first = min(frames, key=lambda f: (homes.get(f.id) != owner, f.start))
        pieces = [(first.start, _ends(first.settings.path, first.start, first.end))]
        start, end = first.start, first.end
        for other in sorted((f for f in frames if f is not first), key=lambda f: f.start):
            for a, b in ((other.start, min(other.end, start)), (max(other.start, end), other.end)):
                if b - a > TINY:
                    pieces.append((a, _ends(path_between(other.settings.path, a, b), a, b)))
            start, end = min(start, other.start), max(end, other.end)
        path = tuple(p for _, piece in sorted(pieces, key=lambda p: p[0]) for p in piece)
        still = len({(p.x, p.y) for p in path}) == 1
        settings = first.settings.model_copy(update={"path": path[:1] if still else path})
        joined[first.id] = first.model_copy(update={"start": start, "end": end, "settings": settings})
    return [joined.get(l.id, l) for l in layers if l.type != "reframe" or l.id in joined]


def _ends(path: tuple[FramePoint, ...], start: float, end: float) -> tuple[FramePoint, ...]:
    """A path that says where it is at both ends, so another one can follow it."""
    return path if len(path) > 1 else (path[0].model_copy(update={"time": start}), path[0].model_copy(update={"time": end}))


def _once(homes: dict[str, str | None], layers: list[LayerEdit]) -> tuple[LayerEdit, ...]:
    """A part that was in the video twice can come together again. Then only one of its two subtitles stays:
    the one that was there already."""
    new = {l.id for l in layers if l.type == "caption" and l.clip_id is not None and homes.get(l.id) != l.clip_id}
    if not new:
        return tuple(layers)
    busy: dict[str, list[tuple[float, float]]] = {}
    for layer in layers:
        if layer.type == "caption" and layer.id not in new:
            busy.setdefault(layer.clip_id, []).append((layer.start, layer.end))
    done: list[LayerEdit] = []
    for layer in layers:
        if layer.id in new:
            taken = busy.setdefault(layer.clip_id, [])
            words = [w for w in layer.settings.words if not any(a < (w.start + w.end) / 2 < b for a, b in taken)]
            if not words:
                continue
            if len(words) < len(layer.settings.words):
                layer = caption_with(layer, words, words[0].start, words[-1].end)
            taken.append((layer.start, layer.end))
        done.append(layer)
    return tuple(done)


def _had(old: dict, edit_id: str, moment: float) -> bool:
    return edit_id in old and old[edit_id][1].start <= moment < old[edit_id][1].end


def _divide(caption: Caption, owner_of) -> list[Caption]:
    groups: list[tuple[str, list[Word]]] = []
    for word in caption.settings.words:
        found = owner_of((word.start + word.end) / 2)
        if found is None:
            continue  # that part of the file is not in the plan any more
        if groups and groups[-1][0] == found.id:
            groups[-1][1].append(word)
        else:
            groups.append((found.id, [word]))
    if len(groups) == 1 and len(groups[0][1]) == len(caption.settings.words):
        return [caption if groups[0][0] == caption.clip_id else caption.model_copy(update={"clip_id": groups[0][0]})]
    parts = []
    for number, (owner, words) in enumerate(groups):
        start = caption.start if number == 0 else words[0].start
        end = caption.end if number == len(groups) - 1 else groups[number + 1][1][0].start
        part = caption_with(caption, words, start, max(end, words[-1].end), clip_id=owner, id=caption.id if number == 0 else new_id(),
                            joined=caption.settings.joined if number == 0 else True)  # fmt: skip
        parts.append(part if number == 0 else part.model_copy(update={"settings": part.settings.model_copy(update={"after": parts[-1].id})}))
    return parts


def caption_with(caption: Caption, words: list[Word], start: float, end: float, joined: bool | None = None, **changes) -> Caption:
    """The same caption with other words, checked like a new one."""
    settings = caption.settings.model_copy(update={"words": tuple(words)} | ({} if joined is None else {"joined": joined}))
    changed = caption.model_copy(update={"settings": settings, "start": start, "end": end, **changes})
    return Caption.model_validate(changed.model_dump())
