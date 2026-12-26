"""Cartoon and art: drawn, printed and painted."""

import math
from functools import lru_cache

import cv2
import numpy as np

from .glitch import squares
from .kinds import effect
from .letters import as_page, marks
from .lights import edges
from .tools import bent, between, cells, clouds, contrast, dice, grey, grid, inked, mix, pace, saturated, screen, soft, solid, specks, three, times, two_colors, unit


@lru_cache(maxsize=8)
def _dots(high: int, wide: int, size: float, angle: float) -> np.ndarray:
    """The pattern of a printed picture: high in the middle of every dot. `size` in pixels."""
    x, y = grid(high, wide)
    turn = math.radians(angle)
    a, b = (x * math.cos(turn) + y * math.sin(turn)) * 2 * math.pi / size, (y * math.cos(turn) - x * math.sin(turn)) * 2 * math.pi / size
    return ((np.cos(a) + np.cos(b)) * 63.5 + 127.5).astype(np.uint8)


def printed(light: np.ndarray, size: float, angle: float) -> np.ndarray:
    """White where ink comes: large dots where the picture is dark."""
    pattern = _dots(*light.shape, max(2.5, size), angle)
    over = cv2.subtract(pattern, light, dtype=cv2.CV_16S)  # above 0 is ink; the edge of a dot is one pixel wide
    return cv2.add(cv2.multiply(over, min(9.0, 0.33 * size), dtype=cv2.CV_16S), 118, dtype=cv2.CV_8U)


def ink_lines(p: np.ndarray, much: float = 1.0) -> np.ndarray:
    """White where someone would draw a line."""
    side = unit(p)
    light = cv2.GaussianBlur(grey(p), (0, 0), max(0.7, side / 420))
    around = soft(light, side / 85)
    return cv2.convertScaleAbs(cv2.subtract(cv2.subtract(around, light), 5), alpha=11 * much)


def flat(p: np.ndarray, shades: float) -> np.ndarray:
    """Calm areas with few colors."""
    small = cv2.resize(p, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA) if unit(p) > 360 else p
    for _ in range(2):
        small = cv2.bilateralFilter(small, 5, 34, 5)
    out = cv2.resize(small, p.shape[1::-1], interpolation=cv2.INTER_LINEAR)
    step = 255 / max(2.0, shades)
    table = np.arange(256) / step
    whole = np.floor(table)
    return cv2.LUT(out, np.clip((whole + np.clip((table - whole - 0.5) * 7 + 0.5, 0, 1)) * step, 0, 255).astype(np.uint8))


@effect("comic", "Comic book", "art", "Ink lines, dots and strong colors", long=2.5, mixes=True, strength=1.0, size=(0.35, "Size of the dots"), amount=(0.5, "Ink"), words="cartoon pop halftone marvel spider")
def comic(p, s, n):
    side = unit(p)
    out = saturated(flat(contrast(p, 1.2, 14), 5), 1.65)
    light = grey(out)
    dots = printed(cv2.LUT(light, np.clip((np.arange(256) - 30) * 1.9, 0, 255).astype(np.uint8)), between(0.007, 0.032, s.size) * side, 45)
    out = inked(out, dots, "#1B1030", 0.42)
    return inked(out, ink_lines(p, 0.4 + 1.3 * s.amount), "#0D0A14")


@effect("halftone", "Printed dots", "art", "One color in large and small dots", long=2.5, mixes=True, strength=1.0, size=(0.4, "Size of the dots"), angle=(45.0, "Turned"), color=("#1A1A1A", "Ink"), color2=("#F6EFDD", "Paper"), words="newspaper print retro magazine")
def halftone(p, s, n):
    light = contrast(grey(p), 1.25, 12)
    return inked(solid(p, s.color2), printed(light, between(0.007, 0.05, s.size) * unit(p), s.angle), s.color)


