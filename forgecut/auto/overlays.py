"""Auto Overlays: a picture of what is said, at the moment it is said.

A picture or a clip of the user is used when the name of its file fits the word. When there is none, a stand-in is made for
the same thing, and the user can put a file of their own there later. It never covers a face, a title or the subtitles.
"""

from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from pathlib import Path

from ..analysis.result import FACE_STEP, Analysis
from ..captions.layout import lay_out_shown
from ..captions.shown import on_picture
from ..genres.genre import Overlays
from ..graphics.layout import TITLE, seen_on
from ..graphics.overlays import corners, ratio_of
from ..plan.effects import overlay_at
from ..plan.schema import Agent, EditPlan, Format, MadeBy, OverlaySettings
from ..plan.timing import Arrangement, pages_of, span
from ..project.model import MediaItem
from ..render.picture import layers_by_clip, shot_of
from .effects import COMMON
from .graphics import HAIR, ORDER, Said, Sentence, is_name, sentences_of, weight
from .speech import END, plain
from .things import find_thing, forms, names_in

AUTO = {"made_by": MadeBy.AUTO, "locked": False}
SHORTEST = 1.0  # seconds
EARLY = 0.12  # seconds before the word
AGAIN, MOST_TIMES = 25.0, 2  # seconds until the same thing may come again, and how often it comes
OWN_GAP = 0.5  # of the usual time in between, for pictures of the user
TURNS = (-6, 5, -4, 7)
TILTED = ("sticker", "paper", "polaroid", "comic")
SIZES = (1.0, 0.85, 0.7)  # smaller when there is little room
NOT_NAMES = COMMON | ORDER | set(
    "monday tuesday wednesday thursday friday saturday sunday january february march april may june july august september october november december lunes martes miyerkules "
    "huwebes biyernes sabado linggo english tagalog filipino filipina filipinos pinoy pinay god lord jesus mr mrs ms dr sir maam okay yeah wow oh i i'm i'll i've i'd diyos panginoon".split()
)  # fmt: skip


@dataclass(frozen=True)
class Own:
    """A picture or a clip of the user, and what it is of."""

    item: MediaItem
    names: frozenset[str]

    @property
    def things(self) -> list[tuple[str, str]]:
        """What it is of, as far as that is known, with the drawings."""
        return [thing for name in sorted(self.names) if (thing := find_thing(name, sure=True))]


@dataclass(frozen=True)
class Idea:
    """Something that is said and can be shown."""

    at: float  # in the finished video
    shows: str
    icon: str
    names: frozenset[str]  # what a file for it can be called
    score: float
    own: Own | None = None

    @property
    def key(self) -> str:
        return key_of(self.shows)


def own_of(items: Iterable[MediaItem], folder: Path | None = None) -> tuple[Own, ...]:
    """Inside the `folder`, a file is also called like the folder it is in: "dog/1.jpg"."""
    done = []
    for item in items:
        if item.flat:
            clip, names = item.kind == "video", names_in(item.path.stem, item.kind == "video")
            if folder and folder in item.path.parents and item.path.parent != folder:
                names |= names_in(item.path.parent.name, clip)
            done.append(Own(item, names))
    return tuple(done)


def over_items(media: Iterable[MediaItem], plan: EditPlan) -> tuple[MediaItem, ...]:
    """The pictures and clips of a project that can be shown over the video: not the ones it is made of."""
    used = {e.media_id for e in plan.video}
    return tuple(i for i in media if i.flat and i.id not in used and i.path.is_file())


def key_of(shows: str) -> str:
    """The same for "dog", "Dogs" and "aso"."""
    text = " ".join(plain(word) for word in shows.split())
    thing = find_thing(text, sure=True)
    return thing[0] if thing else text


def drawing_of(shows: str) -> str:
    """The emoji of the whole name, or else of its last word that has one: "my red car" is a car."""
    words = [plain(word) for word in shows.split()]
    return next((thing[1] for text in (" ".join(words), *reversed(words)) if (thing := find_thing(text, sure=True))), "")


def names_for(shows: str) -> frozenset[str]:
    """What a file of this thing can be called."""
    words = [plain(word) for word in shows.split()]
    return frozenset({key_of(shows), *forms(" ".join(words)), *(f for w in words if w not in COMMON for f in forms(w))} - {""})


def same_thing(plan: EditPlan, layer_id: str) -> list[str]:
    """The other stand-ins for what this overlay shows."""
    key = key_of(next(l for l in plan.layers if l.id == layer_id).settings.shows)
    return [l.id for l in plan.layers if key and l.type == "overlay" and l.id != layer_id and l.settings.stand_in and key_of(l.settings.shows) == key]


