"""Puts a documentary on the timeline: every page, map, chart and label is a layer of its own, and so are the sounds and the music."""

import random
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace

from ..analysis.result import READ, Analysis
from ..auto.edit import Fits, Options, auto_edit
from ..auto.graphics import sentences_of
from ..auto.overlays import Own
from ..auto.reframe import paths_for
from ..fx.kinds import defaults
from ..plan.effects import with_shape
from ..plan.schema import Agent, Clip, EditPlan, Effect, Format, Layer, MadeBy, Music, MusicSettings, Sound, SoundSettings
from ..plan.timing import Arrangement
from ..project.model import MediaItem
from . import REASON
from .director import LOOKS, OVER, Beat, Design, Scene, beats_of, parts_of, sounds_of, storyboard

SHAPES = {"9:16": (1080, 1920), "16:9": (1920, 1080), "1:1": (1080, 1080), "4:5": (1080, 1350)}
MOST = {"few": 0.32, "normal": 0.55, "many": 0.75, "all": 0.97}  # how much of a video with a speaker is covered
VOLUMES = {"whoosh": 0.3, "paper": 0.4, "tick": 0.3, "pop": 0.35, "typing": 0.35, "hit": 0.5}
MUSIC = 0.34
CAPTIONS = "simple"  # the style of the subtitles


@dataclass(frozen=True)
class Wishes:
    """What the user chose. Empty: the number of the documentary decides."""

    seed: int = 1
    look: str = ""
    accent: str = ""
    title: str = ""
    source: str = ""
    captions: bool = True
    cover: str = "normal"  # only for a video with a speaker
    page: str = ""  # colors
    other: str = ""
    land: str = ""
    map: str = ""
    font: str = ""
    pattern: str = ""
    print: str = ""
    often: tuple[str, ...] = ()  # kinds of scenes
    never: tuple[str, ...] = ()


def design_of(wishes: Wishes, shape: Format) -> Design:
    chance = random.Random(wishes.seed * 7 + 3)
    look, pattern, print_ = chance.choice(tuple(LOOKS)), chance.choice(("grid", "grid", "dots", "lines")), chance.choice(("bw", "bw", "dots", "two"))
    ratio = shape.width / shape.height
    return Design(wishes.look or look, wishes.accent, ratio < 0.9, 0.9 <= ratio < 1.2, wishes.captions, wishes.source, wishes.pattern or pattern, wishes.print or print_, wishes.page, wishes.other, wishes.land, wishes.map, wishes.font)


def line_starts(plan: EditPlan, found: dict[str, Analysis]) -> list[float]:
    """Where the lines of a text begin that ForgeCut read aloud, in seconds of the finished video."""
    done = []
    for clip in Arrangement(plan).clips:
        analysis = found.get(clip.edit.media_id)
        if analysis and analysis.transcript and analysis.transcript.model == READ:
            done += [clip.to_out(l.words[0].start) for l in analysis.transcript.lines if l.words and clip.edit.start <= l.words[0].start < clip.edit.end]
    return done


@dataclass(frozen=True)
class Ground:
    """What the scenes lie on: the clips with their subtitles, and what is said in them."""

    plan: EditPlan
    beats: tuple[Beat, ...]
    length: float
    speaker: bool  # there is a picture that is worth seeing in between


def ground_of_file(item: MediaItem, found: dict[str, Analysis], shape: str, captions: bool, fits: Fits, cut: bool = False, dictionary: dict[str, str] | None = None) -> Ground:
    """A video or a sound of the user, or what the narrator read, as a new edit. `cut` takes out silences and mistakes."""
    media = {item.id: item}
    plan = base_plan(item.id, item.duration, shape, min(60.0, item.fps) if item.kind == "video" and item.fps >= 20 else 30.0)
    if cut:
        plan = auto_edit(plan, media, found, Options(cut=True, subtitles=False), fits, dictionary)
    if item.kind == "video":
        plan = with_shape(plan, plan.format, paths_for(plan, media, found, plan.format), made_by=MadeBy.AUTO, agent=Agent.EFFECTS, reason="Follows the face")
    return ground_of_plan(plan, media, found, captions, fits, dictionary)


