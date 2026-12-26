"""Lens and mirrors: the picture bends, breaks and repeats."""

import math
from functools import lru_cache

import cv2
import numpy as np

from .kinds import effect
from .tools import as_mask, bent, between, cells, clouds, coarse, dice, grid, pace, pushed, screen, solid, three, times, tint, unit, view, wobble


@effect("wave", "Wave", "lens", "Everything moves like water", long=2.5, strength=0.5, speed=0.4, size=(0.5, "Length of the waves"), angle=(0.0, "Direction"), fades=(0.3, 0.3), words="water wobble liquid warp")
def wave(p, s, n):
    x, y = coarse(*p.shape[:2])
    many, turn, now = pace(22, 3.5, s.size), math.radians(s.angle), n.at * pace(1, 11, s.speed)
    a, b = x * math.cos(turn) + y * math.sin(turn), y * math.cos(turn) - x * math.sin(turn)
    much = 0.045 * s.strength
    along, across = np.sin(b * many + now) * much, np.sin(a * many * 0.8 + now * 0.8) * much * 0.6
    return bent(p, along * math.cos(turn) - across * math.sin(turn), along * math.sin(turn) + across * math.cos(turn))


@effect("ripple", "Ripple", "lens", "Rings go out from one place, like a stone in water", long=2.0, strength=0.6, speed=0.45, size=(0.45, "Length of the waves"), x=0.5, y=0.5, words="water drop shockwave circle")
def ripple(p, s, n):
    a, b = coarse(*p.shape[:2], 200)
    a, b = a - (s.x - 0.5) * p.shape[1] / unit(p), b - (s.y - 0.5) * p.shape[0] / unit(p)
    far, rate = np.hypot(a, b) + 1e-4, pace(0.3, 2.2, s.speed)
    long = between(0.05, 0.28, s.size)
    front = n.at * rate
    ring = np.exp(-(((far - front) / (long * 1.6)) ** 2)) + 0.45 * np.exp(-(((far - front + long * 2.4) / (long * 2)) ** 2))
    move = np.sin((far - front) / long * 2 * math.pi) * ring * 0.06 * s.strength * math.exp(-n.at * 0.55)
    return bent(p, a / far * move, b / far * move)


@effect("fisheye", "Fisheye", "lens", "Round and close, like through a door viewer", whole=False, long=3.0, strength=0.6, x=0.5, y=0.5, size=(0.6, "Size"), fades=(0.25, 0.25), words="bulge wide lens gopro skate")
def fisheye(p, s, n):
    return _pressed(p, s, 0.62 * s.strength)


@effect("pinch", "Pinch", "lens", "The middle gets small", long=2.0, strength=0.5, x=0.5, y=0.5, size=(0.5, "Size"), fades=(0.25, 0.25), words="shrink squeeze funny small face")
def pinch(p, s, n):
    return _pressed(p, s, -0.95 * s.strength)


def _pressed(p: np.ndarray, s, much: float) -> np.ndarray:
    a, b = coarse(*p.shape[:2], 160)
    a, b = a - (s.x - 0.5) * p.shape[1] / unit(p), b - (s.y - 0.5) * p.shape[0] / unit(p)
    share = np.clip(1 - np.hypot(a, b) / between(0.25, 1.15, s.size), 0, 1)
    pull = share * share * (3 - 2 * share) * much
    return bent(p, -a * pull, -b * pull)


@effect("swirl", "Swirl", "lens", "Turned around one place, like in a drain", long=2.0, strength=0.5, x=0.5, y=0.45, size=(0.6, "Size"), speed=(0.0, "Swings"), fades=(0.4, 0.4), words="twirl twist spiral vortex")
def swirl(p, s, n):
    a, b = coarse(*p.shape[:2], 200)
    a, b = a - (s.x - 0.5) * p.shape[1] / unit(p), b - (s.y - 0.5) * p.shape[0] / unit(p)
    share = np.clip(1 - np.hypot(a, b) / between(0.2, 1.1, s.size), 0, 1)
    swing = math.cos(2 * math.pi * pace(0.2, 2, s.speed) * n.at) if s.speed else 1
    turn = share * share * 5.5 * s.strength * swing
    return bent(p, a * np.cos(turn) - b * np.sin(turn) - a, a * np.sin(turn) + b * np.cos(turn) - b)


