"""Running yt-dlp as a separate process, watched by a background thread.

This uses Python's own threads and processes on purpose. Qt's classes for the same
job (QProcess, QNetworkAccessManager) crashed the app when it closed.
"""

import logging
import os
import subprocess
import tempfile
import threading
import urllib.request
from collections.abc import Callable
from pathlib import Path

from ..core.paths import temp_dir

MAX_PICTURE = 5 * 1024**2
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)

log = logging.getLogger(__name__)


class Run(threading.Thread):
    """Calls `line` for each line of output and `ended` once, from this thread.
    After stop() it calls nothing."""

    def __init__(self, command: list[str], folder: Path, line: Callable[["Run", str], None], ended: Callable[["Run", int, str], None]):
        super().__init__(daemon=True)
        self._command, self._folder, self._line, self._ended = command, folder, line, ended
        self._process: subprocess.Popen | None = None
        self._lock = threading.Lock()
        self.stopped = False
        self.start()

    def run(self) -> None:
        work = str(temp_dir())  # not on the C: drive
        with tempfile.TemporaryFile(dir=work) as errors:
            try:
                with self._lock:
                    if self.stopped:
                        return
                    self._process = subprocess.Popen(
                        self._command, cwd=self._folder, env=os.environ | {"TEMP": work, "TMP": work}, stdin=subprocess.DEVNULL,
                        stdout=subprocess.PIPE, stderr=errors, creationflags=_NO_WINDOW, encoding="utf-8", errors="replace",
                    )  # fmt: skip
                for text in self._process.stdout:
                    if not self.stopped:
                        self._line(self, text)
                code = self._process.wait()
                errors.seek(0)
                message = errors.read().decode("utf-8", "replace")
            except OSError as e:
                code, message = 1, str(e)
        if not self.stopped:
            self._ended(self, code, message)

    def stop(self, wait: bool = False) -> None:
        with self._lock:
            self.stopped = True
            process = self._process
        if process and process.poll() is None:
            # yt-dlp starts FFmpeg and others. "/T" stops those too.
            kill = subprocess.Popen(["taskkill", "/PID", str(process.pid), "/T", "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=_NO_WINDOW)
            if wait:
                kill.wait(5)
        if wait:
            self.join(3)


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
