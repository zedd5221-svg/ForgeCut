"""Makes speech clearer: less background noise, and quiet and loud speech closer together.

It is done once for a whole file and kept beside its unpacked sound. The mixer then takes as much of it as
the user wants, so moving a slider needs no new work.
"""

import logging
from collections.abc import Callable
from pathlib import Path

import numpy as np

from ..project.model import MediaItem
from .loudness import Meter, from_lufs, to_lufs
from .sound import FRAME, LEVELS, RATE, open_sound, sound_file

log = logging.getLogger(__name__)

SIZE, HOP = 2048, 512
PART = 20 * RATE // HOP  # hops that are worked on at once
QUIETEST = 0.1  # of all moments: there is only noise then
FLOOR = 0.08  # some noise stays, because its sudden absence is heard
MOST_EVEN = 9.0  # decibels


def clean_file(item: MediaItem) -> Path:
    return sound_file(item).with_suffix(".clean.pcm")


def levels_file(item: MediaItem) -> Path:
    return sound_file(item).with_suffix(".levels.npy")


def is_clean(item: MediaItem) -> bool:
    return clean_file(item).is_file() and levels_file(item).is_file()


def open_clean(item: MediaItem) -> tuple[np.ndarray, np.ndarray]:
    """The sound without noise, and how many decibels every tenth of a second needs."""
    return open_sound(clean_file(item)), np.load(levels_file(item))


def clean(item: MediaItem, progress: Callable[[float], None] = lambda _: None, stopped: Callable[[], bool] = lambda: False) -> bool:
    """Its sound must be unpacked. Does nothing when it was done before. False when it was stopped."""
    if is_clean(item):
        return True
    sound, file = open_sound(sound_file(item)), clean_file(item)
    draft = file.with_suffix(f".{np.random.default_rng().integers(1e9)}.part")
    meter = Meter()
    try:
        with draft.open("wb") as out:
            for number, piece in enumerate(without_noise(sound)):
                if stopped():
                    return False
                out.write(piece.tobytes())
                meter.feed(piece.astype(np.float32) / 32768)
                progress(min(1, (number + 1) * PART * HOP / max(1, len(sound))))
        np.save(levels_file(item), evenness(meter.tenths))
        draft.replace(file)
    finally:
        draft.unlink(missing_ok=True)
    assert file.stat().st_size == len(sound) * FRAME
    return True


def without_noise(sound: np.ndarray):
    """Pieces of 16-bit samples, together as long as `sound`. What sounds the same all the time is noise."""
    window = np.sqrt(np.hanning(SIZE + 1)[:-1]).astype(np.float32)  # used twice
    window /= np.sqrt(SIZE / HOP / 2)
    noise = _noise(sound, window)
    count = (len(sound) + SIZE) // HOP + 1  # the first one starts before the sound
    tail = np.zeros((SIZE - HOP, 2), np.float32)
    gain_before, clear_before = np.ones(SIZE // 2 + 1, np.float32), np.ones(SIZE // 2 + 1, np.float32)
    done = 0
    for first in range(0, count, PART):
        number = min(PART, count - first)
        spectra = _spectra(sound, first, number, window)
        if noise is not None:
            power = (np.abs(spectra) ** 2).mean(axis=2)
            over = power / noise
            for n in range(number):  # what was clear a moment ago stays clear: without this, the rest of the noise tinkles
                clear = 0.94 * gain_before**2 * clear_before + 0.06 * np.maximum(over[n] - 1, 0)
                gain_before = np.maximum(clear / (1 + clear), FLOOR).astype(np.float32)
                clear_before = over[n]
                spectra[n] *= gain_before[:, None]
        waves = np.fft.irfft(spectra, SIZE, axis=1).astype(np.float32) * window[:, None]
        mixed = np.zeros((number * HOP + SIZE - HOP, 2), np.float32)
        mixed[: len(tail)] = tail
        for n in range(SIZE // HOP):  # every fourth piece doesn't touch the next one
            these = waves[n :: SIZE // HOP]
            at = n * HOP
            mixed[at : at + len(these) * SIZE] += these.reshape(-1, 2)
        tail = mixed[number * HOP :].copy()
        ready = mixed[: number * HOP]
        if first == 0:
            ready = ready[SIZE - HOP :]
        ready = ready[: len(sound) - done]
        done += len(ready)
        yield (ready.clip(-1, 1) * 32767).round().astype(np.int16)


def _spectra(sound: np.ndarray, first: int, number: int, window: np.ndarray) -> np.ndarray:
    start = first * HOP - (SIZE - HOP)
    a, b = max(0, start), max(0, min(len(sound), start + (number - 1) * HOP + SIZE))
    part = np.zeros(((number - 1) * HOP + SIZE, 2), np.float32)
    part[a - start : a - start + max(0, b - a)] = sound[a:b].astype(np.float32) / 32768 if b > a else 0
    pieces = np.lib.stride_tricks.sliding_window_view(part, SIZE, axis=0)[::HOP]  # number, channel, sample
    return np.fft.rfft(pieces * window, axis=2).astype(np.complex64).transpose(0, 2, 1)


def _noise(sound: np.ndarray, window: np.ndarray) -> np.ndarray | None:
    """The power of the noise for every pitch, from the quietest moments. None when there is no steady noise."""
    count = max(0, (len(sound) - SIZE) // HOP)
    if count < 40:
        return None
    places = np.unique(np.linspace(6, count - 1, min(count, 12000)).astype(int))  # enough of a long file
    loud = np.array([_power(sound[p * HOP : p * HOP + SIZE]) for p in places])
    alive = loud > 1e-9  # digital silence says nothing
    if alive.sum() < 20:
        return None
    limit = np.quantile(loud[alive], QUIETEST)
    if limit > np.quantile(loud[alive], 0.9) * 0.15:  # always about as loud: music, or a hall full of people
        return None
    quiet = places[alive & (loud <= limit)]
    powers = [(np.abs(np.fft.rfft(sound[p * HOP : p * HOP + SIZE].astype(np.float32) / 32768 * window[:, None], axis=0)) ** 2).mean(axis=1) for p in quiet[:1500]]
    noise = np.mean(powers, axis=0)
    noise = np.convolve(np.pad(noise, 2, "edge"), np.full(5, 0.2), "valid")
    return np.maximum(noise * 1.6, 1e-10).astype(np.float32)


def _power(samples: np.ndarray) -> float:
    return float((samples[::4].astype(np.float32) ** 2).mean() / 32768**2)


def evenness(tenths: np.ndarray) -> np.ndarray:
    """For every tenth of a second, the decibels that bring speech to its usual loudness. Pauses follow the speech around them."""
    if not len(tenths):
        return np.zeros(1, np.float32)
    assert LEVELS == 10  # as the meter gives them
    level = to_lufs(np.convolve(np.pad(tenths, (4, 4), "edge"), np.full(9, 1 / 9), "valid"))
    loud = tenths > from_lufs(-60)
    if loud.sum() < 5:
        return np.zeros(len(tenths), np.float32)
    middle = np.median(level[loud])
    speech = np.flatnonzero(loud & (level > middle - 18))
    if len(speech) < 5:
        return np.zeros(len(tenths), np.float32)
    usual = np.median(level[speech])
    wanted = np.interp(np.arange(len(tenths)), speech, np.clip(usual - level[speech], -MOST_EVEN, MOST_EVEN))
    soft = np.hanning(17)[1:-1]
    return np.convolve(np.pad(wanted, len(soft) // 2, "edge"), soft / soft.sum(), "valid").astype(np.float32)
