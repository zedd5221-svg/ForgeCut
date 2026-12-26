"""Auto Graphics: when paper moves into the picture, and what is written on it.

The texts are words of the speaker. A title is the most important word (or two) of what is said then, and
something that is counted up becomes a list. Nothing is invented.
"""

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from ..analysis.result import FACE_STEP, Analysis
from ..genres.genre import Graphics
from ..graphics.layout import TITLE
from ..plan.effects import graphic_at, zoom_at
from ..plan.schema import Agent, EditPlan, Format, GraphicText, MadeBy
from ..plan.timing import Arrangement, span
from ..project.model import MediaItem
from ..render.picture import layers_by_clip, shot_of
from .best import STRONG
from .cutter import has_speech
from .effects import COMMON, focus
from .speech import END, plain
from .subtitles import tidy_words

AUTO = {"made_by": MadeBy.AUTO, "locked": False}
PULL = 0.7  # seconds of the first zoom, back from the face
SHORTEST = 2.2  # seconds of a graphic
LONGEST_LIST = 9.0
ENDING = 4.5
LINKS = {"and", "or", "plus", "at", "o", "tsaka", "saka", "pati", "then"}
COUNTED = (
    {"first", "firstly", "one", "1", "una"}, {"second", "secondly", "two", "2", "pangalawa", "ikalawa"}, {"third", "thirdly", "three", "3", "pangatlo", "ikatlo"},
    {"fourth", "four", "4", "pang-apat", "ikaapat"}, {"fifth", "five", "5", "panglima", "ikalima"},
)  # fmt: skip
FINALLY = {"finally", "lastly", "last", "panghuli"}
ORDER = {name for names in COUNTED for name in names} | FINALLY | {"number", "step", "next", "thing", "things", "today", "right", "now", "lot", "kind",
         "hello", "hi", "hey", "everyone", "everybody", "guys", "friends", "welcome", "follow", "subscribe", "thank", "thanks", "watching", "bye", "please", "kumusta", "hoy", "salamat"}  # fmt: skip  # no titles
NAMED = {"thing", "one", "tip", "reason", "step", "rule", "way", "mistake", "secret", "trick", "part"}  # "the first thing is ..."
HAIR = 0.4  # of the height of a face, above it


@dataclass(frozen=True)
class Said:
    """A word in the finished video."""

    text: str
    start: float
    end: float
    slow: bool

    @property
    def bare(self) -> str:
        return re.sub(r"^\W+|\W+$", "", self.text)

    @property
    def small(self) -> bool:
        return not (word := plain(self.text)) or word in COMMON or len(word) < 2 and not word.isdigit()


Sentence = tuple[Said, ...]


@dataclass(frozen=True)
class Listed:
    start: float
    end: float
    texts: tuple[GraphicText, ...]


def sentences_of(order: Arrangement, found: dict[str, Analysis], dictionary: dict[str, str] | None = None) -> list[Sentence]:
    """What is said, in the order it is heard."""
    done: list[list[Said]] = []
    words = {m: tidy_words(found[m], dictionary or {}) for m in {c.edit.media_id for c in order.clips} if m in found and has_speech(found[m])}
    for clip in order.clips:
        for word in words.get(clip.edit.media_id, ()):
            if not clip.edit.start <= (word.start + word.end) / 2 < clip.edit.end:
                continue
            start, end = clip.to_out(max(word.start, clip.edit.start)), clip.to_out(min(word.end, clip.edit.end))
            said = Said(word.text, start, end, end - start > 0.09 * len(word.text) + 0.2)
            if not done or done[-1][-1].text.rstrip("\"'”’)").endswith(END) or start - done[-1][-1].end > 0.9:
                done.append([])
            done[-1].append(said)
    return [tuple(s) for s in done]


# What to write


