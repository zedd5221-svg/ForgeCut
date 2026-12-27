"""The analysis as its own program: python -m forgecut.analysis.worker <job>

A separate program can be stopped at any moment, gives all its memory back, and can't
take the window down with it if a graphics driver crashes. It prints one line of JSON
for each step, and saves every part as soon as it is done.
"""

import json
import logging
import os
import sys
import time

from pydantic import BaseModel

from ..core.ffmpeg import FFmpegError
from ..core.pc import NO_MEMORY, short_of_memory
from ..project.model import MediaItem
from . import result
from .models import AnalysisError, download, find_model
from .result import READ, Analysis

log = logging.getLogger(__name__)


class Job(BaseModel):
    item: MediaItem
    model: str
    language: str
    card: bool  # whether the graphics card may be used
    music: bool = False  # only its loudness and its beat
    song: bool = False  # what is sung, its beat and its energy
    style: bool = False  # how a finished video looks: its cuts, zooms, texts and colors. Nobody listens to its words
    lyrics: str = ""  # for a song, when the user knows them


class Reporter:
    """Sends the progress, but not more often than anyone can see."""

    def __init__(self, out):
        self._out, self._stage, self._last = out, "", 0.0

    def stage(self, name: str):
        self._stage, self._last = name, 0.0
        return self.progress

    def progress(self, done: float) -> None:
        now = time.monotonic()
        if now - self._last >= 0.15:
            self._last = now
            self.send(stage=self._stage, done=round(done, 4))

    def send(self, **what) -> None:
        print(json.dumps(what), file=self._out, flush=True)


def needed(job: Job, found: Analysis) -> list[str]:
    """Only what isn't known yet. Another model or language means listening again."""
    item, parts = job.item, []
    if job.song:
        return _for_song(job, found)
    if job.style:
        return ["sound"] * (item.has_audio and found.sound is None) + ["scenes"] * (found.cuts is None or found.motion is None or found.black is None) + ["seen"] * (found.seen is None)
    text = found.transcript
    listen = item.has_audio and not job.music and (text is None or text.model != READ and (text.model, text.asked) != (job.model, job.language))
    if listen or (item.has_audio and found.sound is None):
        parts.append("sound")  # listening needs the samples too
    if item.kind == "video" and (found.cuts is None or found.motion is None or found.black is None):
        parts.append("scenes")
    if item.kind == "video" and found.faces is None:
        parts.append("faces")
    if listen:
        parts += ["speech"] if find_model(job.model).ready else ["model", "speech"]
    if item.has_audio and found.beats is None and (job.music or item.kind == "audio" or not (text and text.lines)):
        parts += ["beats"] if "sound" in parts else ["sound", "beats"]
    return parts


def _for_song(job: Job, found: Analysis) -> list[str]:
    parts, text = ["energy"] if found.energy is None else [], found.sung
    if found.beats is None:
        parts.append("beats")
    hear = text is None or (text.model, text.asked) != (job.model, job.language)
    place = bool(job.lyrics.strip()) and (hear or found.lyrics is None or (found.lyrics.text, found.lyrics.model) != (job.lyrics, job.model))
    if hear or place:
        parts += [] if find_model(job.model).ready else ["model"]
        parts += ["singing"] if hear else []
        parts += ["placing"] if place else []
    return ["sound", *parts] if parts else []


def analyze(job: Job, report: Reporter) -> None:
    key = result.file_key(job.item.path)
    found, samples = result.load(key), None

    def keep(**part) -> None:
        nonlocal found
        found = found.model_copy(update=part)
        result.save(key, found)

    parts = needed(job, found)
    model = None if job.music or job.style else find_model(job.model)
    report.send(steps=parts)
    for part in parts:
        progress = report.stage(part)
        progress(0)
        if part == "sound":
            from .sound import read_sound

            samples, sound = read_sound(job.item.path, job.item.duration, progress)
            keep(sound=sound)
        elif part == "scenes":
            from .scenes import find_scenes

            cuts, motion, black = find_scenes(job.item, progress)
            keep(cuts=cuts, motion=motion, black=black)
        elif part == "faces":
            from .faces import find_faces

            keep(faces=find_faces(job.item, progress))
        elif part == "seen":
            from .style import look_at

            keep(seen=look_at(job.item, found.cuts, progress))
        elif part == "model":
            download(model, progress)
        elif part == "speech":
            from .speech import write_down

            keep(transcript=write_down(samples, model, job.language, job.card, progress))
        elif part == "energy":
            from .singing import energy_of

            keep(energy=energy_of(samples))
        elif part == "singing":
            from .singing import hear_song

            keep(sung=hear_song(samples, job.item.path, model, job.language, job.card, progress), lyrics=None)
        elif part == "placing":
            from .singing import place_lyrics

            keep(lyrics=place_lyrics(samples, job.item.path, job.lyrics, found.sung, model, job.card, progress))
        elif part == "beats" and (job.song or job.item.kind == "audio" or not (found.transcript and found.transcript.lines)):
            from .beats import find_beats  # only for music and videos without speech: it is slow to load

            keep(beats=find_beats(samples))


def main() -> int:
    out = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)  # whatever the libraries print must not mix with our lines
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s")
    report = Reporter(out)
    try:
        analyze(Job.model_validate_json(sys.argv[1]), report)
        return 0
    except AnalysisError as e:
        report.send(error=str(e))
    except FFmpegError as e:
        log.error("FFmpeg: %s", e)
        report.send(error=NO_MEMORY if short_of_memory(e) else "This file could not be read to the end. It may be damaged.")
    except OSError as e:
        log.exception("Analysis stopped")
        report.send(error=NO_MEMORY if short_of_memory(e) else "The file could not be read, or the drive is full." if e.errno else "Something went wrong. The log has details.")
    except Exception as e:
        log.exception("Analysis stopped")
        report.send(error=NO_MEMORY if short_of_memory(e) else "Something went wrong. The log has details.")
    return 2


if __name__ == "__main__":
    sys.exit(main())
