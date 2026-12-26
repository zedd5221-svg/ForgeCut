"""Weather and party: things that fall, rise and fly."""

import math
from collections.abc import Iterator

import cv2
import numpy as np

from .kinds import effect
from .letters import drawing, note
from .tools import as_mask, bgr, between, bubble, clouds, contrast, dice, dragged, masked, pace, painted, put, saturated, screen, shape_of, soft, solid, three, tint, unit


def flying(p: np.ndarray, seed: int, at: float, many: int, fall: float, aside: float = 0.0, sway: float = 0.0, salt: int = 0) -> Iterator[tuple[float, float, float, np.ndarray, float]]:
    """Things all over the picture: their place in pixels, how near each is from 0 to 1, four chances of its own and its turn of the way.

    `fall` and `aside` are in heights of the picture in a second. What goes out on one side comes in on the other.
    """
    high, wide = p.shape[:2]
    for x, y, near, *own in dice(seed, 0, salt + 200).random((many, 7)):
        speed = 0.45 + 0.75 * near
        y = (y + fall * speed * at) % 1.3 - 0.15
        x = (x + aside * speed * at * high / wide + sway * math.sin(at * (0.7 + own[0]) * 2 + own[1] * 6.3) * (0.4 + near)) % 1.3 - 0.15
        yield x * wide, y * high, near, np.array(own), at * (0.5 + own[2]) * (1 if own[3] < 0.5 else -1)


@effect("snow", "Snow", "weather", "Flakes float down", whole=True, long=4.0, strength=0.9, amount=0.5, speed=0.35, size=(0.35, "Size of the flakes"), angle=(10.0, "Wind"), color="#FFFFFF", fades=(0.4, 0.4), words="winter christmas cold flakes")
def snow(p, s, n):
    side, light = unit(p), np.zeros(p.shape[:2], np.uint8)
    fall = pace(0.05, 0.6, s.speed)
    for x, y, near, own, _ in flying(p, s.seed, n.at, round(between(40, 420, s.amount)), fall, fall * math.sin(math.radians(s.angle)), 0.02):
        big = max(0.7, side * between(0.002, 0.014, s.size) * (0.35 + 1.5 * near**3))
        cv2.circle(light, (round(x * 16), round(y * 16)), round(big * 16), 110 + 145 * (0.4 + 0.6 * own[0]), -1, cv2.LINE_AA, 4)
    light = cv2.GaussianBlur(light, (0, 0), max(0.5, side * 0.0016))
    return screen(p, cv2.convertScaleAbs(painted(light, s.color), alpha=s.strength))


@effect("rain", "Rain", "weather", "Drops fall quickly and everything gets darker", whole=True, long=4.0, strength=0.7, amount=0.5, speed=0.6, angle=(10.0, "Wind"), fades=(0.4, 0.4), words="storm wet sad water")
def rain(p, s, n):
    side, light = unit(p), np.zeros(p.shape[:2], np.uint8)
    lean = math.radians(s.angle)
    for x, y, near, own, _ in flying(p, s.seed, n.at, round(between(60, 460, s.amount)), pace(0.8, 4, s.speed), math.tan(max(-1.2, min(1.2, lean))) * pace(0.8, 4, s.speed)):
        long = side * (0.03 + 0.1 * near)
        a, b = (round(x * 16), round(y * 16)), (round((x - math.sin(lean) * long) * 16), round((y - math.cos(lean) * long) * 16))
        cv2.line(light, a, b, 60 + 130 * near, max(1, round(side * 0.0016 * (0.6 + near))), cv2.LINE_AA, 4)
    out = tint(contrast(saturated(p, 1 - 0.35 * s.strength), 1 - 0.08 * s.strength, -26 * s.strength), "#24405C", 0.16 * s.strength)
    return screen(out, cv2.convertScaleAbs(painted(light, "#CFE2F5"), alpha=s.strength))


@effect("fog", "Fog", "weather", "Fog drifts through the picture", whole=True, long=4.0, strength=0.6, speed=0.35, color="#DDE3E8", size=(0.5, "Size of the clouds"), amount=(0.5, "More at the bottom"), fades=(0.6, 0.6), words="mist smoke haze spooky horror")
def fog(p, s, n):
    drift = n.at * pace(0.05, 0.9, s.speed)
    a = clouds(*p.shape[:2], s.seed, drift, drift * 0.15, between(6, 1.6, s.size))
    b = clouds(*p.shape[:2], s.seed + 9, -drift * 0.6, 0.0, between(4, 1.2, s.size))
    fall = 1 - s.amount * (1 - np.linspace(0.1, 1.25, a.shape[0], dtype=np.float32)[:, None])
    return masked(p, solid(p, s.color), as_mask(np.clip((a * 0.65 + b * 0.55 - 0.22) * 1.6, 0, 1) * fall * s.strength, p))