def title_for(words: Sequence[Said], counts: Counter, used: set[str], first: bool = True) -> tuple[str, Said] | None:
    """The word or two that matter the most, and the word where it starts. `first`: these words start a sentence."""
    best, score = None, 0.0
    for n, word in enumerate(words):
        if word.small or plain(word.text) in used | ORDER:
            continue
        one = weight(word, counts, n == 0 and first)
        if one > score:
            best, score = (word.bare, word), one
        after = words[n + 1] if n + 1 < len(words) else None
        if after and not after.small and plain(after.text) not in used | ORDER and is_name(word, n == 0 and first) <= is_name(after, False) and not word.text.rstrip().endswith((",", ";", ":", *END)) and len(word.bare) + len(after.bare) <= 20:
            two = weight(after, counts, False)
            both = max(one, two) + 0.35 * min(one, two)
            if both > score:
                best, score = (f"{word.bare} {after.bare}", word), both
    return best


def is_name(word: Said, starts: bool) -> bool:
    return word.bare[:1].isupper() and not starts


def weight(word: Said, counts: Counter, starts: bool) -> float:
    text = plain(word.text)
    return (
        0.3 + 0.8 * is_name(word, starts) + 0.7 * any(c.isdigit() for c in text) + 0.6 * (text in STRONG) + 0.3 * word.slow + 0.2 * (len(text) >= 5)
        + 0.15 * (len(text) >= 8) + 0.15 * min(2, counts[text] - 1) - 0.4 * (len(text) > 16) - 0.15 * text.endswith(("ing", "ly"))
    )  # fmt: skip


def find_lists(sentences: Sequence[Sentence]) -> list[Listed]:
    """ "a rough cut, subtitles and music", or "first ..., second ..."."""
    done = [found for s in sentences if (found := _with_commas(s))] + _counted(sentences)
    done.sort(key=lambda l: l.start)
    return [l for n, l in enumerate(done) if l.end - l.start <= LONGEST_LIST and not any(l.start < other.end for other in done[:n])]


def _with_commas(sentence: Sentence) -> Listed | None:
    parts: list[list[Said]] = [[]]
    for number, word in enumerate(sentence):
        linked = plain(word.text) in LINKS and len(parts) > 1 and parts[-1]  # "one, two and three"
        if linked and len(parts[-1]) <= 4:
            parts.append([])
        parts[-1].append(word)
        if word.text.rstrip().endswith(",") and number + 1 < len(sentence):
            parts.append([])
    for first in range(len(parts) - 2):
        last = next((n for n in range(first + 1, len(parts)) if plain(parts[n][0].text) in LINKS), None)
        if last is None or last - first < 2 or any(len(p) > 4 for p in parts[first + 1 : last]):
            continue
        middle = [_last_words(p, 3) for p in parts[first + 1 : last]]
        opening, closing = _last_words(parts[first], 2), _first_words(parts[last], 3)
        if opening is None or closing is None or None in middle:
            continue
        size = lambda *items: max(len(text.split()) for text, _ in items)  # noqa: E731
        closing = _first_words(parts[last], size(opening, *middle))  # "coffee, tea and cake every day"
        opening = _last_words(parts[first], size(*middle, closing))  # "I love coffee, tea and cake"
        return _listed([opening, *middle, closing], sentence[-1].end)
    return None


def _first_words(part: Sequence[Said], most: int) -> tuple[str, Said] | None:
    """The first words that say something."""
    start = next((n for n, w in enumerate(part) if not w.small and plain(w.text) not in LINKS), None)
    if start is None:
        return None
    end = start + 1
    while end < len(part) and end - start < most and not part[end].small and not part[end - 1].text.rstrip().endswith(END):
        end += 1
    return " ".join(w.bare for w in part[start:end]), part[start]


def _last_words(part: Sequence[Said], most: int) -> tuple[str, Said] | None:
    start = len(part)
    while start and len(part) - start < most and not part[start - 1].small and plain(part[start - 1].text) not in LINKS:
        start -= 1
    return (" ".join(w.bare for w in part[start:]), part[start]) if start < len(part) else None


def _phrase(part: Sequence[Said]) -> tuple[str, Said] | None:
    """All of a short sentence, such as "clean the pan", or else the first words that say something."""
    part = part[1:] if len(part) > 1 and plain(part[0].text) in ("a", "an", "the", "ang", "isang") else part
    end = next((n + 1 for n, w in enumerate(part) if w.text.rstrip().endswith((",", ";", *END))), len(part))
    text = " ".join(w.bare for w in part[:end])
    return (text, part[0]) if 0 < end <= 4 and len(text) <= 26 else _first_words(part, 3)


