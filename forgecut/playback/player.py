"""Plays the edit. The sound card is the clock, so picture and sound stay together.

One background thread makes the pictures and mixes the sound a little ahead of time.
The window's thread only shows and plays what is ready.
"""

import logging
import threading
import time
from collections import deque

import numpy as np
from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtGui import QImage
from PySide6.QtMultimedia import QAudioFormat, QAudioSink, QMediaDevices

from ..render.sound import FRAME, RATE, Mixer, to_bytes
from .pictures import Pictures, Scene

log = logging.getLogger(__name__)

AHEAD = 4  # pictures made before they are needed
SOUND_AHEAD = 0.6  # seconds mixed before they are needed
SOUND_BUFFER = 0.3  # seconds inside the sound card's own buffer
PIECE = RATE // 20
SPEEDS = (1, 2, 4)


class Clock:
    """Tells which second of the edit plays now. Without a sound card it uses the PC's clock."""

    def __init__(self, start: float, speed: float, volume: float):
        self.start, self.speed = start, speed
        self._sink = self._out = None
        self._began = time.perf_counter()
        self._rest = b""
        self._sent = 0
        device = QMediaDevices.defaultAudioOutput()  # asked every time, because headphones come and go
        kind = QAudioFormat()
        kind.setSampleRate(RATE)
        kind.setChannelCount(2)
        kind.setSampleFormat(QAudioFormat.SampleFormat.Int16)
        if not device.isNull() and device.isFormatSupported(kind):
            self._sink = QAudioSink(device, kind)
            self._sink.setBufferSize(round(SOUND_BUFFER * RATE) * FRAME)
            self._sink.setVolume(volume)

    def set_volume(self, volume: float) -> None:
        if self._sink:
            self._sink.setVolume(volume)

    def begin(self) -> None:
        """Called when the first sound is ready, so nothing is late."""
        self._began = time.perf_counter()
        if self._sink:
            self._out = self._sink.start()
            if self._out is None or self._sink.error().name != "NoError":  # comparing with QAudio.Error is never equal in this Qt
                log.warning("The sound can't be played: %s", self._sink.error())
                self._sink = self._out = None

    def now(self) -> float:
        if self._sink and self._out:
            passed = self._sink.processedUSecs() / 1e6
        else:
            passed = time.perf_counter() - self._began
        return self.start + passed * self.speed

    def feed(self, sound: deque) -> int:
        """Hands over what fits, and says how many bytes that were."""
        if not self._sink or not self._out:
            sound.clear()
            return 0
        taken = 0
        room = self._sink.bytesFree() // FRAME * FRAME
        while room > 0 and (self._rest or sound):
            piece = self._rest or sound.popleft()
            count = max(0, self._out.write(piece[:room]))
            self._rest = piece[count:]
            taken += count
            room -= count
            if not count:
                break
        return taken

    def stop(self) -> None:
        if self._sink:
            self._sink.reset()
            self._sink = self._out = None


