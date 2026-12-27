"""The video preview in the center, with its playback controls.

It shows either a file from the library or the edit. Files are played by Qt, the edit by
our own player, which knows about cuts and subtitles.
"""

import logging

from PySide6.QtCore import QPointF, QRect, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtMultimedia import QAudio, QAudioOutput, QMediaPlayer, QVideoFrame, QVideoSink
from PySide6.QtWidgets import QButtonGroup, QFrame, QHBoxLayout, QMenu, QSlider, QStackedWidget, QStyle, QVBoxLayout, QWidget

from ..auto.reframe import shape_now
from ..media.probe import picture_reader
from ..media.thumbs import model_picture
from ..playback.pictures import Scene
from ..playback.player import SPEEDS, EditPlayer
from ..project.model import MediaItem
from ..space.models import copy_of
from . import theme
from .icons import icon
from .widgets import MEDIA_TYPE, Button, Empty, OneLine, Panel, clock, dragged, label

log = logging.getLogger(__name__)


class Screen(QWidget):
    """Draws the video itself instead of using Qt's video widget. That one is a
    separate Windows window, and nothing in the app could be drawn on top of it."""

    resized = Signal()
    pressed = Signal(object)  # where, as shares of the picture
    dropped = Signal(object, object)  # media ids from the library, and where

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.resized.emit()

    def __init__(self):
        super().__init__()
        self.setAcceptDrops(True)
        self._image: QImage | None = None
        self._pixmap: QPixmap | None = None
        self.setMinimumSize(240, 135)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)

    def show_frame(self, image: QImage) -> None:
        self._image, self._pixmap = image, None
        self.update()

    def picture(self) -> QImage | None:
        """What is shown now."""
        return self._image or (self._pixmap.toImage() if self._pixmap else None)

    def show_picture(self, picture: QPixmap | None) -> None:
        """A picture, or the waveform of a sound file."""
        self._image, self._pixmap = None, picture
        self.update()

    def clear(self) -> None:
        self.show_picture(None)

    def video_rect(self) -> QRect:
        source = self._image or self._pixmap
        if not source:
            return QRect()
        size = source.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        rect = QRect(0, 0, size.width(), size.height())
        rect.moveCenter(self.rect().center())
        return rect

    def share(self, spot: QPointF) -> tuple[float, float] | None:
        """A place on this widget, as shares of the picture. None beside it."""
        box = QRectF(self.video_rect())
        return ((spot.x() - box.left()) / box.width(), (spot.y() - box.top()) / box.height()) if box.contains(spot) else None

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and (where := self.share(event.position())):
            self.pressed.emit(where)

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(MEDIA_TYPE):
            event.acceptProposedAction()

    def dropEvent(self, event):
        self.dropped.emit(dragged(event), self.share(event.position()))
        event.acceptProposedAction()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(theme.STAGE))
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if self._image:
            painter.drawImage(self.video_rect(), self._image)
        elif self._pixmap:
            painter.drawPixmap(self.video_rect(), self._pixmap)


def _whole(item: MediaItem) -> QPixmap | None:
    """A picture file or a 3D model, large enough for the preview."""
    if item.kind == "model":
        if not copy_of(item).is_file():  # it would take too long now: the small picture is shown
            return None
        done = model_picture(item, 1280, 720)
        return None if done is None else QPixmap.fromImage(QImage(done.data, 1280, 720, 3 * 1280, QImage.Format.Format_BGR888).copy())
    reader = picture_reader(item.path)
    size = reader.size()
    if max(size.width(), size.height()) > 1600:
        reader.setScaledSize(size.scaled(1600, 1600, Qt.AspectRatioMode.KeepAspectRatio))
    image = reader.read()
    return None if image.isNull() else QPixmap.fromImage(image)