@effect("mirror", "Mirror", "lens", "The left half is also on the right", long=3.0, x=(0.5, "Which part"), angle=(0.0, "Other half"), sides=False, words="reflect symmetry half double")
def mirror(p, s, n):
    wide = p.shape[1]
    half = wide // 2
    left = round((wide - half) * s.x * 0.5) if abs(s.angle) < 90 else round((wide - half) * (1 - s.x * 0.5))
    part = p[:, left : left + half]
    part = part if abs(s.angle) < 90 else part[:, ::-1]
    return cv2.resize(np.concatenate([part, part[:, ::-1]], axis=1), (wide, p.shape[0])) if wide % 2 else np.concatenate([part, part[:, ::-1]], axis=1).copy()


@effect("reflection", "Water mirror", "lens", "The lower part is a lake with the picture in it", long=3.0, strength=(0.5, "Waves"), y=(0.6, "Height of the water"), speed=0.4, color=("#0E2A45", "Water"), sides=False, words="lake reflect puddle")
def reflection(p, s, n):
    high, wide = p.shape[:2]
    top = round(high * between(0.35, 0.9, s.y))
    under = p[max(0, top - (high - top)) : top][::-1]
    if len(under) < high - top:
        under = cv2.copyMakeBorder(under, 0, high - top - len(under), 0, 0, cv2.BORDER_REFLECT_101)
    rows = np.arange(high - top) / unit(p)
    move = np.sin(rows * 42 / (1 + rows * 2) - n.at * pace(1.5, 9, s.speed)) * (0.004 + rows * 0.05) * s.strength
    x, y = np.meshgrid(np.arange(wide, dtype=np.float32), np.arange(high - top, dtype=np.float32))
    under = cv2.remap(np.ascontiguousarray(under), x + (move * unit(p)).astype(np.float32)[:, None], y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101)
    return np.concatenate([p[:top], tint(under, s.color, 0.3)])


@lru_cache(maxsize=4)
def _polar(high: int, wide: int) -> tuple[np.ndarray, np.ndarray]:
    x, y = grid(high, wide)
    return cv2.cartToPolar(x - wide / 2, y - high / 2)


@effect("kaleidoscope", "Kaleidoscope", "lens", "Mirrors all around", long=3.0, mixes=True, amount=(0.35, "Pieces"), speed=(0.4, "Turning"), x=(0.5, "Left, right"), y=(0.45, "Up, down"), size=(0.5, "How close"), words="pattern trippy symmetry mandala")
def kaleidoscope(p, s, n):
    high, wide = p.shape[:2]
    far, angle = _polar(high, wide)
    piece = 2 * math.pi / (2 * round(between(2, 9, s.amount)))
    turn = n.at * pace(0.06, 1.3, s.speed)
    angle = np.abs((angle + turn) % (2 * piece) - piece) - turn * 0.6
    a, b = cv2.polarToCart(far / between(0.7, 2.2, s.size), angle.astype(np.float32))
    return cv2.remap(p, a + s.x * wide, b + s.y * high, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101)


