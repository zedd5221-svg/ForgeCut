"""The last run of the agents again, on a stage of its own, so the project is not touched. It can be saved as a video."""

import logging
import queue
import subprocess
import tempfile
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, QPoint, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter
from PySide6.QtWidgets import QButtonGroup, QDialog, QFileDialog, QHBoxLayout, QProgressBar, QVBoxLayout, QWidget

from ..core.ffmpeg import tool_command
from ..core.paths import temp_dir
from ..live.run import Run
from ..live.steps import Genre, Shape, Spot, Step
from ..plan.schema import EditPlan
from ..playback.pictures import Pictures, Scene
from ..playback.player import EditPlayer
from ..project.editor import Editor
from ..project.model import MediaItem, Project
from . import theme
from .commands import TRACK_NAMES, Commands
from .icons import icon
from .live import Show, is_look
from .overlay import NAMES, Painting
from .timeline import Canvas
from .widgets import Button, label, show_in_folder

log = logging.getLogger(__name__)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
WIDE, HIGH = 1280, 720
FPS = 30
AFTERWARDS = 1.5  # seconds that the finished edit stays on screen
SPEEDS = (1.0, 2.0, 5.0)


@dataclass(frozen=True)
class Recording:
    """What is needed to show a run again."""

    title: str
    before: EditPlan
    after: EditPlan
    steps: list[Step]
    media: dict[str, MediaItem]
    files: dict[str, Path] = field(default_factory=dict)  # preview copies
    waves: dict[str, np.ndarray] = field(default_factory=dict)
    cuts: dict[str, tuple[float, ...]] = field(default_factory=dict)  # where the scenes change

    def scene(self, plan: EditPlan) -> Scene:
        return Scene(plan, self.media, self.files, cuts=lambda m: self.cuts.get(m, ()))


