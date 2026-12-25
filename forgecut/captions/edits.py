"""Changing subtitles by hand. Every function gives back a new plan.

A line on screen can be made of several captions, one for each clip it runs through.
"""

from collections import defaultdict
from collections.abc import Callable, Iterable

from ..plan.layers import caption_with
from ..plan.schema import Caption, CaptionSettings, EditPlan, Format, new_id
from ..plan.timing import Arrangement
from .lines import group
from .look import look_of, style_of
from .shown import shown_captions

Fits = Callable[[list[str], CaptionSettings, int, int], bool]  # captions.layout.fits


def with_layers(plan: EditPlan, layers: Iterable) -> EditPlan:
    return EditPlan(format=plan.format, video=plan.video, layers=tuple(layers))


def restyle(plan: EditPlan, changes: dict, shape: Format, fits: Fits, ids: set[str] | None = None) -> EditPlan:
    """Another look for these captions, or for all of them. Lines that no longer fit are divided."""
    chosen = {l.id for l in plan.layers if l.type == "caption" and (ids is None or l.id in ids)}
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
    return refit(with_layers(plan, layers), chosen, shape, fits)


def _styled(caption: Caption, changes: dict) -> Caption:
    settings = CaptionSettings.model_validate(caption.settings.model_dump() | changes)
    return caption.model_copy(update={"settings": settings})


def refit(plan: EditPlan, ids: set[str], shape: Format, fits: Fits) -> EditPlan:
    """Divides the lines that have too many words for their size, in parts of about the same length."""
    by_id = {l.id: l for l in plan.layers if l.type == "caption"}
    lines = [[(w.caption_id, w.number, w.text) for w in line.words] for line in shown_captions(Arrangement(plan)) if ids & set(line.ids)]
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
    return with_layers(plan, (part for l in plan.layers for part in (divide(l, breaks[l.id]) if l.id in breaks else [l])))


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
