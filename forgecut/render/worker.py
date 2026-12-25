"""The export as its own program: python -m forgecut.render.worker <job file>

Like the analysis, a separate program can be stopped at any moment and keeps the window
quick. It prints one line of JSON for each step.
"""

import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import numpy as np
from pydantic import BaseModel

from ..analysis.result import file_key, load
from ..core.ffmpeg import FFmpegError, tool_command
from ..plan.effects import cleanup_of
from ..plan.schema import EditPlan, Format
from ..plan.timing import Arrangement, frames_of
from ..project.model import MediaItem
from .clean import clean, open_clean
from .encoder import PROCESSOR, Encoder, encode_args, pick_encoder
from .geometry import place
from .picture import Part, canvas, group_args, groups, parts_of
from .sound import RATE, Extra, Level, Mixer, open_sound, speech_of, to_bytes, unpack, used_media

log = logging.getLogger(__name__)
_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
CAPTIONS = "captions.ass"


class ExportJob(BaseModel):
    """`folder` holds this file and everything temporary."""

    folder: Path
    out: Path
    plan: EditPlan
    media: list[MediaItem]
    shape: Format
    ass: str | None = None  # burned into the picture
    srt: str | None = None  # a file beside the video
    card: bool = True


class ExportError(Exception):
    """The message is written for the user."""


class Say:
    def __init__(self, out):
        self._out, self._last = out, 0.0

    def __call__(self, stage: str, done: float, **more) -> None:
        now = time.monotonic()
        if more or done in (0, 1) or now - self._last >= 0.15:
            self._last = now
            print(json.dumps({"stage": stage, "done": round(done, 4), **more}), file=self._out, flush=True)


def export(job: ExportJob, say) -> None:
    order, media = Arrangement(job.plan), {m.id: m for m in job.media}
    total = frames_of(order, job.shape.fps)[-1]
    if not total:
        raise ExportError("There is nothing to export. Add a clip first.")
    for media_id in used_media(job.plan):
        if not media[media_id].path.is_file():
            raise ExportError(f"{media[media_id].path.name} was not found. Locate it in the media library first.")
    sound = _make_sound(job, order, media, say)
    if job.ass:
        (job.folder / CAPTIONS).write_text(job.ass, encoding="utf-8")
    draft = job.out.with_name(job.out.name + ".part")
    parts = parts_of(order, media, job.shape)
    say("video", 0)
    encoder = pick_encoder(job.shape, job.card)
    try:
        try:
            _make_video(job, parts, total, encoder, sound, draft, say)
        except EncoderFailed as e:
            if encoder is PROCESSOR:
                raise
            log.warning("%s stopped, going on with the processor: %s", encoder.id, e)
            _make_video(job, parts, total, PROCESSOR, sound, draft, say)
        os.replace(draft, job.out)
    finally:
        draft.unlink(missing_ok=True)
    if job.srt:
        job.out.with_suffix(".srt").write_text(job.srt, encoding="utf-8-sig")  # with this mark, Windows programs read ñ correctly


def _make_sound(job: ExportJob, order: Arrangement, media: dict[str, MediaItem], say) -> Path | None:
    used = [media[m] for m in used_media(job.plan) if media[m].has_audio]
    if not used:
        return None
    say("sound", 0)
    cleanup = cleanup_of(job.plan)
    cleaned = {c.edit.media_id for c in order.clips} if cleanup and (cleanup.settings.noise or cleanup.settings.even) else set()
    length = sum(m.duration for m in used)
    before, sounds, extra = 0.0, {}, {}
    for item in used:
        sounds[item.id] = open_sound(unpack(item, lambda done, b=before, d=item.duration: say("sound", (b + done * d) / length * 0.9)))
        before += item.duration
        found = load(file_key(item.path))
        extra[item.id] = Extra(speech=speech_of(found))
        if item.id in cleaned and clean(item, lambda _: say("sound", 0.9)):
            extra[item.id] = Extra(*open_clean(item), speech_of(found))
    level = Level()
    mixer, file = Mixer(order, sounds, extra=extra, level=level), job.folder / "sound.pcm"
    say("sound", 0.95)
    level.db = mixer.wanted_level()
    with file.open("wb") as out:
        for at in range(0, mixer.length, RATE * 10):
            out.write(to_bytes(mixer.read(at, min(RATE * 10, mixer.length - at))))
    return file


class EncoderFailed(FFmpegError):
    pass