class EditPlayer(QObject):
    picture = Signal(object)  # QImage
    moved = Signal(float)  # seconds of the edit
    playing_changed = Signal(bool)
    ended = Signal()

    _made = Signal(int, int, object)  # version, frame, QImage

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.scene: Scene | None = None
        self.frame = 0
        self.speed = 1.0
        self._sounds: dict[str, np.ndarray] = {}
        self._size = (640, 360)
        self._volume = 0.8
        self._clock: Clock | None = None
        self._started = False
        self._made.connect(self._still_arrived)
        self._timer = QTimer(self, interval=6)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._tick)
        self._maker = _Maker(self._made.emit)

    # What to play

    def set_scene(self, scene: Scene | None, sounds: dict[str, np.ndarray], at: float | None = None) -> None:
        """Another version of the plan. Playing goes on from the same moment, or from `at`."""
        at, playing = self.position if at is None else at, self.playing
        self._stop_clock()
        self.scene, self._sounds = scene, sounds
        last = max(0, scene.frames - 1) if scene else 0
        self.frame = min(round(at * scene.shape.fps), last) if scene else 0
        self._maker.use(scene)
        if scene is None or not scene.frames:
            if playing:
                self.playing_changed.emit(False)
            if scene:
                self._show_still()
        elif playing:
            self._start_clock()
        else:
            self._show_still()

    def set_size(self, width: int, height: int) -> None:
        """How large the pictures are needed."""
        size = (max(2, width), max(2, height))
        if size != self._size:
            self._size = size
            if self.scene and not self.playing:
                self._show_still()

    @property
    def volume(self) -> float:
        return self._volume

    def set_volume(self, volume: float) -> None:
        self._volume = volume
        if self._clock:
            self._clock.set_volume(self._heard)

    @property
    def _heard(self) -> float:
        return self._volume

    @property
    def length(self) -> float:
        return self.scene.order.length if self.scene else 0.0

    @property
    def position(self) -> float:
        return self.frame / self.scene.shape.fps if self.scene else 0.0

    @property
    def playing(self) -> bool:
        return self._clock is not None

    # Playing

    def play(self, speed: float = 1.0) -> None:
        if not self.scene or not self.scene.frames:
            return
        was = self.playing
        self._stop_clock()
        if speed > 0 and self.frame >= self.scene.frames - 1:
            self.frame = 0
        self.speed = speed
        self._start_clock()
        if not was:
            self.playing_changed.emit(True)

    def pause(self) -> None:
        if self.playing:
            self._stop_clock()
            self.playing_changed.emit(False)
            self._show_still()

    def seek(self, seconds: float) -> None:
        if self.scene:
            self.go_to(int(seconds * self.scene.shape.fps + 0.5001))

    def step(self, frames: int) -> None:
        self.pause()
        self.go_to(self.frame + frames)

    def go_to(self, frame: int) -> None:
        if not self.scene:
            return
        self.frame = min(max(0, frame), max(0, self.scene.frames - 1))
        self.moved.emit(self.position)
        if self.playing:
            self._stop_clock()
            self._start_clock()
        else:
            self._show_still()

    def close(self) -> None:
        self._stop_clock()
        self._maker.close()

    def _show_still(self) -> None:
        self._maker.still(self.frame, self._size)

    def _still_arrived(self, version: int, frame: int, image: QImage) -> None:
        if version == self._maker.version and not self.playing:
            self.picture.emit(image)

    def _start_clock(self) -> None:
        self._clock = Clock(self.position, self.speed, self._heard)
        self._started = False
        self._maker.play(self.frame, self.speed, Mixer(self.scene.order, self._sounds, extra=self.scene.extra, level=self.scene.level), self._size)
        self._timer.start()

    def _stop_clock(self) -> None:
        self._timer.stop()
        if self._clock:
            self._clock.stop()
            self._clock = None
            self._maker.rest()

    def _tick(self) -> None:
        maker, clock = self._maker, self._clock
        if not self._started:
            if not maker.ready:
                return
            self._started = True
            clock.feed(maker.sound)
            clock.begin()
        clock.feed(maker.sound)
        maker.wake()
        fps, last = self.scene.shape.fps, self.scene.frames - 1
        now = clock.now()
        frame = min(max(0, int(now * fps + 1e-3)), last)
        maker.now = frame
        image = None
        while maker.pictures and (maker.pictures[0][0] <= frame if self.speed > 0 else maker.pictures[0][0] >= frame):
            image = maker.pictures.popleft()[1]
        if image is not None:
            self.picture.emit(image)
        if frame != self.frame:
            self.frame = frame
            self.moved.emit(self.position)
        if now >= self.length if self.speed > 0 else now <= 0:
            self.pause()
            self.ended.emit()


