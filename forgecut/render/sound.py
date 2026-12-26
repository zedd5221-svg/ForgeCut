"""The sound of the edit. The preview and the export both mix it here, so they are the same.

Every file's sound is unpacked once into plain samples (48 kHz, stereo, 16-bit). Any moment
of it can then be read at once, which makes exact cuts easy.
"""

from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ..analysis.result import Analysis, file_key
from ..core.ffmpeg import stream_tool
from ..core.paths import sound_dir
from ..plan.curves import curve_of, limits, shifted, values_at
from ..plan.schema import Comp, Curve, EditPlan, LayerEdit, NodeSettings, PlainNode, SoundSettings
from ..plan.timing import Arrangement, Placed, span
from ..project.model import MediaItem
from .loudness import SILENT, Meter
from .stretch import Stretcher

RATE = 48000
FRAME = 4  # bytes of one moment: two channels of 16 bits
FADE = 0.006  # seconds; hides the click that a cut can make
PEAKS = 100  # in every second of a waveform
EDGE = round(FADE * RATE)
GRAIN = 48  # samples; a thousandth of a second
LOOK = 40 * GRAIN  # how far the limiter looks around
CEILING = 0.89  # one decibel below the most there is
LEVELS = 10  # in every second, see `clean.py`
PAUSE = 0.7  # seconds; the music stays low in a shorter pause
DOWN, UP = 0.3, 0.6  # seconds that the music needs to go down before speech, and to come back
QUIET_STEPS = 50  # in every second
MOST_LOUDER = 24.0  # decibels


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


@dataclass(frozen=True)
class Extra:
    """What the mixer can know about a file besides its sound."""

    clean: np.ndarray | None = None  # without background noise
    levels: np.ndarray | None = None  # see `clean.py`
    speech: tuple[tuple[float, float], ...] = ()  # when someone speaks


@dataclass
class Level:
    """How much louder or quieter everything plays. The preview finds out while it plays already."""

    db: float = 0.0


def speech_of(found: Analysis | None) -> tuple[tuple[float, float], ...]:
    """When someone speaks. Short pauses belong to it, so the music doesn't go up and down all the time."""
    spans: list[list[float]] = []
    for word in found.transcript.words if found and found.transcript else ():
        if spans and word.start - spans[-1][1] < PAUSE:
            spans[-1][1] = max(spans[-1][1], word.end)
        else:
            spans.append([word.start, word.end])
    return tuple((a, b) for a, b in spans)


