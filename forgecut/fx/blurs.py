"""Blur and focus, and places that nobody may see."""

import math

import cv2
import numpy as np

from ..render.motion import smeared
from .glitch import squares
from .kinds import effect
from .tools import as_mask, bent, between, coarse, dice, dragged, masked, mix, pace, saturated, smooth, soft, spot, streaked, unit


@effect("blur", "Blur", "blur", "Everything out of focus", long=1.5, strength=0.5, fades=(0.2, 0.2), words="soft gaussian")
def blur(p, s, n):
    return soft(p, 0.05 * s.strength**1.4 * unit(p))


@effect("real_motion", "Motion blur", "blur", "Only what moves is blurred, along its way, like by a slow shutter", whole=True, long=4.0, strength=(0.5, "How much"), sides=True, motion=True, words="rsmb shutter speed smooth real flow")
def real_motion(p, s, n):
    return smeared([p], n.motion, 2 * s.strength)[0]


@effect("motion_blur", "Blur in one direction", "blur", "Blurred in one direction, like something fast", long=0.8, strength=0.5, angle=0.0, fades=(0.15, 0.15), words="speed directional fast motion blur")
def motion_blur(p, s, n):
    return dragged(p, s.angle, 0.24 * s.strength * unit(p))


@effect("zoom_blur", "Zoom blur", "blur", "Blurred away from one place", long=1.0, strength=0.45, x=0.5, y=0.45, amount=(0.3, "Sharp middle"), fades=(0.15, 0.15), words="radial speed warp")
def zoom_blur(p, s, n):
    out = streaked(p, s.x, s.y, 0.55 * s.strength, steps=5)
    return masked(out, p, spot(p, s.x, s.y, 0.35 * s.amount, 0.3)) if s.amount else out


@effect("spin_blur", "Spin blur", "blur", "Blurred around one place", long=1.0, strength=0.45, x=0.5, y=0.45, amount=(0.2, "Sharp middle"), fades=(0.15, 0.15), words="rotate radial swirl")
def spin_blur(p, s, n):
    out = streaked(p, s.x, s.y, 0, 34 * s.strength, steps=5)
    return masked(out, p, spot(p, s.x, s.y, 0.35 * s.amount, 0.3)) if s.amount else out


@effect("toy_town", "Toy town", "blur", "Sharp only in a band, so everything looks tiny", whole=True, long=4.0, strength=0.6, y=(0.55, "Place of the band"), size=(0.4, "Height of the band"), amount=(0.4, "Bright colors"), words="tilt shift miniature")
def toy_town(p, s, n):
    at = (np.arange(200) + 0.5) / 200
    away = np.clip((np.abs(at - s.y) - between(0.04, 0.3, s.size)) / 0.28, 0, 1)
    mask = cv2.resize((away * 255).astype(np.uint8)[:, None], p.shape[1::-1], interpolation=cv2.INTER_LINEAR)
    out = masked(p, soft(p, 0.02 * s.strength * unit(p)), mask)
    return saturated(out, 1 + 0.7 * s.amount * s.strength)


@effect("soft_edges", "Blurred edges", "blur", "Sharp in one place, soft around it", whole=True, long=4.0, strength=0.6, x=0.5, y=0.45, size=(0.45, "Sharp part"), words="focus portrait vignette lens")
def soft_edges(p, s, n):
    return masked(soft(p, 0.032 * s.strength * unit(p)), p, spot(p, s.x, s.y, between(0.08, 0.6, s.size), 0.35))


@effect("focus", "Finds focus", "blur", "Starts blurred and becomes sharp", long=1.0, strength=0.7, words="rack focus pull sharp intro")
def focus(p, s, n):
    much = 1 - smooth(n.share * 1.15)
    back = 0.12 * math.sin(math.pi * min(1, max(0, n.share * 3 - 2)))
    return soft(p, 0.055 * s.strength * (much + back) * unit(p))


