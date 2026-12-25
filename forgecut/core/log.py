"""One log file, kept small. Details go here; the user sees plain messages."""

import logging
from logging.handlers import RotatingFileHandler

from .paths import log_dir


def start_logging() -> None:
    handler = RotatingFileHandler(
        log_dir() / "forgecut.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