class Stage:
    """The whole picture of a replay, painted in one image."""

    PICTURE = QRectF(16, 56, 848, 372)
    SIDE = QRectF(880, 56, 384, 372)
    LINE = QRectF(126, 440, 1138, 266)

    def __init__(self, recording: Recording):
        self.recording = recording
        self.editor = Editor(Project(media=list(recording.media.values())))
        self.canvas = Canvas(Commands(self.editor, lambda: recording.media, lambda: 0.0), lambda: recording.media, lambda _: [])
        self.canvas.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen)
        self.canvas.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.canvas.resize(round(self.LINE.width()), round(self.LINE.height()))
        self.canvas.waves = recording.waves
        self.canvas.expect(recording.after)
        self.canvas.show()
        self.painting = Painting()
        self.picture: QImage | None = None
        self.start_over()

    def close(self) -> None:
        self.canvas.hide()

    def start_over(self) -> None:
        self.plan = self.recording.before
        self.run = Run(self.recording.before, self.recording.after, lambda: self.plan, self._set, self.recording.steps)
        self.show = Show(self.run, self._place, QPointF(1070, 200))
        self.at, self._since, self.rest = 0.0, 9.0, 0.0
        self._pointers = []
        self._new = True
        self.advance(0)

    def _set(self, plan: EditPlan) -> None:
        self.plan, self._new = plan, True

    @property
    def finished(self) -> bool:
        return self.run.finished and self.rest >= AFTERWARDS

    def advance(self, seconds: float) -> bool:
        """This much time goes by. True when the picture must be another one."""
        lines = len(self.run.log)
        self.run.tick(seconds)
        if self.run.finished:
            self.rest += seconds
        self.canvas.light(self.show.glow(seconds))
        if self._new:
            self._new = False
            self.editor.quietly(self.plan)
            self.canvas.set_plan(self.plan)
        self._pointers = self.show.pointers()
        self._since += seconds
        news = [e.at for e in self.run.log[lines:] if e.at is not None]
        if self.run.finished and self.at and self.rest == seconds:
            news, self._since = [0.0], 9.0
        if (news or not self.picture) and self._since > 0.4:
            self.at, self._since = min(news[-1], self.canvas.order.length) if news else 0.0, 0.0
            self.canvas.set_playhead(self.at, False)
            return True
        return False

    def _place(self, step: Step, spot: Spot) -> QRectF:
        if is_look(step):
            if isinstance(step, (Shape, Genre)):
                return self.PICTURE
            row = self.canvas.rows["subtitles"]
            return QRectF(14, self.LINE.top() + row.top(), 108, row.height())
        return self.canvas.place(spot.track, spot.start, spot.end).translated(self.LINE.topLeft())

    # Painting

    def paint(self) -> QImage:
        image = QImage(WIDE, HIGH, QImage.Format.Format_RGB32)
        image.fill(QColor(theme.WINDOW))
        painter = QPainter(image)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        self._text(painter, QRectF(16, 12, 700, 32), self.recording.title, 18, theme.TEXT, True)
        count = f"{len(self.run.steps) - len(self.run.queue.open)} of {len(self.run.steps)} edits"
        self._text(painter, QRectF(880, 12, 384, 32), count, 14, theme.MUTED, right=True)
        painter.fillRect(self.PICTURE, QColor(theme.STAGE))
        if self.picture:
            size = self.picture.size().scaled(self.PICTURE.size().toSize(), Qt.AspectRatioMode.KeepAspectRatio)
            box = QRectF(0, 0, size.width(), size.height())
            box.moveCenter(self.PICTURE.center())
            painter.drawImage(box, self.picture)
        self._paint_side(painter)
        for name, row in self.canvas.rows.items():
            self._text(painter, QRectF(16, self.LINE.top() + row.top(), 104, row.height()), TRACK_NAMES[name], 13, theme.MUTED)
        painter.save()
        painter.translate(self.LINE.topLeft())
        self.canvas.viewport().render(painter, QPoint(0, 0))
        painter.restore()
        self.painting.paint(painter, self.painting.lay_out(self._pointers, WIDE, HIGH))
        painter.end()
        return image

    def _paint_side(self, painter: QPainter) -> None:
        top, side = self.SIDE.top(), self.SIDE
        for worker in self.run.workers:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(theme.AGENTS[worker.agent]))
            painter.drawEllipse(QRectF(side.left(), top + 5, 10, 10))
            self._text(painter, QRectF(side.left() + 20, top, 200, 20), NAMES[worker.agent], 14, theme.TEXT, True)
            self._text(painter, QRectF(side.left(), top, side.width(), 20), f"{worker.done} of {worker.total}", 13, theme.MUTED, right=True)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(theme.BORDER))
            painter.drawRoundedRect(QRectF(side.left(), top + 26, side.width(), 4), 2, 2)
            painter.setBrush(QColor(theme.AGENTS[worker.agent]))
            painter.drawRoundedRect(QRectF(side.left(), top + 26, side.width() * worker.done / max(1, worker.total), 4), 2, 2)
            top += 42
        room = int((side.bottom() - top - 6) // 22)
        for number, entry in enumerate(self.run.log[-room:] if room > 0 else ()):
            y = top + 8 + number * 22
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(theme.AGENTS[entry.agent]))
            painter.drawRoundedRect(QRectF(side.left() + 3, y + 3, 3, 14), 1.5, 1.5)
            self._text(painter, QRectF(side.left() + 20, y, side.width() - 20, 20), entry.text, 13, theme.MUTED)

    def _text(self, painter: QPainter, box: QRectF, text: str, size: int, color: str, bold: bool = False, right: bool = False) -> None:
        font = QFont("Segoe UI")
        font.setPixelSize(size)
        font.setWeight(QFont.Weight.DemiBold if bold else QFont.Weight.Normal)
        painter.setFont(font)
        painter.setPen(QColor(color))
        text = painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, int(box.width()))
        painter.drawText(box, Qt.AlignmentFlag.AlignVCenter | (Qt.AlignmentFlag.AlignRight if right else Qt.AlignmentFlag.AlignLeft), text)

    def picture_size(self, scene: Scene) -> tuple[int, int]:
        shape = scene.shape
        scale = min(self.PICTURE.width() / shape.width, self.PICTURE.height() / shape.height)
        return max(2, round(shape.width * scale)), max(2, round(shape.height * scale))


