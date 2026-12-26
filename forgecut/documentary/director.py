"""Decides what is seen while something is said, without any AI: a map for a place, a chart for numbers, a portrait for a name.

`storyboard` cuts the words into beats of a few seconds and picks a scene for each. `parts_of` turns a scene into the layers
it is made of. The seed decides between scenes that fit equally well, so another number gives another video.
"""

import random
import re
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from functools import lru_cache

from ..auto.effects import COMMON
from ..auto.graphics import Sentence, find_lists
from ..auto.overlays import Own
from ..auto.speech import END, plain
from ..auto.things import find_thing, forms
from ..fx.documentary import INK, PAPER, RED, YELLOW
from ..fx.kinds import KINDS as EFFECTS
from ..fx.writing import ink_on
from ..world import atlas
from . import MAP_GROUND, is_light
from .facts import Facts, Figure, bare, facts_of, strong_words

LONG, TOO_LONG, SHORT = 6.2, 9.0, 1.8  # seconds of a beat
OVER = 0.4  # seconds in which the next page comes over the one before
PRINTED = ("doc_headline", "doc_quote")  # these look like print, whatever font the rest has
FIRST = 0.12  # a chart never starts at the same moment as its page, or it could end up below it

KINDS = {
    "map": "Map", "route": "Route on a map", "number": "Large number", "share": "So many of 100", "columns": "Columns", "line": "Line over time", "compare": "How large beside it",
    "timeline": "Timeline", "year": "Year", "portrait": "Portrait", "photo": "Photo", "things": "Printed things", "list": "Points", "boxes": "Boxes", "headline": "Headline", "quote": "Quote",
    "words": "Large words", "chapter": "Title", "speaker": "The speaker",
}  # fmt: skip


@dataclass(frozen=True)
class Look:
    name: str
    map: str
    page: str
    lines: str
    dark: bool  # the page
    other: str  # the page that comes now and then
    accent: str
    marker: str
    land: str = "#E8B93C"


LOOKS = {
    "paper": Look("Paper and night maps", "night", PAPER, "#B9B1A2", False, "#14171C", RED, YELLOW),
    "night": Look("Night", "night", "#14171C", "#59606C", True, "#1D222A", "#FFC533", "#8A5A00", "#FFC533"),
    "blue": Look("Blue print", "blue", "#0F2A4A", "#4C719C", True, "#F1F4F6", "#FF8A3D", "#A8501C", "#FFB23D"),
    "light": Look("White and clear", "light", "#F8F8F5", "#C9CCD1", False, "#10131A", "#1F6FEB", "#A9D1FF", "#1F6FEB"),
    "old": Look("Old atlas", "paper", "#EBDDC1", "#B79F75", False, "#2A1D14", "#A8321E", "#E8B93C", "#C2452D"),
    "dark": Look("Dark room", "dark", "#0B0C0F", "#40454E", True, "#EDEAE2", "#E0342B", "#8E1F19", "#E0342B"),
}


@lru_cache(maxsize=256)
def look_with(name: str, page: str = "", other: str = "", land: str = "", ground: str = "") -> Look:
    """A look with some colors of the user. The lines and the marker go with the page."""
    look = LOOKS[name]
    if page:
        dark = not is_light(page)
        look = replace(look, page=page, lines=_between(page, "#FFFFFF" if dark else "#4A4030", 0.3), dark=dark, marker=look.marker if dark == look.dark else "#8A5A00" if dark else YELLOW)
    return replace(look, other=other or look.other, land=land or look.land, map=ground or look.map)


def _between(one: str, two: str, share: float) -> str:
    return "#" + "".join(f"{round(int(one[n : n + 2], 16) * (1 - share) + int(two[n : n + 2], 16) * share):02X}" for n in (1, 3, 5))


def _light(color: str) -> float:
    parts = [int(color[n : n + 2], 16) / 255 for n in (1, 3, 5)]
    return sum(w * (p / 12.92 if p <= 0.04 else ((p + 0.055) / 1.055) ** 2.4) for w, p in zip((0.2126, 0.7152, 0.0722), parts))


@lru_cache(maxsize=512)
def seen_on(color: str, ground: str) -> str:
    """The color, or a darker or lighter one of its kind when it can hardly be seen on this ground."""

    def apart(one: str) -> float:
        a, b = _light(one), _light(ground)
        return (max(a, b) + 0.05) / (min(a, b) + 0.05)

    if apart(color) >= 1.9:
        return color
    to = INK if is_light(ground) else "#FFFFFF"
    return next((made for n in range(1, 11) if apart(made := _between(color, to, n / 10)) >= 3), to)


@dataclass(frozen=True)
class Design:
    """How all scenes look."""

    look: str = "paper"
    accent: str = ""  # instead of the one of the look
    tall: bool = True
    square: bool = False
    captions: bool = True
    source: str = ""
    pattern: str = "grid"
    print: str = "bw"
    page: str = ""  # these colors, the map and the font are the user's, instead of those of the look
    other: str = ""
    land: str = ""
    map: str = ""
    font: str = ""

    @property
    def of(self) -> Look:
        return look_with(self.look, self.page, self.other, self.land, self.map)

    @property
    def strong(self) -> str:
        return self.accent or self.of.accent