@effect("smoke", "Colored smoke", "weather", "Thick smoke in two colors rises", long=3.0, strength=0.75, speed=0.4, color="#FF4FA0", color2="#5A6BFF", size=(0.5, "Size of the clouds"), fades=(0.5, 0.5), words="bomb cloud steam powder")
def smoke(p, s, n):
    up = n.at * pace(0.2, 2, s.speed)
    a = clouds(*p.shape[:2], s.seed, 0.2 * up, up, between(5, 1.6, s.size))
    b = clouds(*p.shape[:2], s.seed + 4, -0.3 * up, up * 1.3, between(6, 2, s.size))
    fall = np.linspace(0.15, 1.35, a.shape[0], dtype=np.float32)[:, None]
    there = np.clip((a * 0.7 + b * 0.5 - 0.42) * 3.2, 0, 1) * np.clip(fall, 0, 1) * s.strength
    tone = masked(solid(p, s.color), solid(p, s.color2), as_mask(np.clip((b - 0.35) * 3, 0, 1), p))
    light = as_mask(np.clip(a - 0.25, 0, 1) * 0.45, p)
    return masked(p, screen(tone, three(light)), as_mask(there, p))


@effect("embers", "Sparks", "weather", "Glowing sparks rise like over a fire", whole=True, long=4.0, strength=0.9, amount=0.45, speed=0.45, size=0.35, color="#FF8A2B", fades=(0.4, 0.4), words="fire embers ash hot")
def embers(p, s, n):
    side, light = unit(p), np.zeros(p.shape[:2], np.uint8)
    up = pace(0.08, 0.8, s.speed)
    for x, y, near, own, _ in flying(p, s.seed, n.at, round(between(20, 190, s.amount)), -up, 0.12 * up, 0.035):
        big = side * between(0.0015, 0.0075, s.size) * (0.4 + near)
        shine = (0.35 + 0.65 * abs(math.sin(n.at * (3 + 6 * own[0]) + own[1] * 6))) * min(1, max(0.1, y / p.shape[0] * 1.6))
        a = (round(x * 16), round(y * 16))
        b = (round((x - side * 0.006 * math.sin(n.at * 3 + own[2] * 6)) * 16), round((y + side * 0.012 * (0.5 + near)) * 16))
        cv2.line(light, a, b, 255 * shine, max(1, round(big * 1.6)), cv2.LINE_AA, 4)
    shine = cv2.add(three(cv2.convertScaleAbs(light, alpha=0.55)), painted(light, s.color))
    shine = cv2.add(shine, cv2.convertScaleAbs(painted(soft(light, side * 0.012), s.color), alpha=2.6))
    return screen(p, cv2.convertScaleAbs(shine, alpha=s.strength))


PARTY = ("#FF3B5C", "#FFC928", "#2EC4FF", "#54D86A", "#B46BFF", "#FF8A3D")


@effect("confetti", "Confetti", "weather", "Colored paper rains down", long=3.0, amount=0.5, speed=0.45, size=0.4, strength=(1.0, "Strength"), fades=(0.0, 0.4), words="party celebrate birthday win")
def confetti(p, s, n):
    out, side = p.copy(), unit(p)
    for x, y, near, own, turn in flying(p, s.seed, n.at, round(between(24, 190, s.amount)), pace(0.15, 1.2, s.speed), 0.0, 0.03):
        sprite = shape_of("sheet", PARTY[int(own[0] * len(PARTY))], 48)
        put(out, sprite, x, y, side * between(0.014, 0.06, s.size) * (0.55 + 0.8 * near), turn * 260 + own[1] * 360, s.strength, 0.12 + 0.88 * abs(math.cos(turn * 7 + own[2] * 6)))
    return out


