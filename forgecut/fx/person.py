"""Around the person: these need the cut-out person of `render/person.py`. Where nobody is found, nothing is changed."""

import math

import cv2
import numpy as np

from .glitch import split_colors
from .kinds import effect
from .tools import (
    bent, between, coarse, contrast, dice, grey, inked, mask_ring, masked, mix, pace, painted, pushed, saturated, screen, shifted, soft, solid, three, tint, unit, view, wobble,
)  # fmt: skip


@effect("outline", "Outline", "person", "A line around the person, like a sticker", long=2.5, person=True, color="#FFFFFF", size=(0.4, "Width"), amount=(0.3, "Shadow"), strength=(1.0, "Strength"), words="sticker border stroke cut out")
def outline(p, s, n):
    side = unit(p)
    ring = mask_ring(n.person, between(0.004, 0.03, s.size) * side)
    out = p
    if s.amount:
        out = inked(out, cv2.subtract(soft(ring, side * 0.02), n.person), "#000000", 0.8 * s.amount * s.strength)
    return inked(out, cv2.subtract(ring, n.person), s.color, s.strength)


@effect("neon_outline", "Neon outline", "person", "A glowing line around the person", long=2.5, person=True, color="#2FF3FF", color2=("#FF2FD0", "Second color"), size=(0.35, "Glow"), speed=(0.5, "Movement"), strength=1.0, words="glow aura light tube")
def neon_outline(p, s, n):
    side = unit(p)
    line = cv2.subtract(mask_ring(n.person, 0.013 * side), mask_ring(n.person, 0.005 * side))
    x, y = coarse(*p.shape[:2])
    part = cv2.resize(((0.5 + 0.5 * np.sin(y * 5 + x * 2 - n.at * pace(0.5, 9, s.speed))) * 255).astype(np.uint8), p.shape[1::-1], interpolation=cv2.INTER_LINEAR)
    tone = masked(solid(p, s.color), solid(p, s.color2), part)
    far = between(0.008, 0.05, s.size) * side
    glow = cv2.add(cv2.convertScaleAbs(soft(line, far * 0.4), alpha=1.4), cv2.convertScaleAbs(soft(line, far), alpha=2.2))
    out = screen(p, cv2.multiply(tone, three(cv2.convertScaleAbs(glow, alpha=s.strength)), scale=1 / 255))
    return screen(out, three(cv2.convertScaleAbs(line, alpha=0.8 * s.strength)))


@effect("clones", "Clones", "person", "Copies of the person stand behind", long=2.0, person=True, amount=(0.4, "How many"), size=(0.45, "Distance"), strength=(0.85, "How solid"), speed=(0.0, "Movement"), color=("#FFFFFF", "Tint"), words="multiply copies echo trail duplicate")
def clones(p, s, n):
    out, many = p, round(between(1, 4, s.amount))
    far = between(0.08, 0.42, s.size) * unit(p) * (1 + (0.35 * wobble(n.at, pace(0.3, 3, s.speed), s.seed) if s.speed else 0))
    tone = p if s.color.upper() == "#FFFFFF" else tint(p, s.color, 0.45)
    for k in range(many, 0, -1):
        for way in (-1, 1):
            scale = 1 - 0.07 * k
            place = dict(zoom=scale, x=way * far * k, middle=(0.5, 1.0), border=cv2.BORDER_CONSTANT)
            mask = view(n.person, **place)
            out = masked(out, view(tone, **place), cv2.convertScaleAbs(mask, alpha=s.strength * (1 - 0.13 * (k - 1))))
    return masked(out, p, n.person)


@effect("echo", "Color echo", "person", "Colored shadows of the person move behind", long=2.0, person=True, color="#FF2E63", color2="#08D9D6", size=(0.4, "Distance"), speed=0.4, strength=0.9, words="silhouette shadow dance trail music video")
def echo(p, s, n):
    far = between(0.03, 0.26, s.size) * unit(p)
    turn = 2 * math.pi * pace(0.12, 1.6, s.speed) * n.at
    out = p
    for k, color in ((2, s.color2), (1, s.color)):
        x, y = far * math.sin(turn + k * 1.3) * (0.5 + 0.5 * k), far * 0.25 * math.cos(turn * 0.7 + k)
        out = inked(out, shifted(n.person, x, y, cv2.BORDER_CONSTANT), color, s.strength)
    return masked(out, p, n.person)


