"""More light, color and shadow, as in a studio program."""

import math
from functools import lru_cache

import cv2
import numpy as np

from ..render.motion import small_size
from .keying import stays, without_spill
from .kinds import effect
from .tools import as_mask, bent, between, bgr, byte, clouds, coarse, contrast, dice, dragged, grey, grid, inked, masked, mix, pace, painted, saturated, screen, soft, solid, three, times, tint, unit


def _bright(p: np.ndarray, above: float) -> np.ndarray:
    """Only the bright parts, in their own colors."""
    steps = np.clip((np.arange(256) - above) / max(1.0, 255 - above) * 1.5, 0, 1) * 255
    return times(p, cv2.LUT(p.max(axis=2), steps.astype(np.uint8)))


MOST_LAMPS = 60


def _lamps(p: np.ndarray, above: float) -> np.ndarray:
    """A dot for every small bright place, such as a lamp or a glint, as strong as it is large and bright. A white shirt is none."""
    light, side = p.max(axis=2), unit(p)
    many, _, facts, middles = cv2.connectedComponentsWithStats(cv2.threshold(light, above, 255, cv2.THRESH_BINARY)[1], connectivity=8)
    dots, found = np.zeros(light.shape, np.float32), []
    for k in range(1, many):
        x, y, wide, high, area = facts[k]
        size = math.sqrt(area / math.pi) / side
        strong = min(1.0, size / 0.012) * min(1.0, max(0.0, (0.09 - size) / 0.03))
        if strong > 0.02:
            bright = (float(light[y : y + high, x : x + wide].max()) - above) / max(1.0, 255 - above)
            found.append((strong * min(1.0, 0.3 + bright), middles[k]))
    for strong, (x, y) in sorted(found, key=lambda one: -one[0])[:MOST_LAMPS]:
        cv2.circle(dots, (round(x * 16), round(y * 16)), 16, strong, -1, cv2.LINE_8, 4)
    return dots


def _ray(dots: np.ndarray, angle: float, long: float) -> np.ndarray:
    """A thin line through every dot, that gets weaker to its ends."""
    return sum(dragged(dots, angle, max(2.0, long * part)) * (max(2.0, long * part) / 2.4 * share) for part, share in ((1.0, 0.3), (0.5, 0.35), (0.2, 0.5)))


def _half(p: np.ndarray, most: int = 420) -> np.ndarray:
    """A smaller picture, for light that is soft anyway."""
    by = max(1.0, unit(p) / most)
    return cv2.resize(p, (max(2, round(p.shape[1] / by)), max(2, round(p.shape[0] / by))), interpolation=cv2.INTER_AREA) if by > 1 else p


def _large(small: np.ndarray, like: np.ndarray) -> np.ndarray:
    return cv2.resize(small, like.shape[1::-1], interpolation=cv2.INTER_LINEAR)


# Light


@effect("light_burst", "Light rays", "light", "The bright parts of the picture throw rays", long=3.0, strength=0.6, x=0.5, y=0.35, size=(0.5, "Length of the rays"), amount=(0.45, "How bright it must be"), color=("#FFFFFF", "Color"), speed=(0.25, "Movement"), fades=(0.3, 0.3), words="cc light burst volumetric shine god radial")
def light_burst(p, s, n):
    small = _half(p, 300)
    x, y = s.x + 0.06 * math.sin(n.at * pace(0.2, 3, s.speed)) * min(1, 4 * s.speed), s.y
    light = _bright(small, between(40, 225, s.amount))
    middle, reach = (x * small.shape[1], y * small.shape[0]), between(0.15, 1.6, s.size)
    for step in range(6):  # every time twice as far
        part = reach * 0.5 ** (6 - step)
        moved = cv2.warpAffine(light, cv2.getRotationMatrix2D(middle, 0, 1 + part), small.shape[1::-1], flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_CONSTANT)
        light = cv2.max(cv2.convertScaleAbs(light, alpha=0.94), cv2.addWeighted(light, 0.45, moved, 0.62, 0))
    return screen(p, cv2.convertScaleAbs(_large(times(light, solid(light, s.color)), p), alpha=1.25 * s.strength))