@effect("cartoon", "Cartoon", "art", "Smooth colors with dark lines", whole=True, long=3.0, mixes=True, strength=1.0, amount=(0.5, "Lines"), size=(0.5, "Colors"), words="anime drawing toon")
def cartoon(p, s, n):
    out = saturated(flat(p, between(3, 14, s.size)), 1.4)
    return inked(out, ink_lines(p, 0.15 + 1.4 * s.amount), "#15121C", 0.92)


@effect("poster", "Poster", "art", "Only a few shades of every color", long=2.5, mixes=True, strength=1.0, amount=(0.3, "Shades"), words="posterize flat print")
def poster(p, s, n):
    return saturated(flat(contrast(p, 1.15), between(1.6, 8, s.amount)), 1.3)


@effect("pencil", "Pencil drawing", "art", "Drawn on paper with a pencil", long=2.5, mixes=True, strength=1.0, amount=(0.5, "Darkness"), size=(0.4, "Softness"), color=("#2A2A32", "Pencil"), color2=("#F7F3E9", "Paper"), words="sketch draw graphite")
def pencil(p, s, n):
    return two_colors(_drawn(p, s, n), s.color, s.color2)


@effect("crayon", "Colored pencils", "art", "Drawn with colored pencils", long=2.5, mixes=True, strength=1.0, amount=(0.5, "Darkness"), size=(0.4, "Softness"), words="sketch draw color kids")
def crayon(p, s, n):
    drawn = three(_drawn(p, s, n))
    return times(mix(saturated(contrast(p, 0.8, 46), 1.5), solid(p, "#FBF8F0"), 0.18), drawn)


def _drawn(p: np.ndarray, s, n) -> np.ndarray:
    light, side = grey(p), unit(p)
    around = soft(light, between(0.005, 0.04, s.size) * side)
    lines = cv2.divide(light, cv2.max(around, 1), scale=250)
    step = int(n.at * 8)  # like every picture was drawn again
    strokes = cv2.blur(specks(p, s.seed, step, 420), (1, max(1, round(side * 0.012))))
    shade = cv2.addWeighted(cv2.LUT(light, np.clip(np.arange(256) * 0.62 + 132, 0, 255).astype(np.uint8)), 1, strokes, 0.4, -40)  # less on white paper, more in the dark
    out = cv2.multiply(lines, cv2.max(shade, 60), scale=1 / 255)
    return cv2.LUT(out, (255 * (np.arange(256) / 255) ** between(0.7, 2.4, s.amount)).astype(np.uint8))


@effect("paint", "Oil painting", "art", "Thick strokes of paint", whole=True, long=3.0, mixes=True, strength=1.0, size=(0.4, "Size of the brush"), words="canvas artist van gogh brush")
def paint(p, s, n):
    side = unit(p)
    by = min(1.0, 320 / side)
    small = cv2.resize(p, None, fx=by, fy=by, interpolation=cv2.INTER_AREA)
    reach = max(2, round(between(0.006, 0.026, s.size) * unit(small)))
    now, light = small.astype(np.float32), grey(small).astype(np.float32)
    size, best, out = (reach + 1, reach + 1), None, None
    for a in (0, reach):  # of the four corners around a pixel, the calmest one gives the color
        for b in (0, reach):
            corner = dict(anchor=(a, b), borderType=cv2.BORDER_REFLECT_101)
            mean = cv2.blur(light, size, **corner)
            rough = cv2.blur(light * light, size, **corner) - mean * mean
            colors = cv2.blur(now, size, **corner)
            if out is None:
                best, out = rough, colors
            else:
                better = rough < best
                best = np.where(better, rough, best)
                cv2.copyTo(colors, better.astype(np.uint8), out)
    out = saturated(cv2.resize(out.astype(np.uint8), p.shape[1::-1], interpolation=cv2.INTER_CUBIC), 1.3)
    ridge = cv2.filter2D(grey(out), cv2.CV_16S, np.float32([[-1, -1, 0], [-1, 0, 1], [0, 1, 1]]))
    return cv2.subtract(cv2.add(out, three(cv2.convertScaleAbs(np.maximum(ridge, 0), alpha=0.5))), three(cv2.convertScaleAbs(np.maximum(-ridge, 0), alpha=0.5)))