@effect("soft_background", "Blurred background", "person", "Only the person is sharp", whole=True, long=4.0, person=True, strength=0.55, amount=(0.2, "Darker"), fades=(0.2, 0.2), words="portrait bokeh depth focus")
def soft_background(p, s, n):
    side = unit(p)
    hole = cv2.bitwise_not(mask_ring(n.person, 0.02 * side))  # the person must not shine into the background
    much = 0.045 * s.strength * side
    weight = cv2.max(soft(hole, much), 6)
    around = cv2.divide(soft(cv2.multiply(p, three(hole), scale=1 / 255), much), three(weight), scale=255)
    return masked(cv2.convertScaleAbs(around, alpha=1 - 0.7 * s.amount), p, n.person)


@effect("grey_background", "Grey background", "person", "Only the person has color", whole=True, long=4.0, person=True, strength=1.0, amount=(0.2, "Darker"), fades=(0.2, 0.2), words="black white color pop selective")
def grey_background(p, s, n):
    return masked(cv2.convertScaleAbs(mix(p, contrast(three(grey(p)), 1.1), s.strength), alpha=1 - 0.7 * s.amount), saturated(p, 1.12), n.person)


@effect("color_background", "Colored background", "person", "One color or two behind the person", long=3.0, person=True, color="#FFCC00", color2=("#FF5A36", "Second color"), amount=(1.0, "Two colors"), angle=(45.0, "Direction"), strength=(1.0, "How solid"), fades=(0.15, 0.15), words="green screen replace remove cut out studio")
def color_background(p, s, n):
    ground = solid(p, s.color)
    if s.amount:
        x, y = coarse(*p.shape[:2])
        turn = math.radians(s.angle)
        along = x * math.cos(turn) + y * math.sin(turn)
        part = np.clip(0.5 + along / (np.abs(along).max() * 2), 0, 1) * s.amount
        ground = masked(ground, solid(p, s.color2), cv2.resize((part * 255).astype(np.uint8), p.shape[1::-1], interpolation=cv2.INTER_LINEAR))
    return masked(mix(p, ground, s.strength), p, n.person)


@effect("rays_behind", "Rays behind", "person", "Colored rays turn behind the person", long=2.5, person=True, color="#FFD23F", color2="#FF8A00", amount=(0.45, "How many"), speed=0.35, x=0.5, y=0.4, strength=(1.0, "How solid"), fades=(0.12, 0.12), words="sunburst comic retro pop burst cartoon")
def rays_behind(p, s, n):
    high, wide = p.shape[:2]
    mask, middle, reach = np.zeros((high, wide), np.uint8), (s.x * wide, s.y * high), math.hypot(high, wide)
    many, turn = round(between(6, 26, s.amount)), n.at * pace(0.06, 1.4, s.speed)
    for k in range(many):
        a, b = (turn + (k + part) / many * 2 * math.pi for part in (0, 0.5))
        points = np.array([middle, *((middle[0] + math.cos(v) * reach, middle[1] + math.sin(v) * reach) for v in (a, b))])
        cv2.fillConvexPoly(mask, np.round(points * 16).astype(np.int32), 255, cv2.LINE_AA, 4)
    ground = masked(solid(p, s.color2), solid(p, s.color), mask)
    ring = cv2.subtract(mask_ring(n.person, 0.008 * unit(p)), n.person)
    return masked(inked(mix(p, ground, s.strength), ring, "#FFFFFF", s.strength), p, n.person)


