"""The beat of the music."""

import os

import numpy as np

from ..core.paths import numba_dir
from .sound import RATE

LONGEST = 600  # seconds; more needs a lot of memory
STRONG = 3.0  # how far beats stand out. Noise gives about 1.2 and speech 2.2, music 5 or more
REGULAR = 0.2  # how much the sound repeats at the speed of the beat. Speech gives 0.06


def find_beats(samples: np.ndarray) -> tuple[float, ...]:
    """In seconds. Empty when there is no clear beat."""
    os.environ.setdefault("NUMBA_CACHE_DIR", str(numba_dir()))  # it prepares itself once, which takes half a minute
    import librosa

    sound = samples[: LONGEST * RATE].astype(np.float32) / 32768
    if len(sound) < 4 * RATE:
        return ()
    onsets = librosa.onset.onset_strength(y=sound, sr=RATE)
    if onsets.mean() < 0.05:
        return ()
    tempo, beats = librosa.beat.beat_track(onset_envelope=onsets, sr=RATE, trim=False)
    if len(beats) < 4:
        return ()
    strength = np.median([onsets[max(0, b - 1) : b + 2].max() for b in beats]) / onsets.mean()
    repeats = librosa.autocorrelate(onsets - onsets.mean())
    gap = round(60 / float(np.atleast_1d(tempo)[0]) * RATE / 512)
    regular = repeats[max(1, gap - 1) : gap + 2].max() / repeats[0]
    if strength < STRONG or regular < REGULAR:
        return ()
    return tuple(round(float(t), 3) for t in librosa.frames_to_time(beats, sr=RATE))