@dataclass(frozen=True)
class Beat:
    words: Sentence
    facts: Facts
    heading: bool = False
    listed: tuple[tuple[str, float], ...] = ()  # points that are said one after another, and when
    top: str = ""  # what these points belong to: "the government" has three branches

    @property
    def start(self) -> float:
        return self.words[0].start

    @property
    def end(self) -> float:
        return self.words[-1].end

    @property
    def text(self) -> str:
        return " ".join(w.text.strip() for w in self.words)


@dataclass(frozen=True)
class Scene:
    beat: Beat
    start: float  # seconds of the finished video
    end: float
    kind: str
    seed: int = 0
    other: bool = False  # on the other page of the look
    seen: frozenset[str] = frozenset()  # places that were on a map before
    event: tuple[str, str] = ("", "")  # the last year before this one, and what happened
    picture: str = ""  # the id of a file of the user
    text: str = ""  # what the user wrote instead
    options: tuple[str, ...] = ()  # other scenes that fit, the best ones first


@dataclass(frozen=True)
class Part:
    """One layer. Its times count from the start of the scene."""

    kind: str
    settings: dict = field(default_factory=dict)
    start: float = 0.0
    end: float | None = None  # as long as the scene
    main: bool = False  # it has the text that the user can change in the list of scenes


# --- beats ---


def beats_of(sentences: Sequence[Sentence], starts: Sequence[float] = ()) -> list[Beat]:
    """`starts` are the moments where a line of a written text begins. There, a few words without a full stop are a heading."""
    lists = find_lists(sentences)
    pieces: list[tuple[Sentence, bool, object]] = []
    for sentence in _by_line(sentences, starts):
        heading = bool(starts) and len(sentence) <= 9 and not sentence[-1].text.rstrip("\"'”’)").endswith((*END, ",", ":", ";"))
        listed = next((l for l in lists if sentence[0].start - 0.05 <= l.start + l.texts[0].at and l.start + l.texts[-1].at <= sentence[-1].end and sentence[-1].end - sentence[0].start <= 2 * LONG), None)
        pieces += [(sentence, heading, listed)] if heading or listed else [(part, False, None) for part in _divided(sentence)]
    done: list[Beat] = []
    for words, heading, listed in _joined(pieces):
        points = tuple((t.text, t.at + listed.start) for t in listed.texts) if listed else ()
        done.append(Beat(words, facts_of(words), heading, points, _top_of(words, points)))
    return done


def _by_line(sentences: Sequence[Sentence], starts: Sequence[float]) -> list[Sentence]:
    done = []
    for sentence in sentences:
        cuts = [n for n, w in enumerate(sentence) if n and any(abs(w.start - s) < 0.02 for s in starts)]
        done += [sentence[a:b] for a, b in zip([0, *cuts], [*cuts, len(sentence)])]
    return done


def _divided(s: Sentence) -> list[Sentence]:
    """A long sentence in parts, where one would breathe. What belongs together stays together."""
    long = s[-1].end - s[0].start
    if long <= LONG:
        return [s]
    f = facts_of(s)
    if long <= 2 * LONG and (f.pairs or f.quote) or long <= TOO_LONG and f.route:
        return [s]
    whole = {n for first, last in [(h.first, h.last) for h in f.places] + [(x.first, x.last) for x in (*f.figures, *f.years)] for n in range(first, last)}
    best, where = 0.0, None
    for n in range(1, len(s)):
        a, b = s[n - 1].end - s[0].start, s[-1].end - s[n].start
        if n - 1 in whole or min(a, b) < SHORT:
            continue
        before, after = s[n - 1].text.rstrip(), plain(s[n].text)
        breath = 1.0 * before.endswith((",", ";", ":", "—")) + 0.8 * (after in ("and", "but", "while", "because", "so", "which", "where", "when", "who", "until", "at", "pero", "habang", "kaya", "dahil")) + min(0.8, 2 * (s[n].start - s[n - 1].end))
        breath = breath or (0.25 if long > TOO_LONG and before.lower() not in COMMON else 0.0)
        score = breath * (0.35 + min(a, b) / long)
        if score > best:
            best, where = score, n
    return [s] if where is None else [*_divided(s[:where]), *_divided(s[where:])]


def _joined(pieces: list[tuple]) -> list[tuple]:
    """Very short ones go with the next one, or with the one before."""
    done: list[tuple] = []
    for piece in pieces:
        words, heading, listed = piece
        if done and listed and not done[-1][1] and not done[-1][2] and not done[-1][0][-1].text.rstrip().endswith("?") and done[-1][0][-1].end - done[-1][0][0].start < SHORT:
            done[-1] = ((*done[-1][0], *words), heading, listed)  # "Look at the map."
            continue
        if done and not (heading or listed or done[-1][1] or done[-1][2]):
            before = done[-1][0]
            short = min(before[-1].end - before[0].start, words[-1].end - words[0].start) < SHORT
            asks = before[-1].text.rstrip().endswith("?")
            if short and not asks and words[-1].end - before[0].start <= LONG and words[0].start - before[-1].end < 0.7:
                done[-1] = ((*before, *words), False, None)
                continue
        done.append(piece)
    return done


def _top_of(s: Sentence, points: Sequence) -> str:
    """ "The government has three branches: ..." is what the points hang from."""
    text = " ".join(plain(w.text) for w in s)
    m = re.search(r"^(?:the |ang |our )?((?:\S+ ){1,3}?)(?:has|have|is|was|are|were|had|is made|consists|may|ay) (?:.*?)(?:divided|branches|parts|departments|made up|consists|sangay|led by|run by)", text)
    return " ".join(bare(w.text) for w in s if plain(w.text) in m[1].split()).strip() if m and len(points) >= 2 else ""