class _Maker(threading.Thread):
    """Makes the pictures and mixes the sound. `pictures` and `sound` are filled here and emptied by the player."""

    def __init__(self, made):
        super().__init__(daemon=True, name="pictures")
        self.pictures: deque[tuple[int, QImage]] = deque()
        self.sound: deque[bytes] = deque()
        self.version = 0  # goes up with every new wish; older work is thrown away
        self.now = 0  # the frame on screen while playing
        self.ready = False
        self._made = made
        self._scene: Scene | None = None
        self._wish: tuple | None = None
        self._check = threading.Condition()
        self._closed = False
        self.start()

    def use(self, scene: Scene | None) -> None:
        self._new(None, scene=scene)

    def still(self, frame: int, size: tuple[int, int]) -> None:
        self._new(("still", frame, size))

    def play(self, frame: int, speed: float, mixer: Mixer, size: tuple[int, int]) -> None:
        self.now = frame
        self._new(("play", frame, speed, mixer, size))

    def rest(self) -> None:
        self._new(None)

    def wake(self) -> None:
        with self._check:
            self._check.notify()

    def close(self) -> None:
        with self._check:
            self._closed = True
            self.version += 1
            self._check.notify()
        self.join(5)

    def _new(self, wish: tuple | None, **scene) -> None:
        with self._check:
            self.version += 1
            self._wish, self.ready = wish, False
            self.pictures, self.sound = deque(), deque()
            if scene:
                self._scene = scene["scene"]
            self._check.notify()

    def run(self) -> None:
        pictures = Pictures()
        used: Scene | None = None
        while not self._closed:
            with self._check:
                while self._wish is None and not self._closed and self._scene is used:
                    self._check.wait()
                wish, scene, version = self._wish, self._scene, self.version
                if wish and wish[0] == "still":
                    self._wish = None
            if used is not None and _files(scene) != _files(used):
                pictures.close()  # let go of files that aren't used any more
            used = scene
            if self._closed or wish is None or scene is None:
                continue
            try:
                if wish[0] == "still":
                    self._make_still(pictures, scene, version, *wish[1:])
                else:
                    self._make_playing(pictures, scene, version, *wish[1:])
            except Exception:
                log.exception("Could not make a picture")
                with self._check:
                    if version == self.version:
                        self._wish = None
        pictures.close()

    def _old(self, version: int) -> bool:
        return version != self.version

    def _make_still(self, pictures: Pictures, scene: Scene, version: int, frame: int, size: tuple[int, int]) -> None:
        image = pictures.make(scene, frame, *size, stale=lambda: self._old(version))
        if image is not None and not self._closed:
            self._made(version, frame, image)

    def _make_playing(self, pictures: Pictures, scene: Scene, version: int, frame: int, speed: float, mixer: Mixer, size: tuple[int, int]) -> None:
        shown, sound = self.pictures, self.sound
        heard = round(frame / scene.shape.fps * RATE)  # the next sound to mix, in samples of the edit
        ahead, step = AHEAD, 1 if speed > 0 else -1
        next_frame, mixed = frame, 0
        while not self._old(version):
            busy = False
            while sum(map(len, tuple(sound))) < SOUND_AHEAD * RATE * FRAME and mixed < SOUND_AHEAD * RATE * FRAME * 1000 and not self._old(version):
                sound.append(_piece(mixer, heard, speed))
                heard += round(PIECE * speed)
                mixed += PIECE * FRAME
                busy = True
            if len(shown) < ahead and 0 <= next_frame < scene.frames:
                late = self.now - next_frame if step > 0 else next_frame - self.now
                if late > 0 and self.ready:  # skip what can't be shown in time any more
                    next_frame += step * late
                image = pictures.make(scene, next_frame, *size, stale=lambda: self._old(version))
                if image is None or self._old(version):
                    return
                shown.append((next_frame, image))
                next_frame += step * max(1, round(abs(speed) / 1.01) if abs(speed) > 1 else 1)
                busy = True
            if len(shown) >= 2 or not 0 <= next_frame < scene.frames:
                self.ready = True
            if not busy:
                with self._check:
                    if version == self.version:
                        self._check.wait(0.05)


def _piece(mixer: Mixer, start: int, speed: float) -> bytes:
    if speed == 1:
        return to_bytes(mixer.read(start, PIECE))
    if speed < 0:
        return bytes(PIECE * FRAME)  # speech backwards is only noise
    fast = mixer.read(start, round(PIECE * speed))
    return to_bytes(fast[(np.arange(PIECE) * speed).astype(int)])


def _files(scene: Scene | None) -> set:
    return {scene.files.get(m, scene.media[m].path) for m in {c.edit.media_id for c in scene.order.clips} if m in scene.media} if scene else set()
