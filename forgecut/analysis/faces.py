"""Finding faces, for the frame that follows them and for zooms.

The model is MediaPipe's BlazeFace (forgecut/assets), and OpenCV runs it. It sees faces that are
large in a small square picture, so it also looks at parts of the frame.
"""

from collections.abc import Callable
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from ..core.ffmpeg import stream_tool
from ..project.model import MediaItem
from .result import FACE_STEP, Face

MODEL = Path(__file__).parents[1] / "assets" / "faces.tflite"
INPUT = 128  # pixels; the picture that the model wants
LONG_SIDE = 640
SURE = 0.6
KNOWN = 0.4  # enough where a face was a moment ago
SEARCH = 5  # every fifth picture is searched for small faces, when there are no others
MOST = 6  # faces at once

Box = tuple[float, float, float, float, float]  # left, top, right, bottom, how sure; in pixels


def find_faces(item: MediaItem, progress: Callable[[float], None]) -> tuple[tuple[Face, ...], ...]:
    """For every FACE_STEP, the largest face first."""
    scale = min(1, LONG_SIDE / max(item.width, item.height))
    width, height = (max(2, round(side * scale / 2) * 2) for side in (item.width, item.height))
    graph = f"fps={1 / FACE_STEP:g}:start_time=0,scale={width}:{height}:flags=area,setsar=1"
    args = ["-v", "error", "-i", item.path, "-map", "0:V:0", "-an", "-sn", "-vf", graph, "-pix_fmt", "rgb24", "-f", "rawvideo", "pipe:1"]
    finder, found = Finder(), []
    for piece in stream_tool("ffmpeg", args, width * height * 3):
        if len(piece) < width * height * 3:
            break
        boxes = finder.look(np.frombuffer(piece, np.uint8).reshape(height, width, 3))
        found.append(boxes)
        progress(min(1, len(found) * FACE_STEP / max(FACE_STEP, item.duration)))
    return tuple(tuple(_face(box, width, height) for box in boxes) for boxes in steady(found))


def _face(box: Box, width: int, height: int) -> Face:
    left, top = max(0.0, box[0] / width), max(0.0, box[1] / height)
    right, bottom = min(1.0, box[2] / width), min(1.0, box[3] / height)
    x, y, w, h, sure = (round(float(v), 4) for v in (left, top, right - left, bottom - top, box[4]))
    return Face(x=x, y=y, w=w, h=h, sure=sure)


class Finder:
    """Looks at one picture after another, and remembers where the faces were."""

    def __init__(self):
        self._net = cv2.dnn.readNetFromTFLite(np.frombuffer(MODEL.read_bytes(), np.uint8))
        self._last: list[Box] = []
        self._count = 0

    def look(self, picture: np.ndarray) -> list[Box]:
        """`picture` is RGB. The largest face first."""
        height, width = picture.shape[:2]
        found = [box for tile in _tiles(width, height) for box in self._ask(picture, tile, SURE)]
        for left, top, right, bottom, _ in self._last:  # closer, around where they were
            size = max(right - left, bottom - top) * 2.5
            tile = ((left + right - size) / 2, (top + bottom - size) / 2, size)
            found += self._ask(picture, tile, KNOWN)
        if not found and self._count % SEARCH == 0:
            found = [box for tile in _tiles(width, height, 0.5) for box in self._ask(picture, tile, SURE)]
        self._count += 1
        self._last = sorted(_joined(found), key=lambda b: (b[0] - b[2]) * (b[3] - b[1]))[:MOST]
        return self._last

    def _ask(self, picture: np.ndarray, tile: tuple[float, float, float], least: float) -> list[Box]:
        left, top, size = tile
        scale = INPUT / size
        small = cv2.warpAffine(picture, np.float32([[scale, 0, -left * scale], [0, scale, -top * scale]]), (INPUT, INPUT), flags=cv2.INTER_AREA if scale < 1 else cv2.INTER_LINEAR)
        self._net.setInput((small.astype(np.float32) / 127.5 - 1).transpose(2, 0, 1)[None])
        places, scores = self._net.forward(["regressors", "classificators"])
        sure = 1 / (1 + np.exp(-scores.reshape(-1).clip(-50, 50)))
        good = np.flatnonzero(sure >= least)
        places, middles = places.reshape(-1, 16)[good, :4] / INPUT, _middles()[good]
        x, y, w, h = places[:, 0] + middles[:, 0], places[:, 1] + middles[:, 1], places[:, 2], places[:, 3]
        return [
            (left + (a - c / 2) * size, top + (b - d / 2) * size, left + (a + c / 2) * size, top + (b + d / 2) * size, s)
            for a, b, c, d, s in zip(*(v.tolist() for v in (x, y, w, h, sure[good])))
        ]


@lru_cache
def _middles() -> np.ndarray:
    """The places in the picture that the model's 896 answers are about."""
    found = []
    for cells, each in ((16, 2), (8, 6)):
        line = (np.arange(cells) + 0.5) / cells
        y, x = np.meshgrid(line, line, indexing="ij")
        found.append(np.repeat(np.stack([x.ravel(), y.ravel()], axis=1), each, axis=0))
    return np.concatenate(found).astype(np.float32)


def _tiles(width: int, height: int, share: float = 1.0) -> list[tuple[float, float, float]]:
    """Squares that cover the picture: all of it at once, or parts that overlap."""
    size = min(width, height) * share
    whole = [((width - max(width, height)) / 2, (height - max(width, height)) / 2, float(max(width, height)))]
    if share == 1 and max(width, height) < size * 1.2:
        return whole
    lines = [np.linspace(0, side - size, int(np.ceil((side - size) / (size * 0.6) - 1e-6)) + 1) for side in (width, height)]
    parts = [(float(x), float(y), size) for y in lines[1] for x in lines[0]]
    return [*whole, *parts] if share == 1 else parts


def _overlap(a: Box, b: Box) -> float:
    """1 when one is inside the other."""
    wide, high = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    if wide <= 0 or high <= 0:
        return 0
    return wide * high / min((a[2] - a[0]) * (a[3] - a[1]), (b[2] - b[0]) * (b[3] - b[1]))


def _joined(boxes: list[Box]) -> list[Box]:
    """The same face is found more than once. The surest ones decide where it is."""
    faces, left = [], sorted(boxes, key=lambda b: -b[4])
    while left:
        best = left[0]
        same = [b for b in left if _overlap(best, b) > 0.4]
        left = [b for b in left if _overlap(best, b) <= 0.4]
        weights = np.array([b[4] ** 2 for b in same])
        faces.append((*(np.array([b[:4] for b in same]).T @ weights / weights.sum()).tolist(), best[4]))
    return faces


def steady(found: list[list[Box]]) -> list[list[Box]]:
    """Takes away a face that is there for only one picture, and fills in where one was missed."""
    done = [list(boxes) for boxes in found]
    for n, boxes in enumerate(found):
        for box in boxes:
            before = next((b for b in (found[n - 1] if n else []) if _overlap(box, b) > 0.3), None)
            after = next((b for b in (found[n + 1] if n + 1 < len(found) else []) if _overlap(box, b) > 0.3), None)
            later = next((b for b in (found[n + 2] if n + 2 < len(found) else []) if _overlap(box, b) > 0.3), None)
            if len(found) > 2 and before is None and after is None and later is None and not (n > 1 and any(_overlap(box, b) > 0.3 for b in found[n - 2])):
                done[n].remove(box)
            elif after is None and later is not None:
                done[n + 1].append(tuple((a + b) / 2 for a, b in zip(box, later)))
    return done