@effect("star_glow", "Star glow", "light", "Bright points shine like stars", whole=True, long=3.0, strength=0.6, size=(0.45, "Length of the points"), amount=(0.6, "How bright it must be"), angle=(45.0, "Turned"), color=("#BFE0FF", "Color of the points"), speed=(0.2, "Twinkle"), words="starglow glint sparkle cross glow diffusion")
def star_glow(p, s, n):
    small = _half(p, 230)
    dots = _lamps(small, between(110, 248, s.amount))
    long, beat = between(0.1, 0.9, s.size) * unit(small), 1 + 0.35 * math.sin(n.at * pace(1, 14, s.speed)) * min(1, 4 * s.speed)
    rays = sum(_ray(dots, s.angle + 45 * k, long * beat * (1 if k % 2 == 0 else 0.4)) * (1 if k % 2 == 0 else 0.7) for k in range(4))
    core = cv2.GaussianBlur(dots, (0, 0), 0.018 * unit(small)) * 14
    line, middle = (cv2.convertScaleAbs(q, alpha=255) for q in (rays + core, rays * rays * 0.6 + core))
    glow = cv2.add(painted(line, s.color), three(cv2.convertScaleAbs(middle, alpha=0.6)))
    return screen(p, cv2.convertScaleAbs(_large(glow, p), alpha=1.6 * s.strength))


@effect("anamorphic", "Movie light streaks", "light", "Every lamp draws a long thin line, like in big movies", whole=True, long=3.0, strength=0.6, size=(0.6, "Length of the lines"), amount=(0.65, "How bright it must be"), color=("#5FA8FF", "Color of the lines"), angle=(0.0, "Direction"), words="anamorphic lens flare streak blue horizontal cinema")
def anamorphic(p, s, n):
    small = _half(p, 320)
    dots = _lamps(small, between(110, 250, s.amount))
    rays = _ray(dots, s.angle, between(0.3, 2.6, s.size) * unit(small)) * 1.3
    line = cv2.convertScaleAbs(rays, alpha=255)
    glow = cv2.add(painted(line, s.color), three(cv2.convertScaleAbs(rays * rays, alpha=150)))
    glow = cv2.add(glow, cv2.convertScaleAbs(cv2.GaussianBlur(painted(line, s.color), (0, 0), 0.012 * unit(small)), alpha=1.6))
    return screen(p, cv2.convertScaleAbs(_large(glow, p), alpha=1.6 * s.strength))


@effect("energy_line", "Energy beam", "light", "A burning beam of light across the picture", long=2.0, strength=1.0, color="#29B6FF", size=(0.4, "Thickness"), amount=(0.5, "How wild"), angle=0.0, x=0.5, y=0.5, speed=0.5, fades=(0.12, 0.2), words="saber laser sword beam electric plasma line")
def energy_line(p, s, n):
    small = _half(p, 360)
    side, (high, wide) = unit(small), small.shape[:2]
    turn = math.radians(s.angle)
    way, at = np.array([math.cos(turn), math.sin(turn)]), np.array([s.x * wide, s.y * high])
    long, steps = math.hypot(high, wide) * min(1.0, n.at / 0.18 + 0.02), 90  # it shoots out of its middle
    t = np.linspace(-1, 1, steps)
    now, core = n.at * pace(1, 14, s.speed), np.zeros((high, wide), np.uint8)
    thick = max(1.0, between(0.004, 0.05, s.size) * side)
    for k in range(3):  # one straight beam, and two that dance around it
        turns = dice(s.seed, k, 61).uniform(0, 6.28, 4)
        sway = sum(math.pow(0.6, j) * np.sin(t * (9 + 8 * j) * (1 + 0.3 * k) + now * (1 + 0.4 * j) * (1 if (j + k) % 2 else -1) + turns[j]) for j in range(4))
        off = sway * between(0, 0.05, s.amount) * side * (0.35 if k == 0 else 1.0)
        points = at + np.outer(t * long, way) + np.outer(off, (-way[1], way[0]))
        cv2.polylines(core, [np.round(points * 16).astype(np.int32)], False, 255 if k == 0 else 150, max(1, round(thick if k == 0 else thick * 0.35)), cv2.LINE_AA, 4)
    light = np.zeros((high, wide, 3), np.float32)
    for wide_, share in ((0.6, 1.1), (2.0, 1.4), (6.0, 1.5), (16.0, 1.1)):
        light += painted(soft(core, thick * wide_), s.color).astype(np.float32) * share
    beat = 0.92 + 0.08 * math.sin(now * 5)
    done = cv2.add(np.clip(light * beat, 0, 255).astype(np.uint8), three(soft(core, max(0.5, thick * 0.25))))
    return screen(p, cv2.convertScaleAbs(_large(done, p), alpha=float(s.strength)))


