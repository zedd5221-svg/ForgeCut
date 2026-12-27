"""Start ForgeCut: python -m forgecut [project.forgecut]"""

import ctypes
import logging
import sys
from pathlib import Path

from PySide6.QtWidgets import QApplication, QMessageBox

from . import APP_NAME, __version__
from .core.ffmpeg import missing_tools
from .core.log import start_logging
from .core.paths import app_dir, log_dir, settings_file
from .core.settings import Settings
from .ui.icons import logo
from .ui.main_window import MainWindow
from .ui.theme import apply_theme

log = logging.getLogger(__name__)


def _report_crash(kind, error, trace) -> None:
    log.critical("Unexpected error", exc_info=(kind, error, trace))
    if QApplication.instance() and not QApplication.activeModalWidget():
        QMessageBox.warning(None, APP_NAME, f"Something went wrong. You can keep working, but save your project.\n\nDetails are in {log_dir()}")


def main() -> int:
    try:
        start_logging()
    except OSError:  # it has to keep its files somewhere
        QApplication(sys.argv)
        QMessageBox.warning(None, APP_NAME, f"{APP_NAME} can't save its files in\n{app_dir()}\n\nMove the whole folder to a place where you may save, such as Documents or another drive, then start it again.")
        return 1
    sys.excepthook = _report_crash
    log.info("%s %s started", APP_NAME, __version__)
    if sys.platform == "win32":  # so the taskbar shows our icon, not Python's
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_NAME)
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setWindowIcon(logo())
    apply_theme(app)

    if missing := missing_tools():
        QMessageBox.warning(
            None,
            APP_NAME,
            f"{' and '.join(missing)} not found. ForgeCut needs FFmpeg to read videos.\n\n"
            "Open PowerShell, run this, then start ForgeCut again:\n\nwinget install Gyan.FFmpeg",
        )
        return 1

    window = MainWindow(Settings(settings_file()))
    window.show()
    recovered = window.offer_recovery()
    window.first_run_check()
    if len(sys.argv) > 1 and not recovered:
        window.open_path(Path(sys.argv[1]))
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
