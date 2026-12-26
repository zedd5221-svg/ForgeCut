"""Cutting the person out of a picture, so paper can lie behind them.

The models are MediaPipe's selfie segmentation (forgecut/assets), and OpenCV runs them. They give a
small, soft mask; its edges then follow those in the picture.
"""

from pathlib import Path

import cv2
import numpy as np

ASSETS = Path(__file__).parents[1] / "assets"
GUIDE = 360  # pixels of the short side; the edges are looked for in a picture of this size
STEADY = 0.7  # how much an uncertain place stays as it was in the picture before
FLOOR = 0.62  # of the height; below it, what is under the person belongs to them: a table, or a lap

_YUV = np.array([[1.164384, 0, 1.792741], [1.164384, -0.213249, -0.532909], [1.164384, 2.112402, 0]])
YUV_TO_RGB = np.hstack([_YUV, -_YUV @ np.array([[16.0], [128.0], [128.0]])]).astype(np.float32)


class Scissors:
    """Looks at one picture after another. Remembers the last one, so the edges don't flicker."""

    def __init__(self):
        self._nets: dict[str, cv2.dnn.Net] = {}
        self._last: tuple[int, object, np.ndarray] | None = None

    def cut(self, planes: list[np.ndarray], frame: int, scene: object = None) -> np.ndarray:
        """Where the person is, from 0 to 255, in a small picture of the same shape. `planes` are those of the
        preview or the export. `scene` is another one when the picture before this has nothing to do with it."""
        high, wide = planes[0].shape[:2]
        scale = GUIDE / min(high, wide)
        picture = _rgb(planes, (round(wide * scale), round(high * scale)))
        now = self._ask(picture)
        if self._last and self._last[:2] == (frame - 1, scene) and self._last[2].shape == now.shape:
            now = now + (self._last[2] - now) * (1 - (2 * now - 1) ** 2) * STEADY
        self._last = frame, scene, now
        mask = cv2.resize(now, (picture.shape[1], picture.shape[0]), interpolation=cv2.INTER_CUBIC)
        first = int(len(mask) * FLOOR)
        mask[first:] = np.maximum.accumulate(mask[first:], axis=0)
        grey = cv2.cvtColor(picture, cv2.COLOR_RGB2GRAY).astype(np.float32) / 255
        return np.round(np.clip((_along_edges(grey, mask) - 0.27) / 0.5, 0, 1) * 255).astype(np.uint8)

    def _ask(self, picture: np.ndarray) -> np.ndarray:
        high, wide = picture.shape[:2]
        name, size = ("person_wide.tflite", (256, 144)) if wide > high * 1.3 else ("person.tflite", (256, 256))
        if name not in self._nets:
            self._nets[name] = cv2.dnn.readNetFromTFLite(np.frombuffer((ASSETS / name).read_bytes(), np.uint8))
        net = self._nets[name]
        net.setInput((cv2.resize(picture, size, interpolation=cv2.INTER_AREA).astype(np.float32) / 255).transpose(2, 0, 1)[None])
        return np.clip(net.forward()[0, 0], 0, 1).astype(np.float32)


def _rgb(planes: list[np.ndarray], size: tuple[int, int]) -> np.ndarray:
    small = [cv2.resize(p, size, interpolation=cv2.INTER_AREA if p.shape[1] > size[0] else cv2.INTER_LINEAR) for p in planes]
    if len(small) == 1:
        return cv2.cvtColor(small[0], cv2.COLOR_BGRA2RGB)
    return cv2.transform(cv2.merge(small), YUV_TO_RGB)


def _along_edges(guide: np.ndarray, mask: np.ndarray, reach: int = 3, soft: float = 1e-3) -> np.ndarray:
    """A guided filter: the mask changes where the picture does. How they go together is found in half the size, which is quicker."""
    high, wide = guide.shape
    size, half = (2 * reach + 1, 2 * reach + 1), (wide // 2, high // 2)
    mean = lambda a: cv2.boxFilter(a, -1, size)  # noqa: E731
    small, part = (cv2.resize(a, half, interpolation=cv2.INTER_AREA) for a in (guide, mask))
    light, much = mean(small), mean(part)
    slope = (mean(small * part) - light * much) / (mean(small * small) - light * light + soft)
    up = lambda a: cv2.resize(a, (wide, high), interpolation=cv2.INTER_LINEAR)  # noqa: E731
    return up(mean(slope)) * guide + up(mean(much - slope * light))