@effect("radio_waves", "Radio waves", "light", "Rings of light spread from one place", long=3.0, strength=0.9, color="#4FE3FF", x=0.5, y=0.5, amount=(0.4, "How many"), size=(0.35, "Thickness"), speed=0.4, shape=("ring", "Shape", {"ring": "Rings", "square": "Squares", "hexagon": "Six sides", "star": "Stars"}), fades=(0.15, 0.3), words="radio waves rings pulse sonar signal circle")
def radio_waves(p, s, n):
    high, wide = p.shape[:2]
    out, side = np.zeros((high, wide), np.uint8), unit(p)
    fast, gap = pace(0.15, 1.6, s.speed), between(0.7, 0.1, s.amount)
    far = math.hypot(max(s.x, 1 - s.x) * wide, max(s.y, 1 - s.y) * high) / side
    middle = np.array([s.x * wide, s.y * high])
    corners = {"ring": 120, "square": 4, "hexagon": 6, "star": 10}.get(s.shape, 120)
    t = np.arange(corners) / corners * 2 * math.pi - math.pi / (4 if s.shape == "square" else 2)
    form = np.stack([np.cos(t), np.sin(t)], axis=-1) * (np.where(np.arange(corners) % 2, 0.5, 1.0)[:, None] if s.shape == "star" else 1)
    first = n.at * fast
    for k in range(math.ceil(min(first, far + gap) / gap) + 1):
        reach = first - k * gap
        if not 0.004 < reach < far * 1.8:
            continue
        there = min(1.0, reach / 0.06) * max(0.0, 1 - reach / (far * 1.25)) ** 0.7
        thick = max(1, round(between(0.003, 0.04, s.size) * side * (0.4 + 0.6 * min(1, reach * 2))))
        cv2.polylines(out, [np.round((middle + form * reach * side) * 16).astype(np.int32)], True, int(255 * there), thick, cv2.LINE_AA, 4)
    light = painted(out, s.color)
    light = cv2.add(light, cv2.convertScaleAbs(_large(soft(_half(light), 0.014 * min(420, side)), p), alpha=1.3))
    return screen(p, cv2.convertScaleAbs(light, alpha=float(s.strength)))


@effect("star_flight", "Rushing stars", "light", "Stars rush towards you, like in a spaceship", long=3.0, strength=0.9, color="#DCE8FF", amount=0.5, speed=0.5, size=(0.4, "Size"), x=0.5, y=0.5, color2=("#050714", "Darkness between them"), fades=(0.3, 0.3), words="cc star burst warp space hyperspace starfield")
def star_flight(p, s, n):
    small = _half(p, 540)
    (high, wide), side = small.shape[:2], unit(small)
    many, fast = round(pace(60, 900, s.amount)), pace(0.06, 1.6, s.speed)
    chance = dice(s.seed, 0, 71).random((many, 4))
    deep = 1 - (chance[:, 2] + n.at * fast) % 1  # 1 is far away, 0 is here
    before = np.minimum(1, deep + fast / 24)
    spread = 1.3 * np.array([wide, high]) / side
    place = (chance[:, :2] - 0.5) * spread
    a, b = (place / np.maximum(0.03, d)[:, None] * 0.35 * side + np.array([s.x * wide, s.y * high]) for d in (deep, before))
    out = np.zeros((high, wide), np.uint8)
    for (x, y), (u, v), d in zip(a, b, deep):
        if -wide < x < 2 * wide and -high < y < 2 * high:
            thick = max(1, round((1 - d) ** 1.5 * between(0.002, 0.018, s.size) * side + 0.4))
            cv2.line(out, (round(x * 8), round(y * 8)), (round(u * 8), round(v * 8)), int(255 * min(1.0, (1 - d) * 1.8 + 0.08)), thick, cv2.LINE_AA, 3)
    light = painted(cv2.add(out, soft(out, 0.004 * side)), s.color)
    return screen(tint(p, s.color2, 0.62 * s.strength), cv2.convertScaleAbs(_large(light, p), alpha=float(s.strength)))