def gist(s: Sentence, most: int = 6, without: Sequence[tuple[int, int]] = ()) -> str:
    """The first words that say something, up to where one would breathe."""
    gone = {n for a, b in without for n in range(a, b + 1)}
    words, left = [], [n for n in range(len(s)) if n not in gone]
    while left and (plain(s[left[0]].text) in COMMON | {"in", "on", "by", "since", "the", "and", "but", "so", "noong", "ang", "at", "then", "later", "after", "around", "about"} or not plain(s[left[0]].text)):
        left.pop(0)
    for n in left:
        text = s[n].text.strip()
        words.append(text)
        if text.rstrip("\"'”’)").endswith((*END, ";", ":")) or text.endswith(",") and len(words) >= 3 or len(words) >= most:
            break
    while len(words) > 1 and plain(words[-1]) in COMMON | {"the", "a", "an", "its", "to", "of", "and", "now", "more", "than", "over", "every", "only"}:
        words.pop()
    return re.sub(r"[\s,.;:!…]+$", "", " ".join(words)).strip("\"“” ")


def with_marks(s: Sentence, strong: set[int]) -> str:
    done = []
    for n, word in enumerate(s):
        text = word.text.strip()
        if n in strong:
            m = re.match(r"^(\W*)(.*?)(\W*)$", text)
            text = f"{m[1]}{'*' if n - 1 not in strong else ''}{m[2]}{'*' if n + 1 not in strong else ''}{m[3]}"
        done.append(text)
    return " ".join(done).strip("\"“” ")


# --- what to show ---


def storyboard(beats: Sequence[Beat], length: float, seed: int = 0, own: Sequence[Own] = (), over: float | None = None, title: str = "", often: Sequence[str] = (), never: Sequence[str] = ()) -> tuple[Scene, ...]:
    """A scene for every beat. `over` is for a video with a speaker: the share of it that may be covered, at most.
    `often` and `never` are kinds of scenes."""
    if not beats:
        return ()
    chance, scenes = random.Random(seed), []
    seen, people, used, event = set(), [], [], ("", "")
    beats = [b if len({h.place.name for h in b.facts.places}) < len(b.listed) or not b.listed else replace(b, listed=(), top="") for b in beats]  # a list of places is a map
    named = [o for o in own if o.names]
    others = [o for o in own if not o.names]
    edges = [0.0 if over is None else max(0.0, beats[0].start - FIRST)]
    for a, b in zip(beats, beats[1:]):
        edges.append(max(a.end - 0.05, b.start - 0.14) if b.start - a.end < 1.2 or over is None else b.start - 0.14)
    ends = [*edges[1:], length]
    shows = None if over is None else _covered(beats, edges, ends, over, chance, bool(title), often, never)
    for n, beat in enumerate(beats):
        start, end = edges[n], max(edges[n] + 0.4, ends[n])
        if over is not None:
            end = min(end, beat.end + 0.7)
        picture = _picture_of(beat, named, used)
        scores = _liked(_scores(beat, seen, people, event, picture is not None, bool(others), used), often, never)
        for k, scene in enumerate(reversed(scenes[-4:])):
            if scene.kind in scores and scene.kind != "speaker":
                scores[scene.kind] -= (1.5, 0.8, 0.4, 0.2)[k]
        for kind in scores:
            scores[kind] += chance.uniform(-0.65, 0.65) - 0.12 * sum(s.kind == kind for s in scenes)
        order = sorted(scores, key=lambda k: -scores[k])
        kind = order[0]
        if n == 0 and title and not beat.heading:
            kind = "chapter"
        if shows is not None and n not in shows:
            kind = "speaker"
        if kind == "photo" and picture is None and others:
            picture = min(others, key=lambda o: (used.count(o.item.id), others.index(o)))
        shown = picture.item.id if picture and kind in ("photo", "portrait", "things") else ""
        text = title if kind == "chapter" and n == 0 and title else ""
        options = tuple(k for k in order if k != kind) + (("speaker",) if over is not None and kind != "speaker" else ())
        page = chance.random() < (0.45 if kind in ("words", "number", "quote", "chapter") else 0.2)
        if scenes and scenes[-1].kind != "speaker" and scenes[-1].other and page:
            page = chance.random() < 0.4
        scenes.append(Scene(beat, round(start, 3), round(end, 3), kind, chance.randrange(1, 9999), page, frozenset(seen), event, shown, text, options))
        if shown:
            used.append(shown)
        if kind in ("map", "route"):
            seen |= {h.place.name for h in beat.facts.places}
        if kind == "portrait" and beat.facts.people:
            people.append(beat.facts.people[0][0])
        if beat.facts.years:
            event = (beat.facts.years[-1].shown, _event_of(beat))
    return tuple(scenes)


