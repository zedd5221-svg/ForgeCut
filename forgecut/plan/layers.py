"""Keeping subtitles, zooms, graphics, overlays and sound effects with the part of the video they belong to.

Every word of a caption belongs to the Clip or Cut that holds its moment of the source.
After the video track changed, `settle` gives each word to its new owner. A caption
that ends up in two of them is divided, and the later part is marked `joined`. The framing of
a vertical video and the colors of a clip are divided too, so every part keeps its own. A
transition stays at the edge of its clip. Other layers stay whole.
"""

from bisect import bisect_right

from .schema import OWN_LENGTH, TINY, Caption, Clip, Color, Cut, FramePoint, LayerEdit, Reframe, Transition, Word, new_id
from .timing import plays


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
        if layer.type == "color" and mine and layer.start <= owner.start + TINY and layer.end >= owner.end - TINY:  # it is for all of the clip
            if mine.start < layer.start - TINY or mine.end > layer.end + TINY:
                layer = layer.model_copy(update={"start": min(layer.start, mine.start), "end": max(layer.end, mine.end)})
        if layer.type == "transition":
            done += _at_the_edge(layer, owner, mine, old, after)
            continue
        if mine and mine.start <= owner.start and mine.end >= owner.end:
            done.append(layer)  # nothing was taken from it
            continue

        def owner_of(moment: float) -> Clip | Cut | None:
            if mine and mine.start <= moment < mine.end:
                return mine
            holding = [(n, edit) for n, edit in enumerate(after) if edit.media_id == owner.media_id and edit.start <= moment < edit.end]
            # The same part can be in the video twice. It goes to the one that didn't have this moment before.
            return min(holding, key=lambda p: (_had(old, p[1].id, moment), abs(p[0] - place)))[1] if holding else mine

        if layer.type in ("reframe", "color"):
            done += _divide_whole(layer, owner.media_id, after, owner_of)
            continue
        if layer.type != "caption":
            if found := owner_of(anchor(layer)):
                done.append(layer if found.id == layer.clip_id else layer.model_copy(update={"clip_id": found.id}))
            continue
        done += _divide(layer, owner_of)
    homes = {layer.id: layer.clip_id for layer in layers}
    return _once(homes, _one_copy(homes, _one_edge(homes, _one_color(homes, _one_frame(homes, done)))))


def anchor(layer: LayerEdit) -> float:
    """The moment of the source that says which clip a layer belongs to."""
    if layer.type == "transition":
        return layer.start + 0.001 if layer.settings.at == "start" else layer.start - 0.001
    return layer.start if layer.type in OWN_LENGTH else (layer.start + layer.end) / 2


def at_edge(layer: Transition, clip: Clip | Cut) -> Transition:
    """At the start or the end of this clip, as long as it was."""
    start = clip.start if layer.settings.at == "start" else clip.end
    if layer.clip_id == clip.id and layer.start == start:
        return layer
    return layer.model_copy(update={"clip_id": clip.id, "start": start, "end": start + layer.end - layer.start})


def _at_the_edge(layer: Transition, owner: Clip | Cut, mine: Clip | Cut | None, old: dict, after: tuple[Clip | Cut, ...]) -> list[Transition]:
    """It goes with the first (or last) part that is left of its clip."""
    parts = [e for e in after if plays(e) and e.media_id == owner.media_id and e.start < owner.end - TINY and e.end > owner.start + TINY and (e.id == owner.id or e.id not in old)]
    if parts and plays(owner):
        return [at_edge(layer, parts[0 if layer.settings.at == "start" else -1])]
    if mine:
        return [at_edge(layer, mine)]
    edge = owner.start if layer.settings.at == "start" else owner.end
    near = [e for e in after if e.media_id == owner.media_id and abs((e.start if layer.settings.at == "start" else e.end) - edge) < 0.05]
    return [at_edge(layer, near[0])] if near else []  # its place is in the middle of a clip now


def _one_edge(homes: dict[str, str | None], layers: list[LayerEdit]) -> list[LayerEdit]:
    """A clip starts (and ends) with one transition: the one it had."""
    best: dict[tuple[str, str], LayerEdit] = {}
    for layer in layers:
        if layer.type == "transition" and layer.clip_id:
            key = layer.clip_id, layer.settings.at
            if key not in best or homes.get(best[key].id) != layer.clip_id == homes.get(layer.id):
                best[key] = layer
    return [l for l in layers if l.type != "transition" or not l.clip_id or best[l.clip_id, l.settings.at] is l]


def _one_color(homes: dict[str, str | None], layers: list[LayerEdit]) -> list[LayerEdit]:
    """Parts that came back bring their colors. The same ones become one again, and where a clip has its own colors those stay."""
    mine: dict[str, list[Color]] = {}
    for layer in layers:
        if layer.type == "color" and layer.clip_id:
            mine.setdefault(layer.clip_id, []).append(layer)
    if not any(homes.get(l.id) != owner for owner, parts in mine.items() if len(parts) > 1 for l in parts):
        return layers
    changed: dict[str, Color | None] = {}
    for owner, parts in mine.items():
        home = [l for l in parts if homes.get(l.id) == owner]
        for guest in (l for l in parts if homes.get(l.id) != owner):
            start, end = guest.start, guest.end
            for other in home:
                if other.start <= start + TINY:
                    start = max(start, min(end, other.end))
                elif other.end >= end - TINY:
                    end = min(end, max(start, other.start))
            if end - start < TINY:
                changed[guest.id] = None
                continue
            beside = next((n for n, o in enumerate(home) if (o.settings, o.enabled) == (guest.settings, guest.enabled) and (abs(o.end - start) < TINY or abs(o.start - end) < TINY)), None)
            if beside is None:
                home.append(guest.model_copy(update={"start": start, "end": end}))
                changed[guest.id] = home[-1]
            else:
                changed[guest.id] = None
                home[beside] = home[beside].model_copy(update={"start": min(home[beside].start, start), "end": max(home[beside].end, end)})
                changed[home[beside].id] = home[beside]
    return [new for l in layers if (new := changed.get(l.id, l)) is not None]


def _divide_whole(frame: Reframe | Color, media_id: str, after: tuple[Clip | Cut, ...], owner_of) -> list[Reframe | Color]:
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
        settings = frame.settings.model_copy(update={"path": path_between(frame.settings.path, start, end)}) if frame.type == "reframe" else frame.settings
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


def _one_copy(homes: dict[str, str | None], layers: list[LayerEdit]) -> list[LayerEdit]:
    """A part that was in the video twice can come together again, with the same zoom or sound in both. The one that was there stays."""
    same: dict[tuple, list[LayerEdit]] = {}
    for layer in layers:
        if layer.type in ("zoom", "sound", "graphic", "overlay", "effect", "null", "camera") and layer.clip_id:
            same.setdefault((layer.type, layer.clip_id, layer.start, layer.end), []).append(layer)
    gone = set()
    for (_, owner, *_), copies in same.items():
        came_from = [homes.get(l.id) for l in copies]
        if len(set(came_from)) > 1:  # two layers at the same time that were always together are no copies
            stays = owner if owner in came_from else came_from[0]
            gone |= {l.id for l, home in zip(copies, came_from) if home != stays}
    return [l for l in layers if l.id not in gone] if gone else layers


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