class SeekBar(QSlider):
    """Jumps to where it is clicked, instead of moving one step toward it.
    Also shows the scenes and silences the analysis found."""

    HANDLE = 14

    def __init__(self):
        super().__init__(Qt.Orientation.Horizontal)
        self.setAccessibleName("Position in the video")
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._cuts: list[float] = []
        self._silences: list[tuple[float, float]] = []

    def set_marks(self, cuts: list[float], silences: list[tuple[float, float]], tip: str = "") -> None:
        """In seconds."""
        self._cuts, self._silences = cuts, silences
        self.setToolTip(tip if cuts or silences else "")
        self.update()

    def paintEvent(self, event):
        if self.maximum() > 0 and (self._cuts or self._silences):
            painter = QPainter(self)
            left, scale = self.HANDLE / 2, (self.width() - self.HANDLE) * 1000 / self.maximum()
            middle = self.height() / 2
            for start, end in self._silences:
                painter.fillRect(QRectF(left + start * scale, middle + 5, max(1.0, (end - start) * scale), 3), QColor(theme.QUIET))
            for cut in self._cuts:
                painter.fillRect(QRectF(left + cut * scale - 0.5, middle - 9, 1.5, 6), QColor(theme.MUTED))
            painter.end()
        super().paintEvent(event)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self.setSliderDown(True)
            self._go_to(event)

    def mouseMoveEvent(self, event):
        if self.isSliderDown():
            self._go_to(event)

    def mouseReleaseEvent(self, event):
        self.setSliderDown(False)

    def _go_to(self, event) -> None:
        value = QStyle.sliderValueFromPosition(
            self.minimum(), self.maximum(), round(event.position().x() - self.HANDLE / 2), self.width() - self.HANDLE
        )
        self.setValue(value)
        self.sliderMoved.emit(value)


SHAPES = (("original", "Same shape as the video"), ("reel", "Reel, 9:16"), ("cinema", "Cinematic, 16:9"), ("wide", "Cinematic, 2.39:1 with black bars"))


