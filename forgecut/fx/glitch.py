"""Glitch and retro: broken signals, old tapes and screens."""

import math

import cv2
import numpy as np

from .kinds import effect
from .letters import as_page, font, marks, sheet
from .tools import (
    BLACK, bent, between, coarse, contrast, corners_dark, dice, grey, laid, lines, mix, pace, painted, pushed, rows_moved, saturated, screen, shifted, soft, specks, three, times, two_colors, unit,
    wobble,
)  # fmt: skip


def split_colors(p: np.ndarray, x: float, y: float) -> np.ndarray:
    """Red goes one way and blue the other, in pixels."""
    if abs(x) + abs(y) < 0.3:
        return p
    b, g, r = cv2.split(p)
    return cv2.merge([shifted(b, -x, -y), g, shifted(r, x, y)])


@effect("glitch", "Glitch", "glitch", "Strips jump to the side and the colors split", long=0.8, strength=0.6, amount=(0.6, "How often"), size=(0.4, "Size of the strips"), speed=0.5, words="digital error")
def glitch(p, s, n):
    step = int(n.at * pace(6, 22, s.speed))
    turn, side, (high, wide) = dice(s.seed, step), unit(p), p.shape[:2]
    on = step == 0 or turn.random() < between(0.12, 1, s.amount)
    much = s.strength * (1 if on else 0.12)
    out = split_colors(p, turn.uniform(0.3, 1) * turn.choice((-1, 1)) * 0.028 * much * side, 0)
    if on:
        out = out.copy()
        for _ in range(turn.integers(3, 9)):
            tall = max(2, round(side * between(0.01, 0.2, s.size) * turn.uniform(0.3, 1.3)))
            top = int(turn.integers(0, max(1, high - tall)))
            pushed(out, top, top + tall, round(turn.normal(0, 0.11) * s.strength * wide))
        if turn.random() < 0.45:
            tall, top = max(2, round(side * 0.05 * turn.uniform(0.4, 1.5))), int(turn.integers(0, high * 9 // 10))
            part = out[top : top + tall]
            part[...] = cv2.addWeighted(part, 1 - 0.75 * s.strength, np.roll(cv2.bitwise_not(part), 1, axis=2), 0.75 * s.strength, 0)
    return out


@effect("rgb", "RGB split", "glitch", "Red and blue slide apart", whole=False, strength=0.4, speed=(0.4, "Movement"), angle=0.0, words="chromatic aberration color 3d")
def rgb(p, s, n):
    much = s.strength * 0.05 * unit(p) * (1 if not s.speed else 0.62 + 0.38 * wobble(n.at, pace(0.6, 7, s.speed), s.seed))
    turn = math.radians(s.angle)
    return split_colors(p, math.cos(turn) * much, math.sin(turn) * much)


@effect("vhs", "VHS tape", "glitch", "An old video tape: soft colors, lines and a bad track", whole=True, long=4.0, strength=0.6, amount=(0.5, "Damage"), speed=0.5, words="retro 80s 90s analog cassette")
def vhs(p, s, n):
    side, (high, wide), much = unit(p), p.shape[:2], s.strength
    light, *color = cv2.split(cv2.cvtColor(p, cv2.COLOR_BGR2YCrCb))
    smear = max(1, round(0.045 * much * side))
    color = [shifted(cv2.blur(c, (smear, max(1, smear // 4))), 0.012 * much * side, 0) for c in color]
    light = cv2.addWeighted(light, 1 + 0.5 * much, cv2.blur(light, (max(1, round(0.012 * much * side)), 1)), -0.5 * much, 0)  # too sharp, like the players did it
    out = cv2.cvtColor(cv2.merge([light, *color]), cv2.COLOR_YCrCb2BGR)
    step, rows = int(n.at * 15), 180
    turn, at = dice(s.seed, step), np.arange(rows) / rows
    move = 0.0022 * much * turn.normal(0, 1, rows)
    track = (n.at * pace(0.05, 0.5, s.speed) + 0.15) % 1.3 - 0.15  # the bad track wanders up
    near = np.exp(-(((at - (1 - track)) / 0.045) ** 2)) * s.amount
    move += near * (0.09 + 0.05 * turn.normal(0, 1, rows)) + np.clip((at - 0.965) / 0.035, 0, 1) * 0.16 * s.amount * (1 + 0.3 * turn.normal())
    out = rows_moved(out, move * min(1, 1.6 * much))
    snow = specks(p, s.seed, step, 300)
    out = cv2.add(out, three(cv2.convertScaleAbs(cv2.subtract(snow, 190), alpha=0.9 * much * (0.25 + 0.4 * s.amount))))
    if near.max() > 0.05:
        dots = cv2.resize(cv2.threshold(specks(p, s.seed, step + 5000, 120)[:, ::1], 215, 255, cv2.THRESH_BINARY)[1], (wide, high))
        band = cv2.resize((near * 255 * much).clip(0, 255).astype(np.uint8)[:, None], (wide, high))
        out = screen(out, three(cv2.multiply(cv2.blur(dots, (max(1, side // 28), 1)), band, scale=1.6 / 255)))
    out = mix(out, saturated(out, 0.72), much)
    return times(contrast(out, 1 - 0.1 * much, 5 * much), lines(high, wide, 240, 0.24 * much))


@effect("tv", "Old TV", "glitch", "A round screen with glowing lines", whole=True, long=4.0, strength=0.7, size=(0.4, "Size of the lines"), amount=(0.5, "Roundness"), words="crt tube monitor television scanlines")
def tv(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    x, y = coarse(high, wide)
    far = x * x + y * y
    bend = 0.16 * s.amount
    out = bent(p, x * far * bend, y * far * bend, BLACK)
    out = screen(out, cv2.convertScaleAbs(soft(out, 0.02 * side), alpha=0.38 * s.strength))
    out = times(out, lines(high, wide, between(260, 70, s.size), 0.5 * s.strength))
    light = 1 + 0.035 * s.strength * wobble(n.at, 9, s.seed)
    return corners_dark(cv2.convertScaleAbs(out, alpha=light * (1 + 0.16 * s.strength)), 0.8 * s.strength)


@effect("static", "TV static", "glitch", "Snow, like without a station", long=0.6, mixes=True, strength=0.6, size=(0.25, "Size of the dots"), words="noise snow white noise")
def static(p, s, n):
    snow = specks(p, s.seed, int(n.at * 24), pace(340, 40, s.size))
    return contrast(three(snow), 1.25)


@effect("signal", "Bad signal", "glitch", "The picture bends and tears", long=1.5, strength=0.5, speed=0.5, size=(0.5, "Size of the waves"), words="interference distortion broadcast")
def signal(p, s, n):
    rows = 220
    at, rate = np.arange(rows) / rows, pace(0.5, 4, s.speed)
    turn, waves = dice(s.seed, int(n.at * 18)), pace(16, 2.5, s.size)
    move = np.sin(2 * math.pi * (at * waves + n.at * rate)) * 0.5 + np.sin(2 * math.pi * (at * waves * 2.7 - n.at * rate * 1.6)) * 0.3
    move = move * (0.4 + 0.6 * abs(wobble(n.at, rate, s.seed))) + turn.normal(0, 0.16, rows)
    torn = (at > (top := turn.uniform(0, 0.9))) & (at < top + turn.uniform(0.02, 0.12))
    move[torn] += turn.uniform(-2.5, 2.5)
    out = rows_moved(p, move * 0.055 * s.strength)
    out = split_colors(out, 0.012 * s.strength * unit(p) * wobble(n.at, rate * 2, s.seed, 1), 0)
    return cv2.add(saturated(out, 1 - 0.35 * s.strength), three(cv2.convertScaleAbs(cv2.subtract(specks(p, s.seed, int(n.at * 18), 260), 200), alpha=1.1 * s.strength)))


@effect("roll", "Rolling picture", "glitch", "The picture runs away upwards, like on an old TV", long=1.0, speed=0.4, amount=(0.5, "Black gap"), mixes=True, words="vertical hold")
def roll(p, s, n):
    high = p.shape[0]
    gap = round(high * 0.16 * s.amount)
    by = round(n.at * pace(0.4, 5, s.speed) * (high + gap)) % (high + gap)
    tall = np.concatenate([p, np.zeros((gap, *p.shape[1:]), np.uint8)]) if gap else p
    return np.roll(tall, -by, axis=0)[:high].copy()


@effect("pixels", "Pixels", "glitch", "Large square pixels", mixes=True, size=(0.35, "Size of the pixels"), words="pixelate mosaic censor")
def pixels(p, s, n):
    return squares(p, between(0.008, 0.16, s.size**1.5) * unit(p))


def squares(p: np.ndarray, size: float, smooth: bool = False) -> np.ndarray:
    high, wide = p.shape[:2]
    small = cv2.resize(p, (max(1, round(wide / size)), max(1, round(high / size))), interpolation=cv2.INTER_AREA)
    return cv2.resize(small, (wide, high), interpolation=cv2.INTER_LINEAR if smooth else cv2.INTER_NEAREST)


_ORDER = np.array([[0, 8, 2, 10], [12, 4, 14, 6], [3, 11, 1, 9], [15, 7, 13, 5]], np.float32) / 16 - 0.47


def fewer(p: np.ndarray, size: float, shades: int) -> np.ndarray:
    """In large pixels with only so many shades of each color. Two shades take turns where the right one is missing."""
    high, wide = p.shape[:2]
    small = cv2.resize(p, (max(4, round(wide / size)), max(4, round(high / size))), interpolation=cv2.INTER_AREA).astype(np.float32)
    rows, columns = small.shape[:2]
    pattern = np.tile(_ORDER, (rows // 4 + 1, columns // 4 + 1))[:rows, :columns, None]
    step = 255 / (shades - 1)
    small = np.clip(np.round(small / step + pattern * 0.8) * step, 0, 255).astype(np.uint8)
    return cv2.resize(small, (wide, high), interpolation=cv2.INTER_NEAREST)


@effect("game", "8-bit game", "glitch", "Few colors in large pixels, like an old game", whole=True, long=3.0, mixes=True, size=(0.35, "Size of the pixels"), amount=(0.35, "Colors"), words="retro nintendo arcade pixel art")
def game(p, s, n):
    return fewer(saturated(contrast(p, 1.15), 1.35), between(0.006, 0.035, s.size) * unit(p), round(between(2, 9, s.amount)))


@effect("pocket", "Pocket game", "glitch", "Four shades of one color, like the first handheld games", whole=True, long=3.0, mixes=True, size=(0.35, "Size of the pixels"), color=("#C6D66B", "Bright color"), color2=("#1D3A1F", "Dark color"), words="gameboy green retro")
def pocket(p, s, n):
    small = fewer(three(grey(contrast(p, 1.25))), between(0.006, 0.03, s.size) * unit(p), 4)
    return two_colors(small[..., 0], s.color2, s.color)


@effect("hologram", "Hologram", "glitch", "A see-through picture made of light", long=3.0, mixes=True, strength=0.85, color="#4FD8FF", speed=0.5, amount=(0.5, "Flicker"), words="sci-fi futuristic blue projection")
def hologram(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    light, fine = grey(p), max(0.6, side / 500)
    light = cv2.add(cv2.convertScaleAbs(light, alpha=0.95), cv2.convertScaleAbs(cv2.Laplacian(cv2.GaussianBlur(light, (0, 0), fine), cv2.CV_16S, ksize=3), alpha=1.7 * fine * fine))
    turn = dice(s.seed, int(n.at * 14))
    if turn.random() < 0.3 * s.amount:
        top, tall = int(turn.integers(0, high * 9 // 10)), round(side * 0.06)
        pushed(light, top, top + tall, round(turn.uniform(-0.07, 0.07) * wide))
    light = cv2.addWeighted(light, 0.8, shifted(light, 0.014 * side, 0), 0.35, 0)
    band = np.clip(1 - np.abs((np.arange(high) / high - (n.at * pace(0.1, 1.2, s.speed)) % 1.2 + 0.1) / 0.07), 0, 1) * 45
    out = cv2.add(painted(light, s.color), painted(np.repeat(band.astype(np.uint8)[:, None], wide, axis=1), s.color))
    out = times(out, lines(high, wide, 150, 0.6))
    return cv2.convertScaleAbs(out, alpha=1.15 + 0.22 * s.amount * wobble(n.at, 8, s.seed))


@effect("night", "Night vision", "glitch", "Green light in the dark", long=3.0, mixes=True, strength=1.0, color="#6CFF6A", amount=(0.5, "Noise"), words="military green spy army")
def night(p, s, n):
    light = cv2.LUT(grey(p), (255 * (np.arange(256) / 255) ** 0.72).astype(np.uint8))
    light = cv2.addWeighted(light, 1, specks(p, s.seed, int(n.at * 24), 330), 0.3 * s.amount, -38 * s.amount)
    out = two_colors(light, "#020A03", "#E6FFE0", s.color)
    out = screen(out, cv2.convertScaleAbs(soft(out, 0.02 * unit(p)), alpha=0.3))
    return corners_dark(times(out, lines(*p.shape[:2], 190, 0.22)), 0.95)


@effect("security", "Security camera", "glitch", "A grey picture with the time and a name", whole=True, long=4.0, mixes=True, text=("CAM 01", "Name"), amount=(0.4, "Noise"), words="cctv surveillance")
def security(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    light = cv2.addWeighted(grey(squares(p, max(1.0, side / 300), True)), 0.86, specks(p, s.seed, int(n.at * 12), 280), 0.2 * s.amount, 14 - 25 * s.amount)
    out = times(two_colors(light, "#0A0F0D", "#DDE7E0"), lines(high, wide, 160, 0.3))
    seconds = int(n.at)

    def write(q):
        q.setFont(font("Consolas", side * 0.045, True))
        q.setPen("#F2F5F2")
        edge = side * 0.05
        q.drawText(round(edge), round(edge + side * 0.03), s.text or "CAM 01")
        q.drawText(round(edge), round(high - edge), f"{2 + seconds // 3600:02}:{seconds // 60 % 60 + 14:02}:{seconds % 60:02}")
        if n.at % 1 < 0.6:
            q.setPen("#FF4B3E")
            q.drawText(round(wide - edge - side * 0.12), round(edge + side * 0.03), "REC")

    return corners_dark(laid(out, sheet(wide, high, write)), 0.5)


RAIN = "ｱｲｳｴｵｶｷｸｹｺｻｼｽｾｿﾀﾁﾂﾃﾄﾅﾆﾇﾈﾉﾊﾋﾌﾍﾎ0123456789<>*+=:"


@effect("code", "Code rain", "glitch", "Glowing signs fall down over a dark picture", long=3.0, strength=0.8, color="#3CFF74", size=(0.4, "Size of the signs"), speed=0.5, amount=(0.6, "How many"), words="matrix hacker green letters falling")
def code(p, s, n):
    rows, columns, tall, across, whole = as_page(p, between(0.022, 0.075, s.size), 0.72)
    letters = marks(RAIN, "MS Gothic", across, tall)
    turn = dice(s.seed)
    which = turn.integers(0, len(RAIN), (rows, columns))
    fresh = dice(s.seed, int(n.at * 8), 3)
    which = np.where(fresh.random((rows, columns)) < 0.06, fresh.integers(0, len(RAIN), (rows, columns)), which)
    tail = turn.uniform(8, 22, columns)
    head = (turn.uniform(0, 1, columns) * (rows + tail) + n.at * pace(5, 34, s.speed) * turn.uniform(0.6, 1.4, columns)) % (rows + tail)
    behind = head - np.arange(rows)[:, None]
    glow = np.where(behind >= 0, np.clip(1 - behind / tail, 0, 1) ** 1.2, 0) * (turn.random(columns) < between(0.15, 1, s.amount))
    signs, page = letters[which].transpose(0, 2, 1, 3).reshape(rows * tall, columns * across), (columns * across, rows * tall)
    big = cv2.resize((glow * 255).astype(np.uint8), page, interpolation=cv2.INTER_NEAREST)
    first = cv2.resize(((behind >= 0) & (behind < 1) & (glow > 0)).astype(np.uint8) * 200, page, interpolation=cv2.INTER_NEAREST)
    rain, head_ = (whole(cv2.multiply(signs, part, scale=1 / 255)) for part in (big, first))
    light = cv2.add(painted(rain, s.color), three(head_))
    light = cv2.add(light, cv2.convertScaleAbs(soft(light, tall * 0.35), alpha=0.9))
    under = cv2.convertScaleAbs(mix(p, painted(grey(p), s.color), 0.55 * s.strength), alpha=1 - 0.62 * s.strength)
    return screen(under, cv2.convertScaleAbs(light, alpha=min(1.0, 1.2 * s.strength)))


@effect("blocks", "Broken blocks", "glitch", "Squares show the wrong part of the picture", long=0.8, strength=0.5, size=(0.45, "Size of the blocks"), speed=0.5, words="datamosh compression corrupt")
def blocks(p, s, n):
    side, (high, wide), turn = unit(p), p.shape[:2], dice(s.seed, int(n.at * pace(4, 16, s.speed)))
    size, out = max(4, round(side * between(0.03, 0.16, s.size))), p.copy()
    for _ in range(round(between(2, 46, s.strength))):
        across = size * int(turn.integers(1, 5))
        x, y = int(turn.integers(0, max(1, wide - across)) // size * size), int(turn.integers(0, max(1, high - size)) // size * size)
        a, b = min(max(0, x + int(turn.integers(-4, 5)) * size), wide - across), min(max(0, y + int(turn.integers(-3, 4)) * size), high - size)
        part = p[b : b + size, a : a + across] if across <= wide else p[b : b + size, :]
        if turn.random() < 0.3:
            part = np.roll(part, int(turn.integers(1, 3)), axis=2)
        out[y : y + size, x : x + part.shape[1]] = part[: high - y]
    return out


@effect("lines", "Scan lines", "glitch", "Fine dark lines over the picture", whole=True, long=4.0, strength=0.5, size=(0.4, "Distance"), speed=(0.0, "Movement"), words="interlace monitor screen")
def scan_lines(p, s, n):
    many = pace(300, 40, s.size)
    mask = lines(*p.shape[:2], many, 0.85 * s.strength)
    if s.speed:
        mask = np.roll(mask, round(n.at * pace(0.5, 9, s.speed) * unit(p) / many * 4), axis=0)
    return times(p, mask)


@effect("ghost", "Ghost picture", "glitch", "A pale copy in two colors stands beside it", long=2.0, strength=0.5, color="#FF3B6B", color2=("#21D4FD", "Color of the other copy"), size=(0.35, "Distance"), speed=0.4, words="duplicate neon 3d anaglyph")
def ghost(p, s, n):
    far = between(0.01, 0.14, s.size) * unit(p) * (0.75 + 0.25 * wobble(n.at, pace(0.3, 4, s.speed), s.seed))
    light = grey(p)
    out = cv2.convertScaleAbs(p, alpha=1 - 0.25 * s.strength)
    for x, color in ((-far, s.color), (far, s.color2)):
        out = screen(out, cv2.convertScaleAbs(painted(shifted(light, x, 0), color), alpha=0.75 * s.strength))
    return out


