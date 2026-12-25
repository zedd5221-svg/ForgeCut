"""Finding where the picture changes to another scene."""

from collections.abc import Callable
from pathlib import Path

import numpy as np
from scenedetect import FrameTimecode
from scenedetect.detectors import AdaptiveDetector

from ..core.ffmpeg import stream_tool
from ..project.model import MediaItem

LONG_SIDE = 256  # small pictures are enough, and quick
MOST_FPS = 60
MIN_SCENE = 0.5


def frame_size(item: MediaItem) -> tuple[int, int]:
    scale = min(1, LONG_SIDE / max(item.width, item.height))
    return max(2, round(item.width * scale / 2) * 2), max(2, round(item.height * scale / 2) * 2)


def frame_args(path: Path, width: int, height: int, fps: float) -> list[str | Path]:
    # A steady frame rate that starts at 0 makes the time of frame n simply n / fps,
    # also for phone videos whose own frame rate keeps changing.
    graph = f"fps={fps:g}:start_time=0,scale={width}:{height}:flags=area,setsar=1"
    return ["-v", "error", "-i", path, "-map", "0:V:0", "-an", "-sn", "-vf", graph, "-pix_fmt", "bgr24", "-f", "rawvideo", "pipe:1"]


def find_cuts(item: MediaItem, progress: Callable[[float], None]) -> tuple[float, ...]:
    """The seconds at which a new scene starts, without the one at 0."""
    width, height = frame_size(item)
    fps = item.fps if 1 <= item.fps <= MOST_FPS else 30
    detector = AdaptiveDetector(min_scene_len=MIN_SCENE)
    size, total = width * height * 3, max(1, item.duration * fps)
    cuts = []
    for number, piece in enumerate(stream_tool("ffmpeg", frame_args(item.path, width, height, fps), size)):
        if len(piece) < size:
            break
        frame = np.frombuffer(piece, np.uint8).reshape(height, width, 3)
        cuts += detector.process_frame(FrameTimecode(number, fps), frame)
        if number % 30 == 0:
            progress(min(1, number / total))
    return tuple(round(cut.frame_num / fps, 3) for cut in cuts)