def _covered(beats: Sequence[Beat], edges: Sequence[float], ends: Sequence[float], share: float, chance: random.Random, title: bool, often: Sequence[str], never: Sequence[str]) -> set[int]:
    """Which beats of a video get a scene: the ones with the most to show. In between the speaker is seen again."""
    whole = ends[-1]
    worth = [max(_liked(_scores(b, set(), (), ("", ""), False, False, ()), often, never).values()) + chance.uniform(-0.5, 0.5) for b in beats]
    done, used = set(), 0.0
    for n in sorted(range(len(beats)), key=lambda k: -worth[k]):
        long = ends[n] - edges[n]
        first = n == 0 and title
        if share < 0.9 and worth[n] < 2.9 - 1.4 * (share - 0.5) and not first or used + long > share * whole + 1.0 or edges[n] < 2.0 and share < 0.9 and not first:
            continue
        a, b = n, n
        while a - 1 in done:
            a -= 1
        while b + 1 in done:
            b += 1
        if ends[b] - edges[a] > 6 + 14 * share and b > a and share < 0.9:  # too long without the speaker
            continue
        done.add(n)
        used += long
    return done


def _liked(scores: dict[str, float], often: Sequence[str], never: Sequence[str]) -> dict[str, float]:
    """What the user wants to see more, or not at all. Words are always possible."""
    return {kind: score + 1.6 * (kind in often) for kind, score in scores.items() if kind not in never} or {"words": 0.0}


def _picture_of(beat: Beat, named: Sequence[Own], used: Sequence[str]) -> Own | None:
    """The user's own file for something that is said here."""
    said = {f for w in beat.words if not w.small for f in forms(plain(w.text))} | {t.shows for t in beat.facts.things} | {atlas.plain(h.place.name) for h in beat.facts.places}
    fitting = [(used.count(o.item.id), -len(o.names & said), n) for n, o in enumerate(named) if o.names & said]
    return named[min(fitting)[2]] if fitting else None


def _scores(beat: Beat, seen: set[str], people: Sequence[str], event: tuple[str, str], own: bool, others: bool, used: Sequence[str]) -> dict[str, float]:
    f, few = beat.facts, len(beat.words)
    scores = {"words": 1.7 + 0.5 * (few <= 12) - 0.6 * (few > 18), "headline": 1.6 + 0.5 * (6 <= few <= 14)}
    if beat.heading:
        return scores | {"chapter": 9.0}
    if f.asks:
        scores["words"] += 1.7
    if f.quote:
        scores["quote"] = 6.0
    if f.pairs and re.match(r"\d{4}", f.pairs[0][0]):
        scores["columns"] = 6.0
        if len(f.pairs) >= 3:
            scores["line"] = 5.9
    elif f.pairs:
        scores |= {"compare": 6.0, "columns": 5.4}
    if f.route:
        scores["route"] = 5.6
    places = [h for h in f.places if not h.people]
    if places:
        new = any(h.place.name not in seen for h in places)
        scores["map"] = 4.1 + 0.7 * new - 1.1 * (not new) + 0.2 * (len(places) > 1)
    elif f.places:
        scores["map"] = 2.5
    if f.figures:
        best = main_figure(f)
        scores["number"] = 4.1 if best.value >= 10 or best.unit or "." in best.shown else 1.6
        if best.is_share and 0 < best.value <= 100:
            scores |= {"share": 4.9, "number": 3.9}
    if f.years:
        scores["year"] = 3.1
        if event[0] and event[0] != f.years[0].shown or len(f.years) >= 2 and not f.pairs:
            scores["timeline"] = 3.8 + 0.8 * (len(f.years) >= 3)
    if f.people:
        scores["portrait"] = 4.0 - 1.6 * (f.people[0][0] in people)
    if beat.listed:
        scores["list"] = 4.8
        if beat.top:
            scores["boxes"] = 5.4
    if f.things:
        scores["things"] = 2.6 + 0.35 * min(3, len(f.things))
        scores["photo"] = 2.3
    if own:
        scores["photo"] = 5.0
    elif others:
        scores["photo"] = max(3.2, scores.get("photo", 0)) - 0.4 * bool(used)
    return scores


def main_figure(f: Facts) -> Figure:
    """The number that matters: a share or money first, then the largest one."""
    return max(f.figures, key=lambda x: (x.is_share, bool(x.unit), bool(x.of), x.value))


def _event_of(beat: Beat) -> str:
    return gist(beat.words, 6, [(y.first, y.last) for y in beat.facts.years])


# --- the layers of a scene ---

SHORT_UNITS = {"kilometers": "km", "kilometres": "km", "kilometro": "km", "square kilometers": "km²", "square kilometres": "km²", "meters": "m", "metres": "m", "kilograms": "kg", "kilos": "kg", "degrees": "°", "km": "km", "km²": "km²", "kg": "kg"}


def shown_figure(x: Figure) -> str:
    short = SHORT_UNITS.get(x.unit, "")
    return f"{x.shown} {short}".strip() if short != "°" else f"{x.shown}°"


def _of(x: Figure, beat: Beat) -> str:
    """What the number is about."""
    if x.unit and x.unit not in SHORT_UNITS and x.unit not in ("%", "share", "$", "₱", "€", "£", "¥", "₹", "US$"):
        return f"{x.unit} {x.of}".strip()
    if x.of:
        return x.of
    if beat.facts.route:
        return " – ".join(p.name for p in beat.facts.route)
    names = [h.place.name for h in beat.facts.places][:2] or [name for name, _ in beat.facts.people][:1]
    return " and ".join(names) or gist(beat.words, 5, [(x.first, x.last), *((y.first, y.last) for y in beat.facts.years)])


