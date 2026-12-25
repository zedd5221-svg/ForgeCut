"""Auto Effects: zooms on important words, sound effects with them, music, and subtitles that leave faces free."""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from statistics import median

from ..analysis.result import FACE_STEP, Analysis, Word
from ..check.problems import over_faces
from ..plan.effects import music_at, set_layers, sound_at, zoom_at
from ..plan.schema import Agent, EditPlan, Format, MadeBy
from ..plan.timing import Arrangement, Placed, span
from ..project.model import MediaItem
from ..render.picture import layers_by_clip, shot_of
from .best import STRONG
from .cutter import has_speech
from .speech import SMALL, SOUNDS, plain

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


def important(order: Arrangement, found: dict[str, Analysis]) -> list[Moment]:
    """The words that play, with how much weight they have. Small words are left out."""
    done = []
    for media_id in dict.fromkeys(c.edit.media_id for c in order.clips):
        known = found.get(media_id)
        if not known or not has_speech(known):
            continue
        words = known.transcript.words
        counts = Counter(plain(w.text) for w in words)
        usual = median((w.end - w.start) / max(1, len(plain(w.text))) for w in words)
        clips = [c for c in order.clips if c.edit.media_id == media_id]
        for before, word, after in zip([None, *words], words, [*words[1:], None]):
            text = plain(word.text)
            if not text or text in COMMON:
                continue
            slow = (word.end - word.start) / len(text) > usual * 1.35 and word.end - word.start > 0.25  # said with weight
            score = (
                1.0 * any(c.isdigit() for c in text) + 0.8 * (text in STRONG) + 0.4 * word.text.rstrip().endswith("!") + 0.3 * slow
                + 0.15 * (len(text) >= 5) + 0.15 * (len(text) >= 8) + 0.2 * (counts[text] == 1)
                + 0.2 * (after is None or after.start - word.end > 0.3) + 0.15 * (before is not None and word.start - before.end > 0.3)
            )  # fmt: skip
            middle = (word.start + word.end) / 2
            done += [Moment(c, word, score) for c in clips if c.edit.start <= middle < c.edit.end]
    return sorted(done, key=lambda m: m.at)


def add_zooms(plan: EditPlan, media: dict[str, MediaItem], found: dict[str, Analysis], shape: Format, lively: bool) -> EditPlan:
    order, gap = Arrangement(plan), LIVELY if lively else CALM
    taken = [s[0] for l in plan.layers if l.type == "zoom" and l.enabled and (s := span(l, order))]
    moments = [m for m in important(order, found) if media[m.clip.edit.media_id].kind == "video"]
    if not moments:
        return _slow_zooms(plan, media, found, shape, gap)
    chosen = []

    def choose(from_these: Sequence[Moment], least: float) -> None:
        for moment in sorted(from_these, key=lambda m: -m.score):
            if moment.score >= least and all(abs(moment.at - other) >= gap for other in (*taken, *(m.at for m in chosen))):
                chosen.append(moment)

    if lively and not any(t < HOOK for t in taken):
        choose([max(first, key=lambda m: m.score)] if (first := [m for m in moments if m.at < HOOK - 0.5]) else [], 0)
    choose(moments, 0.5)
    for moment in sorted(chosen, key=lambda m: m.at):
        start = max(moment.clip.at, moment.at - BEFORE)
        end = min(moment.clip.until, max(moment.clip.to_out(min(moment.word.end, moment.clip.edit.end)) + AFTER, start + SHORT), start + LONG)
        if moment.clip.until - end < 0.5:  # no flash of the wide picture before the next cut
            end = moment.clip.until
        if start - moment.clip.at < 0.35:
            start = moment.clip.at
        x, y = focus(plan, moment.clip, moment.word.start, media, found, shape)
        said = moment.word.text.strip().strip(".,!?…“”\"")
        settings = {"style": "punch", "strength": 1.25 if lively else 1.18, "focus_x": x, "focus_y": y}
        plan = _with_zoom(plan, start, end - start, settings, f"“{said[:60]}” is an important word")
    return plan


def _slow_zooms(plan: EditPlan, media, found, shape: Format, gap: float) -> EditPlan:
    """Without speech: slowly closer in every second long clip."""
    last, turn = -10.0, 0
    for clip in Arrangement(plan).clips:
        if clip.length < 2.5 or media[clip.edit.media_id].kind != "video" or clip.at - last < gap:
            continue
        turn += 1
        if turn % 2:
            x, y = focus(plan, clip, (clip.edit.start + clip.edit.end) / 2, media, found, shape)
            plan = _with_zoom(plan, clip.at, min(clip.length, 8.0), {"style": "push", "strength": 1.12, "focus_x": x, "focus_y": y}, "A slow zoom keeps a long shot alive")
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


def add_sounds(plan: EditPlan, effects: Sequence[Effect]) -> EditPlan:
    """A small sound with the zooms that were made now, but not with all of them."""
    order = Arrangement(plan)
    if not effects:
        return plan
    zooms = sorted((s[0], l.settings.style) for l in plan.layers if l.type == "zoom" and l.enabled and l.made_by == MadeBy.AUTO and (s := span(l, order)))
    last, used = -10.0, Counter()
    for at, style in zooms:
        fitting = [e for e in effects if e.kind == ("move" if style == "push" else "hit" if at < HOOK else "pop")] or list(effects)
        if at - last < CALM:
            continue
        effect = min(fitting, key=lambda e: used[e.media_id])  # each one in turn
        used[effect.media_id] += 1
        made = sound_at(plan, effect.media_id, at, min(3.0, effect.duration), 0.35, agent=Agent.SOUND, reason="Goes with the zoom", **AUTO)
        if made:
            plan, last = made[0], at
    return plan


def add_music(plan: EditPlan, song: Song) -> EditPlan:
    """Under the whole video. A short song starts again."""
    length, at = Arrangement(plan).length, 0.0
    begin = min(song.begin, max(0.0, song.duration - 1))
    while length - at > 0.3 and song.duration - begin > 0.5:
        plan, new = music_at(plan, song.media_id, at, song.duration - begin, agent=Agent.SOUND, reason="Music under the video", **AUTO)
        plan = plan.changed(layers=tuple(
            l.model_copy(update={"settings": l.settings.model_copy(update={"source_start": begin})}) if l.id == new else l for l in plan.layers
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
