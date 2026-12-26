"""The narrator as its own program: python -m forgecut.documentary.speak <job file>

It gives its memory back when it is done, and a damaged voice file can't take the window down with it.
It prints one line of JSON for each step. The words are kept as the analysis of the sound it makes.
"""

import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import wave
from pathlib import Path

import numpy as np
from pydantic import BaseModel

from ..analysis import result
from ..analysis.result import READ, Analysis, Line, Transcript, Word
from ..core.paths import narration_dir, temp_dir
from .voice import NORMAL, RATE, Narrator, Spoken, VoiceError, as_read, narrate, paragraphs, ready, write_wav

log = logging.getLogger(__name__)
WINDOWS = "windows:"  # how the name of a voice of Windows starts
SILENT = "silent"  # only words on the screen
LONGEST = 20_000  # letters; about 20 minutes


class SpeakJob(BaseModel):
    text: str
    voice: str = NORMAL
    speed: float = 1.0

    @property
    def out(self) -> Path:
        """The same text and voice is not read twice."""
        key = hashlib.sha256(json.dumps([3, self.text, self.voice, round(self.speed, 2)]).encode()).hexdigest()[:16]
        name = " ".join(re.sub(r"[^\w ]", "", " ".join(self.text.split()[:5])).split())[:40]
        return narration_dir() / f"{name or 'Narration'} {key[:8]}.wav"


def speak(job: SpeakJob, done) -> Path:
    if job.out.is_file() and (known := result.load(result.file_key(job.out)).transcript) and known.model == READ:
        return job.out
    rate = RATE
    if job.voice == SILENT:
        sound, words = narrate(job.text, lambda s: _silence(s, job.speed), done)
    elif job.voice.startswith(WINDOWS) or not ready():
        sound, words, rate = _windows(job, done)
    else:
        narrator = Narrator(job.voice)
        sound, words = narrate(job.text, lambda s: narrator.say(s, job.speed), done)
    if not words:
        raise VoiceError("There is nothing to read in this text.")
    write_wav(job.out, sound, rate)
    keep(job.out, words, job.text)
    return job.out


def keep(file: Path, words: list[Spoken], text: str) -> None:
    """What is said in this file, as if it had been listened to."""
    lines, at = [], 0
    for block in paragraphs(text):
        for sentence in block:
            mine = words[at : at + len(sentence.split())]
            at += len(mine)
            if mine:
                lines.append(Line(words=tuple(Word(text=f" {w.text}", start=round(w.start, 3), end=round(w.end, 3), sure=1) for w in mine)))
    key = result.file_key(file)
    result.save(key, result.load(key).model_copy(update={"transcript": Transcript(language="en", asked="auto", model=READ, lines=tuple(lines))}))


def _silence(sentence: str, speed: float) -> tuple[np.ndarray, list[Spoken]]:
    """Nobody speaks: the time that people need to read it."""
    words, at = [], 0.0
    for word, read in zip(sentence.split(), as_read(sentence.split())):
        long = (0.16 + 0.055 * len(read or word)) / max(0.3, speed)
        words.append(Spoken(word, at, at + long * 0.92))
        at += long
    return np.zeros(int(at * RATE), np.float32), words


# Windows' own speech, which also tells when each word is said. The text comes in a file, never as a part of the command.
_SPEECH = """
param([string]$In, [string]$Out, [string]$Voice, [int]$Rate)
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$speaker = New-Object System.Speech.Synthesis.SpeechSynthesizer
if ($In -eq '') { $speaker.GetInstalledVoices() | Where-Object Enabled | ForEach-Object { $_.VoiceInfo.Name }; exit }
if ($Voice -ne '') { $speaker.SelectVoice($Voice) }
$speaker.Rate = $Rate
Register-ObjectEvent $speaker SpeakProgress -SourceIdentifier word | Out-Null
$number = 0
foreach ($line in [IO.File]::ReadAllLines($In)) {
  $speaker.SetOutputToWaveFile((Join-Path $Out "$number.wav"))
  $speaker.Speak($line)
  $speaker.SetOutputToNull()
  Start-Sleep -Milliseconds 20
  $found = Get-Event -SourceIdentifier word -ErrorAction SilentlyContinue | ForEach-Object { '' + $_.SourceEventArgs.CharacterPosition + ' ' + [int]$_.SourceEventArgs.AudioPosition.TotalMilliseconds; Remove-Event -EventIdentifier $_.EventIdentifier }
  [IO.File]::WriteAllLines((Join-Path $Out "$number.txt"), [string[]]@($found))
  Write-Output "done $number"
  $number++
}
"""


