"""The narrator: reads a text aloud, and knows when every word is said.

The voice is Kokoro (Apache 2.0). How words sound comes from espeak-ng (GPL 3), which is only loaded in the
program that speaks (`speak.py`), never in the window. Both are files in data/models/voice.
"""

import ctypes
import logging
import os
import re
import wave
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from ..core.paths import models_dir

log = logging.getLogger(__name__)

MODEL, VOICES = "kokoro-v1.0.int8.onnx", "voices-v1.0.bin"
RATE = 24000
FRAME = 600  # samples for one step of the length of a sound
EARLY = 3  # steps that the sound comes before its own plan
MOST = 480  # sounds in one piece; the model takes 510
PAUSE, LONG_PAUSE = 0.32, 0.75  # after a sentence, and after a paragraph
LENGTHS = "/encoder/Clip_output_0"  # inside the model: how many steps each sound lasts

KNOWN = {  # the voices that sound best, by the makers' own marks
    "af_heart": "Heart (US, warm)", "af_bella": "Bella (US, lively)", "af_nicole": "Nicole (US, soft)", "am_michael": "Michael (US, calm)", "am_fenrir": "Fenrir (US, deep)",
    "am_puck": "Puck (US, young)", "bf_emma": "Emma (British)", "bf_isabella": "Isabella (British)", "bm_george": "George (British)", "bm_fable": "Fable (British)",
}  # fmt: skip
NORMAL = "am_michael"

LETTERS = dict(zip(
    ";:,.!?—…\"()“” ̃ʣʥʦʨᵝꭧAIOQSTWYᵊabcdefhijklmnopqrstuvwxyzɑɐɒæβɔɕçɖðʤəɚɛɜɟɡɥɨɪʝɯɰŋɳɲɴøɸθœɹɾɻʁɽʂʃʈʧʊʋʌɣɤχʎʒʔˈˌːʰʲ↓→↗↘ᵻ",
    (1, 2, 3, 4, 5, 6, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 31, 33, 35, 36, 39, 41, 42, 43, 44, 45, 46, 47, 48, 50, 51, 52, 53, 54, 55, 56, 57, 58, 59, 60,
     61, 62, 63, 64, 65, 66, 67, 68, 69, 70, 71, 72, 75, 76, 77, 78, 80, 81, 82, 83, 85, 86, 87, 90, 92, 99, 101, 102, 103, 110, 111, 112, 113, 114, 115, 116, 118, 119, 120, 123, 125,
     126, 128, 129, 130, 131, 132, 133, 135, 136, 138, 139, 140, 142, 143, 147, 148, 156, 157, 158, 162, 164, 169, 171, 172, 173, 177),
))  # fmt: skip
# from the letters of espeak to those the voice learned
SOUNDS = (("ʔˌn̩", "tᵊn"), ("ʔn̩", "tᵊn"), ("ʔn", "tᵊn"), ("ʔ", "t"), ("a^ɪ", "I"), ("a^ʊ", "W"), ("d^ʒ", "ʤ"), ("e^ɪ", "A"), ("t^ʃ", "ʧ"), ("ɔ^ɪ", "Y"), ("ə^l", "ᵊl"), ("ʲo", "jo"), ("ʲə", "jə"), ("ʲ", ""), ("ɚ", "əɹ"), ("r", "ɹ"), ("x", "k"), ("ç", "k"), ("ɬ", "l"), ("̃", ""))  # fmt: skip
AMERICAN = (("o^ʊ", "O"), ("ɜːɹ", "ɜɹ"), ("ɜː", "ɜɹ"), ("ɪə", "iə"), ("ː", ""))
BRITISH = (("e^ə", "ɛː"), ("iə", "ɪə"), ("ə^ʊ", "Q"))


class VoiceError(Exception):
    """With words the user can understand."""


@dataclass(frozen=True)
class Spoken:
    text: str
    start: float
    end: float


def voice_dir() -> Path:
    return models_dir() / "voice"


def ready() -> bool:
    folder = voice_dir()
    return all((folder / name).is_file() for name in (MODEL, VOICES, "espeak-ng.dll")) and (folder / "espeak-ng-data").is_dir()


# --- the text ---


