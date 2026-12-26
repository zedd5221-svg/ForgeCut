"""Makes a coding edit of a song: which part of it, how it looks, and what is typed.

The seed decides everything that the user didn't choose, with an ear for the song: a slow and sad one gets other colors
and another camera than a fast and happy one. `before` are the designs that were made last, so the next one is always
another one."""

import random
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from ..analysis.lyrics import plain
from ..analysis.result import ENERGY_STEP, Analysis, Line
from ..plan.schema import WHOLE, Clip, ClipSettings, CodeLine, CodeSong, EditPlan, Effect, EffectSettings, Format, Music, MusicSettings, SungWord
from ..plan.timing import Arrangement
from .camera import STYLES
from .languages import LANGUAGES
from .themes import THEMES, three
from .write import GAP, LOST, by_beat, phrases, write

KIND = "coding"
SHAPES = {"9:16": (1080, 1920), "16:9": (1920, 1080), "1:1": (1080, 1080), "4:5": (1080, 1350)}
BACKS = ("black", "haze", "dust", "grid", "rain")
GLAD = {"love", "happy", "dance", "party", "sun", "summer", "smile", "free", "alive", "gold", "beautiful", "baby", "kiss", "shine", "mahal", "saya", "sayaw", "ganda", "ngiti"}
SAD_COLORS, GLAD_COLORS = ("ice", "ocean", "white", "red", "rose", "neon"), ("candy", "sunset", "lime", "vapor", "neon", "amber")
CALM_CAMERAS, FAST_CAMERAS = ("drift", "follow", "dive"), ("snap", "swing", "follow", "dive")
OVER = 0.72  # how dark a video below the code gets
TAIL = 1.4  # seconds after the last word
LAST = 6  # designs that are remembered


