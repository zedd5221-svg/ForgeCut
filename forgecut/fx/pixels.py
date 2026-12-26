"""From the pictures of the preview (one plane with blue, green, red and nothing) and of the export (yuv420p, three
planes) to blue, green, red, and back."""

import cv2
import numpy as np

from ..graphics.stage import _TO_YUV
from ..render.person import YUV_TO_RGB

Planes = list[np.ndarray]
YUV_TO_BGR = YUV_TO_RGB[::-1].copy()
BGR_TO_YUV = np.hstack([_TO_YUV[:, :3], _TO_YUV[:, 3:] * 255]).astype(np.float32)


def as_colors(yuv: np.ndarray) -> np.ndarray:
    return cv2.transform(yuv, YUV_TO_BGR)


def as_picture(planes: Planes) -> np.ndarray:
    """Blue, green, red."""
    if len(planes) == 1:
        return cv2.cvtColor(planes[0], cv2.COLOR_BGRA2BGR)
    size = planes[0].shape[1::-1]
    return as_colors(cv2.merge([planes[0], *(cv2.resize(c, size, interpolation=cv2.INTER_LINEAR) for c in planes[1:])]))


def as_before(picture: np.ndarray, planes: int) -> Planes:
    if planes == 1:
        return [cv2.cvtColor(picture, cv2.COLOR_BGR2BGRA)]
    y, *color = cv2.split(cv2.transform(picture, BGR_TO_YUV))
    return [y, *(cv2.resize(c, (y.shape[1] // 2, y.shape[0] // 2), interpolation=cv2.INTER_AREA) for c in color)]
