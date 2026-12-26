"""Music and small sounds for a documentary, calculated here: no song or recording of anybody is in them.

The same number always gives the same music, and another number gives another one.
"""

import math
from pathlib import Path

import numpy as np

from ..core.paths import narration_dir
from .voice import write_wav

RATE = 48000  # like the sound of the whole app
LONGEST = 3600.0  # seconds of music
PIECE = 240.0  # after so many seconds, it goes on with what it played before
WAY = 3  # raise it when the sounds are made in another way

CHORDS = (  # steps of a minor scale on which the chords stand, one for each bar
    (0, 5, 2, 6), (0, 3, 5, 4), (0, 6, 5, 6), (0, 2, 6, 3), (0, 5, 3, 4), (0, 0, 5, 6),
)  # fmt: skip
MINOR = (0, 2, 3, 5, 7, 8, 10)
MOODS = {"calm": "Calm", "curious": "Curious", "serious": "Serious"}
SPEEDS = {"calm": (74, 84), "curious": (98, 112), "serious": (84, 94)}  # beats in a minute


def _hertz(note: float) -> float:
    return 440 * 2 ** ((note - 69) / 12)


def _step(root: int, step: int) -> int:
    """The note on this step of the scale."""
    return root + 12 * (step // 7) + MINOR[step % 7]


def _echo(sound: np.ndarray, seconds: float, much: float, dice: np.random.Generator) -> np.ndarray:
    """As if it was played in a large room."""
    from scipy.signal import fftconvolve

    n = int(seconds * RATE)
    fall = np.exp(-5.5 * np.arange(n) / n)
    room = dice.standard_normal((n, 2)).astype(np.float32) * fall[:, None]
    room = np.cumsum(room, axis=0) * 0.08 + room * 0.2  # less of the high sounds
    room -= room.mean(0)
    room /= np.sqrt((room**2).sum(0))
    wet = np.stack([fftconvolve(sound[:, k], room[:, k])[: len(sound)] for k in (0, 1)], 1)
    return sound * (1 - 0.35 * much) + wet.astype(np.float32) * much


def _low(sound: np.ndarray, hertz: float) -> np.ndarray:
    from scipy.signal import butter, sosfilt

    return sosfilt(butter(2, min(0.95, hertz / (RATE / 2)), output="sos"), sound, axis=0).astype(np.float32)


def _add(out: np.ndarray, sound: np.ndarray, at: float, much: float, side: float = 0.0) -> None:
    """`side` from -1, left, to 1, right."""
    a = int(at * RATE)
    if a >= len(out):
        return
    part = sound[: len(out) - a]
    out[a : a + len(part), 0] += part * much * math.sqrt((1 - side) / 2) * 1.3
    out[a : a + len(part), 1] += part * much * math.sqrt((1 + side) / 2) * 1.3


def _pluck(hertz: float, long: float, bright: float) -> np.ndarray:
    """Between a marimba and a soft piano."""
    t = np.arange(int(long * RATE), dtype=np.float32) / RATE
    done = np.zeros_like(t)
    for k, much, fall in ((1, 1.0, 3.2), (2, 0.35 * bright, 5.5), (3.98, 0.22 * bright, 11.0), (6.1, 0.08 * bright, 20.0)):
        if hertz * k < 12000:
            done += much * np.sin(2 * math.pi * hertz * k * t) * np.exp(-fall * t)
    done[: int(0.004 * RATE)] *= np.linspace(0, 1, int(0.004 * RATE), dtype=np.float32)
    done[-int(0.02 * RATE) :] *= np.linspace(1, 0, int(0.02 * RATE), dtype=np.float32)
    return done


def _pad(notes: list[int], long: float, dice: np.random.Generator) -> np.ndarray:
    t = np.arange(int(long * RATE), dtype=np.float32) / RATE
    done = np.zeros((len(t), 2), np.float32)
    for note in notes:
        for side, off in ((0, -0.06), (1, 0.06), (0, 0.02), (1, -0.03)):
            hertz, start = _hertz(note + off), dice.uniform(0, 6.28)
            for k in range(1, 6):
                done[:, side] += np.sin(2 * math.pi * hertz * k * t + start * k).astype(np.float32) / k**1.7
    come, go = min(0.9, long * 0.35), min(1.1, long * 0.35)
    shape = np.minimum(1, t / come) * np.minimum(1, (long - t) / go)
    return done * shape[:, None] ** 1.4


def make_music(seconds: float, seed: int = 0, mood: str = "curious") -> np.ndarray:
    """It begins with little, gets fuller, and ends by itself."""
    seconds = min(LONGEST, max(4.0, seconds))
    out, bar = _composed(min(seconds, PIECE), seed, mood)
    if seconds > PIECE:
        from_, over = round(8 * bar * RATE), round(bar * RATE)
        out = out[: len(out) // round(bar * RATE) * round(bar * RATE)]
        again, come = out[from_:].copy(), np.linspace(0, 1, over, dtype=np.float32)[:, None]
        again[:over] *= come
        pieces = [out.copy()]
        while sum(map(len, pieces)) < seconds * RATE + over:
            pieces[-1][-over:] = pieces[-1][-over:] * (1 - come) + again[:over]
            pieces.append(again[over:].copy())
        out = np.concatenate(pieces)[: round(seconds * RATE)]
    come, go = int(0.05 * RATE), int(min(2.6, seconds / 4) * RATE)
    out[:come] *= np.linspace(0, 1, come, dtype=np.float32)[:, None]
    out[-go:] *= np.linspace(1, 0, go, dtype=np.float32)[:, None] ** 1.6
    level = math.sqrt(float((out**2).mean())) or 1.0
    out *= 0.085 / level
    return np.tanh(out * 1.15) / 1.15


def _composed(seconds: float, seed: int, mood: str) -> tuple[np.ndarray, float]:
    """Without its beginning and end, and how long a bar is."""
    dice = np.random.default_rng((seed, WAY, sorted(MOODS).index(mood)))
    low, high = SPEEDS[mood]
    beat = 60 / dice.integers(low, high + 1)
    bar = 4 * beat
    root = int(dice.integers(45, 53))
    chords = CHORDS[dice.integers(len(CHORDS))]
    eighths = 8 if mood != "calm" else 4
    pattern = [int(v) for v in dice.choice((0, 2, 4, 7, 9), eighths)]
    pattern[0] = 0
    rests = dice.random(eighths) < (0.12 if mood == "curious" else 0.3)
    rests[0] = False
    out = np.zeros((int((seconds + 0.1) * RATE), 2), np.float32)
    plucks, pads, drums = np.zeros_like(out), np.zeros_like(out), np.zeros_like(out)
    bars = math.ceil(seconds / bar)
    kick_t = np.arange(int(0.24 * RATE), dtype=np.float32) / RATE
    kick = np.sin(2 * math.pi * (46 * kick_t + 34 * 0.03 * (1 - np.exp(-kick_t / 0.03)))) * np.exp(-14 * kick_t)
    tick = dice.standard_normal(int(0.035 * RATE)).astype(np.float32) * np.exp(-140 * np.arange(int(0.035 * RATE)) / RATE)
    tick = np.diff(tick, prepend=0).astype(np.float32)
    known: dict[tuple, np.ndarray] = {}
    for n in range(bars):
        at, part = n * bar, n / max(1, bars)
        chord = chords[n % 4]
        full = min(1.0, 0.45 + n / 6) if part < 0.88 else 0.7
        key = ("pad", chord)
        if key not in known:
            known[key] = _pad([_step(root, chord), _step(root, chord + 2), _step(root, chord + 4)], bar + 0.9, dice)
        a = int(at * RATE)
        pads[a : a + len(known[key])] += known[key][: max(0, len(out) - a)] * 0.05
        resting = n >= 8 and n % 8 == 7  # a breath before it goes on
        for k in range(eighths):
            if rests[k] or n == 0 and k % 2 or resting and k > eighths // 2:
                continue
            note = _step(root + 12, chord + pattern[(k + (n // 4)) % eighths])
            if ("pluck", note) not in known:
                known["pluck", note] = _pluck(_hertz(note), 1.5, 0.9 if mood == "curious" else 0.6)
            _add(plucks, known["pluck", note], at + k * bar / eighths, (0.17 if k % 4 else 0.24) * full * dice.uniform(0.85, 1.0), 0.5 * math.sin(k * 2.1))
        if n >= 2 and part < 0.92:
            bass = _step(root - 12, chord)
            if ("bass", bass) not in known:
                known["bass", bass] = _pluck(_hertz(bass), 2.2, 0.35)
            _add(out, known["bass", bass], at, 0.36)
            _add(out, known["bass", bass], at + (2.5 if mood == "curious" else 2) * beat, 0.22)
        if n >= 4 and part < 0.9 and mood != "calm":
            for k in range(4):
                if mood == "curious" or k % 2 == 0:
                    _add(drums, kick, at + k * beat, 0.4 if k % 2 == 0 else 0.22)
                _add(drums, tick, at + (k + 0.5) * beat, 0.07, 0.3)
    out += _echo(plucks, 1.9, 0.5, dice) + _low(_echo(pads, 2.6, 0.5, dice), 1500 if mood != "calm" else 1100) + drums
    return out[: int(seconds * RATE)], bar


def as_played(sound: np.ndarray) -> np.ndarray:
    """How the preview wants it: two channels of 16 bits."""
    two = np.repeat(sound[:, None], 2, 1) if sound.ndim == 1 else sound
    return (np.clip(two, -1, 1) * 32767).astype(np.int16)


# Small sounds: name, and how long


def _noise(long: float, dice: np.random.Generator) -> np.ndarray:
    return dice.standard_normal(int(long * RATE)).astype(np.float32)


def _swept(noise: np.ndarray, start: float, middle: float, end: float) -> np.ndarray:
    """Noise through a filter that moves: something flies by."""
    hertz = np.interp(np.linspace(0, 1, len(noise)), (0, 0.45, 1), (start, middle, end))
    low = band = 0.0
    done = np.empty_like(noise)
    pull = 2 * np.sin(np.pi * np.minimum(hertz, RATE / 7) / RATE)
    for n in range(len(noise)):  # a small filter, sample by sample
        low += pull[n] * band
        band += pull[n] * (noise[n] - low - 0.9 * band)
        done[n] = band
    return done


def make_sound(name: str, seed: int = 0) -> np.ndarray:
    dice = np.random.default_rng((seed, WAY, sum(map(ord, name))))
    if name == "whoosh":
        sound = _swept(_noise(0.75, dice), 260, 1900, 500)
        sound *= np.sin(np.linspace(0, math.pi, len(sound))) ** 2.2
    elif name == "paper":
        sound = _swept(_noise(0.42, dice), 1800, 4200, 2400)
        crumple = np.interp(np.arange(len(sound)), np.linspace(0, len(sound), 36), dice.random(36) ** 2.2)
        sound *= crumple * np.sin(np.linspace(0, math.pi, len(sound))) ** 0.7
    elif name == "tick":
        t = np.arange(int(0.07 * RATE)) / RATE
        sound = np.sin(2 * math.pi * 2100 * t) * np.exp(-95 * t) + 0.35 * _noise(0.07, dice)[: len(t)] * np.exp(-260 * t)
    elif name == "pop":
        t = np.arange(int(0.14 * RATE)) / RATE
        sound = np.sin(2 * math.pi * (330 * t + 420 * 0.03 * (1 - np.exp(-t / 0.03)))) * np.exp(-34 * t)
    elif name == "typing":
        sound = np.zeros(int(0.9 * RATE))
        t = np.arange(int(0.03 * RATE)) / RATE
        for k in range(9):
            a = int((0.02 + k * 0.093 + dice.uniform(-0.012, 0.012)) * RATE)
            sound[a : a + len(t)] += (0.5 * dice.standard_normal(len(t)) * np.exp(-260 * t) + 0.5 * np.sin(2 * math.pi * dice.uniform(900, 1300) * t) * np.exp(-190 * t)) * dice.uniform(0.6, 1)
    else:  # a deep hit
        t = np.arange(int(1.6 * RATE)) / RATE
        sound = np.sin(2 * math.pi * (38 * t + 60 * 0.05 * (1 - np.exp(-t / 0.05)))) * np.exp(-3.2 * t) + 0.12 * _noise(1.6, dice)[: len(t)] * np.exp(-28 * t)
    sound = np.asarray(sound, np.float32)
    end = int(0.012 * RATE)
    sound[-end:] *= np.linspace(1, 0, end, dtype=np.float32)
    return sound / max(1e-6, float(np.abs(sound).max())) * 0.7


SOUNDS = {"whoosh": "Whoosh", "paper": "Paper", "tick": "Tick", "pop": "Pop", "typing": "Typing", "hit": "Deep hit"}


def music_file(seconds: float, seed: int, mood: str, ready: np.ndarray | None = None) -> Path:
    """Made once, and then kept. `ready` is the same music, when it was made before."""
    file = narration_dir() / f"Music {mood} {seed} {math.ceil(seconds)}s v{WAY}.wav"
    if not file.is_file():
        write_wav(file, make_music(math.ceil(seconds), seed, mood) if ready is None else ready.astype(np.float32) / 32767, RATE)
    return file


def sound_file(name: str) -> Path:
    file = narration_dir() / f"{SOUNDS[name]} v{WAY}.wav"
    if not file.is_file():
        write_wav(file, make_sound(name), RATE)
    return file
