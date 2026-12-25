"""The spoken words in the order of the edit, also the ones that were removed. Cutting the text cuts the video."""

from bisect import bisect_left
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from ..plan.schema import EditPlan
from ..plan.timing import plays

ROOM = 0.05  # seconds of quiet that stay around a word
PAUSE = 0.5  # seconds; a longer silence next to words that come back stays out


@dataclass(frozen=True)
class Spoken:
    text: str
    edit_id: str  # the clip or cut it is in
    start: float  # in the source
    end: float
    on: bool  # whether it plays


def spoken_words(plan: EditPlan, words: Callable[[str], list], fix: Callable[[str], str] = lambda text: text) -> list[Spoken]:
    """`words` gives the words of a media file, with `text`, `start` and `end`."""
    found, by_media = [], {}
    for edit in plan.video:
        if edit.media_id not in by_media:
            said = words(edit.media_id)
            by_media[edit.media_id] = said, [(w.start + w.end) / 2 for w in said]
        said, middles = by_media[edit.media_id]
        on = plays(edit)
        for word in said[bisect_left(middles, edit.start) : bisect_left(middles, edit.end)]:
            found.append(Spoken(fix(word.text.strip()), edit.id, word.start, word.end, on))
    return found


def parts_to_remove(plan: EditPlan, all_words: list[Spoken], chosen: Iterable[int]) -> list[tuple[str, float, float]]:
    """For `edits.remove_parts`. The pause before the words stays and the one after them goes, so what is left sounds natural."""
    edges = {edit.id: (edit.start, edit.end) for edit in plan.video}
    parts = []
    for first, last in _runs(all_words, chosen, True):
        a, b = all_words[first], all_words[last]
        before = all_words[first - 1] if first and all_words[first - 1].edit_id == a.edit_id else None
        after = all_words[last + 1] if last + 1 < len(all_words) and all_words[last + 1].edit_id == a.edit_id else None
        low, high = edges[a.edit_id]
        start = max(before.end, a.start - ROOM) if before else low
        end = max(b.end, after.start - ROOM) if after else high
        parts.append((a.edit_id, max(low, min(start, a.start)), min(high, end)))
    return parts


def parts_to_bring_back(plan: EditPlan, all_words: list[Spoken], chosen: Iterable[int]) -> list[tuple[str, float, float]]:
    """For `edits.bring_back`."""
    edges = {edit.id: (edit.start, edit.end) for edit in plan.video}
    parts = []
    for first, last in _runs(all_words, chosen, False):
        a, b = all_words[first], all_words[last]
        before = all_words[first - 1] if first and all_words[first - 1].edit_id == a.edit_id else None
        after = all_words[last + 1] if last + 1 < len(all_words) and all_words[last + 1].edit_id == a.edit_id else None
        low, high = edges[a.edit_id]
        start = max(before.end, a.start - ROOM) if before else low if a.start - low < PAUSE else a.start - ROOM
        end = max(b.end, after.start - ROOM) if after else high if high - b.end < PAUSE else b.end + ROOM
        parts.append((a.edit_id, max(low, min(start, a.start)), min(high, end)))
    return parts


def _runs(all_words: list[Spoken], chosen: Iterable[int], on: bool) -> list[tuple[int, int]]:
    """Words that follow each other in the same clip or cut, as the first and the last number."""
    runs: list[list[int]] = []
    for number in sorted(set(chosen)):
        word = all_words[number]
        if word.on != on:
            continue
        if runs and runs[-1][1] == number - 1 and all_words[number - 1].edit_id == word.edit_id:
            runs[-1][1] = number
        else:
            runs.append([number, number])
    return [(a, b) for a, b in runs]
