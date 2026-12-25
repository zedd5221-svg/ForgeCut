"""Small pictures for the media library, kept in a cache folder."""

import hashlib
import logging
from pathlib import Path

from ..core.ffmpeg import FFmpegError, run_tool
from ..core.paths import thumbs_dir
from ..project.model import MediaItem

log = logging.getLogger(__name__)


def make_thumb(item: MediaItem) -> Path | None:
    """The picture's path, or None if one can't be made. Slow the first time only."""
    key = hashlib.sha1(f"{item.path}|{item.size}|{item.modified}".encode()).hexdigest()
    out = thumbs_dir() / f"{key}.png"
    if out.is_file():
        return out
    draft = out.with_name(f"{key}.{item.id}.part.png")
    try:
        run_tool("ffmpeg", thumb_args(item, draft), timeout=120)
        draft.replace(out)
        return out
    except (FFmpegError, OSError) as e:
        log.warning("No thumbnail for %s: %s", item.path, e)
        draft.unlink(missing_ok=True)
        return None


def thumb_args(item: MediaItem, out: Path) -> list[str | Path]:
    save = ["-frames:v", "1", "-update", "1", "-y", out]
    if item.kind == "audio":
        wave = "[0:a:0]aformat=channel_layouts=mono,showwavespic=s=320x180:colors=#8FB8A8[wave]"
        return ["-v", "error", "-i", item.path, "-filter_complex", wave, "-map", "[wave]", *save]
    # A little way in, because many videos start on a black frame.
    at = min(item.duration * 0.1, 5)
    fit = "scale=iw*sar:ih,setsar=1,scale=320:320:force_original_aspect_ratio=decrease"
    return ["-v", "error", "-ss", f"{at:.3f}", "-i", item.path, "-map", "0:V:0", "-vf", fit, *save]