@effect("watercolor", "Watercolor", "art", "Soft colors that run into the paper", long=3.0, mixes=True, strength=1.0, amount=(0.5, "Water"), color2=("#FAF6EC", "Paper"), words="aquarelle paint soft art")
def watercolor(p, s, n):
    side = unit(p)
    a, b = (clouds(*p.shape[:2], s.seed + k, cells=16) - 0.5 for k in range(2))
    out = flat(bent(p, a * 0.05 * s.amount, b * 0.05 * s.amount), 6)
    out = contrast(saturated(out, 1.35), 0.72, 52)
    rim = cv2.convertScaleAbs(edges(out, 1.4), alpha=0.8)
    out = inked(out, rim, "#39324A", 0.35)
    paper = cv2.convertScaleAbs(cv2.blur(specks(p, 3, 0, 330), (3, 3)), alpha=0.16, beta=214)
    x, y = np.meshgrid(np.linspace(-1, 1, 64), np.linspace(-1, 1, 64))
    far = np.maximum(np.abs(x), np.abs(y)) + 0.5 * (cv2.resize(clouds(64, 64, s.seed + 4, cells=6), (64, 64)) - 0.5)
    edge = cv2.resize((np.clip((far - 0.86) / 0.1, 0, 1) * 255).astype(np.uint8), p.shape[1::-1], interpolation=cv2.INTER_CUBIC)
    return times(inked(soft(out, side * 0.0012), edge, s.color2), paper)


@effect("duotone", "Two colors", "art", "Dark parts in one color, bright parts in another", whole=False, long=3.0, mixes=True, strength=1.0, color=("#FFE45E", "Bright parts"), color2=("#5B1E8C", "Dark parts"), amount=(0.5, "Contrast"), words="duotone gradient map spotify")
def duotone(p, s, n):
    return two_colors(contrast(grey(p), between(0.7, 2.0, s.amount)), s.color2, s.color)


@effect("stencil", "Stencil", "art", "Cut out of one color", long=2.0, mixes=True, strength=1.0, color=("#101014", "Dark parts"), color2=("#FF5A36", "Bright parts"), amount=(0.5, "How much is dark"), words="threshold silhouette banksy black white")
def stencil(p, s, n):
    light = cv2.GaussianBlur(grey(p), (0, 0), unit(p) / 200)
    around = soft(light, 0.22 * unit(p))  # so a dark room has bright parts too
    edge = between(-60, 60, s.amount) + 128
    much = cv2.addWeighted(light, 1.0, around, -0.75, 96)
    return two_colors(cv2.LUT(much, np.clip((np.arange(256) - edge) * 14 + 128, 0, 255).astype(np.uint8)), s.color, s.color2)


POP = (("#FF2E88", "#FFE600", "#2A0A5E"), ("#00C2FF", "#FF5A00", "#14213D"), ("#7CFF3A", "#FF1F6B", "#22143F"), ("#FFB400", "#6A2BFF", "#0C2A3E"))


@effect("pop_art", "Pop art", "art", "Four pictures in loud colors", long=2.0, mixes=True, speed=(0.3, "Colors change"), sides=False, words="warhol four colors")
def pop_art(p, s, n):
    high, wide = p.shape[:2]
    small = cv2.resize(p, (math.ceil(wide / 2), math.ceil(high / 2)), interpolation=cv2.INTER_AREA)
    light = flat(three(contrast(grey(small), 1.5, 10)), 3.2)[..., 0]
    step = int(n.at * pace(0.5, 5, s.speed)) if s.speed else 0
    parts = [two_colors(light, POP[(k + step) % 4][2], POP[(k + step) % 4][0], POP[(k + step) % 4][1]) for k in range(4)]
    return np.concatenate([np.concatenate(parts[:2], axis=1), np.concatenate(parts[2:], axis=1)])[:high, :wide].copy()


