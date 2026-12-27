"""Everything that the export program needs for one video. The text layout is that of the preview, so the subtitles come out the same."""

import math
import re
from dataclasses import replace
from pathlib import Path

from ..captions.ass import write_ass
from ..captions.layout import lay_out_shown
from ..captions.look import written
from ..captions.shown import Shown, on_picture, shown_captions, srt
from ..plan.schema import EditPlan, Format
from ..plan.timing import Arrangement, frames_of
from ..project.model import MediaItem
from .exporter import new_folder
from .worker import ExportJob


def make_job(plan: EditPlan, media: dict[str, MediaItem], shape: Format, out: Path, subtitles: str, card: bool, quality: str = "normal", part: tuple[float, float] | None = None) -> ExportJob:
    """`part` is from which second to which of the finished video. None is all of it."""
    order = Arrangement(plan)
    first, last = frames_between(order, shape.fps, part)
    begin, end = first / shape.fps, last / shape.fps if part else math.inf
    lines, burned = (_between(found, begin, end) if part else found for found in (shown_captions(order), on_picture(order)))
    ass = write_ass(burned, shape.width, shape.height, shape.fps) if burned and subtitles in ("burned", "both") else None
    text = None
    if lines and subtitles in ("srt", "both"):
        text = srt(lines, [[" ".join(written(line.words[n].text, line.settings) for n in row.words) for row in lay_out_shown(line, shape.width, shape.height).lines] for line in lines])
    used = plan.media_ids()
    return ExportJob(folder=new_folder(), out=out, plan=plan, media=[m for m in media.values() if m.id in used], shape=shape, ass=ass, srt=text, card=card,
                     quality=quality, first=first, last=last if part else None)  # fmt: skip


def frames_between(order: Arrangement, fps: float, part: tuple[float, float] | None) -> tuple[int, int]:
    """At least one picture, as long as the video has any."""
    total = frames_of(order, fps)[-1]
    if part is None or not total:
        return 0, total
    first = min(total - 1, max(0, round(part[0] * fps)))
    return first, min(total, max(first + 1, round(part[1] * fps)))


def _between(lines: list[Shown], begin: float, end: float) -> list[Shown]:
    """With the times of the part. A line that began before it still has all of its words."""
    done = []
    for line in lines:
        if line.end > begin + 1e-6 and line.start < end - 1e-6:
            words = tuple(replace(w, start=w.start - begin, end=w.end - begin) for w in line.words)
            done.append(replace(line, start=max(0.0, line.start - begin), end=min(end, line.end) - begin, words=words))
    return done


def free_name(folder: Path, name: str, endings: tuple[str, ...] = (".mp4",)) -> str:
    """Never proposes the name of a file that is there already."""
    names, number = name, 2
    while any((folder / f"{names}{ending}").exists() for ending in endings):
        names, number = f"{name} {number}", number + 1
    return names


def safe_name(text: str) -> str:
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", text).strip(" .")[:150]
