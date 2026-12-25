"""The sound of a file: its samples, how loud it is, and where it is quiet."""

import re
from collections.abc import Callable
from pathlib import Path

import numpy as np

from ..core.ffmpeg import stream_tool
from .result import Sound, Span

RATE = 16000  # what the speech models listen to
STEP = RATE // 100  # loudness is measured every 0.01 s
MIN_SILENCE = 0.4  # shorter ones are just normal speech
CLICK = 5  # a sound of up to 0.05 s inside a silence, such as a mouse click, doesn't end it


def sound_args(path: Path) -> list[str | Path]:
    # "first_pts=0" adds the missing silence when the sound starts later than the
    # picture, so sample 0 is always time 0.
    graph = (
        "[0:a:0]asplit[a][b];[a]ebur128=peak=true:framelog=quiet[loud];"
        f"[b]aresample={RATE}:async=1:first_pts=0,aformat=sample_fmts=s16:channel_layouts=mono[plain]"
    )
    return ["-hide_banner", "-nostats", "-i", path, "-filter_complex", graph,
            "-map", "[loud]", "-f", "null", "-", "-map", "[plain]", "-f", "s16le", "pipe:1"]  # fmt: skip


def read_sound(path: Path, duration: float, progress: Callable[[float], None]) -> tuple[np.ndarray, Sound]:
    """The samples as 16-bit numbers, and what they tell."""
    pieces, got, said = [], 0, []
    for piece in stream_tool("ffmpeg", sound_args(path), RATE * 2 * 20, said):
        pieces.append(piece)
        got += len(piece)
        progress(min(1, got / (RATE * 2 * duration)))
    data = b"".join(pieces)
    samples = np.frombuffer(data, np.int16, count=len(data) // 2)
    return samples, Sound(silences=find_silences(samples, duration), loudness=_number(said[0], "I", "LUFS"), peak=_number(said[0], "Peak", "dBFS"))


def _number(text: str, name: str, unit: str) -> float | None:
    found = re.findall(rf"\b{name}:\s+(-?[\d.]+) {unit}", text)
    value = float(found[-1]) if found else None
    return value if value is not None and value > -70 else None  # -70 is how FFmpeg says "nothing"


def find_silences(samples: np.ndarray, duration: float, shortest: float = MIN_SILENCE) -> tuple[Span, ...]:
    """Quiet is measured against this video's own speech and background noise, because a
    fixed limit misses the pauses in noisy videos and cuts the speech in quiet ones."""
    levels = _levels(samples)
    if not len(levels):
        return (Span(start=0, end=duration),)
    quiet = levels < _limit(levels)
    spans = []
    for start, end in _runs(quiet):
        if spans and start - spans[-1][1] <= CLICK:
            spans[-1][1] = end
        else:
            spans.append([start, end])
    if (last := len(levels)) * STEP / RATE < duration:  # the picture goes on after the sound
        if spans and spans[-1][1] == last:
            spans[-1][1] = duration * RATE / STEP
        else:
            spans.append([last, duration * RATE / STEP])
    times = ((round(a * STEP / RATE, 3), round(min(b * STEP / RATE, duration), 3)) for a, b in spans)
    return tuple(Span(start=a, end=b) for a, b in times if b - a >= shortest)


def _limit(levels: np.ndarray) -> float:
    background, speech = np.percentile(levels, (5, 95))
    if speech < -60:
        return 0.0  # nothing to hear in the whole file
    return max(min(background + 8, speech - 12), speech - 30)


def _levels(samples: np.ndarray) -> np.ndarray:
    """Loudness in dB for every STEP, smoothed over three of them."""
    count = len(samples) // STEP
    power = np.empty(count, np.float32)
    for at in range(0, count, 6000):  # a minute at a time, to need little memory
        part = samples[at * STEP : min(at + 6000, count) * STEP].reshape(-1, STEP).astype(np.float32) / 32768
        power[at : at + len(part)] = (part**2).mean(axis=1)
    if count >= 3:
        power = np.convolve(power, np.ones(3) / 3, mode="same")
    return 10 * np.log10(np.maximum(power, 1e-10))


def _runs(on: np.ndarray) -> list[tuple[int, int]]:
    """Where `on` is true, as (start, end)."""
    edges = np.flatnonzero(np.diff(np.concatenate(([0], on.astype(np.int8), [0]))))
    return [(int(a), int(b)) for a, b in zip(edges[::2], edges[1::2])]
