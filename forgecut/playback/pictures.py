"""Makes the picture of any frame of the edit. Used from the player's own thread."""

import logging
from bisect import bisect_right
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path

import av
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage, QPainter

from ..captions.layout import Block, lay_out_shown, paint
from ..captions.shown import Shown, shown_captions
from ..plan.schema import EditPlan, Format
from ..plan.timing import Arrangement, format_of, frames_of, source_time
from ..project.model import MediaItem
from ..render.picture import fitted

log = logging.getLogger(__name__)

READ_ON = 1.5  # seconds; for a small jump ahead, reading on is quicker than seeking
MOST_FILES = 4  # open at once
_MATRIX = {"bt709": "ITU709", "bt601": "ITU601", "bt2020": "ITU709"}  # the last one is close enough until the preview copy is there


class Reader:
    """The pictures of one file. Any moment can be asked for; going forward is the quickest."""

    def __init__(self, path: Path):
        self._file = av.open(str(path))
        self._stream = next(s for s in self._file.streams.video if not s.disposition & av.stream.Disposition.attached_pic)
        self._stream.thread_type = "AUTO"
        self._zero = (self._file.start_time or 0) / av.time_base
        self._frames = iter(())
        self._now: av.VideoFrame | None = None
        self._next: av.VideoFrame | None = None

    def close(self) -> None:
        self._frames = iter(())
        self._file.close()

    def _time(self, frame: av.VideoFrame) -> float:
        return (frame.time or 0.0) - self._zero

    def before(self, limit: float, stale: Callable[[], bool] = lambda: False) -> av.VideoFrame | None:
        """The last picture that starts before `limit`, in seconds. At the start of a file, the first one.
        None when `stale` says that nobody waits for it any more."""
        if self._now is None or limit <= self._time(self._now) or (self._next and limit > self._time(self._next) + READ_ON):
            self._seek(limit)
        while self._next is not None and self._time(self._next) < limit:
            if stale():
                self._now = self._next = None
                return None
            self._now, self._next = self._next, self._read()
        return self._now or self._next

    def _seek(self, limit: float) -> None:
        for early in (0.0, 2.0, 12.0, limit):  # some files land after the place that was asked for
            at = max(0.0, limit - 0.001 - early)
            self._file.seek(int((at + self._zero) / self._stream.time_base), stream=self._stream, backward=True, any_frame=False)
            self._frames = self._file.decode(self._stream)
            self._now, self._next = None, self._read()
            if at == 0 or (self._next is not None and self._time(self._next) < limit):
                return

    def _read(self) -> av.VideoFrame | None:
        while True:
            try:
                frame = next(self._frames, None)
            except av.error.EOFError:
                return None
            except av.error.InvalidDataError as e:  # a damaged part; go on after it
                log.info("Skipped damaged video: %s", e)
                continue
            if frame is None or frame.pts is not None:
                return frame


class Scene:
    """Everything needed to show one version of the plan. It never changes."""

    def __init__(self, plan: EditPlan, media: dict[str, MediaItem], files: dict[str, Path] | None = None, subtitles: bool = True):
        """`files` are the preview copies that are ready, by media id."""
        self.plan, self.media, self.files = plan, media, files or {}
        self.order = Arrangement(plan)
        self.shape: Format = format_of(plan, media.get)
        self.firsts = frames_of(self.order, self.shape.fps)
        self.captions = shown_captions(self.order) if subtitles else []
        self._blocks: dict[int, Block] = {}

    @property
    def frames(self) -> int:
        return self.firsts[-1]

    def clip_of(self, frame: int) -> int:
        """Which clip a frame belongs to."""
        return min(max(0, bisect_right(self.firsts, frame) - 1), len(self.order.clips) - 1)

    def caption_at(self, frame: int) -> tuple[Shown, Block, int] | None:
        """What is on screen, and which word is spoken. The export uses the same rule: a line
        starts on the first frame that isn't before it."""
        at = frame / self.shape.fps + 1e-6
        for number, shown in enumerate(self.captions):
            if shown.start <= at < shown.end:
                if number not in self._blocks:
                    self._blocks[number] = lay_out_shown(shown, self.shape.width, self.shape.height)
                return shown, self._blocks[number], shown.word_at(at)
        return None


class Pictures:
    def __init__(self):
        self._readers: OrderedDict[Path, Reader | None] = OrderedDict()

    def make(self, scene: Scene, frame: int, width: int, height: int, stale: Callable[[], bool] = lambda: False) -> QImage | None:
        """The finished frame in this size, which should have the shape of the video."""
        canvas = QImage(width, height, QImage.Format.Format_RGB32)
        canvas.fill(Qt.GlobalColor.black)
        if not scene.order.clips:
            return canvas
        clip = scene.order.clips[scene.clip_of(frame)]
        item = scene.media.get(clip.edit.media_id)
        painter = QPainter(canvas)
        try:
            if item and item.kind == "video" and not scene.plan.tracks.video.hidden:
                limit = source_time(clip, frame, scene.shape.fps) + clip.settings.speed * 0.5 / scene.shape.fps
                picture = self._read(scene.files.get(item.id, item.path), limit, stale)
                if stale():
                    return None
                if picture:
                    inside = fitted(item, scene.shape)
                    wide, high = max(2, round(inside[0] * width / scene.shape.width)), max(2, round(inside[1] * height / scene.shape.height))
                    copy = item.id in scene.files
                    _draw(painter, picture, 0 if copy else item.rotation, "bt709" if copy else item.colors, (width - wide) // 2, (height - high) // 2, wide, high)
            if found := scene.caption_at(frame):
                shown, block, spoken = found
                painter.scale(width / scene.shape.width, height / scene.shape.height)
                paint(painter, block, shown.settings, scene.shape.height, spoken)
        finally:
            painter.end()
        return canvas

    def _read(self, path: Path, limit: float, stale: Callable[[], bool]) -> av.VideoFrame | None:
        if path not in self._readers:
            try:
                self._readers[path] = Reader(path)
            except (av.error.FFmpegError, OSError, StopIteration) as e:
                log.warning("Can't show %s: %s", path, e)
                self._readers[path] = None  # don't try again for every frame
            while len(self._readers) > MOST_FILES:
                _, old = self._readers.popitem(last=False)
                if old:
                    old.close()
        self._readers.move_to_end(path)
        reader = self._readers[path]
        try:
            return reader.before(limit, stale) if reader else None
        except (av.error.FFmpegError, OSError) as e:
            log.warning("Can't read %s: %s", path, e)
            self._readers[path] = None
            return None

    def close(self) -> None:
        """Lets go of the files, so they can be moved or deleted."""
        for reader in self._readers.values():
            if reader:
                reader.close()
        self._readers.clear()


def _draw(painter: QPainter, picture: av.VideoFrame, rotation: int, colors: str, x: int, y: int, width: int, height: int) -> None:
    turned = rotation in (90, 270)
    wide, high = (height, width) if turned else (width, height)
    small = picture.reformat(wide, high, "bgra", src_colorspace=_MATRIX[colors], dst_colorspace="DEFAULT", interpolation="AREA" if picture.width > wide else "BICUBIC")
    plane = small.planes[0]
    image = QImage(memoryview(plane), wide, high, plane.line_size, QImage.Format.Format_RGB32)
    if not rotation:
        painter.drawImage(x, y, image)
        return
    painter.save()
    painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    painter.translate(x + width / 2, y + height / 2)
    painter.rotate(rotation)
    painter.drawImage(QRectF(-wide / 2, -high / 2, wide, high), image)
    painter.restore()