class Mixer:
    def __init__(self, arrangement: Arrangement, sounds: dict[str, np.ndarray], music: bool = True, extra: dict[str, Extra] | None = None, level: Level | None = None):
        """`sounds` is by media id. A file that isn't there is silent. Without `music`, only the clips are heard."""
        plan, extra = arrangement.plan, extra or {}
        self._order, self._sounds = arrangement, {} if plan.tracks.voice.hidden else sounds
        cleanup = next((l.settings for l in plan.layers if l.type == "cleanup" and l.enabled), None)
        self._noise, self._even = (cleanup.noise, cleanup.even) if cleanup else (0.0, 0.0)
        self.target = cleanup.loudness if cleanup else None
        self._level, self._extra = (level or Level()) if self.target is not None else Level(), extra
        self._others = [t for l in plan.layers if music and _is_heard(l, plan) for t in _tracks(l, arrangement, sounds)]
        self._quiet = _under_speech(arrangement, extra, self._sounds) if any(t.duck for t in self._others) else None
        self._masters = bool(self._others) or self.target is not None
        self._starts = [round(clip.at * RATE) for clip in arrangement.clips] + [round(arrangement.length * RATE)]
        self._smooth = [_continues(a, b) for a, b in zip(arrangement.clips, arrangement.clips[1:])]
        self._stretched: dict[tuple[int, str], Stretcher] = {}

    @property
    def length(self) -> int:
        return self._starts[-1]

    def read(self, start: int, count: int) -> np.ndarray:
        """Samples from -1 to 1. Silence before the start and after the end."""
        if not self._masters:
            return self._voices(start, count)
        first, last = (start - LOOK) // GRAIN * GRAIN, -((-start - count - LOOK) // GRAIN) * GRAIN  # the limiter looks around
        return _limited(self._everything(first, last - first), start - first, count)

    def _everything(self, start: int, count: int) -> np.ndarray:
        mixed = self._voices(start, count)
        for track in self._others:
            track.add_to(mixed, start, self._quiet, self.length)
        if self._level.db:
            mixed *= 10 ** (self._level.db / 20)
        return mixed

    def wanted_level(self, stopped: Callable[[], bool] = lambda: False) -> float | None:
        """How many decibels everything needs to be as loud as the user wants. Listens to all of it. None when it was stopped."""
        if self.target is None:
            return 0.0
        meter, now, self._level = Meter(), self._level, Level()
        try:
            for at in range(0, self.length, RATE * 10):
                if stopped():
                    return None
                meter.feed(self._everything(at, min(RATE * 10, self.length - at)))
        finally:
            self._level = now
        loud = meter.loudness()
        return 0.0 if loud <= SILENT else min(MOST_LOUDER, max(-MOST_LOUDER, self.target - loud))

    def _voices(self, start: int, count: int) -> np.ndarray:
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
        volume = curve_of(clip.settings, "volume")
        loud = 1.0 if volume else clip.settings.volume
        if source is None or not loud:
            return out
        zero, more = round(clip.edit.start * RATE), self._extra.get(clip.edit.media_id, Extra())
        clean = self._noise if more.clean is not None else 0.0
        for name, sound, share in (("dirty", source, 1 - clean), ("clean", more.clean, clean)):
            if not share:
                continue
            if clip.settings.speed == 1 and clip.pace is None:
                part = sound[zero + begin : zero + stop]
            else:
                if (number, name) not in self._stretched:
                    self._stretched[number, name] = Stretcher(sound, lambda at, clip=clip: clip.to_source(clip.at + at / RATE) * RATE)
                part = self._stretched[number, name].read(begin, stop)
            out[: len(part)] += part.astype(np.float32) * (loud * share / 32768)
        if self._even and more.levels is not None:
            moments = clip.to_source(clip.at + np.arange(begin, stop + GRAIN, GRAIN) / RATE) * LEVELS - 0.5
            gain = 10 ** (np.interp(moments, np.arange(len(more.levels)), more.levels) * (self._even / 20))
            out *= np.interp(np.arange(stop - begin), np.arange(len(gain)) * GRAIN, gain)[:, None].astype(np.float32)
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
        if volume:
            out *= _volume(volume, clip.to_source(clip.at + np.arange(begin, stop + GRAIN, GRAIN) / RATE), stop - begin)
        slow = [(clip.settings.fade_in, np.arange(begin, stop)), (clip.settings.fade_out, length - np.arange(begin, stop))]
        for seconds, away in slow:  # the fades the user asked for
            if seconds and away.min() < seconds * RATE:
                out *= np.clip(away / (seconds * RATE), 0, 1)[:, None].astype(np.float32)
        return out


def _volume(curve: Curve, moments: np.ndarray, count: int) -> np.ndarray:
    """How loud every sample is. `moments` are those of every `GRAIN` samples."""
    low, high = limits(SoundSettings, "volume")
    gain = np.clip(values_at(curve, moments), low, high)
    return np.interp(np.arange(count), np.arange(len(gain)) * GRAIN, gain)[:, None].astype(np.float32)


@dataclass(frozen=True)
class _Track:
    """Music, or a sound effect."""

    sound: np.ndarray
    at: int  # in samples, all of them
    until: int
    begin: int  # in its file
    volume: float
    fade_in: int
    fade_out: int
    duck: float
    curve: Curve | None = None  # of its volume

    def add_to(self, mixed: np.ndarray, start: int, quiet: np.ndarray | None, length: int) -> None:
        until = min(self.until, length, self.at + len(self.sound) - self.begin)
        a, b = max(self.at, start), min(until, start + len(mixed))
        if b <= a:
            return
        gain = np.full(b - a, self.volume / 32768, np.float32)
        at = np.arange(a, b)
        for fade, away in ((max(self.fade_in, EDGE), at - self.at), (max(self.fade_out, EDGE), until - at)):
            if away.min() < fade:
                gain *= np.clip(away / fade, 0, 1).astype(np.float32)
        if self.duck and quiet is not None:
            gain *= 1 - self.duck * np.interp(at / RATE * QUIET_STEPS, np.arange(len(quiet)), quiet).astype(np.float32)
        if self.curve:
            gain *= _volume(self.curve, (np.arange(a, b + GRAIN, GRAIN) - self.at) / RATE, b - a)[:, 0]
        begin = self.begin + a - self.at
        mixed[a - start : b - start] += self.sound[begin : begin + b - a].astype(np.float32) * gain[:, None]


SOUND_TRACKS = {"music": "music", "sound": "sounds", "effect": "fx"}


def _is_heard(layer: LayerEdit, plan: EditPlan) -> bool:
    if layer.type not in SOUND_TRACKS or not layer.enabled or getattr(plan.tracks, SOUND_TRACKS[layer.type]).hidden:
        return False
    return layer.type != "effect" or layer.settings.comp is not None


