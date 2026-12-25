"""The video preview in the center, with its playback controls."""

import logging

from PySide6.QtCore import QRect, QRectF, QSize, Qt, QTimer, QUrl, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtMultimedia import QAudio, QAudioOutput, QMediaPlayer, QVideoFrame, QVideoSink
from PySide6.QtWidgets import QHBoxLayout, QSlider, QStackedWidget, QStyle, QWidget

from ..project.model import MediaItem
from . import theme
from .icons import icon
from .widgets import Button, Empty, OneLine, Panel, clock, label

log = logging.getLogger(__name__)


class Screen(QWidget):
    """Draws the video itself instead of using Qt's video widget. That one is a
    separate Windows window, and nothing in the app could be drawn on top of it."""

    def __init__(self):
        super().__init__()
        self._image: QImage | None = None
        self._pixmap: QPixmap | None = None
        self.setMinimumSize(240, 135)
        self.setAttribute(Qt.WidgetAttribute.WA_OpaquePaintEvent)

    def show_frame(self, image: QImage) -> None:
        self._image, self._pixmap = image, None
        self.update()

    def show_picture(self, picture: QPixmap | None) -> None:
        """For sound files: their waveform."""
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

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor(theme.STAGE))
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        if self._image:
            painter.drawImage(self.video_rect(), self._image)
        elif self._pixmap:
            painter.drawPixmap(self.video_rect(), self._pixmap)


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

    def set_marks(self, cuts: list[float], silences: list[tuple[float, float]]) -> None:
        """In seconds."""
        self._cuts, self._silences = cuts, silences
        self.setToolTip("Lines: new scenes. Green: silences." if cuts or silences else "")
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


class Preview(Panel):
    locate_clicked = Signal(object)  # MediaItem
    volume_changed = Signal(int, bool)  # 0-100, muted
    moved = Signal(int)  # to this time, in milliseconds

    def __init__(self):
        super().__init__()
        self.item: MediaItem | None = None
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

        self._title = OneLine("panelTitle")
        self.body.addWidget(self._title)
        self.screen_view = Screen()
        self._locate = Button("Locate file", "open", primary=True)
        self._locate.clicked.connect(lambda: self.locate_clicked.emit(self.item))
        self._pages = QStackedWidget()
        self._pages.addWidget(Empty("play", "Nothing to play yet", "Pick a file from the media library."))
        self._pages.addWidget(self.screen_view)
        self._pages.addWidget(Empty("warning", "File not found", "It was moved, renamed or deleted.", self._locate))
        self._pages.addWidget(Empty("warning", "Can't play this file here", "ForgeCut can't preview this kind of file. The file itself is not changed."))
        self.body.addWidget(self._pages, 1)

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

    def show_item(self, item: MediaItem | None, picture: QPixmap | None = None, missing: bool = False) -> None:
        self.player.stop()
        self._seek_timer.stop()
        self.item, self._frame_start, self._wanted, self._seek_to = item, 0, None, None
        self._loaded = self._ended = False
        self.screen_view.show_picture(picture if item and item.kind == "audio" else None)
        ready = bool(item) and not missing
        self.player.setSource(QUrl.fromLocalFile(str(item.path)) if ready else QUrl())
        self._title.setText(item.path.name if item else "Preview")
        self._title.setToolTip(str(item.path) if item else "")
        self._pages.setCurrentIndex(0 if not item else 2 if missing else 1)
        self.seek_bar.setRange(0, round(item.duration * 1000) if ready else 0)
        self.seek_bar.setValue(0)
        self.seek_bar.set_marks([], [])
        self._enable(ready)
        self._show_time(0)

    def set_picture(self, picture: QPixmap) -> None:
        if self.item and self.item.kind == "audio":
            self.screen_view.show_picture(picture)

    def _enable(self, ready: bool) -> None:
        moving = ready and self.item.kind == "video"
        self._play.setEnabled(ready)
        self.seek_bar.setEnabled(ready)
        self._back.setEnabled(moving)
        self._forward.setEnabled(moving)

    def _status_changed(self, status) -> None:
        if status == QMediaPlayer.MediaStatus.LoadedMedia and self.item:
            self._loaded = True
            self.player.pause()  # shows the first frame
        elif status == QMediaPlayer.MediaStatus.EndOfMedia:
            self._ended = True
            self._show_position(self.seek_bar.maximum())

    def _failed(self, _error, detail: str) -> None:
        log.warning("Can't play %s: %s", self.item.path if self.item else None, detail)
        if self.item:
            self._pages.setCurrentIndex(3)
            self._enable(False)

    # Playing

    @property
    def playing(self) -> bool:
        return self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState

    def toggle(self) -> None:
        if not self._play.isEnabled():
            return
        if self.playing:
            self.player.pause()
            return
        self._seek_now()
        self._wanted, self._ended = None, False
        self.player.play()  # after the end, this starts over

    def seek(self, ms: int) -> None:
        if not self.seek_bar.isEnabled():
            return
        self._wanted = None
        self._seek_to = max(0, min(ms, self.seek_bar.maximum()))
        self._show_position(self._seek_to)
        if not self._seek_timer.isActive():
            self._seek_timer.start()

    def go_to_start(self) -> None:
        self.seek(0)

    def go_to_end(self) -> None:
        if self.item:
            self.seek(self.seek_bar.maximum() - round(self._frame_length() / 2000))

    def step(self, frames: int) -> None:
        """Move by whole frames. Aims at the middle of a frame so rounding can't miss it."""
        if not self._forward.isEnabled():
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
        if not frame.isValid() or not self._loaded or self.item.kind != "video":
            return
        self._frame_start = max(0, frame.startTime())
        if self._wanted is not None and abs(self._frame_start + self._frame_length() / 2 - self._wanted) < self._frame_length() / 2:
            self._wanted = None
        self.screen_view.show_frame(frame.toImage())

    def _position_changed(self, ms: int) -> None:
        if not self.seek_bar.isSliderDown() and self._seek_to is None and self._wanted is None and not self._ended:
            self._show_position(ms)

    def _show_position(self, ms: int) -> None:
        self.seek_bar.setValue(ms)
        self._show_time(ms / 1000)
        self.moved.emit(ms)

    def _show_time(self, seconds: float) -> None:
        self._time.setText(f"{clock(seconds)} / {clock(self.item.duration)}" if self.item else "")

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
        self._sound.setVolume(QAudio.convertVolume(self._volume.value() / 100, scale.LogarithmicVolumeScale, scale.LinearVolumeScale))
        silent = self._sound.isMuted() or self._volume.value() == 0
        self._mute.setIcon(icon("muted" if silent else "volume"))
        tip = "Unmute (M)" if self._sound.isMuted() else "Mute (M)"
        self._mute.setToolTip(tip)
        self._mute.setAccessibleName(tip)