@effect("popper", "Confetti cannon", "weather", "Paper shoots up from both sides", long=2.8, amount=0.5, speed=0.5, size=0.4, strength=(1.0, "Strength"), fades=(0.0, 0.4), words="party popper celebrate win yes")
def popper(p, s, n):
    out, side, (high, wide) = p.copy(), unit(p), p.shape[:2]
    now = n.at * between(0.6, 1.5, s.speed)
    for k, (a, b, c, d, e, f) in enumerate(dice(s.seed, 0, 31).random((round(between(40, 220, s.amount)), 6))):
        way = 1 if k % 2 else -1
        slow = 1 - math.exp(-now * (1.6 + a))  # the air brakes it
        x = (0.5 - way * 0.54) * wide + way * wide * (0.12 + 0.75 * b) * slow + side * 0.03 * math.sin(now * 5 + f * 6)
        y = high * 1.03 - high * (0.35 + 0.8 * c) * slow + high * 0.17 * (0.6 + d) * now**2
        put(out, shape_of("sheet", PARTY[k % len(PARTY)], 48), x, y, side * between(0.014, 0.06, s.size) * (0.6 + 0.7 * d), now * 300 * (e - 0.5) + f * 360, s.strength, 0.12 + 0.88 * abs(math.cos(now * 6 + e * 6)))
    return out


@effect("hearts", "Hearts", "weather", "Hearts float up", long=3.0, amount=0.4, speed=0.4, size=0.45, color="#FF3B6B", strength=(1.0, "Strength"), fades=(0.3, 0.4), words="love romantic valentine cute")
def hearts(p, s, n):
    out, side = p.copy(), unit(p)
    up = pace(0.08, 0.7, s.speed)
    for x, y, near, own, _ in flying(p, s.seed, n.at, round(between(6, 60, s.amount)), -up, 0, 0.03):
        beat = 1 + 0.08 * math.sin(n.at * 6 + own[1] * 6)
        put(out, shape_of("heart", s.color), x, y, side * between(0.03, 0.17, s.size) * (0.45 + 0.8 * near) * beat, 16 * math.sin(n.at * 1.6 + own[0] * 6), s.strength * (0.55 + 0.45 * near))
    return out


@effect("stars", "Stars", "weather", "Stars fall and turn", long=3.0, amount=0.4, speed=0.4, size=0.4, color="#FFD23F", strength=(1.0, "Strength"), fades=(0.3, 0.4), words="magic win reward kids")
def stars(p, s, n):
    out, side = p.copy(), unit(p)
    for x, y, near, own, turn in flying(p, s.seed, n.at, round(between(8, 90, s.amount)), pace(0.08, 0.8, s.speed), 0, 0.015):
        put(out, shape_of("star", s.color), x, y, side * between(0.02, 0.13, s.size) * (0.45 + 0.8 * near), turn * 90, s.strength * (0.6 + 0.4 * near))
    return out


@effect("bubbles", "Soap bubbles", "weather", "Bubbles float up", long=4.0, amount=0.4, speed=0.35, size=0.45, color="#BDE8FF", strength=(0.9, "Strength"), fades=(0.4, 0.4), words="water sea kids bath")
def bubbles(p, s, n):
    out, side = p.copy(), unit(p)
    for x, y, near, own, _ in flying(p, s.seed, n.at, round(between(6, 60, s.amount)), -pace(0.06, 0.5, s.speed), 0, 0.04):
        put(out, bubble(s.color), x, y, side * between(0.03, 0.2, s.size) * (0.35 + near), 0, s.strength, 1 + 0.05 * math.sin(n.at * 4 + own[0] * 6))
    return out


@effect("petals", "Petals", "weather", "Petals blow through the picture", whole=True, long=4.0, amount=0.4, speed=0.35, size=0.4, color="#FFB3CC", angle=(35.0, "Wind"), strength=(1.0, "Strength"), fades=(0.4, 0.4), words="flower sakura cherry spring wedding")
def petals(p, s, n):
    return _blown(p, s, n, "petal")


@effect("leaves", "Autumn leaves", "weather", "Leaves blow through the picture", whole=True, long=4.0, amount=0.35, speed=0.4, size=0.5, color="#D9722B", angle=(40.0, "Wind"), strength=(1.0, "Strength"), fades=(0.4, 0.4), words="fall tree nature orange")
def leaves(p, s, n):
    return _blown(p, s, n, "leaf")


