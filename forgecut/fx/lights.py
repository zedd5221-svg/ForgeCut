"""Light: flashes, glows, sunbeams and lamps."""

import math

import cv2
import numpy as np

from .kinds import FLASHING, effect
from .tools import (
    as_mask, around, bgr, between, clouds, coarse, contrast, dice, grey, inked, masked, mix, pace, painted, screen, shifted, smooth, soft, solid, spot, streaked, three, times, tint, unit, view, wobble,
)  # fmt: skip


@effect("flash", "Flash", "light", "One bright flash that fades away", long=0.5, strength=0.9, color="#FFFFFF", speed=(0.5, "How quickly it fades"), words="white camera photo beat")
def flash(p, s, n):
    much = s.strength * math.exp(-n.at * pace(2.5, 16, s.speed)) * min(1, n.left * 12)
    return tint(cv2.convertScaleAbs(p, alpha=1 + 0.8 * much), s.color, min(1, much))


@effect("strobe", "Strobe", "light", "Flashes again and again, like in a club", long=1.5, strength=0.7, color="#FFFFFF", speed=0.35, words="flashing party disco club")
def strobe(p, s, n):
    low, high = FLASHING["strobe"]
    part = (n.at * pace(low, high, s.speed)) % 1
    return tint(p, s.color, s.strength * max(0.0, 1 - part / 0.45) ** 0.7) if part < 0.45 else p


@effect("flicker", "Flicker", "light", "The light is not steady", long=2.0, strength=0.5, speed=0.2, words="broken lamp horror candle")
def flicker(p, s, n):
    rate = pace(*FLASHING["flicker"], s.speed)
    now = n.at * rate
    a, b = (dice(s.seed, step).random() ** 1.5 for step in (int(now), int(now) + 1))
    return cv2.convertScaleAbs(p, alpha=1 - 0.85 * s.strength * between(a, b, smooth(now % 1 * 3)))


@effect("leak", "Light leak", "light", "Warm light comes in from the side", long=2.5, strength=0.7, color="#FF7A1F", color2=("#FF2E63", "Color of the edge"), speed=0.4, fades=(0.4, 0.5), words="film burn orange sun analog")
def leak(p, s, n):
    x, y = coarse(*p.shape[:2])
    rate, light = pace(0.08, 0.7, s.speed), np.zeros((*x.shape, 3), np.float32)
    for k in range(4):
        turn = dice(s.seed, k)
        side = (-1, 1)[(k + s.seed) % 2]
        px = side * (x.max() * (0.95 + 0.25 * wobble(n.at, rate, s.seed, k)))
        py = y.max() * 1.1 * wobble(n.at, rate * 0.8, s.seed, k + 9)
        wide, tall = turn.uniform(0.18, 0.42), turn.uniform(0.35, 0.9)
        glow = np.exp(-(((x - px) / wide) ** 2 + ((y - py) / tall) ** 2))
        light += glow[..., None] * np.array(bgr(s.color2 if k % 2 else s.color), np.float32) * 0.85 + (glow**4)[..., None] * 160
    return screen(p, cv2.resize(np.clip(light * s.strength, 0, 255).astype(np.uint8), p.shape[1::-1], interpolation=cv2.INTER_LINEAR))


