"""Clips whose speed changes, or that get new pictures between those of the file.

One rule, `chosen`, says which pictures a frame of the finished video needs, for the preview and for the export.
Without frame generation it is the same one as everywhere: the last picture that starts before half a frame later.
"""

import logging
import math
import subprocess
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import Protocol

import av
import cv2
import numpy as np

from ..core.ffmpeg import FFmpegError, tool_command
from ..plan.schema import Format
from ..plan.timing import TIE, Placed, picture_limit
from .geometry import place
from .motion import Between, Planes, mixed, small
from .picture import MARGIN, Part, picture_filters

log = logging.getLogger(__name__)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
ENOUGH = 0.98  # of the time between two pictures of the file: when a frame goes on this far, there are enough of them
NEAR = 0.05  # so close to a picture of the file, that one is shown


class Source(Protocol):
    """Gives the pictures of a file, forward."""

    def before(self, limit: float, stale: Callable[[], bool] = ...) -> object | None: ...
    def after(self, frame) -> object | None: ...
    def time(self, frame) -> float: ...


def chosen(source: Source, clip: Placed, frame: int, fps: float, half: float, low: float = -math.inf, high: float = math.inf,
           stale: Callable[[], bool] = lambda: False) -> tuple[object | None, object | None, float]:  # fmt: skip
    """The picture for this frame. Or two of them, when a new one between them is needed, and where it is, from 0 to 1.
    Only pictures between `low` and `high` may be shown. `half` is half the time of a picture."""
    if clip.settings.between != "none":
        moment = min(max(clip.to_source(frame / fps), low + half), high - half)
        a = source.before(moment + TIE, stale)
        b = source.after(a) if a is not None else None
        if b is not None and source.time(a) >= low and source.time(b) < high:
            gap = source.time(b) - source.time(a)
            if clip.speed_at(moment) / fps < ENOUGH * gap:
                share = (moment - source.time(a)) / gap
                return (a, None, 0.0) if share < NEAR else (b, None, 0.0) if share > 1 - NEAR else (a, b, share)
    return source.before(max(min(picture_limit(clip, frame, fps), high), low + 2 * half), stale), None, 0.0


class Maker:
    """Makes the pictures between two others. It remembers how the last pairs move. For one thread."""

    MOST = 2

    def __init__(self):
        self._known: list[tuple[object, Between]] = []

    def picture(self, key, a: Planes, b: Planes, share: float, how: str) -> Planes:
        if how == "mix":
            return mixed(a, b, share)
        pair = next((p for k, p in self._known if k == key), None)
        if pair is None:
            pair = Between(small(a), small(b))
            self._known = [*self._known, (key, pair)][-self.MOST :]
        if pair.cut:  # nothing goes from one scene to the next
            return a if share < 0.5 else b
        return pair.picture(a, b, share)


class _Pipe:
    """What PyAV needs to read from a program that writes."""

    def __init__(self, stream):
        self._stream = stream

    def read(self, count: int) -> bytes:
        return self._stream.read(count) or b""


class Stream:
    """The pictures of a part of a file, from an FFmpeg of its own, each with its time in the file."""

    def __init__(self, part: Part, end: float, size: tuple[int, int], folder: Path):
        zero = math.floor(max(0.0, part.first - MARGIN) * 1000) / 1000
        x, y, width, height = part.shot.box
        until = end + MARGIN + 1 / max(1.0, part.item.fps or 30)
        look = f"settb=1/1000000,setpts=PTS{zero:+.6f}/TB,crop={width}:{height}:{x}:{y},{picture_filters(part.item, *size)},setsar=1,format=yuv420p"
        args = ["-v", "error", "-ss", f"{zero:.6f}", "-t", f"{until - zero:.6f}", "-i", part.item.path, "-filter_complex", f"[0:V:0]{look}[out]",
                "-map", "[out]", "-fps_mode", "passthrough", "-enc_time_base", "1:1000000", "-c:v", "rawvideo", "-f", "nut", "pipe:1"]  # fmt: skip
        self._errors = tempfile.TemporaryFile(dir=folder)
        self._process = subprocess.Popen(tool_command("ffmpeg", args), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=self._errors, creationflags=_NO_WINDOW, bufsize=0)
        self._file, self._frames = None, iter(())
        self._now = self._next = None
        self._started = False

    def _read(self):
        try:
            if not self._started:
                self._started = True
                self._file = av.open(_Pipe(self._process.stdout), format="nut", mode="r", buffer_size=1 << 20)
                self._frames = self._file.decode(video=0)
            return next(self._frames, None)
        except (av.error.FFmpegError, OSError) as e:
            log.warning("No more pictures: %s %s", e, self.said())
            return None

    def said(self) -> str:
        self._errors.seek(0)
        return self._errors.read().decode("utf-8", "replace").strip()[-600:]

    def time(self, frame) -> float:
        return float(frame.time)

    def before(self, limit: float, stale: Callable[[], bool] = lambda: False):
        if not self._started:
            self._next = self._read()
        while self._next is not None and self.time(self._next) < limit:
            self._now, self._next = self._next, self._read()
        return self._now or self._next

    def after(self, frame):
        return self._next if frame is not self._next else None

    def close(self) -> None:
        if self._process:
            self._process.kill()
            self._process.wait()
            self._frames = iter(())
            if self._file:
                self._file.close()
            self._process.stdout.close()
            self._errors.close()
            self._process = None


def _planes(frame: av.VideoFrame) -> Planes:
    """Of yuv420p."""
    out = []
    for n, plane in enumerate(frame.planes):
        high, wide = (frame.height, frame.width) if n == 0 else (frame.height // 2, frame.width // 2)
        out.append(np.ascontiguousarray(np.frombuffer(plane, np.uint8).reshape(-1, plane.line_size)[:high, :wide]))
    return out


class WarpReader:
    """The finished pictures of one clip, without what lies over them. The export uses it like its other readers."""

    def __init__(self, parts: list[Part], shape: Format, folder: Path):
        (self._part,), self._shape = parts, shape
        self._size = self._part.shot.work_size()
        self._stream = Stream(self._part, self._part.end, self._size, folder)
        self._maker = Maker()

    def finished(self):
        part, (wide, high), fps = self._part, self._size, self._shape.fps
        low, top = part.room or (-math.inf, math.inf)
        half, last, kept = 0.5 / (part.item.fps or 30), None, {}
        try:
            for number in range(part.frames):
                a, b, share = chosen(self._stream, part.clip, part.at + number, fps, half, low, top)
                if a is None and last is None:
                    raise FFmpegError(self._stream.said() or "no picture")
                if a is not None:
                    times = [self._stream.time(f) for f in (a, b) if f is not None]
                    kept = {t: kept[t] if t in kept else _planes(f) for t, f in zip(times, (a, b))}
                    planes = kept[times[0]]
                    if b is not None:
                        planes = self._maker.picture(tuple(times), planes, kept[times[1]], share, part.clip.settings.between)
                    last = _together(planes, wide, high)
                yield place(last, wide, high, part.shot.matrix(part.moment(number), wide, high), self._shape).data
        finally:
            self.close()

    def close(self) -> None:
        self._stream.close()


def _together(planes: Planes, wide: int, high: int) -> np.ndarray:
    """Like the pictures of the other readers: all in one, as wide as the first plane."""
    return np.concatenate([p.reshape(-1) for p in planes]).reshape(-1, wide)