def said_names(found: Iterable[Analysis | None]) -> frozenset[str]:
    """What the names of files are compared with, so a folder with many files is searched quickly."""
    done: set[str] = set()
    for known in found:
        words = [plain(w.text) for w in known.transcript.words] if known and known.transcript else []
        for a, b in zip(words, [*words[1:], ""]):
            for text in (a, f"{a} {b}"):
                if a and a not in COMMON:
                    done.update(forms(text))
                    if thing := find_thing(text, sure=True):
                        done.add(thing[0])
    return frozenset(done)


# What to show


def ideas_in(sentences: Sequence[Sentence], own: Sequence[Own]) -> list[Idea]:
    """In the order they are said."""
    counts, done = Counter(plain(w.text) for s in sentences for w in s), []
    for sentence in sentences:
        about = {f for w in sentence if not w.small for f in forms(plain(w.text))}
        skip = 0
        for n, word in enumerate(sentence):
            if skip:
                skip -= 1
                continue
            idea, skip = _idea(sentence, n, word, counts, own, about)
            if idea:
                done.append(idea)
    return done


def _idea(sentence: Sentence, n: int, word: Said, counts: Counter, own: Sequence[Own], about: set[str]) -> tuple[Idea | None, int]:
    """And how many of the next words belong to it."""
    text, before = plain(word.text), plain(sentence[n - 1].text) if n else ""
    after = sentence[n + 1] if n + 1 < len(sentence) and not word.text.rstrip().endswith((",", ";", ":", *END)) else None
    much = 0.35 * min(1.5, weight(word, counts, n == 0))
    if after and (thing := find_thing(two := f"{text} {plain(after.text)}", before)):
        names = frozenset({thing[0], *forms(two)})
        return _with_own(Idea(word.start, _shown(f"{word.bare} {after.bare}"), thing[1], names, 1.1 + much), own, about), 1
    if word.small or text in ORDER:
        return None, 0
    if thing := find_thing(text, before):
        return _with_own(Idea(word.start, _shown(word.bare), thing[1], frozenset({thing[0], *forms(text)}), 1.0 + much), own, about), 0
    if n and is_name(word, False) and text not in NOT_NAMES and len(text) > 1 and not all(w.bare[:1].isupper() for w in sentence):
        longer = after and is_name(after, False) and not find_thing(plain(after.text)) and plain(after.text) not in NOT_NAMES
        shows = f"{word.bare} {after.bare}" if longer else word.bare
        return _with_own(Idea(word.start, _shown(shows), "", frozenset({*forms(text), *(forms(plain(after.text)) if longer else ())}), 0.55 + much), own, about), int(bool(longer))
    alone = _with_own(Idea(word.start, _shown(word.bare), "", frozenset(forms(text)), 0.8 + much), own, about)
    return (alone, 0) if alone.own else (None, 0)


def _shown(text: str) -> str:
    return (text[:1].upper() + text[1:])[:60]


def _with_own(idea: Idea, own: Sequence[Own], about: set[str]) -> Idea:
    """The file whose name fits best: "my red car" takes "red car.png" and not "blue car.png"."""
    fitting = [o for o in own if o.names & idea.names]
    if not fitting:
        return idea
    best = max(fitting, key=lambda o: len(o.names & (idea.names | about)) / len(o.names))
    return replace(idea, own=best, score=idea.score + 1.2)


def choose(ideas: Sequence[Idea], every: float, length: float, busy: Sequence[tuple[float, float]] = (), there: Sequence[tuple[float, str]] = ()) -> list[Idea]:
    """The best ones, with some time between them: less when the user has a picture of it. `busy` is when nothing can come, and
    `there` is what is shown already."""
    gap = lambda idea: every * (OWN_GAP if idea.own else 1)  # noqa: E731
    taken, left = [(at, key) for at, key in there], []
    for idea in sorted(ideas, key=lambda i: (-i.score, i.at)):
        at = max(0.0, idea.at - EARLY)
        same = [other for other, key in taken if key == idea.key]
        if at > length - SHORTEST or any(a - SHORTEST < at < b for a, b in busy) or any(abs(at - other) < gap(idea) for other, _ in there):
            continue
        if len(same) < MOST_TIMES and all(abs(at - other) >= AGAIN for other in same):
            taken.append((at, idea.key))
            left.append(idea)
    left.sort(key=lambda i: i.at)
    best: list[tuple[float, tuple[Idea, ...]]] = []  # the most that can be shown until each of them, with it as the last one
    for idea in left:
        before = max((b for b in best if idea.at - b[1][-1].at >= min(gap(idea), gap(b[1][-1]))), key=lambda b: b[0], default=(0.0, ()))
        best.append((before[0] + idea.score, (*before[1], idea)))
    return list(max(best, key=lambda b: b[0])[1]) if best else []


