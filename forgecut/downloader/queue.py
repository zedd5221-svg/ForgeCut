"""The download queue. It lives in the window's thread; the slow work happens in
background threads (see core/process.py) that report back through Qt signals."""

import logging
import shutil
import threading
import urllib.request
from enum import Enum, auto
from pathlib import Path
from uuid import uuid4

from PySide6.QtCore import QObject, QTimer, Signal

from ..core.paths import temp_dir
from ..core.process import Run
from . import ytdlp
from .ytdlp import DownloadError, Progress, VideoInfo

MAX_LOOKUPS = 3
MAX_DOWNLOADS = 2
MAX_PICTURE = 5 * 1024**2

log = logging.getLogger(__name__)


class State(Enum):
    LOOKING = auto()
    READY = auto()
    WAITING = auto()
    DOWNLOADING = auto()
    DONE = auto()
    FAILED = auto()


class Download(QObject):
    changed = Signal()
    picture_ready = Signal(bytes)

    def __init__(self, url: str):
        super().__init__()
        self.url = url
        self.state = State.LOOKING
        self.info: VideoInfo | None = None
        self.quality = ytdlp.BEST
        self.folder: Path | None = None
        self.progress = Progress()
        self.message = ""
        self.file: Path | None = None
        self.run: Run | None = None
        self.output: list[str] = []
        self.parts: Path | None = None  # holds the unfinished files

    @property
    def active(self) -> bool:
        return self.state in (State.WAITING, State.DOWNLOADING)

    def set(self, state: State, message: str = "") -> None:
        self.state, self.message = state, message
        self.changed.emit()


