"""Preview copies: the sound of every file as plain samples, and a smaller video that can
jump to any moment at once. They are made in the background and kept in `data/cache`.

The export never uses the small videos. The originals are never changed.
"""

import logging
import shutil
import threading
from collections.abc import Callable, Collection
from pathlib import Path

import numpy as np
from PySide6.QtCore import QObject, Signal

from ..analysis.result import file_key
from ..core.ffmpeg import FFmpegError, stream_tool
from ..core.paths import previews_dir, sound_dir
from ..project.model import MediaItem
from .picture import picture_filters
from . import clean
from .sound import open_sound, sound_file, unpack, waveform

log = logging.getLogger(__name__)
GB = 1024**3
MOST_SPACE = 20 * GB  # for all copies together; the ones that weren't used for longest go first
KEEP_FREE = 3 * GB


def copy_file(item: MediaItem, height: int) -> Path:
    return previews_dir() / f"{file_key(item.path)}-{height}.mp4"


def copy_size(item: MediaItem, height: int) -> tuple[int, int]:
    """`height` counts for the short side, so vertical videos are as sharp as wide ones."""
    scale = min(1, height / max(1, min(item.width, item.height)))
    return max(2, round(item.width * scale / 2) * 2), max(2, round(item.height * scale / 2) * 2)


def copy_args(item: MediaItem, height: int, out: Path) -> list[str | Path]:
    # A full picture every 12 frames makes jumping quick. The times of the frames stay as they are.
    width, high = copy_size(item, height)
    return [
        "-v", "error", "-y", "-i", item.path, "-map", "0:V:0", "-an", "-sn",
        "-vf", f"{picture_filters(item, width, high)},setsar=1,format=yuv420p", "-fps_mode", "passthrough",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "22", "-g", "12", "-bf", "0", "-video_track_timescale", "90000",
        "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-color_range", "tv",
        "-progress", "pipe:1", "-stats_period", "0.3", "-f", "mp4", out,
    ]  # fmt: skip


def make_copy(item: MediaItem, height: int, progress: Callable[[float], None], stopped: Callable[[], bool]) -> Path | None:
    """Does nothing when it is there already. None when it was stopped or there is no room."""
    file = copy_file(item, height)
    if file.is_file():
        file.touch()  # used again
        return file
    if shutil.disk_usage(file.parent).free < KEEP_FREE + item.size:
        log.warning("No room for a preview copy of %s", item.path.name)
        return None
    draft, rest = file.with_suffix(".part"), b""
    try:
        for piece in stream_tool("ffmpeg", copy_args(item, height, draft), 32, background=True):
            if stopped():
                return None
            *lines, rest = (rest + piece).split(b"\n")
            for line in lines:
                name, _, value = line.partition(b"=")
                if name == b"out_time_us" and value.strip().isdigit():
                    progress(min(1, int(value) / 1e6 / item.duration))
        draft.replace(file)
    finally:
        draft.unlink(missing_ok=True)
    return file


def tidy_up(keep: set[Path]) -> None:
    """Old copies can always be made again."""
    files = [f for folder in (previews_dir(), sound_dir()) for f in folder.iterdir() if f.is_file()]
    for part in [f for f in files if f.suffix == ".part"]:
        _remove(part)
    files = sorted((f for f in files if f.suffix in (".mp4", ".pcm", ".npy")), key=lambda f: f.stat().st_mtime)
    total = sum(f.stat().st_size for f in files)
    for file in files:
        if total <= MOST_SPACE:
            break
        if file not in keep:
            total -= file.stat().st_size
            _remove(file)


def _remove(file: Path) -> None:
    try:
        file.unlink()
    except OSError:
        pass  # another ForgeCut uses it


