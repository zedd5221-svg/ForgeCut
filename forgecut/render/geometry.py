"""Where the picture of a clip goes in the finished frame: crop, size, turn, place, zoom and reframe.

The preview and the export both ask this module, so they always agree. Places are in pixels
of the finished video, where 0 is the left or top edge (not the middle of the first pixel).
"""

import math
from bisect import bisect_right
from dataclasses import dataclass

import numpy as np

from ..plan.schema import ClipSettings, Crop, Format, LayerEdit, Reframe, Zoom
from ..project.model import MediaItem

EASE = 0.18  # seconds; a punch-in takes this long to get there and back


def crop_box(item: MediaItem, crop: Crop) -> tuple[int, int, int, int]:
    """x, y, width and height of what is left of the source picture. Even numbers, because colors are stored in pairs."""
    wide, high = item.width // 2 * 2, item.height // 2 * 2
    x, y = round(crop.left * wide / 2) * 2, round(crop.top * high / 2) * 2
    width, height = round((1 - crop.left - crop.right) * wide / 2) * 2, round((1 - crop.top - crop.bottom) * high / 2) * 2
    x, y = min(x, wide - 2), min(y, high - 2)
    return x, y, min(max(2, width), wide - x), min(max(2, height), high - y)


def inside(width: int, height: int, shape: Format) -> tuple[int, int]:
    """The size of a picture that is shown whole. The rest of the frame is black."""
    if not width or not height:
        return shape.width, shape.height
    scale = min(shape.width / width, shape.height / height)
    return min(shape.width, max(2, round(width * scale / 2) * 2)), min(shape.height, max(2, round(height * scale / 2) * 2))


def smooth(part: float) -> float:
    """From 0 to 1, starting and ending gently."""
    part = min(1.0, max(0.0, part))
    return part * part * (3 - 2 * part)


def zoom_level(zoom: Zoom, moment: float, speed: float = 1) -> float:
    """How far a zoom is in at this moment of the source. 1 is not at all."""
    if not zoom.start <= moment < zoom.end:
        return 1.0
    much = zoom.settings.strength - 1
    if zoom.settings.style == "push":  # slowly closer, all the way to the end
        return 1 + much * smooth((moment - zoom.start) / (zoom.end - zoom.start))
    ease = min(EASE * speed, (zoom.end - zoom.start) / 3)
    return 1 + much * min(smooth((moment - zoom.start) / ease), smooth((zoom.end - moment) / ease))


def frame_center(path: Reframe, moment: float) -> tuple[float, float]:
    """The point of the picture that is in the middle of the frame."""
    points = path.settings.path
    after = bisect_right(points, moment, key=lambda p: p.time)
    if after == 0 or after == len(points):
        point = points[0 if after == 0 else -1]
        return point.x, point.y
    a, b = points[after - 1], points[after]
    part = (moment - a.time) / max(1e-6, b.time - a.time)
    return a.x + (b.x - a.x) * part, a.y + (b.y - a.y) * part


