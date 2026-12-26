"""What 3D things are made of. For every material and color there is a small picture of a ball of it in a studio. A place
on a thing gets the color of the place on that ball that looks the same way, so gold and glass cost no more than clay."""

import math
from functools import lru_cache

import cv2
import numpy as np

from ..fx.tools import bgr

MATERIALS = {
    "plastic": "Shiny plastic", "clay": "Matte clay", "metal": "Metal in your color", "gold": "Gold", "chrome": "Chrome", "glass": "Glass", "neon": "Glowing", "holo": "Rainbow foil",
}  # fmt: skip
CELL = 256  # pixels of one ball
REACH = 1.5  # the ball is 1 large. Around it are the colors of its edge, for places that look even further away
LIGHT = np.float32((-0.42, 0.66, 0.62)) / np.float32(math.sqrt(0.42**2 + 0.66**2 + 0.62**2))


def _directions() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    at = (np.arange(CELL, dtype=np.float32) + 0.5) / CELL * 2 * REACH - REACH
    x, y = np.meshgrid(at, -at)
    far = np.maximum(1.0, np.hypot(x, y) / 0.999)
    x, y = x / far, y / far
    return x, y, np.sqrt(np.maximum(0.0, 1 - x * x - y * y))


def _lamp(at: np.ndarray, middle: float, half: float, soft: float) -> np.ndarray:
    return np.clip((half + soft - np.abs(at - middle)) / soft, 0, 1)


@lru_cache(maxsize=64)
def ball_of(material: str, color: str) -> np.ndarray:
    """Blue, green, red (already times how solid it is) and how solid it is."""
    x, y, z = _directions()
    base = np.float32(bgr({"gold": "#FFB52E", "chrome": "#EDF1F7"}.get(material, color))) / 255
    lit = x * LIGHT[0] + y * LIGHT[1] + z * LIGHT[2]
    a, b, c = 2 * z * x, 2 * z * y, 2 * z * z - 1  # what is seen in it, when it shines
    shine = np.clip(a * LIGHT[0] + b * LIGHT[1] + c * LIGHT[2], 0, 1)
    edge = (1 - z) ** 3
    there = np.ones_like(x)
    if material == "clay":
        light = 0.30 + 0.72 * np.clip(lit * 0.75 + 0.25, 0, 1)
        out = base * light[..., None] + (0.10 * edge)[..., None]
    elif material in ("metal", "gold", "chrome", "holo"):
        room = np.interp(b, (-1, -0.6, -0.16, -0.03, 0.03, 0.22, 0.5, 0.72, 0.8, 1), (0.42, 0.55, 0.30, 0.13, 0.80, 0.98, 0.62, 0.45, 1.25, 1.1)).astype(np.float32)
        room = room * (0.86 + 0.14 * np.cos(a * 3.2)) + 0.55 * _lamp(a, -0.62, 0.05, 0.10) * (b > -0.1) + 0.3 * _lamp(a, 0.55, 0.03, 0.08) * (b > 0)
        if material == "holo":
            turn = (x * 0.9 + y * 0.6 + 0.35 * b) * 2 * math.pi
            base = 0.62 + 0.38 * np.stack([np.cos(turn + 2.1), np.cos(turn), np.cos(turn - 2.1)], -1)
        else:
            base = np.broadcast_to(base, (*x.shape, 3))
        deep = base ** (1 + 0.45 * np.clip(0.8 - room, 0, 1))[..., None]  # colors are deeper where it is dark
        out = deep * np.minimum(room, 1.0)[..., None] + np.clip(room - 0.96, 0, 1)[..., None] * 1.7 + (shine**60 * 0.7)[..., None]
        out = out + (edge * 0.18)[..., None]
    elif material == "glass":
        window = _lamp(a, -0.5, 0.16, 0.05) * _lamp(b, 0.62, 0.17, 0.05) * (np.abs(a + 0.5) > 0.015) * (np.abs(b - 0.62) > 0.015)
        there = np.clip(0.20 + 0.75 * edge**0.55 + 0.75 * window + shine**50, 0, 1)
        out = (base * 0.55 + 0.45 * edge[..., None]) * (0.55 + 0.5 * np.clip(lit, 0, 1))[..., None] + (window * 0.85 + shine**50 + 0.35 * np.clip(-y, 0, 1) ** 3)[..., None]
    elif material == "neon":
        out = base * (0.82 + 0.18 * z)[..., None] + (0.62 * z**2)[..., None]
    else:  # plastic
        light = 0.34 + 0.70 * np.clip(lit * 0.8 + 0.2, 0, 1)
        box = _lamp(a, -0.42, 0.24, 0.10) * _lamp(b, 0.72, 0.13, 0.08)
        out = base * light[..., None] + (0.36 * box + 0.6 * shine**45 + 0.16 * edge)[..., None]
    done = np.empty((CELL, CELL, 4), np.float32)
    done[..., :3], done[..., 3] = np.clip(out, 0, 1) * there[..., None], there
    return np.round(done * 255).astype(np.uint8)


@lru_cache(maxsize=16)
def wall(skins: tuple[tuple[str, str], ...]) -> np.ndarray:
    """The balls of several skins, one below the other. The first place is empty."""
    return cv2.vconcat([np.zeros((CELL, CELL, 4), np.uint8), *(ball_of(*skin) for skin in skins)])


def darker(color: str, by: float) -> str:
    return "#" + "".join(f"{round(c * by):02X}" for c in bgr(color)[::-1])
