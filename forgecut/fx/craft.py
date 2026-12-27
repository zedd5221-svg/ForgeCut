"""The picture as if it was printed, built or sewn."""

import math
from functools import lru_cache

import cv2
import numpy as np

from .kinds import effect
from .tools import BLACK, between, bgr, byte, clouds, contrast, dice, grey, grid, inked, looked_up, masked, mix, pace, saturated, shifted, slope, soft, solid, specks, times, unit


def _white(share: np.ndarray) -> np.ndarray:
    return np.clip(share * 255, 0, 255).astype(np.uint8)


@lru_cache(maxsize=8)
def _screen_of(high: int, wide: int, gap: float, angle: float) -> np.ndarray:
    """From 0 to 1: how dark it has to be before there is ink here. Dots that grow, turned by an angle."""
    x, y = grid(high, wide)
    a, b = math.cos(math.radians(angle)) * 2 * math.pi / gap, math.sin(math.radians(angle)) * 2 * math.pi / gap
    wave = 0.5 + 0.25 * (np.cos(x * a + y * b) + np.cos(y * a - x * b))
    steps = np.sort(wave.ravel()[:: max(1, wave.size // 40000)])  # so that a grey of 30% covers 30% of the paper
    return np.interp(wave.ravel(), steps, np.linspace(0, 1, len(steps))).reshape(high, wide).astype(np.float32)


def _dots(dark: np.ndarray, gap: float, angle: float) -> np.ndarray:
    """Ink in dots, as much as `dark` says (0 to 255)."""
    edge = 0.75 / max(1.0, gap / 2.2)
    return cv2.addWeighted(dark.astype(np.float32), 1 / edge, _screen_of(*dark.shape, round(gap, 1), angle), -255 / edge, 127.5, dtype=cv2.CV_8U)


def _printed_on(out: np.ndarray, dots: np.ndarray, ink: str) -> np.ndarray:
    """Ink on paper takes light away. `dots` says where it is."""
    return cv2.multiply(out, cv2.merge([cv2.convertScaleAbs(dots, alpha=c / 255 - 1, beta=255) for c in bgr(ink)]), scale=1 / 255)


@effect("cmyk", "Color print", "art", "Printed in four inks with small dots, like a magazine", long=3.0, mixes=True, strength=1.0, size=(0.35, "Size of the dots"), amount=(0.2, "Badly printed"), color=("#FBF7EC", "Paper"), words="cc color halftone cmyk offset magazine comic ink dots")
def cmyk(p, s, n):
    gap = max(2.6, between(0.006, 0.045, s.size) * unit(p))
    light = soft(contrast(p, 1.1), gap * 0.22)
    black = cv2.subtract(cv2.bitwise_not(light.max(axis=2)), 40)
    out = solid(p, s.color)
    for k, (part, ink, angle) in enumerate(((0, "#FFE600", 0), (1, "#EC008C", 75), (2, "#00AEEF", 15))):
        dark = cv2.subtract(cv2.bitwise_not(light[..., part]), cv2.convertScaleAbs(black, alpha=0.7))
        dots = _dots(cv2.convertScaleAbs(dark, alpha=1.1), gap, angle)
        if s.amount:
            turn = 2.1 * k + s.seed
            dots = shifted(dots, math.cos(turn) * 0.02 * s.amount * unit(p), math.sin(turn) * 0.02 * s.amount * unit(p), BLACK)
        out = _printed_on(out, dots, ink)
    return inked(out, _dots(cv2.convertScaleAbs(black, alpha=1.25), gap, 45), "#1C1A1A", 0.95)


@effect("engraving", "Banknote lines", "art", "Drawn with fine lines, like on money", long=3.0, mixes=True, strength=1.0, size=(0.35, "Size of the lines"), color=("#1F3B2D", "Ink"), color2=("#EAF0DC", "Paper"), angle=(20.0, "Direction"), amount=(0.5, "How curved"), words="engraving etching money woodcut lines hatch stamp")
def engraving(p, s, n):
    high, wide = p.shape[:2]
    gap = max(2.6, between(0.007, 0.035, s.size) * unit(p))
    light = contrast(cv2.createCLAHE(2.5, (4, 4)).apply(grey(p)), 1.15, 8)
    hills = soft(light, 0.02 * unit(p)).astype(np.float32)
    ink, zero = np.zeros((high, wide), np.uint8), np.zeros((high, wide), np.float32)
    wave = np.float32([0.5 + 0.5 * np.cos(np.arange(256) / 256 * 2 * math.pi)] * 2) * 255
    for k, (turn, dark) in enumerate(((s.angle, 1.0), (s.angle + 62, 0.42), (s.angle - 58, 0.2))):  # more lines cross where it is darker
        at = cv2.addWeighted(slope(high, wide, turn + 90, 256 * unit(p) / gap), 1, hills, between(0, 9, s.amount) * (1 if k == 0 else 0.5) * 256 / 255, 0)
        need = looked_up(light, lambda v, d=dark: np.clip((d - v) / d * 1.05, 0, 1) + np.where(d - v > 0.02 * d, 0, -9))
        lines = cv2.remap(wave, at, zero, cv2.INTER_LINEAR, borderMode=cv2.BORDER_WRAP)
        ink = cv2.max(ink, cv2.min(cv2.addWeighted(need.astype(np.float32), gap * 0.55, lines, -gap * 0.55, 127, dtype=cv2.CV_8U), cv2.threshold(need, 2, 255, cv2.THRESH_BINARY)[1]))
    return inked(solid(p, s.color2), ink, s.color)


@lru_cache(maxsize=6)
def _triangles(high: int, wide: int, side: float, seed: int) -> tuple[np.ndarray, int, np.ndarray]:
    """The number of the triangle of every pixel, how many there are, and how much light falls on each."""
    rows, columns = max(2, round(high / side)), max(2, round(wide / side))
    chance = dice(seed, 0, 19).uniform(-0.36, 0.36, (rows + 1, columns + 1, 2))
    chance[[0, -1], :, 1], chance[:, [0, -1], 0] = 0, 0
    y, x = np.mgrid[0 : rows + 1, 0 : columns + 1]
    points = np.round(np.stack([(x + chance[..., 0]) * wide / columns, (y + chance[..., 1]) * high / rows], axis=-1) * 16).astype(np.int32)
    ground, number = np.zeros((high, wide), np.int32), 0
    flips = dice(seed, 0, 29).random((rows, columns)) < 0.5
    for r in range(rows):
        for c in range(columns):
            a, b, d, e = points[r, c], points[r, c + 1], points[r + 1, c], points[r + 1, c + 1]
            for three_ in (((a, b, d), (b, e, d)) if flips[r, c] else ((a, b, e), (a, e, d))):
                number += 1
                cv2.fillConvexPoly(ground, np.array(three_), number, cv2.LINE_8, 4)
    return ground, number + 1, dice(seed, 0, 31).uniform(0.86, 1.14, number + 1).astype(np.float32)


@effect("low_poly", "Triangles", "art", "Built of flat triangles, like in an old 3D game", long=3.0, mixes=True, strength=1.0, size=(0.35, "Size of the triangles"), amount=(0.5, "Light on them"), speed=(0.0, "New ones"), words="low poly triangle geometric facets mosaic crystal")
def low_poly(p, s, n):
    side = max(5.0, between(0.02, 0.22, s.size) * unit(p))
    ground, many, light = _triangles(*p.shape[:2], round(side, 1), s.seed + (int(n.at * pace(0.5, 8, s.speed)) if s.speed else 0))
    by = max(1, round(unit(p) / 360))
    small, names = p[::by, ::by], ground[::by, ::by].ravel()
    count = np.maximum(1, np.bincount(names, minlength=many))
    tones = np.stack([np.bincount(names, small[..., k].ravel(), minlength=many) / count for k in range(3)], axis=-1)
    tones = np.clip(tones * (1 + (light - 1) * 2 * s.amount)[:, None], 0, 255).astype(np.uint8)
    return saturated(tones[ground], 1.2)


BRICKS = ("#F4F4F4", "#1B2A34", "#C91A09", "#0055BF", "#F2CD37", "#237841", "#FE8A18", "#A0A5A9", "#6C6E68", "#582A12", "#E4CD9E", "#5A93DB", "#FC97AC", "#BBE90B", "#81007B", "#05131D", "#F6D7B3", "#7C503A", "#078BC9", "#720E0F")


@lru_cache(maxsize=1)
def _brick_colors() -> np.ndarray:
    """For every color (in steps of 8) the nearest one that these bricks come in."""
    steps = (np.arange(32) * 8 + 4).astype(np.uint8)
    b, g, r = np.meshgrid(steps, steps, steps, indexing="ij")
    all_ = cv2.cvtColor(np.stack([b, g, r], axis=-1).reshape(-1, 1, 3), cv2.COLOR_BGR2LAB).astype(np.float32).reshape(-1, 3)
    own = np.uint8([[bgr(c) for c in BRICKS]])
    shades = cv2.cvtColor(own, cv2.COLOR_BGR2LAB).astype(np.float32).reshape(-1, 3)
    return own[0][np.argmin(((all_[:, None] - shades[None]) ** 2 * (0.6, 1.5, 1.5)).sum(axis=2), axis=1)].reshape(32, 32, 32, 3)


def _tiled(cell: np.ndarray, rows: int, columns: int) -> np.ndarray:
    return np.tile(cell, (rows, columns))


@lru_cache(maxsize=4)
def _knobs(high: int, wide: int, side: int) -> tuple[np.ndarray, np.ndarray]:
    """What gets lighter and what gets darker on a wall of these bricks."""
    v, u = (np.mgrid[0:side, 0:side].astype(np.float32) + 0.5) / side - 0.5
    far = np.hypot(u, v) / 0.31
    rim = np.exp(-(((far - 1) / 0.13) ** 2))  # light on the upper left of the knob, shadow on the other side
    light = rim * np.clip(-(u + v) * 2.2, -1, 1) * 0.42 + 0.05 * (far < 1)
    light -= np.exp(-(((np.hypot(u - 0.07, v - 0.07) / 0.31 - 1) / 0.2) ** 2)) * (far > 1) * 0.3
    light -= np.clip((np.maximum(np.abs(u), np.abs(v)) - 0.455) / 0.045, 0, 1) * 0.36
    rows, columns = math.ceil(high / side), math.ceil(wide / side)
    return tuple(cv2.merge([np.ascontiguousarray(_tiled(_white(part), rows, columns)[:high, :wide])] * 3) for part in (light * 0.8, -light))


@effect("toy_bricks", "Toy bricks", "art", "Built of small plastic bricks with round knobs", long=3.0, mixes=True, strength=1.0, size=(0.35, "Size of the bricks"), amount=(0.0, "Any color"), words="brick block toy plastic build mosaic plates")
def toy_bricks(p, s, n):
    high, wide = p.shape[:2]
    side = max(4, round(between(0.015, 0.09, s.size) * unit(p)))
    rows, columns = math.ceil(high / side), math.ceil(wide / side)
    small = saturated(cv2.resize(p, (columns, rows), interpolation=cv2.INTER_AREA), 1.25)
    steps, table = small // 8, _brick_colors()
    small = mix(table[steps[..., 0], steps[..., 1], steps[..., 2]], small, s.amount)
    out = np.ascontiguousarray(cv2.resize(small, (columns * side, rows * side), interpolation=cv2.INTER_NEAREST)[:high, :wide])
    light, dark = _knobs(high, wide, side)
    return cv2.add(cv2.subtract(out, dark), light)


@lru_cache(maxsize=4)
def _wool(high: int, wide: int, side: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The number of the stitch of every pixel, across and down, and how light the wool is there."""
    x, y = grid(high, wide)
    half = np.abs(x / side % 1 - 0.5) * 2  # 0 in the middle of the V, 1 at its edge
    down = y / (side * 0.82) + half * 0.62  # every stitch is a V
    v = down % 1
    thread = 1 - np.abs(v - 0.5) * 2
    shade = 0.5 + 0.5 * thread**0.6 - 0.28 * np.exp(-((half / 0.12) ** 2)) - 0.3 * np.clip((half - 0.86) / 0.14, 0, 1)
    fibre = np.sin((v * 5 + half * 2.4) * 2 * math.pi) * 0.07 if side > 7 else 0
    return np.floor(x / side), np.floor(down).astype(np.float32), _white(np.clip(shade + fibre + 0.08, 0.1, 1))


@effect("knitted", "Knitted", "art", "Made of wool, stitch by stitch", long=3.0, mixes=True, strength=1.0, size=(0.35, "Size of the stitches"), amount=(0.3, "Fewer colors"), words="knit wool sweater embroidery cross stitch fabric christmas")
def knitted(p, s, n):
    high, wide = p.shape[:2]
    side = round(max(5.0, between(0.014, 0.07, s.size) * unit(p)), 1)
    small = cv2.resize(p, (math.ceil(wide / side), math.ceil(high / side / 0.82) + 1), interpolation=cv2.INTER_AREA)
    if s.amount:
        step = between(8, 60, s.amount)
        small = np.clip(np.round(small / step) * step, 0, 255).astype(np.uint8)
    across, down, shade = _wool(high, wide, side)
    return times(cv2.remap(saturated(small, 1.15), across, down, cv2.INTER_NEAREST, borderMode=cv2.BORDER_REPLICATE), shade)


@effect("scribble", "Drawn again and again", "art", "Loose lines that tremble, like in a hand-drawn film", long=3.0, strength=1.0, color=("#17141F", "Lines"), color2=("#F8F4E9", "Paper"), amount=(0.6, "How much paper"), size=(0.4, "Thickness"), speed=(0.4, "How often it is drawn"), words="scribble boiling line sketch rotoscope animation doodle hand drawn")
def scribble(p, s, n):
    by = max(1.0, unit(p) / 540)
    small = cv2.resize(p, (max(2, round(p.shape[1] / by)), max(2, round(p.shape[0] / by))), interpolation=cv2.INTER_AREA) if by > 1 else p
    light, side = cv2.bilateralFilter(grey(small), 5, 40, 5), unit(small)
    step = int(n.at * pace(2, 16, s.speed))
    a, b = grid(*small.shape[:2])
    ink = np.zeros(light.shape, np.uint8)
    wide_line = between(0.0028, 0.012, s.size) * side
    fine = soft(light, max(0.6, wide_line * 0.6)).astype(np.float32) - soft(light, max(1.0, wide_line * 1.9)).astype(np.float32)
    line = np.clip((-fine - 1.6) * 26, 0, 255).astype(np.uint8)
    for k in range(2):  # two hands draw the same line
        u, v = (cv2.resize(clouds(*small.shape[:2], s.seed + 7 * step + 3 * k + j * 50, 0, 0, 7, 120) - 0.5, small.shape[1::-1]) * 0.045 * side for j in range(2))
        ink = cv2.max(ink, cv2.convertScaleAbs(cv2.remap(line, a + u, b + v, cv2.INTER_LINEAR), alpha=1 - 0.3 * k))
    ink = cv2.resize(ink, p.shape[1::-1], interpolation=cv2.INTER_CUBIC) if by > 1 else ink
    ground = mix(p, solid(p, s.color2), 0.35 + 0.65 * s.amount) if s.amount else p
    return mix(p, inked(ground, ink, s.color), float(s.strength))


@effect("riso", "Two-ink print", "art", "Two bright inks that don't quite meet, on rough paper", long=3.0, mixes=True, strength=1.0, color=("#FF48B0", "First ink"), color2=("#0078BF", "Second ink"), color3=("#F7F3E8", "Paper"), amount=(0.4, "How far apart"), size=(0.4, "Grain"), words="risograph print poster zine overprint ink")
def riso(p, s, n):
    small = saturated(p, 1.3)
    grain = cv2.addWeighted(specks(p, s.seed, 0, between(500, 140, s.size)), 0.6, _large_noise(*p.shape[:2], s.seed), 0.4, 0)
    out, much = solid(p, s.color3), between(0.35, 1.3, s.size) * 1.7
    for ink, color, way in ((1, s.color, 1), (2, s.color2, -1)):
        dark = contrast(cv2.bitwise_not(cv2.extractChannel(small, ink)), 1.35, -8)
        there = cv2.min(cv2.addWeighted(dark, 1.7, grain, much, -102 - 128 * much), 240)
        there = shifted(there, way * 0.014 * s.amount * unit(p), way * 0.008 * s.amount * unit(p), BLACK)
        out = _printed_on(out, there, color)
    return out


@lru_cache(maxsize=4)
def _large_noise(high: int, wide: int, seed: int) -> np.ndarray:
    return cv2.resize(_white(clouds(high, wide, seed + 5, 0, 0, 12, 300)), (wide, high), interpolation=cv2.INTER_LINEAR)


@effect("scanner", "Scanner", "glitch", "A bright line runs over the picture and shows it in another way", long=2.5, strength=0.9, color=("#39FF9C", "Color of the line"), speed=0.4, size=(0.35, "Width of the line"), amount=(0.7, "How dark behind it"), angle=(90.0, "Direction"), words="scan line laser barcode copy machine reveal analysis tech")
def scanner(p, s, n):
    side, turn = unit(p), math.radians(s.angle)
    at = slope(*p.shape[:2], s.angle)
    reach = (abs(math.cos(turn)) * p.shape[1] + abs(math.sin(turn)) * p.shape[0]) / side / 2
    share = n.at * pace(0.2, 2.2, s.speed) % 2
    front, way = (1 - 2 * abs(share - 1)) * -reach, 1 if share < 1 else -1  # there and back
    behind = byte(at, -way * side, front * way * side + 0.5)
    lines = cv2.Laplacian(cv2.GaussianBlur(grey(p), (0, 0), max(0.7, side / 700)), cv2.CV_16S, ksize=3)
    lines = cv2.convertScaleAbs(cv2.subtract(cv2.convertScaleAbs(lines), 4), alpha=7)
    seen = inked(times(solid(p, s.color), cv2.convertScaleAbs(grey(p), alpha=0.32)), lines, s.color)
    out = masked(p, mix(p, seen, s.amount * s.strength), behind)
    wide = between(0.006, 0.09, s.size)
    far = byte(cv2.absdiff(at, front), 1 / (5 * wide))
    light = looked_up(far, lambda v: np.exp(-((v * 20) ** 2)) + 0.55 * np.exp(-v * 5))
    glow = cv2.add(times(solid(p, s.color), light), cv2.merge([looked_up(far, lambda v: np.exp(-((v * 41) ** 2)))] * 3))
    return cv2.add(out, cv2.convertScaleAbs(glow, alpha=float(s.strength)))