@effect("aura", "Aura", "person", "Light flows around the person like flames", long=2.5, person=True, color="#FFB21A", color2=("#FF3D00", "Outside"), size=0.45, speed=0.5, strength=0.95, words="fire energy power saiyan glow")
def aura(p, s, n):
    small = cv2.resize(n.person, (p.shape[1] // 2, p.shape[0] // 2), interpolation=cv2.INTER_AREA)  # fire is soft
    side = unit(small)
    far = between(0.03, 0.16, s.size) * side
    near = mask_ring(small, 0.012 * side)
    glow, up = np.zeros_like(near), n.at * pace(0.6, 4, s.speed)
    x, y = coarse(*p.shape[:2])
    for k in range(1, 5):  # it licks upwards
        by = k / 4
        move_x = (0.02 + 0.05 * by) * np.sin(y * 13 + up * 5 + k * 1.7) + 0.03 * by * np.sin(y * 29 + up * 9 + k)
        lick = bent(shifted(near, 0, -far * 1.5 * by, cv2.BORDER_CONSTANT), move_x, 0 * y, cv2.BORDER_CONSTANT)
        glow = cv2.max(glow, cv2.convertScaleAbs(lick, alpha=1 - 0.72 * by))
    glow = soft(glow, far * 0.16)
    light = cv2.add(cv2.convertScaleAbs(painted(soft(glow, far * 0.5), s.color2), alpha=1.15), painted(cv2.LUT(glow, np.clip((np.arange(256) - 70) * 1.4, 0, 255).astype(np.uint8)), s.color))
    light = cv2.resize(light, p.shape[1::-1], interpolation=cv2.INTER_LINEAR)
    lit = screen(cv2.convertScaleAbs(p, alpha=1 - 0.3 * s.strength), cv2.convertScaleAbs(light, alpha=s.strength))
    return masked(lit, p, n.person)


@effect("silhouette", "Silhouette", "person", "The person in one color", long=1.5, person=True, color="#101018", color2=("#FF4D6D", "Behind"), amount=(0.4, "Color behind"), strength=(1.0, "How solid"), fades=(0.15, 0.15), words="shadow black ipod mystery")
def silhouette(p, s, n):
    return inked(tint(p, s.color2, 0.95 * s.amount) if s.amount else p, n.person, s.color, s.strength)


@effect("person_glitch", "Glitching person", "person", "Only the person breaks up", long=1.0, person=True, strength=0.6, speed=0.5, words="digital error teleport")
def person_glitch(p, s, n):
    turn, side, (high, wide) = dice(s.seed, int(n.at * pace(6, 22, s.speed))), unit(p), p.shape[:2]
    out, mask = split_colors(p, turn.choice((-1, 1)) * 0.03 * s.strength * side, 0).copy(), n.person.copy()
    for _ in range(turn.integers(3, 8)):
        tall, top = max(2, round(side * 0.05 * turn.uniform(0.4, 1.8))), int(turn.integers(0, high))
        by = round(turn.normal(0, 0.1) * s.strength * wide)
        pushed(out, top, top + tall, by)
        pushed(mask, top, top + tall, by)
    return masked(p, out, cv2.max(mask, n.person))


@effect("pop_out", "Pop out", "person", "The person jumps towards you", long=1.0, person=True, strength=0.5, speed=0.5, amount=(0.3, "Blur behind"), words="zoom punch 3d depth parallax")
def pop_out(p, s, n):
    side = unit(p)
    rate = pace(5, 20, s.speed)
    grow = 1 + 0.4 * s.strength * (1 - math.exp(-n.at * rate) * math.cos(n.at * rate * 1.3)) * min(1.0, n.left * 8)
    found = cv2.boundingRect(n.person)
    x, y = (found[0] + found[2] / 2) / p.shape[1], min(1.0, (found[1] + found[3]) / p.shape[0])
    big, mask = view(p, grow, middle=(x, y)), view(n.person, grow, middle=(x, y), border=cv2.BORDER_CONSTANT)
    ground = soft(p, 0.02 * s.amount * side * min(1, (grow - 1) * 8))
    ground = inked(ground, cv2.subtract(soft(mask, side * 0.02), mask), "#000000", 0.5 * min(1, (grow - 1) * 6))
    return masked(ground, big, mask)
