"""A few small pictures of the edit, for models that can look at them."""

import logging
from collections.abc import Callable

from ..core.ffmpeg import FFmpegError, run_tool
from ..plan.schema import EditPlan
from ..plan.timing import Arrangement
from ..project.model import MediaItem

MOST = 12
WIDTH = 512
log = logging.getLogger(__name__)


def moments(plan: EditPlan, most: int = MOST) -> list[float]:
    """Spread over the finished video: one for every 5 seconds."""
    length = Arrangement(plan).length
    count = min(most, max(1, round(length / 5))) if length else 0
    return [round((n + 0.5) * length / count, 2) for n in range(count)]


def take(plan: EditPlan, media: dict[str, MediaItem], times: list[float], stopped: Callable[[], bool] = lambda: False) -> list[tuple[float, bytes]]:
    order, done = Arrangement(plan), []
    for at in times:
        clip = order.clip_at(at)
        item = media.get(clip.edit.media_id) if clip else None
        if stopped() or not item or item.kind != "video":
            continue
        try:
            moment = min(clip.to_source(at), max(0.0, item.duration - 0.1))
            size = f"scale={WIDTH}:{WIDTH}:force_original_aspect_ratio=decrease:force_divisible_by=2"
            jpeg = run_tool("ffmpeg", ["-v", "error", "-ss", f"{moment:.3f}", "-i", item.path, "-frames:v", "1", "-vf", size, "-q:v", "6", "-f", "mjpeg", "-"])
        except FFmpegError as e:
            log.warning("No picture for the AI at %.1f: %s", at, e)
            continue
        if jpeg:
            done.append((at, jpeg))
    return done