# Color


@effect("change_color", "Change one color", "color", "One color of the picture becomes another", whole=True, long=4.0, strength=1.0, color=("#D8322C", "Color to change"), color2=("#1E7BFF", "Becomes this one"), size=(0.45, "How exactly"), words="change to color replace hue swap selective recolor")
def change_color(p, s, n):
    hue, much, light = cv2.split(cv2.cvtColor(p, cv2.COLOR_BGR2HSV))
    (old, old_much, _), (new, new_much, new_light) = (cv2.cvtColor(np.uint8([[bgr(c)]]), cv2.COLOR_BGR2HSV)[0, 0].astype(int) for c in (s.color, s.color2))
    away = np.abs((np.arange(256) - old + 90) % 180 - 90)
    keep = cv2.LUT(hue, (np.clip((between(5, 32, s.size) - away) / 7, 0, 1) * 255).astype(np.uint8))
    keep = cv2.multiply(keep, cv2.LUT(much, (np.clip((np.arange(256) - 45) / 45, 0, 1) * 255).astype(np.uint8)), scale=1 / 255)
    turned = cv2.LUT(hue, ((np.arange(256) + new - old) % 180).astype(np.uint8))
    share = min(2.5, (new_much + 8) / max(60, old_much))
    out = cv2.merge([turned, cv2.convertScaleAbs(much, alpha=share), cv2.convertScaleAbs(light, alpha=between(0.5, 1.12, new_light / 255))])
    keep = cv2.GaussianBlur(keep, (0, 0), max(0.6, unit(p) / 500))
    return masked(p, cv2.cvtColor(out, cv2.COLOR_HSV2BGR), cv2.convertScaleAbs(keep, alpha=float(s.strength)))


@effect("three_colors", "Three colors", "color", "Dark, middle and bright parts each get a color", long=3.0, mixes=True, strength=0.85, color=("#14213D", "Dark parts"), color2=("#E4572E", "Middle"), color3=("#FFF1C9", "Bright parts"), amount=(0.5, "Where the middle is"), words="tritone gradient map colorama duotone")
def three_colors(p, s, n):
    middle, at = between(50, 205, s.amount), np.arange(256)
    ramp = np.stack([np.interp(at, [0, middle, 255], [c[k] for c in (bgr(s.color), bgr(s.color2), bgr(s.color3))]) for k in range(3)], axis=-1)
    return cv2.LUT(three(contrast(grey(p), 1.12)), ramp.round().astype(np.uint8).reshape(256, 1, 3))


@effect("moving_colors", "Colors that wander", "color", "Three soft clouds of color drift over the picture", whole=True, long=4.0, strength=0.55, color=("#FF3D81", "Color"), color2="#2F6BFF", color3="#FFC53D", speed=0.35, size=(0.5, "Size of the clouds"), words="four color gradient mesh aurora overlay wash")
def moving_colors(p, s, n):
    x, y = coarse(*p.shape[:2], 64)
    now, reach = n.at * pace(0.1, 2.4, s.speed), between(0.25, 0.9, s.size)
    tone, weight = np.zeros((*x.shape, 3), np.float32), np.full(x.shape, 0.05, np.float32)
    for k, color in enumerate((s.color, s.color2, s.color3)):
        a, b, c = dice(s.seed, k, 83).uniform(0, 6.28, 3)
        far = np.hypot(x - 0.62 * math.sin(now * (0.9 + 0.2 * k) + a), y - 0.5 * math.cos(now * (0.7 + 0.25 * k) + b))
        share = np.exp(-((far / reach) ** 2)) * (1 + 0.2 * math.sin(now + c))
        tone, weight = tone + share[..., None] * np.float32(bgr(color)), weight + share
    cloud = _large(np.clip(tone / np.maximum(weight, 0.05)[..., None], 0, 255).astype(np.uint8), p)
    there = as_mask(np.clip(weight, 0, 1) * 0.8 * s.strength, p)
    lit = cv2.addWeighted(screen(p, cv2.convertScaleAbs(cloud, alpha=0.75)), 0.6, cv2.multiply(p, cloud, scale=1 / 150), 0.4, 0)
    return masked(p, lit, there)