def ground_of_plan(plan: EditPlan, media: dict[str, MediaItem], found: dict[str, Analysis], captions: bool, fits: Fits, dictionary: dict[str, str] | None = None) -> Ground:
    """An edit that is there already. Its layers stay, but not the ones of an earlier documentary."""
    plan = without(plan)
    if captions and not any(l.type == "caption" for l in plan.layers):
        plan = auto_edit(plan, media, found, Options(cut=False, subtitles=True, style=CAPTIONS), fits, dictionary)
    order = Arrangement(plan)
    beats = beats_of(sentences_of(order, found, dictionary), line_starts(plan, found))
    return Ground(plan, tuple(beats), order.length, any((item := media.get(c.edit.media_id)) and item.kind == "video" for c in order.clips))


def scenes_for(ground: Ground, wishes: Wishes, own: Sequence[Own] = ()) -> tuple[Scene, ...]:
    return storyboard(ground.beats, ground.length, wishes.seed, own, MOST[wishes.cover] if ground.speaker else None, wishes.title.strip(), wishes.often, wishes.never)


def is_ours(layer: Layer) -> bool:
    return layer.reason.startswith(REASON)


def without(plan: EditPlan) -> EditPlan:
    """The edit before a documentary was laid over it."""
    return plan.changed(layers=tuple(l for l in plan.layers if not is_ours(l)))


def put(plan: EditPlan, scenes: Sequence[Scene], design: Design, sounds: dict[str, tuple[str, float]] | None = None, music: str = "") -> EditPlan:
    """`sounds` has the file and the length of each small sound, `music` is the id of a file. The clips stay as they are."""
    order = Arrangement(plan)
    if not order.clips:
        return plan
    maker = {"made_by": MadeBy.AUTO, "locked": True}
    layers = [l for l in plan.layers if not is_ours(l)]
    last = order.length
    for n, scene in enumerate(scenes):
        following = scenes[n + 1] if n + 1 < len(scenes) else None
        goes_on = following is not None and following.kind != "speaker" and following.start - scene.end < 0.2 and bool(parts_of(following, design))
        for part in parts_of(scene, design):
            start = scene.start + part.start
            end = scene.start + part.end if part.end is not None else scene.end + (OVER if goes_on else 0.0)
            made = _effect(order, start, min(end, last) - start, part.kind, dict(part.settings), scene.beat.text, maker, leaves=not goes_on and end < last - 0.1)
            layers += [made] if made else []
    for name, at in sounds_of(scenes) if sounds else ():
        if name in sounds and (clip := order.clip_at(at)):
            file, long = sounds[name]
            start = min(max(clip.to_source(at), clip.edit.start), clip.edit.end - 0.01)
            layers.append(Sound(clip_id=clip.id, start=start, end=start + max(0.05, long), settings=SoundSettings(media_id=file, volume=VOLUMES[name]), agent=Agent.SOUND, reason=f"{REASON}: small sound", **maker))
    if music:
        layers.append(Music(start=0, end=last, settings=MusicSettings(media_id=music, volume=MUSIC, fade_in=0, fade_out=1.5), agent=Agent.SOUND, reason=f"{REASON}: music", **maker))
    return plan.changed(layers=tuple(layers))


def _effect(order: Arrangement, at: float, long: float, kind: str, settings: dict, said: str, maker: dict, leaves: bool) -> Effect | None:
    clip = order.clip_at(at)
    if clip is None or long < 0.1:
        return None
    if leaves and kind in ("doc_page", "doc_map", "doc_chapter"):  # the speaker comes back
        settings.setdefault("fade_out", 0.3)
        settings["fade_out"] = max(settings["fade_out"], 0.3)
    if at < 0.02 and kind in ("doc_page", "doc_map", "doc_chapter"):  # nothing black at the very beginning
        settings["fade_in"] = 0.0
    start = min(max(clip.to_source(at), clip.edit.start), clip.edit.end - 0.01)
    words = said if len(said) <= 200 else said[:197].rstrip() + "…"
    return Effect(clip_id=clip.id, start=start, end=start + long, settings=defaults(kind) | settings, agent=Agent.EFFECTS, reason=f"{REASON}: “{words}”", **maker)


def base_plan(media_id: str, duration: float, shape: str, fps: float = 30.0) -> EditPlan:
    """The whole file as one clip."""
    wide, high = SHAPES[shape]
    return EditPlan(format=Format(width=wide, height=high, fps=fps), video=(Clip(media_id=media_id, start=0, end=duration),))


def again(wishes: Wishes) -> Wishes:
    """Another one of the same words."""
    return replace(wishes, seed=random.SystemRandom().randrange(1, 1_000_000))


def spoken(found: Iterable[Analysis | None]) -> bool:
    return any(a and a.transcript and any(l.words for l in a.transcript.lines) for a in found)
