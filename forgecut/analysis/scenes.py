"""Finding where the picture changes to another scene, and how much moves in it."""

from collections.abc import Callable
from pathlib import Path

import numpy as np
from scenedetect import FrameTimecode
from scenedetect.detectors import AdaptiveDetector

from ..core.ffmpeg import stream_tool
from ..project.model import MediaItem
from .result import MOTION_STEP, Span

LONG_SIDE = 256  # small pictures are enough, and quick
MOST_FPS = 60
MIN_SCENE = 0.5
BLACK = 24  # of 255; also the brightest parts of a black picture are not lighter
MIN_BLACK = 0.1


def frame_size(item: MediaItem) -> tuple[int, int]:
    scale = min(1, LONG_SIDE / max(item.width, item.height))
    return max(2, round(item.width * scale / 2) * 2), max(2, round(item.height * scale / 2) * 2)


def frame_args(path: Path, width: int, height: int, fps: float) -> list[str | Path]:
    # A steady frame rate that starts at 0 makes the time of frame n simply n / fps,
    # also for phone videos whose own frame rate keeps changing.
    graph = f"fps={fps:g}:start_time=0,scale={width}:{height}:flags=area,setsar=1"
    return ["-v", "error", "-i", path, "-map", "0:V:0", "-an", "-sn", "-vf", graph, "-pix_fmt", "bgr24", "-f", "rawvideo", "pipe:1"]


def find_scenes(item: MediaItem, progress: Callable[[float], None]) -> tuple[tuple[float, ...], tuple[float, ...], tuple[Span, ...]]:
    """The seconds at which a new scene starts, without the one at 0. How much the picture changes
    from one frame to the next (0 to 255), as the average over every MOTION_STEP. And where it is black."""
    width, height = frame_size(item)
    fps = item.fps if 1 <= item.fps <= MOST_FPS else 30
    detector = AdaptiveDetector(min_scene_len=MIN_SCENE)
    size, total = width * height * 3, max(1, item.duration * fps)
    cuts, last, dark = [], None, []
    motion: list[list[float]] = [[] for _ in range(int(item.duration / MOTION_STEP) + 1)]
    for number, piece in enumerate(stream_tool("ffmpeg", frame_args(item.path, width, height, fps), size)):
        if len(piece) < size:
            break
        frame = np.frombuffer(piece, np.uint8).reshape(height, width, 3)
        cuts += detector.process_frame(FrameTimecode(number, fps), frame)
        green = frame[:, :, 1].astype(np.int16)
        if last is not None and (step := int(number / fps / MOTION_STEP)) < len(motion):
            motion[step].append(float(np.abs(green - last).mean()) * fps / 30)  # the same movement at any frame rate
        last = green
        dark.append(np.percentile(green, 99) < BLACK)
        if number % 30 == 0:
            progress(min(1, number / total))
    # The middle value, because the jump to a new scene is not movement.
    starts = tuple(round(cut.frame_num / fps, 3) for cut in cuts)
    edges = np.flatnonzero(np.diff(np.concatenate(([0], dark, [0]))))
    black = tuple(Span(start=round(a / fps, 3), end=round(b / fps, 3)) for a, b in zip(edges[::2].tolist(), edges[1::2].tolist()) if (b - a) / fps >= MIN_BLACK)
    return starts, tuple(round(float(np.median(part)), 2) if part else 0.0 for part in motion), black
