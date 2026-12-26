""""Try on my video": a few seconds of the user's own video in different genres, all of the same moment.
It is made by the same code as the real edit and the real preview. For a background thread."""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from PySide6.QtGui import QImage

from ..analysis.result import Analysis
from ..auto.edit import Fits, Options, auto_edit, playing_clips, with_genre
from ..auto.overlays import Own, own_of
from ..auto.reframe import format_for
from ..playback.pictures import Pictures, Scene
from ..plan.schema import EditPlan
from ..plan.timing import Arrangement, span
from ..project.model import MediaItem
from .genre import Genre

LONG = 7.0  # seconds of the finished video
FPS = 15
MOST = 3


@dataclass(frozen=True)
class Video:
    """What a genre is tried on. `edited` is for an edit that is there and only gets another genre."""

    plan: EditPlan
    media: dict[str, MediaItem]  # also of the sounds in it
    shape: str = "same"
    edited: bool = False
    files: dict[str, Path] = field(default_factory=dict)  # preview copies
    pictures: tuple[MediaItem, ...] = ()  # the user's own, for overlays

    @property
    def own(self) -> tuple[Own, ...]:
        return own_of(self.pictures)

    @property
    def shown(self) -> dict[str, MediaItem]:
        """The files that have to be analyzed."""
        return {e.media_id: self.media[e.media_id] for e in self.plan.video if e.media_id in self.media}


def shaped(video: Video) -> EditPlan:
    """The plan, with the shape that the result will have."""
    return video.plan if video.edited or video.shape == "same" else video.plan.changed(format=format_for(video.shape, video.plan, video.media))


def in_genre(video: Video, found: dict[str, Analysis], genre: Genre, fits: Fits, dictionary: dict[str, str] | None = None) -> EditPlan:
    if video.edited:
        return with_genre(video.plan, video.media, found, genre, None, fits, dictionary, video.own)
    options = Options(strength=genre.cutting.strength, style=genre.captions.style, shape=video.shape, zooms=True, transitions=True, graphics=True, overlays=True, video_effects=True, own=video.own, colors=True, genre=genre)
    return auto_edit(video.plan, video.shown, found, options, fits, dictionary)


def busiest(plan: EditPlan, long: float = LONG) -> float:
    """Where the most of a genre can be seen: a place with zooms and transitions, and where someone talks."""
    order = Arrangement(plan)
    if order.length <= long:
        return 0.0
    worth = {"graphic": 5.0, "overlay": 3.0, "effect": 3.0, "transition": 3.0, "zoom": 2.0, "caption": 1.0}
    there = [(s, worth[l.type]) for l in plan.layers if l.type in worth and l.enabled and (s := span(l, order))]
    cuts = [c.at for c in order.clips[1:]]

    def score(start: float) -> float:
        seen = sum(w for (a, b), w in there if start <= a and b <= start + long)
        return seen + 0.5 * min(4, sum(start < at < start + long for at in cuts))

    starts = {0.0, *(min(max(0.0, a - 0.8), order.length - long) for (a, _), w in there if w > 1), *(min(max(0.0, at - long / 2), order.length - long) for at in cuts)}
    return max(sorted(starts), key=score)


def moment_of(plan: EditPlan, seconds: float) -> tuple[str, float]:
    clip = Arrangement(plan).clip_at(seconds)
    return clip.edit.media_id, clip.to_source(seconds)


def same_moment(plan: EditPlan, moment: tuple[str, float], long: float = LONG) -> float:
    """Where that moment of a file is in this version, or what comes closest."""
    order, (media_id, at) = Arrangement(plan), moment
    clips = [c for c in order.clips if c.edit.media_id == media_id] or list(order.clips)
    clip = min(clips, key=lambda c: max(c.edit.start - at, at - c.edit.end, 0))
    return min(max(0.0, clip.to_out(min(max(at, clip.edit.start), clip.edit.end))), max(0.0, order.length - long))


def film(video: Video, plan: EditPlan, start: float, size: tuple[int, int], pictures: Pictures, cuts, stopped: Callable[[], bool] = lambda: False) -> list[QImage]:
    """The pictures of a few seconds, not larger than `size`."""
    scene = Scene(plan, video.media | {i.id: i for i in video.pictures}, video.files, cuts=cuts)
    scale = min(size[0] / scene.shape.width, size[1] / scene.shape.height)
    wide, high = max(2, round(scene.shape.width * scale)), max(2, round(scene.shape.height * scale))
    done, step = [], scene.shape.fps / FPS
    for n in range(round(LONG * FPS)):
        frame = round(start * scene.shape.fps + n * step)
        if frame >= scene.frames or stopped():
            break
        if (image := pictures.make(scene, frame, wide, high)) is not None:
            done.append(image)
    return done


def try_on(video: Video, found: dict[str, Analysis], genres: Sequence[Genre], size: tuple[int, int], fits: Fits, dictionary: dict[str, str] | None,
           ready: Callable[[int, list[QImage]], None], stopped: Callable[[], bool] = lambda: False) -> None:  # fmt: skip
    """`ready` gets the pictures of every genre, as soon as they are made. An empty list when nothing would be left of the video."""
    pictures, moment = Pictures(), None
    cuts = lambda m: (found[m].cuts or ()) if found.get(m) else ()  # noqa: E731
    try:
        for number, genre in enumerate(genres[:MOST]):
            plan = in_genre(video, found, genre, fits, dictionary)
            if stopped():
                return
            if not playing_clips(plan):
                ready(number, [])
                continue
            if moment is None:
                moment = moment_of(plan, busiest(plan) + LONG / 2)
            start = max(0.0, min(same_moment(plan, moment, 0) - LONG / 2, Arrangement(plan).length - LONG))
            images = film(video, plan, start, size, pictures, cuts, stopped)
            if stopped():
                return
            ready(number, images)
    finally:
        pictures.close()