EXAMPLES = {  # for a scene that the user chose, and that nothing in the words fits
    "route": "Manila > Cebu", "map": "Philippines", "number": "100\nwhat it is", "share": "1 in 4\nof all people", "columns": "What it is\n2000 10\n2010 25\n2020 40", "line": "What it is\n2000 10\n2010 25\n2020 40",
    "compare": "One 10\nThe other 25", "timeline": "2000 It begins\n2010 It grows", "year": "2000", "portrait": "Name\nWhat they do", "quote": "The *words*\nWho said them", "things": "📦 A thing", "list": "The first\nThe second\nThe third", "boxes": "The top\nOne\nTwo",
    "photo": "📷 A place", "headline": "The *headline*", "words": "Your *words*", "chapter": "Title",
}  # fmt: skip


def default_text(scene: Scene, d: Design) -> str:
    """The text of the main layer of a scene, as it would be without a change of the user."""
    return _text_for(scene, d) or EXAMPLES.get(scene.kind, "")


def _text_for(scene: Scene, d: Design) -> str:
    beat, f, kind = scene.beat, scene.beat.facts, scene.kind
    strong = strong_words(beat.words)
    if kind == "route" and f.route:
        return f"{f.route[0].name} > {f.route[1].name}"
    if kind in ("map", "route"):
        return "\n".join(_stops_of(scene))
    if kind == "number":
        x = main_figure(f) if f.figures else None
        return f"{shown_figure(x)}\n{_of(x, beat)}" if x else ""
    if kind == "share":
        x = main_figure(f) if f.figures else None
        if x is None or not x.is_share:
            return ""
        return f"{x.shown}\n{x.of or _of(x, beat)}"
    if kind in ("columns", "line", "compare"):
        return _chart(beat, kind) if f.pairs else ""
    if kind == "timeline":
        return "\n".join(_events(scene)) if f.years else ""
    if kind == "year":
        if not f.years:
            return ""
        y = f.years[0]
        place = next((h.place.name for h in f.places if not h.people), "")
        return "\n".join(t for t in (y.shown, y.date.rsplit(" ", 1)[0].rstrip(",") if y.date != y.shown else "", place) if t)
    if kind == "portrait":
        return f.people[0][0] if f.people else ""
    if kind == "photo":
        icon = f.things[0].icon if f.things else "📷"
        return f"{icon} {_label_of(beat)}".strip()
    if kind == "things":
        return "\n".join(f"{t.icon} {_as_said(beat, t.first)}" for t in f.things[:3])
    if kind == "list":
        return "\n".join(_large(text) for text, _ in beat.listed)
    if kind == "boxes":
        return "\n".join(_large(t) for t in (beat.top or gist(beat.words, 3), *(text for text, _ in beat.listed))) if beat.listed else ""
    if kind == "quote" and f.quote:
        said, who = f.quote
        words = said.split()
        best = max(range(len(words)), key=lambda n: (plain(words[n]) not in COMMON) * len(plain(words[n])), default=0)
        words[best] = re.sub(r"^(\W*)(.*?)(\W*)$", r"\1*\2*\3", words[best])
        return "\n".join(t for t in (" ".join(words), who) if t)
    if kind == "chapter":
        return re.sub(r"[.:]+$", "", beat.text)
    if kind == "headline":
        text = with_marks(beat.words, strong) if len(beat.words) <= 15 else _marked_gist(beat, 11)
        return "\n".join(t for t in (re.sub(r"[.]$", "", text), f.years[0].date if f.years else "") if t)
    if kind == "words":
        return with_marks(beat.words, strong) if len(beat.words) <= 17 else _marked_gist(beat, 12)
    return ""


def _marked_gist(beat: Beat, most: int) -> str:
    words = gist(beat.words, most).split()
    strong = {plain(beat.words[n].text) for n in strong_words(beat.words)}
    return " ".join(f"*{w}*" if plain(w) in strong else w for w in words)


def _large(text: str) -> str:
    """With a capital letter."""
    return text[:1].upper() + text[1:]


def _as_said(beat: Beat, n: int) -> str:
    return _large(bare(beat.words[n].text))


def _label_of(beat: Beat) -> str:
    f = beat.facts
    place = next((h.place.name for h in f.places if not h.people), "")
    if f.people:
        return f.people[0][0]
    if f.things:
        n = f.things[0].first
        before = bare(beat.words[n - 1].text) if n else ""
        named = n > 1 and before[:1].isupper() and len(before) > 2 and not beat.words[n - 1].text.rstrip().endswith((",", *END))  # "the Spanish ships"
        text = f"{before} {bare(beat.words[n].text)}" if named else bare(beat.words[n].text)
        text = _large(text)
        return f"{text}\n{place}" if place and plain(place) not in plain(text) else text
    return place or gist(beat.words, 4)


def _stops_of(scene: Scene) -> list[str]:
    """The places, with the country around a town that is seen for the first time."""
    places, done = scene.beat.facts.places, []
    for h in places[:5]:
        if h.place.name in [d.lstrip("* ") for d in done]:
            continue
        spot = not h.place.is_area
        country = _country_of(h.place) if spot or h.place.kind == "province" else ""
        if country and country not in done and country not in scene.seen and len(places) <= 2 and h.place.name not in scene.seen:
            done.append(country)
        done.append(f"* {h.place.name}" if spot and scene.seed % 3 else h.place.name)
    return done


