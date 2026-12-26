"""Makes the picture of any frame of the edit. Used from the player's own thread."""

import logging
import math
from collections.abc import Callable
from pathlib import Path

import av
import numpy as np
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QImage, QPainter, QTransform

from ..captions.layout import Block, lay_out_shown, paint
from ..captions.shown import Shown, on_picture
from ..graphics.overlays import Overlays
from ..graphics.stage import Stage
from ..media.reader import MATRIX, Reader
from ..plan.schema import EditPlan, Format
from ..plan.timing import Arrangement, format_of, source_time
from ..project.model import MediaItem
from ..render.colors import Grader
from ..render.geometry import Shot, shrunk
from ..render.look import NO_SCENES, Cuts, Look
from ..render.motion import since, small
from ..render.person import Scissors
from ..render.sound import Extra, Level
from ..render.picture import layers_by_clip, shot_of
from ..render.warp import Maker, chosen

log = logging.getLogger(__name__)

MOST_FILES = 5  # open at once


class Scene:
    """Everything needed to show one version of the plan. It never changes."""

    def __init__(self, plan: EditPlan, media: dict[str, MediaItem], files: dict[str, Path] | None = None, subtitles: bool = True,
                 extra: dict[str, Extra] | None = None, level: Level | None = None, cuts: Cuts = NO_SCENES):  # fmt: skip
        """`files` are the preview copies that are ready, by media id. `extra` and `level` are for the mixer.
        `cuts` tells where the scene changes in a file."""
        self.plan, self.media, self.files, self.extra, self.level = plan, media, files or {}, extra or {}, level
        self.order = Arrangement(plan)
        self.shape: Format = format_of(plan, media.get)
        self.look = Look(self.order, self.shape, media.get, cuts)
        self.firsts = self.look.firsts
        self.captions = on_picture(self.order) if subtitles else []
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
        return self.look.number(frame)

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
        self._readers: list[tuple[Path, Reader | None]] = []  # the last one was used last
        self._grader, self._stage, self._scissors = Grader(), Stage(), (Scissors(), Scissors())
        self._overlays: Overlays | None = None
        self._maker = Maker()
        self._greys: list[tuple[tuple, np.ndarray]] = []  # small pictures of the last frames, to see how they move

    def make(self, scene: Scene, frame: int, width: int, height: int, stale: Callable[[], bool] = lambda: False) -> QImage | None:
        """The finished frame in this size, which should have the shape of the video."""
        if not scene.order.clips:
            canvas = QImage(width, height, QImage.Format.Format_RGB32)
            canvas.fill(Qt.GlobalColor.black)
            return canvas
        look, number = scene.look, scene.clip_of(frame)
        moment = source_time(scene.order.clips[number], frame, scene.shape.fps)
        canvas, used = self._clip(scene, number, frame, moment, width, height, stale)
        if stale():
            return None
        if not look.plain(frame):
            second = None
            if there := look.other(frame):
                second, _ = self._clip(scene, there.clip, frame, there.placed, width, height, stale, there.low, there.high, used)
                if stale():
                    return None
            pixels = _pixels(canvas)
            persons = [None, None]
            if look.needs_person(frame):
                for place, (image, clip) in enumerate(((canvas, number), (second, there.clip if there else 0))):
                    persons[place] = self._scissors[place].cut([_pixels(image)], frame, scene.order.clips[clip].id) if image else None
            motions = [None, None]
            if look.needs_motion(frame):
                both = [(number, canvas), *([(there.clip, second)] if second else [])]
                motions = [self._motion(scene, frame, clip, _pixels(image), width, height, stale, used) for clip, image in both]
                if stale():
                    return None
            laid = self._over(scene).ready(look.overlays(frame), width, height, 1, scene.shape) if look.overs else ()
            films = self._over(scene).films(there, width, height, scene.shape.fps) if (there := look.films(frame)) else None
            done = look.finish(frame, [pixels.copy()], [_pixels(second)] if second else None, self._grader, self._stage, persons, laid, [*motions, None][:2], films)
            pixels[...] = done[0]
            pixels[..., 3] = 255
        if found := scene.caption_at(frame):
            shown, block, spoken = found
            painter = QPainter(canvas)
            try:
                painter.scale(width / scene.shape.width, height / scene.shape.height)
                paint(painter, block, shown.settings, scene.shape.height, spoken, shown.strong)
            finally:
                painter.end()
        return canvas

    def bare(self, scene: Scene, frame: int, width: int, height: int) -> tuple[QImage, QImage | None]:
        """Only the picture of the clip that plays then, and in a transition that of the other one."""
        number = scene.clip_of(frame)
        moment = source_time(scene.order.clips[number], frame, scene.shape.fps)
        main, used = self._clip(scene, number, frame, moment, width, height, lambda: False)
        if there := scene.look.other(frame):
            return main, self._clip(scene, there.clip, frame, there.placed, width, height, lambda: False, there.low, there.high, used)[0]
        return main, None

    def _over(self, scene: Scene) -> Overlays:
        if self._overlays is None:
            self._overlays = Overlays(scene.media.get, scene.files)
        self._overlays.media, self._overlays.files = scene.media.get, scene.files
        return self._overlays

    def _motion(self, scene: Scene, frame: int, number: int, picture: np.ndarray, width: int, height: int, stale: Callable[[], bool], used: Reader | None) -> np.ndarray | None:
        """How the picture of this clip moved since the frame before."""
        look = scene.look
        before = look.before(frame, number)
        now = self._grey(scene, number, frame, width, height, lambda: picture)
        if before is None:
            return None
        there = look.other(frame - 1)
        beside = there if there and there.clip == before and look.number(frame - 1) != before else None

        def make() -> np.ndarray | None:
            if beside:
                image, _ = self._clip(scene, before, frame - 1, beside.placed, width, height, stale, beside.low, beside.high, used)
            else:
                image, _ = self._clip(scene, before, frame - 1, source_time(scene.order.clips[before], frame - 1, scene.shape.fps), width, height, stale)
            return None if stale() else _pixels(image).copy()

        last = self._grey(scene, before, frame - 1, width, height, make)
        return since(last, now) if last is not None else None

    def _grey(self, scene: Scene, number: int, frame: int, width: int, height: int, make: Callable[[], np.ndarray | None]) -> np.ndarray | None:
        clip = scene.order.clips[number]
        key = scene.shot(number), clip.to_source(frame / scene.shape.fps), clip.to_source((frame + 1) / scene.shape.fps), scene.shape, width, height
        found = next((n for n, (k, _) in enumerate(self._greys) if k == key), None)
        if found is None:
            picture = make()
            if picture is None:
                return None
            self._greys = [*self._greys, (key, small([picture]))][-6:]
        else:
            self._greys.append(self._greys.pop(found))
        return self._greys[-1][1]

    def _clip(self, scene: Scene, number: int, frame: int, placed: float, width: int, height: int, stale: Callable[[], bool],
              low: float = -math.inf, high: float = math.inf, not_this: Reader | None = None) -> tuple[QImage, Reader | None]:  # fmt: skip
        """The picture of one clip in its place, and the reader it came from."""
        canvas = QImage(width, height, QImage.Format.Format_RGB32)
        canvas.fill(Qt.GlobalColor.black)
        shot = scene.shot(number)
        if shot is None:
            return canvas, None
        item = shot.item
        clip, path, half = scene.order.clips[number], scene.files.get(item.id, item.path), 0.5 / (item.fps or 30)
        (picture, other, share), used = self._read(path, lambda reader: chosen(reader, clip, frame, scene.shape.fps, half, low, high, stale), clip.to_source(frame / scene.shape.fps), not_this)
        if picture and not stale():
            copy = item.id in scene.files
            fit = _Fit(picture, 0 if copy else item.rotation, "bt709" if copy else item.colors, shot, width, height)
            pixels = fit.resized(picture)
            if other:
                part = fit.used
                a, b = (np.ascontiguousarray(p[part]) for p in (pixels, fit.resized(other)))
                pixels = pixels.copy()
                pixels[part] = self._maker.picture((path, used.time(picture), used.time(other), a.shape), [a], [b], share, clip.settings.between)[0]
            painter = QPainter(canvas)
            try:
                fit.draw(painter, pixels, placed)
            finally:
                painter.end()
        return canvas, used

    def _reader(self, path: Path, limit: float, not_this: Reader | None) -> Reader | None:
        """The one that is the closest already. In a transition the same file can be open twice."""
        mine = [r for p, r in self._readers if p == path and (r is None or r is not not_this)]
        if None in mine:
            return None  # it could not be opened
        ready = [(at, n) for n, r in enumerate(mine) if (at := r.near(limit)) is not None]
        if ready:
            return mine[max(ready)[1]]
        if mine:
            return mine[0]
        try:
            made = Reader(path)
        except (av.error.FFmpegError, OSError, StopIteration) as e:
            log.warning("Can't show %s: %s", path, e)
            made = None  # don't try again for every frame
        self._readers.append((path, made))
        return made

    def _read(self, path: Path, choose: Callable[[Reader], tuple], limit: float, not_this: Reader | None) -> tuple[tuple, Reader | None]:
        """What `choose` takes from the file."""
        reader = self._reader(path, limit, not_this)
        self._readers.sort(key=lambda one: one == (path, reader))  # the others stay in their order
        while len(self._readers) > MOST_FILES:
            _, old = self._readers.pop(0)
            if old:
                old.close()
        if reader is None:
            return (None, None, 0.0), None
        try:
            return choose(reader), reader
        except (av.error.FFmpegError, OSError) as e:
            log.warning("Can't read %s: %s", path, e)
            self._readers = [one for one in self._readers if one[1] is not reader] + [(path, None)]
            return (None, None, 0.0), None

    def close(self) -> None:
        """Lets go of the files, so they can be moved or deleted."""
        for _, reader in self._readers:
            if reader:
                reader.close()
        self._readers.clear()
        if self._overlays:
            self._overlays.close()