# Where


Box = tuple[float, float, float, float]  # left, top, right, bottom, as shares of the video


class Room:
    """Where an overlay covers nothing that matters."""

    def __init__(self, plan: EditPlan, media: dict[str, MediaItem], found: dict[str, Analysis], shape: Format):
        self.order, self.media, self.found, self.shape = Arrangement(plan), media, found, shape
        self._owned, self._pages, self._lines = layers_by_clip(self.order), pages_of(self.order), on_picture(self.order)
        ratio = next((l.settings.ratio for l in plan.layers if l.type == "bars" and l.enabled and not plan.tracks.look.hidden), None)
        bar = max(0.0, (1 - shape.width / shape.height / ratio) / 2) if ratio else 0.0
        tall = shape.height > shape.width
        self._side = max(0.0, (1 - shape.height / shape.width * ratio) / 2 if ratio else 0.0) + (0.045 if tall else 0.035)
        self._top, self._bottom = (bar + 0.06, 1 - max(bar + 0.04, 0.17)) if tall else (bar + 0.05, 1 - bar - 0.05)
        self._good = 0.25 if tall else 0.4  # the height the eye likes

    def faces(self, start: float, end: float) -> list[tuple[Box, float]]:
        """With the hair. The number says for how much of the time it is there."""
        done, steps, at = [], 0, start + 0.02
        while at < end:
            clip = self.order.clip_at(at)
            known, item, moment = self.found.get(clip.edit.media_id), self.media.get(clip.edit.media_id), clip.to_source(at)
            page = next((p for p in self._pages if p.start <= at < p.end), None)
            steps, at = steps + 1, at + FACE_STEP
            if not known or not known.faces or not item or item.kind != "video":
                continue
            shot = shot_of(clip, item, self.shape, self._owned, self.order.plan.tracks.effects.hidden)
            for face in known.faces[min(len(known.faces) - 1, int(moment / FACE_STEP))]:
                (left, top), (right, bottom) = shot.seen(face.x, face.y - HAIR * face.h, moment), shot.seen(face.x + face.w, face.y + face.h, moment)
                edges = [(left / self.shape.width, top / self.shape.height), (right / self.shape.width, bottom / self.shape.height)]
                if page:
                    edges = [seen_on(page.layer.settings, *e) for e in edges]
                if None not in edges:
                    done.append((*edges[0], *edges[1]))
        return [(box, 1 / steps) for box in done]

    def texts(self, start: float, end: float) -> list[Box]:
        wide, high = self.shape.width, self.shape.height
        done = []
        for line in self._lines:
            if line.start < end and start < line.end:
                box = lay_out_shown(line, wide, high).rect
                done.append((box.left() / wide, box.top() / high, box.right() / wide, box.bottom() / high))
        for page in self._pages:
            s = page.layer.settings
            if page.start < end and start < page.end and s.kind == "behind" and s.texts:
                half = TITLE[1] * 0.86 / 2 * min(wide, high) / high
                done.append((0.07, s.y - half, 0.93, s.y + half))
        return done

    def find(self, settings: OverlaySettings, ratio: float, start: float, end: float, last: float | None = None) -> tuple[float, float, float] | None:
        """Its place and size. On the other side than the `last` one. None when there is no room."""
        faces, texts = self.faces(start, end), self.texts(start, end)
        for less in SIZES:
            s = settings.model_copy(update={"size": round(settings.size * less, 3), "x": 0.5, "y": 0.5})
            edges = corners(s, ratio, self.shape)
            w, h = max(x for x, _ in edges) - 0.5, max(y for _, y in edges) - 0.5
            low, high = self._top + h, self._bottom - h
            if high < low or self._side + w > 0.5:
                continue
            best = None
            for x in (self._side + w, 1 - self._side - w, 0.5):
                for n in range(12):
                    y = low + (high - low) * n / 11
                    box = (x - w, y - h, x + w, y + h)
                    bad = sum(6 * share * _shared(box, face) for face, share in faces) + max((3 * _shared(box, text) for text in texts), default=0)
                    cost = bad + 0.12 * abs(y - self._good) + 0.06 * (x == 0.5) + 0.04 * (last is not None and x != 0.5 and (x < 0.5) == (last < 0.5))
                    if bad < 0.12 and (best is None or cost < best[0]):
                        best = cost, x, y
            if best:
                return round(best[1], 4), round(best[2], 4), s.size
        return None


def _shared(a: Box, b: Box) -> float:
    """How much of the smaller one is covered."""
    wide, high = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    if wide <= 0 or high <= 0:
        return 0.0
    return wide * high / max(1e-6, min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1])))


# All together


