"""Starts the export program for the window, and passes on how far it is."""

import json
import logging
import shutil
import time
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from ..core.paths import app_dir, temp_dir
from ..core.process import Run, python_exe
from ..plan.schema import new_id
from .worker import ExportJob

log = logging.getLogger(__name__)


def new_folder() -> Path:
    folder = temp_dir() / f"export-{new_id()}"
    folder.mkdir()
    return folder


def worker_command(job_file: Path) -> list[str]:
    return [python_exe(), "-X", "utf8", "-u", "-m", "forgecut.render.worker", str(job_file)]


def megabits(width: int, height: int, fps: float) -> float:
    """About how large a second becomes. Measured on normal videos, with some room."""
    return max(1.5, width * height * min(fps, 60) ** 0.7 * 8e-7) + 0.2


class Exporter(QObject):
    progress = Signal(str, float, float)  # "sound" or "video", 0 to 1, seconds left (-1: not known yet)
    encoder = Signal(str)  # its name
    finished = Signal(object)  # Path
    failed = Signal(str)  # message for the user

    _line = Signal(object, str)
    _ended = Signal(object, int, str)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.job: ExportJob | None = None
        self._run: Run | None = None
        self._error = ""
        self._began = 0.0
        self._line.connect(self._line_arrived)
        self._ended.connect(self._run_ended)

    @property
    def busy(self) -> bool:
        return self._run is not None

    def start(self, job: ExportJob) -> None:
        self.job, self._error, self._began = job, "", 0.0
        file = job.folder / "job.json"
        file.write_text(job.model_dump_json(), encoding="utf-8")
        self._run = Run(worker_command(file), app_dir(), self._line.emit, self._ended.emit)

    def cancel(self) -> None:
        """The unfinished video is removed too."""
        if self._run:
            run, self._run = self._run, None
            run.stop(wait=True)
            self._clean()

    def _clean(self) -> None:
        self.job.out.with_name(self.job.out.name + ".part").unlink(missing_ok=True)
        shutil.rmtree(self.job.folder, ignore_errors=True)

    def _line_arrived(self, run: Run, text: str) -> None:
        if run is not self._run:
            return
        try:
            said = json.loads(text)
        except ValueError:
            return
        if not isinstance(said, dict):
            return
        self._error = said.get("error", self._error)
        if "encoder" in said:
            self._began = time.monotonic()
            self.encoder.emit(said["encoder"])
        if said.get("stage") in ("sound", "video"):
            done, passed = said["done"], time.monotonic() - self._began
            left = passed / done * (1 - done) if self._began and done > 0.01 and passed > 1.5 else -1
            self.progress.emit(said["stage"], done, left)

    def _run_ended(self, run: Run, code: int, errors: str) -> None:
        if run is not self._run:
            return
        self._run = None
        log.log(logging.INFO if code == 0 else logging.WARNING, "Export ended with %s:\n%s", code, errors[-3000:].strip())
        self._clean()
        if code == 0:
            self.finished.emit(self.job.out)
        else:
            self.failed.emit(self._error or "Something went wrong. The log has details (Help > Open log folder).")
