"""The sound of the edit. The preview and the export both mix it here, so they are the same.

Every file's sound is unpacked once into plain samples (48 kHz, stereo, 16-bit). Any moment
of it can then be read at once, which makes exact cuts easy.
"""

from collections.abc import Callable
from pathlib import Path

import numpy as np

from ..analysis.result import file_key
from ..core.ffmpeg import stream_tool
from ..core.paths import sound_dir
from ..plan.schema import EditPlan
from ..plan.timing import Arrangement, Placed
from ..project.model import MediaItem
from .stretch import Stretcher

RATE = 48000
FRAME = 4  # bytes of one moment: two channels of 16 bits
FADE = 0.006  # seconds; hides the click that a cut can make
PEAKS = 100  # in every second of a waveform


def sound_file(item: MediaItem) -> Path:
    return sound_dir() / f"{file_key(item.path)}.pcm"


def unpack_args(path: Path) -> list[str | Path]:
    # "first_pts=0" adds the missing silence when the sound starts later than the picture.
    return ["-v", "error", "-i", path, "-map", "0:a:0", "-vn", "-af", f"aresample={RATE}:async=1:first_pts=0", "-ac", "2", "-f", "s16le", "pipe:1"]


def unpack(item: MediaItem, progress: Callable[[float], None] = lambda _: None, stopped: Callable[[], bool] = lambda: False) -> Path | None:
    """Does nothing when it was done before. None when it was stopped."""
    file = sound_file(item)
    if file.is_file():
        return file
    draft = file.with_suffix(f".{np.random.default_rng().integers(1e9)}.part")
    got, total = 0, max(1, item.duration * RATE * FRAME)
    try:
        with draft.open("wb") as out:
            for piece in stream_tool("ffmpeg", unpack_args(item.path), 1024**2):
                if stopped():
                    return None
                out.write(piece)
                got += len(piece)
                progress(min(1, got / total))
        draft.replace(file)
    finally:
        draft.unlink(missing_ok=True)
    return file


def open_sound(file: Path) -> np.ndarray:
    """Reads from the drive only what is used."""
    if file.stat().st_size < FRAME:
        return np.zeros((0, 2), np.int16)
    return np.memmap(file, np.int16, "r", shape=(file.stat().st_size // FRAME, 2))


def waveform(item: MediaItem, sound: np.ndarray) -> np.ndarray:
    """How loud every hundredth of a second is, from 0 to 255. For drawing."""
    file = sound_file(item).with_suffix(".npy")
    if file.is_file():
        try:
            return np.load(file)
        except (OSError, ValueError):
            pass  # damaged; make it again
    step, parts = RATE // PEAKS, []
    for at in range(0, len(sound), RATE * 20):
        piece = np.abs(sound[at : at + RATE * 20].astype(np.int32)).max(axis=1)
        piece = np.pad(piece, (0, -len(piece) % step))
        parts.append((piece.reshape(-1, step).max(axis=1) >> 7).clip(0, 255).astype(np.uint8))
    peaks = np.concatenate(parts) if parts else np.zeros(0, np.uint8)
    np.save(file, peaks)
    return peaks


class Mixer:
    def __init__(self, arrangement: Arrangement, sounds: dict[str, np.ndarray], music: bool = True):
        """`sounds` is by media id. A file that isn't there is silent. Without `music`, only the clips are heard."""
        self._music = music
        self._order, self._sounds = arrangement, {} if arrangement.plan.tracks.voice.hidden else sounds
        self._starts = [round(clip.at * RATE) for clip in arrangement.clips] + [round(arrangement.length * RATE)]
        self._smooth = [_continues(a, b) for a, b in zip(arrangement.clips, arrangement.clips[1:])]
        self._stretched: dict[int, Stretcher] = {}

    @property
    def length(self) -> int:
        return self._starts[-1]

    def read(self, start: int, count: int) -> np.ndarray:
        """Samples from -1 to 1. Silence before the start and after the end."""
        mixed = np.zeros((count, 2), np.float32)
        if not self._order.clips:
            return mixed
        first = self._order.index_at(max(0, start) / RATE)
        for number in range(max(0, first - 1), len(self._order.clips)):
            a, b = self._starts[number], self._starts[number + 1]
            if a >= start + count:
                break
            begin, stop = max(a, start), min(b, start + count)
            if stop > begin:
                mixed[begin - start : stop - start] += self._clip(number, begin - a, stop - a, b - a)
        return mixed

    def _clip(self, number: int, begin: int, stop: int, length: int) -> np.ndarray:
        clip = self._order.clips[number]
        out = np.zeros((stop - begin, 2), np.float32)
        source = self._sounds.get(clip.edit.media_id)
        if source is None or not clip.settings.volume:
            return out
        zero = round(clip.edit.start * RATE)
        if clip.settings.speed == 1:
            part = source[zero + begin : zero + stop]
        else:
            if number not in self._stretched:
                self._stretched[number] = Stretcher(source, zero, clip.settings.speed)
            part = self._stretched[number].read(begin, stop)
        out[: len(part)] = part.astype(np.float32) * (clip.settings.volume / 32768)
        fade = min(round(FADE * RATE), length // 2)
        if fade:
            at = np.arange(begin, stop)
            level = np.ones(stop - begin, np.float32)
            if number == 0 or not self._smooth[number - 1]:
                level = np.minimum(level, at / fade)
            if number == len(self._order.clips) - 1 or not self._smooth[number]:
                level = np.minimum(level, (length - at) / fade)
            if (level < 1).any():
                out *= level[:, None].astype(np.float32)
        slow = [(clip.settings.fade_in, np.arange(begin, stop)), (clip.settings.fade_out, length - np.arange(begin, stop))]
        for seconds, away in slow:  # the fades the user asked for
            if seconds and away.min() < seconds * RATE:
                out *= np.clip(away / (seconds * RATE), 0, 1)[:, None].astype(np.float32)
        return out


def _continues(a: Placed, b: Placed) -> bool:
    """Split, but nothing was removed: there must be no dip between them."""
    return a.edit.media_id == b.edit.media_id and abs(a.edit.end - b.edit.start) < 1e-4 and a.settings.speed == b.settings.speed


def to_bytes(samples: np.ndarray) -> bytes:
    return (np.clip(samples, -1, 1) * 32767).astype(np.int16).tobytes()


def used_media(plan: EditPlan) -> list[str]:
    """In the order they first play."""
    return list(dict.fromkeys(clip.edit.media_id for clip in Arrangement(plan).clips))