@effect("split_screen", "Split screen", "lens", "The same picture in two or more parts", long=2.0, amount=(0.4, "Parts"), size=(0.15, "Gap"), color=("#000000", "Color of the gap"), sides=False, words="triple double collage tiktok three")
def split_screen(p, s, n):
    many = round(between(2, 4, s.amount))
    high, wide = p.shape[:2]
    gap, out = round(0.04 * s.size * unit(p)), solid(p, s.color)
    stacked = high >= wide
    long = high if stacked else wide
    for k in range(many):
        a, b = round(long * k / many) + (gap if k else 0), round(long * (k + 1) / many)
        size = b - a
        start = round((long - size) * 0.42)
        if stacked:
            out[a:b] = p[start : start + size]
        else:
            out[:, a:b] = p[:, (wide - size) // 2 : (wide - size) // 2 + size]
    return out


@effect("copies", "Many copies", "lens", "A wall of small pictures", long=2.0, amount=(0.3, "How many"), strength=(0.0, "Every one a little later"), sides=False, words="grid tiles repeat multi")
def copies(p, s, n):
    many = round(between(2, 6, s.amount))
    high, wide = p.shape[:2]
    small = cv2.resize(p, (max(1, math.ceil(wide / many)), max(1, math.ceil(high / many))), interpolation=cv2.INTER_AREA)
    out = np.tile(small, (many, many, 1))[:high, :wide].copy()
    if s.strength:
        now = n.at * 3
        rows, columns = small.shape[:2]
        for k in range(many * many):
            y, x = divmod(k, many)
            light = 0.55 + 0.45 * math.cos(2 * math.pi * (now - k / (many * many)) * 0.5)
            part = out[y * rows : (y + 1) * rows, x * columns : (x + 1) * columns]
            part[...] = cv2.convertScaleAbs(part, alpha=1 - s.strength * (1 - light))
    return out


@effect("slices", "Slices", "lens", "Strips slide against each other", long=1.2, strength=0.5, speed=0.4, amount=(0.4, "How many"), words="strips cut shift")
def slices(p, s, n):
    many, out = round(between(4, 26, s.amount)), p.copy()
    high, wide = p.shape[:2]
    for k in range(many):
        by = wobble(n.at, pace(0.4, 4, s.speed), s.seed, k) * (1 if k % 2 else -1)
        pushed(out, high * k // many, high * (k + 1) // many, round(by * 0.16 * s.strength * wide))
    return out


@effect("heat", "Heat haze", "lens", "The air trembles, like over a hot road", whole=True, long=3.0, strength=0.4, speed=0.5, size=(0.35, "Size"), fades=(0.3, 0.3), words="hot desert fire shimmer")
def heat(p, s, n):
    many, up = pace(26, 6, s.size), n.at * pace(1.5, 12, s.speed)
    a, b = (clouds(*p.shape[:2], s.seed + k * 7, 0, up * (1 + 0.3 * k), many) - 0.5 for k in range(2))
    return bent(p, a * 0.045 * s.strength, b * 0.03 * s.strength)


@effect("underwater", "Under water", "lens", "Blue, with waves and dancing light", whole=True, long=4.0, strength=0.6, color="#1277A8", speed=0.35, fades=(0.3, 0.3), words="sea ocean pool fish swim")
def underwater(p, s, n):
    high, wide = p.shape[:2]
    now = n.at * pace(0.6, 4, s.speed)
    x, y = coarse(high, wide)
    out = bent(p, np.sin(y * 9 + now * 1.4) * 0.012 * s.strength, np.sin(x * 7 + now) * 0.012 * s.strength)
    a, b = clouds(high, wide, s.seed, now * 0.35, now * 0.2, 7), clouds(high, wide, s.seed + 5, -now * 0.3, now * 0.25, 7)
    light = np.clip(1 - np.abs(a - b) * 9, 0, 1) ** 3
    fall = np.clip(1.1 - np.linspace(0, 1, light.shape[0], dtype=np.float32)[:, None], 0, 1)
    out = tint(cv2.convertScaleAbs(out, alpha=1 - 0.12 * s.strength), s.color, 0.42 * s.strength)
    return screen(out, three(as_mask(light * fall * 0.42 * s.strength, p)))


@effect("shatter", "Broken glass", "lens", "The picture is broken into pieces", long=1.5, strength=0.5, amount=(0.4, "Pieces"), speed=(0.0, "Falls apart"), words="crack shards smash mirror")
def shatter(p, s, n):
    many = round(pace(8, 90, s.amount))
    piece, cracks, middles = cells(*p.shape[:2], many, s.seed)
    piece = piece.astype(np.uint8)  # so a table of 256 numbers says what happens to each of them
    turn, side = dice(s.seed, 1), unit(p)
    move = turn.normal(0, 0.028 * s.strength * side, (many + 1, 2)) * (1 + 3 * s.speed * n.at**2)
    close = 1 + turn.normal(0, 0.1 * s.strength, many + 1)
    light = turn.normal(0, 26 * s.strength, many + 1)

    def each(values, kind=np.float32):
        table = np.zeros(256, kind)
        table[: many + 1] = values
        return cv2.LUT(piece, table)

    x, y = grid(*p.shape[:2])
    size = each(close)
    a, b = (cv2.add(cv2.multiply(place, size), each(middles[:, k] * (1 - close) + move[:, k])) for k, place in enumerate((x, y)))
    out = cv2.remap(p, a, b, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101)
    out = cv2.subtract(cv2.add(out, three(each(np.clip(light, 0, 255), np.uint8))), three(each(np.clip(-light, 0, 255), np.uint8)))
    thick = max(1, round(side * 0.0025))
    line = cv2.dilate(cracks, np.ones((thick, thick), np.uint8))
    return screen(out, three(cv2.convertScaleAbs(cv2.add(line, cv2.blur(line, (thick * 3, thick * 3))), alpha=min(1.0, 0.35 + s.strength))))


@effect("tunnel", "Endless tunnel", "lens", "The picture in the picture in the picture", long=2.5, mixes=True, speed=0.4, size=(0.5, "Size of the next one"), angle=(0.0, "Turning"), x=0.5, y=0.45, words="infinite zoom droste loop trippy")
def tunnel(p, s, n):
    step = between(0.35, 0.8, s.size)
    part = (n.at * pace(0.25, 2.4, s.speed)) % 1
    high, wide = p.shape[:2]
    zoom = step ** -part
    out = view(p, zoom, s.angle * 0.1 * part, middle=(s.x, s.y))
    for k in range(1, 12):
        size = zoom * step**k
        if size * unit(p) < 6:
            break
        to = cv2.getRotationMatrix2D((s.x * wide, s.y * high), -s.angle * 0.1 * (k - part) if s.angle else 0, size)
        cv2.warpAffine(cv2.resize(p, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA) if size < 0.45 else p, to @ np.diag([2, 2, 1]) if size < 0.45 else to, (wide, high), out, cv2.INTER_LINEAR, cv2.BORDER_TRANSPARENT)
    return out


@effect("flipped", "Left is right", "lens", "The picture the other way around", whole=True, long=4.0, sides=False, words="flip mirror horizontal")
def flipped(p, s, n):
    return cv2.flip(p, 1)


@effect("upside_down", "Upside down", "lens", "The picture on its head", long=2.0, sides=False, words="flip vertical rotate 180")
def upside_down(p, s, n):
    return cv2.flip(p, -1)


@effect("stretch", "Rubber", "lens", "The picture stretches and springs back", long=1.2, strength=0.5, speed=0.5, angle=(0.0, "Direction"), words="elastic jelly squash cartoon")
def stretch(p, s, n):
    much = 0.38 * s.strength * math.exp(-n.at * 2.6) * math.cos(n.at * pace(7, 30, s.speed))
    high, wide = p.shape[:2]
    a, b = (1 + much, 1 / (1 + much)) if abs(s.angle) < 45 or abs(s.angle) > 135 else (1 / (1 + much), 1 + much)
    more = 1 / min(a, b, 1)
    a, b = a * more, b * more
    return cv2.warpAffine(p, np.float32([[a, 0, wide / 2 * (1 - a)], [0, b, high / 2 * (1 - b)]]), (wide, high), flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101)


@effect("glass_bars", "Ribbed glass", "lens", "Seen through glass with grooves", long=3.0, strength=0.6, amount=(0.45, "How many"), angle=(0.0, "Direction"), fades=(0.25, 0.25), words="reeded fluted glass stripes")
def glass_bars(p, s, n):
    x, y, shade = _grooves(*p.shape[:2], round(s.angle), round(pace(5, 45, s.amount), 2), round(s.strength, 2))
    return times(cv2.remap(p, x, y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101), shade)


@lru_cache(maxsize=4)
def _grooves(high: int, wide: int, angle: int, many: float, strength: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    x, y = grid(high, wide)
    side, turn = min(high, wide), math.radians(angle)
    along = ((x - wide / 2) * math.cos(turn) + (y - high / 2) * math.sin(turn)) / side * many
    part = along - np.floor(along) - 0.5
    move = -part * 2.2 * strength / many * side
    dark = np.round(255 * (1 - 0.3 * strength * np.abs(part * 2) ** 3)).astype(np.uint8)
    return (x + move * math.cos(turn)).astype(np.float32), (y + move * math.sin(turn)).astype(np.float32), dark
