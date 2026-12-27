"""Auto Edit: turns what the analysis found into a new edit plan.

It is plain calculation without files or a window, so the same input always gives the
same edits.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

from ..analysis.result import Analysis
from ..captions.look import look_for, look_of, style_of
from ..captions.shown import shown_captions
from ..plan.layers import settle
from ..genres.genre import CLEAN, Genre
from ..plan.effects import set_cleanup, set_layers, with_shape
from ..plan.brand import apart, together
from ..plan.schema import TRACK_OF, WHOLE, Agent, CaptionSettings, CleanupSettings, Clip, ClipSettings, Cut, CutSettings, EditPlan, GenreUse, Kept, LayerEdit, MadeBy
from ..plan.timing import Arrangement, format_of, pages_of, passage_of, plays
from ..project.model import MediaItem
from .beat import beats_in, on_the_beat
from .best import Piece, fit_length, hook
from .cutter import Pace, Removal, find_removals
from .dress import Scare, add_colors, add_transitions, around, find_scare, important_captions, jump_to, show_scare, slow_down, unslowed
from .effects import Effect, Song, add_music, add_sounds, add_zooms, free_faces, important
from .folders import kind_of
from .fx import add_fx
from .graphics import add_graphics, open_close
from .overlays import Own, add_overlays
from .reframe import format_for, paths_for, with_bars
from .subtitles import make_captions

if TYPE_CHECKING:
    from ..extras.brand import Kit

TARGETS = (15, 30, 60, 90)
FITTED = "Outside the best"  # how the reason of a cut starts that was made to fit a length
Fits = Callable[[list[str], CaptionSettings, int, int], bool]


@dataclass(frozen=True)
class Options:
    cut: bool = True
    strength: str = "normal"
    target: int | None = None  # seconds; None keeps the full length
    subtitles: bool = True
    style: str = "highlight"
    keep_manual: bool = True  # False starts over from the original files
    shape: str = "same"  # as it is, or "original", "reel", "cinema" (16:9) or "wide" (2.39:1 with black bars)
    zooms: bool = False
    transitions: bool = False
    graphics: bool = False
    overlays: bool = False
    video_effects: bool = False
    colors: bool = False
    cleanup: bool = False
    music: Song | None = None
    effects: tuple[Effect, ...] = ()  # sounds that go with the zooms
    own: tuple[Own, ...] = ()  # the pictures and clips of the user, for the overlays
    genre: Genre | None = None  # the feeling. None is like Clean, and doesn't change what the edit remembers
    use: GenreUse | None = None  # how the edit remembers it
    words: Callable[[dict, bool], dict] | None = None  # the exact look of the subtitles, from a style template: gets the look and whether the video is tall
    cleaning: CleanupSettings | None = None  # how the sound is cleaned. None is as usual
    brand: "Kit | None" = None  # the brand of the user goes on it. One that is there already stays, also without this

    @property
    def feel(self) -> Genre:
        return self.genre or CLEAN


@dataclass(frozen=True)
class Report:
    before: float
    after: float
    cuts: int
    captions: int
    zooms: int = 0
    sounds: int = 0
    music: bool = False
    transitions: int = 0
    graphics: int = 0
    overlays: int = 0
    effects: int = 0
    stand_ins: int = 0  # how many of them the user can replace


@dataclass(frozen=True)
class _Region:
    """A stretch of one file that Auto Cut may divide in its own way."""

    media_id: str
    start: float
    end: float
    settings: ClipSettings = ClipSettings()


def auto_edit(plan: EditPlan, media: dict[str, MediaItem], found: dict[str, Analysis], options: Options, fits: Fits,
              dictionary: dict[str, str] | None = None) -> EditPlan:  # fmt: skip
    """`plan` must have at least one clip; `media` and `found` cover every file in it. The intro and the outro of the brand are never cut."""
    plan, brand = apart(plan)
    if not plan.video:
        return together(plan, brand)
    plan = _auto_edit(plan, media, found, options, fits, dictionary)
    if options.brand and playing_clips(plan):
        from ..extras.brand import branded

        return branded(plan, media, options.brand)
    return together(plan, brand)


def _auto_edit(plan: EditPlan, media: dict[str, MediaItem], found: dict[str, Analysis], options: Options, fits: Fits, dictionary: dict[str, str] | None) -> EditPlan:
    old, before_use, feel, scare = plan.layers, plan.genre, options.feel, None
    if not plan.tracks.video.locked:
        plan = plan.changed(video=unslowed(plan.video))
    kept = plan.kept if options.keep_manual else ()
    parts = _regions(plan) if options.keep_manual else _originals(plan, media)
    cut = options.cut and not plan.tracks.video.locked
    subtitles = options.subtitles and not plan.tracks.subtitles.locked
    if plan.tracks.video.locked:
        video = plan.video
    elif cut:
        scare = find_scare(parts, found) if feel.cutting.scare else None
        video = _cut(parts, found, options, (*kept, around(scare)) if scare else kept)
        if scare:
            video = jump_to(video, scare, found, kept)
        video = slow_down(video, media, found, feel.cutting.slow, options.target)
        if options.music and options.music.beats and not plan.tracks.music.locked:
            video = on_the_beat(video, beats_in(options.music, sum(e.end - e.start for e in video)), found)
    elif options.keep_manual:
        video = slow_down(plan.video, media, found, feel.cutting.slow, None)
    else:
        video = tuple(Clip(media_id=p.media_id, start=p.start, end=p.end, made_by=MadeBy.AUTO) for p in parts)
    layers = tuple(l for l in plan.layers if options.keep_manual or l.locked and getattr(plan.tracks, TRACK_OF[l.type]).locked)
    layers = settle(tuple(l for l in layers if l.locked or not _is_new(l, options, plan)), plan.video, video)
    plan = plan.changed(video=video, layers=layers, kept=kept, format=plan.format if options.keep_manual else None)
    if options.genre is not None:
        plan = plan.changed(genre=options.use)
    if options.transitions and not plan.tracks.transitions.locked and not plan.tracks.video.locked:  # a clip can be divided for it, so before the subtitles
        plan = add_transitions(plan, media, found, feel.transitions, feel.cutting.ending)
    shape = plan.format if options.shape == "same" else format_for(options.shape, plan, media)
    if options.shape != "same" and not plan.tracks.effects.locked:
        plan = with_bars(plan, options.shape, made_by=MadeBy.AUTO, agent=Agent.COLOR, reason="Looks like a film", locked=False)
        plan = plan if shape else with_shape(plan, None, {})
    if shape and not plan.tracks.effects.locked:
        plan = with_shape(plan, shape, paths_for(plan, media, found, shape), made_by=MadeBy.AUTO, agent=Agent.EFFECTS, reason="Follows the face" if _has_faces(found) else "")
    layers = plan.layers
    if subtitles:
        shape = format_of(plan, media.get)
        look = look_for(options.style, shape.height > shape.width)
        if options.style == feel.captions.style:
            look["size"] = round(look["size"] * feel.captions.size, 4)
        if options.keep_manual and not (options.genre and options.use != before_use):  # also the font, size and colors the user gave this style
            before = (l.settings for l in old if l.type == "caption" and not l.locked and l.settings.style == options.style)
            look = next((look_of(settings) for settings in before), look)
        if options.words:
            look = options.words(look, shape.height > shape.width)
        if options.brand:
            look |= options.brand.brand.look
        example = CaptionSettings.model_construct(**look, words=())
        captions = make_captions(plan.video, found, look, lambda texts: fits(texts, example, shape.width, shape.height), style_of(options.style).most_words,
                                 dictionary, tuple(l for l in layers if l.type == "caption"))  # fmt: skip
        captions = _the_important(captions, plan, found, feel.captions.share)
        if style_of(options.style).marks_strong:
            captions = _with_strong(captions, plan, found)
        layers = (*layers, *captions)
    plan = plan.changed(layers=tuple(layers))
    return _with_effects(plan, media, found, options, subtitles, scare, dictionary, old) if playing_clips(plan) else plan


def _hard_cuts_on_paper(plan: EditPlan) -> EditPlan:
    """Where the person is cut out and stands on paper, a transition would go through the person and not through the paper."""
    order = Arrangement(plan)
    pages = [(p.start, p.end) for p in pages_of(order) if p.layer.settings.kind == "behind"]
    on_paper = {l.id for l in plan.layers if l.type == "transition" and l.made_by == MadeBy.AUTO and not l.locked and (there := passage_of(l, order)) and any(there.start < end and there.end > start for start, end in pages)}
    return plan.changed(layers=tuple(l for l in plan.layers if l.id not in on_paper)) if on_paper else plan


def _with_strong(captions: list, plan: EditPlan, found: dict[str, Analysis]) -> list:
    """The most important word of a line, when it has one."""
    media_of, scores = {e.id: e.media_id for e in plan.video}, {}
    for moment in important(Arrangement(plan), found):
        scores.setdefault(moment.clip.edit.media_id, []).append((moment.word.start, moment.score))
    done = []
    for caption in captions:
        mine, words = scores.get(media_of[caption.clip_id], ()), caption.settings.words
        much = [max((s for at, s in mine if w.start - 0.02 <= at < max(w.end, w.start + 0.03)), default=0) for w in words]
        if max(much) >= 0.3:
            words = tuple(w.model_copy(update={"strong": n == much.index(max(much))}) for n, w in enumerate(words))
            caption = caption.model_copy(update={"settings": caption.settings.model_copy(update={"words": words})})
        done.append(caption)
    return done


def _the_important(captions: list, plan: EditPlan, found: dict[str, Analysis], share: float) -> list:
    if share >= 1:
        return captions
    media_of, scores = {e.id: e.media_id for e in plan.video}, {}
    for moment in important(Arrangement(plan), found):
        scores.setdefault(moment.clip.edit.media_id, []).append((moment.word.start, moment.score))
    return important_captions(captions, share, lambda c: max((s for at, s in scores.get(media_of[c.clip_id], ()) if c.start <= at < c.end), default=0))


def _is_new(layer: LayerEdit, options: Options, plan: EditPlan) -> bool:
    """Auto Edit makes these again."""
    made = {"caption": options.subtitles, "zoom": options.zooms, "sound": options.zooms and bool(options.effects), "music": options.music is not None,
            "transition": options.transitions and not plan.tracks.video.locked, "graphic": options.graphics, "overlay": options.overlays, "effect": options.video_effects, "color": options.colors and layer.clip_id is None}  # fmt: skip
    return made.get(layer.type, False) and not getattr(plan.tracks, TRACK_OF[layer.type]).locked


def _has_faces(found: dict[str, Analysis]) -> bool:
    return any(faces for known in found.values() if known and known.faces for faces in known.faces)


def _with_effects(plan: EditPlan, media: dict[str, MediaItem], found: dict[str, Analysis], options: Options, subtitles: bool, scare: Scare | None,
                  dictionary: dict[str, str] | None = None, before: tuple[LayerEdit, ...] = ()) -> EditPlan:  # fmt: skip
    shape, tracks, feel = format_of(plan, media.get), plan.tracks, options.feel
    if options.colors and not tracks.look.locked:
        plan = add_colors(plan, feel)
    if options.zooms and feel.zooms.opening > 1 and not tracks.effects.locked:
        plan = open_close(plan, media, found, shape, feel.zooms.opening)
    if options.graphics and not tracks.graphics.locked:
        plan = add_graphics(plan, media, found, shape, feel.graphics, dictionary)
        if options.transitions and not tracks.transitions.locked:
            plan = _hard_cuts_on_paper(plan)
    if options.zooms and not tracks.effects.locked:
        if scare:
            plan = show_scare(plan, scare, feel.zooms.strength)
        plan = add_zooms(plan, media, found, shape, shape.height > shape.width, feel.zooms, feel.cutting.ending, bool(feel.cutting.punchline))
    if subtitles:
        plan = free_faces(plan, media, found, shape)
    if options.video_effects and not tracks.fx.locked:
        plan = add_fx(plan, media, found, shape, feel.effects, feel.cutting.ending, scare)
    if options.overlays and not tracks.overlays.locked:  # they go where nothing else is
        plan = add_overlays(plan, media, found, shape, feel.overlays, options.own, before, dictionary)
    if options.zooms and not tracks.effects.locked and not tracks.sounds.locked:
        plan = add_sounds(plan, options.effects, feel.sounds.volume, feel.sounds.every, scare)
    if options.music and not tracks.music.locked and not any(l.type == "music" for l in plan.layers):
        plan = add_music(plan, options.music, feel.music.volume, feel.music.duck)
    if options.cleanup and not tracks.voice.locked and not any(l.type == "cleanup" for l in plan.layers) and any(media[e.media_id].has_audio for e in plan.video):
        plan, _ = set_cleanup(plan, options.cleaning.model_dump() if options.cleaning else {}, made_by=MadeBy.AUTO, agent=Agent.SOUND, reason="Clearer speech, at a normal loudness", locked=False)
    return plan


def with_genre(plan: EditPlan, media: dict[str, MediaItem], found: dict[str, Analysis], genre: Genre, use: GenreUse | None, fits: Fits,
               dictionary: dict[str, str] | None = None, own: tuple[Own, ...] = ()) -> EditPlan:  # fmt: skip
    """Another genre for the edit that is there. Only what Auto Edit made and nobody locked changes. `media` also covers the sounds.
    When the video was made to fit a length, or an AI chose its parts, the cuts stay as they are."""
    cuts = [e for e in plan.video if e.type == "cut" and not e.locked]
    chosen = any(e.made_by == MadeBy.AI or e.reason.startswith(FITTED) for e in cuts)
    effects = {l.settings.media_id: media[l.settings.media_id] for l in plan.layers if l.type == "sound" and not l.locked and l.made_by == MadeBy.AUTO and l.settings.media_id in media}
    options = Options(
        cut=not chosen and any(e.made_by == MadeBy.AUTO for e in cuts), strength=genre.cutting.strength, subtitles=any(l.type == "caption" for l in plan.layers), style=genre.captions.style,
        zooms=True, transitions=True, graphics=True, overlays=True, video_effects=True, own=own, colors=True, effects=tuple(Effect(m, i.duration, kind_of(i.path) or "pop") for m, i in effects.items()), genre=genre, use=use,
    )  # fmt: skip
    plan = auto_edit(plan, {m: i for m, i in media.items() if i.flat or any(e.media_id == m for e in plan.video)}, found, options, fits, dictionary)
    if not plan.tracks.music.locked:
        songs = [l.id for l in plan.layers if l.type == "music" and not l.locked and l.made_by == MadeBy.AUTO]
        plan = set_layers(plan, songs, {"volume": genre.music.volume, "duck": genre.music.duck}, made_by=MadeBy.AUTO, agent=Agent.SOUND, locked=False)
    return plan


def add_after(base: EditPlan, made: EditPlan, media: dict[str, MediaItem], found: dict[str, Analysis]) -> EditPlan:
    """The new edit comes after the one that is there. Zooms and subtitles go with their clips, and music moves along."""
    shift = Arrangement(base).length
    whole = ("cleanup", "color", "bars")
    there = {l.type for l in base.layers if l.type in whole and l.clip_id is None}
    layers = tuple(
        l if l.clip_id is not None or l.type in whole else l.model_copy(update={"start": l.start + shift, "end": min(WHOLE, l.end + shift)})
        for l in made.layers if l.clip_id is not None or l.type not in there
    )  # fmt: skip
    plan = base.changed(video=base.video + made.video, layers=base.layers + layers, genre=made.genre or base.genre)
    if made.format and made.format != base.format and not base.tracks.effects.locked:  # the whole video gets that shape
        plan = with_shape(plan, made.format, paths_for(plan, media, found, made.format), made_by=MadeBy.AUTO, agent=Agent.EFFECTS, reason="Follows the face" if _has_faces(found) else "")
    return plan


def report(plan: EditPlan, media: dict[str, MediaItem]) -> Report:
    used, order = dict.fromkeys(edit.media_id for edit in plan.video), Arrangement(plan)
    return Report(
        before=sum(media[m].duration for m in used if m in media),
        after=order.length,
        cuts=sum(edit.type == "cut" and edit.enabled for edit in plan.video),
        captions=len(shown_captions(order)),
        zooms=sum(l.type == "zoom" and l.enabled for l in plan.layers),
        sounds=sum(l.type == "sound" and l.enabled for l in plan.layers),
        music=any(l.type == "music" and l.enabled for l in plan.layers),
        transitions=sum(l.type == "transition" and l.enabled for l in plan.layers),
        graphics=sum(l.type == "graphic" and l.enabled for l in plan.layers),
        effects=sum(l.type == "effect" and l.enabled for l in plan.layers),
        overlays=sum(l.type == "overlay" and l.enabled for l in plan.layers),
        stand_ins=sum(l.type == "overlay" and l.enabled and l.settings.stand_in for l in plan.layers),
    )


def _originals(plan: EditPlan, media: dict[str, MediaItem]) -> list[_Region]:
    return [_Region(m, 0, media[m].duration) for m in dict.fromkeys(edit.media_id for edit in plan.video)]


def _regions(plan: EditPlan) -> list[_Region | Clip | Cut]:
    """Locked clips and cuts stay as they are. What lies between them is put back together, to be cut again."""
    parts: list[_Region | Clip | Cut] = []
    for edit in plan.video:
        if edit.locked:
            parts.append(edit)
            continue
        last = parts[-1] if parts else None
        settings = edit.settings if edit.type == "clip" else edit.settings.clip
        if isinstance(last, _Region) and last.media_id == edit.media_id and abs(last.end - edit.start) < 0.001 and settings in (None, last.settings):
            parts[-1] = _Region(last.media_id, last.start, edit.end, last.settings)
        else:
            parts.append(_Region(edit.media_id, edit.start, edit.end, settings or ClipSettings()))
    return parts


def _cut(parts: list[_Region | Clip | Cut], found: dict[str, Analysis], options: Options, kept: tuple[Kept, ...]) -> tuple[Clip | Cut, ...]:
    removals: list[list[Removal]] = []
    whole, at, style = sum(p.end - p.start for p in parts) or 1, 0.0, options.feel.cutting
    for part in parts:
        pace = Pace(style.shots, style.ending, style.punchline, at / whole, (at + part.end - part.start) / whole)
        at += part.end - part.start
        removals.append(_spare(find_removals(found.get(part.media_id, Analysis()), part.start, part.end, options.strength, pace), part.media_id, kept) if isinstance(part, _Region) else [])
    if options.shape == "reel" and not options.target:
        _better_start(parts, removals, found)
    if options.target:
        _shorten(parts, removals, found, options.target)
    video: list[Clip | Cut] = []
    for part, gone in zip(parts, removals):
        video += _divide(part, gone) if isinstance(part, _Region) else [part]
    return tuple(video)


def _spare(removals: list[Removal], media_id: str, kept: tuple[Kept, ...]) -> list[Removal]:
    """Not the parts the user brought back."""
    for keep in kept:
        if keep.media_id == media_id:
            sides = [(r, a, b) for r in removals for a, b in ((r.start, min(r.end, keep.start)), (max(r.start, keep.end), r.end))]
            removals = [Removal(a, b, r.kind, r.reason) for r, a, b in sides if b - a > 0.1]
    return removals


def _better_start(parts, removals: list[list[Removal]], found: dict[str, Analysis]) -> None:
    """A reel has about three seconds to be interesting. A greeting is skipped when something stronger comes soon."""
    if parts and isinstance(part := parts[0], _Region) and part.media_id in found:
        start = hook(found[part.media_id], part.start, part.end)
        if start:
            rest = [r for r in removals[0] if r.end > start + 0.01]
            removals[0][:] = [Removal(part.start, start, "boring", "Starts with something stronger"), *(r if r.start >= start else Removal(start, r.end, r.kind, r.reason) for r in rest)]


def _shorten(parts, removals: list[list[Removal]], found: dict[str, Analysis], target: int) -> None:
    """Adds what doesn't fit to the removals. Clips the user locked count, but are never shortened."""
    locked = Arrangement(EditPlan(video=tuple(p for p in parts if not isinstance(p, _Region)))).length
    pieces, home = [], []
    for number, part in enumerate(parts):
        if isinstance(part, _Region):
            for a, b in _kept(part, removals[number]):
                pieces.append(Piece(part.media_id, a, b))
                home.append(number)
    reason = f"{FITTED} {target} seconds"
    for number, piece, kept in zip(home, pieces, fit_length(pieces, found, max(1, target - locked))):
        at = piece.start
        for a, b in [*kept, (piece.end, piece.end)]:
            if a - at > 0.01:
                removals[number].append(Removal(at, a, "boring", reason))
            at = max(at, b)
    for number in range(len(parts)):
        removals[number] = _merge_same(sorted(removals[number], key=lambda r: r.start), reason)


