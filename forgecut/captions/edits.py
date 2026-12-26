"""Changing subtitles by hand. Every function gives back a new plan.

A line on screen can be made of several captions, one for each clip it runs through.
"""

import re
from collections import defaultdict
from collections.abc import Callable, Iterable
from difflib import SequenceMatcher

from ..plan.layers import caption_with
from ..plan.schema import TINY, Caption, CaptionSettings, EditPlan, Format, MadeBy, Word, new_id
from ..plan.timing import Arrangement, Placed
from .lines import group, spread
from .look import look_of, style_of
from .shown import Shown, shown_captions

SHORTEST_LINE = 0.2  # seconds
NEW_LINE = 2.0
Fits = Callable[[list[str], CaptionSettings, int, int], bool]  # captions.layout.fits


def restyle(plan: EditPlan, changes: dict, shape: Format, fits: Fits, ids: set[str] | None = None, spare_locked: bool = False) -> EditPlan:
    """Another look for these captions, or for all of them. Lines that no longer fit are divided."""
    chosen = {l.id for l in plan.layers if l.type == "caption" and (ids is None or l.id in ids) and not (spare_locked and l.locked)}
    first = next((l for l in plan.layers if l.id in chosen), None)
    if first is None:
        return plan
    before, after = style_of(first.settings.style).most_words, style_of(changes.get("style", first.settings.style)).most_words
    layers = [_styled(l, changes) if l.id in chosen else l for l in plan.layers]
    if ids is None and before != after:  # a few big words at a time, or whole lines again
        look = look_of(CaptionSettings.model_validate(first.settings.model_dump() | changes))
        example = CaptionSettings.model_construct(**look, words=())
        loose = [l for l in layers if l.type == "caption" and l.clip_id and not l.locked]
        words = defaultdict(list)
        for caption in sorted(loose, key=lambda c: c.start):
            words[caption.clip_id] += caption.settings.words
        made = group([(edit, words[edit.id]) for edit in plan.video], look, lambda texts: fits(texts, example, shape.width, shape.height), after)
        gone = {l.id for l in loose}
        layers = [l for l in layers if l.id not in gone] + made
        chosen -= gone
    return refit(plan.changed(layers=tuple(layers)), chosen, shape, fits)


def _styled(caption: Caption, changes: dict) -> Caption:
    settings = CaptionSettings.model_validate(caption.settings.model_dump() | changes)
    return caption.model_copy(update={"settings": settings})


def by_hand(plan: EditPlan, before: EditPlan) -> EditPlan:
    """The captions that are not as they were are the user's own now, so Auto Edit and another genre leave them alone."""
    old = {l.id: l for l in before.layers}
    mine = {"made_by": MadeBy.MANUAL, "agent": None, "locked": True}
    return plan.changed(layers=tuple(l.model_copy(update=mine) if l.type == "caption" and l != old.get(l.id) else l for l in plan.layers))


def refit(plan: EditPlan, ids: set[str], shape: Format, fits: Fits) -> EditPlan:
    """Divides the lines that have too many words for their size, in parts of about the same length."""
    by_id = {l.id: l for l in plan.layers if l.type == "caption"}
    lines = [[(w.caption_id, w.number, w.text) for w in line.words] for line in shown_captions(Arrangement(plan), all_tracks=True) if ids & set(line.ids)]
    shown = {caption_id for line in lines for caption_id, _, _ in line}
    lines += [[(i, n, w.text) for n, w in enumerate(by_id[i].settings.words)] for i in ids if i not in shown and i in by_id]
    breaks: dict[str, set[int]] = defaultdict(set)
    for line in lines:
        settings = by_id[line[0][0]].settings
        most = style_of(settings.style).most_words
        for count in range(1, len(line) + 1):
            edges = [round(n * len(line) / count) for n in range(count + 1)]
            parts = [line[a:b] for a, b in zip(edges, edges[1:])]
            if all(len(part) <= most and fits([text for *_, text in part], settings, shape.width, shape.height) for part in parts):
                break
        for part in parts[1:]:
            breaks[part[0][0]].add(part[0][1])
    if not breaks:
        return plan
    return plan.changed(layers=tuple(part for l in plan.layers for part in (divide(l, breaks[l.id]) if l.id in breaks else [l])))