def _blown(p: np.ndarray, s, n, shape: str) -> np.ndarray:
    out, side = p.copy(), unit(p)
    fall = pace(0.08, 0.7, s.speed)
    tones = [s.color, *("#{2:02X}{1:02X}{0:02X}".format(*(min(255, round(c * by)) for c in bgr(s.color))) for by in (0.86, 1.12))]
    for x, y, near, own, turn in flying(p, s.seed, n.at, round(between(8, 90, s.amount)), fall, fall * math.tan(math.radians(max(-70.0, min(70.0, s.angle)))), 0.03):
        put(out, shape_of(shape, tones[int(own[0] * 3)], 96), x, y, side * between(0.02, 0.1, s.size) * (0.45 + 0.9 * near), turn * 110 + own[1] * 360, s.strength, 0.25 + 0.75 * abs(math.cos(turn * 3 + own[2] * 6)))
    return out


@effect("dust", "Floating dust", "weather", "Tiny grains float in the light", whole=True, long=4.0, strength=0.7, amount=0.5, speed=0.25, size=0.35, color="#FFF1D6", fades=(0.5, 0.5), words="particles magic air cinematic")
def dust(p, s, n):
    side, light = unit(p), np.zeros(p.shape[:2], np.uint8)
    for x, y, near, own, _ in flying(p, s.seed, n.at, round(between(20, 220, s.amount)), -pace(0.01, 0.2, s.speed), pace(0.006, 0.12, s.speed), 0.03):
        shine = 0.35 + 0.65 * math.sin(n.at * (0.5 + own[0]) + own[1] * 6) ** 2
        cv2.circle(light, (round(x * 16), round(y * 16)), round(max(0.6, side * between(0.001, 0.007, s.size) * (0.3 + near**2)) * 16), 235 * shine, -1, cv2.LINE_AA, 4)
    return screen(p, cv2.convertScaleAbs(painted(cv2.GaussianBlur(light, (0, 0), max(0.5, side * 0.0018)), s.color), alpha=1.4 * s.strength))


@effect("fireflies", "Fireflies", "weather", "Small lights fly around", whole=True, long=4.0, strength=0.9, amount=0.4, speed=0.35, size=0.4, color="#D8FF5A", fades=(0.5, 0.5), words="night forest magic glow")
def fireflies(p, s, n):
    side, (high, wide), light = unit(p), p.shape[:2], np.zeros(p.shape[:2], np.uint8)
    rate = pace(0.1, 1.2, s.speed)
    for a, b, c, d, e in dice(s.seed, 0, 41).random((round(between(6, 60, s.amount)), 5)):
        x = (a + 0.09 * math.sin(n.at * rate * (1 + c) * 2 + d * 6) + 0.04 * math.sin(n.at * rate * 5 * d)) * wide
        y = (b + 0.07 * math.cos(n.at * rate * (1 + d) * 2 + c * 6) + 0.03 * math.sin(n.at * rate * 4 * c)) * high
        shine = max(0.0, math.sin(n.at * (1 + e) * 1.6 + e * 6)) ** 0.7
        cv2.circle(light, (round(x * 16), round(y * 16)), round(side * between(0.002, 0.009, s.size) * (0.6 + c) * 16), 255 * shine, -1, cv2.LINE_AA, 4)
    shine = cv2.add(three(cv2.convertScaleAbs(light, alpha=0.6)), painted(light, s.color))
    return screen(p, cv2.convertScaleAbs(cv2.add(shine, cv2.convertScaleAbs(painted(soft(light, side * 0.02), s.color), alpha=3.2)), alpha=s.strength))


