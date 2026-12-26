"""Where every edit is in the finished video. The preview, timeline, subtitles and
export all ask this one module, so they always agree.

`source` times are seconds in a media file. `out` times are seconds in the finished video.
"""

import math
from bisect import bisect_right
from collections.abc import Callable
from dataclasses import dataclass

from .curves import Pace, in_source, pace_of
from .schema import OWN_LENGTH, Clip, ClipSettings, Cut, EditPlan, Effect, Format, Graphic, LayerEdit, Overlay, Transition
from .stack import order_of

EDGE = 1e-6


@dataclass(frozen=True)
class Placed:
    """A clip in the finished video. A cut that was turned off plays like a clip."""

    edit: Clip | Cut
    at: float  # where it starts, in seconds of the finished video

    @property
    def settings(self) -> ClipSettings:
        return (self.edit.settings if self.edit.type == "clip" else self.edit.settings.clip) or ClipSettings()

    @property
    def id(self) -> str:
        return self.edit.id

    @property
    def pace(self) -> Pace | None:
        """Of a time remap. None when the speed stays the same."""
        return pace_of(self.settings)

    @property
    def length(self) -> float:
        if pace := self.pace:
            return pace.out_of(self.edit.end) - pace.out_of(self.edit.start)
        return (self.edit.end - self.edit.start) / self.settings.speed

    @property
    def until(self) -> float:
        return self.at + self.length

    def to_out(self, source):
        """For one moment, or for many in an array."""
        if pace := self.pace:
            return self.at + pace.out_of(source) - pace.out_of(self.edit.start)
        return self.at + (source - self.edit.start) / self.settings.speed

    def to_source(self, out):
        if pace := self.pace:
            return pace.source_of(out - self.at + pace.out_of(self.edit.start))
        return self.edit.start + (out - self.at) * self.settings.speed

    def speed_at(self, source: float) -> float:
        pace = self.pace
        return pace.speed(source) if pace else self.settings.speed


def continues(a: Placed, b: Placed) -> bool:
    """Nothing was removed between them."""
    return a.edit.media_id == b.edit.media_id and abs(a.edit.end - b.edit.start) < 1e-3


def plays(edit: Clip | Cut) -> bool:
    return edit.enabled if edit.type == "clip" else not edit.enabled


class Arrangement:
    """The clips of a plan, one after another."""

    def __init__(self, plan: EditPlan):
        self.plan = plan
        self.clips: list[Placed] = []
        at = 0.0
        for edit in plan.video:
            if plays(edit):
                self.clips.append(Placed(edit, at))
                at = self.clips[-1].until
        self.length = at
        self._starts = [clip.at for clip in self.clips]
        self._by_id = {clip.id: clip for clip in self.clips}

    def clip(self, clip_id: str | None) -> Placed | None:
        """None when that clip doesn't play."""
        return self._by_id.get(clip_id)

    def reach(self, clip: Placed, start: float, end: float) -> list[Placed]:
        """The clips that show this part of the file without a jump: this one, and the ones beside it that go on
        in the same file. So a zoom doesn't stop where a clip was only split."""
        place = self.clips.index(clip)
        first = last = place
        while first and self.clips[first].edit.start > start + EDGE and continues(self.clips[first - 1], self.clips[first]):
            first -= 1
        while last + 1 < len(self.clips) and self.clips[last].edit.end < end - EDGE and continues(self.clips[last], self.clips[last + 1]):
            last += 1
        return self.clips[first : last + 1]

    def index_at(self, out: float) -> int:
        """Which clip plays at this moment; at the very end it is still the last one. -1 when there is none."""
        return min(max(0, bisect_right(self._starts, out + EDGE) - 1), len(self.clips) - 1)

    def clip_at(self, out: float) -> Placed | None:
        return self.clips[self.index_at(out)] if self.clips else None

    def find(self, media_id: str, source: float) -> float | None:
        """When a moment of a media file plays. None when it was removed."""
        for clip in self.clips:
            if clip.edit.media_id == media_id and clip.edit.start - EDGE <= source < clip.edit.end - EDGE:
                return clip.to_out(source)
        return None

    def nearest(self, media_id: str, source: float) -> float | None:
        """Like find, but a removed moment gives the next moment of that file that does play."""
        found = self.find(media_id, source)
        if found is None:
            later = [clip for clip in self.clips if clip.edit.media_id == media_id and clip.edit.start >= source - EDGE]
            found = min(later, key=lambda clip: clip.edit.start).at if later else None
        return found