def _make_video(job: ExportJob, parts: list[Part], total: int, encoder: Encoder, sound: Path | None, draft: Path, say) -> None:
    say("video", 0, encoder=encoder.name)
    log.info("Exporting %s frames with %s", total, encoder.id)
    size = job.shape.width * job.shape.height * 3 // 2
    waiting = groups(parts)
    readers: list[_Reader] = []
    with tempfile.TemporaryFile(dir=job.folder) as errors:
        writer = subprocess.Popen(
            tool_command("ffmpeg", encode_args(encoder, job.shape, sound, CAPTIONS if job.ass else None, draft)),
            cwd=job.folder, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=errors, creationflags=_NO_WINDOW, bufsize=0,
        )  # fmt: skip
        try:
            written = 0
            while waiting or readers:
                while waiting and len(readers) < 2:  # the next group gets ready while this one is written
                    readers.append(_Reader(waiting.pop(0), job.shape, job.folder))
                reader = readers.pop(0)
                for piece in reader.finished():
                    try:
                        writer.stdin.write(piece)
                    except OSError:
                        raise EncoderFailed(_said(errors)) from None
                    written += len(piece)
                    say("video", min(0.995, written / size / total))
            writer.stdin.close()
            if writer.wait() != 0:
                raise EncoderFailed(_said(errors))
        finally:
            for reader in readers:
                reader.close()
            writer.kill()
            writer.wait()


def _said(errors) -> str:
    errors.seek(0)
    return errors.read().decode("utf-8", "replace").strip()[-600:]


class _Reader:
    """One group of clips. Always gives the number of frames it should, also from a damaged file."""

    def __init__(self, parts: list[Part], shape: Format, folder: Path):
        self._parts, self._shape = parts, shape
        self._frames = sum(part.frames for part in parts)
        args = group_args(parts, shape)
        self._errors = tempfile.TemporaryFile(dir=folder)
        self._process = subprocess.Popen(
            tool_command("ffmpeg", args), stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=self._errors, creationflags=_NO_WINDOW, bufsize=0
        )

    def finished(self):
        """The finished frames, without the subtitles."""
        width, height = canvas(self._parts)
        pictures = self.pictures(width * height * 3 // 2)
        if all(part.plain for part in self._parts):
            yield from pictures
            return
        for part in self._parts:
            wide, high = part.size
            for number in range(part.frames):
                picture = np.frombuffer(next(pictures), np.uint8).reshape(-1, width)
                to = np.eye(3) if part.plain else part.shot.matrix(part.moment(number), wide, high)
                yield place(picture, wide, high, to, self._shape).data

    def pictures(self, size: int):
        last = None
        try:
            for number in range(self._frames):
                picture = self._read(size) if self._process else None
                if picture is None and self._process:
                    self._process.wait()
                    log.warning("Only %s of %s pictures came: %s", number, self._frames, _said(self._errors))
                    if last is None:
                        raise FFmpegError(_said(self._errors) or "no picture")
                    self.close()
                last = picture or last  # the last picture stays for what is missing
                yield last
        finally:
            self.close()

    def _read(self, size: int) -> bytearray | None:
        picture, got = bytearray(size), 0
        with memoryview(picture) as view:
            while got < size:
                count = self._process.stdout.readinto(view[got:])
                if not count:
                    return None
                got += count
        return picture

    def close(self) -> None:
        if self._process:
            self._process.kill()
            self._process.wait()
            self._process.stdout.close()
            self._errors.close()
            self._process = None


def main() -> int:
    out = os.fdopen(os.dup(1), "w", encoding="utf-8")
    os.dup2(2, 1)
    logging.basicConfig(level=logging.INFO, stream=sys.stderr, format="%(levelname)s %(name)s: %(message)s")
    say = Say(out)
    try:
        job = ExportJob.model_validate_json(Path(sys.argv[1]).read_bytes())
        export(job, say)
        say("done", 1)
        return 0
    except ExportError as e:
        say("error", 0, error=str(e))
    except FFmpegError as e:
        log.error("FFmpeg: %s", e)
        say("error", 0, error="The video could not be made. One of the files may be damaged. The log has details.")
    except OSError as e:
        log.exception("Export stopped")
        full = shutil.disk_usage(Path(sys.argv[1]).parent).free < 200 * 1024**2
        say("error", 0, error="The drive is full." if full else f"Could not write to the folder. Check that it still exists and is not read-only. ({e.strerror})")
    return 2


if __name__ == "__main__":
    sys.exit(main())