def _merge_same(removals: list[Removal], reason: str) -> list[Removal]:
    """Everything before and after the chosen part is one long cut, not hundreds of small ones."""
    done: list[Removal] = []
    for r in removals:
        if done and r.start - done[-1].end < 0.01 and reason in (r.reason, done[-1].reason):
            done[-1] = Removal(done[-1].start, max(done[-1].end, r.end), "boring", reason)
        else:
            done.append(r)
    return done


def _kept(part: _Region, gone: list[Removal]) -> list[tuple[float, float]]:
    kept, at = [], part.start
    for r in gone:
        if r.start - at > 0.001:
            kept.append((at, r.start))
        at = r.end
    if part.end - at > 0.001:
        kept.append((at, part.end))
    return kept


def _divide(part: _Region, gone: list[Removal]) -> list[Clip | Cut]:
    before = None if part.settings == ClipSettings() else part.settings
    edits: list[Clip | Cut] = [
        Cut(media_id=part.media_id, start=r.start, end=r.end, made_by=MadeBy.AUTO, agent=Agent.CUTTER, reason=r.reason, settings=CutSettings(kind=r.kind, clip=before))
        for r in gone
    ]
    edits += [
        Clip(media_id=part.media_id, start=a, end=b, made_by=MadeBy.AUTO, agent=Agent.CUTTER, settings=part.settings) for a, b in _kept(part, gone)
    ]
    return sorted(edits, key=lambda e: e.start)


def playing_clips(plan: EditPlan) -> bool:
    return any(plays(edit) for edit in plan.video)