def paragraphs(text: str) -> list[list[str]]:
    """The sentences of each paragraph, tidied."""
    text = text.replace("’", "'").replace("‘", "'").replace("–", "-").replace("\u00a0", " ")
    parts = []
    for block in re.split(r"\n\s*\n|\r\n\s*\r\n", text.replace("\r\n", "\n")):
        found = [s for line in block.split("\n") for s in sentences(line)]
        if found:
            parts.append(found)
    return parts


SHORT = {"mr", "mrs", "ms", "dr", "st", "sr", "jr", "prof", "gen", "sen", "rep", "gov", "capt", "lt", "col", "no", "vs", "etc", "inc", "co", "ltd", "approx", "est", "u.s", "u.k", "u.n", "a.m", "p.m", "e.g", "i.e", "b.c", "a.d"}


def sentences(line: str) -> list[str]:
    line = re.sub(r"\s+", " ", re.sub(r"^\s*(?:[-*•▪]|\d{1,2}[.)])\s+", "", line)).strip()
    found, start = [], 0
    for end in re.finditer(r"[.!?…]+[\"”')\]]*(?=\s+[\"“'(\[]?[A-Z0-9¡¿À-Þ]|$)", line):
        last = re.sub(r"^\W+", "", line[start : end.start()].split(" ")[-1]).lower()
        if end.group().startswith(".") and end.end() < len(line) and (last in SHORT or len(last) == 1 and last.isalpha() and last != "i"):
            continue
        found.append(line[start : end.end()].strip())
        start = end.end()
    if line[start:].strip():
        found.append(line[start:].strip())
    return [s for s in found if re.search(r"\w", s)]


# --- how it is read ---

ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
TENS = "zero ten twenty thirty forty fifty sixty seventy eighty ninety".split()
MONEY = {"$": "dollars", "US$": "dollars", "₱": "pesos", "€": "euros", "£": "pounds", "¥": "yen", "₹": "rupees"}
UNITS = {"km": "kilometers", "km²": "square kilometers", "m": "meters", "cm": "centimeters", "mm": "millimeters", "kg": "kilograms", "mph": "miles per hour", "km/h": "kilometers per hour", "ft": "feet", "°C": "degrees Celsius", "°F": "degrees Fahrenheit"}  # fmt: skip
LARGE = ("hundred", "thousand", "million", "billion", "trillion")
SAID = {"&": "and", "+": "plus", "=": "equals", "vs": "versus", "vs.": "versus", "Dr.": "Doctor", "Mr.": "Mister", "Mrs.": "Missis", "St.": "Saint", "No.": "number", "U.S.": "U S", "U.K.": "U K", "U.N.": "U N", "e.g.": "for example", "i.e.": "that is", "etc.": "et cetera", "w/": "with"}  # fmt: skip


def as_read(words: list[str]) -> list[str]:
    """How each word is read aloud. What a word gives away stays empty: the "dollars" of "$20 million" come after "million"."""
    read, owed = [], ""
    words = [w.strip(",;:!?()\"“”…") for w in words]
    words = [w[:-1] if w.endswith(".") and w not in SAID and not re.search(r"\.[A-Za-z]\.$", w) else w for w in words]
    for n, word in enumerate(words):
        after = words[n + 1].lower() if n + 1 < len(words) else ""
        said = SAID.get(word)
        if said is None and (money := re.fullmatch(r"(US\$|[$₱€£¥₹])(\d[\d,]*(?:\.\d+)?)([kKmMbB]|bn)?", word)):
            sign, number, short = money.groups()
            large = {"k": "thousand", "m": "million", "b": "billion", "bn": "billion"}.get((short or "").lower(), "")
            coins = MONEY[sign]
            if after in LARGE and not large:
                said, owed = number, coins
            elif "." in number and not large and len(number.split(".")[1]) == 2:
                whole, cents = number.split(".")
                said = f"{whole} {coins}" + (f" {int(cents)}" if int(cents) else "")
            else:
                said = f"{number} {large} {coins if number != '1' or large else coins.rstrip('s')}".replace("  ", " ")
        elif said is None and re.fullmatch(r"1[1-9]\d\d|20\d\d", word):
            said = year(int(word))
        elif said is None and (decade := re.fullmatch(r"(1[1-9]\d0|20\d0)'?s", word)):
            said = re.sub(r"y$", "ie", year(int(decade[1]))) + "s"
        elif said is None and (years := re.fullmatch(r"(1[1-9]\d\d|20\d\d)-(1[1-9]\d\d|20\d\d)", word)):
            said = f"{year(int(years[1]))} to {year(int(years[2]))}"
        elif said is None and (share := re.fullmatch(r"([+-]?[\d,.]+)%", word)):
            said = f"{share[1].replace('-', 'minus ')} percent"
        elif said is None and (measure := re.fullmatch(r"([\d,.]+)(km/h|km²|km|cm|mm|kg|mph|ft|°C|°F|m)", word)):
            said = f"{measure[1]} {UNITS[measure[2]]}"
        elif said is None and word in UNITS and n and re.search(r"\d$", words[n - 1]):
            said = UNITS[word]
        elif said is None and (span := re.fullmatch(r"([\d,.]+)-([\d,.]+)", word)):
            said = f"{span[1]} to {span[2]}"
        elif said is None and word.startswith("#") and len(word) > 1:
            said = ("number " if word[1:].isdigit() else "hashtag ") + word[1:]
        said = word if said is None else said
        if owed and word.lower() in LARGE and after not in LARGE:
            said, owed = f"{said} {owed}", ""
        read.append(said)
    return read


