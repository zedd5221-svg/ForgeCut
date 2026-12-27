"""Small pictures for the resources, kept in a cache folder."""

import hashlib
import logging
from pathlib import Path

import cv2
import numpy as np
from PySide6.QtCore import Qt

from ..core.ffmpeg import FFmpegError, run_tool
from ..core.paths import thumbs_dir
from ..project.model import MediaItem
from .probe import picture_reader

log = logging.getLogger(__name__)


def thumb_file(item: MediaItem) -> Path:
    """Where its small picture is, once it is made."""
    return thumbs_dir() / f"{hashlib.sha1(f'{item.path}|{item.size}|{item.modified}'.encode()).hexdigest()}.png"


def make_thumb(item: MediaItem) -> Path | None:
    """The picture's path, or None if one can't be made. Slow the first time only."""
    out = thumb_file(item)
    if out.is_file():
        return out
    draft = out.with_name(f"{out.stem}.{item.id}.part.png")
    try:
        if item.kind == "image":
            _shrink(item, draft)
        elif item.kind == "model":
            _paint_model(item, draft)
        else:
            run_tool("ffmpeg", thumb_args(item, draft), timeout=120)
        draft.replace(out)
        return out
    except (FFmpegError, OSError) as e:
        log.warning("No thumbnail for %s: %s", item.path, e)
        draft.unlink(missing_ok=True)
        return None


def model_picture(item: MediaItem, wide: int, high: int) -> np.ndarray | None:
    """How a 3D model looks: blue, green, red."""
    from ..fx import defaults
    from ..fx.space import STILL, with_model
    from ..plan.schema import EffectSettings
    from ..space.models import load

    mesh = load(item)
    if mesh is None:
        return None
    ground = np.repeat(np.linspace(64, 34, high, dtype=np.float32)[:, None], wide, axis=1)
    ground = cv2.merge([np.clip(ground * by, 0, 255).astype(np.uint8) for by in (1.06, 0.98, 0.96)])
    return with_model(ground, mesh, EffectSettings(**defaults("model_3d") | {"size": 0.62, "y": 0.5}), STILL)


def _paint_model(item: MediaItem, out: Path) -> None:
    picture = model_picture(item, 320, 240)
    if picture is None:
        raise OSError("It can't be read.")
    cv2.imencode(".png", picture)[1].tofile(out)


def _shrink(item: MediaItem, out: Path) -> None:
    reader = picture_reader(item.path)
    size = reader.size()
    if size.width() > 320 or size.height() > 320:
        reader.setScaledSize(size.scaled(320, 320, Qt.AspectRatioMode.KeepAspectRatio))
    picture = reader.read()
    if picture.isNull() or not picture.save(str(out)):
        raise OSError(reader.errorString())


def thumb_args(item: MediaItem, out: Path) -> list[str | Path]:
    save = ["-frames:v", "1", "-update", "1", "-y", out]
    if item.kind == "audio":
        wave = "[0:a:0]aformat=channel_layouts=mono,showwavespic=s=320x180:colors=#8FB8A8[wave]"
        return ["-v", "error", "-i", item.path, "-filter_complex", wave, "-map", "[wave]", *save]
    # A little way in, because many videos start on a black frame.
    at = min(item.duration * 0.1, 5)
    fit = "scale=iw*sar:ih,setsar=1,scale=320:320:force_original_aspect_ratio=decrease"
    return ["-v", "error", "-ss", f"{at:.3f}", "-i", item.path, "-map", "0:V:0", "-vf", fit, *save]