def sounds_in(comp: Comp) -> Iterator[PlainNode]:
    """The boxes with a sound of a Fusion effect that are connected to its result."""
    joined = {l.source for l in comp.links if l.port == "sound"}
    for node in comp.nodes:
        if node.kind == "sound" and node.on and node.id in joined and node.settings.media_id:
            yield node
        elif node.kind == "effect" and node.on and node.settings.comp:
            yield from sounds_in(node.settings.comp)


def sounds_of(layer: LayerEdit) -> list[str]:
    """The files that are heard in it."""
    if layer.type == "effect":
        return [n.settings.media_id for n in sounds_in(layer.settings.comp)] if layer.settings.comp else []
    return [layer.settings.media_id] if layer.type in SOUND_TRACKS else []


def _tracks(layer: LayerEdit, order: Arrangement, sounds: dict[str, np.ndarray]) -> list[_Track]:
    there = span(layer, order)
    if there is None:
        return []
    if layer.type != "effect":
        return _track(layer.settings, there[0], there[0] + layer.end - layer.start, sounds, layer.settings.duck if layer.type == "music" else 0.0)
    return [track for n in sounds_in(layer.settings.comp) if there[0] + n.settings.delay < there[1]
            for track in _track(shifted(n.settings, -n.settings.delay), there[0] + n.settings.delay, there[1], sounds)]  # fmt: skip


def _track(s: SoundSettings | NodeSettings, start: float, end: float, sounds: dict[str, np.ndarray], duck: float = 0.0) -> list[_Track]:
    curve = curve_of(s, "volume")
    if s.media_id not in sounds or not (curve or s.volume):
        return []
    at = round(start * RATE)
    return [_Track(sounds[s.media_id], at, at + round((end - start) * RATE), round(s.source_start * RATE), 1.0 if curve else s.volume, round(s.fade_in * RATE), round(s.fade_out * RATE), duck, curve)]


def _under_speech(order: Arrangement, extra: dict[str, Extra], sounds: dict[str, np.ndarray]) -> np.ndarray:
    """From 0 to 1, how much the music makes room, for every small part of the finished video."""
    level = np.zeros(round(order.length * QUIET_STEPS) + 2, np.float32)
    at = np.arange(len(level)) / QUIET_STEPS
    for clip in order.clips:
        if clip.edit.media_id not in sounds or not (clip.settings.volume or curve_of(clip.settings, "volume")):
            continue
        for start, end in extra.get(clip.edit.media_id, Extra()).speech:
            a, b = max(start, clip.edit.start), min(end, clip.edit.end)
            if b - a > 0.05:
                a, b = clip.to_out(a), clip.to_out(b)
                low, high = max(0, int((a - DOWN) * QUIET_STEPS)), int((b + UP) * QUIET_STEPS) + 2
                near = at[low:high]
                level[low:high] = np.maximum(level[low:high], np.clip(np.minimum((near - a + DOWN) / DOWN, (b + UP - near) / UP), 0, 1))
    return level


def _limited(mixed: np.ndarray, begin: int, count: int) -> np.ndarray:
    """Turns loud moments down, so nothing is cut off. It only looks a little around each moment, so it gives the
    same whatever is read at once."""
    peaks = np.abs(mixed).max(axis=1).reshape(-1, GRAIN).max(axis=1)
    if peaks.max(initial=0) > CEILING:
        need = np.minimum(1, CEILING / np.maximum(peaks, 1e-6))
        wide = LOOK // GRAIN // 2
        around = np.lib.stride_tricks.sliding_window_view(np.pad(need, wide, constant_values=1), 2 * wide + 1).min(axis=1)
        soft = np.hanning(2 * wide + 1)[1:-1]
        gain = np.convolve(np.pad(around, len(soft) // 2, "edge"), soft / soft.sum(), "valid")
        mixed = mixed * np.interp(np.arange(len(mixed)), np.arange(len(gain)) * GRAIN + GRAIN / 2, gain)[:, None].astype(np.float32)
    return mixed[begin : begin + count].clip(-1, 1)


def _continues(a: Placed, b: Placed) -> bool:
    """Split, but nothing was removed: there must be no dip between them."""
    return a.edit.media_id == b.edit.media_id and abs(a.edit.end - b.edit.start) < 1e-4 and a.settings.speed == b.settings.speed and a.pace is b.pace


def to_bytes(samples: np.ndarray) -> bytes:
    return (np.clip(samples, -1, 1) * 32767).astype(np.int16).tobytes()


def used_media(plan: EditPlan) -> list[str]:
    """In the order they first play. After them the music and the sound effects."""
    order = Arrangement(plan)
    others = [m for l in plan.layers if _is_heard(l, plan) and span(l, order) for m in sounds_of(l)]
    return list(dict.fromkeys([*(clip.edit.media_id for clip in order.clips), *others]))