class DownloadQueue(QObject):
    added = Signal(object)  # Download
    removed = Signal(object)  # Download
    changed = Signal()
    finished = Signal(object)  # Download, with its file
    failed = Signal(object)  # Download
    updated = Signal(bool, str)  # whether the update worked, and a message for the user

    _line = Signal(object, str)  # Run, text
    _ended = Signal(object, int, str)  # Run, exit code, errors

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.items: list[Download] = []
        self._update: Run | None = None
        self._old_version = ""
        self._closed = False
        self._line.connect(self._line_arrived)
        self._ended.connect(self._run_ended)

    @property
    def active(self) -> list[Download]:
        return [d for d in self.items if d.active]

    @property
    def updating(self) -> bool:
        return self._update is not None

    @property
    def busy(self) -> bool:
        """Whether yt-dlp is in use right now."""
        return self.updating or any(d.run for d in self.items)

    # What the user can do

    def look_up(self, urls: list[str]) -> int:
        """Add links to the list. Returns how many were not in it yet."""
        have = {d.url for d in self.items}
        fresh = [url for url in dict.fromkeys(urls) if url not in have]
        for url in fresh:
            item = Download(url)
            item.changed.connect(self.changed)
            self.items.append(item)
            self.added.emit(item)
        self._next()
        return len(fresh)

    def start(self, item: Download, folder: Path) -> None:
        if item.state not in (State.READY, State.FAILED):
            return
        if item.info is None:  # the lookup is what failed
            item.set(State.LOOKING)
        else:
            if folder != item.folder:
                self._drop_parts(item)
            item.folder = folder
            item.set(State.WAITING)
        self._next()

    def cancel(self, item: Download) -> None:
        if item.active:
            self._stop(item)
            item.set(State.READY, "Cancelled")
            self._next()

    def remove(self, item: Download) -> None:
        self._stop(item)
        self.items.remove(item)
        self.removed.emit(item)
        self._next()

    def update_ytdlp(self) -> None:
        """New downloads wait until this is done, because it replaces yt-dlp's files."""
        if not self.busy:
            self._old_version = ytdlp.installed_version()
            self._update = self._run(ytdlp.update_command())
            self.changed.emit()

    def close(self) -> None:
        """Stop everything. Only an update goes on, because stopping halfway would break yt-dlp."""
        self._closed = True
        if self._update:
            self._update.stopped = True
        for item in self.items:
            self._stop(item, wait=True)

    # Running yt-dlp

    def _run(self, command: list[str], folder: Path | None = None) -> Run:
        return Run(command, folder or temp_dir(), self._line.emit, self._ended.emit)

    def _next(self) -> None:
        if not self.updating and not self._closed:
            looking = [d for d in self.items if d.state is State.LOOKING]
            running = [d for d in self.items if d.state is State.DOWNLOADING]
            waiting = [d for d in self.items if d.state is State.WAITING]
            for item in looking[:MAX_LOOKUPS]:
                if not item.run:
                    item.output = []
                    item.run = self._run(ytdlp.info_command(item.url))
            for item in waiting[: max(0, MAX_DOWNLOADS - len(running))]:
                self._begin_download(item)
        self.changed.emit()

    def _begin_download(self, item: Download) -> None:
        item.progress = Progress()
        try:
            if item.parts is None:
                item.parts = item.folder / f".forgecut-{uuid4().hex[:8]}"
            item.parts.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            log.warning("Can't write to %s: %s", item.folder, e)
            item.parts = None
            self._fail(item, "Can't save to this folder. Change the folder, then try again.")
            return
        item.run = self._run(ytdlp.download_command(item.url, item.quality), item.parts)
        item.set(State.DOWNLOADING)

    def _owner(self, run: Run) -> Download | None:
        """None when the item was cancelled or removed while the message was on its way."""
        return next((d for d in self.items if d.run is run), None)

    def _line_arrived(self, run: Run, text: str) -> None:
        item = self._owner(run)
        if item is None:
            return
        if item.state is State.LOOKING:
            item.output.append(text)
        elif item.progress.read(text):
            if "|size|" in text and self._too_big(item):
                self._next()
            else:
                item.changed.emit()

    def _too_big(self, item: Download) -> bool:
        needed, free = item.progress.space_needed, shutil.disk_usage(item.parts).free
        if needed <= free:
            return False
        self._stop(item)
        needed, free = (f"{n / 1024**3:.1f} GB" for n in (needed, free))
        self._fail(item, f"Not enough space: this needs about {needed} and the drive has {free} free. Change the folder, then try again.")
        return True

    def _run_ended(self, run: Run, code: int, errors: str) -> None:
        if run is self._update:
            self._update_ended(code, errors)
        elif item := self._owner(run):
            item.run = None
            if code != 0:
                log.warning("yt-dlp failed on %s: %s", item.url, errors[-2000:])
                self._fail(item, ytdlp.explain(errors))
            elif item.state is State.LOOKING:
                self._looked_up(item)
            else:
                self._collect(item)
        self._next()

    def _looked_up(self, item: Download) -> None:
        output, item.output = "".join(item.output), []
        try:
            item.info = ytdlp.read_info(output)
        except DownloadError as e:
            self._fail(item, str(e))
            return
        item.set(State.READY)
        threading.Thread(target=self._get_picture, args=(item, item.info.thumbnail), daemon=True).start()

    def _get_picture(self, item: Download, url: str) -> None:
        data = fetch_picture(url)
        if data and not self._closed:
            item.picture_ready.emit(data)

    def _update_ended(self, code: int, errors: str) -> None:
        self._update = None
        now = ytdlp.installed_version()
        if code != 0:
            log.warning("yt-dlp update failed: %s", errors[-2000:])
            self.updated.emit(False, "The update failed. Check your internet, then try again.")
        elif now == self._old_version:
            self.updated.emit(True, f"yt-dlp is up to date ({now})")
        else:
            self.updated.emit(True, f"yt-dlp was updated to {now}")

    # Files

    def _collect(self, item: Download, tries: int = 10) -> None:
        """Move the finished file out of its work folder, without replacing another file."""
        if item.parts is None or item.state is not State.DOWNLOADING:  # cancelled meanwhile
            return
        try:
            made = [f for f in item.parts.iterdir() if f.is_file() and f.suffix not in (".part", ".ytdl")]
            if not made:
                self._fail(item, ytdlp.explain(""))
                return
            file = max(made, key=lambda f: f.stat().st_size)
            item.file = file.rename(free_name(item.folder / file.name))
        except OSError as e:
            if tries:  # virus scanners hold on to new files for a moment
                QTimer.singleShot(300, self, lambda: self._collect(item, tries - 1))
                return
            log.warning("Can't move the download of %s: %s", item.url, e)
            self._fail(item, "The video was downloaded, but it can't be saved in this folder. Change the folder, then try again.")
            return
        self._drop_parts(item)
        item.set(State.DONE)
        self.finished.emit(item)
        self._next()

    def _fail(self, item: Download, message: str) -> None:
        item.set(State.FAILED, message)
        self.failed.emit(item)

    def _stop(self, item: Download, wait: bool = False) -> None:
        run, item.run = item.run, None
        if run:
            run.stop(wait)
        self._drop_parts(item, wait)

    def _drop_parts(self, item: Download, wait: bool = False) -> None:
        folder, item.parts = item.parts, None
        if folder:
            self._delete(folder, 0 if wait else 20)

    def _delete(self, folder: Path, tries: int) -> None:
        shutil.rmtree(folder, ignore_errors=True)
        if folder.exists() and tries:  # a stopped program can hold its files a little longer
            QTimer.singleShot(300, self, lambda: self._delete(folder, tries - 1))


def free_name(path: Path) -> Path:
    """The same path, or "name (2).mp4" and so on when it is taken."""
    new, number = path, 1
    while new.exists():
        number += 1
        new = path.with_name(f"{path.stem} ({number}){path.suffix}")
    return new

def fetch_picture(url: str) -> bytes | None:
    """A thumbnail, or None. Only for a background thread."""
    if not url.startswith("https://"):
        return None
    try:
        with urllib.request.urlopen(url, timeout=10) as answer:
            data = answer.read(MAX_PICTURE + 1)
        return data if len(data) <= MAX_PICTURE else None
    except (OSError, ValueError) as e:
        log.info("No thumbnail: %s", e)
        return None
