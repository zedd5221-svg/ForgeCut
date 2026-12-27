"""What the analysis found, and where it is kept.

Results are saved per file content, not per file name, so a video that was moved or
renamed is not analyzed again. All times are seconds in the source file.
"""

import hashlib
import logging
import os
from pathlib import Path

from pydantic import BaseModel, ConfigDict, ValidationError

from ..core.paths import analysis_dir

VERSION = 1  # raise it when old results must be made again
SAMPLE = 1024**2
MOTION_STEP = 0.25  # seconds
FACE_STEP = 0.2
ENERGY_STEP = 0.1
READ = "read"  # the "model" of a text that ForgeCut's own narrator read aloud: every word is known, so nobody has to listen

log = logging.getLogger(__name__)


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Span(_Model):
    start: float
    end: float

    @property
    def length(self) -> float:
        return self.end - self.start


class Sound(_Model):
    silences: tuple[Span, ...]
    loudness: float | None  # LUFS over the whole file; None when it is silent
    peak: float | None  # dB, the loudest moment


class Word(_Model):
    text: str  # as spoken, with the space before it
    start: float
    end: float
    sure: float  # 0 to 1


class Line(_Model):
    words: tuple[Word, ...]

    @property
    def start(self) -> float:
        return self.words[0].start

    @property
    def end(self) -> float:
        return self.words[-1].end

    @property
    def text(self) -> str:
        return "".join(w.text for w in self.words).strip()


class Transcript(_Model):
    language: str  # such as "en" or "tl"
    asked: str  # the language the user chose, or "auto"
    model: str
    lines: tuple[Line, ...]

    @property
    def words(self) -> list[Word]:
        return [word for line in self.lines for word in line.words]


class Lyrics(_Model):
    """The words of a song as the user wrote them, and when each of them is sung."""

    text: str  # all of it, as it was given
    model: str
    lines: tuple[Line, ...]


class Face(_Model):
    """A face in the picture, as shares of its width and height."""

    x: float  # the left edge
    y: float  # the top edge
    w: float
    h: float
    sure: float = 1


class Writing(_Model):
    """The words on the picture of a finished video, such as its subtitles. Only how they look, never what they say."""

    share: float  # how much of the time they are there
    x: float  # their middle, as shares of the picture
    y: float
    size: float  # the height of a line, compared with the height of the picture
    wide: float  # how wide a line is, for a height of 1
    changes: float  # how often other words come, in a minute
    color: str
    accent: str = ""  # another color that some words have


class Seen(_Model):
    """The style of a finished video, in numbers: see `style.py`."""

    punches: float  # quick zooms in a minute
    punch: float  # how much closer such a zoom is; 1 is none
    slow: float  # the share of shots that slowly move closer or away
    slow_strength: float
    soft: dict[str, float]  # the share of the cuts that are not hard, by kind: crossfade, flash, fade_black, whip
    light: float  # 0 to 1, as is contrast, saturation
    contrast: float
    saturation: float
    warm: float  # -1 blue to 1 orange
    grain: float
    bars: float | None  # the shape of the picture between black bars
    writing: Writing | None


class Analysis(_Model):
    """A part is None until it was looked at. A file without sound never gets the sound parts."""

    version: int = VERSION
    sound: Sound | None = None
    cuts: tuple[float, ...] | None = None  # where a new scene starts; the first scene starts at 0
    motion: tuple[float, ...] | None = None  # how much the picture changes, for every MOTION_STEP
    black: tuple[Span, ...] | None = None
    faces: tuple[tuple[Face, ...], ...] | None = None  # for every FACE_STEP, the largest first
    beats: tuple[float, ...] | None = None  # of the music; empty when there is none
    transcript: Transcript | None = None
    sung: Transcript | None = None  # the same for a song, which needs another way of listening
    lyrics: Lyrics | None = None  # the last ones that the user gave
    seen: Seen | None = None  # only of a video whose style the user likes
    energy: tuple[float, ...] | None = None  # of a song, from 0 to 1, for every ENERGY_STEP


def file_key(path: Path) -> str:
    """Tells files apart by their size and three samples, which is quick for huge files too."""
    size = path.stat().st_size
    key = hashlib.sha256(str(size).encode())
    with path.open("rb") as file:
        for at in (0, size // 2, max(0, size - SAMPLE)):
            file.seek(at)
            key.update(file.read(SAMPLE))
    return key.hexdigest()[:40]


def load(key: str) -> Analysis:
    file = analysis_dir() / f"{key}.json"
    try:
        found = Analysis.model_validate_json(file.read_bytes())
        return found if found.version == VERSION else Analysis()
    except FileNotFoundError:
        return Analysis()
    except (OSError, ValidationError) as e:
        log.warning("Can't read the saved analysis %s: %s", file.name, e)
        return Analysis()


def save(key: str, found: Analysis) -> None:
    file = analysis_dir() / f"{key}.json"
    draft = file.with_suffix(f".{os.getpid()}.part")
    draft.write_text(found.model_dump_json(), encoding="utf-8")
    draft.replace(file)