def span(layer: LayerEdit, order: Arrangement) -> tuple[float, float] | None:
    """From when until when a layer is in the finished video. None when it isn't."""
    if layer.type == "cleanup":
        return (0.0, order.length) if order.clips else None
    if layer.type == "transition":
        there = passage_of(layer, order)
        return (there.start, there.end) if there else None
    if layer.clip_id is None:
        start, end = layer.start, min(layer.end, order.length)
        if layer.type == "effect" and layer.settings.code and layer.settings.code.media_id:  # it stays with its song, and is not seen without it
            played = songs_of(order, layer.settings.code.media_id)
            start, end = max(start, min((p.start for p in played), default=end)), min(end, max((p.end for p in played), default=start))
        return (start, end) if start < end - EDGE else None
    clip = order.clip(layer.clip_id)
    if clip is None:
        return None
    if layer.type in OWN_LENGTH:
        if not clip.edit.start - EDGE <= layer.start < clip.edit.end - EDGE:
            return None
        at = clip.to_out(layer.start)
        return at, min(at + layer.end - layer.start, order.length)
    clips = order.reach(clip, layer.start, layer.end) if layer.type == "zoom" else [clip]
    first, last = clips[0], clips[-1]
    start, end = max(layer.start, first.edit.start), min(layer.end, last.edit.end)
    return (first.to_out(start), last.to_out(end)) if end > start else None


@dataclass(frozen=True)
class Played:
    """A part of the finished video in which a song is heard."""

    start: float
    end: float
    song: Callable[[float], float]  # from a moment of the finished video to one of the file


def songs_of(order: Arrangement, media_id: str) -> list[Played]:
    """Where a song plays: as a clip, or as music or another sound."""
    if not media_id:
        return []
    found = [Played(c.at, c.until, c.to_source) for c in order.clips if c.edit.media_id == media_id]
    for layer in order.plan.layers:
        if layer.type in ("music", "sound") and layer.enabled and layer.settings.media_id == media_id and (there := span(layer, order)):
            found.append(Played(*there, lambda out, s=layer.settings.source_start - there[0]: out + s))
    return sorted(found, key=lambda p: p.start)


def mark_time(edit: Clip | Cut | LayerEdit, order: Arrangement, out: float) -> float | None:
    """A moment of the finished video, in the seconds that the marks of this edit use. None when it isn't in the video."""
    if in_source(edit):
        clip = order.clip(edit.id if edit.type in ("clip", "cut") else edit.clip_id)
        return clip.to_source(out) if clip else None
    if edit.clip_id is None:
        return out - edit.start
    clip = order.clip(edit.clip_id)
    return out - clip.to_out(edit.start) if clip else None


def mark_out(edit: Clip | Cut | LayerEdit, order: Arrangement, at: float) -> float | None:
    """The other way: when a mark is, in the finished video."""
    if in_source(edit):
        clip = order.clip(edit.id if edit.type in ("clip", "cut") else edit.clip_id)
        return clip.to_out(at) if clip else None
    if edit.clip_id is None:
        return edit.start + at
    clip = order.clip(edit.clip_id)
    return clip.to_out(edit.start) + at if clip else None


@dataclass(frozen=True)
class Passage:
    """A transition in its place. Without `before` it comes from black, and without `after` it goes to black."""

    layer: Transition
    before: Placed | None
    after: Placed | None
    start: float  # in the finished video, all three
    cut: float
    end: float


def passage_of(layer: Transition, order: Arrangement) -> Passage | None:
    """None when it isn't in the video. It never takes more than half of a clip, so there is room for the next one."""
    clip = order.clip(layer.clip_id)
    if clip is None:
        return None
    long = layer.end - layer.start
    if layer.settings.at == "end":
        return Passage(layer, clip, None, clip.until - min(long, clip.length / 2), clip.until, clip.until)
    place = order.index_at(clip.at)
    before = order.clips[place - 1] if place else None
    if before is None:
        return Passage(layer, None, clip, clip.at, clip.at, clip.at + min(long, clip.length / 2))
    half = min(long, before.length, clip.length) / 2
    return Passage(layer, before, clip, clip.at - half, clip.at, clip.at + half)


TOUCHING = 0.06  # seconds


@dataclass(frozen=True)
class Page:
    """A graphic in its place."""

    layer: Graphic
    start: float  # in the finished video
    end: float
    comes: bool  # False when another graphic was there until now
    leaves: bool  # False when another one follows at once, or when the video ends with it


