"""The ways in which one picture lies on another. Pictures are blue, green, red, with 8 bits each."""

import cv2
import numpy as np

NAMES = {
    "normal": "Normal", "screen": "Screen, only light is seen", "add": "Add, very bright light", "lighten": "Lighten", "multiply": "Multiply, only dark is seen",
    "darken": "Darken", "overlay": "Overlay, more contrast", "soft_light": "Soft light", "hard_light": "Hard light", "difference": "Difference", "color": "Only its colors", "light": "Only its light",
}  # fmt: skip


def _times(a: np.ndarray, b: np.ndarray, much: float = 1.0) -> np.ndarray:
    return cv2.multiply(a, b, scale=much / 255)


def _screen(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    return cv2.bitwise_not(_times(cv2.bitwise_not(a), cv2.bitwise_not(b)))


def _by_light(a: np.ndarray, b: np.ndarray, light: np.ndarray) -> np.ndarray:
    """Darker where `light` is dark, brighter where it is bright."""
    dark, bright = _times(a, b, 2), cv2.bitwise_not(_times(cv2.bitwise_not(a), cv2.bitwise_not(b), 2))
    mask = cv2.compare(light, 128, cv2.CMP_GE)
    return cv2.bitwise_or(cv2.bitwise_and(bright, mask), cv2.bitwise_and(dark, cv2.bitwise_not(mask)))


def _parts(light: np.ndarray, color: np.ndarray) -> np.ndarray:
    one, other = cv2.cvtColor(light, cv2.COLOR_BGR2YCrCb), cv2.cvtColor(color, cv2.COLOR_BGR2YCrCb)
    other[..., 0] = one[..., 0]
    return cv2.cvtColor(other, cv2.COLOR_YCrCb2BGR)


def blended(below: np.ndarray, above: np.ndarray, how: str) -> np.ndarray:
    """All of it."""
    if how == "screen":
        return _screen(below, above)
    if how == "add":
        return cv2.add(below, above)
    if how == "lighten":
        return cv2.max(below, above)
    if how == "multiply":
        return _times(below, above)
    if how == "darken":
        return cv2.min(below, above)
    if how == "overlay":
        return _by_light(below, above, below)
    if how == "hard_light":
        return _by_light(below, above, above)
    if how == "soft_light":
        return cv2.add(_times(cv2.bitwise_not(below), _times(below, above)), _times(below, _screen(below, above)))
    if how == "difference":
        return cv2.absdiff(below, above)
    if how == "color":
        return _parts(below, above)
    if how == "light":
        return _parts(above, below)
    return above


def together(below: np.ndarray, above: np.ndarray, how: str = "normal", share: float = 1.0, mask: np.ndarray | None = None) -> np.ndarray:
    """`share` and `mask` (from 0 to 255) say how much of it is seen. Neither picture is changed."""
    if share <= 0:
        return below
    out = blended(below, above, how)
    if mask is not None:
        mask = cv2.convertScaleAbs(mask, alpha=share) if share < 1 else mask
        three = cv2.merge([mask] * 3)
        return cv2.add(_times(out, three), _times(below, cv2.bitwise_not(three)))
    return cv2.addWeighted(below, 1 - share, out, share, 0) if share < 1 else out
