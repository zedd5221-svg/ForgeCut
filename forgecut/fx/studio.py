"""Effects as in a studio program: the picture is bent, wrapped around things, turned like a page or taken apart."""

import math
from functools import lru_cache

import cv2
import numpy as np

from .kinds import effect
from .tools import BLACK, REFLECT, as_mask, bent, between, byte, clouds, coarse, dice, dragged, grey, grid, looked_up, masked, mix, pace, put, screen, slope, smooth, soft, solid, times, unit

GOES = {"go": "Goes away", "come": "Comes back", "stay": "Stays as it is set"}  # for what can be gone more or less


def _gone(s, n) -> float:
    """How far it is now. With marks on the amount, `stay` gives exactly those."""
    if s.way == "stay":
        return s.amount
    share = smooth(n.at / max(0.15, 0.8 * n.length))
    return s.amount * (1 - share if s.way == "come" else share)


def _from(p: np.ndarray, x: float, y: float, most: int = 200) -> tuple[np.ndarray, np.ndarray]:
    """Places all over the picture, in units from this one."""
    a, b = coarse(*p.shape[:2], most)
    return a - (x - 0.5) * p.shape[1] / unit(p), b - (y - 0.5) * p.shape[0] / unit(p)


def _reach(p: np.ndarray, angle: float) -> float:
    """From the middle to the corner that is farthest in this direction, in units."""
    high, wide = p.shape[:2]
    return (abs(math.cos(angle)) * wide + abs(math.sin(angle)) * high) / unit(p) / 2


def _lit(out: np.ndarray, light: np.ndarray) -> np.ndarray:
    """Lighter where this pattern (-1 to 1) is more than 0, and darker where it is less."""
    return cv2.add(cv2.subtract(out, cv2.merge([byte(light, -1)] * 3)), cv2.merge([byte(light)] * 3))


def _white(share: np.ndarray) -> np.ndarray:
    return np.clip(share * 255, 0, 255).astype(np.uint8)


# Bent


@effect("turbulent", "Turbulent bend", "studio", "Bends everywhere in another way, and never stands still", long=3.0, strength=0.5, size=(0.5, "Size of the bends"), speed=0.35, fades=(0.3, 0.3), words="turbulent displace noise warp liquid distort flow")
def turbulent(p, s, n):
    much, many, now = 0.34 * s.strength, pace(9, 1.6, s.size), n.at * pace(0.05, 1.6, s.speed)
    x, y = (clouds(*p.shape[:2], s.seed + k * 40, now * a, now * b, many, 120) - 0.5 for k, (a, b) in enumerate(((1, 0.4), (-0.5, 1))))
    return bent(p, x * much, y * much)


WAVES = {"square": "Steps", "triangle": "Zigzag", "saw": "Saw", "jumps": "Without a pattern"}