class Copies(QObject):
    """Makes what the files on the timeline need, one after another."""

    changed = Signal()  # something is ready to use
    progress = Signal(str, float)  # what is being made, 0 to 1. Empty when all is done

    _made = Signal(int, str, str, object)  # round, media id, "sound" or "picture", the result

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.sounds: dict[str, np.ndarray] = {}
        self.waves: dict[str, np.ndarray] = {}
        self.files: dict[str, Path] = {}
        self.cleaned: dict[str, tuple[np.ndarray, np.ndarray]] = {}  # see `clean.py`
        self._have: set[tuple[str, str, int]] = set()  # also what failed, so it isn't tried for ever
        self._jobs: list[tuple[str, MediaItem, int]] = []
        self._round = 0  # results from before a change of project don't count
        self._closed = False
        self._check = threading.Condition()
        self._thread: threading.Thread | None = None
        self._made.connect(self._arrived)

    def need(self, items: list[MediaItem], height: int, clean: Collection[str] = (), silent: Collection[str] = ()) -> None:
        """`clean` are the ids of the files whose sound is also needed without noise, and `silent` of those that are only looked at."""
        with self._check:
            for kind in ("sound", "clean", "picture"):  # the sound is quick, and without it the edit is silent
                for item in items:
                    mark = (kind, item.id, height if kind == "picture" else 0)
                    wanted = item.kind == "video" if kind == "picture" else item.has_audio and item.id not in silent and (kind == "sound" or item.id in clean)
                    if wanted and mark not in self._have and item.path.is_file():
                        self._have.add(mark)
                        self._jobs.append((kind, item, height))
            self._check.notify()
        if self._jobs and self._thread is None:
            self._thread = threading.Thread(target=self._work, daemon=True, name="copies")
            self._thread.start()

    def forget(self, media_id: str) -> None:
        with self._check:
            self._have = {mark for mark in self._have if mark[1] != media_id}
            self._jobs = [job for job in self._jobs if job[1].id != media_id]
        self.sounds.pop(media_id, None)
        self.waves.pop(media_id, None)
        self.files.pop(media_id, None)
        self.cleaned.pop(media_id, None)

    def start_over(self) -> None:
        with self._check:
            self._round += 1
            self._jobs.clear()
            self._have.clear()
        self.sounds, self.waves, self.files, self.cleaned = {}, {}, {}, {}

    def close(self) -> None:
        with self._check:
            self._closed = True
            self._round += 1
            self._jobs.clear()
            self._check.notify()
        if self._thread:
            self._thread.join(5)

    def _work(self) -> None:
        tidy_up(set())
        while True:
            with self._check:
                while not self._jobs and not self._closed:
                    self._check.wait()
                if self._closed:
                    return
                (kind, item, height), this = self._jobs.pop(0), self._round
            result = None
            try:
                if kind == "sound":
                    ready = sound_file(item).is_file()
                    found = unpack(item, (lambda _: None) if ready else lambda done: self._tell(this, f"Preparing the sound of {item.path.name}", done), lambda: this != self._round)
                    result = open_sound(found) if found else None
                    if result is not None:
                        result = result, waveform(item, result)
                elif kind == "clean":
                    if unpack(item, stopped=lambda: this != self._round) and clean.clean(item, lambda done: self._tell(this, f"Cleaning the sound of {item.path.name}", done), lambda: this != self._round):
                        result = clean.open_clean(item)
                else:
                    result = make_copy(item, height, lambda done: self._tell(this, f"Making a smooth preview of {item.path.name}", done), lambda: this != self._round)
            except (FFmpegError, OSError, ValueError) as e:
                log.warning("No preview copy (%s) of %s: %s", kind, item.path.name, e)
            if self._closed:
                return
            self._made.emit(this, item.id, kind, result)

    def _tell(self, this: int, text: str, done: float) -> None:
        if this == self._round and not self._closed:
            self.progress.emit(text, done)

    def _arrived(self, this: int, media_id: str, kind: str, result) -> None:
        if this != self._round:
            return
        if result is not None:
            if kind == "sound":
                self.sounds[media_id], self.waves[media_id] = result
            elif kind == "clean":
                self.cleaned[media_id] = result
            else:
                self.files[media_id] = result
            self.changed.emit()
        if not self._jobs:
            self.progress.emit("", 1)