@effect("flare", "Lens flare", "light", "A bright light in the lens", long=2.5, strength=0.8, color="#FFD9A0", x=0.75, y=0.2, size=0.5, speed=(0.3, "Movement"), fades=(0.3, 0.3), words="sun star cinematic anamorphic")
def flare(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    x = (s.x - 0.5) * wide / side + 0.12 * s.speed * wobble(n.at, 0.25, s.seed)
    y = (s.y - 0.5) * high / side + 0.05 * s.speed * wobble(n.at, 0.2, s.seed, 1)
    a, b = coarse(high, wide, 240)
    size, tone = between(0.5, 1.7, s.size), np.array(bgr(s.color), np.float32) / 255
    far = np.hypot(a - x, b - y) / size
    core = np.exp(-((far / 0.045) ** 2)) * 1.2 + np.exp(-far / 0.12) * 0.75
    streak = np.exp(-np.abs(b - y) / (0.007 * size)) * np.exp(-np.abs(a - x) / (0.55 * size)) * 0.85
    light = (core + streak)[..., None] * (tone * 0.75 + 0.25)
    for place, wide_, share in ((0.45, 0.05, 0.3), (0.75, 0.028, 0.35), (1.3, 0.1, 0.16), (1.75, 0.055, 0.26), (2.1, 0.16, 0.1)):  # reflections on the way through the middle
        off = np.hypot(a - x * (1 - place), b - y * (1 - place)) / (wide_ * size)
        hue = np.array([math.sin(place * 5), math.sin(place * 5 + 2), math.sin(place * 5 + 4)], np.float32) * 0.35 + 0.65
        light += (np.clip(1.15 - off, 0, 0.3) / 0.3 * (0.35 + 0.65 * np.clip(off, 0, 1) ** 3))[..., None] * hue * share
    return screen(p, cv2.resize(np.clip(light * 255 * s.strength, 0, 255).astype(np.uint8), (wide, high), interpolation=cv2.INTER_LINEAR))


def _bright(p: np.ndarray, from_: float) -> np.ndarray:
    return cv2.LUT(p, np.clip((np.arange(256) - from_) * 255 / max(20, 255 - from_), 0, 255).astype(np.uint8))


@effect("glow", "Glow", "light", "Bright parts shine", whole=True, long=3.0, strength=0.6, size=0.45, amount=(0.5, "How much shines"), words="bloom shine soft light")
def glow(p, s, n):
    light = soft(_bright(p, between(200, 40, s.amount)), between(0.008, 0.09, s.size) * unit(p))
    return screen(p, cv2.convertScaleAbs(light, alpha=1.25 * s.strength))


@effect("dream", "Soft dream", "light", "Soft, bright and a little pink", whole=True, long=4.0, mixes=True, strength=0.7, color=("#FFC2D8", "Tint"), size=0.5, words="romantic haze memory wedding")
def dream(p, s, n):
    hazy = soft(p, between(0.01, 0.06, s.size) * unit(p))
    out = mix(p, screen(p, cv2.convertScaleAbs(hazy, alpha=0.7)), 0.85)
    return tint(contrast(out, 0.86, 8), s.color, 0.1)


@effect("rays", "Sunbeams", "light", "Beams of light from one place", long=3.0, strength=0.7, color="#FFE7B0", x=0.7, y=0.05, size=(0.6, "Length"), amount=(0.5, "How much shines"), fades=(0.3, 0.3), words="god rays sun light shafts")
def rays(p, s, n):
    small = cv2.resize(p, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)
    light = _bright(grey(small), between(190, 60, s.amount))
    light = cv2.multiply(light, spot(three(light), s.x, s.y, 0.35, 1.1), scale=1 / 255)
    light = cv2.add(light, cv2.convertScaleAbs(spot(three(light), s.x, s.y, 0.02, 0.28), alpha=0.8))
    grain = clouds(*light.shape, s.seed, n.at * 0.25, n.at * 0.12, 5)
    light = cv2.multiply(light, as_mask(0.35 + 1.1 * grain, three(light)), scale=1 / 255)
    long = between(0.3, 1.6, s.size)
    beams = streaked(streaked(light, s.x, s.y, long, steps=5), s.x, s.y, long * 0.5, steps=4)
    return screen(p, cv2.convertScaleAbs(painted(cv2.resize(beams, p.shape[1::-1]), s.color), alpha=2.1 * s.strength))


def edges(p: np.ndarray, fine: float = 1.0) -> np.ndarray:
    """Bright where the picture changes."""
    wide = max(0.6, unit(p) / 480 * fine)
    light = cv2.GaussianBlur(grey(p), (0, 0), wide)
    much = 0.44 * wide / fine  # a large picture changes more slowly from pixel to pixel
    x, y = (cv2.convertScaleAbs(cv2.Sobel(light, cv2.CV_16S, a, 1 - a, ksize=3), alpha=much) for a in (1, 0))
    return cv2.add(x, y)


@effect("neon", "Neon lines", "light", "Every edge becomes a neon tube", long=2.0, mixes=True, strength=0.9, color="#FF2FD0", color2="#27E1FF", amount=(0.7, "Darkness"), size=(0.4, "Glow"), speed=(0.4, "Movement"), words="edge glow outline cyberpunk")
def neon(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    found = _bright(cv2.convertScaleAbs(edges(p, 1.3), alpha=2.6), 40)
    x, y = coarse(high, wide)
    part = as_mask(0.5 + 0.5 * np.sin((x + y) * 2.6 + n.at * pace(0.4, 6, s.speed) + s.seed), p)
    tone = masked(solid(p, s.color), solid(p, s.color2), part)
    tubes = times(tone, found)
    light = cv2.add(tubes, cv2.convertScaleAbs(soft(tubes, between(0.006, 0.04, s.size) * side), alpha=1.7))
    light = cv2.add(light, three(cv2.convertScaleAbs(_bright(found, 150), alpha=0.5)))
    return screen(cv2.convertScaleAbs(p, alpha=1 - 0.95 * s.amount), light)


@effect("bokeh", "Bokeh lights", "light", "Round soft lights float past", whole=True, long=4.0, strength=0.6, color="#FFD27A", color2="#FF8FB8", size=0.45, amount=0.45, speed=0.35, fades=(0.4, 0.4), words="circles blur christmas lamps romantic")
def bokeh(p, s, n):
    small = np.zeros((max(2, p.shape[0] // 2), max(2, p.shape[1] // 2), 3), np.uint8)
    side, (high, wide), turn = unit(small), small.shape[:2], dice(s.seed)
    rate = pace(0.02, 0.35, s.speed)
    for k in range(round(between(6, 46, s.amount))):
        x, y, near, blink, pick = turn.random(5)
        radius = side * between(0.02, 0.15, s.size) * (0.4 + near)
        x = (x + rate * (0.3 + near) * n.at * 0.35 + 0.02 * math.sin(n.at + k)) % 1.2 - 0.1
        y = (y - rate * (0.3 + near) * n.at) % 1.3 - 0.15
        light = (0.35 + 0.65 * (0.5 + 0.5 * math.sin(n.at * (0.6 + blink) + blink * 9)) ** 2) * (0.75 - 0.35 * near)
        color = [c * light for c in bgr(s.color if pick < 0.6 else s.color2)]
        layer = small[max(0, int(y * high - radius) - 3) : int(y * high + radius) + 4, max(0, int(x * wide - radius) - 3) : int(x * wide + radius) + 4]
        if not layer.size:
            continue
        disc = np.zeros_like(layer)
        middle = round((x * wide - max(0, int(x * wide - radius) - 3)) * 16), round((y * high - max(0, int(y * high - radius) - 3)) * 16)
        cv2.circle(disc, middle, round(radius * 16), [c * 0.55 for c in color], -1, cv2.LINE_AA, 4)
        cv2.circle(disc, middle, round(radius * 16), color, max(1, round(radius * 0.1)), cv2.LINE_AA, 4)
        layer[...] = cv2.add(layer, disc)
    light = cv2.resize(cv2.GaussianBlur(small, (0, 0), max(0.5, side / 260)), p.shape[1::-1])
    return screen(p, cv2.convertScaleAbs(light, alpha=1.3 * s.strength))


@effect("sparkle", "Sparkles", "light", "Little stars twinkle", long=3.0, strength=0.9, color="#FFF6D0", size=0.4, amount=0.45, speed=0.5, words="glitter twinkle magic shine beauty")
def sparkle(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    light, rate = np.zeros((high, wide), np.uint8), pace(0.5, 2.6, s.speed)
    for k in range(round(between(4, 60, s.amount))):
        first = dice(s.seed, k)
        now = n.at * rate * first.uniform(0.7, 1.3) + first.random()
        turn = dice(s.seed, k * 997 + int(now), 5)
        shine = math.sin(math.pi * (now % 1)) ** 2
        x, y, long = turn.random() * wide, turn.random() * high, side * between(0.02, 0.12, s.size) * turn.uniform(0.4, 1.1) * shine
        if long < 1:
            continue
        for turned, reach in ((0, 1.0), (math.pi / 2, 1.0), (math.pi / 4, 0.4), (-math.pi / 4, 0.4)):
            a, b = math.cos(turned) * long * reach, math.sin(turned) * long * reach
            thin = max(0.6, long * 0.055)
            c, d = -b / (long * reach) * thin, a / (long * reach) * thin
            points = np.array([[x + a, y + b], [x + c, y + d], [x - a, y - b], [x - c, y - d]])
            cv2.fillConvexPoly(light, np.round(points * 16).astype(np.int32), 255 * min(1, shine * 1.4), cv2.LINE_AA, 4)
        cv2.circle(light, (round(x * 16), round(y * 16)), round(max(1, long * 0.13) * 16), 255 * shine, -1, cv2.LINE_AA, 4)
    halo = soft(light, side * 0.012)
    shown = cv2.add(three(light), cv2.convertScaleAbs(painted(halo, s.color), alpha=2.4))
    return screen(p, cv2.convertScaleAbs(shown, alpha=s.strength))


@effect("prism", "Prism", "light", "Rainbow light and copies, like through glass", long=2.5, strength=0.6, angle=20.0, speed=(0.4, "Movement"), size=(0.4, "Distance of the copies"), fades=(0.2, 0.2), words="rainbow crystal refraction kaleidoscope")
def prism(p, s, n):
    side, turn = unit(p), math.radians(s.angle)
    far = between(0.03, 0.28, s.size) * side * (1 + 0.2 * wobble(n.at, pace(0.15, 2, s.speed), s.seed))
    out = p
    for k, way in enumerate((1, -1)):
        ghosted = shifted(p, math.cos(turn) * far * way, math.sin(turn) * far * way)
        x, y = coarse(*p.shape[:2])
        edge = as_mask(np.clip(((x * math.cos(turn) + y * math.sin(turn)) * way + 0.1) / 0.5, 0, 1) * 0.75 * s.strength, p)
        out = masked(out, screen(cv2.convertScaleAbs(out, alpha=0.8), cv2.convertScaleAbs(ghosted, alpha=0.75)), edge)
    x, y = coarse(*p.shape[:2])
    along = (x * math.cos(turn) + y * math.sin(turn)) * 0.9 + n.at * pace(0.03, 0.5, s.speed)
    hue = ((along % 1) * 179).astype(np.uint8)
    band = np.clip(np.sin(along * 2 * math.pi) * 0.7 + 0.3, 0, 1) * 150 * s.strength
    rainbow = cv2.cvtColor(cv2.merge([hue, np.full_like(hue, 190), band.astype(np.uint8)]), cv2.COLOR_HSV2BGR)
    return screen(out, cv2.resize(rainbow, p.shape[1::-1], interpolation=cv2.INTER_LINEAR))


@effect("spotlight", "Spotlight", "light", "One bright place, and dark around it", long=2.5, strength=0.8, x=0.5, y=0.4, size=0.4, amount=(0.4, "Soft edge"), color=("#000000", "Color around it"), fades=(0.25, 0.25), words="focus dark circle attention highlight")
def spotlight(p, s, n):
    light = spot(p, s.x, s.y, between(0.08, 0.7, s.size), between(0.02, 0.6, s.amount))
    return masked(tint(p, s.color, 0.92 * s.strength), p, light)


@effect("lightning", "Lightning", "light", "A bolt and a bright sky", long=2.0, strength=0.9, color="#BFD8FF", speed=(0.4, "How often"), amount=(0.5, "Branches"), words="storm thunder electric")
def lightning(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    now = n.at * pace(0.5, 3, s.speed)
    turn, late = dice(s.seed, int(now)), now % 1 / pace(0.5, 3, s.speed)
    glow = math.exp(-late * 9) * (1 if late < 0.05 or late > 0.1 else 0.45)
    if glow < 0.02:
        return p
    light = np.zeros((high, wide), np.uint8)

    def bolt(x, y, to_x, to_y, thick, deep):
        points = [np.array([x, y]), np.array([to_x, to_y])]
        far = np.hypot(to_x - x, to_y - y) * 0.16
        for _ in range(6):
            new = [points[0]]
            for a, b in zip(points, points[1:]):
                new += [(a + b) / 2 + turn.normal(0, 0.5, 2) * far, b]
            points, far = new, far * 0.55
        cv2.polylines(light, [np.round(np.array(points) * 16).astype(np.int32)], False, 255, max(1, round(thick)), cv2.LINE_AA, 4)
        for _ in range(round(deep * between(1, 6, s.amount))):
            a = points[int(turn.integers(8, len(points) - 4))]
            bolt(*a, a[0] + turn.normal(0, 0.3) * side, a[1] + turn.uniform(0.12, 0.4) * side, thick * 0.5, 0)

    x = turn.uniform(0.2, 0.8) * wide
    bolt(x, -0.02 * high, x + turn.normal(0, 0.2) * wide, turn.uniform(0.55, 0.95) * high, side * 0.011, 1)
    shine = cv2.add(three(light), cv2.add(cv2.convertScaleAbs(painted(soft(light, side * 0.014), s.color), alpha=2.2), cv2.convertScaleAbs(painted(soft(light, side * 0.07), s.color), alpha=2.4)))
    under = cv2.convertScaleAbs(tint(p, s.color, 0.16 * glow * s.strength), alpha=1 + 0.55 * glow * s.strength)
    return screen(under, cv2.convertScaleAbs(shine, alpha=min(1, glow * 1.5) * s.strength))


@effect("disco", "Disco lights", "light", "Colored beams sweep around", long=3.0, strength=0.6, speed=0.5, amount=(0.5, "Colors"), words="party club dance concert")
def disco(p, s, n):
    x, y = coarse(*p.shape[:2])
    light, rate = np.zeros((*x.shape, 3), np.float32), pace(0.15, 1.6, s.speed)
    for k in range(round(between(2, 7, s.amount))):
        turn = dice(s.seed, k)
        px, lean = x.min() + (k + 0.5) / round(between(2, 7, s.amount)) * 2 * x.max(), 0.8 * wobble(n.at, rate, s.seed, k)
        down = y - y.min()
        off = np.abs(x - px - down * lean) / (0.035 + down * 0.17)
        hue = np.uint8([[[(turn.random() * 179 + n.at * rate * 24) % 179, 215, 255]]])
        light += (np.exp(-(off**2)) * np.exp(-down * 0.55))[..., None] * cv2.cvtColor(hue, cv2.COLOR_HSV2BGR)[0, 0].astype(np.float32)
    lit = cv2.resize(np.clip(light * 1.05 * s.strength, 0, 255).astype(np.uint8), p.shape[1::-1], interpolation=cv2.INTER_LINEAR)
    return screen(cv2.convertScaleAbs(p, alpha=1 - 0.35 * s.strength), lit)


@effect("siren", "Siren", "light", "Red and blue light take turns", long=2.0, strength=0.7, color="#FF1F2F", color2="#1F4BFF", speed=0.4, words="police red blue alarm emergency")
def siren(p, s, n):
    x, _ = coarse(*p.shape[:2])
    x, turn = x / x.max(), n.at * pace(*FLASHING["siren"], s.speed) * 2 * math.pi
    out = cv2.convertScaleAbs(p, alpha=1 - 0.4 * s.strength)
    for way, color, wave in ((-1, s.color, math.sin(turn)), (1, s.color2, -math.sin(turn))):
        out = screen(out, painted(as_mask(np.clip(0.62 + way * x * 0.62, 0, 1) ** 1.6 * max(0.0, wave) ** 0.7 * s.strength, p), color))
    return out


@effect("shine", "Shine", "light", "A band of light glides over it", long=1.4, strength=0.7, color="#FFFFFF", angle=25.0, speed=0.45, size=(0.35, "Width"), words="gloss sweep reflection logo")
def shine(p, s, n):
    x, y = coarse(*p.shape[:2], 200)
    turn = math.radians(s.angle)
    along = x * math.cos(turn) + y * math.sin(turn)
    reach, wide = np.abs(along).max(), between(0.04, 0.35, s.size)
    now = (n.at * pace(0.4, 2.2, s.speed)) % 1.35
    band = np.exp(-(((along + (reach + wide * 2) * (1 - 2 * now)) / wide) ** 2))
    return screen(cv2.convertScaleAbs(p, alpha=1), painted(as_mask(band * 0.9 * s.strength, p), s.color))


@effect("candle", "Warm light", "light", "Like by a fire: warm, and never still", whole=True, long=4.0, strength=0.6, color="#FF9A3D", speed=0.4, x=0.5, y=0.75, words="fire candle cozy campfire")
def candle(p, s, n):
    beat = 0.8 + 0.2 * wobble(n.at, pace(1.0, 6, s.speed), s.seed)
    light = as_mask(np.clip(1.15 - around(p, s.x, s.y) * 0.75, 0, 1) * beat, p)
    dark = cv2.convertScaleAbs(p, alpha=1 - 0.5 * s.strength)
    lit = screen(p, cv2.convertScaleAbs(painted(grey(p), s.color), alpha=0.55 * s.strength))
    return inked(masked(dark, lit, light), light, s.color, 0.12 * s.strength)


@effect("burst", "Light burst", "light", "Light shoots out of one place", long=0.9, strength=0.9, color="#FFF3D6", x=0.5, y=0.45, speed=0.5, words="explosion beat drop zoom impact")
def burst(p, s, n):
    much = s.strength * math.exp(-n.at * pace(2, 9, s.speed))
    out = streaked(_bright(p, 60), s.x, s.y, 0.9 * much, steps=5)
    out = screen(view(p, 1 + 0.12 * much, middle=(s.x, s.y)), cv2.convertScaleAbs(out, alpha=1.5 * much))
    return screen(out, painted(cv2.convertScaleAbs(spot(p, s.x, s.y, 0.05, 0.75), alpha=0.9 * much), s.color))