def add_overlays(plan: EditPlan, media: dict[str, MediaItem], found: dict[str, Analysis], shape: Format, style: Overlays, own: Sequence[Own] = (),
                 before: Sequence = (), dictionary: dict[str, str] | None = None) -> EditPlan:  # fmt: skip
    """Around the overlays that are there already. A file that was put there for a word `before` is used for it again."""
    order = Arrangement(plan)
    if style.style == "none" or not order.clips:
        return plan
    used = {e.media_id for e in plan.video}
    own = _remembered([o for o in own if o.item.id not in used], before)
    there = [(s, l.settings) for l in plan.layers if l.type == "overlay" and l.enabled and (s := span(l, order))]
    full = [(p.start, p.end) for p in pages_of(order) if p.layer.settings.kind != "behind"]
    chosen = choose(ideas_in(sentences_of(order, found, dictionary), own), style.every, order.length, [*full, *(s for s, _ in there)], [(s[0], key_of(o.shows)) for s, o in there])
    room, last = Room(plan, media, found, shape), None
    starts = sorted([*(max(0.0, i.at - EARLY) for i in chosen), *(a for a, _ in full), *(s[0] for s, _ in there)])
    for number, idea in enumerate(chosen):
        at = max(0.0, idea.at - EARLY)
        item = idea.own.item if idea.own else None
        long = min(style.long, max(SHORTEST, item.duration)) if item and item.kind == "video" else style.long
        end = min([at + long, order.length, *(s - 0.08 for s in starts if s > at + 0.01)])
        if end - at < SHORTEST:
            continue
        settings = OverlaySettings(
            media_id=item.id if item else "", shows=idea.shows, icon=idea.icon, look=style.style, size=style.size, enter=style.enter, leave=style.leave, loop=style.loop, loop_strength=style.loop_strength, label=style.label,
            turn=TURNS[number % 4] if style.style in TILTED else 0, color=(style.color, style.accent)[number % 2], seed=number * 5 + 1,
        )  # fmt: skip
        place = room.find(settings, ratio_of(settings, item), at, end, last)
        if place is None:
            continue
        last, (x, y, size) = place[0], place
        settings = settings.model_copy(update={"x": x, "y": y, "size": size})
        why = f"“{idea.shows}” is said here"  # not that it is a stand-in: the user can replace it
        plan, _ = overlay_at(plan, at, end - at, settings.model_dump(), agent=Agent.EFFECTS, reason=why, **AUTO)
    return plan


def _remembered(own: list[Own], before: Sequence) -> list[Own]:
    files: dict[str, set[str]] = {}
    for layer in before:
        if layer.type == "overlay" and layer.settings.media_id and layer.settings.shows:
            files.setdefault(layer.settings.media_id, set()).add(key_of(layer.settings.shows))
    first = [replace(o, names=frozenset(files[o.item.id])) for o in own if o.item.id in files]
    return first + [o for o in own if o.item.id not in files]


def said_at(plan: EditPlan, found: dict[str, Analysis], at: float, near: float = 1.5) -> tuple[str, str] | None:
    """What is said around this moment and can be shown, with its drawing."""
    ideas = [i for i in ideas_in(sentences_of(Arrangement(plan), found), ()) if abs(i.at - at) <= near]
    best = min(ideas, key=lambda i: abs(i.at - at), default=None)
    return (best.shows, best.icon) if best else None


def one_more(plan: EditPlan, media: dict[str, MediaItem], found: dict[str, Analysis], shape: Format, at: float, long: float, shows: str = "", icon: str = "",
             item: MediaItem | None = None, look: str = "", **maker) -> tuple[EditPlan, str] | None:  # fmt: skip
    """By hand, or by an AI. It looks like the others in this video, and gets a free place."""
    order = Arrangement(plan)
    if not order.clips or at >= order.length:
        return None
    others = [(s, l.settings) for l in plan.layers if l.type == "overlay" and (s := span(l, order))]
    like = others[-1][1] if others else OverlaySettings()
    settings = like.model_copy(update={
        "media_id": item.id if item else "", "shows": shows, "icon": icon or drawing_of(shows), "source_start": 0.0, "seed": len(others) * 5 + 1,
        "look": look or like.look, "turn": TURNS[len(others) % 4] if (look or like.look) in TILTED else 0,
    })  # fmt: skip
    end = min(at + long, order.length)
    place = None if settings.look == "full" else Room(plan, media, found, shape).find(settings, ratio_of(settings, item), at, end, others[-1][1].x if others else None)
    settings = settings.model_copy(update=dict(zip(("x", "y", "size"), place)) if place else {"x": 0.5, "y": 0.5} if settings.look == "full" else {"x": 0.5, "y": 0.3})
    return overlay_at(plan, at, long, settings.model_dump(), **maker)
