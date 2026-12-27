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
import threading
import time
from collections import deque
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path
from typing import Literal

import numpy as np
from pydantic import BaseModel
from PySide6.QtGui import QGuiApplication

from ..analysis.result import file_key, load
from ..core.ffmpeg import FFmpegError, tool_command
from ..core.pc import NO_MEMORY, short_of_memory
from ..graphics.overlays import Overlays
from ..graphics.stage import Stage
from ..plan.effects import cleanup_of
from ..plan.schema import EditPlan, Format
from ..plan.timing import Arrangement, effects_of, frames_of, overlays_of
from ..project.model import MediaItem
from .clean import clean, open_clean
from .colors import Grader
from .copies import make_copy
from .encoder import PROCESSOR, Encoder, encode_args, pick_encoder
from .geometry import place
from .look import Flows, Look, in_one_row, yuv_planes
from .person import Scissors
from .picture import Part, beside, canvas, cut_down, group_args, groups, parts_of
from .warp import WarpReader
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
    quality: Literal["small", "normal", "high"] = "normal"
    first: int = 0  # only from this picture of the finished video
    last: int | None = None  # up to this one, without it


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
    first, last = job.first, total if job.last is None else min(total, job.last)
    if last <= first:
        raise ExportError("There is nothing to export. Add a clip first.")
    fused = {m for e in effects_of(order) for m in e.layer.settings.files()}
    for media_id in (*used_media(job.plan), *(o.layer.settings.media_id for o in overlays_of(order)), *fused):
        if media_id in media and not media[media_id].path.is_file():
            raise ExportError(f"{media[media_id].path.name} was not found. Locate it in the resources first.")
    sound = _make_sound(job, order, media, say)
    if job.ass:
        (job.folder / CAPTIONS).write_text(job.ass, encoding="utf-8")
    draft = job.out.with_name(job.out.name + ".part")
    parts = [part for whole in parts_of(order, media, job.shape) if (part := cut_down(whole, first, last))]
    look = Look(order, job.shape, media.get, lambda media_id: _scene_cuts(media[media_id]))
    say("video", 0)
    letters = QGuiApplication.instance() or QGuiApplication([]) if look.pages or look.overs or look.effects else None  # noqa: F841  Qt has no fonts without it
    encoder = pick_encoder(job.shape, job.card)
    try:
        try:
            _make_video(job, parts, look, encoder, sound, draft, say)
        except EncoderFailed as e:
            if encoder is PROCESSOR:
                raise
            log.warning("%s stopped, going on with the processor: %s", encoder.id, e)
            _make_video(job, parts, look, PROCESSOR, sound, draft, say)
        os.replace(draft, job.out)
    finally:
        draft.unlink(missing_ok=True)
    if job.srt:
        job.out.with_suffix(".srt").write_text(job.srt, encoding="utf-8-sig")  # with this mark, Windows programs read ñ correctly


def _scene_cuts(item: MediaItem) -> tuple[float, ...]:
    found = load(file_key(item.path))
    return tuple(found.cuts or ()) if found else ()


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
        end = mixer.length if job.last is None else min(mixer.length, round(job.last / job.shape.fps * RATE))
        for at in range(round(job.first / job.shape.fps * RATE), end, RATE * 10):
            out.write(to_bytes(mixer.read(at, min(RATE * 10, end - at))))
    return file


class EncoderFailed(FFmpegError):
    pass


def _make_video(job: ExportJob, parts: list[Part], look: Look, encoder: Encoder, sound: Path | None, draft: Path, say) -> None:
    say("video", 0, encoder=encoder.name)
    first, total = parts[0].at, sum(part.frames for part in parts)
    log.info("Exporting %s frames with %s", total, encoder.id)
    size = job.shape.width * job.shape.height * 3 // 2
    frames = _clip_frames(parts, job.shape, job.folder)
    if not look.quiet(first, first + total):
        frames = _finished(frames, look, {m.id: m for m in job.media}, job.shape, job.folder, first)
    with tempfile.TemporaryFile(dir=job.folder) as errors:
        writer = subprocess.Popen(
            tool_command("ffmpeg", encode_args(encoder, job.shape, sound, CAPTIONS if job.ass else None, draft, job.quality)),
            cwd=job.folder, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=errors, creationflags=_NO_WINDOW, bufsize=0,
        )  # fmt: skip
        try:
            written = 0
            for piece in frames:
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
            frames.close()
            writer.kill()
            writer.wait()


def _clip_frames(parts: list[Part], shape: Format, folder: Path):
    """The pictures of all clips, one after another."""
    waiting, readers = groups(parts), []
    try:
        while waiting or readers:
            while waiting and len(readers) < 2:  # the next group gets ready while this one is written
                readers.append(_reader(waiting.pop(0), shape, folder))
            yield from readers.pop(0).finished()
    finally:
        for reader in readers:
            reader.close()


THREADS = 4
IN_WORK = 8  # frames at the same time