@effect("breathing", "In and out of focus", "blur", "The focus comes and goes", long=3.0, strength=0.5, speed=0.35, words="pulse dizzy dream sleepy")
def breathing(p, s, n):
    wave = 0.5 - 0.5 * math.cos(2 * math.pi * pace(0.25, 2.2, s.speed) * n.at)
    return soft(p, 0.035 * s.strength * wave**1.5 * unit(p))


@effect("censor", "Censor", "blur", "Hides one place behind pixels", whole=False, long=3.0, x=0.5, y=0.35, size=(0.35, "Size of the place"), amount=(0.45, "Size of the pixels"), sides=False, words="pixelate face hide mosaic privacy")
def censor(p, s, n):
    return _hidden(p, squares(p, between(0.02, 0.12, s.amount) * unit(p)), s)


@effect("hide", "Blur a place", "blur", "Hides one place behind a blur", long=3.0, x=0.5, y=0.35, size=(0.35, "Size of the place"), amount=(0.5, "Blur"), sides=False, words="face plate privacy number")
def hide(p, s, n):
    return _hidden(p, soft(p, between(0.012, 0.08, s.amount) * unit(p)), s)


def _hidden(p: np.ndarray, other: np.ndarray, s) -> np.ndarray:
    mask, side = np.zeros(p.shape[:2], np.uint8), unit(p)
    middle = round(s.x * p.shape[1] * 16), round(s.y * p.shape[0] * 16)
    long = between(0.04, 0.6, s.size) * side * 16
    cv2.ellipse(mask, middle, (round(long * 0.82), round(long)), 0, 0, 360, 255, -1, cv2.LINE_AA, 4)
    return masked(p, other, mask)


@effect("frost", "Frosted glass", "blur", "Seen through rough glass", long=2.0, strength=0.5, size=(0.3, "Size of the grain"), fades=(0.2, 0.2), words="ice window shower matte")
def frost(p, s, n):
    high, wide = p.shape[:2]
    many = pace(320, 45, s.size) / min(high, wide)
    rows, columns = max(4, round(high * many)), max(4, round(wide * many))
    turn = dice(s.seed)
    x, y = (turn.normal(0, 0.028 * s.strength, (rows, columns)).astype(np.float32) for _ in range(2))
    return mix(p, soft(bent(p, x, y), 0.0025 * unit(p)), min(1, 3 * s.strength))


@effect("water_drops", "Drops on the lens", "blur", "Water drops on the glass, blurred behind", long=3.0, strength=0.7, size=0.4, amount=0.5, fades=(0.3, 0.3), words="rain window wet lens")
def water_drops(p, s, n):
    x, y = coarse(*p.shape[:2], 360)
    move_x, move_y, there = np.zeros_like(x), np.zeros_like(y), np.zeros_like(x)
    for k in range(round(between(6, 60, s.amount))):
        turn = dice(s.seed, k)
        big = between(0.015, 0.085, s.size) * turn.uniform(0.4, 1.3)
        px, py = turn.uniform(x.min(), x.max()), turn.uniform(y.min(), y.max())
        py = (py - y.min() + n.at * 0.035 * turn.random() ** 3 * 9 * big / 0.05) % (y.max() - y.min()) + y.min()
        columns = slice(*np.searchsorted(x[0], (px - big, px + big)))  # only the places near it
        rows = slice(*np.searchsorted(y[:, 0], (py - big * 1.15, py + big * 1.15)))
        a, b = (x[rows, columns] - px) / big, (y[rows, columns] - py) / (big * 1.15)
        far = a * a + b * b
        inside = far < 1
        move_x[rows, columns] = np.where(inside, -a * big * 3.1, move_x[rows, columns])
        move_y[rows, columns] = np.where(inside, -b * big * 3.1, move_y[rows, columns])
        there[rows, columns] = np.where(inside, np.clip((1 - far) * 5, 0, 1), there[rows, columns])
    drops = bent(p, move_x, move_y)
    shade = cv2.LUT(drops, np.clip(np.arange(256) * 1.12 + 10, 0, 255).astype(np.uint8))
    behind = soft(p, 0.014 * s.strength * unit(p))
    return mix(p, masked(behind, shade, as_mask(there, p)), min(1, 1.6 * s.strength))