def divide(caption: Caption, at: set[int]) -> list[Caption]:
    """New lines start at these words."""
    words = caption.settings.words
    edges = [0, *sorted(n for n in at if 0 < n < len(words)), len(words)]
    parts = []
    for number, (a, b) in enumerate(zip(edges, edges[1:])):
        start = caption.start if number == 0 else words[a].start
        end = caption.end if b == len(words) else words[b].start
        joined = caption.settings.joined and 0 not in at if number == 0 else False
        parts.append(caption_with(caption, list(words[a:b]), start, max(end, words[b - 1].end), joined=joined, id=caption.id if number == 0 else new_id()))
    return parts


# The words and times of one line. `ids` are the captions it is made of: `Shown.ids`.


def find_line(plan: EditPlan, ids: Iterable[str]) -> Shown | None:
    ids = set(ids)
    return next((line for line in shown_captions(Arrangement(plan), all_tracks=True) if ids & set(line.ids)), None)


def _by_hand(caption: Caption) -> Caption:
    return caption.model_copy(update={"made_by": MadeBy.MANUAL, "agent": None, "locked": True})


def _swap(plan: EditPlan, ids: Iterable[str], new: list[Caption]) -> EditPlan:
    """The new captions take the place of the old ones."""
    ids, layers, placed = set(ids), [], False
    for layer in plan.layers:
        if layer.id not in ids:
            layers.append(layer)
        elif not placed:
            layers += new
            placed = True
    return plan.changed(layers=tuple(layers if placed else layers + new))


def set_text(plan: EditPlan, ids: Iterable[str], text: str) -> EditPlan:
    """Words that stay the same keep their time. New ones share the time of the words they replace."""
    ids = list(ids)
    chosen = [l for l in plan.layers if l.id in ids]
    chosen.sort(key=lambda l: ids.index(l.id))
    old = [(caption.id, word) for caption in chosen for word in caption.settings.words]
    new = text.split()
    if not new or not old or new == [word.text for _, word in old]:
        return plan
    homes = _homes([word.text for _, word in old], new)
    owners = {edit.id: edit for edit in plan.video}
    owner_of = {c.id: owners.get(c.clip_id) for c in chosen}
    words: dict[str, list[Word]] = defaultdict(list)
    for number, (caption_id, word) in enumerate(old):
        mine = [new[n] for n, home in enumerate(homes) if home == number]
        if len(mine) == 1:
            words[caption_id].append(word if mine[0] == word.text else word.model_copy(update={"text": mine[0], "sure": 1}))
        else:  # a word can stick out of its clip; only the part that plays is shared
            clip = owner_of[caption_id]
            words[caption_id] += spread(mine, max(word.start, clip.start), min(word.end, clip.end)) if clip else spread(mine, word.start, word.end)
    changed = {c.id: _by_hand(caption_with(c, words[c.id], c.start, c.end)) for c in chosen if words[c.id]}
    gone = {c.id for c in chosen if not words[c.id]}
    return plan.changed(layers=tuple(changed.get(l.id, l) for l in plan.layers if l.id not in gone))


def _homes(old: list[str], new: list[str]) -> list[int]:
    """For every new word, the number of the old word whose time it gets. Always going up."""
    homes = [0] * len(new)
    for kind, a, b, c, d in SequenceMatcher(None, [t.lower() for t in old], [t.lower() for t in new], autojunk=False).get_opcodes():
        if kind == "insert":  # it shares the time of the word before it
            a, b = max(0, a - 1), max(1, a)
        for n in range(c, d):
            homes[n] = a + (n - c) * (b - a) // (d - c)
    return homes


def set_times(plan: EditPlan, ids: Iterable[str], start: float, end: float) -> EditPlan:
    """In seconds of the finished video. A line that only moves takes its words along. One that gets
    longer or shorter keeps its words where they are spoken, as long as they fit."""
    line = find_line(plan, ids)
    order = Arrangement(plan)
    if line is None:
        return plan
    before, after = _neighbours(plan, line)
    if abs((end - start) - (line.end - line.start)) < TINY:  # moved: keep the length
        start = min(max(start, before), after - (line.end - line.start))
        start, end = max(start, before), min(max(start, before) + line.end - line.start, after)
    start, end = max(start, before), min(end, after)
    if end - start < SHORTEST_LINE or (abs(start - line.start) < TINY and abs(end - line.end) < TINY):
        return plan
    shift = start - line.start if abs((end - start) - (line.end - line.start)) < TINY else 0
    words = [(w.text, w.start + shift, w.end + shift, w.strong) for w in line.words]
    cut = [(t, min(max(a, start), end), min(max(b, start), end), s) for t, a, b, s in words]
    if any(b - a < min(0.05, w[2] - w[1]) for (_, a, b, _), w in zip(cut, words)):  # some would disappear: squeeze all of them
        scale = (end - start) / (line.end - line.start)
        cut = [(w.text, start + (w.start - line.start) * scale, start + (w.end - line.start) * scale, w.strong) for w in line.words]
    return _swap(plan, line.ids, [_by_hand(c) for c in _in_clips(order, cut, start, end, line)])


