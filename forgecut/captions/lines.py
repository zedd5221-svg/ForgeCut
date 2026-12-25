"""Dividing words over subtitle lines.

The lines are made from the words that play, in the order they play. The removed words
get lines too, which stay hidden until that part is restored.
"""

from collections.abc import Callable

from ..plan.schema import Agent, Caption, CaptionSettings, Clip, Cut, MadeBy, Word
from ..plan.timing import plays

PAUSE = 0.7  # a new line after a pause this long
BIG_JUMP = 3.0  # seconds of removed video; the next words are about something else
LINGER = 0.5  # how long a line stays when nothing follows
END = (".", "?", "!", "…")
Fits = Callable[[list[str]], bool]


def group(owners: list[tuple[Clip | Cut, list[Word]]], look: dict, fits: Fits, most_words: int) -> list[Caption]:
    """`owners` is the whole video track, each with the words spoken in it."""
    lines = _lines([(edit, word) for edit, words in owners if plays(edit) for word in words], fits, most_words)
    captions = [caption for line in lines for caption in _captions(line, look)]
    line_of = {id(word): number for number, line in enumerate(lines) for _, word in line}
    before = None
    for number, (edit, words) in enumerate(owners):
        if plays(edit):
            before = words[-1] if words else before
            continue
        after = next((words[0] for other, words in owners[number + 1 :] if plays(other) and words), None)
        inside = before is not None and after is not None and line_of[id(before)] == line_of[id(after)]
        for first, line in enumerate(_lines([(edit, word) for word in words], fits, most_words)):
            captions += _captions(line, look, joined=inside and first == 0)
    return _without_overlap(captions)


def _without_overlap(captions: list[Caption]) -> list[Caption]:
    """A line stays a moment after its last word, but not into the next line."""
    done = list(captions)
    order = sorted(range(len(done)), key=lambda n: (done[n].clip_id, done[n].start))
    for a, b in zip(order, order[1:]):
        if done[a].clip_id == done[b].clip_id and done[a].end > done[b].start:
            done[a] = done[a].model_copy(update={"end": done[b].start})
    return done


def spread(texts: list[str], start: float, end: float) -> list[Word]:
    """Divides the time over the words, long words get more."""
    total, words, at = sum(len(t) + 1 for t in texts), [], start
    for text in texts:
        until = min(end, at + (end - start) * (len(text) + 1) / total)
        words.append(Word(text=text, start=at, end=until))
        at = until
    return words


def _lines(words: list[tuple[Clip | Cut, Word]], fits: Fits, most_words: int) -> list[list[tuple[Clip | Cut, Word]]]:
    lines, now = [], []
    for edit, word in words:
        if now and _new_line(now[-1], (edit, word)):
            lines.append(now)
            now = []
        if now and (len(now) >= most_words or not fits([w.text for _, w in now] + [word.text])):
            keep = _best_break(now) if most_words > 3 else len(now)
            lines.append(now[:keep])
            now = now[keep:]
        now.append((edit, word))
    return [*lines, now] if now else lines


def _new_line(last: tuple[Clip | Cut, Word], this: tuple[Clip | Cut, Word]) -> bool:
    (a, before), (b, word) = last, this
    if a.media_id != b.media_id or word.start < before.end - 0.05 or word.start - before.end > BIG_JUMP:
        return True
    pause = word.start - before.end if a.id == b.id else (a.end - before.end) + (word.start - b.start)
    return pause >= PAUSE or before.text.rstrip("\"'”’)").endswith(END)


def _best_break(line: list) -> int:
    """After a comma in the second half, or else where it is full."""
    for number in range(len(line) - 1, len(line) // 2 - 1, -1):
        if number and line[number - 1][1].text.endswith((",", ";", ":")):
            return number
    return len(line)


def _captions(line: list[tuple[Clip | Cut, Word]], look: dict, joined: bool = False) -> list[Caption]:
    """One for every clip the line runs through."""
    groups: list[tuple[Clip | Cut, list[Word]]] = []
    for edit, word in line:
        if groups and groups[-1][0].id == edit.id:
            groups[-1][1].append(word)
        else:
            groups.append((edit, [word]))
    captions = []
    for number, (edit, words) in enumerate(groups):
        start = max(edit.start, words[0].start) if number == 0 else min(words[0].start, max(edit.start, words[0].start - 0.3))
        linger = LINGER if number == len(groups) - 1 else 3
        end = max(words[-1].end, min(edit.end, words[-1].end + linger))
        captions.append(
            Caption(clip_id=edit.id, start=min(start, words[0].start), end=end, made_by=MadeBy.AUTO, agent=Agent.SUBTITLE,
                    settings=CaptionSettings(**look, words=tuple(words), joined=joined or number > 0))  # fmt: skip
        )
    return captions