def _country_of(place: atlas.Place) -> str:
    return next((p.name for p in atlas.places().values() if p.kind == "country" and p.land == place.land), "") if place.land else ""


def _events(scene: Scene) -> list[str]:
    f, beat = scene.beat.facts, scene.beat
    if len(f.years) >= 2:
        ends = [*(y.first for y in f.years[1:]), len(beat.words)]
        rows = []
        for y, end in zip(f.years, ends):
            part = beat.words[y.last + 1 : end]
            rows.append(f"{y.shown} {gist(part, 5) if part else ''}".strip())
        return rows
    rows = [f"{f.years[0].shown} {_event_of(beat)}"] if f.years else [gist(beat.words, 6)]
    return [f"{scene.event[0]} {scene.event[1]}", *rows] if scene.event[0] and scene.event[0] != (f.years[0].shown if f.years else "") else rows


def _chart(beat: Beat, kind: str) -> str:
    pairs = beat.facts.pairs
    of = next((x.of for _, x in pairs if x.of), "")
    scales = {x.shown.split()[-1] for _, x in pairs if " " in x.shown}
    rows, first = [], []
    if kind != "compare" and len(scales) == 1 and all(" " in x.shown for _, x in pairs):  # "in millions" stands above, and not in every line
        scale = scales.pop()
        rows = [f"{name} {x.shown.rsplit(' ', 1)[0]}" for name, x in pairs]
        first = [f"{_large(of)}, in {scale}s" if of else f"In {scale}s"]
    else:
        rows = [f"{name} {shown_figure(x)}{'' if x.unit in SHORT_UNITS or len(x.unit) < 2 or x.unit == 'share' else ' ' + x.unit}" for name, x in pairs]
        first = [_large(of)] if of and kind != "compare" else []
    return "\n".join([*first, *rows])


def ground_of(scene: Scene, d: Design) -> str:
    """The color that is behind everything in this scene."""
    look = d.of
    if scene.kind in ("map", "route"):
        return MAP_GROUND[look.map]
    if scene.kind == "chapter":
        return look.page if look.dark else look.other
    return look.other if scene.other else look.page


def main_text(scene: Scene, d: Design) -> str:
    return scene.text or default_text(scene, d)


def parts_of(scene: Scene, d: Design) -> list[Part]:
    """The layers of a scene, in the order they lie on each other."""
    parts = _parts_of(scene, d)
    return [replace(p, settings=p.settings | {"font": d.font}) if "font" in EFFECTS[p.kind].knobs and p.kind not in PRINTED else p for p in parts] if d.font else parts


