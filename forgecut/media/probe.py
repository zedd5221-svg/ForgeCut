"""Reading the details of a media file: with ffprobe, and for pictures with Qt."""

import json
import logging
from fractions import Fraction
from pathlib import Path

from PySide6.QtGui import QImageIOHandler, QImageReader

from ..core.ffmpeg import FFmpegError, run_tool
from ..project.model import MediaItem

VIDEO_TYPES = (".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".wmv", ".flv", ".mpg", ".mpeg", ".ts", ".mts", ".m2ts", ".3gp")
AUDIO_TYPES = (".mp3", ".wav", ".m4a", ".aac", ".flac", ".ogg", ".opus", ".wma")
IMAGE_TYPES = (".png", ".jpg", ".jpeg", ".webp", ".bmp")
MODEL_TYPES = (".glb", ".gltf", ".obj", ".stl", ".ply")
MEDIA_TYPES = VIDEO_TYPES + AUDIO_TYPES + IMAGE_TYPES + MODEL_TYPES
_MATRICES = {"bt709": "bt709", "smpte170m": "bt601", "bt470bg": "bt601", "bt2020nc": "bt2020", "bt2020c": "bt2020"}

log = logging.getLogger(__name__)


class MediaError(Exception):
    """The message is written for the user."""


def probe(path: Path) -> MediaItem:
    path = Path(path).absolute()
    if path.suffix.lower() not in MEDIA_TYPES:
        raise MediaError(f"ForgeCut can't use {path.suffix or 'this kind of'} files. Add a video, a sound, a picture or a 3D model.")
    if not path.is_file():
        raise MediaError("The file is no longer there.")
    if path.suffix.lower() in IMAGE_TYPES:
        return _picture(path)
    if path.suffix.lower() in MODEL_TYPES:
        return _model(path)
    try:
        found = json.loads(run_tool("ffprobe", ["-v", "error", "-show_format", "-show_streams", "-of", "json", path]))
    except (FFmpegError, ValueError) as e:
        log.warning("ffprobe failed on %s: %s", path, e)
        raise MediaError("The file is damaged or is not really a video or audio file.") from e

    streams = found.get("streams", [])
    # Cover art in a music file is also a "video" stream, so skip those.
    video = _first(streams, "video", lambda s: not s.get("disposition", {}).get("attached_pic"))
    audio = _first(streams, "audio")
    if not video and not audio:
        raise MediaError("There is no video or sound in this file.")

    duration = _duration(found, video or audio) or _measure_duration(path)
    if duration <= 0:
        raise MediaError("The file is empty: it has no length.")

    stat = path.stat()
    details = dict(path=path, kind="video" if video else "audio", duration=duration, size=stat.st_size, modified=int(stat.st_mtime))
    if video:
        details |= _video_details(video)
    if audio:
        details |= dict(
            audio_codec=audio.get("codec_name", "unknown"),
            sample_rate=int(audio.get("sample_rate") or 0),
            channels=int(audio.get("channels") or 0),
        )
    return MediaItem(**details)


def _picture(path: Path) -> MediaItem:
    reader = picture_reader(path)
    size = reader.size()
    if not reader.canRead() or size.isEmpty():
        log.warning("Can't read %s: %s", path, reader.errorString())
        raise MediaError("The file is damaged or is not really a picture.")
    if reader.transformation() & QImageIOHandler.Transformation.TransformationRotate90:  # phones store pictures on their side
        size = size.transposed()
    stat = path.stat()
    return MediaItem(path=path, kind="image", duration=0, size=stat.st_size, modified=int(stat.st_mtime), width=size.width(), height=size.height(), video_codec=bytes(reader.format().data()).decode())


def _model(path: Path) -> MediaItem:
    from ..space import models

    stat = path.stat()
    try:
        mesh = models.read(path)
    except models.ModelError as e:
        log.warning("Can't read %s: %r", path, e.__cause__ or e)
        raise MediaError(str(e)) from e
    item = MediaItem(path=path, kind="model", duration=0, size=stat.st_size, modified=int(stat.st_mtime), video_codec=path.suffix[1:].lower())
    models.keep(item, mesh)
    return item


def picture_reader(path: Path) -> QImageReader:
    """It goes by what is in the file, because many pictures from the web have the wrong ending."""
    reader = QImageReader(str(path))
    reader.setDecideFormatFromContent(True)
    reader.setAutoTransform(True)
    return reader


def _first(streams: list[dict], kind: str, keep=lambda s: True) -> dict | None:
    return next((s for s in streams if s.get("codec_type") == kind and keep(s)), None)


def _video_details(stream: dict) -> dict:
    width, height = int(stream.get("width") or 0), int(stream.get("height") or 0)
    if not width or not height:
        raise MediaError("The picture in this video can't be read.")
    shape = _ratio((stream.get("sample_aspect_ratio") or "1:1").replace(":", "/"))
    if shape > 0:
        width = round(width * shape)
    rotation = _rotation(stream)
    if rotation in (90, 270):
        width, height = height, width

    average, nominal = _ratio(stream.get("avg_frame_rate")), _ratio(stream.get("r_frame_rate"))
    interlaced = stream.get("field_order", "progressive") not in ("progressive", "unknown")
    variable = bool(average and nominal) and not interlaced and abs(average - nominal) / nominal > 0.01
    return dict(
        width=width,
        height=height,
        rotation=rotation,
        fps=round(average or nominal, 3),
        variable_fps=variable,
        matrix=_MATRICES.get(stream.get("color_space"), ""),
        hdr=stream.get("color_transfer") in ("smpte2084", "arib-std-b67"),
        video_codec=stream.get("codec_name", "unknown"),
    )


def _rotation(stream: dict) -> int:
    """Degrees to turn the stored picture clockwise so it looks upright: 0, 90, 180 or 270."""
    for side in stream.get("side_data_list", []):
        if "rotation" in side:
            return round(-float(side["rotation"])) % 360
    return round(float(stream.get("tags", {}).get("rotate", 0))) % 360


def _ratio(text: str | None) -> float:
    try:
        return float(Fraction(text or "0"))
    except (ValueError, ZeroDivisionError):
        return 0.0


def _duration(found: dict, stream: dict) -> float:
    for source in (found.get("format", {}), stream):
        try:
            seconds = float(source.get("duration", 0))
        except ValueError:
            continue
        if seconds > 0:
            return seconds
    return 0.0


def _measure_duration(path: Path) -> float:
    """Screen and browser recordings often don't store their length, so read to the end."""
    try:
        out = run_tool("ffprobe", ["-v", "error", "-show_entries", "packet=pts_time", "-of", "csv=p=0", path], timeout=180)
    except FFmpegError as e:
        log.warning("Could not measure %s: %s", path, e)
        return 0.0
    times = []
    for line in out.decode("ascii", "ignore").split():
        try:
            times.append(float(line.strip(",")))
        except ValueError:
            continue
    return max(times, default=0.0)