class Recorder(QObject):
    """Saves a replay as a video. The pictures are painted here, FFmpeg gets them in a thread."""

    progress = Signal(float)
    ended = Signal(str)  # empty when it worked

    _written = Signal(str)

    def __init__(self, recording: Recording, speed: float, out: Path, parent: QObject | None = None):
        super().__init__(parent)
        self.out, self._speed = out, speed
        self._stage, self._pictures = Stage(recording), Pictures()
        self._stage.run.speed = speed
        self._waiting: queue.Queue = queue.Queue(maxsize=6)
        self._stopped = self._last = False
        self._written.connect(self._end)
        self._timer = QTimer(self, interval=0)
        self._timer.timeout.connect(self._next)
        self._timer.start()
        threading.Thread(target=self._write, daemon=True, name="replay").start()

    def cancel(self) -> None:
        self._stopped = True

    def _next(self) -> None:
        if self._stopped or self._last:
            self._timer.stop()
            return
        if self._waiting.full():
            time.sleep(0.002)
            return
        stage = self._stage
        if stage.advance(1 / FPS):
            scene = stage.recording.scene(stage.plan)
            if scene.frames:
                stage.picture = self._pictures.make(scene, min(round(stage.at * scene.shape.fps), scene.frames - 1), *stage.picture_size(scene))
        image = stage.paint()  # kept in a name, because its memory is gone together with it
        self._waiting.put(bytes(image.constBits()))
        self.progress.emit(stage.run.progress * 0.98)
        if stage.finished:
            self._last = True
            self._waiting.put(None)

    def _write(self) -> None:
        draft, problem = self.out.with_name(self.out.name + ".part"), ""
        args = [
            "-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "bgra", "-s", f"{WIDE}x{HIGH}", "-r", str(FPS), "-i", "pipe:0",
            "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
            "-color_range", "tv", "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-movflags", "+faststart", "-f", "mp4", draft,
        ]  # fmt: skip
        try:
            with tempfile.TemporaryFile(dir=temp_dir()) as errors:
                writer = subprocess.Popen(tool_command("ffmpeg", args), stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=errors, creationflags=_NO_WINDOW)
                try:
                    while not self._stopped:
                        try:
                            picture = self._waiting.get(timeout=0.2)
                        except queue.Empty:
                            continue
                        if picture is None:
                            break
                        writer.stdin.write(picture)
                    writer.stdin.close()
                    if writer.wait(timeout=60) != 0:
                        errors.seek(0)
                        raise OSError(errors.read().decode("utf-8", "replace")[-500:])
                finally:
                    if writer.poll() is None:
                        writer.kill()
                        writer.wait()
            if self._stopped:
                problem = "stopped"
            else:
                draft.replace(self.out)
        except Exception as e:
            log.warning("The replay could not be saved: %s", e)
            problem = "The video could not be saved. Is there enough room on this drive?"
            self._stopped = True
        finally:
            draft.unlink(missing_ok=True)
        self._written.emit(problem)

    def _end(self, problem: str) -> None:
        self._timer.stop()
        self._pictures.close()
        self._stage.close()
        self.ended.emit(problem)


class _View(QWidget):
    def __init__(self):
        super().__init__()
        self.image: QImage | None = None
        self.setMinimumSize(640, 360)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(theme.WINDOW))
        if self.image:
            painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
            size = self.image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
            box = QRectF(0, 0, size.width(), size.height())
            box.moveCenter(QRectF(self.rect()).center())
            painter.drawImage(box, self.image)


