"""Auto Effects: zooms on important words, sound effects with them, music, and subtitles that leave faces free."""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from statistics import median

from ..analysis.result import FACE_STEP, Analysis, Word
from ..check.problems import over_faces
from ..genres.genre import CLEAN, Zooms
from ..plan.effects import music_at, set_layers, sound_at, zoom_at
from ..plan.schema import Agent, EditPlan, Format, MadeBy
from ..plan.timing import Arrangement, Placed, span
from ..project.model import MediaItem
from ..render.picture import layers_by_clip, shot_of
from .best import STRONG
from .cutter import has_speech
from .dress import GAP, STRONG as LOUD, Scare, _out, pace, peaks, strong_moments
from .speech import SMALL, SOUNDS, find_punchlines, plain

CALM, LIVELY = 4.5, 2.8  # seconds at least from one zoom to the next. A reel is lively
HOOK = 3.0  # seconds; something must happen in them
BEFORE, AFTER = 0.12, 0.45  # seconds around the word
SHORT, LONG = 0.9, 2.2  # seconds of a zoom
COMMON = SMALL | SOUNDS | {
    "you", "your", "he", "she", "they", "them", "his", "her", "its", "our", "us", "me", "be", "are", "was", "were", "been", "am", "do", "does", "did",
    "have", "has", "had", "will", "would", "can", "could", "should", "on", "at", "by", "from", "as", "or", "not", "no", "yes", "that", "these", "those",
    "there", "here", "then", "than", "just", "about", "into", "out", "up", "down", "all", "some", "any", "what", "when", "where", "who", "which", "how",
    "why", "because", "really", "going", "know", "think", "like", "get", "got", "one", "okay", "ok", "well", "also", "very", "don't", "it's", "i'm",
    "that's", "you're", "we're", "na", "pa", "ba", "po", "nga", "lang", "yan", "yun", "ito", "iyan", "iyon", "kayo", "tayo", "kami", "sila", "siya",
    "ikaw", "ka", "ko", "mo", "natin", "namin", "nila", "niya", "din", "rin", "naman", "may", "mayroon", "meron", "wala", "hindi", "oo", "kung", "kapag",
    "yong", "dito", "doon", "diyan", "ano", "sino", "saan", "isang", "o", "ni", "kay", "nung", "noong", "talaga", "gusto", "pwede", "parang",
}  # fmt: skip
AUTO = {"made_by": MadeBy.AUTO, "locked": False}
WITH_SOUND = {"impact": "hit", "flash": "hit", "burst": "hit", "lightning": "hit", "popper": "pop", "big_word": "pop", "zoom_burst": "move", "spin": "move"}  # effects
PAPER, CLOSE = "Goes with the paper", 0.4  # these sounds may follow each other after so many seconds


@dataclass(frozen=True)
class Song:
    """A file that can be the music. `begin` is where it really starts."""

    media_id: str
    duration: float
    begin: float = 0.0
    beats: tuple[float, ...] = ()


@dataclass(frozen=True)
class Effect:
    media_id: str
    duration: float
    kind: str = "move"  # "move" for a whoosh, "pop" for a small one, "hit" for a heavy one


@dataclass(frozen=True)
class Moment:
    clip: Placed
    word: Word
    score: float

    @property
    def at(self) -> float:
        return self.clip.to_out(max(self.word.start, self.clip.edit.start))


