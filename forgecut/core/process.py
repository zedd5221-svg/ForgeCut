"""Running a slow program (yt-dlp, the analysis) as a separate process, watched by a background thread.

This uses Python's own threads and processes on purpose. Qt's classes for the same
job (QProcess, QNetworkAccessManager) crashed the app when it closed.
"""

import os
import subprocess
import sys
import tempfile
import threading
from collections.abc import Callable
from pathlib import Path

from .paths import app_dir, temp_dir

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_LOW_PRIORITY = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)


def python_exe() -> str:
    """The app itself runs with pythonw.exe, which has no output to read."""
    return str(Path(sys.executable).with_name("python.exe"))


def program(module: str, *args: str, alone: bool = False) -> list[str]:
    """The command for one of our programs that work beside the window. In the packaged app, `ForgeCutWorker.exe` starts them: see `forgecut/programs.py`.
    `alone` keeps Python from loading files that happen to be in the folder where it works. The packaged one never does."""
    if getattr(sys, "frozen", False):
        return [str(app_dir() / "ForgeCutWorker.exe"), module, *args]
    return [python_exe(), *(["-I"] if alone else []), "-X", "utf8", "-u", "-m", module, *args]


class Run(threading.Thread):
    """Calls `line` for each line of output and `ended` once, from this thread.
    After stop() it calls nothing."""

    def __init__(self, command: list[str], folder: Path, line: Callable[["Run", str], None], ended: Callable[["Run", int, str], None],
                 background: bool = False):  # fmt: skip
        """`background` is for heavy work: the PC stays quick because other programs go first."""
        super().__init__(daemon=True)
        self._flags = _NO_WINDOW | (_LOW_PRIORITY if background else 0)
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
                        stdout=subprocess.PIPE, stderr=errors, creationflags=self._flags, encoding="utf-8", errors="replace",
                    )  # fmt: skip
                for text in self._process.stdout:
                    if not self.stopped:
                        self._line(self, text)
                code = self._process.wait()
                code -= 2**32 if code >= 2**31 else 0  # a crash gives a number too big for Qt's signals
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
            # The program may have started FFmpeg and others. "/T" stops those too.
            kill = subprocess.Popen(["taskkill", "/PID", str(process.pid), "/T", "/F"], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=_NO_WINDOW)
            if wait:
                kill.wait(5)
        if wait:
            self.join(3)
