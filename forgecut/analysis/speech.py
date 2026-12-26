"""Speech to text with the time of every word, on this PC."""

import logging
import os
from collections.abc import Callable

import numpy as np

from .models import AnalysisError, SpeechModel, gpu_folders
from .result import Line, Span, Transcript, Word
from .sound import RATE, find_silences

AUTO = "auto"
PAUSE = 0.7  # a pause this long starts a new line
LONG_LINE = 90  # letters
SHORTEST_WORD = 0.02  # the model sometimes says 0
SHORT_QUIET = 0.1  # quiet parts this long are enough to correct the edges of words

# The big models copy the style of what came before. Without an example they sometimes
# stop writing punctuation, and then the times of the words are wrong by seconds. The
# small models must not get one: it made them lose or repeat whole sentences.
EXAMPLES = {
    "en": "Hello, and welcome. Um, so, today we are talking about it. Let's begin!",
    "tl": "Hello, kumusta kayo? Um, so, ano, pag-uusapan natin ito ngayon. Let's begin!",
}

log = logging.getLogger(__name__)


def write_down(samples: np.ndarray, model: SpeechModel, language: str, card: bool, progress: Callable[[float], None]) -> Transcript:
    """`samples` are 16-bit at 16 kHz. `card` allows the graphics card; without a usable one the processor does it."""
    sound = samples.astype(np.float32) / 32768
    found = _use_best_device(sound, model, language, card, progress)
    quiet = find_silences(samples, len(samples) / RATE, SHORT_QUIET)
    return Transcript(language=found[0], asked=language, model=model.id, lines=make_lines(fit_to_sound(found[1], quiet)))


def _use_best_device(sound: np.ndarray, model: SpeechModel, language: str, card: bool, progress: Callable[[float], None]) -> tuple[str, list[Word]]:
    return on_best_device(card, lambda device, kind: _listen(sound, model, language, device, kind, progress))


def on_best_device(card: bool, listen: Callable[[str, str], object]):
    """`listen` gets the name of the device and the kind of numbers that suits it."""
    if card and (folders := gpu_folders()):
        for folder in folders:
            os.add_dll_directory(str(folder))
        os.environ["PATH"] = os.pathsep.join([*map(str, folders), os.environ.get("PATH", "")])
        try:
            return listen("cuda", "int8_float16")
        except (RuntimeError, ValueError) as e:  # too little free memory, an old driver, and so on
            log.warning("The graphics card can't be used, going on with the processor: %s", e)
    try:
        return listen("cpu", "int8")
    except (RuntimeError, MemoryError) as e:
        log.exception("Speech to text failed")
        raise AnalysisError("The speech could not be read. Try a smaller speech model in Tools > PC check.") from e


def opened(model: SpeechModel, device: str, kind: str):
    from faster_whisper import WhisperModel  # slow to load, and only needed here

    return WhisperModel(str(model.folder), device=device, compute_type=kind, cpu_threads=0 if device == "cuda" else _threads(), local_files_only=True)


def _listen(sound: np.ndarray, model: SpeechModel, language: str, device: str, kind: str, progress: Callable[[float], None]) -> tuple[str, list[Word]]:
    whisper = opened(model, device, kind)
    if language == AUTO:  # look at up to two minutes of speech, not only the first 30 seconds
        language, sure, _ = whisper.detect_language(sound, vad_filter=True, language_detection_segments=4)
        log.info("The language is %s (%.0f%% sure)", language, sure * 100)
    segments, info = whisper.transcribe(
        sound,
        language=language,
        initial_prompt=EXAMPLES.get(language) if model.big else None,
        word_timestamps=True,
        vad_filter=True,  # skip parts without speech, where it would make words up
    )
    log.info("Listening with %s on %s", model.id, device)
    words = []
    for segment in segments:
        words += [Word(text=w.word, start=round(float(w.start), 3), end=round(float(w.end), 3), sure=round(float(w.probability), 3)) for w in segment.words or []]
        progress(min(1, segment.end / info.duration))
    return language, words


def _threads() -> int:
    import psutil

    return max(1, psutil.cpu_count(logical=False) or 4)


def fit_to_sound(words: list[Word], quiet: tuple[Span, ...]) -> list[Word]:
    """The model often starts a word a little early, inside the pause before it. The measured
    silences are exact, so move edges that lie in one to where the sound really starts or stops."""
    fitted, first = [], 0
    for word in words:
        start, end = word.start, word.end
        while first < len(quiet) and quiet[first].end <= start:
            first += 1
        for part in quiet[first:]:
            if part.start >= end:
                break
            if part.start <= start and part.end >= end:  # all of it is quiet: the model may hear more than we measure
                continue
            if part.end - start <= end - part.start:  # the silence is nearer to the start of the word
                start = max(start, part.end)
            else:
                end = min(end, part.start)
        if end <= start:  # nothing was left of it
            start, end = word.start, word.end
        fitted.append(word.model_copy(update={"start": start, "end": max(end, start + SHORTEST_WORD)}))
    return fitted


def make_lines(words: list[Word]) -> tuple[Line, ...]:
    """Break at pauses and at the end of sentences, so each line is one thought."""
    lines, now = [], []
    for word in words:
        if now:
            letters = sum(len(w.text) for w in now)
            sentence_over = now[-1].text.rstrip("\"'”’)").endswith((".", "?", "!", "。", "？", "！")) and len(now) > 1
            if word.start - now[-1].end >= PAUSE or sentence_over or letters + len(word.text) > LONG_LINE:
                lines.append(Line(words=tuple(now)))
                now = []
        now.append(word)
    return (*lines, Line(words=tuple(now))) if now else tuple(lines)