SHORTEST_WORD = 0.04


def set_word(plan: EditPlan, ids: Iterable[str], number: int, start: float, end: float) -> EditPlan:
    """When one word of a line is spoken, in seconds of the finished video. It stays between its neighbours."""
    line = find_line(plan, ids)
    if line is None or not 0 <= number < len(line.words):
        return plan
    word = line.words[number]
    caption = next(l for l in plan.layers if l.id == word.caption_id)
    clip = Arrangement(plan).clip(caption.clip_id)
    if clip:
        start, end = clip.to_source(start), clip.to_source(end)
    words = list(caption.settings.words)
    low = words[word.number - 1].end if word.number else caption.start
    high = words[word.number + 1].start if word.number + 1 < len(words) else caption.end
    if high - low < SHORTEST_WORD:
        return plan
    start = min(max(start, low), high - SHORTEST_WORD)
    end = max(min(end, high), start + SHORTEST_WORD)
    words[word.number] = words[word.number].model_copy(update={"start": start, "end": end})
    return _swap(plan, [caption.id], [_by_hand(caption_with(caption, words, caption.start, caption.end))])


def set_strong(plan: EditPlan, ids: Iterable[str], number: int, strong: bool) -> EditPlan:
    """Whether a word of a line is an important one."""
    line = find_line(plan, ids)
    if line is None or not 0 <= number < len(line.words):
        return plan
    word = line.words[number]
    caption = next(l for l in plan.layers if l.id == word.caption_id)
    words = list(caption.settings.words)
    words[word.number] = words[word.number].model_copy(update={"strong": strong})
    return _swap(plan, [caption.id], [_by_hand(caption_with(caption, words, caption.start, caption.end))])


def _neighbours(plan: EditPlan, line: Shown) -> tuple[float, float]:
    order = Arrangement(plan)
    others = [l for l in shown_captions(order, all_tracks=True) if not set(l.ids) & set(line.ids)]
    return max((l.end for l in others if l.start <= line.start), default=0.0), min((l.start for l in others if l.start > line.start), default=order.length)


def _in_clips(order: Arrangement, words: list[tuple[str, float, float, bool]], start: float, end: float, like: Shown) -> list[Caption]:
    """Captions for words at these times of the finished video, one for every clip they are in."""
    groups: list[tuple[Placed, list[tuple[str, float, float, bool]]]] = []
    for word in words:
        clip = order.clip_at(min((word[1] + word[2]) / 2, order.length - 1e-6))
        if groups and groups[-1][0].id == clip.id:
            groups[-1][1].append(word)
        else:
            groups.append((clip, [word]))
    captions, ids = [], list(like.ids)
    for number, (clip, inside) in enumerate(groups):
        a = start if number == 0 else max(clip.at, start)
        b = end if number == len(groups) - 1 else min(clip.until, end)
        a, b = min(max(a, clip.at), clip.until), max(clip.at, min(b, clip.until))
        spoken, at = [], clip.to_source(a)
        for text, first, last, strong in inside:
            first = max(at, clip.to_source(min(max(first, a), b)))
            at = max(first, clip.to_source(min(max(last, a), b)))
            spoken.append(Word(text=text, start=first, end=at, strong=strong))
        settings = like.settings.model_copy(update={"words": tuple(spoken), "joined": like.settings.joined if number == 0 else True})
        captions.append(Caption(id=ids.pop(0) if ids else new_id(), clip_id=clip.id, start=clip.to_source(a), end=max(at, clip.to_source(b)), settings=settings))
    return captions


def split_line(plan: EditPlan, ids: Iterable[str], word: int) -> EditPlan:
    """A new line starts at this word of the line."""
    line = find_line(plan, ids)
    if line is None or not 0 < word < len(line.words):
        return plan
    first = line.words[word]
    caption = next(l for l in plan.layers if l.id == first.caption_id)
    return _swap(plan, [caption.id], [_by_hand(part) for part in divide(caption, {first.number})])