def important(order: Arrangement, found: dict[str, Analysis], punchlines: bool = False) -> list[Moment]:
    """The words that play, with how much weight they have. Small words are left out. `punchlines` makes those the most important."""
    done = []
    for media_id in dict.fromkeys(c.edit.media_id for c in order.clips):
        known = found.get(media_id)
        if not known or not has_speech(known):
            continue
        words = known.transcript.words
        counts = Counter(plain(w.text) for w in words)
        usual = median((w.end - w.start) / max(1, len(plain(w.text))) for w in words)
        clips = [c for c in order.clips if c.edit.media_id == media_id]
        jokes = {words[last].start for _, last in find_punchlines(words)} if punchlines else ()
        for before, word, after in zip([None, *words], words, [*words[1:], None]):
            text = plain(word.text)
            if not text or text in COMMON:
                continue
            slow = (word.end - word.start) / len(text) > usual * 1.35 and word.end - word.start > 0.25  # said with weight
            score = (
                1.0 * any(c.isdigit() for c in text) + 0.8 * (text in STRONG) + 0.4 * word.text.rstrip().endswith("!") + 0.3 * slow
                + 0.15 * (len(text) >= 5) + 0.15 * (len(text) >= 8) + 0.2 * (counts[text] == 1)
                + 2 * (word.start in jokes) + 0.2 * (after is None or after.start - word.end > 0.3) + 0.15 * (before is not None and word.start - before.end > 0.3)
            )  # fmt: skip
            middle = (word.start + word.end) / 2
            done += [Moment(c, word, score) for c in clips if c.edit.start <= middle < c.edit.end]
    return sorted(done, key=lambda m: m.at)


def add_zooms(plan: EditPlan, media: dict[str, MediaItem], found: dict[str, Analysis], shape: Format, lively: bool,
              style: Zooms = CLEAN.zooms, ending: float = 1, punchlines: bool = False) -> EditPlan:  # fmt: skip
    """Never close to another strong effect, and not where a graphic is."""
    order = Arrangement(plan)
    covered = [s for l in plan.layers if l.type == "graphic" and l.enabled and (s := span(l, order))]
    every = max(GAP, style.every * LIVELY / CALM) if lively else style.every
    strength = max(style.strength, min(1.5, 1 + (style.strength - 1) * 0.25 / 0.18)) if lively else style.strength
    slower, busy = pace(ending, order.length), strong_moments(plan)
    taken = [s[0] for l in plan.layers if l.type == "zoom" and l.enabled and (s := span(l, order))]
    moments = [m for m in important(order, found, punchlines) if media[m.clip.edit.media_id].kind == "video"]
    chosen: list[float] = []

    def free(at: float) -> bool:
        gap = max(GAP, every * slower(at))
        if any(a - SHORT < at < b + 0.1 for a, b in covered):
            return False
        return all(abs(at - t) >= gap for t in (*taken, *chosen)) and all(abs(at - t) >= GAP for t in busy)

    if style.words and moments:
        picked: list[Moment] = []

        def choose(from_these: Sequence[Moment], least: float) -> None:
            for moment in sorted(from_these, key=lambda m: -m.score):
                if moment.score >= least and free(moment.at):
                    picked.append(moment)
                    chosen.append(moment.at)

        if lively and not any(t < HOOK for t in (*taken, *(a for a, _ in covered))):
            choose([max(first, key=lambda m: m.score)] if (first := [m for m in moments if m.at < HOOK - 0.5]) else [], 0)
        choose(moments, 0.5)
        for moment in sorted(picked, key=lambda m: m.at):
            plan = _word_zoom(plan, moment, round(strength, 3), media, found, shape)
    if style.action:
        plan = _action_zooms(plan, media, found, shape, {m.clip.id for m in moments}, round(strength, 3), free, chosen)
    if style.slow == "always" or style.slow == "without_speech" and not moments:
        plan = _slow_zooms(plan, media, found, shape, every, style.slow_strength, covered)
    return plan


def _word_zoom(plan: EditPlan, moment: Moment, strength: float, media, found, shape: Format) -> EditPlan:
    start = max(moment.clip.at, moment.at - BEFORE)
    end = min(moment.clip.until, max(moment.clip.to_out(min(moment.word.end, moment.clip.edit.end)) + AFTER, start + SHORT), start + LONG)
    if moment.clip.until - end < 0.5:  # no flash of the wide picture before the next cut
        end = moment.clip.until
    if start - moment.clip.at < 0.35:
        start = moment.clip.at
    x, y = focus(plan, moment.clip, moment.word.start, media, found, shape)
    said = moment.word.text.strip().strip(".,!?…“”\"")
    settings = {"style": "punch", "strength": strength, "focus_x": x, "focus_y": y}
    return _with_zoom(plan, start, end - start, settings, f"“{said[:60]}” is an important word")