@effect("fireworks", "Fireworks", "weather", "Colored rockets burst", long=4.0, strength=0.95, amount=(0.45, "How often"), size=0.5, speed=0.45, fades=(0.0, 0.4), words="new year celebrate party night")
def fireworks(p, s, n):
    side, (high, wide), light = unit(p), p.shape[:2], np.zeros_like(p)
    rate, lasts = pace(0.6, 4, s.amount), between(2.4, 1.0, s.speed)
    now = int((n.at + 0.35) * rate)
    for k in range(max(0, now - math.ceil(lasts * rate)), now + 1):
        turn = dice(s.seed, k, 51)
        late = (n.at + 0.35 - (k + 0.6 * turn.random()) / rate) / lasts
        if not 0 <= late < 1:
            continue
        x, y, big = turn.uniform(0.12, 0.88) * wide, turn.uniform(0.1, 0.55) * high, side * between(0.12, 0.5, s.size) * turn.uniform(0.6, 1.1)
        color = bgr(PARTY[int(turn.integers(len(PARTY)))])
        many = int(turn.integers(26, 48))
        angles, reach = np.arange(many) / many * 2 * math.pi + turn.random(), turn.uniform(0.72, 1.0, many)
        for angle, far in zip(angles, reach):
            tail = []
            for back in (0.0, 0.05, 0.1):
                t = max(0.0, late - back)
                go = big * far * (1 - math.exp(-5 * t))
                tail.append((x + math.cos(angle) * go, y + math.sin(angle) * go + big * 0.5 * t * t))
            glow = (1 - late) ** 1.3 * (0.6 + 0.4 * math.sin(n.at * 40 + angle * 9))
            cv2.polylines(light, [np.round(np.array(tail) * 16).astype(np.int32)], False, [c * glow for c in color], max(1, round(side * 0.004)), cv2.LINE_AA, 4)
            cv2.circle(light, (round(tail[0][0] * 16), round(tail[0][1] * 16)), round(max(0.7, side * 0.003) * 16), [120 * glow + c * 0.5 * glow for c in color], -1, cv2.LINE_AA, 4)
    light = cv2.add(light, cv2.convertScaleAbs(soft(light, side * 0.012), alpha=1.6))
    return screen(cv2.convertScaleAbs(p, alpha=1 - 0.25 * s.strength), cv2.convertScaleAbs(light, alpha=s.strength))


@effect("emoji", "Emoji rain", "weather", "Your own emoji or letters fall down", long=3.0, text=("😂 🔥 💯", "What falls"), amount=0.4, speed=0.45, size=0.5, angle=(180.0, "Direction"), strength=(1.0, "Strength"), fades=(0.0, 0.3), words="smiley symbols laugh money fire reaction")
def emoji(p, s, n):
    out, side = p.copy(), unit(p)
    signs = s.text.split() or ["✨"]
    go, turn = pace(0.12, 1.2, s.speed), math.radians(s.angle)
    for x, y, near, own, spun in flying(p, s.seed, n.at, round(between(6, 70, s.amount)), -math.cos(turn) * go, math.sin(turn) * go, 0.015):
        put(out, drawing(signs[int(own[0] * len(signs)) % len(signs)]), x, y, side * between(0.05, 0.22, s.size) * (0.55 + 0.7 * near), 22 * math.sin(spun * 3 + own[1] * 6), s.strength)
    return out


@effect("money", "Money rain", "weather", "Banknotes fall down", long=3.0, amount=0.4, speed=0.45, size=0.5, color="#7FBF7A", text=("$", "Sign"), strength=(1.0, "Strength"), fades=(0.0, 0.3), words="cash dollar peso rich win")
def money(p, s, n):
    out, side = p.copy(), unit(p)
    sprite = note((s.text or "$")[:3], s.color)
    for x, y, near, own, turn in flying(p, s.seed, n.at, round(between(8, 80, s.amount)), pace(0.12, 1, s.speed), 0, 0.04):
        put(out, sprite, x, y, side * between(0.07, 0.3, s.size) * (0.55 + 0.7 * near), turn * 110 + own[1] * 360, s.strength, 0.2 + 0.8 * abs(math.cos(turn * 4 + own[2] * 6)))
    return out


@effect("sandstorm", "Sandstorm", "weather", "Sand flies through the picture", long=3.0, strength=0.7, speed=0.6, color="#C99A5B", amount=(0.5, "Sand"), fades=(0.5, 0.5), words="desert wind dune dust storm")
def sandstorm(p, s, n):
    side, now = unit(p), n.at * pace(0.8, 5, s.speed)
    a = clouds(*p.shape[:2], s.seed, -now, 0.1 * now, 3)
    out = masked(p, solid(p, s.color), as_mask(np.clip(0.3 + a * 0.8, 0, 1) * 0.85 * s.strength, p))
    grains = np.zeros(p.shape[:2], np.uint8)
    for x, y, near, own, _ in flying(p, s.seed, n.at, round(between(40, 500, s.amount)), 0.12, pace(0.8, 5, s.speed), 0.02):
        cv2.circle(grains, (round(x * 16), round(y * 16)), round(max(0.6, side * 0.0022 * (0.4 + near)) * 16), 90 + 140 * own[0], -1, cv2.LINE_AA, 4)
    return screen(out, cv2.convertScaleAbs(painted(dragged(grains, 0, side * 0.03), "#FFE3B0"), alpha=2.6 * s.strength))