def merge_lines(plan: EditPlan, ids: Iterable[str], shape: Format, fits: Fits) -> EditPlan | None:
    """This line and the next one become one. None when they are too long for that, or too far apart."""
    order = Arrangement(plan)
    lines = shown_captions(order, all_tracks=True)
    ids = set(ids)
    number = next((n for n, line in enumerate(lines) if ids & set(line.ids)), len(lines))
    if number + 1 >= len(lines):
        return None
    a, b = lines[number], lines[number + 1]
    if not fits([w.text for w in (*a.words, *b.words)], a.settings, shape.width, shape.height):
        return None
    by_id = {l.id: l for l in plan.layers}
    last, first = by_id[a.ids[-1]], by_id[b.ids[0]]
    look = look_of(a.settings)
    if last.clip_id == first.clip_id:
        settings = CaptionSettings(**look, words=(*last.settings.words, *first.settings.words), joined=last.settings.joined)
        merged = last.model_copy(update={"settings": settings, "end": max(last.end, first.end)})
        rest = [_styled(by_id[i], look) for i in b.ids[1:]]
        return _swap(plan.changed(layers=tuple(l for l in plan.layers if l.id not in b.ids)), [last.id], [_by_hand(merged), *map(_by_hand, rest)])
    one, two = order.clip(last.clip_id), order.clip(first.clip_id)
    if one.edit.media_id != two.edit.media_id or first.start < last.end - 0.05 or abs(two.at - one.until) > 0.01:
        return None  # another file, or an earlier part of this one
    stretched = {
        last.id: last.model_copy(update={"end": max(last.end, one.edit.end)}),
        first.id: _joined(first.model_copy(update={"start": min(first.start, max(two.edit.start, 0))}), True),
    }
    merged = plan.changed(layers=tuple(_by_hand(_styled(stretched.get(l.id, l), look)) if l.id in (*a.ids, *b.ids) else l for l in plan.layers))
    return merged if set(a.ids) <= set(find_line(merged, b.ids).ids) else None


def _joined(caption: Caption, joined: bool) -> Caption:
    return caption.model_copy(update={"settings": caption.settings.model_copy(update={"joined": joined, "after": ""})})


def add_line(plan: EditPlan, at: float, text: str, look: dict) -> tuple[EditPlan, str] | None:
    """A new line at this moment, or right after the line that is there. None when there is no room."""
    order = Arrangement(plan)
    lines = shown_captions(order, all_tracks=True)
    for line in lines:
        if line.start - 0.05 <= at < line.end:
            at = line.end
    until = min([l.start for l in lines if l.start >= at - TINY] + [order.length, at + NEW_LINE])
    if until - at < 0.3 or not order.clips:
        return None
    settings = CaptionSettings.model_construct(**look, words=(), joined=False)
    words = [(w.text, w.start, w.end, False) for w in spread(text.split(), at, until)]
    made = [_by_hand(c) for c in _in_clips(order, words, at, until, Shown(at, until, (), settings))]
    return plan.changed(layers=(*plan.layers, *made)), made[0].id


def delete_lines(plan: EditPlan, ids: Iterable[str]) -> EditPlan:
    ids = set(ids)
    return plan.changed(layers=tuple(l for l in plan.layers if l.id not in ids))


def replace_text(plan: EditPlan, find: str, new: str, exact: bool = False) -> tuple[EditPlan, int]:
    """Everywhere, also in removed parts, so they are right when they come back. Also gives how many were found."""
    find = " ".join(find.split())
    if not find:
        return plan, 0
    # A whole word: "cat" is not found in "category".
    pattern = re.compile((r"(?<!\w)" if find[0].isalnum() else "") + re.escape(find) + (r"(?!\w)" if find[-1].isalnum() else ""), 0 if exact else re.IGNORECASE)
    lines = [line.ids for line in shown_captions(Arrangement(plan), all_tracks=True)]
    seen = {i for ids in lines for i in ids}
    lines += [(l.id,) for l in plan.layers if l.type == "caption" and l.id not in seen]
    by_id = {l.id: l for l in plan.layers}
    total = 0
    for ids in lines:
        text = " ".join(word.text for i in ids for word in by_id[i].settings.words)
        better, count = pattern.subn(lambda _: new, text)
        if count:
            total += count
            plan = set_text(plan, ids, better) if better.split() else delete_lines(plan, ids)
    return plan, total