def _ask_windows(folder: Path, *args: str) -> list[str]:
    script = folder / "speech.ps1"
    script.write_text(_SPEECH, encoding="utf-8-sig")
    command = ["powershell", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", str(script), *args]
    try:
        run = subprocess.run(command, capture_output=True, text=True, timeout=900, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0), stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired) as e:
        raise VoiceError("The voice of Windows didn't answer. Choose another voice, or no voice.") from e
    if run.returncode:
        log.error("Windows speech: %s", run.stderr[-600:])
        raise VoiceError("The voice of Windows didn't answer. Choose another voice, or no voice.")
    return run.stdout.splitlines()


def _windows(job: SpeakJob, done) -> tuple[np.ndarray, list[Spoken], int]:
    every = [s for block in paragraphs(job.text) for s in block]
    if not every:
        raise VoiceError("There is nothing to read in this text.")
    with tempfile.TemporaryDirectory(dir=temp_dir()) as name:
        folder = Path(name)
        lines = folder / "text.txt"
        lines.write_text("\n".join(every), encoding="utf-8-sig")
        speed = max(-6, min(6, round((job.speed - 1) * 10)))
        _ask_windows(folder, "-In", str(lines), "-Out", str(folder), "-Voice", job.voice.removeprefix(WINDOWS) if job.voice.startswith(WINDOWS) else "", "-Rate", str(speed))
        read = [_heard(folder, n, sentence) for n, sentence in enumerate(every)]
    rate, turn = read[0][2], iter(read)
    sound, words = narrate(job.text, lambda s: next(turn)[:2], done, rate)
    return sound, words, rate


def _heard(folder: Path, number: int, sentence: str) -> tuple[np.ndarray, list[Spoken], int]:
    with wave.open(str(folder / f"{number}.wav")) as file:
        rate = file.getframerate()
        sound = np.frombuffer(file.readframes(file.getnframes()), "<i2").reshape(-1, file.getnchannels()).mean(1).astype(np.float32) / 32768
    marks = [tuple(map(int, line.split())) for line in (folder / f"{number}.txt").read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    loud = np.flatnonzero(np.abs(sound) > 0.012)
    first, last = (loud[0] / rate, loud[-1] / rate) if len(loud) else (0.0, len(sound) / rate)
    words, starts, at = sentence.split(), [], 0
    for word in words:
        here = sentence.index(word, at)
        at = here + len(word)
        starts.append(next((ms / 1000 for place, ms in marks if here <= place < at), None))
    return sound, [Spoken(w, a, b) for w, (a, b) in zip(words, _fitted(words, starts, first, last))], rate


def _fitted(words: list[str], starts: list[float | None], first: float, last: float) -> list[tuple[float, float]]:
    """Windows' clock runs at its own speed, and it tells nothing about some words. So its times only say how long
    the words are beside each other, and together they fill the time in which something is heard."""
    long = np.array([1.5 + len(r or w) + 2.5 * w.endswith((",", ";", ":")) for w, r in zip(words, as_read(words))], float)
    letters = np.concatenate([[0], np.cumsum(long)])
    known = [(n, t) for n, t in enumerate(starts) if t is not None]
    if len(known) > 1 and known[0][0] == 0:
        n, t = known[-1]
        pace = (t - known[0][1]) / letters[n]
        clock = np.interp(letters, [letters[k] for k, _ in known] + [letters[-1]], [t for _, t in known] + [t + pace * (letters[-1] - letters[n])])
    else:
        clock = letters
    times = first + (clock - clock[0]) / max(1e-6, clock[-1] - clock[0]) * (last - first)
    return [(float(a), float(b)) for a, b in zip(times, times[1:])]


def windows_voices() -> list[str]:
    """Slow: only outside of the window's own thread."""
    with tempfile.TemporaryDirectory(dir=temp_dir()) as name:
        try:
            return [line.strip() for line in _ask_windows(Path(name)) if line.strip()]
        except VoiceError:
            return []


def length_of(file: Path) -> float:
    with wave.open(str(file)) as sound:
        return sound.getnframes() / sound.getframerate()


def main() -> int:
    out = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s")

    def send(**what) -> None:
        print(json.dumps(what), file=out, flush=True)

    try:
        job = SpeakJob.model_validate_json(Path(sys.argv[1]).read_text(encoding="utf-8"))
        send(file=str(speak(job, lambda part: send(done=round(part, 3)))))
        return 0
    except VoiceError as e:
        send(error=str(e))
    except OSError:
        log.exception("The narrator stopped")
        send(error="The voice could not be read or saved. The drive may be full, or a file of the voice is damaged.")
    except Exception:  # noqa: BLE001 - the window must hear about it
        log.exception("The narrator stopped")
        send(error="The voice stopped. Choose another voice, or no voice. The log has details.")
    return 2


if __name__ == "__main__":
    sys.exit(main())
