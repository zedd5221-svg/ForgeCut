"""One log file, kept small. Details go here; the user sees plain messages."""

import logging
import re
from logging.handlers import RotatingFileHandler

from .paths import log_dir

_secrets: set[str] = set()
KEYS = re.compile(r"\b(?:sk-[\w-]{12,}|AIza[\w-]{20,}|Bearer\s+[\w.-]{12,})")


def hide(secret: str) -> None:
    """This text never shows up in the log, whoever writes it there."""
    if len(secret) >= 6:
        _secrets.add(secret)


def without_secrets(text: str) -> str:
    for secret in _secrets:
        text = text.replace(secret, "[key]")
    return KEYS.sub("[key]", text)


class _Safe(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        return without_secrets(super().format(record))


def start_logging() -> None:
    handler = RotatingFileHandler(
        log_dir() / "forgecut.log", maxBytes=1_000_000, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(_Safe("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(handler)
