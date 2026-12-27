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


def looks_dir() -> Path:
    """Color looks (.cube files) that the user imported."""
    return _made(data_dir() / "looks")


def genres_dir() -> Path:
    """Genres that the user saved."""
    return _made(data_dir() / "genres")


def documentaries_dir() -> Path:
    """Templates of documentaries that the user saved or brought in."""
    return _made(data_dir() / "documentaries")


def brand_dir() -> Path:
    """The logo, the intro and the outro of the user, and how they are used."""
    return _made(data_dir() / "brand")


def styles_dir() -> Path:
    """Style templates that the user saved."""
    return _made(data_dir() / "styles")


def effects_dir() -> Path:
    """Effects and transitions that the user saved."""
    return _made(data_dir() / "effects")


def resources_dir() -> Path:
    """What the user keeps for all projects."""
    return _made(data_dir() / "resources")


def models_dir() -> Path:
    return _made(data_dir() / "models")


def narration_dir() -> Path:
    """What the narrator read aloud, and the sounds ForgeCut made for a documentary. Projects use these files."""
    return _made(data_dir() / "narration")


def numba_dir() -> Path:
    return _made(data_dir() / "cache" / "numba")


def shapes_dir() -> Path:
    """Copies of the user's 3D models that open quickly."""
    return _made(data_dir() / "cache" / "shapes")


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