def _counted(sentences: Sequence[Sentence]) -> list[Listed]:
    words = [(w, n == 0 or s[n - 1].text.rstrip().endswith((",", ";", ":")) or n == 1 and plain(s[0].text) in LINKS) for s in sentences for n, w in enumerate(s)]
    said = [plain(w.text) for w, _ in words]
    marks, done, enough = [], [], 3
    for n, (_, opens) in enumerate(words):
        named = n and said[n - 1] in ("number", "step", "numero", "hakbang")
        rank = next((r for r, names in enumerate(COUNTED) if said[n] in names), 99 if said[n] in FINALLY else None)
        phrase = _called(said, n) if rank is not None else None
        if rank is None or not (phrase or named or opens and (rank == 99 or said[n] in ("first", "firstly", "second", "secondly", "third", "thirdly", "fourth", "fifth", "una", "pangalawa", "pangatlo"))):
            continue
        if rank == 0:
            marks, enough = [phrase or n], 2 if phrase else 3
        elif marks and (rank == len(marks) or rank == 99):
            marks.append(phrase or n)
        else:
            continue
        if len(marks) >= enough:
            ends = [*marks[1:], min(len(words), marks[-1] + 9)]
            items = [_phrase([w for w, _ in words[a + 1 : b]]) for a, b in zip(marks, ends)]
            if all(items):
                last = max(items[-1][1].end, words[min(len(words), marks[-1] + 5) - 1][0].end)
                done = [d for d in done if d[0] != marks[0]] + [(marks[0], _listed(items, last))]
    return [listed for _, listed in done]


def _called(said: Sequence[str], n: int) -> int | None:
    """The last word before what it is about: "the first thing you need is water"."""
    if n + 1 < len(said) and said[n - 1 : n] == ["the"] and said[n + 1] in NAMED:
        return next((k for k in range(n + 2, min(n + 7, len(said) - 1)) if said[k] in ("is", "are", "was")), None)
    return None


def _listed(items: list[tuple[str, Said]], end: float) -> Listed:
    """The page comes a moment before the first one is said."""
    items = items[:6]
    start = max(0.0, items[0][1].start - 0.4)
    until = min(end + 0.5, items[-1][1].end + 1.6)
    return Listed(start, max(until, items[-1][1].start + 1.2), tuple(GraphicText(text=text[:60], at=round(max(0.0, w.start - start - 0.04), 3)) for text, w in items))


# When


def open_close(plan: EditPlan, media: dict[str, MediaItem], found: dict[str, Analysis], shape: Format, strength: float) -> EditPlan:
    """The first second goes back from the face."""
    order = Arrangement(plan)
    if not order.clips or media[order.clips[0].edit.media_id].kind != "video" or any(l.type == "zoom" and l.enabled and (s := span(l, order)) and s[0] < PULL for l in plan.layers):
        return plan
    first = order.clips[0]
    x, y = focus(plan, first, first.edit.start, media, found, shape)
    settings = {"style": "pull", "strength": strength, "focus_x": x, "focus_y": y}
    made = zoom_at(plan, 0, min(PULL, first.length), settings, agent=Agent.EFFECTS, reason="Starts close, so people stop and look", **AUTO)
    return made[0] if made else plan


