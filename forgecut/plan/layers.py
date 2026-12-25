"""Keeping subtitles with the part of the video they belong to.

Every word of a caption belongs to the Clip or Cut that holds its moment of the source.
After the video track changed, `settle` gives each word to its new owner. A caption
that ends up in two of them is divided, and the later part is marked `joined`.
"""

from .schema import Caption, Clip, Cut, LayerEdit, Word, new_id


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

        if layer.type != "caption":
            if found := owner_of((layer.start + layer.end) / 2):
                done.append(layer if found.id == layer.clip_id else layer.model_copy(update={"clip_id": found.id}))
            continue
        done += _divide(layer, owner_of)
    return _once({layer.id: layer.clip_id for layer in layers}, done)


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
