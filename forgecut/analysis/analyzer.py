"""Runs the analysis for the window, one file at a time, and remembers the results.

It lives in the window's thread. The work happens in a separate program (worker.py)."""

import json
import logging
import threading
from dataclasses import dataclass, field

from PySide6.QtCore import QObject, Signal

from ..core.paths import app_dir
from ..core.process import Run, program
from ..project.model import MediaItem
from . import result
from .result import Analysis
from .worker import Job

log = logging.getLogger(__name__)


@dataclass
class Work:
    """One file that is being analyzed, or waits for its turn."""

    job: Job
    run: Run | None = None
    steps: list[str] = field(default_factory=list)
    step: str = ""  # empty while it waits
    done: float = 0.0  # 0 to 1, of this step
    error: str = ""
    ended: bool = False  # only its results still have to be read

    @property
    def id(self) -> str:
        return self.job.item.id


def worker_command(job: Job) -> list[str]:
    return program("forgecut.analysis.worker", job.model_dump_json())


class Analyzer(QObject):
    changed = Signal(str)  # media id: its progress or its results
    failed = Signal(str, str)  # media id, message for the user

    _line = Signal(object, str)  # Run, text
    _ended = Signal(object, int, str)  # Run, exit code, errors
    _loaded = Signal(object, object)  # MediaItem, Analysis

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.queue: list[Work] = []
        self._items: dict[str, MediaItem] = {}  # to notice results of a file that was replaced
        self._results: dict[str, Analysis] = {}
        self._closed = False
        self._line.connect(self._line_arrived)
        self._ended.connect(self._run_ended)
        self._loaded.connect(self._results_arrived)

    def result(self, media_id: str) -> Analysis | None:
        """None while the saved results are still being read."""
        return self._results.get(media_id)

    def work(self, media_id: str) -> Work | None:
        return next((w for w in self.queue if w.id == media_id), None)

    def look(self, item: MediaItem) -> None:
        """Read what an earlier analysis found."""
        if self._items.get(item.id) != item:
            self._items[item.id] = item
            self._read(item)

    def analyze(self, item: MediaItem, model: str, language: str, card: bool) -> None:
        if not self.work(item.id):
            self._items[item.id] = item
            self.queue.append(Work(Job(item=item, model=model, language=language, card=card)))
            self._next()
            self.changed.emit(item.id)

    def listen_to_music(self, item: MediaItem) -> None:
        """Only what music needs. The speech model isn't used."""
        if not self.work(item.id):
            self._items[item.id] = item
            self.queue.append(Work(Job(item=item, model="", language="", card=False, music=True)))
            self._next()
            self.changed.emit(item.id)

    def look_at_style(self, item: MediaItem) -> None:
        """How a finished video is made. The speech model isn't used."""
        if not self.work(item.id):
            self._items[item.id] = item
            self.queue.append(Work(Job(item=item, model="", language="", card=False, style=True)))
            self._next()
            self.changed.emit(item.id)

    def hear_song(self, item: MediaItem, model: str, language: str, card: bool, lyrics: str = "") -> None:
        """What is sung and when, the beat, and how strong the music is."""
        if not self.work(item.id):
            self._items[item.id] = item
            self.queue.append(Work(Job(item=item, model=model, language=language, card=card, song=True, lyrics=lyrics)))
            self._next()
            self.changed.emit(item.id)

    def cancel(self, media_id: str) -> None:
        """The parts that were done stay."""
        if work := self.work(media_id):
            self.queue.remove(work)
            if work.run:
                work.run.stop()
                self._read(work.job.item)
            self.changed.emit(media_id)
            self._next()

    def forget(self, media_id: str) -> None:
        """The file was removed from the project, or another one took its place."""
        self.cancel(media_id)
        self._items.pop(media_id, None)
        self._results.pop(media_id, None)

    def start_over(self) -> None:
        for work in self.queue:
            if work.run:
                work.run.stop()
        self.queue.clear()
        self._items.clear()
        self._results.clear()

    def close(self) -> None:
        self._closed = True
        for work in self.queue:
            if work.run:
                work.run.stop(wait=True)
        self.queue.clear()

    def _next(self) -> None:
        if self.queue and not self._closed and not self.queue[0].run:
            work = self.queue[0]
            work.run = Run(worker_command(work.job), app_dir(), self._line.emit, self._ended.emit, background=True)

    def _owner(self, run: Run) -> Work | None:
        """None when it was cancelled while the message was on its way."""
        return next((w for w in self.queue if w.run is run), None)

    def _line_arrived(self, run: Run, text: str) -> None:
        work = self._owner(run)
        try:
            said = json.loads(text)
        except ValueError:
            return
        if work is None or not isinstance(said, dict):
            return
        work.steps = said.get("steps", work.steps)
        work.step, work.done = said.get("stage", work.step), said.get("done", work.done)
        work.error = said.get("error", work.error)
        self.changed.emit(work.id)

    def _run_ended(self, run: Run, code: int, errors: str) -> None:
        work = self._owner(run)
        if work is None:
            return
        log.log(logging.INFO if code == 0 else logging.WARNING, "Analysis of %s ended with %s:\n%s", work.job.item.path.name, code, errors[-3000:].strip())
        if code != 0 and not work.error and work.job.card:
            # It crashed without a word. Graphics drivers do that, so try once without them.
            work.job = work.job.model_copy(update={"card": False})
            work.run = None
            self._next()
            return
        work.ended = True  # it stays in the queue until its results are read, so the window doesn't flicker
        if code != 0:
            work.error = work.error or "Something went wrong. The log has details (Help > Open log folder)."
        self._read(work.job.item)

    def _read(self, item: MediaItem) -> None:
        threading.Thread(target=self._read_now, args=(item,), daemon=True).start()

    def _read_now(self, item: MediaItem) -> None:
        try:
            found = result.load(result.file_key(item.path))
        except OSError:  # the file is gone
            found = Analysis()
        if not self._closed:
            self._loaded.emit(item, found)

    def _results_arrived(self, item: MediaItem, found: Analysis) -> None:
        if self._items.get(item.id) != item:
            return
        self._results[item.id] = found
        work = self.work(item.id)
        if work and work.ended:
            self.queue.remove(work)
            if work.error:
                self.failed.emit(item.id, work.error)
            self._next()
        self.changed.emit(item.id)