@dataclass(frozen=True)
class Shot:
    """How one clip is shown. `layers` are the zooms and reframes that belong to it."""

    item: MediaItem
    settings: ClipSettings
    shape: Format
    zooms: tuple[Zoom, ...] = ()
    path: Reframe | None = None

    @classmethod
    def of(cls, item: MediaItem, settings: ClipSettings, shape: Format, layers: tuple[LayerEdit, ...] | list[LayerEdit] = ()) -> "Shot":
        zooms = tuple(l for l in layers if l.type == "zoom" and l.enabled and l.settings.strength > 1)
        return cls(item, settings, shape, zooms, next((l for l in layers if l.type == "reframe" and l.enabled), None))

    @property
    def plain(self) -> bool:
        """Shown whole and still, in the middle of the frame."""
        s = self.settings
        return not self.zooms and self.path is None and s.crop == Crop() and s.scale == 1 and not (s.x or s.y or s.rotation)

    @property
    def box(self) -> tuple[int, int, int, int]:
        return crop_box(self.item, self.settings.crop)

    @property
    def size(self) -> tuple[float, float]:
        """How large the picture is before any zoom."""
        _, _, wide, high = self.box
        if self.path:  # it fills the frame, and what sticks out is not seen
            scale = max(self.shape.width / wide, self.shape.height / high)
            return wide * scale * self.settings.scale, high * scale * self.settings.scale
        width, height = inside(wide, high, self.shape)
        return width * self.settings.scale, height * self.settings.scale

    def work_size(self, scale: float = 1, most: tuple[int, int] | None = None) -> tuple[int, int]:
        """The size to read the picture in, so the closest zoom is still sharp. `scale` is for a small preview.
        `most` is the size of the (cropped) file that is read, when that isn't the original."""
        _, _, wide, high = self.box
        most_wide, most_high = most or (wide, high)
        closest = max([1.0, *(z.settings.strength for z in self.zooms)]) * scale
        share = min(1.0, max(self.size[0] * closest / most_wide, self.size[1] * closest / most_high))
        return max(2, round(most_wide * share / 2) * 2), max(2, round(most_high * share / 2) * 2)

    def seen(self, x: float, y: float, moment: float) -> tuple[float, float]:
        """Where a place of the source picture (as shares of its size) is in the frame, in pixels."""
        left, top, wide, high = self.box
        to = self.matrix(moment, wide, high) @ [x * self.item.width - left, y * self.item.height - top, 1]
        return float(to[0]), float(to[1])

    def matrix(self, moment: float, width: int, height: int) -> np.ndarray:
        """Brings a picture of this size to its place in the frame, at this moment of the source."""
        s, shape = self.settings, self.shape
        big, tall = self.size
        middle_x, middle_y = _middle(shape.width, big / s.scale if not self.path else shape.width), _middle(shape.height, tall / s.scale if not self.path else shape.height)
        placed = _move(-width / 2, -height / 2)
        placed = np.diag([big / width, tall / height, 1.0]) @ placed
        if self.path:
            x, y = frame_center(self.path, moment)
            slack_x, slack_y = max(0.0, big - shape.width) / 2, max(0.0, tall - shape.height) / 2
            placed = _move(min(slack_x, max(-slack_x, (0.5 - x) * big)), min(slack_y, max(-slack_y, (0.5 - y) * tall))) @ placed
        if s.rotation:
            turn = math.radians(s.rotation)
            placed = np.array([[math.cos(turn), -math.sin(turn), 0], [math.sin(turn), math.cos(turn), 0], [0, 0, 1.0]]) @ placed
        placed = _move(middle_x + s.x * shape.width, middle_y + s.y * shape.height) @ placed
        for zoom in self.zooms:
            level = zoom_level(zoom, moment, s.speed)
            if level != 1:
                x, y = zoom.settings.focus_x * shape.width, zoom.settings.focus_y * shape.height
                placed = _move(x, y) @ np.diag([level, level, 1.0]) @ _move(-x, -y) @ placed
        return placed


def _middle(frame: int, picture: float) -> float:
    """FFmpeg puts a smaller picture on an even place."""
    return (frame - picture) // 4 * 2 + picture / 2 if picture < frame else frame / 2


def _move(x: float, y: float) -> np.ndarray:
    return np.array([[1, 0, x], [0, 1, y], [0, 0, 1.0]])


BLACK = (16, 128, 128)


def place(picture: np.ndarray, width: int, height: int, matrix: np.ndarray, shape: Format) -> np.ndarray:
    """Draws a yuv420p picture into a black frame of the finished size, also yuv420p."""
    import cv2

    rows, stride = picture.shape
    room = rows * 2 // 3
    planes = (
        picture[:height, :width],
        picture[room : room + room // 4].reshape(-1, stride // 2)[: height // 2, : width // 2],
        picture[room + room // 4 :].reshape(-1, stride // 2)[: height // 2, : width // 2],
    )
    frame = np.empty(shape.width * shape.height * 3 // 2, np.uint8)
    at, larger = 0, math.sqrt(abs(np.linalg.det(matrix[:2, :2]))) > 1.02
    for number, plane in enumerate(planes):
        wide, high = (shape.width, shape.height) if number == 0 else (shape.width // 2, shape.height // 2)
        to = matrix if number == 0 else np.diag([0.5, 0.5, 1]) @ matrix @ np.diag([2.0, 2, 1])
        to = _move(-0.5, -0.5) @ to @ _move(0.5, 0.5)  # cv2 counts from the middle of the first pixel
        out = frame[at : at + wide * high].reshape(high, wide)
        cv2.warpAffine(np.ascontiguousarray(plane), to[:2], (wide, high), dst=out, flags=cv2.INTER_CUBIC if larger and number == 0 else cv2.INTER_LINEAR,
                       borderMode=cv2.BORDER_CONSTANT, borderValue=BLACK[number])  # fmt: skip
        at += wide * high
    return frame