def pages_of(order: Arrangement) -> list[Page]:
    """The graphics that are shown, one after another. A later one takes the place of the one before it."""
    if order.plan.tracks.graphics.hidden:
        return []
    found = [(*there, layer) for layer in order.plan.layers if layer.type == "graphic" and layer.enabled and (there := span(layer, order))]
    found.sort(key=lambda f: f[:2])
    placed = [(start, min([end, *(s for s, _, _ in found[n + 1 : n + 2])]), layer) for n, (start, end, layer) in enumerate(found)]
    placed = [p for p in placed if p[1] - p[0] > EDGE]
    ends, starts = [-1.0, *(p[1] for p in placed)], [*(p[0] for p in placed[1:]), order.length]
    return [Page(layer, start, end, start - before > TOUCHING, after - end > TOUCHING) for (start, end, layer), before, after in zip(placed, ends, starts)]


@dataclass(frozen=True)
class Over:
    """An overlay in its place."""

    layer: Overlay
    start: float  # in the finished video
    end: float
    comes: bool  # False when it is there from the first picture
    leaves: bool  # False when the video ends with it


def overlays_of(order: Arrangement) -> list[Over]:
    """The overlays that are shown, the lowest one first. Two can be there at once: then the later one is on top."""
    if order.plan.tracks.overlays.hidden:
        return []
    found = [(*there, layer) for layer in order.plan.layers if layer.type == "overlay" and layer.enabled and (there := span(layer, order))]
    found.sort(key=lambda f: order_of(f[2], *f[:2]))
    return [Over(layer, start, end, start > EDGE, order.length - end > TOUCHING) for start, end, layer in found if end - start > EDGE]


@dataclass(frozen=True)
class Struck:
    """An effect in its place."""

    layer: Effect
    start: float  # in the finished video
    end: float


def effects_of(order: Arrangement) -> list[Struck]:
    """The effects that are used, in the order in which they change the picture. There can be several at once."""
    if order.plan.tracks.fx.hidden:
        return []
    found = [(*there, layer) for layer in order.plan.layers if layer.type == "effect" and layer.enabled and (there := span(layer, order))]
    return [Struck(layer, start, end) for start, end, layer in sorted(found, key=lambda f: order_of(f[2], *f[:2])) if end - start > EDGE]


def frames_of(arrangement: Arrangement, fps: float) -> list[int]:
    """The number of the first frame of every clip, and at the end the total number of frames.
    Rounding the total time instead of each clip keeps picture and sound together over many cuts.
    Halves go up, so the first frame of a clip never shows a picture from before it."""
    return [math.floor(at * fps + 0.5001) for at in (*(clip.at for clip in arrangement.clips), arrangement.length)]


TIE = 0.0005  # seconds


def source_time(clip: Placed, frame: int, fps: float) -> float:
    """The moment of the source shown in this frame of the finished video. The preview and the
    export both show the last picture that starts before half a frame after it. A picture that starts
    exactly there (at every frame of a 60 fps file in a 30 fps video) is never left to rounding: it is the
    one before, because the moment is a little too early."""
    return clip.to_source(frame / fps) - TIE


def picture_limit(clip: Placed, frame: int, fps: float) -> float:
    """The frame shows the last picture that starts before this moment of the source."""
    return clip.to_source((frame + 0.5) / fps) - TIE


FPS_CHOICES = (24000 / 1001, 24, 25, 30000 / 1001, 30, 50, 60000 / 1001, 60)


def tidy_fps(fps: float) -> float:
    """Phones record at odd speeds such as 29.87. The finished video gets a normal one."""
    if not fps or fps <= 0:
        return 30
    nearest = min(FPS_CHOICES, key=lambda choice: abs(choice - fps))
    return nearest if abs(nearest - fps) / fps < 0.02 else min(60, max(24, round(fps)))


def format_of(plan: EditPlan, media: Callable[[str], object | None]) -> Format:
    """The shape of the finished video: what the plan says, or else the shape of its first video."""
    if plan.format:
        return plan.format
    for edit in sorted(plan.video, key=lambda e: not plays(e)):
        item = media(edit.media_id)
        if item and item.width and item.height:
            scale = min(1, 3840 / max(item.width, item.height))
            return Format(width=max(16, round(item.width * scale / 2) * 2), height=max(16, round(item.height * scale / 2) * 2), fps=tidy_fps(item.fps))
    return Format(width=1920, height=1080, fps=30)