def _action_zooms(plan: EditPlan, media, found, shape: Format, talking: set[str], strength: float, free, chosen: list[float]) -> EditPlan:
    """Where nobody talks: a quick zoom at the liveliest moments."""
    lively = [(much, moment, clip) for clip in Arrangement(plan).clips if clip.id not in talking and media[clip.edit.media_id].kind == "video"
              for moment, much in peaks(found.get(clip.edit.media_id), clip.edit.start, clip.edit.end - 0.3, 1.3)]  # fmt: skip
    for _, moment, clip in sorted(lively, key=lambda m: -m[0]):
        at = clip.to_out(moment)
        if free(at):
            chosen.append(at)
            start = clip.at if at - clip.at < 0.35 else at
            end = min(clip.until, start + SHORT)
            x, y = focus(plan, clip, moment, media, found, shape)
            settings = {"style": "punch", "strength": strength, "focus_x": x, "focus_y": y}
            plan = _with_zoom(plan, start, (clip.until if clip.until - end < 0.5 else end) - start, settings, "The most happens here")
    return plan


def _slow_zooms(plan: EditPlan, media, found, shape: Format, gap: float, strength: float, covered: Sequence[tuple[float, float]] = ()) -> EditPlan:
    """Slowly closer in every second long clip."""
    last, turn = -10.0, 0
    for clip in Arrangement(plan).clips:
        if clip.length < 2.5 or media[clip.edit.media_id].kind != "video" or clip.at - last < gap or any(a < clip.until and clip.at < b for a, b in covered):
            continue
        turn += 1
        if turn % 2:
            x, y = focus(plan, clip, (clip.edit.start + clip.edit.end) / 2, media, found, shape)
            plan = _with_zoom(plan, clip.at, min(clip.length, 8.0), {"style": "push", "strength": strength, "focus_x": x, "focus_y": y}, "A slow zoom keeps a long shot alive")
            last = clip.at
    return plan


def _with_zoom(plan: EditPlan, at: float, long: float, settings: dict, reason: str) -> EditPlan:
    made = zoom_at(plan, at, long, settings, agent=Agent.EFFECTS, reason=reason, **AUTO)
    return made[0] if made else plan


def focus(plan: EditPlan, clip: Placed, moment: float, media: dict[str, MediaItem], found: dict[str, Analysis], shape: Format) -> tuple[float, float]:
    """The face, or else a little above the middle: that is where things usually are."""
    known = found.get(clip.edit.media_id)
    if known and known.faces:
        step = min(len(known.faces) - 1, int(moment / FACE_STEP))
        near = next((known.faces[n] for n in (step, step + 1, step - 1, step + 2, step - 2) if 0 <= n < len(known.faces) and known.faces[n]), ())
        if near:
            order = Arrangement(plan)
            still = [l for l in layers_by_clip(order).get(clip.id, []) if l.type != "zoom"]
            shot = shot_of(order.clip(clip.id), media[clip.edit.media_id], shape, {clip.id: still}, False)
            places = [shot.seen(f.x + f.w / 2, f.y + f.h / 2, moment) for f in near]
            x, y = min(places, key=lambda p: abs(p[0] / shape.width - 0.5))
            if 0 <= x <= shape.width and 0 <= y <= shape.height:
                return round(min(0.9, max(0.1, x / shape.width)), 3), round(min(0.9, max(0.1, y / shape.height)), 3)
    return 0.5, 0.45