def _parts_of(scene: Scene, d: Design) -> list[Part]:
    """From the lowest layer to the highest one."""
    if scene.kind == "speaker":
        return _beside_the_speaker(scene, d)
    look, beat, f, long = d.of, scene.beat, scene.beat.facts, scene.end - scene.start
    chance = random.Random(scene.seed)
    text = main_text(scene, d)[:400]
    ground = look.other if scene.other else look.page
    dark = ink_on(ground) == "#FFFFFF"
    ink, quiet = ("#FFFFFF", "#AEB4BF") if dark else (INK, "#5A5F6A")
    middle = (0.4 if d.captions else 0.47) if d.tall else (0.43 if d.captions else 0.5)
    label = (0.58 if d.captions else 0.72) if d.tall else (0.6 if d.captions else 0.76)  # above the subtitles
    chart = "#7E8A9C" if dark else "#3F4C5C"
    marker = look.marker if dark == look.dark else (YELLOW if not dark else "#A8501C")
    page = Part("doc_page", {"color": ground, "color2": ("#59606C" if dark else "#B9B1A2") if scene.other else look.lines, "shape": d.pattern, "seed": scene.seed, "strength": 0.25 if dark else 0.5})
    at = {"x": 0.5, "y": middle}
    strong = seen_on(d.strong, ground)  # for words and thin lines on the page. A label has its own ground

    def when(n: int) -> float:
        """The moment of a word, in the scene. A little early, because a layer needs time to come."""
        return min(max(FIRST, beat.words[n].start - scene.start - 0.12), max(FIRST, long - 1.0))

    on = {} if ink_on(ground_of(scene, d)) == "#FFFFFF" else {"color": INK, "strength": 0.0}  # what is written on it

    def corner(rows: str, start: float = 0.3) -> Part:
        return Part("doc_year", {"text": rows, "color2": seen_on(d.strong, ground_of(scene, d)), "x": 0.07, "y": 0.1 if d.tall else 0.14, "size": 0.4} | on, start)

    source = [Part("doc_source", {"text": f"Source: {d.source}", "y": 0.985 if not d.tall else 0.93}, 0.5)] if d.source else []

    if scene.kind in ("map", "route"):
        way = "along" if scene.kind == "route" or ">" in text else "in" if not {h.place.name for h in f.places} <= scene.seen else chance.choice(("drift", "in", "out"))
        parts = [Part("doc_map", {"text": text, "way": way, "skin": look.map, "color": (land := d.land or d.accent or look.land), "color2": INK if look.map in ("light", "paper") else "#FFFFFF", "color3": d.strong if d.strong != land else "#FF4B3A"}, main=True)]
        if f.years:
            parts.append(corner(f.years[0].shown if f.years[0].date == f.years[0].shown else f"{f.years[0].shown}\n{f.years[0].date.rsplit(' ', 1)[0].rstrip(',')}", when(f.years[0].first)))
        if f.figures and long > 2.5:
            x = main_figure(f)
            parts.append(Part("doc_label", {"text": f"{shown_figure(x)}\n{_of(x, beat)}" if not f.route or x.unit not in SHORT_UNITS else shown_figure(x), "color2": d.strong, "size": 0.42, "x": 0.07, "y": label}, when(x.first)))
        elif f.people:
            name, n = f.people[0]
            parts.append(Part("doc_name", {"text": name, "color2": d.strong, "x": 0.07, "y": label + 0.03} | on, when(n)))
        return parts + source
    if scene.kind == "chapter":
        return [Part("doc_chapter", {"text": text, "color2": d.strong, "color": "#FFFFFF", "color3": look.page if look.dark else look.other, "x": 0.1, "y": middle + 0.03, "fade_out": 0.0, "speed": 0.8}, main=True)]
    if scene.kind == "headline":
        return [page, Part("doc_headline", {"text": text, "color3": YELLOW if look.marker != "#A9D1FF" else look.marker, "angle": chance.choice((-2.2, -1.4, 1.2, 1.8)), "amount": 0.45 if d.captions else 0.6}, FIRST, main=True)]
    if scene.kind == "quote":
        return [page, Part("doc_quote", {"text": text, "color": ink, "color2": marker, "color3": strong} | at, FIRST, main=True)]
    if scene.kind == "words":
        many = max(1, len(text.split()))
        each = (beat.words[min(many, len(beat.words)) - 1].start - beat.words[0].start) / max(1, many - 1)
        speed = min(1.0, max(0.0, (0.34 - each) / 0.26))
        return [page, Part("doc_words", {"text": text, "color": ink, "color2": marker, "speed": round(speed, 2), "size": 0.55 if many <= 9 else 0.42} | at, when(0), main=True)]
    if scene.kind == "number":
        first = main_figure(f).first if f.figures else 0
        return [page, Part("doc_number", {"text": text, "color": ink, "color2": strong, "color3": quiet} | at, when(first) if when(first) < min(1.2, 0.3 * long) else FIRST, main=True), *source, *_year_corner(f, corner, when)]
    if scene.kind == "share":
        shape = chance.choice(("dots", "people", "people", "squares")) if any(w in text.lower() for w in ("people", "families", "workers", "tao", "women", "men", "students", "children", "voters", "filipinos")) else chance.choice(("dots", "squares"))
        return [page, Part("doc_dots", {"text": text, "shape": shape, "color": "#4A515D" if dark else "#C3BDB0", "color2": strong, "color3": ink} | at, FIRST, main=True), *source]
    if scene.kind in ("columns", "line", "compare"):
        kind = {"columns": "doc_columns", "line": "doc_line", "compare": "doc_compare"}[scene.kind]
        colors = {"color": strong, "color2": quiet, "color3": ink} if scene.kind == "line" else {"color": chart, "color2": strong, "color3": ink}
        shape = {"shape": chance.choice(("circles", "squares", "circles", "bars")), "size": (0.3 if d.tall else 0.43) if d.captions else 0.6} if scene.kind == "compare" else {"size": 0.6 if d.captions else 0.72}
        return [page, Part(kind, {"text": text} | colors | shape | at, FIRST, main=True), *source]
    if scene.kind == "timeline":
        return [page, Part("doc_timeline", {"text": text, "color": ink, "color2": strong} | at, FIRST, main=True)]
    if scene.kind == "year":
        rows = text.split("\n")
        return [page, Part("doc_number", {"text": f"{rows[0]}\n{', '.join(rows[1:])}".strip(), "color": ink, "color2": strong, "color3": quiet, "size": 0.62} | at, FIRST, main=True)]
    if scene.kind == "portrait":
        far = {"x": 0.5, "y": middle - 0.04}
        return [page, Part("doc_portrait", {"text": text, "media_id": scene.picture, "color3": d.strong, "size": 0.62} | far, FIRST, main=True), *_year_corner(f, corner, when)]
    if scene.kind == "photo":
        return [page, Part("doc_photo", {"text": text, "media_id": scene.picture, "shape": d.print, "color2": d.strong, "angle": chance.choice((-2.0, -1.0, 1.0, 2.0)), "size": 0.7 if not d.square else 0.6} | at, FIRST, main=True), *_year_corner(f, corner, when), *source]
    if scene.kind == "things":
        rows = [r for r in text.split("\n") if r.strip()][:3]
        spots = {1: [(0.5, middle)], 2: [(0.32, middle - 0.1), (0.68, middle + 0.12)] if d.tall else [(0.3, middle), (0.7, middle)], 3: [(0.3, middle - 0.2), (0.7, middle - 0.02), (0.32, middle + 0.17)] if d.tall else [(0.2, middle), (0.5, middle), (0.8, middle)]}[max(1, len(rows))]
        parts, size = [page], {1: 0.62, 2: 0.42 if d.tall else 0.5, 3: 0.34 if d.tall else 0.36}[max(1, len(rows))]
        far = (0.2 + 0.75 * size) / 2  # half of it, as a share of the short side
        for n, (row, (x, y)) in enumerate(zip(rows, spots)):
            icon, _, name = row.partition(" ")
            start = when(f.things[n].first) if n < len(f.things) else 0.3 * n
            start = FIRST if n == 0 and start > 1.0 else start
            picture = scene.picture if n == 0 else ""
            parts.append(Part("doc_cut", {"text": icon, "media_id": picture, "color3": d.strong if n % 2 else (YELLOW if d.strong != YELLOW else RED), "size": size, "x": x, "y": y, "shape": "two" if d.print == "bw" else d.print, "angle": (-5.0, 4.0, -3.0)[n]}, start, main=len(rows) == 1))
            if name:
                low = y + far * (0.5625 if d.tall else 1.0) * 0.86
                parts.append(Part("doc_label", {"text": name, "color2": "#14171C" if not dark else d.strong, "size": 0.36, "x": min(0.7, max(0.05, x - (far if not d.tall else far) * (0.5625 if not d.tall else 1.0) * 0.7)), "y": min(0.92, low)}, start + 0.25))
        return parts
    if scene.kind == "list":
        rows = [r for r in text.split("\n") if r.strip()][:6]
        step = min(0.13 if not d.tall else 0.085, 0.62 / max(1, len(rows)))
        top = middle - step * (len(rows) - 1) / 2
        parts = [page]
        if title := _before_list(beat):
            parts.append(Part("doc_label", {"text": title, "color": ink, "color2": ground, "size": 0.5, "x": 0.1 if d.tall else 0.22, "y": round(top - step * 1.15, 3)}, FIRST))
        for n, row in enumerate(rows):
            said = beat.listed[n][1] - scene.start - 0.1 if n < len(beat.listed) else 0.5 * n
            parts.append(Part("doc_label", {"text": f"{n + 1}  {row}", "color2": d.strong if n == 0 else "#14171C" if not dark else "#2C323C", "size": 0.62 if len(rows) <= 4 else 0.5, "x": 0.1 if d.tall else 0.22, "y": round(top + n * step, 3)}, min(max(FIRST, said), max(FIRST, long - 0.8))))
        return parts
    if scene.kind == "boxes":
        return [page, Part("doc_boxes", {"text": text, "color3": d.strong, "color": "#FFFFFF"} | at, FIRST, main=True)]
    return [page]