def _finished(frames, look: Look, media: dict[str, MediaItem], shape: Format, folder: Path, first: int = 0):
    """With the colors, the transitions, the effects, the graphics, the overlays and the letterbox. Several frames at once, but they come out in their order."""
    size, own, sides = (shape.width, shape.height), threading.local(), _Sides(look, media, shape, folder, first)
    stage, scissors, clips = Stage(), (Scissors(), Scissors()), look.order.clips
    overlays = Overlays(media.get, _normal_colors(look, media))

    flows = Flows(look)

    def work(number: int, picture, second, persons, laid, motions, films) -> np.ndarray:
        if not hasattr(own, "grader"):
            own.grader = Grader()
        main, other = (yuv_planes(np.frombuffer(p, np.uint8), *size) if p is not None else None for p in (picture, second))
        return in_one_row(look.finish(number, main, other, own.grader, stage, persons, laid, motions, films)).data

    def people(number: int, picture, second) -> list[np.ndarray | None]:
        """One frame after another, because each looks at the one before."""
        if not look.needs_person(number):
            return [None, None]
        there = look.other(number)
        both = (picture, look.number(number)), (second, there.clip if there else 0)
        return [cut.cut(yuv_planes(np.frombuffer(p, np.uint8), *size), number, clips[clip].id) if p is not None else None for cut, (p, clip) in zip(scissors, both)]

    def moved(number: int, picture, second) -> list[np.ndarray | None]:
        there = look.other(number) if second is not None else None
        both = (look.number(number), picture), *([(there.clip, second)] if there else [])
        return flows.next(number, [(clip, yuv_planes(np.frombuffer(p, np.uint8), *size)) for clip, p in both])

    pool, busy = ThreadPoolExecutor(THREADS, "look"), deque()
    try:
        for number, picture in enumerate(frames, first):
            second = sides.at(number, picture)
            motions = moved(number, picture, second)
            if look.plain(number):
                busy.append(picture)
            else:
                laid = overlays.ready(look.overlays(number), *size, 3, shape) if look.overs else ()
                films = overlays.films(there, *size, shape.fps) if (there := look.films(number)) else None
                busy.append(pool.submit(work, number, picture, second, people(number, picture, second), laid, motions, films))
            if len(busy) >= IN_WORK:
                done = busy.popleft()
                yield done.result() if isinstance(done, Future) else done
        for done in busy:
            yield done.result() if isinstance(done, Future) else done
    finally:
        pool.shutdown(cancel_futures=True)
        sides.close()
        overlays.close()
        frames.close()


def _normal_colors(look: Look, media: dict[str, MediaItem]) -> dict[str, Path]:
    """HDR clips over the video are turned into normal colors first, like FFmpeg does it for the others."""
    done = {}
    ids = {o.layer.settings.media_id for o in look.overs} | {m for e in look.effects for m in e.layer.settings.files()}
    for item in (i for m in sorted(ids) if (i := media.get(m)) and i.kind == "video" and i.hdr):
        try:
            if copy := make_copy(item, min(look.shape.width, look.shape.height), lambda _: None, lambda: False):
                done[item.id] = copy
        except (FFmpegError, OSError) as e:
            log.warning("The colors of %s stay as they are: %s", item.path.name, e)
    return done


class _Sides:
    """The second pictures of the transitions, each from an FFmpeg of its own."""

    SOON = 90  # frames; the next ones get ready this early
    MOST = 3

    def __init__(self, look: Look, media: dict[str, MediaItem], shape: Format, folder: Path, begin: int = 0):
        self._shape, self._folder, self._look = shape, folder, look
        parts = (one for passing in look.passings for _, one in beside(look, passing, media, shape))
        self._waiting = deque((part.at, part) for one in parts if (part := cut_down(one, begin, look.firsts[-1])))
        self._open: list[tuple[int, int, _Reader, object]] = []  # first frame, end, reader, its pictures
        self._last = None  # the picture before the cut

    def at(self, number: int, main) -> object | None:
        while self._waiting and self._waiting[0][0] - number < self.SOON and len(self._open) < self.MOST:
            first, part = self._waiting.popleft()
            reader = _reader([part], self._shape, self._folder)
            self._open.append((first, first + part.frames, reader, reader.finished()))
        while self._open and self._open[0][1] <= number:
            self._open.pop(0)[2].close()
        now, picture = self._look.passing(number), None
        if now and self._open and self._open[0][0] <= number:
            try:
                picture = next(self._open[0][3], None)
            except FFmpegError as e:  # nothing can be read there, for example after the last picture of a file
                log.info("No second picture for a transition: %s", e)
        if now and now.needs_both and number >= now.cut and picture is None:
            picture = main if self._last is None else self._last
        if now is None or number < now.cut:
            self._last = main
        return picture

    def close(self) -> None:
        for _, _, reader, _ in self._open:
            reader.close()


def _reader(parts: list[Part], shape: Format, folder: Path):
    return (WarpReader if parts[0].warped else _Reader)(parts, shape, folder)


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
        say("error", 0, error=NO_MEMORY if short_of_memory(e) else "The video could not be made. One of the files may be damaged. The log has details.")
    except OSError as e:
        log.exception("Export stopped")
        full = shutil.disk_usage(Path(sys.argv[1]).parent).free < 200 * 1024**2
        say("error", 0, error="The drive is full." if full else NO_MEMORY if short_of_memory(e) else f"Could not write to the folder. Check that it still exists and is not read-only. ({e.strerror})")
    except Exception as e:  # what is wrong is in the log. The user only hears it when they can do something about it
        log.exception("Export stopped")
        say("error", 0, error=NO_MEMORY if short_of_memory(e) else "Something went wrong. The log has details (Help > Open log folder).")
    return 2


if __name__ == "__main__":
    sys.exit(main())
