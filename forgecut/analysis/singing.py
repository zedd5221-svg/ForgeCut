"""The words of a song, and when each of them is sung.

Singing over music is much harder than speech, so this is another way of listening than `speech.py`, chosen by measuring
with a song of which every time was known:
- The speech model listens to the plain mix, without an example text and without looking for speech first. With the voice
  taken out of the music, it understood fewer words.
- It says when a word ends, but not when it starts: that is always the end of the word before. So each word is looked for
  between its two times, where the voice really comes in (`rises`). That took the words within 0.1 s from 30% to 86%.
- Lyrics that the user corrected or pasted are put on the sound by the same model (`place_lyrics`), which only has to
  find them then.
"""

import logging
from collections.abc import Callable
from pathlib import Path

import numpy as np

from ..core.ffmpeg import stream_tool
from .lyrics import Given, matched, plain, read_lyrics
from .models import AnalysisError, SpeechModel
from .result import ENERGY_STEP, Line, Lyrics, Transcript, Word
from .sound import RATE
from .speech import AUTO, on_best_device, opened

PAUSE = 0.7  # this long without a word starts a new line
STEPS = 100  # in a second: how exact the places of words are
WINDOW = 24.0  # seconds of lyrics that are placed together. The model hears 30 at once
ROOM = 1.5  # seconds around them
SHORTEST = 0.05
EARLY = 0.02  # what we find is the middle of the rise of the voice

log = logging.getLogger(__name__)
Progress = Callable[[float], None]


def energy_of(samples: np.ndarray) -> tuple[float, ...]:
    """How strong the music is, from 0 to 1, compared with the rest of this song."""
    step = round(RATE * ENERGY_STEP)
    many = len(samples) // step
    if not many:
        return ()
    loud = np.sqrt((samples[: many * step].reshape(many, step).astype(np.float32) ** 2).mean(1) + 1)
    level = 20 * np.log10(loud)
    low, high = np.percentile(level, (5, 98))
    if high < 26:  # nothing but noise
        return (0.0,) * many
    low = max(low, high - 30)
    return tuple(np.clip((level - low) / max(3.0, high - low), 0, 1).round(2).tolist())


# Where the voice comes in


