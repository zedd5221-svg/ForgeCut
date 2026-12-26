"""Motion graphics that point at something, and shapes that move: arrows, circles, waves, panels."""

import math

import cv2
import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainterPath, QPolygonF

from .cards import FONT, SHADOW, _inside, _lines, _round
from .kinds import effect
from .letters import rows_in, stand_in
from .moves import back, both, bounce, clamp, coming, out, spring, staying
from .tools import between, dice, laid, pace, unit, wobble
from .writing import HEAVY, Pose, clear, drawn_until, ink_on, lay, pen, text_at, text_in

PLACE = {"x": (0.5, "Left, right"), "y": (0.5, "Up, down")}


def _hand(points: list[QPointF], seed: int, much: float) -> QPainterPath:
    """A line through these points, as if drawn by hand."""
    turn = dice(seed, 0, 41)
    path = QPainterPath(points[0])
    for a, b in zip(points, points[1:]):
        middle = (a + b) / 2 + QPointF(*(float(v) for v in turn.normal(0, much, 2)))
        path.quadTo(middle, b)
    return path


@effect("callout", "Label with a line", "graphic", "A dot marks a place, and a line leads from it to a label", long=4.0, text=("Look here\nThis is important", "Label, then more words"), font=FONT, x=(0.42, "Left, right"), y=(0.6, "Up, down"), angle=(-40.0, "Where the label is"), size=(0.45, "Size"), amount=(0.45, "How long the line is"), color=("#FFFFFF", "Text and line"), color2=("#FF3B5C", "Dot"), color3=("#14161C", "Box"), strength=SHADOW, words="point marker annotation pin explain feature product")
def callout(p, s, n):
    rows, side = _lines(s.text, "Here", 6), unit(p)
    (high, wide), tall = p.shape[:2], between(0.028, 0.09, s.size) * side
    spot, way = QPointF(s.x * wide, s.y * high), math.radians(s.angle)
    corner = spot + QPointF(math.cos(way), math.sin(way)) * between(0.1, 0.7, s.amount) * side
    right = math.cos(way) >= 0
    title = text_at(rows[0], s.font, tall, 0, 0, wide=wide * 0.5)
    more = text_at("\n".join(rows[1:]), s.font, tall * 0.62, 0, 0, wide=wide * 0.5) if rows[1:] else None
    long = max(title.wide, more.wide if more else 0) + 1.2 * tall
    down = 1.7 * tall + (more.step * len(more.rows) + 0.1 * tall if more else 0)
    corner.setX(min(max(corner.x(), 0.02 * wide + (0 if right else long)), 0.98 * wide - (long if right else 0)))
    corner.setY(min(max(corner.y(), 0.02 * high + down / 2), 0.98 * high - down / 2))
    left = corner.x() if right else corner.x() - long
    pop, line, box = (min(out(coming(n, k / 2, 0.45, 0.6)), both(clamp(staying(n, 0.6) * 1.6 - 0.3 * (2 - k)))) for k in range(3))

    def paint(q):
        if line > 0.01:
            q.setPen(pen(s.color, 0.09 * tall))
            q.drawLine(spot, spot + (corner - spot) * line)
        q.setPen(Qt.PenStyle.NoPen)
        ring = (n.at * 0.9) % 1
        q.setBrush(clear(s.color2, 0.5 * (1 - ring) * pop))
        q.drawEllipse(spot, tall * (0.3 + 0.75 * ring), tall * (0.3 + 0.75 * ring))
        q.setBrush(QColor(s.color))
        q.drawEllipse(spot, 0.36 * tall * pop, 0.36 * tall * pop)
        q.setBrush(QColor(s.color2))
        q.drawEllipse(spot, 0.24 * tall * pop, 0.24 * tall * pop)
        if box > 0.01:
            now = long * box
            area = QRectF(left if right else left + long - now, corner.y() - down / 2, now, down)
            q.setClipRect(area)
            q.fillRect(area, clear(s.color3, 0.9))
            q.fillRect(QRectF(left if right else left + long - 0.12 * tall, area.top(), 0.12 * tall, down), QColor(s.color2))
            title.left, title.first = left + 0.6 * tall, area.top() + 0.85 * tall
            title.write(q, s.color)
            if more:
                more.left, more.first = title.left, area.top() + 1.55 * tall + more.step / 2
                more.write(q, clear(s.color, 0.8))

    boxes = QRectF(left, corner.y() - down / 2, long, down).united(QRectF(spot.x() - 1.2 * tall, spot.y() - 1.2 * tall, 2.4 * tall, 2.4 * tall))
    return lay(p, paint, boxes, s.strength)