def year(number: int) -> str:
    first, last = divmod(number, 100)
    if number // 10 == 200 or not last and first % 10 == 0:
        return f"{ONES[first // 10]} thousand" + (f" {ONES[last]}" if last else "")
    return f"{_two(first)} " + ("hundred" if not last else f"oh {ONES[last]}" if last < 10 else _two(last))


def _two(number: int) -> str:
    return ONES[number] if number < 20 else TENS[number // 10] + (f" {ONES[number % 10]}" if number % 10 else "")


# --- how it sounds ---


class Sounds:
    """Turns words into sounds with espeak-ng."""

    def __init__(self, folder: Path, british: bool = False):
        self._lib = ctypes.CDLL(str(folder / "espeak-ng.dll"))
        self._lib.espeak_Initialize.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_char_p, ctypes.c_int]
        if self._lib.espeak_Initialize(2, 0, str(folder / "espeak-ng-data").encode("mbcs"), 0) <= 0:  # 2: nothing is played
            raise VoiceError("The voice could not be started. Its files may be damaged.")
        self._lib.espeak_SetVoiceByName.argtypes = [ctypes.c_char_p]
        if self._lib.espeak_SetVoiceByName(b"en-gb-x-rp" if british else b"en-us"):
            raise VoiceError("The voice could not be started. Its files may be damaged.")
        self._read = self._lib.espeak_TextToPhonemes
        self._read.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.c_int, ctypes.c_int]
        self._read.restype = ctypes.c_char_p
        self._british = british

    def of(self, text: str) -> str:
        """Of a few words without marks between them."""
        data = ctypes.create_string_buffer(text.encode("utf-8"))
        at, parts = ctypes.c_void_p(ctypes.addressof(data)), []
        while at.value:
            parts.append((self._read(ctypes.byref(at), 1, 0x02 | 0x80 | ord("^") << 8) or b"").decode("utf-8", "replace"))
        sound = re.sub(r"\([a-z-]+\)", "", " ".join(p.strip() for p in parts if p.strip()))
        for old, new in (*SOUNDS, *(BRITISH if self._british else AMERICAN)):
            sound = sound.replace(old, new)
        sound = re.sub(r"(\S)̩", r"ᵊ\1", sound).replace("^", "")
        return "".join(c for c in sound if c in LETTERS)


# A comma in 7,600 and the points of U.S. and Dr. are no marks.
MARKS = re.compile(r"((?<!U\.[SKN])(?<!\bDr)(?<!\bMr)(?<!\bMrs)(?<!\bSt)(?<!\bvs)(?<!\bNo)(?<!\be\.g)(?<!\bi\.e)(?<!\betc)[;:,.!?…—\"“”()]+(?=[\s;:,.!?…—\"“”()]|$)|(?<=\s)[\"“(]+|^[\"“(]+|\s-+\s|—)")


