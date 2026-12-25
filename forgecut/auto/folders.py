"""Music and sound effects from the user's own folders. Nothing is downloaded, and the files are only read."""

import logging
import os
import random
import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from pathlib import Path

from ..analysis.result import Analysis
from ..media.probe import AUDIO_TYPES, MediaError, probe
from ..project.model import MediaItem
from .effects import Effect, Song

MOST_FILES, DEEP = 1000, 3  # of one folder, and how many folders deep
TRIES = 10  # files that are opened to find one that fits
EACH_KIND = 3
LONGEST_EFFECT = 5.0  # seconds
SHORTEST_SONG = 10.0
KINDS = {
    "move": ("whoosh", "woosh", "swoosh", "swish", "whip", "swipe", "slide", "transition", "riser", "rise", "air"),
    "hit": ("hit", "impact", "boom", "bass", "punch", "slam", "thud", "drop", "hard", "drum", "vine"),
    "pop": ("pop", "click", "ding", "bubble", "tap", "bell", "blip", "beep", "plop", "snap", "tick", "notification"),
}

log = logging.getLogger(__name__)
_tries = random.Random()


@dataclass(frozen=True)
class Wanted:
    """`song` is a file, or a folder to pick one from. `effects` is a folder."""

    song: Path | None = None
    effects: Path | None = None
    length: float = 0.0  # of the video, about
    last: str = ""  # the song of the last time


@dataclass(frozen=True)
class Sounds:
    song: MediaItem | None = None
    effects: tuple[tuple[MediaItem, str], ...] = ()  # with their kind

    @property
    def items(self) -> list[MediaItem]:
        return [*([self.song] if self.song else []), *(item for item, _ in self.effects)]

    def as_effects(self) -> tuple[Effect, ...]:
        return tuple(Effect(item.id, item.duration, kind) for item, kind in self.effects)


class OwnSounds:
    """What the AI may choose from: the sound files of the project, and then the folders. It opens files, so in the background."""

    def __init__(self, known: list[MediaItem], music: Path | None, effects: Path | None, last: str = ""):
        self._known, self._music, self._folder, self._last = known, music, effects, last
        self._effects: list[tuple[MediaItem, str]] | None = None
        self._turn = 0

    def song(self, length: float) -> MediaItem | None:
        own = [i for i in self._known if i.kind == "audio" and i.duration >= SHORTEST_SONG]
        if own:
            return next((i for i in own if i.duration >= length), own[0])
        try:
            return gather(Wanted(self._music, length=length, last=self._last), self._known).song if self._music else None
        except MediaError:
            return None

    def effect(self, kind: str) -> MediaItem | None:
        if self._effects is None:
            own = [(i, kind_of(i.path) or "pop") for i in self._known if i.kind == "audio" and i.duration <= LONGEST_EFFECT]
            self._effects = [*own, *(gather(Wanted(effects=self._folder), self._known).effects if self._folder else ())]
        fitting = [i for i, k in self._effects if k == kind] or [i for i, _ in self._effects]
        self._turn += 1
        return fitting[self._turn % len(fitting)] if fitting else None


def sound_files(folder: Path) -> list[Path]:
    """By name. Also from the folders inside it."""
    found: list[Path] = []
    top = len(Path(folder).parts)
    for place, inside, names in os.walk(folder):
        inside[:] = sorted(inside) if len(Path(place).parts) - top < DEEP - 1 else []
        found += [Path(place) / name for name in sorted(names, key=str.lower) if name.lower().endswith(AUDIO_TYPES)]
        if len(found) >= MOST_FILES:
            break
    return found[:MOST_FILES]


def kind_of(path: Path) -> str | None:
    """What a sound effect is for, from the name of the file or its folder."""
    for text in (path.stem, path.parent.name):
        words = re.findall(r"[a-z]+", re.sub(r"([a-z])([A-Z])", r"\1 \2", text).lower())
        for kind, names in KINDS.items():
            if any(word.startswith(name) and len(word) - len(name) <= 3 for word in words for name in names):
                return kind
    return None


def gather(wanted: Wanted, known: Iterable[MediaItem] = (), stopped: Callable[[], bool] = lambda: False) -> Sounds:
    """Opens files, so not in the window's thread. Files the project has already keep their id. Raises MediaError in plain words."""
    have = {str(item.path).lower(): item for item in known}

    def look(path: Path) -> MediaItem | None:
        if stopped():
            return None
        try:
            item = have.get(str(path).lower()) or probe(path)
        except MediaError as e:
            log.info("Can't use %s: %s", path.name, e)
            return None
        return item if item.has_audio else None

    song = None
    if wanted.song:
        song = _pick(wanted, look) if wanted.song.is_dir() else look(wanted.song)
        if song is None and not stopped():
            raise MediaError("No music was found in your music folder. Choose another folder, or switch the music off." if wanted.song.is_dir() else f"{wanted.song.name} can't be used as music. Choose another file.")
    return Sounds(song, tuple(_effects(wanted.effects, look)) if wanted.effects else ())


def _pick(wanted: Wanted, look) -> MediaItem | None:
    """One that is long enough, and not the same as the last time."""
    files = sound_files(wanted.song)
    _tries.shuffle(files)
    files.sort(key=lambda f: str(f) == wanted.last)  # that one comes last
    best = None
    for path in files[:TRIES] if len(files) > TRIES else files:
        item = look(path)
        if item is None or item.duration < SHORTEST_SONG:
            continue
        if item.duration >= wanted.length and str(path) != wanted.last:
            return item
        if best is None or item.duration > best.duration and str(path) != wanted.last:
            best = item
    return best


def _effects(folder: Path, look) -> list[tuple[MediaItem, str]]:
    done: list[tuple[MediaItem, str]] = []
    files = sound_files(folder)
    _tries.shuffle(files)
    named = [(f, kind) for f in files if (kind := kind_of(f))]
    for kind in KINDS:
        count = 0
        for path in [f for f, k in named if k == kind][:TRIES]:
            if count < EACH_KIND and (item := look(path)) and item.duration <= LONGEST_EFFECT:
                done.append((item, kind))
                count += 1
    if not done:  # names that say nothing: short ones will do
        done = [(item, "pop") for f in files[:TRIES] if (item := look(f)) and item.duration <= 1.5][:EACH_KIND]
    return done


def as_song(item: MediaItem, found: Analysis | None) -> Song:
    """It starts where the music starts, and on a beat when there is one close by."""
    song = Song(item.id, item.duration)
    if found is None:
        return song
    quiet = found.sound.silences[0] if found.sound and found.sound.silences else None
    begin = quiet.end if quiet and quiet.start < 0.05 else 0.0
    beats = found.beats or ()
    begin = next((b for b in beats if begin <= b < begin + 1.5), begin)
    return replace(song, begin=min(begin, max(0.0, item.duration - SHORTEST_SONG)), beats=beats)