@effect("hdr", "Strong details", "color", "Every detail comes out, in the shadows and in the light", whole=True, long=4.0, strength=0.5, amount=(0.55, "Colors"), size=(0.4, "Size of the details"), words="hdr clarity shadow highlight tone mapping detail texture grunge")
def hdr(p, s, n):
    light = grey(p)
    ground = soft(light, between(0.01, 0.12, s.size) * unit(p))
    # dark places get brighter and bright ones darker, and what is fine gets stronger
    new = cv2.addWeighted(ground, 1 - 0.5 * s.strength - (1 + 1.5 * s.strength), light, 1 + 1.5 * s.strength, 64 * s.strength + 6, dtype=cv2.CV_32F)
    change = cv2.min(cv2.max(cv2.divide(new, cv2.add(light, 6.0, dtype=cv2.CV_32F)), 0.25), 3.2)
    out = cv2.multiply(p, cv2.merge([change] * 3), dtype=cv2.CV_8U)
    return saturated(out, 1 + (s.amount - 0.3) * 1.2 * s.strength)


@effect("sharp", "Sharper", "color", "Fine lines get clear", whole=True, long=4.0, strength=0.5, size=(0.3, "Size of the lines"), words="sharpen unsharp mask crisp clear")
def sharp(p, s, n):
    return cv2.addWeighted(p, 1 + 2.4 * s.strength, soft(p, max(0.5, between(0.0012, 0.012, s.size) * unit(p))), -2.4 * s.strength, 0)


# Lens and blur


@effect("fringe", "Color edges of a lens", "lens", "Red and blue run apart towards the corners", whole=True, long=3.0, strength=0.5, x=0.5, y=0.5, amount=(0.2, "Bend"), speed=(0.0, "Beats"), words="chromatic aberration optics compensation rgb fringe barrel lens")
def fringe(p, s, n):
    x, y = coarse(*p.shape[:2])
    x, y = x - (s.x - 0.5) * p.shape[1] / unit(p), y - (s.y - 0.5) * p.shape[0] / unit(p)
    far = x * x + y * y
    beat = 1 if not s.speed else 0.55 + 0.45 * abs(math.sin(n.at * pace(1, 14, s.speed)))
    much, bow = 0.085 * s.strength * beat, 0.35 * s.amount
    parts = []
    for channel, way in zip(cv2.split(p), (1, 0, -1)):
        pull = -(far * (way * much + bow)) + bow * 0.2
        parts.append(bent(channel, x * pull, y * pull))
    return cv2.merge(parts)


@effect("drizzle", "Drops on water", "lens", "Drops fall on the picture and every one makes rings", long=3.5, strength=0.5, amount=(0.45, "How many"), size=(0.4, "Size of the rings"), speed=0.45, fades=(0.3, 0.3), words="cc drizzle rain pond puddle rings water")
def drizzle(p, s, n):
    x, y = coarse(*p.shape[:2], 220)
    broad, tall = p.shape[1] / unit(p), p.shape[0] / unit(p)
    life, rate = pace(2.6, 0.7, s.speed), between(1.5, 14, s.amount) * pace(0.6, 1.7, s.speed)
    a, b, light = np.zeros_like(x), np.zeros_like(x), np.zeros_like(x)
    now = n.at + life  # it already rained before
    for k in range(math.floor((now - life) * rate), math.floor(now * rate) + 1):
        age = (now - k / rate) / life
        if not 0 <= age < 1:
            continue
        u, v = dice(s.seed, k, 47).uniform(-0.5, 0.5, 2) * (broad, tall)
        dx, dy = x - u, y - v
        far, long = np.hypot(dx, dy) + 1e-4, between(0.02, 0.09, s.size)
        front = age * long * 9
        ring = np.exp(-(((far - front) / (long * 1.4)) ** 2)) * (1 - age) ** 1.3
        wave = np.sin((far - front) / long * 2 * math.pi) * ring
        a, b, light = a + dx / far * wave, b + dy / far * wave, light + wave * (dy + dx) / far
    much = 0.05 * s.strength
    out = bent(p, a * much, b * much)
    glint = as_mask(np.clip(light * 0.5 * s.strength, 0, 1), p)
    return screen(out, cv2.merge([cv2.convertScaleAbs(glint, alpha=0.7)] * 3))