@effect("arrow_drawn", "Drawn arrow", "graphic", "An arrow is drawn by hand to a place", long=2.5, x=(0.55, "Left, right"), y=(0.55, "Up, down"), angle=(-150.0, "From where"), size=(0.5, "How long"), amount=(0.45, "How bent"), color=("#FFD23F", "Color"), speed=(0.5, "Speed"), text=("", "Words at its start"), font=("Segoe Print", "Font"), strength=SHADOW, words="point hand sketch doodle marker here curved")
def arrow_drawn(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    tip, way = QPointF(s.x * wide, s.y * high), math.radians(s.angle)
    long, thick = between(0.12, 0.7, s.size) * side, side * 0.013
    start = tip + QPointF(math.cos(way), math.sin(way)) * long
    turn = dice(s.seed, int(n.at * 8), 42)
    tremble = QPointF(*(float(v) for v in turn.normal(0, side * 0.0016, 2)))
    across = QPointF(-math.sin(way), math.cos(way)) * long * s.amount * 0.75
    middle = (tip + start) / 2 + across + tremble
    line = QPainterPath(start)
    line.quadTo(middle, tip)
    t = both(clamp((n.at + 1 / 60) * pace(0.8, 5, s.speed)))
    into = tip - middle
    into /= max(1e-6, math.hypot(into.x(), into.y()))
    head = min(long * 0.32, side * 0.09)
    rows = rows_in(s.text)
    text = text_at("\n".join(rows), s.font, side * 0.06, start.x(), 0, "center", 0.6 * wide) if rows else None
    if text:
        above = start.y() < tip.y()
        text.first = start.y() + (-(len(text.rows) - 0.4) * text.step if above else 0.7 * text.step)
        text.left = min(max(text.left, 0.02 * wide), 0.98 * wide - text.wide)

    def paint(q):
        q.strokePath(drawn_until(line, clamp(t * 1.3)), pen(s.color, thick))
        u = clamp(t * 1.3 * 3.5 - 3.3)
        if u > 0:
            for a in (2.5, -2.5):
                end = QPointF(into.x() * math.cos(a) - into.y() * math.sin(a), into.x() * math.sin(a) + into.y() * math.cos(a)) * head * u
                q.setPen(pen(s.color, thick))
                q.drawLine(tip, tip + end)
        if text:
            text.write(q, s.color, None, lambda sign: Pose(there=clamp(n.at * 20 - sign.number), size=0.7 + 0.3 * back(clamp((n.at * 20 - sign.number) / 4))))

    return lay(p, paint, None, s.strength, both(staying(n)))


@effect("circle_drawn", "Drawn circle", "graphic", "A pen draws a circle around something, or a line below it", long=2.5, shape=("circle", "What is drawn", {"circle": "A circle around it", "line": "A line below it", "box": "A box around it", "cross": "A cross over it"}), x=(0.5, "Left, right"), y=(0.45, "Up, down"), size=(0.45, "Size"), amount=(0.35, "How wide"), color=("#FF2F47", "Color"), speed=(0.5, "Speed"), strength=(0.25, "Shadow"), words="marker highlight red pen underline mark doodle sketch look")
def circle_drawn(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    down = between(0.06, 0.42, s.size) * side
    along, middle = down * between(0.6, 2.8, s.amount), QPointF(s.x * wide, s.y * high)
    turn, much = dice(s.seed, 0, 43), down * 0.05
    tremble = dice(s.seed, int(n.at * 8), 44).normal(0, side * 0.0013, 2)
    wave = turn.normal(0, 1, 8)
    lines = []
    if s.shape == "line":
        for k in range(2):
            y = middle.y() + down * (0.0 + 0.17 * k)
            ends = [QPointF(middle.x() - along, y + wave[k] * much), QPointF(middle.x() + along * 0.94, y + wave[k + 2] * much)]
            lines.append(_hand(ends if k == 0 else ends[::-1], s.seed + k, much))
    elif s.shape == "cross":
        for k in (-1, 1):
            lines.append(_hand([middle + QPointF(-along * k, -down), middle + QPointF(along * k, down)], s.seed + k + 1, much))
    elif s.shape == "box":
        points = [QPointF(*v) for v in ((-1, -1.06), (1.03, -0.97), (0.97, 1.04), (-1.04, 0.98), (-0.98, -1.12))]
        lines.append(_hand([middle + QPointF(v.x() * along, v.y() * down) for v in points], s.seed, much))
    else:
        path = QPainterPath()
        for k in range(75):  # a little more than twice around, never the same
            a = -2.2 + k / 74 * 2 * math.pi * 1.9
            far = 1 + 0.05 * math.sin(a * 1.5 + wave[0]) + 0.045 * (k / 74 - 0.5) * wave[1]
            spot = middle + QPointF(math.cos(a) * along * far, math.sin(a) * down * (far + 0.03 * wave[2]))
            path.lineTo(spot) if k else path.moveTo(spot)
        lines.append(path)
    t = both(clamp((n.at + 1 / 60) * pace(0.7, 5, s.speed)))

    def paint(q):
        q.translate(*(float(v) for v in tremble))
        for k, line in enumerate(lines):
            now = clamp(t * len(lines) - k)
            if now > 0:
                q.strokePath(drawn_until(line, now), pen(s.color, side * 0.012))

    return lay(p, paint, QRectF(middle.x() - along * 1.3, middle.y() - down * 1.3, along * 2.6, down * 2.6), s.strength, both(staying(n)))


@effect("map_pin", "Place", "graphic", "A pin falls onto the picture and shows the name of a place", long=3.5, text=("Manila\nPhilippines", "Place, then more words"), font=(HEAVY, "Font"), x=(0.5, "Left, right"), y=(0.55, "Up, down"), size=(0.45, "Size"), color=("#FFFFFF", "Text"), color2=("#FF3B47", "Pin"), strength=(0.5, "Shadow"), words="location map travel city country address gps")
def map_pin(p, s, n):
    rows, side = _lines(s.text, "", 4), unit(p)
    (high, wide), far = p.shape[:2], between(0.03, 0.12, s.size) * side
    foot, gone = QPointF(s.x * wide, s.y * high), both(1 - staying(n))
    t = coming(n, 0, 0.75)
    fall = (1 - bounce(t)) * (foot.y() + 3 * far)
    flat = 1 + 0.25 * max(0.0, 1 - abs(t - 0.42) * 9)
    title = text_at(rows[0], s.font, far * 1.15, foot.x(), foot.y() + 1.35 * far, "center", 0.86 * wide) if rows[0] else None
    more = text_at("\n".join(rows[1:]), s.font, far * 0.62, foot.x(), foot.y() + 2.4 * far, "center", 0.86 * wide) if rows[1:] else None

    def paint(q):
        ring = clamp((n.at - 0.32) / 0.7)
        if 0 < ring < 1:
            q.setPen(pen(clear(s.color2, 1 - ring), 0.1 * far))
            q.setBrush(Qt.BrushStyle.NoBrush)
            q.drawEllipse(foot, far * 2.2 * out(ring), far * 0.8 * out(ring))
        q.save()
        q.translate(foot - QPointF(0, fall))
        q.scale(flat, 1 / flat)
        pin = QPainterPath(QPointF(0, 0))
        pin.cubicTo(-0.5 * far, -0.9 * far, -far, -1.2 * far, -far, -1.9 * far)
        pin.arcTo(QRectF(-far, -2.9 * far, 2 * far, 2 * far), 180, -180)
        pin.cubicTo(far, -1.2 * far, 0.5 * far, -0.9 * far, 0, 0)
        q.fillPath(pin, QColor(s.color2))
        q.setPen(Qt.PenStyle.NoPen)
        q.setBrush(QColor(ink_on(s.color2)))
        q.drawEllipse(QPointF(0, -1.9 * far), 0.4 * far, 0.4 * far)
        q.restore()
        for k, text in enumerate((title, more)):
            if text:
                u = out(coming(n, 1, 0.6, 0.45 + 0.15 * k))
                text.write(q, s.color, None, lambda _, u=u: Pose(y=-0.7 * (1 - u), there=u))

    return lay(p, paint, None, s.strength, 1 - gone)


# Shapes


@effect("burst_pop", "Burst of lines", "graphic", "Short lines jump out around a place, like in a cartoon", long=0.9, x=(0.5, "Left, right"), y=(0.45, "Up, down"), size=(0.5, "Size"), amount=(0.4, "How many"), speed=(0.45, "Speed"), color=("#FFD23F", "First color"), color2=("#FFFFFF", "Second color"), strength=(1.0, "How solid"), words="pop click accent cartoon explode highlight spark impact")
def burst_pop(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    middle, many = QPointF(s.x * wide, s.y * high), round(between(6, 30, s.amount))
    far = between(0.08, 0.5, s.size) * side
    t = clamp((n.at + 1 / 60) * pace(0.7, 4.5, s.speed) / max(0.2, min(1.0, n.length)))

    def paint(q):
        start, end = far * (0.35 + 0.65 * out(clamp(t * 1.5 - 0.45))), far * (0.35 + 0.65 * out(clamp(t * 1.5)))
        for k in range(many):
            way = 2 * math.pi * (k + 0.5 * (s.seed % 2)) / many
            along, less = QPointF(math.cos(way), math.sin(way)), 1.0 if k % 2 == 0 else 0.78
            if end - start > 0.5:
                q.setPen(pen(s.color if k % 2 == 0 else s.color2, side * 0.013 * (1 - 0.6 * t)))
                q.drawLine(middle + along * start * less, middle + along * end * less)
        for k in range(many // 2):
            way = 2 * math.pi * (k + 0.25) / (many // 2)
            spot = middle + QPointF(math.cos(way), math.sin(way)) * far * 1.08 * out(t)
            q.setPen(Qt.PenStyle.NoPen)
            q.setBrush(QColor(s.color2 if k % 2 else s.color))
            q.drawEllipse(spot, side * 0.011 * (1 - t), side * 0.011 * (1 - t))

    return lay(p, paint, QRectF(middle.x() - far * 1.2, middle.y() - far * 1.2, 2.4 * far, 2.4 * far), 0, s.strength)


@effect("shapes_flat", "Flying shapes", "graphic", "Circles, triangles, crosses and waves float over the picture", long=4.0, fades=(0.3, 0.3), amount=(0.4, "How many"), size=(0.4, "Size"), speed=(0.4, "Speed"), color=("#FF5D8F", "First color"), color2=("#38D6C8", "Second color"), color3=("#FFD23F", "Third color"), strength=(0.95, "How solid"), words="geometric memphis abstract background pattern party retro 90s")
def shapes_flat(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    many, rate = round(between(5, 46, s.amount)), pace(0.02, 0.5, s.speed) if s.speed else 0.0
    turn = dice(s.seed, 0, 45).random((many, 6))

    def paint(q):
        for k, (a, b, c, d, e, f) in enumerate(turn):
            far = between(0.012, 0.07, s.size) * side * (0.5 + c)
            y = ((b - n.at * rate * (0.6 + 0.8 * d)) % 1.2 - 0.1) * high
            x = ((k + a) / many + 0.03 * math.sin(n.at * rate * 7 + e * 6)) * wide
            grow = out(coming(n, e, 0.5, 0.6))
            q.save()
            q.translate(x, y)
            q.rotate(360 * f + n.at * rate * 240 * (d - 0.5) * 2)
            q.scale(max(1e-3, grow), max(1e-3, grow))
            color, kind = (s.color, s.color2, s.color3)[k % 3], k % 6
            line = pen(color, far * 0.32)
            q.setPen(Qt.PenStyle.NoPen)
            q.setBrush(QColor(color))
            if kind == 0:
                q.drawEllipse(QPointF(0, 0), far, far)
            elif kind == 1:
                q.setBrush(Qt.BrushStyle.NoBrush)
                q.setPen(line)
                q.drawEllipse(QPointF(0, 0), far, far)
            elif kind == 2:
                q.drawPolygon(QPolygonF([QPointF(math.sin(v) * far * 1.2, -math.cos(v) * far * 1.2) for v in (0, 2.094, 4.189)]))
            elif kind == 3:
                q.setPen(line)
                q.drawLine(QPointF(-far, 0), QPointF(far, 0))
                q.drawLine(QPointF(0, -far), QPointF(0, far))
            elif kind == 4:
                path = QPainterPath(QPointF(-1.8 * far, 0))
                for m in range(4):
                    path.lineTo((-1.8 + 0.9 * (m + 1)) * far, (0.7 if m % 2 == 0 else 0.0) * far)
                q.strokePath(path, line)
            else:
                q.drawRect(QRectF(-far * 0.85, -far * 0.85, 1.7 * far, 1.7 * far))
            q.restore()

    return lay(p, paint, None, 0, s.strength)


@effect("waves", "Liquid waves", "graphic", "Colored waves rise from the bottom of the picture", long=4.0, size=(0.3, "How high"), amount=(0.45, "Size of the waves"), speed=(0.4, "Speed"), color=("#2F7BFF", "Front wave"), color2=("#38D6C8", "Middle wave"), color3=("#9B5CFF", "Back wave"), strength=(0.85, "How solid"), words="liquid water sea blob organic background fluid")
def waves(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    there, rate = min(out(coming(n, 0, 0.9)), both(staying(n, 0.6))), pace(0.4, 5, s.speed) if s.speed else 0.0

    def paint(q):
        for k, color in enumerate((s.color3, s.color2, s.color)):
            top = high - (between(0.05, 1.05, s.size) * high * (1 - 0.13 * k) + side * 0.03) * there + (1 - there) * side * 0.1
            tall = between(0.01, 0.13, s.amount) * side * (0.7 + 0.3 * there)
            path = QPainterPath(QPointF(0, high))
            for m in range(49):
                x = wide * m / 48
                u = x / side
                y = top + tall * (math.sin(u * (3.1 + k) + n.at * rate * (1 + 0.23 * k) + k * 2 + s.seed) + 0.5 * math.sin(u * (6.3 - k) - n.at * rate * 1.4 + k))
                path.lineTo(x, y)
            path.lineTo(wide, high)
            path.closeSubpath()
            q.fillPath(path, clear(color, 0.75 if k < 2 else 1.0))

    return lay(p, paint, None, 0, s.strength)


@effect("panels", "Color panels", "graphic", "Slanted panels in your colors run through the picture", long=1.4, color=("#2F3BFF", "First panel"), color2=("#38D6C8", "Second panel"), color3=("#FFD23F", "Third panel"), angle=(20.0, "Slanted"), amount=(0.6, "How wide"), strength=(1.0, "How solid"), words="stinger wipe transition swipe logo news brand")
def panels(p, s, n):
    high, wide = p.shape[:2]
    way = math.radians(s.angle)
    along, across = QPointF(math.cos(way), math.sin(way)), QPointF(-math.sin(way), math.cos(way))
    reach = abs(along.x()) * wide / 2 + abs(along.y()) * high / 2
    side_, broad = math.hypot(wide, high), between(0.2, 1.4, s.amount) * reach
    middle = QPointF(wide / 2, high / 2)

    def paint(q):
        q.setPen(Qt.PenStyle.NoPen)
        for k, color in enumerate((s.color3, s.color2, s.color)):
            t = both(clamp((n.share - 0.1 * k) / 0.8))
            lead = -reach + (2 * reach + broad) * t
            a, b = middle + along * (lead - broad), middle + along * lead
            q.setBrush(QColor(color))
            q.drawPolygon(QPolygonF([a - across * side_, b - across * side_, b + across * side_, a + across * side_]))

    return lay(p, paint, None, 0, s.strength)


@effect("dots", "Dancing dots", "graphic", "A grid of dots in which waves run", long=4.0, fades=(0.4, 0.4), size=(0.4, "Size of the dots"), amount=(0.45, "How many"), speed=(0.4, "Speed"), angle=(30.0, "Direction"), color=("#FFFFFF", "Color"), strength=(0.55, "How solid"), words="pattern grid halftone tech background abstract")
def dots(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    step = side / between(6, 26, s.amount)
    way, rate = math.radians(s.angle), pace(0.8, 9, s.speed) if s.speed else 0.0
    across, down = math.ceil(wide / step) + 1, math.ceil(high / step) + 1
    x, y = np.meshgrid((np.arange(across) - (across - 1) / 2) * step + wide / 2, (np.arange(down) - (down - 1) / 2) * step + high / 2)
    wave = np.sin((x * math.cos(way) + y * math.sin(way)) / side * 7 - n.at * rate + s.seed) + 0.4 * np.sin(y / side * 9 + n.at * rate * 0.6)
    far = step * between(0.06, 0.45, s.size) * (0.55 + 0.32 * wave)
    there = np.zeros((high, wide), np.uint8)
    for a, b, r in zip(x.ravel(), y.ravel(), far.ravel()):
        if r > 0.3:
            cv2.circle(there, (round(a * 16), round(b * 16)), round(r * 16), 255, -1, cv2.LINE_AA, 4)
    color = QColor(s.color)
    image = cv2.merge([cv2.convertScaleAbs(there, alpha=v / 255 * s.strength) for v in (color.blue(), color.green(), color.red(), 255)])
    return laid(p, image)


@effect("equalizer", "Jumping bars", "graphic", "Bars jump up and down as if they heard the music", long=4.0, fades=(0.25, 0.25), amount=(0.45, "How many"), size=(0.4, "How high"), speed=(0.5, "Speed"), y=(0.95, "Up, down"), color=("#38D6C8", "Bottom"), color2=("#9B5CFF", "Top"), shape=("bars", "Shape", {"bars": "Bars from the bottom", "middle": "Bars from the middle", "ring": "In a ring"}), strength=(0.95, "How solid"), words="music audio spectrum sound wave visualizer podcast beat")
def equalizer(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    many = round(between(12, 80, s.amount))
    rate, tall = pace(1.2, 9, s.speed) if s.speed else 0.0, between(0.05, 0.6, s.size) * side
    beat = 0.7 + 0.3 * abs(math.sin(n.at * rate * 0.8))
    heights = []
    for k in range(many):
        u = k / max(1, many - 1)
        shape = math.exp(-(((u if s.shape == "bars" else abs(u - 0.5) * 2) - 0.2) ** 2) * 2.2)
        jump = 0.5 + 0.5 * wobble(n.at + 20, rate * (0.8 + 0.9 * u), s.seed, k)
        heights.append(max(0.03, min(1.0, shape * jump * beat * 1.25)))
    a, b = QColor(s.color), QColor(s.color2)

    def paint(q):
        q.setPen(Qt.PenStyle.NoPen)
        step = wide / many
        for k, h in enumerate(heights):
            q.setBrush(QColor.fromRgbF(*(u + (v - u) * h for u, v in zip(a.getRgbF()[:3], b.getRgbF()[:3]))))
            if s.shape == "ring":
                q.save()
                q.translate(wide / 2, high * (0.5 if s.y > 0.94 else s.y))
                q.rotate(360 * k / many)
                far = side * 0.2
                broad = 2 * math.pi * far / many * 0.62
                q.drawRoundedRect(QRectF(-broad / 2, -far - tall * h * 0.6, broad, tall * h * 0.6 + broad), broad / 2, broad / 2)
                q.restore()
            elif s.shape == "middle":
                middle = high * (0.5 if s.y > 0.94 else s.y)
                q.drawRoundedRect(QRectF(step * (k + 0.19), middle - tall * h / 2, step * 0.62, tall * h), step * 0.31, step * 0.31)
            else:
                q.drawRoundedRect(QRectF(step * (k + 0.19), high * s.y - tall * h, step * 0.62, tall * h), step * 0.2, step * 0.2)

    return lay(p, paint, None, 0, s.strength)


@effect("frame_drawn", "Frame that draws itself", "graphic", "Lines run around the picture until they are a frame", long=4.0, color=("#FFFFFF", "First line"), color2=("#FFD23F", "Second line"), size=(0.35, "Distance from the edge"), amount=(0.35, "How thick"), speed=(0.4, "Speed"), text=("", "Words in the frame"), font=("Georgia", "Font"), strength=(0.4, "Shadow"), words="border elegant wedding title line rectangle")
def frame_drawn(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    t = min(both(clamp((n.at + 1 / 60) * pace(0.35, 3, s.speed))), both(staying(n, 0.7)))
    room, thick = between(0.02, 0.2, s.size) * side, between(0.002, 0.022, s.amount) * side
    lines = []
    for k in range(2):
        far = room + k * thick * 3.2
        box = QRectF(far, far, wide - 2 * far, high - 2 * far)
        path = QPainterPath(box.topLeft() if k == 0 else box.bottomRight())
        for corner in (box.topRight(), box.bottomRight(), box.bottomLeft(), box.topLeft()) if k == 0 else (box.bottomLeft(), box.topLeft(), box.topRight(), box.bottomRight()):
            path.lineTo(corner)
        lines.append(path)
    text = text_in(p, s.text, s.font, 0.13, 0.5, 0.5, most_wide=0.7) if s.text.strip() else None

    def paint(q):
        for k, (path, color) in enumerate(zip(lines, (s.color, s.color2))):
            if t > 0:
                q.strokePath(_part(path, t), pen(color, thick * (1.0 if k == 0 else 0.5), False))
        if text:
            text.write(q, s.color, None, lambda sign: Pose(there=clamp(t * 3 - 1.6 - sign.number * 0.02), y=0.3 * (1 - clamp(t * 3 - 1.6))))

    return lay(p, paint, None, s.strength)


def _part(path: QPainterPath, share: float) -> QPainterPath:
    """The first part of a line with sharp corners."""
    points = [QPointF(e.x, e.y) for e in (path.elementAt(k) for k in range(path.elementCount()))]
    left, done = path.length() * share, QPainterPath(points[0])
    for a, b in zip(points, points[1:]):
        long = math.hypot(b.x() - a.x(), b.y() - a.y())
        done.lineTo(a + (b - a) * min(1.0, left / max(1e-6, long)))
        left -= long
        if left <= 0:
            break
    return done


@effect("logo_ring", "Logo reveal", "graphic", "Rings and lines jump out, and leave your logo with a name", long=3.5, text=("Your name", "Name below it"), media_id=("", "Your logo"), font=(HEAVY, "Font"), color=("#FFFFFF", "Text"), color2=("#5B7CFF", "First ring"), color3=("#FFD23F", "Second ring"), size=(0.5, "Size"), amount=(0.0, "Dark behind it"), strength=SHADOW, x=(0.5, "Left, right"), y=(0.45, "Up, down"), words="brand intro outro company picture png")
def logo_ring(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    far, middle = between(0.08, 0.36, s.size) * side, QPointF(s.x * wide, s.y * high)
    film = n.film if isinstance(n.film, np.ndarray) else stand_in("LOGO", True)
    rows = rows_in(s.text)
    text = text_at("\n".join(rows), s.font, far * 0.42, middle.x(), middle.y() + far * 1.5, "center", 0.9 * wide) if rows else None
    gone, pop = both(1 - staying(n)), coming(n, 1, 0.8, 0.45)

    def paint(q):
        if s.amount:
            q.fillRect(QRectF(0, 0, wide, high), clear("#0C0E14", s.amount * out(coming(n, 0, 0.4))))
        for k, color in enumerate((s.color2, s.color3)):
            t = clamp((n.at - 0.12 * k + 1 / 60) / 0.75)
            if 0 < t < 1:
                q.setBrush(Qt.BrushStyle.NoBrush)
                q.setPen(pen(clear(color, 1 - t * t), far * 0.5 * (1 - t) + 1))
                q.drawEllipse(middle, far * 1.75 * out(t), far * 1.75 * out(t))
        t = clamp((n.at - 0.3) / 0.6)
        if 0 < t < 1:
            for k in range(16):
                way = 2 * math.pi * k / 16
                along = QPointF(math.cos(way), math.sin(way))
                q.setPen(pen(s.color3 if k % 2 else s.color2, far * 0.05 * (1 - 0.5 * t)))
                q.drawLine(middle + along * far * (1.1 + 0.9 * out(clamp(t * 1.4 - 0.4))), middle + along * far * (1.1 + 0.9 * out(clamp(t * 1.4))))
        if pop > 0:
            tall, broad = film.shape[:2]
            by = 2 * far / max(tall, broad) * max(1e-3, spring(pop))
            box = QRectF(middle.x() - broad * by / 2, middle.y() - tall * by / 2, broad * by, tall * by)
            q.save()
            q.translate(middle)
            q.rotate(-120 * (1 - out(pop)))
            q.translate(-middle)
            _inside(q, _round(box, 0), film)
            q.restore()
        if text:
            u = out(coming(n, 1, 0.6, 0.9))
            q.setClipRect(QRectF(0, text.first - 0.75 * text.step, wide, len(text.rows) * text.step * 1.2))
            text.write(q, s.color, None, lambda _: Pose(y=-1.2 * (1 - u), there=u))

    return lay(p, paint, None, s.strength, 1 - gone)
