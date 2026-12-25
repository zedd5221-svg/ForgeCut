"""Adding media in the background, so the window never freezes."""

import logging
from pathlib import Path

from PySide6.QtCore import QObject, QRunnable, QThreadPool, Signal

from ..project.model import MediaItem
from .probe import MEDIA_TYPES, MediaError, probe
from .thumbs import make_thumb

log = logging.getLogger(__name__)


def media_in(paths: list[Path]) -> list[Path]:
    """The files to add. A folder stands for the media files directly inside it."""
    files: list[Path] = []
    for path in paths:
        if path.is_dir():
            files += sorted(p for p in path.iterdir() if p.is_file() and p.suffix.lower() in MEDIA_TYPES)
        else:
            files.append(path)
    return files


class Importer(QObject):
    """Every signal starts with the batch number. A result from an old batch belongs
    to a project that was closed meanwhile, so the window ignores it."""

    probed = Signal(int, Path, object)  # batch, path, MediaItem
    failed = Signal(int, Path, str)  # batch, path, message for the user
    thumb_ready = Signal(int, str, object)  # batch, media id, Path or None

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.batch = 0
        self._pool = QThreadPool(self)
        self._pool.setMaxThreadCount(3)

    def add(self, paths: list[Path]) -> None:
        for path in paths:
            self._pool.start(_Job(self, self.batch, path=path))

    def make_thumbs(self, items: list[MediaItem]) -> None:
        for item in items:
            self._pool.start(_Job(self, self.batch, item=item))

    def start_over(self) -> None:
        self.batch += 1
        self._pool.clear()

    def close(self) -> None:
        self.start_over()
        self._pool.waitForDone(5000)


class _Job(QRunnable):
    def __init__(self, owner: Importer, batch: int, path: Path | None = None, item: MediaItem | None = None):
        super().__init__()
        self._owner, self._batch, self._path, self._item = owner, batch, path, item

    def run(self) -> None:
        item = self._item
        if item is None:
            try:
                item = probe(self._path)
            except MediaError as e:
                self._owner.failed.emit(self._batch, self._path, str(e))
                return
            except Exception:
                log.exception("Could not read %s", self._path)
                self._owner.failed.emit(self._batch, self._path, "Something went wrong while reading it. The log has details.")
                return
            self._owner.probed.emit(self._batch, self._path, item)
        if self._batch == self._owner.batch:
            self._owner.thumb_ready.emit(self._batch, item.id, make_thumb(item))