@effect("wave_shapes", "Waves with corners", "studio", "The picture is cut into steps, zigzags or teeth", long=2.5, shape=("square", "Kind of wave", WAVES), strength=0.4, size=(0.45, "Length of the waves"), speed=0.4, angle=(0.0, "Direction"), fades=(0.2, 0.2), words="wave warp square zigzag saw distort")
def wave_shapes(p, s, n):
    turn, many = math.radians(s.angle), pace(16, 2, s.size)
    high, wide = p.shape[:2]
    a, b = -math.sin(turn), math.cos(turn)
    # the wave is the same along the whole way it moves, so one line of numbers is enough
    long = 2 * math.ceil(math.hypot(high, wide) / 2) + 2
    at = (np.arange(long, dtype=np.float32) - long / 2) / unit(p) * many + n.at * pace(0.2, 6, s.speed)
    share = at - np.floor(at)
    if s.shape == "triangle":
        wave = 1 - 4 * np.abs(share - 0.5)
    elif s.shape == "saw":
        wave = 2 * share - 1
    elif s.shape == "jumps":
        wave = dice(s.seed, 0, 5).uniform(-1, 1, 512).astype(np.float32)[np.floor(at).astype(np.int32) % 512]
    else:
        wave = np.where(share < 0.5, 1, -1)
    x, y = grid(high, wide)
    where = cv2.addWeighted(x, a, y, b, long / 2 - a * (wide / 2 - 0.5) - b * (high / 2 - 0.5))
    strip = np.repeat((wave * 0.13 * s.strength * unit(p)).astype(np.float32)[None], 2, axis=0)
    move = cv2.remap(strip, where, np.zeros_like(where), cv2.INTER_NEAREST if s.shape in ("square", "jumps") else cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    return cv2.remap(p, cv2.addWeighted(x, 1, move, math.cos(turn), 0), cv2.addWeighted(y, 1, move, math.sin(turn), 0), cv2.INTER_LINEAR, borderMode=REFLECT)


@effect("shock_wave", "Shock wave", "studio", "One ring runs through the picture, like after an explosion", long=1.0, strength=0.7, size=(0.45, "Width of the ring"), speed=0.5, x=0.5, y=0.5, color=("#FFFFFF", "Light of the ring"), words="explosion ring blast radio impact pulse")
def shock_wave(p, s, n):
    a, b = _from(p, s.x, s.y, 240)
    far, front, wide = np.hypot(a, b) + 1e-4, n.at * pace(0.7, 4, s.speed), between(0.05, 0.4, s.size)
    ring = np.exp(-(((far - front) / wide) ** 2)) * math.exp(-n.at * 0.7)
    move = np.sin((far - front) / wide * 2.2) * ring * 0.2 * s.strength
    done = bent(p, a / far * move, b / far * move)
    return screen(done, times(solid(p, s.color), as_mask(ring**3 * 0.55 * s.strength, p)))


@lru_cache(maxsize=3)
def _round(high: int, wide: int) -> tuple[np.ndarray, np.ndarray]:
    """For every pixel how far it is from the middle, in units, and in which direction."""
    x, y = grid(high, wide)
    a, b = (x - wide / 2 + 0.5) / min(high, wide), (y - high / 2 + 0.5) / min(high, wide)
    return np.hypot(a, b), np.arctan2(a, b)


@effect("little_planet", "Little planet", "studio", "The picture is wound around a point and becomes a small world", long=4.0, whole=False, strength=(1.0, "How round"), size=0.5, angle=(0.0, "Turned"), speed=(0.25, "Turns"), fades=(0.0, 0.0), sides=False, words="polar coordinates world round sphere tiny")
def little_planet(p, s, n):
    high, wide = p.shape[:2]
    far, way = _round(high, wide)
    x, y = grid(high, wide)
    # the other half is a mirror, so there is no seam: that is what the reflecting border does
    round_x = cv2.addWeighted(way, (wide - 1) / math.pi, way, 0, (s.angle / 180 + n.at * between(0, 0.5, s.speed)) % 2 * (wide - 1))
    round_y = cv2.addWeighted(far, -(high - 1) / between(0.35, 1.3, s.size), far, 0, (1 + 0.02 / between(0.35, 1.3, s.size)) * (high - 1))
    round_y = cv2.min(cv2.max(round_y, 0.0), float(high - 1))
    if s.strength >= 1:
        return cv2.remap(p, round_x, round_y, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)
    return cv2.remap(p, *(cv2.addWeighted(flat, 1 - s.strength, bowed, s.strength, 0) for flat, bowed in ((x, round_x), (y, round_y))), cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT)


@effect("magnifier", "Magnifying glass", "studio", "A round glass shows one place larger", long=3.0, x=0.42, y=0.48, size=0.45, strength=(0.5, "How much larger"), color=("#E8E8EC", "Color of the ring"), amount=(0.4, "Ring"), sides=False, fades=(0.15, 0.15), words="zoom loupe glass lens detail look")
def magnifier(p, s, n):
    (high, wide), side = p.shape[:2], unit(p)
    radius = between(0.08, 0.5, s.size) * side
    a, b = round(s.x * wide), round(s.y * high)
    reach = math.ceil(radius * 1.4) + 2
    left, top, right, bottom = max(0, a - reach), max(0, b - reach), min(wide, a + reach), min(high, b + reach)
    x, y = (g[top:bottom, left:right] for g in grid(high, wide))  # only what is near the glass
    dx, dy = np.ascontiguousarray(x) - a, np.ascontiguousarray(y) - b
    far = cv2.magnitude(dx, dy) / radius
    closer = 1 + 3 * s.strength
    pull = cv2.remap(np.float32([[1 / closer + (1 - 1 / closer) * max(0.0, (k / 256 - 0.72) / 0.28) ** 3 * 0.8 for k in range(257)]] * 2), far * 256, np.zeros_like(far), cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    glass = cv2.remap(p, dx * pull + a, dy * pull + b, cv2.INTER_LINEAR, borderMode=REFLECT)
    line, edge = between(0, 0.11, s.amount), 1.5 / radius
    out, part = p.copy(), p[top:bottom, left:right]
    part = times(part, looked_up(byte(far, 0.5), lambda v: 1 - 0.45 * np.clip(1 - np.abs(2 * v - 1.03) / 0.16, 0, 1)))  # its shadow
    part = masked(part, solid(part, s.color), byte(far, -1 / edge, (1 + line) / edge))
    out[top:bottom, left:right] = masked(part, glass, byte(far, -1 / edge, 1 / edge))
    return out


@effect("motion_tile", "Moving tiles", "studio", "The picture repeats without end and runs past", long=2.0, size=(0.6, "Size of a tile"), speed=0.4, angle=(0.0, "Direction"), blur=(0.3, "Motion blur"), sides=False, words="offset motion tile repeat scroll endless run")
def motion_tile(p, s, n):
    high, wide = p.shape[:2]
    share, turn, fast = between(0.15, 1, s.size), math.radians(s.angle), pace(0.05, 3, s.speed)
    way = math.cos(turn), math.sin(turn)
    x, y = ((n.at * fast * w * unit(p)) % (2 * size) for w, size in zip(way, (wide, high)))
    small = cv2.resize(p, (max(2, round(wide * share)), max(2, round(high * share))), interpolation=cv2.INTER_AREA) if share < 0.6 else p
    by = share * wide / small.shape[1]
    to = np.float32([[1 / by, 0, (wide / 2 - x - wide * share / 2) / by * -1 + 0], [0, 1 / by, (high / 2 - y - high * share / 2) / by * -1]])
    out = cv2.warpAffine(small, to, (wide, high), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP, borderMode=cv2.BORDER_REFLECT)
    return dragged(out, s.angle, fast / 30 * unit(p) * 1.6 * s.blur)


@effect("scatter", "Scattered", "studio", "Every grain of the picture jumps to a place beside it", long=2.0, strength=0.4, size=(0.3, "Size of the grains"), speed=(0.5, "How often they jump"), words="scatter noise dust sand spray grain")
def scatter(p, s, n):
    high, wide = p.shape[:2]
    by = max(1.0, between(0.0015, 0.02, s.size) * unit(p))
    chance = dice(s.seed, int(n.at * pace(1, 24, s.speed)), 23).uniform(-1, 1, (2, max(2, round(high / by)), max(2, round(wide / by)))).astype(np.float32)
    x, y = grid(high, wide)
    move = [cv2.resize(c, (wide, high), interpolation=cv2.INTER_NEAREST) * 0.12 * s.strength * unit(p) for c in chance]
    return cv2.remap(p, x + move[0], y + move[1], cv2.INTER_LINEAR, borderMode=REFLECT)


@effect("light_bend", "Bent by its light", "studio", "Bright parts slide one way and dark parts the other", long=2.5, strength=0.45, angle=(0.0, "Direction"), amount=(0.35, "How soft"), speed=(0.3, "Sways"), fades=(0.3, 0.3), words="displacement map luma liquid distort")
def light_bend(p, s, n):
    small = cv2.resize(grey(p), None, fx=0.25, fy=0.25, interpolation=cv2.INTER_AREA) if unit(p) > 300 else grey(p)
    light = soft(small, between(0.004, 0.09, s.amount) * min(small.shape)).astype(np.float32) / 255 - 0.5
    sway = math.cos(n.at * pace(0.4, 9, s.speed)) if s.speed else 1.0
    much, turn = 0.45 * s.strength * sway, math.radians(s.angle)
    return bent(p, light * much * math.cos(turn), light * much * math.sin(turn))


@effect("bend", "Bend", "studio", "The whole picture is bent like a sheet of rubber", long=2.5, strength=0.5, angle=(90.0, "Direction"), speed=(0.4, "Swings"), fades=(0.2, 0.2), words="cc bend it curve bow arch slant")
def bend(p, s, n):
    x, y = coarse(*p.shape[:2])
    turn = math.radians(s.angle)
    across = x * math.cos(turn) + y * math.sin(turn)
    swing = math.sin(n.at * pace(0.6, 12, s.speed) + math.pi / 2) if s.speed else 1.0
    move = (across**2 - 0.08) * 1.1 * s.strength * swing
    return bent(p, -move * math.sin(turn), move * math.cos(turn))


@effect("pixel_stretch", "Stretched pixels", "studio", "From one line on, the picture is pulled long", long=2.0, x=(0.45, "Where it starts"), amount=(0.5, "How long"), angle=(0.0, "Direction"), way=("go", "How it goes", {"go": "Gets longer", "come": "Gets shorter", "stay": "Stays as it is set"}), sides=False, words="pixel stretch pull smear drag line")
def pixel_stretch(p, s, n):
    turn = math.radians(s.angle)
    x, y = grid(*p.shape[:2])
    reach = _reach(p, turn)
    at = slope(*p.shape[:2], s.angle, unit(p))
    back = cv2.min(cv2.max(cv2.addWeighted(at, 1, at, 0, -(2 * s.x - 1) * reach * unit(p)), 0.0), 2.2 * reach * _gone(s, n) * unit(p))  # so far back is what is seen here
    return cv2.remap(p, cv2.addWeighted(x, 1, back, -math.cos(turn), 0), cv2.addWeighted(y, 1, back, -math.sin(turn), 0), cv2.INTER_LINEAR, borderMode=REFLECT)


@lru_cache(maxsize=4)
def _inside(high: int, wide: int, side: float, tall: float) -> tuple[np.ndarray, np.ndarray]:
    """Where every pixel is in its square, from -0.5 to 0.5. One square has its middle in the middle of the picture."""
    x, y = grid(high, wide)
    return tuple(((g - size / 2) / by + 0.5) % 1 - 0.5 for g, size, by in ((x, wide, side), (y, high, tall)))


@lru_cache(maxsize=4)
def _bevel(high: int, wide: int, side: float) -> np.ndarray:
    u, v = _inside(high, wide, side, side)
    edge = cv2.max(cv2.absdiff(u, 0.0), cv2.absdiff(v, 0.0))
    return np.clip((edge - 0.4) / 0.1, 0, 1) * np.where(u + v < 0, np.float32(1), np.float32(-1.6))


@effect("glass_blocks", "Glass blocks", "studio", "Seen through a wall of thick square glasses", long=3.0, strength=0.5, size=0.4, amount=(0.35, "Lines"), fades=(0.25, 0.25), words="tiles mosaic bathroom refraction squares")
def glass_blocks(p, s, n):
    side, (x, y) = round(between(0.05, 0.4, s.size) * unit(p), 1), grid(*p.shape[:2])
    u, v = _inside(*p.shape[:2], side, side)
    more = 1.5 * s.strength * side
    out = cv2.remap(p, cv2.addWeighted(x, 1, u, more, 0), cv2.addWeighted(y, 1, v, more, 0), cv2.INTER_LINEAR, borderMode=REFLECT)
    return _lit(out, _bevel(*p.shape[:2], side) * np.float32(0.3 * s.amount)) if s.amount else out


# Around things


@lru_cache(maxsize=2)
def _ball(high: int, wide: int, radius: float, x: float, y: float, angle: float) -> tuple[np.ndarray, ...]:
    """Where the picture is on it (across from -0.5 to 0.5, down in pixels), how light it is, how it shines, and where it is."""
    place, turn = grid(high, wide), math.radians(angle)
    a, b = (place[0] - x * wide) / radius, (place[1] - y * high) / radius
    a, b = a * math.cos(turn) + b * math.sin(turn), b * math.cos(turn) - a * math.sin(turn)
    far = a * a + b * b
    deep = np.sqrt(np.clip(1 - far, 0, 1))
    u, v = ((place[k] - at) / radius for k, at in ((0, x * wide), (1, y * high)))  # the light stays where it is
    lit = np.clip(0.55 * deep - 0.4 * u - 0.5 * v + 0.34, 0.05, 1)
    gloss = np.exp(-(((u + 0.38) / 0.2) ** 2 + ((v + 0.46) / 0.14) ** 2))
    return np.arctan2(a, deep) / math.pi, np.float32((np.arcsin(np.clip(b, -1, 1)) / math.pi + 0.5) * (high - 1)), lit, gloss * (far < 1), _white((1 - np.sqrt(far)) * radius / 1.5)


@lru_cache(maxsize=2)
def _column(high: int, wide: int, radius: float, x: float, angle: float) -> tuple[np.ndarray, ...]:
    place, turn = grid(high, wide), math.radians(angle)
    a, b = place[0] - x * wide, place[1] - high / 2
    a, b = (a * math.cos(turn) + b * math.sin(turn)) / radius, b * math.cos(turn) - a * math.sin(turn)
    deep = np.sqrt(np.clip(1 - a * a, 0, 1))
    lit, gloss = np.clip(0.8 * deep - 0.42 * a + 0.12, 0.05, 1), np.exp(-(((a + 0.45) / 0.13) ** 2)) * 0.6
    return np.arctan2(a, deep) / math.pi * 1.2, np.float32(b + high / 2), lit, gloss, _white((1 - np.abs(a)) * radius / 1.5)


def _wrapped(p: np.ndarray, s, n, shape: tuple[np.ndarray, ...]) -> np.ndarray:
    across, down, lit, gloss, there = shape
    by = p.shape[1] - 1
    turned = cv2.addWeighted(across, by, across, 0, (0.5 + n.at * between(0, 0.8, s.speed)) % 2 * by)  # one time around is two pictures, the second one mirrored
    out = times(cv2.remap(p, turned, down, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT), byte(lit, s.strength, 1 - s.strength))
    return masked(solid(p, s.color), cv2.add(out, cv2.merge([byte(gloss, 0.6 * s.strength)] * 3)), there)


@effect("sphere", "On a ball", "studio", "The picture is wrapped around a ball that turns", long=4.0, size=0.6, speed=(0.4, "Turns"), angle=(0.0, "Tilted"), strength=(0.6, "Light and shadow"), color=("#0B0D14", "Behind it"), x=0.5, y=0.5, sides=False, words="cc sphere globe planet world 3d ball")
def sphere(p, s, n):
    return _wrapped(p, s, n, _ball(*p.shape[:2], round(between(0.12, 0.62, s.size) * unit(p), 1), float(s.x), float(s.y), float(s.angle)))


@effect("cylinder", "On a column", "studio", "The picture is wrapped around a column that turns", long=4.0, size=0.6, speed=(0.4, "Turns"), angle=(0.0, "Tilted"), strength=(0.6, "Light and shadow"), color=("#0B0D14", "Behind it"), x=0.5, sides=False, words="cc cylinder column can roll 3d tube")
def cylinder(p, s, n):
    return _wrapped(p, s, n, _column(*p.shape[:2], round(between(0.1, 0.62, s.size) * unit(p), 1), float(s.x), float(s.angle)))


@effect("page_turn", "Page turn", "studio", "The picture is a page that is turned over", long=1.8, amount=(1.0, "How far"), angle=(-150.0, "Direction"), color=("#F1EEE6", "Back of the page"), color2=("#101218", "Under the page"), way=("go", "How it goes", GOES), sides=False, words="cc page turn curl fold book paper peel")
def page_turn(p, s, n):
    (high, wide), side = p.shape[:2], unit(p)
    turn = math.radians(s.angle)
    reach = _reach(p, turn)
    at, (x, y) = slope(high, wide, s.angle, -1), grid(high, wide)  # the corner that is lifted is on the side of the large numbers
    fold = reach - 2.05 * reach * _gone(s, n)
    under = times(solid(p, s.color2), byte(at, 0.75 / 0.35, 0.25 - fold * 0.75 / 0.35))
    out = masked(p, under, byte(at, side, 0.5 - fold * side))
    # the page lies on its other side: this is where that place was
    a, b = (cv2.addWeighted(g, 1, at, 2 * side * way, -2 * fold * side * way) for g, way in ((x, math.cos(turn)), (y, math.sin(turn))))
    back = cv2.remap(p, a, b, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    there = cv2.remap(np.full((high, wide), 255, np.uint8), a, b, cv2.INTER_LINEAR, borderMode=BLACK)
    there = cv2.min(there, byte(at, -side, 0.5 + fold * side))
    curl = byte(at, -1 / 0.22, fold / 0.22)
    shade = looked_up(curl, lambda v: 0.62 + 0.38 * np.sin(v * math.pi / 2) + 0.1 * np.exp(-(((v - 0.4) / 0.2) ** 2)))
    back = times(mix(solid(p, s.color), back, 0.16), shade)
    out = times(out, cv2.convertScaleAbs(soft(there, 0.03 * side), alpha=-0.45, beta=255))
    return masked(out, back, there)


# In pieces


def _tiles(p: np.ndarray, side: float) -> tuple[int, int]:
    """How many rows and columns of about this many pixels."""
    return max(2, round(p.shape[0] / side)), max(2, round(p.shape[1] / side))


@effect("card_dance", "Turning cards", "studio", "The picture is made of cards that turn over in a wave", long=2.5, size=0.45, strength=(0.8, "How far they turn"), speed=0.4, angle=(30.0, "Direction of the wave"), color=("#0E1016", "Behind them"), sides=False, words="card dance wipe flip grid tiles")
def card_dance(p, s, n):
    high, wide = p.shape[:2]
    rows, columns = _tiles(p, between(0.05, 0.35, s.size) * unit(p))
    a, b = np.meshgrid((np.arange(columns) + 0.5) / columns - 0.5, (np.arange(rows) + 0.5) / rows - 0.5)
    turn = math.radians(s.angle)
    wave = np.sin((a * math.cos(turn) + b * math.sin(turn)) * 7 - n.at * pace(0.8, 9, s.speed))
    seen = np.maximum(np.cos(np.clip(wave, 0, 1) * s.strength * math.pi / 2 * 0.98), 0.03)  # how wide the card is seen now
    out, half = solid(p, s.color), wide / columns / 2
    for r in range(rows):
        top, bottom = round(r * high / rows), round((r + 1) * high / rows)
        for c in range(columns):
            left, right = round(c * wide / columns), round((c + 1) * wide / columns)
            if seen[r, c] > 0.999:
                out[top:bottom, left:right] = p[top:bottom, left:right]
                continue
            broad = max(1, round((right - left) * seen[r, c]))
            card = cv2.resize(p[top:bottom, left:right], (broad, bottom - top), interpolation=cv2.INTER_AREA)
            start = left + (right - left - broad) // 2
            out[top:bottom, start : start + broad] = cv2.convertScaleAbs(card, alpha=0.35 + 0.65 * seen[r, c])
    return out


@lru_cache(maxsize=6)
def _hexagons(high: int, wide: int, side: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """The number of the hexagon of every pixel, how near its edge it is (0 is the edge), and the middles in pixels."""
    x, y = grid(high, wide)
    step_x, step_y = side * math.sqrt(3), side * 1.5
    best, number, second = None, None, None
    row = np.round(y / step_y)
    for by in (-1, 0, 1):
        r = row + by
        c = np.round(x / step_x - (r % 2) * 0.5)
        for more in (-1, 0, 1):
            cx, cy = (c + more + (r % 2) * 0.5) * step_x, r * step_y
            far = np.hypot(x - cx, y - cy)
            name = (r + 2) * 4096 + (c + more + 2)
            if best is None:
                best, second, number = far, np.full_like(far, 1e9), name
            else:
                nearer = far < best
                second = np.where(nearer, best, np.minimum(second, far))
                number, best = np.where(nearer, name, number), np.where(nearer, far, best)
    r, c = np.floor(number / 4096) - 2, number % 4096 - 2
    middles = np.stack([(c + (r % 2) * 0.5) * step_x, r * step_y], axis=-1)
    return number, np.clip((second - best) / 2, 0, None).astype(np.float32), middles.astype(np.float32)


@effect("honeycomb", "Honeycomb", "studio", "Made of six-sided pieces, each in one color", long=3.0, whole=False, mixes=True, strength=1.0, size=0.35, amount=(0.4, "Lines"), color=("#111318", "Color of the lines"), words="cc hextile hexagon mosaic bee tiles")
def honeycomb(p, s, n):
    side = max(2.5, between(0.012, 0.13, s.size) * unit(p))
    _, edge, middles = _hexagons(*p.shape[:2], round(side, 1))
    plain = soft(p, side * 0.45)
    out = cv2.remap(plain, middles[..., 0], middles[..., 1], cv2.INTER_NEAREST, borderMode=cv2.BORDER_REPLICATE)
    line = between(0, 0.28, s.amount) * side
    return masked(solid(p, s.color), out, _white((edge - line) / max(1.0, 0.06 * side) + (0.5 if line else 2)))


@lru_cache(maxsize=4)
def _bead(size: int, radius: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """How dark one ball is, how it shines, and where it is."""
    v, u = (np.mgrid[0:size, 0:size].astype(np.float32) + 0.5) / size - 0.5
    shade = 1.12 - 0.75 * np.clip(np.hypot(u / radius + 0.3, v / radius + 0.35), 0, 1.5) ** 1.6
    gloss = 0.75 * np.exp(-((u / radius + 0.38) ** 2 + (v / radius + 0.42) ** 2) * 22)
    return _white(np.clip(shade, 0.12, 1)), _white(gloss), _white((1 - np.hypot(u, v) / radius) * radius * size / 1.2 + 0.2)


@effect("balls", "Made of balls", "studio", "Every spot of the picture is a small shining ball", long=3.0, mixes=True, strength=1.0, size=0.35, amount=(0.5, "Room between them"), color=("#0A0C10", "Behind them"), speed=(0.3, "Moves"), words="cc ball action beads pearls dots led")
def balls(p, s, n):
    high, wide = p.shape[:2]
    side = max(4, round(between(0.012, 0.1, s.size) * unit(p)))
    rows, columns = math.ceil(high / side), math.ceil(wide / side)
    small = cv2.resize(p, (columns, rows), interpolation=cv2.INTER_AREA)
    plain = cv2.resize(small, (columns * side, rows * side), interpolation=cv2.INTER_NEAREST)
    a, b = np.meshgrid(np.arange(columns), np.arange(rows))
    beat = 1 + 0.16 * min(1.0, 3 * s.speed) * np.sin(a * 0.35 + b * 0.5 - n.at * pace(1.5, 12, s.speed)) if s.speed else np.ones((rows, columns))
    steps = np.round(beat * 24).astype(int)  # a few sizes are enough
    kinds = np.zeros((25 + 6, 3, side, side), np.uint8)
    for k in np.unique(steps):
        kinds[k] = _bead(side, round(between(0.62, 0.3, s.amount) * k / 24, 4))
    shade, gloss, there = (np.ascontiguousarray(kinds[steps, n_].transpose(0, 2, 1, 3).reshape(rows * side, columns * side)) for n_ in range(3))
    out = cv2.add(times(plain, shade), cv2.merge([gloss] * 3))
    return np.ascontiguousarray(masked(solid(plain, s.color), out, there)[:high, :wide])


@effect("fly_apart", "Flies apart", "studio", "Breaks into small pieces that fly away and fall", long=2.0, amount=(0.8, "How far"), size=(0.45, "Size of the pieces"), strength=(0.6, "Force"), speed=(0.4, "They fall"), x=0.5, y=0.5, color=("#07080C", "Behind them"), way=("go", "How it goes", GOES), sides=False, words="cc pixel polly explode shatter break particles")
def fly_apart(p, s, n):
    high, wide = p.shape[:2]
    share, side = _gone(s, n), max(6.0, between(0.055, 0.24, s.size) * unit(p))
    if share <= 0.002:
        return p
    rows, columns = _tiles(p, side)
    edge = max(wide / columns, high / rows)
    chance = dice(s.seed, 0, 41).uniform(-1, 1, (rows, columns, 4))
    out, there = solid(p, s.color), []
    for r in range(rows):
        for c in range(columns):
            a, b = (c + 0.5) * wide / columns, (r + 0.5) * high / rows
            away = np.array([a - s.x * wide, b - s.y * high]) / unit(p)
            far = math.hypot(*away) + 1e-3
            now = max(0.0, share * 1.35 - 0.4 * min(1.2, far))  # what is near the middle goes first
            there.append((now * (1 + 0.4 * chance[r, c, 3]), a, b, away / far, chance[r, c]))
    for now, a, b, way, luck in sorted(there, key=lambda one: one[0]):
        left, top = round(a - edge / 2), round(b - edge / 2)
        size = math.ceil(edge)
        piece = cv2.copyMakeBorder(p[max(0, top) : top + size, max(0, left) : left + size], max(0, -top), max(0, top + size - high), max(0, -left), max(0, left + size - wide), cv2.BORDER_REPLICATE)
        if now <= 0:
            room = out[max(0, top) : top + size, max(0, left) : left + size]
            room[:] = p[max(0, top) : top + size, max(0, left) : left + size]
            continue
        flown = now**1.3 * between(0.3, 2.2, s.strength) * unit(p)
        spot_x, spot_y = a + (way[0] + 0.55 * luck[0]) * flown, b + (way[1] + 0.55 * luck[1]) * flown + now**2 * between(0, 3, s.speed) * unit(p)
        sprite = np.dstack([piece, np.full(piece.shape[:2], 255, np.uint8)])
        put(out, sprite, spot_x, spot_y, size * (1 + 0.8 * now * max(0.0, luck[3])), luck[2] * 260 * now, 1.0, max(0.12, abs(math.cos(now * 7 * luck[0]))))
    return out


@effect("split_open", "Opens like a zip", "studio", "The picture opens in the middle and shows what is behind", long=2.0, amount=(0.5, "How far"), angle=(0.0, "Direction"), size=(0.6, "Length of the opening"), color=("#0B0D12", "Behind it"), x=0.5, y=0.5, way=("go", "How it goes", GOES), sides=False, words="cc split tear cut open eye crack")
def split_open(p, s, n):
    high, wide = p.shape[:2]
    turn, (x, y), side = math.radians(s.angle), grid(high, wide), unit(p)
    off = -(s.x - 0.5) * wide / side * math.cos(turn) - (s.y - 0.5) * high / side * math.sin(turn), (s.x - 0.5) * wide / side * math.sin(turn) - (s.y - 0.5) * high / side * math.cos(turn)
    along, across = (cv2.add(slope(high, wide, a), o) for a, o in zip((s.angle, s.angle + 90), off))
    half = between(0.25, 1.4, s.size)
    # how wide it is open is the same across, so a line of numbers is enough
    line = np.linspace(-1, 1, 1025)
    gaps = np.float32([np.clip(1 - line**2, 0, 1) ** 1.3 * 0.75 * _gone(s, n)] * 2)
    gap = cv2.remap(gaps, cv2.addWeighted(along, 512 / half, along, 0, 512), np.zeros_like(along), cv2.INTER_LINEAR, borderMode=BLACK)
    away = cv2.subtract(cv2.absdiff(across, 0.0), gap)  # from the edge
    push = cv2.multiply(cv2.min(cv2.absdiff(across, 0.0), gap), cv2.exp(cv2.multiply(cv2.max(away, 0.0), -2.2)), scale=side)
    push = np.copysign(push, across)
    out = cv2.remap(p, cv2.addWeighted(x, 1, push, math.sin(turn), 0), cv2.addWeighted(y, 1, push, -math.cos(turn), 0), cv2.INTER_LINEAR, borderMode=REFLECT)
    near = looked_up(byte(cv2.max(away, 0.0), 1 / 0.2), lambda v: np.exp(-v * 0.2 / 0.03))
    out = times(out, cv2.subtract(255, cv2.multiply(near, byte(gap, 20), scale=0.35 / 255)))
    behind = times(solid(p, s.color), byte(away, -0.45 / 0.12, 0.55))
    return masked(out, behind, byte(away, -side))


@effect("blinds", "Blinds", "studio", "Strips close in front of the picture, like at a window", long=2.0, amount=(0.5, "How far closed"), size=(0.45, "Size of the strips"), angle=(0.0, "Direction"), color=("#0B0D12", "Color of the strips"), speed=(0.0, "They move"), strength=(1.0, "How solid"), sides=False, words="venetian blinds stripes jalousie window lines")
def blinds(p, s, n):
    side = between(0.02, 0.3, s.size)
    at = slope(*p.shape[:2], s.angle + 90, 1 / side)
    # one strip after another is a wave: its height says how near the middle of a strip we are
    long = 512
    near = 0.5 - np.abs((np.arange(long, dtype=np.float32) / long) - 0.5)
    strip = np.repeat(np.clip((0.5 * s.amount - near) * side * unit(p) + (0.5 if s.amount else -1), 0, 1)[None], 2, axis=0) * 255
    line = cv2.remap(np.float32(strip), cv2.addWeighted(at, long, at, 0, (n.at * between(0, 4, s.speed) % 1) * long), np.zeros_like(at), cv2.INTER_LINEAR, borderMode=cv2.BORDER_WRAP)
    return masked(p, mix(p, solid(p, s.color), s.strength), cv2.convertScaleAbs(line))


@lru_cache(maxsize=3)
def _ground(high: int, wide: int, seed: int, cells: float) -> np.ndarray:
    """Hills from 0 to 1. Every height covers the same part of the picture, so it is eaten evenly."""
    small = clouds(high, wide, seed + 3, 0, 0, cells, 260) + 0.1 * clouds(high, wide, seed + 9, 0, 0, 34, 260)
    small = np.interp(small.ravel(), np.sort(small.ravel()), np.linspace(0, 1, small.size)).reshape(small.shape)
    return cv2.resize(small.astype(np.float32), (wide, high), interpolation=cv2.INTER_CUBIC)


@effect("burn_away", "Burns away", "studio", "Holes with a glowing edge eat the picture", long=2.5, amount=(1.0, "How far"), size=(0.5, "Size of the holes"), color=("#FF7A1E", "Color of the edge"), color2=("#050506", "Behind it"), strength=(0.7, "Glow"), way=("go", "How it goes", GOES), sides=False, words="cc burn film fire dissolve paper holes roughen")
def burn_away(p, s, n):
    share = _gone(s, n)
    if share <= 0.001:
        return p
    ground = _ground(*p.shape[:2], s.seed, round(pace(14, 1.8, s.size), 3))
    edge = share * 1.2 - 0.06
    out = times(p, byte(ground, 0.85 / 0.16, 1 - 0.85 * (1 + edge / 0.16)))  # it gets brown before
    glow = looked_up(byte(ground, -4, 0.5 + 4 * edge), lambda v: np.exp(-(((v - 0.5) / 4 / 0.022) ** 2)))
    out = masked(out, solid(p, s.color2), byte(ground, -60, edge * 60 + 0.5))
    fire = times(solid(p, s.color), glow)
    return screen(screen(out, cv2.convertScaleAbs(fire, alpha=0.4 + 0.6 * s.strength)), soft(cv2.convertScaleAbs(fire, alpha=1.6 * s.strength), 0.02 * unit(p)))


@effect("pixel_sort", "Sorted pixels", "studio", "Bright pixels melt into long lines", long=2.5, strength=(0.6, "How long the lines are"), amount=(0.7, "How many"), angle=(90.0, "Direction"), size=(0.15, "How thick"), speed=(0.3, "Moves"), words="pixel sorting glitch melt drip lines data")
def pixel_sort(p, s, n):
    turned = round(s.angle / 90) % 4
    q = np.ascontiguousarray(np.rot90(p, turned))
    high, wide = q.shape[:2]
    by = max(1.0, between(0.0017, 0.012, s.size) * unit(p))
    small = cv2.resize(q, (min(wide, max(2, round(640 * wide / max(high, wide)))), max(2, round(high / by))), interpolation=cv2.INTER_AREA)
    light = grey(small).astype(np.int32)
    rows, columns = light.shape
    edge = between(210, 60, s.amount) + 25 * math.sin(n.at * pace(0.5, 8, s.speed)) * min(1.0, s.speed * 4)
    long = max(2, round(columns * between(0.03, 0.9, s.strength)))
    offset = dice(s.seed, 0, 3).integers(0, long, (rows, 1))
    part = (np.arange(columns)[None, :] + offset) // long  # a line never goes on for longer than this
    on = light > edge
    change = np.ones_like(on)
    change[:, 1:] = (on[:, 1:] != on[:, :-1]) | (part[:, 1:] != part[:, :-1])
    group = np.cumsum(change, axis=1)
    order = np.argsort(group * 256 + np.where(on, 255 - light, 0), axis=1, kind="stable")
    done = np.take_along_axis(small, order[..., None], axis=1)
    done = cv2.resize(done, (wide, high), interpolation=cv2.INTER_LINEAR if by < 2 else cv2.INTER_NEAREST)
    mask = cv2.resize(np.uint8(on) * 255, (wide, high), interpolation=cv2.INTER_NEAREST)
    return np.ascontiguousarray(np.rot90(masked(q, done, mask), -turned))


@effect("plastic", "Plastic", "studio", "Everything looks poured, with light on its hills", long=3.0, strength=0.6, size=(0.4, "How smooth"), angle=(-45.0, "Where the light is"), color=("#FFFFFF", "Color of the light"), amount=(0.5, "How deep"), words="cc plastic glass metal mercury shiny surface emboss liquid")
def plastic(p, s, n):
    high, wide = p.shape[:2]
    by = max(1, round(unit(p) / 360))
    small = cv2.resize(p, (max(2, wide // by), max(2, high // by)), interpolation=cv2.INTER_AREA) if by > 1 else p
    hills = soft(grey(small), between(0.004, 0.05, s.size) * min(small.shape[:2])).astype(np.float32) / 255
    much = between(4, 60, s.amount) * min(small.shape[:2]) / 360
    a, b = cv2.Sobel(hills, cv2.CV_32F, 1, 0, scale=0.125) * much, cv2.Sobel(hills, cv2.CV_32F, 0, 1, scale=0.125) * much
    long = np.sqrt(a * a + b * b + 1)
    turn = math.radians(s.angle)
    lit = np.clip((-a * math.cos(turn) * 0.7 - b * math.sin(turn) * 0.7 + 0.71) / long, 0, 1)
    out = bent(p, -a / long * 0.03 * s.strength, -b / long * 0.03 * s.strength)
    out = times(out, as_mask(1 - 0.75 * s.strength * (1 - np.clip(lit * 1.3, 0, 1)), p))
    return screen(out, times(solid(p, s.color), as_mask(lit**14 * 0.9 * s.strength, p)))