SIGNS = " .:-=+*o#%@"


@effect("letters", "Made of letters", "art", "The picture is written with signs", long=2.0, mixes=True, strength=1.0, size=(0.35, "Size of the letters"), color=("#7CFF9B", "Color"), amount=(0.0, "Own colors of the video"), words="ascii text code terminal")
def letters(p, s, n):
    rows, columns, tall, across, whole = as_page(p, between(0.014, 0.055, s.size), 0.6)
    small = cv2.resize(p, (columns, rows), interpolation=cv2.INTER_AREA)
    light = cv2.LUT(grey(small), np.round(255 * (np.arange(256) / 255) ** 0.6).astype(np.uint8))  # so dark parts are written too
    mask = marks(SIGNS, "Consolas", across, tall)[(light.astype(int) * (len(SIGNS) - 1) + 128) // 255]
    mask = whole(mask.transpose(0, 2, 1, 3).reshape(rows * tall, columns * across))
    bright = contrast(saturated(small, 1.4), 1.0, 55)
    tone = mix(solid(small, s.color), bright, s.amount)
    return cv2.add(times(whole(cv2.resize(tone, (columns * across, rows * tall), interpolation=cv2.INTER_NEAREST)), mask), (10, 8, 8, 0))


@effect("dither", "Black dots", "art", "Only two colors, in fine dots", long=2.5, mixes=True, strength=1.0, size=(0.3, "Size of the dots"), color=("#F4F1E6", "Bright parts"), color2=("#1B1B2F", "Dark parts"), words="1-bit mac old computer print bayer")
def dither(p, s, n):
    high, wide = p.shape[:2]
    size = between(0.003, 0.018, s.size) * unit(p)
    small = cv2.resize(contrast(grey(p), 1.3), (max(8, round(wide / size)), max(8, round(high / size))), interpolation=cv2.INTER_AREA)
    base = np.array([[0]])
    for _ in range(3):
        base = np.block([[4 * base, 4 * base + 2], [4 * base + 3, 4 * base + 1]])
    rows, columns = small.shape
    edge = np.tile((base * 4 + 2).astype(np.uint8), (rows // 8 + 1, columns // 8 + 1))[:rows, :columns]
    return two_colors(cv2.resize((small > edge).astype(np.uint8) * 255, (wide, high), interpolation=cv2.INTER_NEAREST), s.color2, s.color)


@effect("emboss", "Pressed in metal", "art", "Like stamped into a coin", long=2.0, mixes=True, strength=1.0, color="#C9CED6", amount=(0.5, "Depth"), words="relief stone silver")
def emboss(p, s, n):
    side = unit(p)
    light = cv2.GaussianBlur(grey(p), (0, 0), max(0.7, side / 380))
    far = max(1, round(side / 240))
    out = cv2.convertScaleAbs(cv2.addWeighted(light, between(0.8, 3.2, s.amount), np.roll(light, (far, far), (0, 1)), -between(0.8, 3.2, s.amount), 128))
    return two_colors(out, "#0B0D12", "#FFFFFF", s.color)


@effect("glass", "Stained glass", "art", "Pieces of colored glass with dark lead", long=2.5, mixes=True, strength=1.0, amount=(0.5, "Pieces"), color=("#14121A", "Lead"), words="church window mosaic polygons low poly")
def glass(p, s, n):
    high, wide = p.shape[:2]
    many = round(pace(90, 1500, s.amount))
    by = min(1.0, 540 / unit(p))
    rows, columns = round(high * by), round(wide * by)
    piece, line, _ = cells(rows, columns, many, s.seed)
    few = piece[1::3, 1::3].ravel()  # every ninth pixel is enough for the color
    small = cv2.resize(p, (columns, rows), interpolation=cv2.INTER_AREA)[1::3, 1::3]
    count = np.maximum(1, np.bincount(few, minlength=many + 1))
    tone = np.stack([np.bincount(few, small[..., c].ravel(), minlength=many + 1) / count for c in range(3)], axis=-1).astype(np.uint8)
    out = saturated(contrast(cv2.resize(tone[piece], (wide, high), interpolation=cv2.INTER_NEAREST), 1.15, 14), 1.55)
    lead = cv2.resize(cv2.dilate(line, np.ones((2, 2), np.uint8)), (wide, high), interpolation=cv2.INTER_LINEAR)
    return inked(out, cv2.convertScaleAbs(lead, alpha=1.6), s.color)


@effect("blueprint", "Blueprint", "art", "White lines on blue paper", long=2.5, mixes=True, strength=1.0, color=("#15478F", "Paper"), color2=("#EAF3FF", "Lines"), words="plan technical architect drawing")
def blueprint(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    out = solid(p, s.color)
    out = cv2.add(out, three(cv2.convertScaleAbs(grey(p), alpha=0.13)))
    mesh, thick = np.zeros((high, wide), np.uint8), max(1, round(side / 540))
    for size, much in ((0.05, 26), (0.25, 60)):
        for k in range(1, int(max(high, wide) / side / size) + 1):
            at = round(k * size * side)
            mesh[at : at + thick] = np.maximum(mesh[at : at + thick], much)
            mesh[:, at : at + thick] = np.maximum(mesh[:, at : at + thick], much)
    lines = cv2.convertScaleAbs(cv2.subtract(edges(p, 1.1), 14), alpha=3.4)
    return inked(out, cv2.max(mesh, lines), s.color2)


@effect("led", "LED wall", "art", "Made of small round lamps", long=2.5, mixes=True, strength=1.0, size=(0.35, "Size of the lamps"), words="dots screen stadium lights")
def led(p, s, n):
    size = max(3.0, between(0.009, 0.045, s.size) * unit(p))
    out = squares(saturated(contrast(p, 1.1, 18), 1.35), size)
    high, wide = p.shape[:2]
    rows, columns = max(1, round(high / size)), max(1, round(wide / size))
    x = ((np.arange(wide) + 0.5) / wide * columns) % 1 - 0.5
    y = ((np.arange(high) + 0.5) / high * rows) % 1 - 0.5
    lamp = (np.clip((0.42 - np.hypot(x[None, :], y[:, None])) * size + 0.5, 0, 1) * 255).astype(np.uint8)
    lit = times(out, lamp)
    return screen(lit, cv2.convertScaleAbs(soft(lit, size * 0.5), alpha=0.55))


@effect("speed_lines", "Speed lines", "art", "Lines point to one place, like in manga", long=1.2, strength=0.9, x=0.5, y=0.42, color="#FFFFFF", amount=(0.5, "How many"), size=(0.45, "Free middle"), speed=0.5, words="manga anime focus action comic wow", sides=True)
def speed_lines(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    turn = dice(s.seed, int(n.at * pace(5, 24, s.speed)))
    middle, reach = np.array([s.x * wide, s.y * high]), math.hypot(high, wide)
    mask = np.zeros((high, wide), np.uint8)
    many = round(between(24, 150, s.amount))
    angles = (np.arange(many) + turn.random(many)) / many * 2 * math.pi
    for angle in angles:
        start = side * between(0.12, 0.62, s.size) * turn.uniform(0.85, 1.75)
        half = turn.uniform(0.15, 1.0) ** 2 * between(0.026, 0.012, s.amount)
        way, across = np.array([math.cos(angle), math.sin(angle)]), np.array([-math.sin(angle), math.cos(angle)])
        far = middle + way * reach
        points = np.array([middle + way * start, far + across * reach * half, far - across * reach * half])
        cv2.fillConvexPoly(mask, np.round(points * 16).astype(np.int32), 255, cv2.LINE_AA, 4)
    return inked(p, mask, s.color, s.strength)


