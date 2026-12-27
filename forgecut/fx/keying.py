"""Taking one color out of a picture: a green or blue wall, or a plain white or black ground."""

import math

import cv2
import numpy as np

from .tools import bgr

PALE = 16  # a color this near to grey is found by its light too


def stays(p: np.ndarray, color: str, amount: float, soft: float) -> np.ndarray:
    """White where the picture stays, black where it has this color. How bright it is doesn't matter much, only for grey, black and white."""
    key = cv2.cvtColor(np.uint8([[bgr(color)]]), cv2.COLOR_BGR2YCrCb)[0, 0].astype(np.float32)
    light, red, blue = cv2.split(cv2.cvtColor(p, cv2.COLOR_BGR2YCrCb))
    far = cv2.magnitude(red.astype(np.float32) - key[1], blue.astype(np.float32) - key[2])
    colorful = float(math.hypot(key[1] - 128, key[2] - 128))  # how far this color is from grey
    if colorful < PALE:
        far = cv2.magnitude(far * 1.5, cv2.absdiff(light, float(key[0])).astype(np.float32) * 0.5)
    strong = max(20.0, colorful)
    edge = strong * (0.15 + 0.85 * float(amount))
    wide = strong * (0.05 + 0.6 * float(soft))
    return np.clip((far - edge + wide / 2) / wide * 255, 0, 255).astype(np.uint8)


def without_spill(p: np.ndarray, color: str) -> np.ndarray:
    """The light of a green or blue wall is also on hair and skin. This takes it away."""
    key = bgr(color)
    main = int(np.argmax(key))
    if main == 2 or key[main] < 1.3 * max(1, sorted(key)[1]):  # a red wall would take the red out of skin
        return p
    parts = list(cv2.split(p))
    parts[main] = cv2.min(parts[main], cv2.max(*(q for n, q in enumerate(parts) if n != main)))
    return cv2.merge(parts)


def taken_out(picture: np.ndarray, color: str, amount: float, soft: float) -> np.ndarray:
    """The same for a picture with four planes, whose colors are already times how much of it is there."""
    left = stays(picture[..., :3], color, amount, soft)
    colors = [cv2.multiply(c, left, scale=1 / 255) for c in cv2.split(without_spill(picture[..., :3], color))]
    return cv2.merge([*colors, cv2.multiply(left, picture[..., 3], scale=1 / 255)])


def ground_of(p: np.ndarray) -> str:
    """The color that is most often at the edges of the picture: probably what is behind everything."""
    small = cv2.resize(p[..., :3], (48, 48), interpolation=cv2.INTER_AREA)
    rim = np.concatenate([small[:3].reshape(-1, 3), small[:, :3].reshape(-1, 3), small[:, -3:].reshape(-1, 3)]).astype(np.int32)
    names = (rim // 24) @ np.array([1, 16, 256])
    values, counts = np.unique(names, return_counts=True)
    b, g, r = np.median(rim[names == values[counts.argmax()]], axis=0).round().astype(int)
    return f"#{r:02X}{g:02X}{b:02X}"
