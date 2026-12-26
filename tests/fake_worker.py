"""Stands in for the analysis program in tests: fake_worker.py <mode> <note file> <job>"""

import json
import sys
import time
from pathlib import Path

from forgecut.analysis import result
from forgecut.analysis.result import Analysis, Line, Lyrics, Sound, Span, Transcript, Word
from forgecut.analysis.worker import Job

mode, note, job = sys.argv[1], Path(sys.argv[2]), Job.model_validate_json(sys.argv[3])


def say(**what):
    print(json.dumps(what), flush=True)


with note.open("a", encoding="utf-8") as file:
    file.write(f"{job.item.path.name}|{job.model}|{job.language}|{job.card}\n")
key = result.file_key(job.item.path)
if job.music:  # a beat every half second
    say(steps=["sound", "beats"])
    say(stage="beats", done=0.5)
    result.save(key, Analysis(sound=Sound(silences=(Span(start=0, end=0.3),), loudness=-14, peak=-1), beats=tuple(n / 2 for n in range(1, 40))))
    sys.exit(0)
if job.song:  # its beat, and words: the ones it hears, or the ones the user gave
    say(steps=["sound", "singing"])
    say(stage="singing", done=0.5)
    if mode == "slow":
        time.sleep(30)
    if mode == "error":
        say(error="The speech model could not be downloaded.")
        sys.exit(2)

    def sung(text):
        rows, at = [], 0.0
        for row in text.splitlines():
            rows.append(Line(words=tuple(Word(text=f" {w}", start=round(at + 0.2 * n, 3), end=round(at + 0.2 * n + 0.15, 3), sure=0.9) for n, w in enumerate(row.split()))))
            at += 0.2 * len(row.split()) + 0.1
        return tuple(rows)

    old = result.load(key)
    heard = Transcript(language="en", asked=job.language, model=job.model, lines=sung("" if mode == "silent" else "never let go\nstay with me"))
    given = Lyrics(text=job.lyrics, model=job.model, lines=sung(job.lyrics)) if job.lyrics else None
    result.save(key, old.model_copy(update={"sung": heard, "lyrics": given, "beats": tuple(n / 2 for n in range(1, 40)), "energy": (0.5,) * 40}))
    sys.exit(0)
found = Analysis(sound=Sound(silences=(Span(start=0.5, end=1.1),), loudness=-20, peak=-3), cuts=(1.0,), faces=())
say(steps=["sound", "scenes", "speech"])
say(stage="scenes", done=0.5)
print("a library says something that is not JSON", flush=True)
result.save(key, found)
if mode == "slow":
    time.sleep(30)
if mode == "error":
    say(error="The speech model could not be downloaded.")
    sys.exit(2)
if mode == "crash" and job.card or mode == "always crash":
    sys.exit(3221225477 - 2**32)
words = [Word(text=" Hello", start=0.1, end=0.4, sure=0.9), Word(text=" there.", start=0.4, end=0.5, sure=0.8)]
later = [Word(text=" Bye", start=1.2, end=1.5, sure=0.9)]
if mode == "things":  # something that can be seen
    words, later = [Word(text=" Coffee", start=0.1, end=0.4, sure=0.9), Word(text=" today.", start=0.4, end=0.5, sure=0.8)], [Word(text=" Coffee", start=1.2, end=1.5, sure=0.9)]
text = Transcript(language="en", asked=job.language, model=job.model, lines=(Line(words=tuple(words)), Line(words=tuple(later))))
result.save(key, found.model_copy(update={"transcript": text}))