def add_graphics(plan: EditPlan, media: dict[str, MediaItem], found: dict[str, Analysis], shape: Format, style: Graphics, dictionary: dict[str, str] | None = None) -> EditPlan:
    """Around the graphics that are there already."""
    order = Arrangement(plan)
    if style.style == "none" or not order.clips:
        return plan
    sentences, length = sentences_of(order, found, dictionary), order.length
    counts, used = Counter(plain(w.text) for s in sentences for w in s), set()
    taken = sorted(s for l in plan.layers if l.type == "graphic" and l.enabled and (s := span(l, order)))
    free = lambda a, b: all(b <= x or a >= y for x, y in taken)  # noqa: E731
    look = {"color": style.color, "accent": style.accent, "paper": style.paper, "font": style.font}
    made: list[tuple[float, float, dict, str]] = []

    def add(start: float, end: float, kind: str, texts: tuple[GraphicText, ...], why: str, **more) -> None:
        made.append((start, end, {"kind": kind, "texts": texts, "seed": len(made) * 7 + 1, **look, **more}, why))
        taken.append((start, end))
        used.update(plain(w) for t in texts for w in t.text.split())

    if style.lists:
        for listed in find_lists(sentences):
            end = min(listed.end, length)
            if free(listed.start, end) and end - listed.start >= SHORTEST:
                add(listed.start, end if length - end > 0.4 else length, "list", listed.texts, "These are counted up", subtitles=False)
    if style.ending and length >= 9:
        start = _ending(sentences, length, max((b + 1.25 for _, b in taken), default=0))
        if free(start, length) and length - start >= SHORTEST:
            add(start, length, "frame", _title(sentences, counts, used, start, length, 0.5), "The end stands out")
    at = 0.0 if not style.opening else min(0.35, length / 4)
    while at < length - SHORTEST:
        stop = min((a for a, b in taken if b > at + 0.01), default=length)
        if stop - at >= SHORTEST:
            end = _pause(sentences, at, min(stop, at + style.long * 1.4), at + style.long, stop)
            if style.long > SHORTEST and stop - end < 1.2:
                end = stop
            person, top = person_in(plan, order, media, found, shape, at, end)
            texts = _title(sentences, counts, used, at, end, 0.95 if person else 0.5)
            if person or texts:
                more = room_for_title(top, shape) if person and texts else {}
                add(at, end, "behind" if person else "frame", texts, f"“{texts[0].text}” is what this part is about" if texts else "Keeps the picture alive", **more)
            at = end if end >= stop - 0.01 else _pause(sentences, end, end + style.gap * 1.4, end + style.gap, stop)
        else:
            at = max(at + 0.01, stop)
        while over := next((b for a, b in taken if a - 0.01 <= at < b - 0.01), None):
            at = _pause(sentences, over, over + style.gap * 1.4, over + style.gap, length)  # the plain video is seen in between
    for start, end, settings, why in sorted(made, key=lambda m: m[0]):
        placed = graphic_at(plan, start, end - start, settings, agent=Agent.EFFECTS, reason=why[:300], **AUTO)
        plan = placed[0] if placed else plan
    return plan


def _title(sentences: Sequence[Sentence], counts: Counter, used: set[str], start: float, end: float, soonest: float) -> tuple[GraphicText, ...]:
    """It comes in when it is said, but not before the paper is there."""
    words = [(w, n == 0) for s in sentences for n, w in enumerate(s) if start - 0.1 <= w.start and w.end <= end - 0.8]
    found = title_for([w for w, _ in words], counts, used, bool(words) and words[0][1])
    if found is None:
        return ()
    text, word = found
    return (GraphicText(text=text[:60], at=round(min(max(soonest, word.start - start - 0.05), max(soonest, end - start - 1.2)), 3)),)


def _pause(sentences: Sequence[Sentence], start: float, latest: float, wanted: float, stop: float) -> float:
    """The end of a sentence close to this moment, or else of a word."""
    latest = min(latest, stop)
    if wanted >= stop:
        return stop
    low = start + max(0.5, (wanted - start) * 0.6)
    ends = [(s[-1].end + 0.05, 0.0) for s in sentences] + [(w.end + 0.02, 0.8) for s in sentences for w in s]
    near = [(abs(at - wanted) + much, at) for at, much in ends if low <= at <= latest]
    return min(near)[1] if near else min(wanted, stop)


def _ending(sentences: Sequence[Sentence], length: float, after: float) -> float:
    """The last sentence, when it has a good length and isn't too soon `after` another page."""
    starts = [s[0].start for s in sentences if SHORTEST <= length - s[0].start <= ENDING * 1.4 and s[0].start - 0.05 >= after]
    if starts:
        return max(0.0, min(starts, key=lambda t: abs(length - t - ENDING)) - 0.05)
    words = [w.start for s in sentences for w in s if SHORTEST <= length - w.start <= ENDING and w.start >= after]
    return min(words, default=max(after, length - ENDING * 0.8))