def _before_list(beat: Beat) -> str:
    """ "Chinese merchants sold" stands above tea, silk and pottery."""
    first = next((n for n, w in enumerate(beat.words) if beat.listed and w.start >= beat.listed[0][1] - 0.1), 0)
    start = max((n + 1 for n in range(first) if beat.words[n].text.rstrip().endswith(END)), default=0)
    return gist(beat.words[start:first], 6) if first - start >= 2 else ""


def _year_corner(f: Facts, corner, when) -> list[Part]:
    return [corner(f.years[0].shown, when(f.years[0].first))] if f.years else []


def _beside_the_speaker(scene: Scene, d: Design) -> list[Part]:
    """Nothing covers the speaker: only a year, or a number in a label."""
    f, long, words = scene.beat.facts, scene.end - scene.start, scene.beat.words
    if long < 1.6 or scene.text == "-":
        return []
    at = lambda n: min(max(FIRST, words[n].start - scene.start - 0.12), long - 1.2)  # noqa: E731
    low = (0.6 if d.captions else 0.72) if d.tall else (0.62 if d.captions else 0.76)  # above the subtitles
    if f.figures and (x := main_figure(f)) and (x.value >= 10 or x.unit):
        return [Part("doc_label", {"text": f"{shown_figure(x)}\n{_of(x, scene.beat)}".strip(), "color2": d.strong, "size": 0.4, "x": 0.07, "y": low, "strength": 0.4}, at(x.first))]
    if f.years:
        place = next((h.place.name for h in f.places if not h.people), "")
        return [Part("doc_year", {"text": f"{f.years[0].shown}\n{place}".strip(), "color2": d.strong, "x": 0.07, "y": 0.1 if d.tall else 0.14, "size": 0.42}, at(f.years[0].first))]
    return []


SOUND_OF = {"map": "whoosh", "route": "whoosh", "chapter": "typing", "headline": "paper", "photo": "paper", "portrait": "paper", "quote": "paper", "things": "pop", "number": "tick", "share": "tick", "columns": "tick", "line": "tick", "compare": "tick", "timeline": "tick", "year": "hit", "list": "pop", "boxes": "pop"}


def sounds_of(scenes: Sequence[Scene]) -> list[tuple[str, float]]:
    """Which small sound comes when. Never two shortly after each other, and not with every scene."""
    done, last = [], ("", -9.0)
    for scene in scenes:
        name, at = SOUND_OF.get(scene.kind, ""), scene.start + (0.05 if scene.kind in ("map", "route", "photo", "headline") else 0.15)
        if name and at - last[1] >= 2.2 and (name != last[0] or at - last[1] >= 5):
            done.append((name, round(at, 3)))
            last = (name, at)
    return done


def replaced(scenes: Sequence[Scene], number: int, **changes) -> tuple[Scene, ...]:
    """One scene in another way. A new kind doesn't keep the words of the old one."""
    old = scenes[number]
    if "kind" in changes and changes["kind"] != old.kind:
        kind = changes["kind"]
        changes = {"text": "", "options": tuple(k for k in (old.kind, *old.options) if k != kind)} | changes
    return tuple(replace(old, **changes) if n == number else s for n, s in enumerate(scenes))


def icon_of(word: str) -> str:
    thing = find_thing(plain(word), sure=True)
    return thing[1] if thing else ""
