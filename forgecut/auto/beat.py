"""Cuts on the beat: moves the end of a clip a little, so the next one starts with the music.

It only uses what was removed anyway, and never cuts into a word.
"""

from bisect import bisect_left
from collections.abc import Sequence

from ..analysis.result import Analysis
from ..plan.schema import Clip, Cut, MadeBy
from ..plan.timing import Placed, plays
from .cutter import WORD_ROOM, has_speech
from .effects import Song

NEAR, FAR = 0.25, 0.6  # seconds that a cut may move: with speech, and without
SHORTEST = 0.4
QUIET = ("silence", "pause")


def beats_in(song: Song, length: float) -> list[float]:
    """When the beats sound in the finished video. The same places as `add_music` gives the song."""
    beats, at = [], 0.0
    begin = min(song.begin, max(0.0, song.duration - 1))
    while at < length and song.duration - begin > 0.5 and song.beats:
        beats += [at + b - begin for b in song.beats if b >= begin]
        at += song.duration - begin - 0.5
    return sorted(b for b in beats if b < length + 1)


def on_the_beat(video: tuple[Clip | Cut, ...], beats: Sequence[float], found: dict[str, Analysis]) -> tuple[Clip | Cut, ...]:
    edits, at = list(video), 0.0
    playing = [n for n, e in enumerate(edits) if plays(e)]
    for number, following in zip(playing, playing[1:]):
        edit, until = edits[number], Placed(edits[number], at).until
        known = found.get(edit.media_id) or Analysis()
        gap = edits[number + 1]
        if following == number + 2 and _movable(edit) and _is_free(gap, edit):
            talks = has_speech(known)
            reach = NEAR if talks else FAR
            first = bisect_left(beats, until - reach)
            near = [b for b in beats[first : first + 40] if abs(b - until) <= reach]
            for beat in sorted(near, key=lambda b: abs(b - until)):
                end = edit.end + Placed(edit, at).to_source(beat) - Placed(edit, at).to_source(until)
                if _may_end(edit, gap, end, known, talks):
                    edits[number] = edit.model_copy(update={"end": end})
                    edits[number + 1] = _retold(gap.model_copy(update={"start": end}))
                    until = beat
                    break
        at = until
    return tuple(edits)


def _movable(edit: Clip | Cut) -> bool:
    return edit.type == "clip" and not edit.locked


def _is_free(gap: Clip | Cut, edit: Clip) -> bool:
    return gap.type == "cut" and gap.enabled and not gap.locked and gap.made_by == MadeBy.AUTO and gap.media_id == edit.media_id and abs(gap.start - edit.end) < 0.001


def _may_end(edit: Clip, gap: Cut, end: float, known: Analysis, talks: bool) -> bool:
    if end > gap.end - 0.05 or end < edit.start + SHORTEST:
        return False
    if not talks:
        return True
    words = known.transcript.words
    if end < edit.end:
        return not any(w.end + WORD_ROOM > end and w.start < edit.end for w in words)
    return gap.settings.kind in QUIET and not any(w.end > edit.end and w.start - WORD_ROOM < end for w in words)


def _retold(gap: Cut) -> Cut:
    words = {"silence": "of silence", "pause": "without speech"}.get(gap.settings.kind)
    return gap.model_copy(update={"reason": f"Removed {gap.end - gap.start:.1f} s {words}"}) if words and gap.reason.startswith("Removed") else gap
