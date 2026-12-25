"""Makes the picture of any frame of the edit. Used from the player's own thread."""

import logging
from bisect import bisect_right
from collections import OrderedDict
from collections.abc import Callable
from pathlib import Path

import av
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage, QPainter, QTransform

from ..captions.layout import Block, lay_out_shown, paint
from ..captions.shown import Shown, shown_captions
from ..plan.schema import EditPlan, Format
from ..plan.timing import Arrangement, format_of, frames_of, source_time
from ..project.model import MediaItem
from ..render.geometry import Shot
from ..render.sound import Extra, Level
from ..render.picture import layers_by_clip, shot_of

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

    def __init__(self, plan: EditPlan, media: dict[str, MediaItem], files: dict[str, Path] | None = None, subtitles: bool = True,
                 extra: dict[str, Extra] | None = None, level: Level | None = None):  # fmt: skip
        """`files` are the preview copies that are ready, by media id. `extra` and `level` are for the mixer."""
        self.plan, self.media, self.files, self.extra, self.level = plan, media, files or {}, extra or {}, level
        self.order = Arrangement(plan)
        self.shape: Format = format_of(plan, media.get)
        self.firsts = frames_of(self.order, self.shape.fps)
        self.captions = shown_captions(self.order) if subtitles else []
        self._blocks: dict[int, Block] = {}
        self._owned = layers_by_clip(self.order)
        self._shots: dict[int, Shot] = {}

    def shot(self, number: int) -> Shot | None:
        """How a clip is shown. None when there is no picture: sound alone, or a hidden track."""
        clip = self.order.clips[number]
        item = self.media.get(clip.edit.media_id)
        if not item or item.kind != "video" or self.plan.tracks.video.hidden:
            return None
        if number not in self._shots:
            self._shots[number] = shot_of(clip, item, self.shape, self._owned, self.plan.tracks.effects.hidden)
        return self._shots[number]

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
        number = scene.clip_of(frame)
        clip, shot = scene.order.clips[number], scene.shot(number)
        painter = QPainter(canvas)
        try:
            if shot:
                item, moment = shot.item, source_time(clip, frame, scene.shape.fps)
                limit = moment + clip.settings.speed * 0.5 / scene.shape.fps
                picture = self._read(scene.files.get(item.id, item.path), limit, stale)
                if stale():
                    return None
                if picture:
                    copy = item.id in scene.files
                    _draw(painter, picture, 0 if copy else item.rotation, "bt709" if copy else item.colors, shot, moment, width, height)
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


def _draw(painter: QPainter, picture: av.VideoFrame, rotation: int, colors: str, shot: Shot, moment: float, width: int, height: int) -> None:
    """`rotation` is how the file itself is turned."""
    turned = rotation in (90, 270)
    whole = (picture.height, picture.width) if turned else (picture.width, picture.height)  # as it is seen
    x, y, wide, high = shot.box
    share_x, share_y = whole[0] / max(1, shot.item.width), whole[1] / max(1, shot.item.height)  # a preview copy is smaller
    scale = max(width / shot.shape.width, height / shot.shape.height)
    work = shot.work_size(scale, (max(2, round(wide * share_x)), max(2, round(high * share_y))))
    # Resize the whole picture, so that the part that stays after cropping has the size it needs.
    seen = max(2, round(whole[0] * work[0] / (wide * share_x))), max(2, round(whole[1] * work[1] / (high * share_y)))
    size = (seen[1], seen[0]) if turned else seen
    small = picture.reformat(*size, "bgra", src_colorspace=_MATRIX[colors], dst_colorspace="DEFAULT", interpolation="AREA" if picture.width > size[0] else "BICUBIC")
    plane = small.planes[0]
    image = QImage(memoryview(plane), *size, plane.line_size, QImage.Format.Format_RGB32)
    if shot.plain and not rotation:
        painter.drawImage((width - seen[0]) // 2, (height - seen[1]) // 2, image)
        return
    m = shot.matrix(moment, *work)
    place = QTransform(m[0, 0], m[1, 0], m[0, 1], m[1, 1], m[0, 2], m[1, 2]) * QTransform.fromScale(width / shot.shape.width, height / shot.shape.height)
    part = QRectF(x / shot.item.width * seen[0], y / shot.item.height * seen[1], *work)  # of the resized picture, as it is seen
    upright = QTransform().translate(seen[0] / 2, seen[1] / 2).rotate(rotation).translate(-size[0] / 2, -size[1] / 2)  # from the file to how it is seen
    painter.save()
    painter.setRenderHints(QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.Antialiasing)
    painter.setTransform(upright * QTransform.fromTranslate(-part.x(), -part.y()) * place)
    source = upright.inverted()[0].mapRect(part)
    painter.drawImage(source, image, source)
    painter.restore()