@effect("trails", "Trails", "blur", "What moves leaves pale copies of itself behind", whole=True, long=4.0, strength=0.6, amount=(0.5, "How many copies"), size=(0.45, "How far apart"), color=("#FFFFFF", "Color of the copies"), motion=True, words="echo ghosting onion trail repeat movement time")
def trails(p, s, n):
    if n.motion is None:
        return p
    high, wide = p.shape[:2]
    by = wide / small_size(wide, high)[0]
    speed = cv2.magnitude(n.motion[..., 0], n.motion[..., 1])
    a, b = (cv2.resize(np.ascontiguousarray(n.motion[..., k]), (wide, high), interpolation=cv2.INTER_LINEAR) for k in range(2))
    x, y = grid(high, wide)
    many, apart = round(between(2, 7, s.amount)), between(1.2, 6, s.size) * by
    moves = _large(byte(speed, by / unit(p) / 0.006, -0.33), p)  # what stands still leaves nothing
    toned = times(times(p, solid(p, s.color)), moves) if s.color != "#FFFFFF" else times(p, moves)
    out = p
    for k in range(many, 0, -1):
        copy = cv2.remap(toned, cv2.addWeighted(x, 1, a, k * apart, 0), cv2.addWeighted(y, 1, b, k * apart, 0), cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        out = cv2.max(out, cv2.convertScaleAbs(copy, alpha=float(s.strength) * (1 - k / (many + 1.5))))
    return out if out is not p else p.copy()


# Around things


@lru_cache(maxsize=4)
def _sheet(high: int, wide: int, top: str, bottom: str) -> np.ndarray:
    share = np.linspace(0, 1, high, dtype=np.float32)[:, None, None]
    return np.repeat((np.float32(bgr(top)) * (1 - share) + np.float32(bgr(bottom)) * share).round().astype(np.uint8), wide, axis=1)


@effect("green_screen", "Green screen", "studio", "Takes one color out and puts something else behind", whole=True, long=4.0, strength=(1.0, "How much of it goes"), color=("#00B140", "Color that goes"), amount=(0.5, "How exactly"), size=(0.3, "Soft edge"), color2=("#1B2A4A", "Behind it, at the top"), color3=("#0A0F1E", "Behind it, at the bottom"), media_id=("", "Behind it: your file"), sides=False, words="keylight chroma key blue screen background remove linear color")
def green_screen(p, s, n):
    left = stays(p, s.color, s.amount, s.size)
    if s.strength < 1:
        left = cv2.convertScaleAbs(left, alpha=float(s.strength), beta=255 * (1 - s.strength))
    ground = _sheet(*p.shape[:2], s.color2, s.color3)
    if isinstance(n.film, np.ndarray):
        high, wide = p.shape[:2]
        by = max(wide / n.film.shape[1], high / n.film.shape[0])
        film = cv2.resize(n.film, (max(wide, math.ceil(n.film.shape[1] * by)), max(high, math.ceil(n.film.shape[0] * by))), interpolation=cv2.INTER_LINEAR if by > 1 else cv2.INTER_AREA)
        a, b = (film.shape[1] - wide) // 2, (film.shape[0] - high) // 2
        film = film[b : b + high, a : a + wide]
        ground = film[..., :3] if film.shape[2] == 3 else cv2.add(times(ground, cv2.bitwise_not(film[..., 3])), film[..., :3])
    return masked(ground, mix(p, without_spill(p, s.color), s.strength), left)


@effect("long_shadow", "Long shadow", "person", "The person throws a long shadow to one side", long=3.0, person=True, color=("#0A0D1C", "Color of the shadow"), angle=(35.0, "Direction"), size=(0.5, "Length"), amount=(0.2, "How soft"), strength=0.7, words="drop shadow cast flat poster depth")
def long_shadow(p, s, n):
    by = max(1.0, unit(p) / 540)
    mask = cv2.resize(n.person, (max(2, round(p.shape[1] / by)), max(2, round(p.shape[0] / by))), interpolation=cv2.INTER_AREA) if by > 1 else n.person
    turn, far, shade = math.radians(s.angle), between(0.03, 1.2, s.size) * unit(mask), mask
    step = 1.0
    while step < far:  # every time twice as long
        move = min(step, far - step + 1)
        to = np.float32([[1, 0, math.cos(turn) * move], [0, 1, math.sin(turn) * move]])
        shade, step = cv2.max(shade, cv2.warpAffine(shade, to, shade.shape[1::-1], flags=cv2.INTER_LINEAR)), step * 2
    shade = _large(soft(shade, between(0, 0.05, s.amount) * unit(mask)), p)
    return inked(p, cv2.min(shade, cv2.bitwise_not(n.person)), s.color, float(s.strength))


@effect("person_smoke", "Turns to dust", "person", "The person is blown away as dust", long=2.2, person=True, amount=(0.9, "How far"), angle=(-25.0, "Where the wind goes"), size=(0.4, "Size of the grains"), strength=(1.0, "How much is seen"), color=("#D9C7A8", "Dust"), words="disintegrate particles snap vanish wind disappear")
def person_smoke(p, s, n):
    turn, side = math.radians(s.angle), unit(p)
    x, y = coarse(*p.shape[:2], 260)
    along = x * math.cos(turn) + y * math.sin(turn)
    reach = float(np.abs(along).max())
    share = min(1.0, n.at / max(0.2, 0.85 * n.length)) * s.amount
    ground = clouds(*p.shape[:2], s.seed + 6, 0, 0, 9, 260)
    ground = cv2.resize(ground, x.shape[::-1], interpolation=cv2.INTER_LINEAR)
    # what is on the side to which the wind goes, goes first
    gone = (share * 2.6 - 0.3) * reach - (reach - along) * 0.9 + (ground - 0.5) * 0.9
    left = as_mask(1 - np.clip(gone / 0.05, 0, 1), p)
    back = cv2.resize(p, None, fx=0.25, fy=0.25, interpolation=cv2.INTER_AREA) if side > 200 else p
    hole = cv2.resize(n.person, back.shape[1::-1], interpolation=cv2.INTER_AREA)
    hole = cv2.dilate(hole, np.ones((5, 5), np.uint8))
    empty = _large(soft(cv2.inpaint(back, (hole > 40).astype(np.uint8), 3, cv2.INPAINT_TELEA), 0.012 * unit(back)), p)
    wide_hole = _large(hole, p)
    out = masked(p, masked(empty, p, cv2.min(left, n.person)), wide_hole if share > 0 else np.zeros_like(wide_hole))
    many = 2600
    luck = dice(s.seed, 0, 53).random((many, 5))
    high, wide = p.shape[:2]
    u, v = (luck[:, 0] * (wide - 1)).astype(int), (luck[:, 1] * (high - 1)).astype(int)
    row, column = np.minimum(v * x.shape[0] // high, x.shape[0] - 1), np.minimum(u * x.shape[1] // wide, x.shape[1] - 1)
    age = gone[row, column] / (1.5 * reach)  # 0 when it leaves
    on = (n.person[v, u] > 128) & (age > 0) & (age < 1)
    colors, tone = p[v, u].astype(np.float32), np.float32(bgr(s.color))
    fly = age * between(0.35, 1.0, 0.5) * side
    a = u + np.cos(turn + (luck[:, 2] - 0.5) * 1.1) * fly * (0.5 + luck[:, 3]) + np.sin(age * 9 + luck[:, 4] * 6) * 0.02 * side
    b = v + np.sin(turn + (luck[:, 2] - 0.5) * 1.1) * fly * (0.5 + luck[:, 3]) + np.cos(age * 8 + luck[:, 3] * 6) * 0.02 * side
    thick = between(0.0025, 0.016, s.size) * side * (0.5 + luck[:, 4]) * (1 - age * 0.6)
    for k in np.flatnonzero(on):
        color = colors[k] * (1 - age[k]) + tone * age[k]
        cv2.circle(out, (round(a[k] * 8), round(b[k] * 8)), max(4, round(thick[k] * 8)), tuple(float(c) for c in color), -1, cv2.LINE_AA, 3)
    return mix(p, out, float(s.strength))