class ReplayWindow(QDialog):
    def __init__(self, recording: Recording, folder: Path, parent: QWidget | None = None, speed: float = 1.0):
        super().__init__(parent)
        self.setWindowTitle("Replay")
        self.resize(1100, 720)
        self._folder = folder
        self.stage = Stage(recording)
        self.recorder: Recorder | None = None
        self.view = _View()
        self.player = EditPlayer(self)  # only for the pictures
        self.player.picture.connect(self._picture_ready)
        self.play = Button("Pause", "pause")
        self.play.clicked.connect(self._toggle)
        self.again = Button("Start again", "replay")
        self.again.clicked.connect(self.start_over)
        self.speeds = QButtonGroup(self)
        self.save = Button("Save as a video…", "export", primary=True, tip="A behind-the-scenes video of this replay, without sound")
        self.save.clicked.connect(self._choose)
        self.cancel = Button("Cancel")
        self.cancel.clicked.connect(lambda: self.recorder.cancel() if self.recorder else None)
        self.bar = QProgressBar(maximum=1000, textVisible=False)
        self.note = label(name="muted")
        self.show_file = Button("Show in folder", "open")
        self.show_file.clicked.connect(lambda: show_in_folder(self._saved))
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self.play)
        row.addWidget(self.again)
        for number, choice in enumerate(SPEEDS):
            button = Button(f"{choice:g}x")
            button.setProperty("segment", True)
            button.setCheckable(True)
            button.setChecked(choice == (speed if speed in SPEEDS else 1.0))
            self.speeds.addButton(button, number)
            row.addWidget(button)
        self.speeds.idClicked.connect(lambda number: setattr(self.stage.run, "speed", SPEEDS[number]))
        row.addSpacing(8)
        row.addWidget(self.note, 1)
        row.addWidget(self.bar, 1)
        for button in (self.show_file, self.cancel, self.save):
            row.addWidget(button)
        column = QVBoxLayout(self)
        column.setContentsMargins(12, 12, 12, 12)
        column.setSpacing(10)
        column.addWidget(self.view, 1)
        column.addLayout(row)
        self._saved: Path | None = None
        self._playing, self._last = True, time.perf_counter()
        self._timer = QTimer(self, interval=16)
        self._timer.timeout.connect(self._tick)
        self._timer.start()
        self.start_over()
        self._show_saving()

    @property
    def speed(self) -> float:
        return SPEEDS[self.speeds.checkedId()]

    def start_over(self) -> None:
        self.stage.start_over()
        self.stage.run.speed = self.speed
        self._ask_picture()
        self._set_playing(True)

    def _toggle(self) -> None:
        if self.stage.finished:
            self.start_over()
        else:
            self._set_playing(not self._playing)

    def _set_playing(self, on: bool) -> None:
        self._playing = on
        self.play.setText("Pause" if on else "Play")
        self.play.setIcon(icon("pause" if on else "play"))

    def _tick(self) -> None:
        now = time.perf_counter()
        passed, self._last = now - self._last, now
        if self._playing and self.recorder is None:
            if self.stage.advance(min(0.1, passed)):
                self._ask_picture()
            if self.stage.finished:
                self._set_playing(False)
            self.view.image = self.stage.paint()
            self.view.update()

    def _ask_picture(self) -> None:
        stage = self.stage
        scene = stage.recording.scene(stage.plan)
        if scene.frames:
            self.player.set_size(*stage.picture_size(scene))
            self.player.set_scene(scene, {}, stage.at)

    def _picture_ready(self, image: QImage) -> None:
        self.stage.picture = image
        if not self._playing:
            self.view.image = self.stage.paint()
            self.view.update()

    # Saving

    def _choose(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Save the replay", str(self._folder / "Behind the scenes.mp4"), "MP4 video (*.mp4)")
        if path:
            self.record(Path(path))

    def record(self, out: Path) -> None:
        if out.resolve() in {item.path.resolve() for item in self.stage.recording.media.values()}:
            self.note.setText("That is one of your own videos. Choose another name.")
            return
        self._saved = out
        self.note.setText("")
        self.recorder = Recorder(self.stage.recording, self.speed, out, self)
        self.recorder.progress.connect(lambda done: self.bar.setValue(round(done * 1000)))
        self.recorder.ended.connect(self._recorded)
        self._show_saving()

    def _recorded(self, problem: str) -> None:
        self.recorder = None
        self.note.setText("" if problem == "stopped" else problem or f"Saved as {self._saved.name}")
        self._show_saving()
        self.show_file.setVisible(not problem)

    def _show_saving(self) -> None:
        busy = self.recorder is not None
        for part in (self.bar, self.cancel):
            part.setVisible(busy)
        for part in (self.note, self.save):
            part.setVisible(not busy)
        self.show_file.hide()
        for part in (self.play, self.again, *self.speeds.buttons()):
            part.setEnabled(not busy)

    def done(self, result: int) -> None:
        if self.recorder:
            self.recorder.cancel()
        self._timer.stop()
        self.player.close()
        self.stage.close()
        super().done(result)