def sounded(text: str, sounds: Sounds) -> tuple[str, list[int]]:
    """The sounds of a sentence, and for each of them the word it belongs to (counted from 0; -1 for none)."""
    letters, owners, word = "", [], 0
    for n, part in enumerate(MARKS.split(text)):
        if n % 2:  # marks
            mark = "—" if "-" in part or "—" in part else part.strip()[:1]
            mark = {"“": "“", "(": "("}.get(mark, mark)
            letters += mark + " "
            owners += [-1, -1]
            continue
        words = [w for w in part.split() if w]
        if not words:
            continue
        read = as_read(words)
        said = sounds.of(" ".join(read))
        letters += said
        owners += [-1 if k < 0 else word + k for k in _owners(said, [sounds.of(w) if w else "" for w in read])]
        word += len(words)
    letters = letters.rstrip()
    return letters, owners[: len(letters)]


def _owners(said: str, alone: list[str]) -> list[int]:
    """Which word each sound of the whole belongs to. Words sound a little different next to others, so the two
    are laid beside each other as well as they fit."""
    joined = [(c, n) for n, w in enumerate(alone) for c in w if c not in " ˈˌ"]
    whole = [(i, c) for i, c in enumerate(said) if c not in " ˈˌ"]
    a, b = len(whole), len(joined)
    if not a or not b:
        return [-1] * len(said)
    cost = np.zeros((a + 1, b + 1), np.float32)
    cost[:, 0], cost[0, :] = np.arange(a + 1), np.arange(b + 1)
    for i in range(1, a + 1):
        for j in range(1, b + 1):
            cost[i, j] = min(cost[i - 1, j - 1] + (whole[i - 1][1] != joined[j - 1][0]) * 1.2, cost[i - 1, j] + 1, cost[i, j - 1] + 1)
    owner, i, j = [-1] * len(said), a, b
    while i:
        if j and cost[i, j] == np.float32(cost[i - 1, j - 1] + np.float32((whole[i - 1][1] != joined[j - 1][0]) * 1.2)):
            owner[whole[i - 1][0]] = joined[j - 1][1]
            i, j = i - 1, j - 1
        elif j and cost[i, j] == cost[i, j - 1] + 1:
            j -= 1
        else:
            owner[whole[i - 1][0]] = joined[max(0, j - 1)][1]
            i -= 1
    return owner


# --- the voice ---


def _with_lengths(model: bytes) -> bytes:
    """The model, asked to tell also how long each sound lasts. Parts written after each other are read as one."""
    name = LENGTHS.encode()
    value = b"\x0a" + bytes([len(name)]) + name  # ValueInfoProto.name
    graph = b"\x62" + bytes([len(value)]) + value  # GraphProto.output
    return model + b"\x3a" + bytes([len(graph)]) + graph  # ModelProto.graph


class Narrator:
    def __init__(self, voice: str = NORMAL, folder: Path | None = None):
        import onnxruntime

        folder = folder or voice_dir()
        options = onnxruntime.SessionOptions()
        options.log_severity_level = 3
        self._model = onnxruntime.InferenceSession(_with_lengths((folder / MODEL).read_bytes()), options, providers=["CPUExecutionProvider"])
        with np.load(folder / VOICES, allow_pickle=False) as voices:
            if voice not in voices.files:
                raise VoiceError("This voice is not in the file of the voices.")
            self._style = voices[voice].astype(np.float32)
        self._sounds = Sounds(folder, british=voice.startswith("b"))

    def say(self, sentence: str, speed: float = 1.0) -> tuple[np.ndarray, list[Spoken]]:
        """One sentence as sound, and its words in it."""
        words = [w for part in MARKS.split(sentence)[::2] for w in part.split()]
        letters, owners = sounded(sentence, self._sounds)
        parts, times, at = [], [[None, None] for _ in words], 0.0
        for piece, mine in _pieces(letters, owners):
            sound, steps = self._speak(piece, speed)
            ends = np.maximum(0, np.cumsum(steps) - EARLY) * FRAME / RATE  # the first and the last are the silence around it
            for n, owner in enumerate(mine):
                if owner >= 0:
                    start, end = at + float(ends[n]), at + float(ends[n + 1])
                    times[owner] = [start if times[owner][0] is None else times[owner][0], end]
            parts.append(sound)
            at += len(sound) / RATE
        sound = np.concatenate(parts) if parts else np.zeros(1, np.float32)
        return sound, _spoken(words, times, len(sound) / RATE)

    def _speak(self, letters: str, speed: float) -> tuple[np.ndarray, np.ndarray]:
        tokens = [LETTERS[c] for c in letters]
        found = self._model.run(["audio", LENGTHS], {"tokens": np.array([[0, *tokens, 0]], np.int64), "style": self._style[min(len(tokens), len(self._style) - 1)], "speed": np.array([speed], np.float32)})
        return np.asarray(found[0], np.float32).reshape(-1), np.asarray(found[1], np.float64).reshape(-1)


