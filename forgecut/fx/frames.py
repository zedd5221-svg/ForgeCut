"""Frames and text around the picture."""

import math
from functools import lru_cache

import cv2
import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainterPath, QPen

from .kinds import effect
from .letters import font, line, sheet
from .tools import between, clouds, dice, inked, laid, masked, pace, screen, shifted, soft, solid, three, unit, view, wobble


@effect("camcorder", "Camcorder", "frame", "REC, the battery and the time, like in a camera", whole=True, long=4.0, strength=1.0, text=("REC", "Text"), color="#FFFFFF", sides=False, words="viewfinder recording camera screen vlog")
def camcorder(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    thick, edge, corner = max(1.0, side * 0.005), side * 0.06, side * 0.09

    def write(q):
        q.setPen(QPen(QColor(s.color), thick))
        for x, way in ((edge, 1), (wide - edge, -1)):
            for y, down in ((edge, 1), (high - edge, -1)):
                q.drawLine(QPointF(x, y), QPointF(x + way * corner, y))
                q.drawLine(QPointF(x, y), QPointF(x, y + down * corner))
        middle, small = QPointF(wide / 2, high / 2), side * 0.025
        q.drawLine(QPointF(middle.x() - small, middle.y()), QPointF(middle.x() + small, middle.y()))
        q.drawLine(QPointF(middle.x(), middle.y() - small), QPointF(middle.x(), middle.y() + small))
        q.setFont(font("Consolas", side * 0.05, True))
        q.drawText(QPointF(edge + side * 0.085, edge + side * 0.075), s.text or "REC")
        at = int(n.at * 25)
        q.drawText(QPointF(edge + side * 0.03, high - edge - side * 0.035), f"00:{at // 1500:02}:{at // 25 % 60:02}:{at % 25:02}")
        box = QRectF(wide - edge - side * 0.13, edge + side * 0.04, side * 0.085, side * 0.04)
        q.drawRect(box)
        q.fillRect(QRectF(box.right(), box.top() + side * 0.012, side * 0.009, side * 0.016), QColor(s.color))
        q.fillRect(QRectF(box.left() + thick * 1.5, box.top() + thick * 1.5, (box.width() - thick * 3) * 0.65, box.height() - thick * 3), QColor(s.color))
        if n.at % 1 < 0.6:
            q.setPen(Qt.PenStyle.NoPen)
            q.setBrush(QColor("#FF3B30"))
            q.drawEllipse(QPointF(edge + side * 0.05, edge + side * 0.058), side * 0.018, side * 0.018)

    return laid(p, _seen(sheet(wide, high, write), s.strength))


def _seen(image: np.ndarray, much: float) -> np.ndarray:
    return image if much >= 1 else cv2.convertScaleAbs(image, alpha=much)


@effect("film_strip", "Film strip", "frame", "Holes on both sides, like real film", whole=True, long=4.0, strength=1.0, color="#0C0A0A", speed=(0.0, "Runs"), amount=(0.4, "Trembling"), sides=False, words="perforation 35mm analog movie")
def film_strip(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    band, tall = side * 0.115, side * 0.09
    turn = dice(s.seed, int(n.at * 14))
    out = view(p, 1 - 2 * band / wide if wide <= high else 1, 0, 0, turn.normal(0, 0.003) * side * s.amount, border=cv2.BORDER_REFLECT_101)
    move = (n.at * pace(0.2, 5, s.speed) * tall) % tall if s.speed else 0

    def write(q):
        q.setPen(Qt.PenStyle.NoPen)
        for x in (0.0, wide - band):
            q.fillRect(QRectF(x, 0, band, high), QColor(s.color))
            q.setBrush(QColor("#EDE6D6"))
            for k in range(-1, math.ceil(high / tall) + 1):
                q.drawRoundedRect(QRectF(x + band * 0.28, k * tall + move + tall * 0.2, band * 0.44, tall * 0.6), side * 0.009, side * 0.009)

    return laid(out, _seen(sheet(wide, high, write), s.strength))


@effect("polaroid", "Instant photo", "frame", "A white frame with a line of text", long=3.0, color=("#FBF9F4", "Frame"), color2=("#D8C7AE", "Around it"), text=("", "Text"), angle=(-3.0, "Turned"), size=(0.6, "Size"), sides=False, strength=(1.0, "Strength"), words="photo picture instax memory")
def polaroid(p, s, n):
    high, wide = p.shape[:2]
    scale = between(0.55, 0.95, s.size)
    turn = max(-25.0, min(25.0, s.angle))
    to = cv2.getRotationMatrix2D((wide / 2, high / 2), turn, 1)
    out = solid(p, s.color2)
    w, h = wide * scale, high * scale
    edge, foot = 0.045 * min(w, h), 0.17 * min(w, h)
    top = (high - h - foot + edge) / 2
    paper = np.zeros((high, wide), np.uint8)

    def corners(x, y, a, b):
        points = np.array([[x, y, 1], [x + a, y, 1], [x + a, y + b, 1], [x, y + b, 1]]) @ to.T
        return np.round(points * 16).astype(np.int32)

    left = (wide - w) / 2
    cv2.fillConvexPoly(paper, corners(left - edge, top - edge, w + 2 * edge, h + edge + foot), 255, cv2.LINE_AA, 4)
    shade = soft(paper, unit(p) * 0.02)
    out = inked(out, shifted(shade, 0, unit(p) * 0.012, cv2.BORDER_CONSTANT), "#000000", 0.4)
    out = inked(out, paper, s.color)
    small = cv2.warpAffine(p, to[:, :2] @ np.array([[scale, 0, left], [0, scale, top]]) + np.array([[0, 0, to[0, 2]], [0, 0, to[1, 2]]]), (wide, high), flags=cv2.INTER_AREA)
    inner = np.zeros((high, wide), np.uint8)
    cv2.fillConvexPoly(inner, corners(left, top, w, h), 255, cv2.LINE_AA, 4)
    out = masked(out, small, inner)
    if s.text:

        def write(q):
            q.translate(wide / 2, high / 2)
            q.rotate(-turn)
            q.translate(-wide / 2, -high / 2)
            q.setFont(font("Segoe Print", foot * 0.5))
            q.setPen(QColor("#2B2A33"))
            q.drawText(QRectF(left, top + h, w, foot), Qt.AlignmentFlag.AlignCenter, s.text)

        out = laid(out, sheet(wide, high, write))
    return out if s.strength >= 1 else cv2.addWeighted(p, 1 - s.strength, out, s.strength, 0)


@effect("border", "Border", "frame", "A plain frame", whole=True, long=4.0, color="#FFFFFF", size=(0.3, "Width"), amount=(0.0, "Round corners"), strength=(1.0, "Strength"), sides=False, words="frame white edge outline")
def border(p, s, n):
    high, wide = p.shape[:2]
    return laid(p, _seen(_plain_frame(wide, high, round(between(0.005, 0.12, s.size) * unit(p), 1), round(s.amount * 0.25 * unit(p), 1), s.color), s.strength))


@lru_cache(maxsize=4)
def _plain_frame(wide: int, high: int, edge: float, round_: float, color: str) -> np.ndarray:
    path = QPainterPath()
    path.addRect(QRectF(0, 0, wide, high))
    path.addRoundedRect(QRectF(edge, edge, wide - 2 * edge, high - 2 * edge), round_, round_)
    return sheet(wide, high, lambda q: q.fillPath(path, QColor(color)))


@lru_cache(maxsize=4)
def _tube(high: int, wide: int, edge: float, thick: float) -> tuple[np.ndarray, np.ndarray]:
    """The tube, and the light around it."""
    round_ = min(high, wide) * 0.05
    tube = sheet(wide, high, lambda q: (q.setPen(QPen(QColor("#FFFFFF"), thick)), q.drawRoundedRect(QRectF(edge, edge, wide - 2 * edge, high - 2 * edge), round_, round_)))[..., 3].copy()
    return tube, three(cv2.add(cv2.convertScaleAbs(soft(tube, thick * 1.6), alpha=1.1), cv2.convertScaleAbs(soft(tube, thick * 6), alpha=1.7)))


@effect("neon_frame", "Neon frame", "frame", "A glowing tube around the picture", whole=True, long=4.0, color="#FF2FD0", color2="#27E1FF", size=(0.3, "Distance to the edge"), amount=(0.4, "Width"), speed=(0.4, "Movement"), strength=1.0, sides=False, words="glow light border cyberpunk")
def neon_frame(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    edge, thick = between(0.02, 0.12, s.size) * side, max(1.0, between(0.004, 0.016, s.amount) * side)
    tube, light = _tube(high, wide, round(edge, 1), round(thick, 1))
    turn = n.at * pace(0.3, 5, s.speed)
    x, y = np.meshgrid(np.linspace(-1, 1, 48), np.linspace(-1, 1, 48))
    part = cv2.resize(((0.5 + 0.5 * np.sin(np.arctan2(y, x) + turn)) * 255).astype(np.uint8), (wide, high), interpolation=cv2.INTER_LINEAR)
    tone = masked(solid(p, s.color), solid(p, s.color2), part)
    beat = 0.92 + 0.08 * wobble(n.at, 9, s.seed)
    glow = cv2.multiply(tone, light, scale=beat / 255)
    return screen(screen(p, cv2.convertScaleAbs(glow, alpha=s.strength)), three(cv2.convertScaleAbs(tube, alpha=0.85 * s.strength)))


@effect("torn_edge", "Torn paper", "frame", "The picture on torn paper", whole=True, long=4.0, color=("#F7F1E3", "Paper"), size=(0.35, "Width"), amount=(0.5, "How rough"), strength=(1.0, "Strength"), sides=False, words="rip collage scrapbook edge")
def torn_edge(p, s, n):
    shade, white, paper = _torn(*p.shape[:2], s.seed, round(s.size, 3), round(s.amount, 2))
    out = inked(inked(p, shade, "#000000", 0.35 * s.strength), white, "#FFFFFF", s.strength)
    return inked(out, paper, s.color, s.strength)


@lru_cache(maxsize=4)
def _torn(high: int, wide: int, seed: int, size: float, amount: float) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    rough = clouds(high, wide, seed, cells=14) - 0.5
    fine = clouds(high, wide, seed + 5, cells=34) - 0.5
    rows, columns = rough.shape
    x = np.minimum(np.arange(columns), np.arange(columns)[::-1]) / min(rows, columns)
    y = np.minimum(np.arange(rows), np.arange(rows)[::-1]) / min(rows, columns)
    far = np.minimum(x[None, :], y[:, None]) + (rough * 0.05 + fine * 0.025) * amount * 1.6
    edge = between(0.01, 0.13, size)
    as_edge = lambda at, sharp: cv2.resize((np.clip((at - far) * sharp, 0, 1) * 255).astype(np.uint8), (wide, high), interpolation=cv2.INTER_CUBIC)  # noqa: E731
    return soft(as_edge(edge + 0.03, 60), min(high, wide) * 0.008), as_edge(edge + 0.014, 130), as_edge(edge, 130)


@effect("progress", "Progress bar", "frame", "Shows how far the video is", whole=True, long=4.0, color="#FF3B5C", color2=("#FFFFFF", "Behind it"), size=(0.3, "Height"), y=(1.0, "Up, down"), strength=(1.0, "Strength"), sides=False, words="time loading retention youtube")
def progress(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    tall = max(2, round(between(0.004, 0.035, s.size) * side))
    top, out = round((high - tall) * s.y), p.copy()
    part, end = out[top : top + tall], wide * n.share
    part[:] = cv2.addWeighted(part, 1 - 0.3 * s.strength, solid(part, s.color2), 0.3 * s.strength, 0)
    whole = int(end)
    bar = solid(part, s.color)
    part[:, :whole] = cv2.addWeighted(part, 1 - s.strength, bar, s.strength, 0)[:, :whole]
    if whole < wide:
        share = (end - whole) * s.strength
        part[:, whole] = np.round(part[:, whole] * (1 - share) + bar[:, whole] * share)
    return out


@effect("ticker", "Moving text", "frame", "A band with text that runs through", long=4.0, text=("BREAKING NEWS", "Text"), color=("#D7263D", "Band"), color2=("#FFFFFF", "Text color"), speed=0.4, size=(0.4, "Height"), y=(0.84, "Up, down"), strength=(1.0, "Strength"), fades=(0.2, 0.2), sides=False, words="news banner marquee scroll headline")
def ticker(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    tall = max(8, round(between(0.05, 0.16, s.size) * side))
    text = line((s.text or "NEWS") + "   •   ", "Segoe UI", tall, s.color2)
    top, by = round((high - tall) * s.y), n.at * pace(0.12, 1.5, s.speed) * side
    many = math.ceil(wide / text.shape[1]) + 2
    row = np.tile(text, (1, many, 1))
    row = shifted(row, -(by % text.shape[1]), 0, cv2.BORDER_CONSTANT)[:, :wide]
    out = p.copy()
    part = out[top : top + tall]
    band = laid(solid(part, s.color), row[: len(part)])
    part[:] = cv2.addWeighted(part, 1 - s.strength, band, s.strength, 0)
    return out


@effect("countdown", "Countdown", "frame", "Counts down, like before an old film", long=3.0, color="#F4EBD5", color2=("#1C1A18", "Lines"), amount=(0.6, "How solid"), text=("", "At the end"), mixes=False, sides=False, words="3 2 1 leader film start timer")
def countdown(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    number = max(1, math.ceil(n.left - 1e-6)) - bool(s.text)  # a text has the last second for itself
    text = str(number) if number else s.text
    part = 1 - (n.left % 1 or 1)
    out = cv2.addWeighted(p, 1 - s.amount, solid(p, s.color), s.amount, 0)

    def write(q):
        middle, big = QPointF(wide / 2, high / 2), side * 0.36
        pen = QPen(QColor(s.color2), max(1.0, side * 0.006))
        sweep = QPainterPath(middle)
        reach = math.hypot(wide, high)
        sweep.arcTo(QRectF(middle.x() - reach, middle.y() - reach, 2 * reach, 2 * reach), 90, -360 * part)
        shade = QColor(s.color2)
        shade.setAlphaF(0.28)
        q.fillPath(sweep, shade)
        q.setPen(pen)
        q.drawEllipse(middle, big, big)
        q.drawEllipse(middle, big * 0.86, big * 0.86)
        q.drawLine(QPointF(0, middle.y()), QPointF(wide, middle.y()))
        q.drawLine(QPointF(middle.x(), 0), QPointF(middle.x(), high))
        q.setFont(font("Segoe UI Black", side * (0.42 if len(text) < 3 else 0.9 / len(text))))
        q.drawText(QRectF(0, 0, wide, high), Qt.AlignmentFlag.AlignCenter, text)

    return laid(out, sheet(wide, high, write))


@effect("big_word", "Big word", "frame", "One word fills the picture and shakes", long=0.8, text=("WOW", "Text"), color="#FFE600", color2=("#000000", "Edge"), size=(0.6, "Size"), speed=(0.5, "Shaking"), angle=(-6.0, "Turned"), y=(0.5, "Up, down"), strength=(1.0, "Strength"), sides=False, words="text impact meme title boom")
def big_word(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    text = s.text or "WOW"
    come = 1 + 1.1 * math.exp(-n.at * 16)
    x, y = (0.012 * side * s.speed * wobble(n.at, 14, s.seed, k) for k in range(2))

    def write(q):
        letters = font("Segoe UI Black", 100)
        path = QPainterPath()
        path.addText(QPointF(0, 0), letters, text)
        box = path.boundingRect()
        scale = between(0.4, 0.96, s.size) * min(wide / box.width(), high * 0.6 / box.height()) * come
        q.translate(wide / 2 + x, high * s.y + y)
        q.rotate(s.angle)
        q.scale(scale, scale)
        q.translate(-box.center())
        q.setPen(QPen(QColor(s.color2), 13, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        q.drawPath(path)
        q.setPen(Qt.PenStyle.NoPen)
        q.fillPath(path, QColor(s.color))

    return laid(p, _seen(sheet(wide, high, write), s.strength * min(1.0, n.at * 20 + 0.2)))


@effect("viewfinder", "Focus frame", "frame", "A camera looks for its focus", long=1.6, color="#5DFF7A", x=0.5, y=0.42, size=0.4, strength=(1.0, "Strength"), sides=False, words="autofocus photo camera target lock")
def viewfinder(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    big = between(0.08, 0.4, s.size) * side * (1 + 0.45 * math.exp(-n.at * 7) * math.cos(n.at * 22))
    done = n.at > 0.45
    blink = done and n.at < 0.95 and int((n.at - 0.45) * 12) % 2 == 1

    def write(q):
        if blink:
            return
        q.setPen(QPen(QColor(s.color if done else "#FFFFFF"), max(1.0, side * 0.006)))
        for a in (-1, 1):
            for b in (-1, 1):
                corner = QPointF(wide * s.x + a * big, high * s.y + b * big)
                q.drawLine(corner, corner - QPointF(a * big * 0.4, 0))
                q.drawLine(corner, corner - QPointF(0, b * big * 0.4))

    out = soft(p, 0.02 * side * math.exp(-n.at * 6) * s.strength)
    return laid(out, _seen(sheet(wide, high, write), s.strength))