@dataclass(frozen=True)
class Sung:
    """What is known about a song. Times are seconds in its file."""

    media_id: str
    duration: float
    lines: tuple[tuple[SungWord, ...], ...] = ()
    beats: tuple[float, ...] = ()
    energy: tuple[float, ...] = ()  # for every ENERGY_STEP

    def strength(self, start: float, end: float) -> float:
        here = self.energy[int(start / ENERGY_STEP) : max(int(start / ENERGY_STEP) + 1, int(end / ENERGY_STEP))]
        return sum(here) / len(here) if here else 0.5

    @property
    def gap(self) -> float:
        """Seconds between two beats."""
        gaps = sorted(b - a for a, b in zip(self.beats, self.beats[1:]))
        return gaps[len(gaps) // 2] if gaps else 0.5


@dataclass(frozen=True)
class Design:
    language: str
    skin: str
    way: str
    shape: str  # what is behind the code


@dataclass(frozen=True)
class Wishes:
    """What the user chose. Empty or None: chance decides."""

    begin: float = 0.0
    end: float = 0.0
    language: str = ""
    skin: str = ""
    way: str = ""
    shape: str = ""
    font: str = "Cascadia Code"
    title: str = ""
    maker: str = ""
    extras: float = 0.55  # how often the editor shows an error, a menu and so on
    fill: bool = True  # code on the beat where nobody sings
    size: float | None = None
    amount: float | None = None
    strength: float | None = None
    speed: float | None = None
    blur: float | None = None
    colors: tuple[str, str, str] | None = None  # with the skin "own"


def words_of(lines: Iterable[Line]) -> tuple[tuple[SungWord, ...], ...]:
    """From what the analysis found."""
    done = []
    for line in lines:
        words = tuple(SungWord(text=w.text.strip()[:60], start=w.start, end=max(w.end, w.start + 0.02)) for w in line.words if w.text.strip())
        if words:
            done.append(words)
    return tuple(done)


def sung_in(media_id: str, duration: float, found: Analysis | None) -> Sung:
    text = found and (found.lyrics or found.sung)
    return Sung(media_id, duration, words_of(text.lines) if text else (), (found.beats or ()) if found else (), (found.energy or ()) if found else ())


def title_of(name: str) -> str:
    """The name of a song from the name of its file, such as "01 Someone - My Song (Official Video)"."""
    name = re.sub(r"[\[(][^\])]*[\])]", " ", name.replace("_", " "))
    name = re.sub(r"\b(official|lyrics?|video|audio|hd|hq|4k|mv|visualizer)\b", " ", name, flags=re.IGNORECASE)
    parts = [p.strip(" .-") for p in re.split(r"\s[-–—|]\s", name) if p.strip(" .-")]
    title = re.sub(r"^\d{1,3}[ .)-]+(?=\D)", "", parts[-1] if parts else name.strip())
    return " ".join(title.split())[:80] or "song"


# Which part


def best_part(song: Sung, long: float) -> tuple[float, float]:
    """The strongest seconds of a song: loud, sung, and words that come again. It starts with a line and ends after one."""
    if song.duration <= long * 1.15:
        return 0.0, song.duration
    starts = [line[0].start for line in song.lines] or [b for b in song.beats[::4]] or [0.0]
    seen: dict[str, int] = {}
    for line in song.lines:
        key = " ".join(plain(w.text) for w in line)
        seen[key] = seen.get(key, 0) + 1

    def worth(start: float) -> float:
        end = start + long
        mine = [line for line in song.lines if start - 0.05 <= line[0].start < end]
        words = sum(len(line) for line in mine)
        again = sum(1 for line in mine if len(line) > 2 and seen[" ".join(plain(w.text) for w in line)] > 1) / max(1, len(mine))
        return 1.2 * song.strength(start, end) + 0.5 * min(1.0, words / (long * 1.8)) + 0.5 * again - 0.05 * start / song.duration

    able = [s for s in starts if s + long * 0.8 <= song.duration] or [0.0]
    start = max(able, key=worth)
    return snapped(song, start - 0.6, start - 0.6 + long)


def snapped(song: Sung, begin: float, end: float) -> tuple[float, float]:
    """The same part, but no line is cut in the middle at its end."""
    begin, end = max(0.0, begin), min(song.duration, end)
    ends = [line[-1].end for line in song.lines if begin < line[-1].end <= end - 0.4]
    if ends and end - ends[-1] < 6 and end < song.duration - 0.05:
        following = next((line[0].start for line in song.lines if line[0].start > ends[-1]), song.duration)
        end = min(end, max(ends[-1] + 0.3, min(ends[-1] + TAIL, following)))
    return round(begin, 3), round(max(end, begin + 1), 3)


# How it looks and what is typed


def design(song: Sung, wishes: Wishes, chance: random.Random, before: Sequence[Design] = ()) -> Design:
    """What the user chose stays. The rest is different from the last ones."""
    here = [w for line in song.lines for w in line if wishes.begin <= w.start < wishes.end]
    said = [plain(w.text) for w in here]
    sad, glad = sum(w in LOST for w in said), sum(w in GLAD for w in said)
    fast = song.gap < 0.52 and song.strength(wishes.begin, wishes.end) > 0.55

    def pick(chosen: str, able: Iterable[str], name: str, back: int, liked: Sequence[str] = ()) -> str:
        if chosen:
            return chosen
        able = list(able)
        used = {getattr(d, name) for d in before[-back:]}
        left = [a for a in able if a not in used] or able
        return chance.choices(left, [2.2 if a in liked else 1.0 for a in left])[0]

    return Design(
        pick(wishes.language, LANGUAGES, "language", 5),
        pick(wishes.skin, THEMES, "skin", 5, SAD_COLORS if sad > glad else GLAD_COLORS if glad > sad else ()),
        pick(wishes.way, [w for w in STYLES if w != "flat"], "way", 2, FAST_CAMERAS if fast else CALM_CAMERAS),
        pick(wishes.shape, BACKS, "shape", 2, ("haze", "black")),
    )


def made(song: Sung, wishes: Wishes, seed: int, before: Sequence[Design] = ()) -> EffectSettings:
    """The whole edit. The same seed, wishes and `before` give the same one."""
    chance = random.Random(f"coding {seed}")
    look = design(song, wishes, chance, before)
    strong = song.strength(wishes.begin, wishes.end or song.duration)

    def value(chosen: float | None, low: float, high: float) -> float:
        return round(chosen if chosen is not None else chance.uniform(low, high), 2)

    return EffectSettings(
        kind=KIND, code=code_of(song, wishes, look.language, seed % 10000), seed=seed % 10000, font=wishes.font, skin=look.skin, way=look.way, shape=look.shape, x=1.0,
        size=value(wishes.size, 0.4, 0.62), amount=value(wishes.amount, 0.45, 0.78), strength=value(wishes.strength, 0.45, 0.68), speed=value(wishes.speed, 0.25 + 0.3 * strong, 0.45 + 0.35 * strong),
        blur=value(wishes.blur, 0.38, 0.62), **dict(zip(("color", "color2", "color3"), wishes.colors or three(THEMES.get(look.skin, THEMES["neon"])))),
    )  # fmt: skip


def code_of(song: Sung, wishes: Wishes, language: str, seed: int) -> CodeSong:
    """What is typed. The same seed writes the same lines again, as long as the words are the same."""
    begin, end = wishes.begin, wishes.end or song.duration
    lines = tuple(written(song, wishes, language, random.Random(f"code {seed}")))
    return CodeSong(media_id=song.media_id, begin=begin, end=end, lines=lines, language=language, title=wishes.title[:80], maker=wishes.maker[:60], **_beat(song, begin, end))


def _beat(song: Sung, begin: float, end: float) -> dict:
    beats = [b for b in song.beats if begin - 0.5 <= b <= end + 0.5]
    strong = [song.strength(b, b + 0.2) for b in beats]
    top = max(strong, default=1) or 1
    return {"beats": tuple(round(b, 3) for b in beats), "power": tuple(round(min(1.0, s / top), 2) for s in strong)}


def written(song: Sung, wishes: Wishes, language: str, chance: random.Random) -> list[CodeLine]:
    """What is typed: the words that are sung in this part, and code on the beat where nobody sings."""
    begin, end = wishes.begin, wishes.end or song.duration
    until = end if end > song.duration - 0.05 else end - 0.32  # a word that is hardly heard is not typed
    inside = [tuple(w for w in line if begin - 0.02 <= w.start < until) for line in song.lines]
    parts = phrases([line for line in inside if line])
    if wishes.fill:
        beats = song.beats or tuple(begin + 0.5 * n for n in range(int((end - begin) * 2) + 1)) if not parts else song.beats
        edges = [(begin + (0.3 if not parts else 2.6), None), *((p.start, p.end) for p in parts), (end - 0.8, None)]
        for (a, b), (c, _) in zip(edges, edges[1:]):
            start = a if b is None else b + 0.5
            if c - start > (GAP if parts else 1.0):
                parts = [*parts, *by_beat(beats, start, c - 0.5, chance)]
        parts.sort(key=lambda p: p.start)
    return write(parts, language, chance, wishes.extras, wishes.title, wishes.maker, begin)


def remembered(before: Sequence[Design], settings: EffectSettings) -> list[Design]:
    return [*before, Design(settings.code.language, settings.skin, settings.way, settings.shape)][-LAST:]


# Into the edit


def song_edit(plan: EditPlan, media_id: str) -> Effect | None:
    """The coding edit of this song that is there already."""
    return next((l for l in plan.layers if l.type == "effect" and l.settings.code and l.settings.code.media_id == media_id), None)


def put(plan: EditPlan, settings: EffectSettings, place: str = "new", shape: Format | None = None) -> tuple[EditPlan, str]:
    """`place` is "new" for a video of its own, "end" for after the video that is there, and "over" for over it, with the
    song as its music. Gives the plan, and the id of the effect."""
    code = settings.code
    long = code.end - code.begin
    clip = Clip(media_id=code.media_id, start=code.begin, end=code.end, settings=ClipSettings(fade_in=0.02 if code.begin < 0.05 else 0.25, fade_out=0.8))
    if place == "over" and Arrangement(plan).clips:
        settings = settings.model_copy(update={"x": OVER, "shape": "black"})
        song = Music(start=0, end=long, locked=True, settings=MusicSettings(media_id=code.media_id, source_start=code.begin, volume=0.9, duck=0, fade_in=0.2, fade_out=1.0))
        effect = Effect(start=0, end=WHOLE, settings=settings, locked=True)
        return plan.changed(layers=(*plan.layers, song, effect)), effect.id
    effect = Effect(start=0, end=WHOLE, settings=settings, locked=True)
    if place == "end" and Arrangement(plan).clips:
        return plan.changed(video=(*plan.video, clip), layers=(*plan.layers, effect)), effect.id
    return EditPlan(format=shape, video=(clip,), layers=(effect,), tracks=plan.tracks), effect.id


def changed(plan: EditPlan, effect_id: str, settings: EffectSettings, shape: Format | None = None) -> EditPlan:
    """Another version of a coding edit that is in the plan. When it has another part of the song, the song goes with it."""
    old = next(l for l in plan.layers if l.id == effect_id)
    was, now = old.settings.code, settings.code
    video, layers = plan.video, [l if l.id != effect_id else l.model_copy(update={"settings": settings}) for l in plan.layers]
    if (was.begin, was.end, was.media_id) != (now.begin, now.end, now.media_id):
        first = next((c.edit for c in Arrangement(plan).clips if c.edit.media_id == was.media_id), None)
        if first is not None:
            new = Clip(id=first.id, media_id=now.media_id, start=now.begin, end=now.end, settings=first.settings) if first.type == "clip" else Clip(media_id=now.media_id, start=now.begin, end=now.end)
            gone = {e.id for e in video if e.media_id == was.media_id and e.id != new.id}
            video = tuple(new if e.id == first.id else e for e in video if e.id == first.id or e.media_id != was.media_id)
            layers = [l for l in layers if l.clip_id not in gone and (l.clip_id != first.id or l.type not in ("caption", "zoom"))]
        else:
            layers = [
                l.model_copy(update={"end": l.start + now.end - now.begin, "settings": l.settings.model_copy(update={"media_id": now.media_id, "source_start": now.begin})}) if l.type == "music" and l.settings.media_id == was.media_id else l
                for l in layers
            ]  # fmt: skip
    return plan.changed(video=video, layers=tuple(layers), **({"format": shape} if shape else {}))


def with_lines(settings: EffectSettings, lines: Sequence[CodeLine]) -> EffectSettings:
    return settings.model_copy(update={"code": settings.code.model_copy(update={"lines": tuple(lines)})})


def retimed(lines: Sequence[CodeLine], number: int, start: float) -> list[CodeLine]:
    """One line starts at another moment. Its words move with it, and stay between the lines around it."""
    line = lines[number]
    if not line.words:
        return list(lines)
    low = max((l.words[-1].start + 0.05 for l in lines[:number] if l.words), default=0.0)
    high = min((l.words[0].start for l in lines[number + 1 :] if l.words), default=WHOLE)
    first, last = line.words[0].start, line.words[-1].end
    start = max(low, min(start, high - 0.1))
    squeeze = min(1.0, max(0.05, high - start) / max(0.05, last - first))
    words = tuple(w.model_copy(update={"start": round(start + (w.start - first) * squeeze, 3), "end": round(start + (w.end - first) * squeeze, 3)}) for w in line.words)
    return [l.model_copy(update={"words": words}) if n == number else l for n, l in enumerate(lines)]
