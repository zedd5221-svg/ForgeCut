"""Color: old films, strange light and other worlds."""

import math
from functools import lru_cache

import cv2
import numpy as np

from .kinds import effect
from .letters import font, sheet
from .tools import (
    as_mask, bgr, between, coarse, contrast, corners_dark, dice, grey, inked, laid, masked, mix, pace, painted, saturated, screen, soft, specks, spot, three, tint, two_colors, unit, view, wobble,
)  # fmt: skip


@effect("old_film", "Old film", "color", "Brown, with scratches and dust, like a hundred years ago", whole=True, long=4.0, mixes=True, strength=1.0, amount=(0.5, "Scratches and dust"), color=("#D9B98A", "Color"), speed=(0.5, "Trembling"), words="sepia vintage silent movie cinema 1920")
def old_film(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    step = int(n.at * 16)
    turn = dice(s.seed, step)
    out = view(p, 1.03, 0, 0, turn.normal(0, 0.006) * side * s.speed)
    light = cv2.convertScaleAbs(contrast(grey(out), 1.12), alpha=1 + 0.13 * turn.normal() * s.speed)
    light = cv2.addWeighted(light, 1, specks(p, s.seed, step, 420), 0.16, -20)
    for k in range(round(3 * s.amount)):  # a scratch stays for a while
        line = dice(s.seed, int(n.at * 2.2 + k * 0.37), k + 40)
        if line.random() < 0.7:
            x = round((line.random() + 0.002 * turn.normal()) * wide)
            cv2.line(light, (x, 0), (x + round(line.normal(0, 0.004) * wide), high), 225 if line.random() < 0.7 else 30, max(1, round(side / 700)), cv2.LINE_AA)
    for _ in range(turn.poisson(7 * s.amount)):
        spot_ = np.cumsum(turn.normal(0, side * 0.004, (9, 2)), axis=0) + turn.random(2) * (wide, high)
        cv2.polylines(light, [np.round(spot_ * 16).astype(np.int32)], False, int(turn.choice((25, 235))), max(1, round(side * turn.uniform(0.001, 0.005))), cv2.LINE_AA, 4)
    return corners_dark(two_colors(light, "#120C07", "#FFF6E2", s.color), 0.75)


@effect("super8", "Home movie", "color", "Warm and soft, with round corners, like from the 70s", whole=True, long=4.0, mixes=True, strength=1.0, amount=(0.5, "Trembling"), color=("#FF9A4D", "Warm light"), words="super 8 70s vintage retro family film")
def super8(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    turn = dice(s.seed, int(n.at * 18))
    out = view(p, 1.04, 0, turn.normal(0, 0.0035) * side * s.amount, turn.normal(0, 0.0055) * side * s.amount)
    out = contrast(saturated(out, 0.85), 0.86, 10)
    b, g, r = cv2.split(out)
    out = cv2.merge([cv2.convertScaleAbs(b, alpha=0.76, beta=20), g, cv2.convertScaleAbs(r, alpha=1.08, beta=8)])
    x, y = coarse(high, wide)
    warm = np.exp(-(((x - x.max() * wobble(n.at, 0.3, s.seed)) / 0.35) ** 2 + ((y - y.max()) / 0.7) ** 2)) * (0.32 + 0.12 * wobble(n.at, 4, s.seed, 2))
    out = screen(out, painted(as_mask(warm, p), s.color))
    out = cv2.addWeighted(out, 1, three(specks(p, s.seed, int(n.at * 18), 380)), 0.11, -14)
    mask, edge, round_ = np.zeros((high, wide), np.uint8), round(side * 0.012), round(side * 0.075)
    cv2.rectangle(mask, (edge + round_, edge), (wide - edge - round_, high - edge), 255, -1)
    cv2.rectangle(mask, (edge, edge + round_), (wide - edge, high - edge - round_), 255, -1)
    for cx in (edge + round_, wide - edge - round_):
        for cy in (edge + round_, high - edge - round_):
            cv2.circle(mask, (cx, cy), round_, 255, -1, cv2.LINE_AA)
    return cv2.multiply(corners_dark(out, 0.4), three(cv2.GaussianBlur(mask, (0, 0), max(0.6, side * 0.004))), scale=1 / 255)


@effect("disposable", "Party camera", "color", "Hard flash and a date in the corner", whole=True, long=4.0, mixes=True, strength=1.0, text=("'98  7 24", "Date"), color=("#FF8A1E", "Color of the date"), amount=(0.5, "Flash"), words="disposable 90s photo date stamp y2k digicam")
def disposable(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    out = contrast(p, 1.18, 6)
    b, g, r = cv2.split(out)
    out = cv2.merge([cv2.convertScaleAbs(b, alpha=0.9, beta=14), cv2.convertScaleAbs(g, alpha=1.0, beta=6), r])
    out = screen(out, three(cv2.convertScaleAbs(cv2.multiply(spot(p, 0.5, 0.42, 0.1, 0.75), grey(p), scale=1 / 255), alpha=0.85 * s.amount)))
    out = corners_dark(cv2.addWeighted(out, 1, three(specks(p, s.seed, int(n.at * 12), 420)), 0.12, -15), 0.5 + 0.4 * s.amount)
    if not s.text:
        return out
    date, glow = _date(wide, high, s.text, s.color)
    return laid(screen(out, glow), date)


@lru_cache(maxsize=4)
def _date(wide: int, high: int, text: str, color: str) -> tuple[np.ndarray, np.ndarray]:
    side = min(high, wide)

    def write(q):
        q.setFont(font("Consolas", side * 0.055, True, side * 0.004))
        q.setPen(color)
        q.drawText(round(wide - side * 0.06 - q.fontMetrics().horizontalAdvance(text)), round(high - side * 0.08), text)

    date = sheet(wide, high, write)
    return date, cv2.convertScaleAbs(soft(date[..., :3].copy(), side * 0.008), alpha=1.4)


@effect("negative", "Negative", "color", "All colors the other way around", long=0.6, mixes=True, strength=1.0, words="invert opposite x-ray flash")
def negative(p, s, n):
    return cv2.bitwise_not(p)


@effect("heat_camera", "Heat camera", "color", "Warm parts red, cold parts blue", long=2.5, mixes=True, strength=1.0, words="thermal infrared predator")
def heat_camera(p, s, n):
    return cv2.applyColorMap(contrast(soft(grey(p), unit(p) * 0.004), 1.35), cv2.COLORMAP_JET)


@effect("xray", "X-ray", "color", "Blue and see-through, like at the doctor", long=2.5, mixes=True, strength=1.0, color="#8FD0FF", words="skeleton medical scan")
def xray(p, s, n):
    light = cv2.bitwise_not(grey(p))
    light = cv2.addWeighted(light, 1.5, soft(light, unit(p) * 0.03), -0.55, 0)
    return corners_dark(two_colors(light, "#01040A", "#F4FBFF", s.color), 0.6)


@effect("one_color", "One color stays", "color", "Everything is grey but one color", whole=True, long=4.0, strength=1.0, color=("#E0302B", "Color that stays"), size=(0.4, "How exactly"), words="color pop splash selective sin city red")
def one_color(p, s, n):
    hue, much, _ = cv2.split(cv2.cvtColor(p, cv2.COLOR_BGR2HSV))
    wanted = int(cv2.cvtColor(np.uint8([[bgr(s.color)]]), cv2.COLOR_BGR2HSV)[0, 0, 0])
    away = np.abs((np.arange(256) - wanted + 90) % 180 - 90)
    wide = between(6, 34, s.size)
    keep = cv2.LUT(hue, (np.clip((wide - away) / 7, 0, 1) * 255).astype(np.uint8))
    keep = cv2.multiply(keep, cv2.LUT(much, (np.clip((np.arange(256) - 55) / 50, 0, 1) * 255).astype(np.uint8)), scale=1 / 255)
    return masked(mix(p, contrast(three(grey(p)), 1.08), s.strength), p, cv2.GaussianBlur(keep, (0, 0), max(0.8, unit(p) / 380)))


@effect("color_wheel", "Changing colors", "color", "All colors wander through the rainbow", long=3.0, strength=0.8, speed=0.4, words="rainbow hue rgb trippy party")
def color_wheel(p, s, n):
    hue, much, light = cv2.split(cv2.cvtColor(p, cv2.COLOR_BGR2HSV))
    by = int(n.at * pace(12, 230, s.speed)) % 180
    turned = cv2.LUT(hue, ((np.arange(256) + by) % 180).astype(np.uint8))
    return mix(p, cv2.cvtColor(cv2.merge([turned, cv2.convertScaleAbs(much, alpha=1.15), light]), cv2.COLOR_HSV2BGR), s.strength)


@effect("acid", "Acid", "color", "Colors flow over everything", long=2.5, mixes=True, strength=0.8, speed=0.4, amount=(0.4, "Rings of color"), words="trippy psychedelic solarize neon")
def acid(p, s, n):
    many, now = between(1, 4.5, s.amount), n.at * pace(0.6, 7, s.speed)
    wave = np.stack([127.5 + 127.5 * np.sin(np.arange(256) / 255 * math.pi * 2 * many + now + k * 2.1) for k in range(3)], axis=-1)
    return cv2.LUT(three(soft(grey(p), unit(p) * 0.003)), wave.astype(np.uint8).reshape(256, 1, 3))


@effect("wash", "Color wash", "color", "Everything in the light of one color", long=3.0, mixes=True, strength=0.7, color="#FF2D55", fades=(0.2, 0.2), words="tint light red blue mood")
def wash(p, s, n):
    return two_colors(contrast(grey(p), 1.15), "#050308", "#FFFFFF", s.color)


@effect("cyberpunk", "Cyberpunk", "color", "Pink light and blue shadows", whole=True, long=4.0, mixes=True, strength=0.8, color=("#FF3FA4", "Light"), color2=("#1546FF", "Shadows"), words="neon city night teal pink split tone")
def cyberpunk(p, s, n):
    light = grey(p)
    out = contrast(saturated(p, 1.25), 1.22, -6)
    out = screen(out, cv2.convertScaleAbs(painted(cv2.LUT(light, np.clip(130 - np.abs(np.arange(256) - 70) * 1.5, 0, 255).astype(np.uint8)), s.color2), alpha=0.85))
    warm = inked(out, cv2.LUT(light, np.clip((np.arange(256) - 120) * 1.2, 0, 150).astype(np.uint8)), s.color, 0.75)
    return screen(warm, cv2.convertScaleAbs(soft(cv2.subtract(warm, (90, 90, 90, 0)), unit(p) * 0.025), alpha=0.8))


@effect("faded", "Faded photo", "color", "Pale and a little green, like an old photo", whole=True, long=4.0, mixes=True, strength=0.8, color=("#DDE3C4", "Color"), words="matte vintage washed out instagram retro")
def faded(p, s, n):
    return tint(contrast(saturated(p, 0.68), 0.72, 18), s.color, 0.14)


@effect("grey_flash", "Black and white beats", "color", "Jumps between color and black and white", long=2.0, strength=1.0, speed=0.35, words="monochrome switch beat")
def grey_flash(p, s, n):
    return mix(p, contrast(three(grey(p)), 1.25), s.strength) if int(n.at * pace(1, 6, s.speed)) % 2 == 0 else p


@effect("gold", "Gold", "color", "Everything shines like metal", long=2.5, mixes=True, strength=1.0, color="#D99A1E", speed=(0.3, "Movement"), words="metal chrome luxury shiny silver")
def gold(p, s, n):
    light = soft(grey(p), unit(p) * 0.004)
    now = n.at * pace(0.4, 5, s.speed)
    curve = np.arange(256) / 255
    shine = curve * 0.55 + 0.45 * (0.5 + 0.5 * np.sin(curve * 13 + now)) * np.clip(curve * 3, 0, 1)
    out = two_colors(cv2.LUT(light, (shine * 255).astype(np.uint8)), "#140A02", "#FFFBE8", s.color)
    return screen(out, cv2.convertScaleAbs(soft(cv2.subtract(out, (140, 140, 140, 0)), unit(p) * 0.02), alpha=0.9))