def person_in(plan: EditPlan, order: Arrangement, media: dict[str, MediaItem], found: dict[str, Analysis], shape: Format, start: float, end: float) -> tuple[bool, float]:
    """Whether someone large enough is seen most of this time, and the top of their head, as a share of the height."""
    owned = {i: [l for l in layers if l.type != "zoom"] for i, layers in layers_by_clip(order).items()}
    tops, steps, at = [], 0, start
    while at < end:
        clip = order.clip_at(at)
        known, item, moment = found.get(clip.edit.media_id), media[clip.edit.media_id], clip.to_source(at)
        steps, at = steps + 1, at + FACE_STEP
        if not known or not known.faces or item.kind != "video":
            continue
        face = next(iter(known.faces[min(len(known.faces) - 1, int(moment / FACE_STEP))]), None)
        if face is None:
            continue
        shot = shot_of(clip, item, shape, owned, True)
        x, y = shot.seen(face.x + face.w / 2, face.y, moment)
        _, bottom = shot.seen(face.x, face.y + face.h, moment)
        if 0 <= x <= shape.width and (bottom - y) / shape.height > 0.07:
            tops.append((y - HAIR * (bottom - y)) / shape.height)
    tops.sort()
    return len(tops) >= max(1, 0.55 * steps), tops[len(tops) // 4] if tops else 0.0


def room_for_title(top: float, shape: Format) -> dict:
    """The title above the head. When the head is too high, the person moves down a little."""
    title = TITLE[1] * 0.86 * min(shape.width, shape.height) / shape.height
    wanted = 0.045 + 0.92 * title  # it may be behind the hair a little
    lower = round(min(0.2, max(0.0, wanted - top)), 3)
    return {"lower": lower, "y": round(max(0.045 + title / 2, min(0.24, (top + lower) * 0.52)), 3)}


# One by hand, or by an AI


def one_more(plan: EditPlan, media: dict[str, MediaItem], found: dict[str, Analysis], shape: Format, at: float, long: float, kind: str,
             texts: Sequence[str] | None = None, **maker) -> tuple[EditPlan, str] | None:  # fmt: skip
    """It looks like the others in this video. A text comes in when it is said. Without `texts`, a title is what matters the most then."""
    order = Arrangement(plan)
    end = min(at + long, order.length)
    sentences = sentences_of(order, found)
    person, top = person_in(plan, order, media, found, shape, at, end) if kind == "behind" else (False, 0.0)
    soonest = 0.95 if kind == "behind" else 0.5
    if texts is None:
        counts = Counter(plain(w.text) for s in sentences for w in s)
        written = _title(sentences, counts, set(), at, end, soonest) if kind != "list" else tuple(GraphicText(text=t, at=0.4 + 0.7 * n) for n, t in enumerate(("First", "Second", "Third")))
    else:
        written = _when_said(sentences, texts, at, end, 0.3 if kind == "list" else soonest)
    there = [l.settings for l in plan.layers if l.type == "graphic"]
    look = {name: getattr(there[-1], name) for name in ("color", "accent", "paper", "font")} if there else {}
    settings = {"kind": kind, "texts": written, "seed": len(there) * 7 + 1, "subtitles": kind != "list", **look, **(room_for_title(top, shape) if person and written else {})}
    return graphic_at(plan, at, long, settings, **maker)


def _when_said(sentences: Sequence[Sentence], texts: Sequence[str], start: float, end: float, soonest: float) -> tuple[GraphicText, ...]:
    words = [w for s in sentences for w in s if start - 0.1 <= w.start < end]
    done, last, next_word = [], None, 0
    for text in texts[:6]:
        first = {plain(w) for w in text.split() if plain(w) not in COMMON}
        at = next((n for n in range(next_word, len(words)) if plain(words[n].text) in first), None)
        when = words[at].start - start - 0.04 if at is not None else soonest if last is None else last + 0.7
        when = min(max(when, soonest if last is None else last + 0.15), max(0.0, end - start - 0.5))
        next_word, last = (at + 1 if at is not None else next_word), when
        done.append(GraphicText(text=" ".join(text.split())[:60], at=round(when, 3)))
    return tuple(done)