def rises(path: Path) -> np.ndarray:
    """How much the voice comes up at each moment, `STEPS` times a second. 1 is a clear start of a word.
    A voice is in the middle between left and right, and it goes on longer than a drum."""
    import librosa
    from scipy.ndimage import gaussian_filter1d, median_filter

    args = ["-hide_banner", "-nostats", "-i", path, "-map", "0:a:0", "-af", f"aresample={RATE}:async=1:first_pts=0,aformat=sample_fmts=s16:channel_layouts=stereo", "-f", "s16le", "pipe:1"]
    data = b"".join(stream_tool("ffmpeg", args, RATE * 4 * 20))
    sound = np.frombuffer(data, np.int16, count=len(data) // 4 * 2).reshape(-1, 2).astype(np.float32) / 32768
    if len(sound) < RATE // 2:
        return np.zeros(max(1, len(sound) * STEPS // RATE), np.float32)
    size, hop = 512, RATE // STEPS
    left, right = (librosa.stft(np.ascontiguousarray(sound[:, n]), n_fft=size, hop_length=hop) for n in (0, 1))
    middle, side = np.abs(left + right) / 2, np.abs(left - right) / 2
    middle *= (middle**2 / (middle**2 + (2 * side) ** 2 + 1e-9)) ** 1.5
    going_on, short = median_filter(middle, (1, 21)) ** 2, median_filter(middle, (17, 1)) ** 2
    middle *= going_on / (going_on + short + 1e-9)
    bands = librosa.filters.mel(sr=RATE, n_fft=size, n_mels=40, fmin=300, fmax=3500) @ middle**2
    level = 10 * np.log10(bands + 1e-6 * bands.max() + 1e-12)
    up = np.maximum(0, level[:, 3:] - level[:, :-3]).mean(0)
    up = gaussian_filter1d(np.concatenate([np.zeros(1), up, np.zeros(2)]), 1.0)
    return (up / max(1e-6, np.percentile(up, 95))).astype(np.float32)


def settled(starts: np.ndarray, ends: np.ndarray, up: np.ndarray) -> np.ndarray:
    """When each word really starts, from the times of the model and `rises`: the best places for all of them together, in order."""
    if not len(starts):
        return starts
    step = 2  # a coarse look first, every 0.02 s
    long = min(3.0, float((ends - starts).max()))
    many = int((long + 0.45) * STEPS / step) + 1
    places = np.round((starts - 0.15) * STEPS / step).astype(int)[:, None] * step + np.arange(many)[None] * step
    at = places / STEPS
    top = np.maximum.reduce([np.roll(up, 1), up, np.roll(up, -1)])
    cost = -np.minimum(np.where((places >= 0) & (places < len(up)), top[np.clip(places, 0, len(up) - 1)], 0), 1.6)
    cost += 3 * np.maximum(0, starts[:, None] + 0.04 - at) + 3 * np.maximum(0, at - (ends[:, None] - 0.08)) + np.maximum(0, ends[:, None] - 0.5 - at)
    best, back = cost[0], []
    for i in range(1, len(starts)):
        ways = best[None] + np.where(at[i][:, None] - at[i - 1][None] >= 0.09, 0, 1e3)
        back.append(ways.argmin(1))
        best = cost[i] + ways[np.arange(many), back[-1]]
    chosen = [int(best.argmin())]
    for ways in reversed(back):
        chosen.append(int(ways[chosen[-1]]))
    found = places[np.arange(len(starts)), chosen[::-1]]
    near = found[:, None] + np.arange(-3, 4)  # and then exactly
    found = near[np.arange(len(found)), up[np.clip(near, 0, len(up) - 1)].argmax(1)]
    return np.maximum(0, np.maximum.accumulate(found / STEPS) - EARLY)


def _exact(words: list[Word], up: np.ndarray) -> list[Word]:
    starts = settled(np.array([w.start for w in words]), np.array([w.end for w in words]), up)
    done = []
    for n, (word, start) in enumerate(zip(words, starts.tolist())):
        until = starts[n + 1] if n + 1 < len(words) else np.inf
        end = max(start + SHORTEST, min(max(word.end, start + 0.12), float(until)))
        done.append(word.model_copy(update={"start": round(start, 3), "end": round(end, 3)}))
    return done


# Listening


def hear_song(samples: np.ndarray, path: Path, model: SpeechModel, language: str, card: bool, progress: Progress) -> Transcript:
    """What is sung, as the speech model understands it. It is often wrong, so the user can correct it."""
    sound = samples.astype(np.float32) / 32768

    def listen(device: str, kind: str) -> tuple[str, list[list[Word]]]:
        whisper, spoken = opened(model, device, kind), language
        if spoken == AUTO:
            spoken, sure, _ = whisper.detect_language(sound, vad_filter=False, language_detection_segments=4)
            log.info("The song is in %s (%.0f%% sure)", spoken, sure * 100)
        parts, info = whisper.transcribe(sound, language=spoken, word_timestamps=True, vad_filter=False, condition_on_previous_text=False)
        lines = []
        for part in parts:
            if part.no_speech_prob > 0.6 and len(part.words or []) < 4:
                continue  # it likes to say "you" or "thank you" where nobody sings
            lines.append([Word(text=w.word, start=round(float(w.start), 3), end=round(float(w.end), 3), sure=round(float(w.probability), 3)) for w in part.words or [] if plain(w.word)])
            progress(min(1, part.end / info.duration))
        return spoken, [line for line in lines if line]

    spoken, lines = _run(card, listen)
    words = _exact([w for line in lines for w in line], rises(path))
    sizes = iter([len(line) for line in lines])
    done, now, left = [], [], next(sizes, 0)
    for word in words:
        if now and (word.start - now[-1].end >= PAUSE or left == 0 or now[-1].text.rstrip("\"'”’)").endswith((".", "?", "!", "。", "？", "！"))):
            done.append(Line(words=tuple(now)))
            now = []
        if left == 0:
            left = next(sizes)
        now.append(word)
        left -= 1
    lines = (*done, Line(words=tuple(now))) if now else tuple(done)
    return Transcript(language=spoken, asked=language, model=model.id, lines=lines)


def _run(card: bool, work: Callable[[str, str], object]):
    try:
        return on_best_device(card, work)
    except AnalysisError as e:
        raise AnalysisError("The words of the song could not be read. Try a smaller speech model in Tools > PC check.") from e


def place_lyrics(samples: np.ndarray, path: Path, text: str, heard: Transcript | None, model: SpeechModel, card: bool, progress: Progress) -> Lyrics:
    """When each word of the user is sung."""
    given, length = read_lyrics(text), len(samples) / RATE
    if not given:
        return Lyrics(text=text, model=model.id, lines=())
    about = guessed(given, heard.words if heard else [], length)
    groups = _groups(about)
    sound = samples.astype(np.float32) / 32768

    def place(device: str, kind: str) -> list[Word]:
        from faster_whisper.audio import pad_or_trim
        from faster_whisper.tokenizer import Tokenizer

        whisper, words = opened(model, device, kind), []
        letters = Tokenizer(whisper.hf_tokenizer, whisper.model.is_multilingual, task="transcribe", language=heard.language if heard else "en")
        for number, (first, end) in enumerate(groups):
            start = max(0.0, about[first][0] - ROOM)
            until = min(length, about[end - 1][1] + ROOM, start + 29.5)
            these = [w for g in given[first:end] for w in g.words]
            picture = whisper.feature_extractor(sound[int(start * RATE) : int(until * RATE)])[..., :-1]
            found = whisper.find_alignment(letters, [[t for w in these for t in letters.encode(" " + w)]], whisper.encode(pad_or_trim(picture)), picture.shape[-1])
            words += _back(these, found[0] if found else [], start, until)
            progress((number + 1) / len(groups))
        return words

    words = _exact(_run(card, place), rises(path))
    lines, at = [], 0
    for line in given:
        mine = words[at : at + len(line.words)]
        at += len(line.words)
        if line.times:  # the user knows them
            mine = [w.model_copy(update={"start": t, "end": max(t + SHORTEST, w.end)}) if t is not None else w for w, t in zip(mine, line.times)]
        lines.append(mine)
    return Lyrics(text=text, model=model.id, lines=tuple(Line(words=tuple(line)) for line in _in_order(lines)))


def _in_order(lines: list[list[Word]]) -> list[list[Word]]:
    now, done = 0.0, []
    for line in lines:
        mine = []
        for word in line:
            start = max(now, word.start)
            mine.append(word.model_copy(update={"start": round(start, 3), "end": round(max(start + SHORTEST, word.end), 3)}))
            now = start + SHORTEST
        done.append(mine)
    return done


def guessed(given: list[Given], heard: list[Word], length: float) -> list[tuple[float, float]]:
    """From when until when each line is sung, more or less: from its own time, or else from the words that were heard."""
    words = [(n, plain(w)) for n, line in enumerate(given) for w in line.words]
    pairs = matched([w for _, w in words], [plain(w.text) for w in heard])
    found: dict[int, list[float]] = {}
    for i, j in pairs:
        found.setdefault(words[i][0], []).extend((heard[j].start, heard[j].end))
    size = [sum(len(plain(w)) + 1 for w in line.words) for line in given]
    known = {n: (line.at, None) if line.at is not None else (min(found[n]), max(found[n])) if n in found else None for n, line in enumerate(given)}
    starts, ends = [k[0] if k else None for k in known.values()], [k[1] if k else None for k in known.values()]
    begin, stop = (heard[0].start, heard[-1].end) if heard else (0.0, length)
    n = 0
    while n < len(given):  # lines between two known ones share the time there
        if starts[n] is not None:
            n += 1
            continue
        last = next((k for k in range(n, len(given)) if starts[k] is not None), len(given))
        low = (ends[n - 1] or starts[n - 1] + 0.06 * size[n - 1]) if n else max(0.0, min(begin, (starts[last] if last < len(given) else length) - 0.07 * sum(size[n:last])))
        high = starts[last] if last < len(given) else max(stop, min(length, low + 0.07 * sum(size[n:last])))
        high, at = max(high, low), low
        for k in range(n, last):
            starts[k] = at
            at += (high - low) * size[k] / sum(size[n:last])
            ends[k] = at
        n = last
    spans = []
    for k, start in enumerate(starts):
        until = starts[k + 1] if k + 1 < len(given) else length
        spans.append((start, max(start + 0.2, min(until, ends[k] if ends[k] is not None else start + 0.12 * size[k] + 1))))
    return spans


def _groups(about: list[tuple[float, float]]) -> list[tuple[int, int]]:
    """Which lines are placed together: the first, and the one after the last."""
    groups, first = [], 0
    for n in range(1, len(about) + 1):
        if n == len(about) or about[n][1] - about[first][0] > WINDOW:
            groups.append((first, n))
            first = n
    return groups


def _back(words: list[str], found: list[dict], start: float, until: float) -> list[Word]:
    """What the model placed, as the words of the user: it has another idea of where a word ends."""
    pieces = [(plain(f["word"]), float(f["start"]), float(f["end"]), float(f["probability"])) for f in found]
    done, at = [], 0
    for word in words:
        want, got, mine = len(plain(word)), 0, []
        while at < len(pieces) and (got < want or not pieces[at][0]):
            if pieces[at][0]:
                mine.append(pieces[at])
            got += len(pieces[at][0])
            at += 1
        last = done[-1].end if done else start
        a, b = (start + mine[0][1], start + mine[-1][2]) if mine else (last, last + 0.2)
        a = min(max(a, done[-1].start if done else 0), until)
        done.append(Word(text=" " + word, start=round(a, 3), end=round(max(a + SHORTEST, min(b, until + 1)), 3), sure=round(min(1.0, max(0.0, float(np.mean([m[3] for m in mine])) if mine else 0.0)), 3)))
    return done