def _pixels(image: QImage) -> np.ndarray:
    """The memory of the picture itself: height, width, and blue, green, red, nothing."""
    return np.frombuffer(image.bits(), np.uint8).reshape(image.height(), image.bytesPerLine() // 4, 4)[:, : image.width()]


class _Fit:
    """How the picture of a file becomes the one of its clip, in a preview of this size."""

    def __init__(self, picture: av.VideoFrame, rotation: int, colors: str, shot: Shot, width: int, height: int):
        """`rotation` is how the file itself is turned."""
        self._rotation, self._colors, self._shot, self._width, self._height = rotation, colors, shot, width, height
        turned = rotation in (90, 270)
        whole = (picture.height, picture.width) if turned else (picture.width, picture.height)  # as it is seen
        x, y, wide, high = shot.box
        share_x, share_y = whole[0] / max(1, shot.item.width), whole[1] / max(1, shot.item.height)  # a preview copy is smaller
        scale = max(width / shot.shape.width, height / shot.shape.height)
        self._work = work = shot.work_size(scale, (max(2, round(wide * share_x)), max(2, round(high * share_y))))
        # Resize the whole picture, so that the part that stays after cropping has the size it needs.
        self._seen = seen = max(2, round(whole[0] * work[0] / (wide * share_x))), max(2, round(whole[1] * work[1] / (high * share_y)))
        self._size = size = (seen[1], seen[0]) if turned else seen
        self._part = QRectF(x / shot.item.width * seen[0], y / shot.item.height * seen[1], *work)  # of the resized picture, as it is seen
        self._upright = QTransform().translate(seen[0] / 2, seen[1] / 2).rotate(rotation).translate(-size[0] / 2, -size[1] / 2)  # from the file to how it is seen
        self._source = self._upright.inverted()[0].mapRect(self._part)

    @property
    def used(self) -> tuple[slice, slice]:
        """The part of the resized picture that is shown."""
        box = self._source.toAlignedRect()
        return slice(max(0, box.top()), min(self._size[1], box.top() + box.height())), slice(max(0, box.left()), min(self._size[0], box.left() + box.width()))

    def resized(self, picture: av.VideoFrame) -> np.ndarray:
        """Its lines can be a little longer than the picture is wide: Qt needs them in one piece."""
        wide, high = self._size
        small = picture.reformat(wide, high, "bgra", src_colorspace=MATRIX[self._colors], dst_colorspace="DEFAULT", interpolation="AREA" if picture.width > wide else "BICUBIC")
        plane = small.planes[0]
        return np.frombuffer(plane, np.uint8).reshape(-1, plane.line_size // 4, 4)[:high]

    def draw(self, painter: QPainter, pixels: np.ndarray, moment: float) -> None:
        shot, (width, height), seen = self._shot, (self._width, self._height), self._seen
        if shot.plain and not self._rotation and seen[0] >= shot.size[0] * width / shot.shape.width - 2:  # a small file must still become larger
            image = QImage(pixels.data, *self._size, pixels.strides[0], QImage.Format.Format_RGB32)
            painter.drawImage((width - seen[0]) // 2, (height - seen[1]) // 2, image)
            return
        m = np.diag([width / shot.shape.width, height / shot.shape.height, 1.0]) @ shot.matrix(moment, *self._work)
        size, less = float(np.sqrt(abs(np.linalg.det(m[:2, :2])))), np.eye(3)
        if size <= 0.5:
            pixels, less = shrunk(pixels[:, : self._size[0]], less, size)
        image = QImage(pixels.data, min(self._size[0], pixels.shape[1]), pixels.shape[0], pixels.strides[0], QImage.Format.Format_RGB32)
        place = QTransform(m[0, 0], m[1, 0], m[0, 1], m[1, 1], m[0, 2], m[1, 2])
        painter.save()
        painter.setRenderHints(QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.Antialiasing)
        painter.setTransform(QTransform.fromScale(less[0, 0], less[1, 1]) * self._upright * QTransform.fromTranslate(-self._part.x(), -self._part.y()) * place)
        source = QRectF(self._source.x() / less[0, 0], self._source.y() / less[1, 1], self._source.width() / less[0, 0], self._source.height() / less[1, 1])
        painter.drawImage(source, image, source)
        painter.restore()
