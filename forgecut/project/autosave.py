"""Keeps a copy of unsaved work, so a crash loses at most a minute.

The copy is a normal project file in `data/autosave`. The user's own file is only written
when they save. A copy that is still there when its ForgeCut is not running any more means
that it stopped unexpectedly.
"""

import logging
import os
import threading
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

import psutil
from PySide6.QtCore import QObject, QTimer

from ..core.paths import PROJECT_SUFFIX, autosave_dir
from ..plan.schema import new_id
from .model import Project
from .store import ProjectError, open_project, read_extra, write_project

log = logging.getLogger(__name__)
EVERY = 60_000  # milliseconds


@dataclass(frozen=True)
class Lost:
    """Work of a ForgeCut that stopped unexpectedly."""

    file: Path
    origin: Path | None  # the project it belongs to, when it was saved before
    when: datetime

    @property
    def name(self) -> str:
        return self.origin.stem if self.origin else "Untitled project"


class Autosave(QObject):
    def __init__(self, project: Callable[[], Project], parent: QObject | None = None):
        super().__init__(parent)
        self._project = project
        self.file = autosave_dir() / f"{new_id()}{PROJECT_SUFFIX}"
        self._last: tuple | None = None
        self._lock = threading.Lock()
        self._timer = QTimer(self, interval=EVERY)
        self._timer.timeout.connect(self.save)
        self._timer.start()

    def save(self) -> threading.Thread | None:
        """Only when something changed. It writes in the background, so nothing stutters."""
        project = self._project()
        now = (project.plan, tuple(project.media), tuple(project.versions), dict(project.extra))
        if not project.dirty or (self._last and self._last[0] is now[0] and self._last[1:] == now[1:]):
            return None
        self._last = now
        copy = Project(media=list(project.media), plan=project.plan, versions=list(project.versions), extra=dict(project.extra))
        thread = threading.Thread(target=self._write, args=(copy, project.path, self._last), daemon=True, name="autosave")
        thread.start()
        return thread

    def _write(self, copy: Project, origin: Path | None, this: tuple) -> None:
        with self._lock:
            if self._last is not this:
                return  # saved or closed meanwhile
            try:
                write_project(copy, self.file, origin=str(origin) if origin else None, session=_session())
            except ProjectError as e:
                log.warning("Autosave failed: %s", e)

    def clear(self) -> None:
        """The work is saved, or the user doesn't want it."""
        self._last = None
        with self._lock:
            self.file.unlink(missing_ok=True)

    def close(self) -> None:
        self._timer.stop()
        self.clear()

    def take_over(self, lost: Lost) -> Project:
        """Open the lost work. Its copy stays until this window saves or closes normally."""
        project = open_project(lost.file)
        os.replace(lost.file, self.file)
        project.path = lost.origin if lost.origin and lost.origin.parent.is_dir() else None
        project.dirty = True
        return project


def find_lost() -> list[Lost]:
    """The newest first."""
    found = []
    for file in autosave_dir().glob(f"*{PROJECT_SUFFIX}"):
        if _alive(read_extra(file, "session")):
            continue
        origin = read_extra(file, "origin")
        found.append(Lost(file, Path(origin) if origin else None, datetime.fromtimestamp(file.stat().st_mtime)))
    return sorted(found, key=lambda lost: lost.when, reverse=True)


def _session() -> list:
    return [os.getpid(), psutil.Process().create_time()]


def _alive(session: list | None) -> bool:
    try:
        return bool(session) and abs(psutil.Process(session[0]).create_time() - session[1]) < 2
    except (psutil.Error, TypeError, IndexError):
        return False