class Preview(Panel):
    locate_clicked = Signal(object)  # MediaItem
    volume_changed = Signal(int, bool)  # 0-100, muted
    moved = Signal(int)  # to this time of the file, in milliseconds
    edit_moved = Signal(float)  # to this second of the edit
    mode_changed = Signal(bool)  # whether the edit is shown now
    before_clicked = Signal(bool)  # show the original, or the edit again
    shape_wanted = Signal(str)  # see `auto/reframe.py`
    other_closed = Signal(float)  # the place where the user was in the other version

    def __init__(self):
        super().__init__()
        self.item: MediaItem | None = None
        self._picture: QPixmap | None = None
        self._missing = False
        self._frame_start = 0  # of the frame on screen, in microseconds
        self._wanted: float | None = None  # middle of the frame being stepped to
        self._loaded = False
        self._ended = False
        self._seek_to: int | None = None

        self._sound = QAudioOutput(self)
        self._sink = QVideoSink(self)
        self._sink.videoFrameChanged.connect(self._frame_arrived)
        self.player = QMediaPlayer(self)
        self.player.setAudioOutput(self._sound)
        self.player.setVideoSink(self._sink)
        self.player.positionChanged.connect(self._position_changed)
        self.player.playbackStateChanged.connect(self._state_changed)
        self.player.mediaStatusChanged.connect(self._status_changed)
        self.player.errorOccurred.connect(self._failed)

        # Dragging the seek bar asks for many positions; only the latest one matters.
        self._seek_timer = QTimer(self, interval=40, singleShot=True)
        self._seek_timer.timeout.connect(self._seek_now)

        self.editing = False  # whether the edit is on screen, and not a file
        self._scene: Scene | None = None
        self._sounds: dict = {}
        self._part: tuple[float, float] | None = None  # of the file: plays from here to there
        self._aside: float | None = None  # the place in the edit to go back to, while something else is shown
        self._browsing = False  # the other thing is a whole version, and the user can move around in it
        self._stop_at: float | None = None  # play only a part
        self.edit = EditPlayer(self)
        self.edit.ended.connect(lambda: self.back())
        self.edit.picture.connect(self._edit_picture)
        self.edit.moved.connect(self._edit_moved)
        self.edit.playing_changed.connect(self._state_changed)

        self._title = OneLine("panelTitle")
        self._modes = QButtonGroup(self)
        top = QHBoxLayout()
        top.setSpacing(6)
        top.addWidget(self._title, 1)
        self.note = label(name="hint")  # what goes on in the background
        top.addWidget(self.note)
        for number, (name, tip) in enumerate((("File", "The file from the resources"), ("Edit", "Your edit, with its cuts and subtitles"))):
            button = Button(name, tip=tip)
            button.setCheckable(True)
            button.setProperty("segment", True)
            button.hide()
            self._modes.addButton(button, number)
            top.addWidget(button)
        self._modes.idClicked.connect(lambda number: self.show_mode(bool(number)))
        self.before = Button("Before", tip="Show the original at this moment, without your edits (B)")
        self.before.setCheckable(True)
        self.before.setProperty("segment", True)
        self.before.hide()
        self.before.clicked.connect(self.before_clicked)
        top.addWidget(self.before)
        shapes = QMenu(self)
        self.shapes = {to: shapes.addAction(name, lambda to=to: self.shape_wanted.emit(to)) for to, name in SHAPES}
        for action in self.shapes.values():
            action.setCheckable(True)
        self.shape = Button(icon_name="frame", tip="Shape of the finished video")
        self.shape.setMenu(shapes)
        self.shape.hide()
        top.addWidget(self.shape)
        self.body.addLayout(top)
        self._banner = QFrame()
        self._banner.setObjectName("notice")
        self._banner_text = OneLine()
        self._banner_do, self._banner_back = Button("Restore this version"), Button("Back to your edit")
        self._banner_do.clicked.connect(lambda: self._banner_action())
        self._banner_back.clicked.connect(lambda: self.back(leave=True))
        inside = QHBoxLayout(self._banner)
        inside.setContentsMargins(10, 4, 6, 4)
        inside.addWidget(self._banner_text, 1)
        inside.addWidget(self._banner_do)
        inside.addWidget(self._banner_back)
        self._banner.hide()
        self.body.addWidget(self._banner)
        self.screen_view = Screen()
        self.screen_view.resized.connect(self._fit_edit)
        self._locate = Button("Locate file", "open", primary=True)
        self._locate.clicked.connect(lambda: self.locate_clicked.emit(self.item))
        self._pages = QStackedWidget()
        self._pages.addWidget(Empty("play", "Nothing to play yet", "Pick a file from the resources."))
        self._pages.addWidget(self.screen_view)
        self._pages.addWidget(Empty("warning", "File not found", "It was moved, renamed or deleted.", self._locate))
        self._pages.addWidget(Empty("warning", "Can't play this file here", "ForgeCut can't preview this kind of file. The file itself is not changed."))
        self._pages.addWidget(Empty("timeline", "Nothing plays in your edit", "Everything was removed. Undo (Ctrl+Z) brings it back."))
        self.body.addWidget(self._pages, 1)

        self.under = QVBoxLayout()  # the review bar comes here
        self.body.addLayout(self.under)
        self.seek_bar = SeekBar()
        self.seek_bar.sliderMoved.connect(self.seek)
        self.body.addWidget(self.seek_bar)
        self.body.addLayout(self._make_controls())
        self._show_volume()
        self.show_item(None)

    def _make_controls(self) -> QHBoxLayout:
        self._time = label(name="time")
        self._time.setMinimumWidth(150)
        self._back = Button(icon_name="frame_back", tip="Previous frame (Left)")
        self._back.clicked.connect(lambda: self.step(-1))
        self._play = Button(icon_name="play", tip="Play (Space)")
        self._play.setIconSize(QSize(24, 24))
        self._play.clicked.connect(self.toggle)
        self._forward = Button(icon_name="frame_forward", tip="Next frame (Right)")
        self._forward.clicked.connect(lambda: self.step(1))
        for held in (self._back, self._forward):
            held.setAutoRepeat(True)
        self._mute = Button(icon_name="volume", tip="Mute (M)")
        self._mute.clicked.connect(self.toggle_mute)
        self._volume = QSlider(Qt.Orientation.Horizontal, minimum=0, maximum=100, value=80)
        self._volume.setFixedWidth(90)
        self._volume.setAccessibleName("Volume")
        self._volume.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self._volume.valueChanged.connect(self._volume_moved)

        # Equal side columns keep the play button in the center.
        left, right = QHBoxLayout(), QHBoxLayout()
        left.addWidget(self._time)
        left.addStretch()
        right.addStretch()
        right.addWidget(self._mute)
        right.addWidget(self._volume)
        row = QHBoxLayout()
        row.setSpacing(4)
        row.addLayout(left, 1)
        for button in (self._back, self._play, self._forward):
            row.addWidget(button)
        row.addLayout(right, 1)
        return row

    # What is loaded

    def set_edit(self, scene: Scene | None, sounds: dict) -> None:
        """The newest version of the edit. None when there is none. It appears when `show_mode` asks for it."""
        same = scene is not None and self._scene is not None and scene.plan is self._scene.plan
        self._scene, self._sounds = scene, sounds
        for button in self._modes.buttons():
            button.setVisible(scene is not None)
        self.before.setVisible(scene is not None)
        self.shape.setVisible(scene is not None)
        now = shape_now(scene.plan) if scene else ""
        for to, action in self.shapes.items():
            action.setChecked(to == now)
        if self._aside is not None:
            if same:
                return  # only a preview copy got ready: finish what is shown now
            self.edit.pause()
        at, self._aside = self._aside, None
        self._leave_other()
        self.edit.set_scene(scene, sounds, at)
        if self.editing:
            if scene is None:
                self.show_mode(False)
            else:
                self._show_edit()

    def show_aside(self, scene: Scene, title: str, at: float = 0, play: bool = False) -> None:
        """Something else than the edit, for a moment: a removed part, or the picture at an edge that is dragged."""
        if self._scene is None:
            return
        self.show_mode(True)
        self.edit.pause()
        if self._aside is None:
            self._aside = self.edit.position
        self.edit.set_scene(scene, self._sounds, at)
        self._title.setText(title)
        if play:
            self.edit.play()

    def show_other(self, scene: Scene, title: str, at: float = 0, action=None) -> None:
        """Another version of the whole edit, until the user goes back. `action` is what the button of a saved version does."""
        if self._scene is None:
            return
        self.show_mode(True)
        self.edit.pause()
        self._aside, self._browsing = self.edit.position, True
        self.edit.set_scene(scene, self._sounds, at)
        self._show_scene(scene, title)
        self._banner_text.setText(title)
        self._banner_action = action
        self._banner_do.setVisible(action is not None)
        self._banner.show()

    def _leave_other(self) -> None:
        self._browsing = False
        self._banner.hide()
        self.before.setChecked(False)

    @property
    def shows_edit(self) -> bool:
        """The edit itself is on the screen."""
        return self.editing and self._aside is None

    @property
    def browsing(self) -> bool:
        """Whether another version is shown."""
        return self._browsing

    def play_part(self, start: float, end: float) -> None:
        self.show_edit_at(start)
        self.edit.play()
        self._stop_at = end

    @property
    def edit_position(self) -> float:
        """Where the playhead is in the edit, also while something else is shown."""
        return self.edit.position if self._aside is None else self._aside

    def show_edit_at(self, seconds: float) -> None:
        self.show_mode(True)
        if self.editing:
            self.edit.seek(seconds)

    def back(self, leave: bool = False) -> None:
        """To the edit, where it was. Another version stays until the user wants to `leave` it."""
        self._stop_at = None
        if self._aside is None or (self._browsing and not leave):
            return
        browsing, there = self._browsing, self.edit.position
        at, self._aside = self._aside, None
        self.edit.pause()
        self._leave_other()
        self.edit.set_scene(self._scene, self._sounds, at)
        self._title.setText("Your edit")
        if browsing:
            self._show_edit()
            self.other_closed.emit(there)

    def show_mode(self, editing: bool) -> None:
        self.back(leave=True)
        editing = editing and self._scene is not None
        changed, self.editing = editing != self.editing, editing
        self._modes.button(int(editing)).setChecked(True)
        if editing:
            self.player.pause()
            self._show_edit()
        elif changed:
            self.edit.pause()
            self.show_item(self.item, self._picture, self._missing)
        if changed:
            self.mode_changed.emit(editing)

    def _show_edit(self) -> None:
        self._show_scene(self._scene, "Your edit")

    def _show_scene(self, scene: Scene, title: str) -> None:
        self._title.setText(title)
        self._title.setToolTip("")
        self._pages.setCurrentIndex(1 if scene.frames else 4)
        ready = scene.frames > 0
        for control in (self._play, self.seek_bar, self._back, self._forward):
            control.setEnabled(ready)
        self.seek_bar.setRange(0, round(self.edit.length * 1000))
        self.seek_bar.set_marks([clip.at for clip in scene.order.clips[1:]], [], "Lines: where something was cut")
        self._fit_edit()
        self._edit_moved(self.edit.position)
        self.edit.go_to(self.edit.frame) if not self.edit.playing else None

    def _fit_edit(self) -> None:
        """Pictures are made just as large as they are shown, for the speed."""
        if self._scene:
            room = self.screen_view.size() * self.devicePixelRatioF()
            shape = QSize(self._scene.shape.width, self._scene.shape.height)
            size = shape.scaled(room, Qt.AspectRatioMode.KeepAspectRatio)
            if size.width() > shape.width():
                size = shape
            self.edit.set_size(size.width(), size.height())

    def _edit_picture(self, image: QImage) -> None:
        if self.editing:
            self.screen_view.show_frame(image)

    def _edit_moved(self, seconds: float) -> None:
        if self._aside is not None and not self._browsing:
            return
        if self.editing:
            if not self.seek_bar.isSliderDown():
                self.seek_bar.setValue(round(seconds * 1000))
            self._show_time(seconds)
            if self._browsing:
                return
            if self._stop_at is not None and seconds >= self._stop_at:
                self._stop_at = None
                self.edit.pause()
            clip = self._scene.order.clip_at(seconds)
            if clip and self.item and clip.edit.media_id == self.item.id:
                self.moved.emit(round(clip.to_source(seconds) * 1000))
        self.edit_moved.emit(seconds)

    def show_item(self, item: MediaItem | None, picture: QPixmap | None = None, missing: bool = False) -> None:
        self.back(leave=True)
        self._picture, self._missing = picture, missing
        if self.editing:  # the user picked a file, so show that
            self.edit.pause()
            self.editing = False
            self.mode_changed.emit(False)
        self._modes.button(0).setChecked(True)
        self.player.stop()
        self._seek_timer.stop()
        self.item, self._frame_start, self._wanted, self._seek_to = item, 0, None, None
        self._part = None
        self._loaded = self._ended = False
        ready = bool(item) and not missing
        still = ready and not item.plays
        self.screen_view.show_picture(_whole(item) or picture if still else picture if item and item.kind == "audio" else None)
        self.player.setSource(QUrl.fromLocalFile(str(item.path)) if ready and not still else QUrl())
        self._title.setText(item.path.name if item else "Preview")
        self._title.setToolTip(str(item.path) if item else "")
        self._pages.setCurrentIndex(0 if not item else 2 if missing else 1)
        self.seek_bar.setRange(0, round(item.duration * 1000) if ready else 0)
        self.seek_bar.setValue(0)
        self.set_file_marks([], [])
        self._enable(ready)
        self._show_time(0)

    def set_file_marks(self, cuts: list[float], silences: list[tuple[float, float]]) -> None:
        """What the analysis found in this file, in seconds."""
        if not self.editing:
            self.seek_bar.set_marks(cuts, silences, "Lines: new scenes. Green: silences.")

    def seek_file(self, seconds: float) -> None:
        """To a moment of the selected file: in the edit when it still plays there, or else in the file."""
        self.back(leave=True)
        if self.editing:
            at = self._scene.order.find(self.item.id, seconds) if self.item else None
            if at is not None:
                self.edit.seek(at)
                return
            self.show_mode(False)
        self.seek(round(seconds * 1000))

    def play_file(self, start: float, end: float) -> None:
        """A part of the selected file. It starts as soon as the file is open."""
        self.show_mode(False)
        self._part = start, end
        if self._loaded:
            self._start_part()

    def _start_part(self) -> None:
        part = self._part
        self.seek(round(part[0] * 1000))
        if not self.playing:
            self.toggle()
        else:
            self._seek_now()
        self._part = part

    def set_picture(self, picture: QPixmap) -> None:
        self._picture = picture
        if self.item and self.item.kind == "audio" and not self.editing:
            self.screen_view.show_picture(picture)

    def _enable(self, ready: bool) -> None:
        moving = ready and self.item.kind == "video"
        still = ready and not self.item.plays
        self._play.setEnabled(ready and not still)
        self.seek_bar.setEnabled(ready and not still)
        self._back.setEnabled(moving)
        self._forward.setEnabled(moving)

    def _status_changed(self, status) -> None:
        if self.editing:
            self._loaded = self._loaded or status == QMediaPlayer.MediaStatus.LoadedMedia
        elif status == QMediaPlayer.MediaStatus.LoadedMedia and self.item:
            self._loaded = True
            self.player.pause()  # shows the first frame
            if self._part:
                self._start_part()
        elif status == QMediaPlayer.MediaStatus.EndOfMedia:
            self._ended = True
            self._show_position(self.seek_bar.maximum())

    def _failed(self, _error, detail: str) -> None:
        log.warning("Can't play %s: %s", self.item.path if self.item else None, detail)
        if self.item and not self.editing:
            self._pages.setCurrentIndex(3)
            self._enable(False)

    # Playing

    @property
    def playing(self) -> bool:
        return self.edit.playing if self.editing else self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState

    def toggle(self) -> None:
        if not self._play.isEnabled():
            return
        self._part = None
        if self.editing:
            self._stop_at = None
            if self._aside is not None and not self._browsing:
                self.back()
            else:
                self.edit.pause() if self.edit.playing else self.edit.play()
            return
        if self.playing:
            self.player.pause()
            return
        self.player.setPlaybackRate(1)
        self._seek_now()
        self._wanted, self._ended = None, False
        self.player.play()  # after the end, this starts over

    def pause(self) -> None:
        self.edit.pause() if self.editing else self.player.pause()

    def faster(self) -> None:
        """Plays, and every next press is quicker: 1, 2, 4 times."""
        if not self._play.isEnabled():
            return
        self.back()
        now = (self.edit.speed if self.editing else self.player.playbackRate()) if self.playing else 0
        speed = next((s for s in SPEEDS if s > now), SPEEDS[-1])
        if self.editing:
            self.edit.play(speed)
        else:
            if not self.playing:
                self.toggle()
            self.player.setPlaybackRate(speed)

    def backward(self) -> None:
        """Plays the edit backward. Qt can't do that with a file, so there it jumps back a second."""
        self.back()
        if self.editing:
            now = self.edit.speed if self.edit.playing else 0
            self.edit.play(-next((s for s in SPEEDS if s > -now), SPEEDS[-1]))
        else:
            self.seek(self.seek_bar.value() - 1000)

    def seek(self, ms: int) -> None:
        if not self.seek_bar.isEnabled():
            return
        self.back()
        if self.editing:
            self.edit.seek(ms / 1000)
            return
        self._wanted = self._part = None
        self._seek_to = max(0, min(ms, self.seek_bar.maximum()))
        self._show_position(self._seek_to)
        if not self._seek_timer.isActive():
            self._seek_timer.start()

    def go_to_start(self) -> None:
        self.seek(0)

    def go_to_end(self) -> None:
        if self.editing:
            self.edit.go_to(self.edit.scene.frames)
        elif self.item:
            self.seek(self.seek_bar.maximum() - round(self._frame_length() / 2000))

    def step(self, frames: int) -> None:
        """Move by whole frames. Aims at the middle of a frame so rounding can't miss it."""
        if not self._forward.isEnabled():
            return
        self.back()
        if self.editing:
            self.edit.step(frames)
            return
        self.player.pause()
        self._seek_now()
        length = self._frame_length()
        middle = self._wanted if self._wanted is not None else self._frame_start + length / 2
        last = max(length / 2, self.item.duration * 1e6 - length / 2)
        self._wanted = max(length / 2, min(middle + frames * length, last))
        self._show_position(round((self._wanted - length / 2) / 1000))
        self._go(int(self._wanted / 1000))

    def _frame_length(self) -> float:
        return 1e6 / (self.item.fps or 30)

    def _seek_now(self) -> None:
        self._seek_timer.stop()
        if self._seek_to is not None:
            ms, self._seek_to = self._seek_to, None
            if self.item.kind == "video":  # exactly between two frames, the player would show the earlier one
                length = self._frame_length() / 1000
                ms = min(int((int(ms / length + 0.001) + 0.5) * length), self.seek_bar.maximum())
            self._go(ms)

    def _go(self, ms: int) -> None:
        if self._ended:  # the player has stopped, and only shows frames when paused or playing
            self._ended = False
            self.player.pause()
        self.player.setPosition(ms)

    def _frame_arrived(self, frame: QVideoFrame) -> None:
        # The player sends an empty frame when it stops; keep the last picture instead.
        # A frame can also arrive late, from the file that was open before this one.
        if self.editing or not frame.isValid() or not self._loaded or self.item.kind != "video":
            return
        self._frame_start = max(0, frame.startTime())
        if self._wanted is not None and abs(self._frame_start + self._frame_length() / 2 - self._wanted) < self._frame_length() / 2:
            self._wanted = None
        self.screen_view.show_frame(frame.toImage())

    def _position_changed(self, ms: int) -> None:
        if self.editing:
            return
        if self._part and self.playing and 0 <= ms - self._part[1] * 1000 < 2000:  # a place far after it is where it was before
            self._part = None
            self.player.pause()
        if not self.seek_bar.isSliderDown() and self._seek_to is None and self._wanted is None and not self._ended:
            self._show_position(ms)

    def _show_position(self, ms: int) -> None:
        self.seek_bar.setValue(ms)
        self._show_time(ms / 1000)
        self.moved.emit(ms)

    def _show_time(self, seconds: float) -> None:
        length = self.edit.length if self.editing else self.item.duration if self.item else None
        self._time.setText("" if not length else f"{clock(seconds)} / {clock(length)}")

    def _state_changed(self, _state) -> None:
        name, tip = ("pause", "Pause (Space)") if self.playing else ("play", "Play (Space)")
        self._play.setIcon(icon(name))
        self._play.setToolTip(tip)
        self._play.setAccessibleName(tip)

    # Volume

    def set_volume(self, percent: int, muted: bool) -> None:
        self._sound.setMuted(muted)
        self._volume.setValue(percent)
        self._show_volume()

    def toggle_mute(self) -> None:
        self._sound.setMuted(not self._sound.isMuted())
        self._show_volume()
        self.volume_changed.emit(self._volume.value(), self._sound.isMuted())

    def _volume_moved(self, percent: int) -> None:
        self._sound.setMuted(False)
        self._show_volume()
        self.volume_changed.emit(percent, False)

    def _show_volume(self) -> None:
        # Ears hear loudness on a curve, so the slider follows it too.
        scale = QAudio.VolumeScale
        level = QAudio.convertVolume(self._volume.value() / 100, scale.LogarithmicVolumeScale, scale.LinearVolumeScale)
        self._sound.setVolume(level)
        self.edit.set_volume(0 if self._sound.isMuted() else level)
        silent = self._sound.isMuted() or self._volume.value() == 0
        self._mute.setIcon(icon("muted" if silent else "volume"))
        tip = "Unmute (M)" if self._sound.isMuted() else "Mute (M)"
        self._mute.setToolTip(tip)
        self._mute.setAccessibleName(tip)
