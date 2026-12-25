"""Where every edit is in the finished video. The preview, timeline, subtitles and
export all ask this one module, so they always agree.

`source` times are seconds in a media file. `out` times are seconds in the finished video.
"""

import math
from bisect import bisect_right
from collections.abc import Callable
from dataclasses import dataclass

from .schema import Clip, ClipSettings, Cut, EditPlan, Format, LayerEdit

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
    def length(self) -> float:
        return (self.edit.end - self.edit.start) / self.settings.speed

    @property
    def until(self) -> float:
        return self.at + self.length

    def to_out(self, source: float) -> float:
        return self.at + (source - self.edit.start) / self.settings.speed

    def to_source(self, out: float) -> float:
        return self.edit.start + (out - self.at) * self.settings.speed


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
    if layer.clip_id is None:
        return (layer.start, min(layer.end, order.length)) if layer.start < order.length - EDGE else None
    clip = order.clip(layer.clip_id)
    if clip is None:
        return None
    if layer.type == "sound":
        if not clip.edit.start - EDGE <= layer.start < clip.edit.end - EDGE:
            return None
        at = clip.to_out(layer.start)
        return at, min(at + layer.end - layer.start, order.length)
    clips = order.reach(clip, layer.start, layer.end) if layer.type == "zoom" else [clip]
    first, last = clips[0], clips[-1]
    start, end = max(layer.start, first.edit.start), min(layer.end, last.edit.end)
    return (first.to_out(start), last.to_out(end)) if end > start else None


def frames_of(arrangement: Arrangement, fps: float) -> list[int]:
    """The number of the first frame of every clip, and at the end the total number of frames.
    Rounding the total time instead of each clip keeps picture and sound together over many cuts.
    Halves go up, so the first frame of a clip never shows a picture from before it."""
    return [math.floor(at * fps + 0.5001) for at in (*(clip.at for clip in arrangement.clips), arrangement.length)]


def source_time(clip: Placed, frame: int, fps: float) -> float:
    """The moment of the source shown in this frame of the finished video. The preview and the
    export both show the last picture that starts before half a frame after it."""
    return clip.to_source(frame / fps)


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
