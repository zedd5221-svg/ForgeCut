"""Where ForgeCut keeps its own files.

Everything lives in `data` beside the app, not in AppData, because thumbnails,
previews and speech models get large and the C: drive is often the small one.
"""

import os
import sys
from pathlib import Path

PROJECT_SUFFIX = ".forgecut"


def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def data_dir() -> Path:
    override = os.environ.get("FORGECUT_DATA")
    return _made(Path(override) if override else app_dir() / "data")


def log_dir() -> Path:
    return _made(data_dir() / "logs")


def thumbs_dir() -> Path:
    return _made(data_dir() / "cache" / "thumbs")


def icons_dir() -> Path:
    return _made(data_dir() / "cache" / "icons")


def analysis_dir() -> Path:
    return _made(data_dir() / "analysis")


def autosave_dir() -> Path:
    return _made(data_dir() / "autosave")


def models_dir() -> Path:
    return _made(data_dir() / "models")


def numba_dir() -> Path:
    return _made(data_dir() / "cache" / "numba")


def previews_dir() -> Path:
    return _made(data_dir() / "cache" / "previews")


def sound_dir() -> Path:
    return _made(data_dir() / "cache" / "sound")


def temp_dir() -> Path:
    return _made(data_dir() / "cache" / "temp")


def settings_file() -> Path:
    return data_dir() / "settings.db"


def _made(folder: Path) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    return folder