def add_sounds(plan: EditPlan, effects: Sequence[Effect], volume: float = 0.35, every: float = CALM, scare: Scare | None = None) -> EditPlan:
    """A small sound with the zooms and transitions that were made now, but not with all of them."""
    order = Arrangement(plan)
    if not effects:
        return plan
    mine = [(l, s[0]) for l in plan.layers if l.enabled and l.made_by == MadeBy.AUTO and l.type in ("zoom", "transition") and (s := span(l, order))]
    events = [(at, "move" if l.settings.style == "push" else "hit" if at < HOOK else "pop", "Goes with the zoom") for l, at in mine if l.type == "zoom"]
    events += [(at, "hit" if l.settings.kind in ("fade_white", "flash", "shake") else "move", "Goes with the transition") for l, at in mine if l.type == "transition" and l.settings.kind in LOUD]
    events += [(s[0], WITH_SOUND[l.settings.kind], "Goes with the effect") for l in plan.layers if l.enabled and l.made_by == MadeBy.AUTO and l.type == "effect" and l.clip_id and l.settings.kind in WITH_SOUND and (s := span(l, order))]
    pages = [(l, s[0]) for l in plan.layers if l.enabled and l.made_by == MadeBy.AUTO and l.type == "graphic" and (s := span(l, order))]
    events += [(at, "move", PAPER) for _, at in pages] + [(at + t.at, "pop", PAPER) for l, at in pages for t in l.settings.texts]
    events += [(s[0], "pop", "Goes with the picture") for l in plan.layers if l.enabled and l.made_by == MadeBy.AUTO and l.type == "overlay" and l.settings.enter != "fade" and (s := span(l, order))]
    fright = _out(plan, scare) if scare else None
    last, used = -10.0, Counter()
    for at, kind, why in sorted([*events, *([(fright, "hit", "The scare")] if fright is not None else [])]):
        scary = why == "The scare"
        fitting = [e for e in effects if e.kind == kind] or list(effects)
        if at - last < (CLOSE if why == PAPER else every) and not scary or fright is not None and not scary and abs(at - fright) < GAP:
            continue
        effect = min(fitting, key=lambda e: used[e.media_id])  # each one in turn
        used[effect.media_id] += 1
        made = sound_at(plan, effect.media_id, at, min(3.0, effect.duration), min(1.0, volume * 1.4) if scary else volume, agent=Agent.SOUND, reason=why, **AUTO)
        if made:
            plan, last = made[0], at
    return plan


def add_music(plan: EditPlan, song: Song, volume: float = 0.3, duck: float = 0.6) -> EditPlan:
    """Under the whole video. A short song starts again."""
    length, at = Arrangement(plan).length, 0.0
    begin = min(song.begin, max(0.0, song.duration - 1))
    while length - at > 0.3 and song.duration - begin > 0.5:
        plan, new = music_at(plan, song.media_id, at, song.duration - begin, agent=Agent.SOUND, reason="Music under the video", **AUTO)
        plan = plan.changed(layers=tuple(
            l.model_copy(update={"settings": l.settings.model_copy(update={"source_start": begin, "volume": volume, "duck": duck})}) if l.id == new else l for l in plan.layers
        ))  # fmt: skip
        at += song.duration - begin - 0.5  # the two overlap while one fades into the other
    return plan


def free_faces(plan: EditPlan, media: dict[str, MediaItem], found: dict[str, Analysis], shape: Format) -> EditPlan:
    """Moves all subtitles that nobody placed by hand to a height where they don't cover a face."""
    captions = [l for l in plan.layers if l.type == "caption" and not l.locked]
    if not captions or not any(f and f.faces for f in found.values()):
        return plan
    tall, now = shape.height > shape.width, captions[0].settings.y

    def covered(y: float) -> int:
        moved = plan if y == now else _raised(plan, captions, y)
        return sum(len(p.ids) for p in over_faces(moved, media, found, shape))

    few = len(captions) * 0.05
    if covered(now) <= few:
        return plan
    places = {y: covered(y) for y in (now, *((0.72, 0.78, 0.6, 0.16) if tall else (0.86, 0.9, 0.12)))}
    best = min(places, key=lambda y: (max(few, places[y]), abs(y - now)))
    return _raised(plan, captions, best)


def _raised(plan: EditPlan, captions: list, y: float) -> EditPlan:
    return set_layers(plan, [c.id for c in captions], {"y": y}, agent=Agent.SUBTITLE, **AUTO)