def _pieces(letters: str, owners: list[int]):
    """A very long sentence in pieces, cut at a comma or between two words."""
    while len(letters) > MOST:
        at = max((letters.rfind(mark, MOST // 2, MOST) for mark in ",;:—"), default=-1)
        at = at + 1 if at > 0 else letters.rfind(" ", 1, MOST)
        at = at if at > 0 else MOST
        yield letters[:at], owners[:at]
        letters, owners = letters[at:], owners[at:]
    if letters.strip():
        yield letters, owners


def _spoken(words: list[str], times: list[list], length: float) -> list[Spoken]:
    """Words that got no sound of their own share the time around them."""
    found, last = [], 0.0
    for n, word in enumerate(words):
        start, end = times[n]
        if start is None:
            start = last
            end = next((t[0] for t in times[n + 1 :] if t[0] is not None), length)
            end = min(end, start + 0.3)
        start = max(start, last)
        end = max(end, start + 0.02)
        found.append(Spoken(word, start, end))
        last = end
    return found


def narrate(text: str, say: Callable[[str], tuple[np.ndarray, list[Spoken]]], done: Callable[[float], None] = lambda part: None, rate: int = RATE) -> tuple[np.ndarray, list[Spoken]]:
    """The whole text. Marks go back to their words, so subtitles have their commas."""
    blocks = paragraphs(text)
    every = sum(len(s) for b in blocks for s in b) or 1
    parts, words, at, read = [np.zeros(int(0.25 * rate), np.float32)], [], 0.25, 0
    for block in blocks:
        for n, sentence in enumerate(block):
            sound, spoken = say(sentence)
            sound, cut = _trimmed(sound, rate)
            shown = sentence.split()
            shown = shown if len(shown) == len(spoken) else [w.text for w in spoken]
            words += [Spoken(t, at + max(0.0, w.start - cut), at + min(len(sound) / rate, max(0.02, w.end - cut))) for t, w in zip(shown, spoken)]
            pause = LONG_PAUSE if n == len(block) - 1 else PAUSE
            parts += [sound, np.zeros(int(pause * rate), np.float32)]
            at += (len(sound) + int(pause * rate)) / rate
            read += len(sentence)
            done(read / every)
    return _even(np.concatenate(parts), rate), words


def _trimmed(sound: np.ndarray, rate: int) -> tuple[np.ndarray, float]:
    loud = np.flatnonzero(np.abs(sound) > 0.012)
    if not len(loud):
        return sound, 0.0
    first, last = max(0, loud[0] - int(0.03 * rate)), min(len(sound), loud[-1] + int(0.08 * rate))
    return sound[first:last], first / rate


def _even(sound: np.ndarray, rate: int) -> np.ndarray:
    """As loud as speech should be, without ever being too loud."""
    blocks = sound[: len(sound) // 1200 * 1200].reshape(-1, 1200)
    power = np.sqrt((blocks**2).mean(1)) if len(blocks) else np.zeros(1)
    said = power[power > 0.01]
    return np.clip(sound * (0.11 / said.mean() if len(said) else 1.0), -0.95, 0.95)


def write_wav(file: Path, sound: np.ndarray, rate: int) -> None:
    draft = file.with_name(f"{file.stem}.{os.getpid()}.part")  # two programs can write the same file at once
    with wave.open(str(draft), "wb") as out:
        out.setnchannels(1 if sound.ndim == 1 else sound.shape[1])
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes((np.clip(sound, -1, 1) * 32767).astype("<i2").tobytes())
    draft.replace(file)
