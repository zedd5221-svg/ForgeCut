"""Choosing how the video is compressed: with the graphics card when that works, or else the processor."""

import logging
from dataclasses import dataclass
from pathlib import Path

from ..core.ffmpeg import FFmpegError, run_tool
from ..plan.schema import Format
from .presets import with_quality

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Encoder:
    id: str
    name: str
    args: tuple[str, ...]


PROCESSOR = Encoder("libx264", "Processor", ("-preset", "fast", "-crf", "19"))
ENCODERS = (
    Encoder("h264_nvenc", "NVIDIA graphics card", ("-preset", "p5", "-rc", "vbr", "-cq", "21", "-b:v", "0")),
    Encoder("h264_qsv", "Intel graphics", ("-preset", "medium", "-global_quality", "21")),
    Encoder("h264_amf", "AMD graphics", ("-usage", "transcoding", "-quality", "quality", "-rc", "cqp", "-qp_i", "20", "-qp_p", "21", "-qp_b", "23")),
    PROCESSOR,
)


def pick_encoder(shape: Format, card: bool = True) -> Encoder:
    """An encoder can be in FFmpeg and still not work, for example when the driver is too old. So try each one."""
    for encoder in ENCODERS if card else ():
        if encoder is PROCESSOR:
            break
        try:
            test = f"testsrc2=s={shape.width}x{shape.height}:r={shape.fps:.6f},format=yuv420p"
            run_tool("ffmpeg", ["-v", "error", "-f", "lavfi", "-i", test, "-frames:v", "5", "-c:v", encoder.id, *encoder.args, "-f", "null", "-"], timeout=15)
            return encoder
        except FFmpegError as e:
            log.info("%s can't be used: %s", encoder.id, str(e)[:200])
    return PROCESSOR


def encode_args(encoder: Encoder, shape: Format, sound: Path | None, captions: str | None, out: Path, quality: str = "normal") -> list[str | Path]:
    """Reads the pictures from the standard input. `captions` is a plain file name in the folder FFmpeg
    runs in, because the full path of a Windows file can't be written safely inside a filter."""
    gop = str(round(shape.fps * 2))
    return [
        "-v", "error", "-y",
        "-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", f"{shape.width}x{shape.height}", "-r", f"{shape.fps:.6f}",
        "-color_range", "tv", "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709", "-i", "pipe:0",
        *(["-f", "s16le", "-ar", "48000", "-ac", "2", "-i", sound] if sound else []),
        "-map", "0:v", *(["-map", "1:a"] if sound else []),
        *(["-vf", f"ass={captions}"] if captions else []),
        "-c:v", encoder.id, *with_quality(encoder.args, quality), "-g", gop, "-pix_fmt", "yuv420p",
        "-color_range", "tv", "-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709",
        *(["-c:a", "aac", "-b:a", "192k"] if sound else []),
        "-movflags", "+faststart", "-f", "mp4", out,
    ]  # fmt: skip
