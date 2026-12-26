"""Motion graphics with numbers. They take the last number of a line of text, and count up to it."""

import math

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainterPath, QPolygonF

from .cards import FONT, MIDDLE, SHADOW, _lines, _round
from .kinds import effect
from .letters import Amount, amount_in
from .moves import both, clamp, coming, out, spring, staying
from .tools import between, pace, unit
from .writing import HEAVY, Pose, clear, drawn_until, ink_on, lay, pen, text_at, text_in

NUMBERS = "A name and a number in a line"


def _amounts(text: str, most: int = 12) -> list[Amount]:
    return [a for row in _lines(text, "", most) if (a := amount_in(row))]


@effect("counter", "Counting number", "graphic", "A large number counts up, with a word below it", long=3.5, text=("$12,500\nin one month", "The number, then a word"), font=(HEAVY, "Font"), color=("#FFFFFF", "Number"), color2=("#FFD23F", "Word"), size=(0.55, "Size"), speed=(0.45, "Counting speed"), strength=SHADOW, **MIDDLE, words="count number statistics money followers percent up")
def counter(p, s, n):
    rows = _lines(s.text)
    amount = amount_in(rows[0])
    t, gone = out(clamp((n.at + 1 / 60) * pace(0.25, 2.4, s.speed))), both(1 - staying(n))
    end = rows[0] if amount is None else amount.at(1)
    full = text_in(p, end, s.font, between(0.12, 0.55, s.size), s.x, s.y, most_wide=0.9)
    if full is None:
        return p
    now = text_at(rows[0] if amount is None else (f"{amount.name} " if amount.name else "") + amount.at(t), s.font, full.tall, s.x * p.shape[1], s.y * p.shape[0], "center", p.shape[1] * 0.92)
    hit = max(0.0, 1 - abs(t - 1) * 30) * max(0.0, 1 - clamp((n.at * pace(0.25, 2.4, s.speed) - 1) * 3))
    tall = full.tall
    more = text_at("\n".join(rows[1:]), s.font, tall * 0.3, s.x * p.shape[1], s.y * p.shape[0] + 0.72 * tall, "center", p.shape[1] * 0.9) if rows[1:] else None
    come = out(coming(n, 0, 0.4))

    def paint(q):
        now.write(q, s.color, None, lambda _: Pose(size=1 + 0.05 * hit, y=0.25 * (1 - come)))
        if more:
            u = out(coming(n, 1, 0.6, 0.35))
            more.write(q, s.color2, None, lambda _: Pose(y=0.8 * (1 - u), there=u))

    return lay(p, paint, None, s.strength, come * (1 - gone))


@effect("chart_rows", "Bar chart", "graphic", "Bars run to the right, and their numbers count along", long=4.5, text=("Coffee 82 %\nTea 47 %\nWater 65 %", NUMBERS), font=FONT, color=("#2F7BFF", "Bars"), color2=("#FFD23F", "The longest one"), color3=("#FFFFFF", "Text"), size=(0.5, "Size"), amount=(0.7, "Dark behind it"), strength=(0.35, "Shadow"), **MIDDLE, words="graph statistics data survey poll percent infographic numbers")
def chart_rows(p, s, n):
    found, side = _amounts(s.text), unit(p)
    if not found:
        return p
    (high, wide), many = p.shape[:2], len(found)
    long = min(0.79 * wide, between(0.6, 1.6, s.size) * side)
    step = min(long * 0.17, 0.82 * high / (many + 0.6))
    tall = step * 0.36
    top, left = s.y * high - step * many / 2, s.x * wide - long / 2
    most = max(1e-9, max(abs(a.value) for a in found))
    if most <= 100 and all("%" in a.after for a in found):  # shares: a full bar is all of it
        most = 100
    first = max(range(many), key=lambda k: found[k].value)
    gone, grow = both(1 - staying(n)), out(coming(n, 0, 0.5))
    room = 0.5 * step

    def paint(q):
        if s.amount:
            q.fillPath(_round(QRectF(left - room, top - room, long + 2 * room, step * many + 2 * room), 0.5 * step), clear("#101218", 0.9 * s.amount * grow))
        for k, a in enumerate(found):
            t = out(coming(n, k / max(1, many - 1), 1.3, 0.6)) if many > 1 else out(coming(n, 0, 1.3))
            y = top + step * k
            if a.name and (name := text_at(a.name, s.font, tall, left, y + tall * 0.55, wide=long * 0.7)):
                name.write(q, s.color3, None, lambda _, t=t: Pose(there=clamp(t * 3)))
            if number := text_at(a.at(t), s.font, tall, left + long, y + tall * 0.55, "right"):
                number.write(q, s.color3, None, lambda _, t=t: Pose(there=clamp(t * 3)))
            bar = QRectF(left, y + 0.46 * step, long, 0.3 * step)
            q.fillPath(_round(bar, bar.height() / 2), clear(s.color3, 0.16 * grow))
            now = max(bar.height(), long * abs(a.value) / most * t)
            if t > 0.01:
                q.fillPath(_round(QRectF(bar.left(), bar.top(), now, bar.height()), bar.height() / 2), QColor(s.color2 if k == first else s.color))

    return lay(p, paint, QRectF(left - room, top - room, long + 2 * room, step * many + 2 * room), s.strength, 1 - gone)


@effect("chart_line", "Line chart", "graphic", "A line draws itself from number to number", long=4.5, text=("Jan 12\nFeb 19\nMar 15\nApr 34\nMay 58", NUMBERS), font=FONT, color=("#34E3A0", "Line"), color2=("#FFFFFF", "Text"), color3=("#101218", "Behind it"), size=(0.5, "Size"), amount=(0.75, "Dark behind it"), strength=(0.35, "Shadow"), **MIDDLE, words="graph growth stock curve statistics data trend up")
def chart_line(p, s, n):
    found, side = _amounts(s.text, 24), unit(p)
    if len(found) < 2:
        return p
    high, wide = p.shape[:2]
    long = min(0.75 * wide, between(0.6, 1.6, s.size) * side)
    down = min(0.62 * high, long * 0.5)
    left, top = s.x * wide - long / 2, s.y * high - down / 2
    low, most = min(0.0, *(a.value for a in found)), max(a.value for a in found)
    tall, room = min(down * 0.09, long / len(found) * 0.34), down * 0.14
    spots = [QPointF(left + long * k / (len(found) - 1), top + down - down * 0.86 * (a.value - low) / max(1e-9, most - low)) for k, a in enumerate(found)]
    line = QPainterPath(spots[0])
    for a, b in zip(spots, spots[1:]):
        half = (b.x() - a.x()) * 0.45
        line.cubicTo(a + QPointF(half, 0), b - QPointF(half, 0), b)
    grow, gone = out(coming(n, 0, 0.5)), both(1 - staying(n))
    t = both(clamp((n.at - 0.25) / max(0.5, min(2.2, n.length * 0.55))))
    now = line.pointAtPercent(t)
    share = clamp((now.x() - left) / long) * (len(found) - 1)
    box = QRectF(left - room * 1.6, top - room * 1.4, long + 3.2 * room, down + room * 1.4 + tall * 2.6)

    def paint(q):
        if s.amount:
            q.fillPath(_round(box, room), clear(s.color3, 0.95 * s.amount * grow))
        q.setPen(pen(clear(s.color2, 0.14 * grow), side * 0.0025))
        for k in range(4):
            y = top + down * (0.14 + 0.86 * k / 3)
            q.drawLine(QPointF(left, y), QPointF(left + long * grow, y))
        drawn = drawn_until(line, t)
        below = QPainterPath(drawn)
        below.lineTo(now.x(), top + down)
        below.lineTo(left, top + down)
        shade = QLinearGradient(0, top, 0, top + down)
        shade.setColorAt(0, clear(s.color, 0.45))
        shade.setColorAt(1, clear(s.color, 0.0))
        q.fillPath(below, shade)
        q.strokePath(drawn, pen(s.color, side * 0.0095))
        for k, a in enumerate(found):
            there = clamp((share - k) * 5 + 0.6) * grow
            if a.name and (name := text_at(a.name, s.font, tall, spots[k].x(), top + down + tall * 1.3, "center", long / (len(found) - 1) * 0.95)):
                name.write(q, s.color2, None, lambda _, there=there: Pose(there=0.35 * grow + 0.65 * there))
        q.setPen(pen(s.color, side * 0.006))
        q.setBrush(QColor(s.color2))
        q.drawEllipse(now, side * 0.013, side * 0.013)
        k = min(len(found) - 2, int(share))
        here = found[k].value + (found[k + 1].value - found[k].value) * (share - k)
        last = found[-1]
        value = Amount("", here, last.before, last.after, last.decimals, last.comma).at(1)
        if number := text_at(value, s.font, tall * 1.7, min(max(now.x(), left + tall), left + long - tall), now.y() - tall * 1.9, "center"):
            number.write(q, s.color2)

    return lay(p, paint, box, s.strength, 1 - gone)


@effect("chart_ring", "Ring chart", "graphic", "A ring fills up. With several lines, each gets a part of it", long=4.0, text=("Done 72 %", "One number, or a line for each part"), font=(HEAVY, "Font"), color=("#FF5D8F", "First part"), color2=("#5B7CFF", "Second part"), color3=("#FFC93D", "Third part"), size=(0.5, "Size"), amount=(0.45, "How thick"), strength=(0.4, "Shadow"), **MIDDLE, words="donut pie percent circle progress share statistics")
def chart_ring(p, s, n):
    found, side = _amounts(s.text, 6), unit(p)
    if not found:
        return p
    high, wide = p.shape[:2]
    far, middle = between(0.1, 0.4, s.size) * side, QPointF(s.x * wide, s.y * high)
    thick = between(0.08, 0.42, s.amount) * far
    size, gone = out(coming(n, 0, 0.5)), both(1 - staying(n))
    t = out(clamp((n.at - 0.15) / max(0.5, min(1.6, n.length * 0.5))))
    ring = QRectF(middle.x() - far + thick / 2, middle.y() - far + thick / 2, 2 * far - thick, 2 * far - thick)
    one = len(found) == 1
    whole = (100.0 if found[0].after.strip().startswith("%") or found[0].value <= 100 else found[0].value) if one else max(1e-9, sum(abs(a.value) for a in found))
    if one and (text := found[0].after.strip()).startswith("/"):  # 4 / 5
        whole = float(text[1:] or 1) or 1.0
    colors = [s.color, s.color2, s.color3, QColor(s.color).lighter(145).name(), QColor(s.color2).lighter(145).name(), QColor(s.color3).lighter(145).name()]

    def paint(q):
        q.setBrush(Qt.BrushStyle.NoBrush)
        q.setPen(pen(clear("#FFFFFF", 0.2 * size), thick, False))
        q.drawEllipse(ring)
        start = 0.0
        for k, a in enumerate(found):
            share = min(1.0, abs(a.value) / whole)
            now = clamp((t - start) / max(1e-6, share)) * share if not one else share * t
            if now > 0.002:
                q.setPen(pen(colors[k], thick, one))
                q.drawArc(ring, round((90 - 360 * start) * 16), round(-360 * now * 16))
            start += share
        if one:
            if number := text_at(found[0].at(t), s.font, far * 0.62, middle.x(), middle.y() - (far * 0.08 if found[0].name else 0), "center", (far - thick) * 1.7):
                number.write(q, "#FFFFFF")
            if found[0].name and (name := text_at(found[0].name, s.font, far * 0.2, middle.x(), middle.y() + far * 0.36, "center", (far - thick) * 1.4)):
                name.write(q, s.color)
        else:
            tall = min(far * 0.24, 1.6 * far / len(found))
            for k, a in enumerate(found):
                u = out(coming(n, k / len(found), 0.6, 1.0))
                y = middle.y() + (k - (len(found) - 1) / 2) * tall * 1.35
                q.setPen(Qt.PenStyle.NoPen)
                q.setBrush(clear(colors[k], u))
                q.drawEllipse(QPointF(middle.x() + far + tall * 1.3, y), tall * 0.35, tall * 0.35)
                text_at(f"{a.name} {a.at(u)}".strip(), s.font, tall, middle.x() + far + tall * 2.0, y, "left", max(tall * 3, wide - middle.x() - far - tall * 2.4)).write(q, "#FFFFFF", None, lambda _, u=u: Pose(there=u))

    return lay(p, paint, None if not one else QRectF(middle.x() - far, middle.y() - far, 2 * far, 2 * far), s.strength, size * (1 - gone))


@effect("rating", "Star rating", "graphic", "Stars fill up one after the other", long=3.5, text=("4.5\nLoved by everybody", "Stars out of five, then a word"), font=FONT, color=("#FFC52E", "Stars"), color2=("#FFFFFF", "Text"), size=(0.5, "Size"), strength=(0.5, "Shadow"), **MIDDLE, words="review stars score five best product")
def rating(p, s, n):
    rows, side = _lines(s.text, "5"), unit(p)
    amount = amount_in(rows[0])
    value = min(5.0, max(0.0, amount.value if amount else 5.0))
    (high, wide), far = p.shape[:2], min(between(0.03, 0.12, s.size) * side, 0.9 * p.shape[1] / 11.5)
    x, y, gone = s.x * wide, s.y * high, both(1 - staying(n))
    outline = QPolygonF([QPointF(math.sin(k * math.pi / 5), -math.cos(k * math.pi / 5)) * (0.45 if k % 2 else 1.0) * far for k in range(10)])
    path = QPainterPath()
    path.addPolygon(outline)
    path.closeSubpath()
    more = text_at("\n".join(rows[1:]), s.font, far * 0.95, x, y + 2.1 * far, "center", wide * 0.9) if rows[1:] else None

    def paint(q):
        for k in range(5):
            t = coming(n, k / 4, 0.55, 0.7)
            if t <= 0:
                continue
            q.save()
            q.translate(x + (k - 2) * 2.3 * far, y)
            q.rotate(-90 * (1 - out(t)))
            size = max(1e-3, spring(t))
            q.scale(size, size)
            q.fillPath(path, clear("#FFFFFF", 0.25))
            q.setClipRect(QRectF(-far, -far, 2 * far * min(1.0, max(0.0, value - k)), 2 * far))
            q.fillPath(path, QColor(s.color))
            q.restore()
        if more:
            u = out(coming(n, 1, 0.6, 0.9))
            more.write(q, s.color2, None, lambda _: Pose(y=0.7 * (1 - u), there=u))

    return lay(p, paint, QRectF(x - 6 * far, y - 1.5 * far, 12 * far, 3 * far) if not more else None, s.strength, 1 - gone)


@effect("badge", "Sale badge", "graphic", "A star with a price or an offer pops up and turns a little", long=3.0, text=("50%\nOFF", "Your offer"), font=("Impact", "Font"), color=("#FF2F47", "Badge"), color2=("#FFFFFF", "Text"), size=(0.5, "Size"), amount=(0.45, "Points"), angle=(-10.0, "Turned"), speed=(0.45, "Movement"), strength=SHADOW, x=(0.5, "Left, right"), y=(0.45, "Up, down"), words="price discount offer shop sticker promo new star")
def badge(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    far, many = between(0.08, 0.4, s.size) * side, round(between(8, 34, s.amount))
    x, y = s.x * wide, s.y * high
    size = min(spring(coming(n, 0, 0.8)), both(staying(n)))
    rate = pace(1.2, 9, s.speed) if s.speed else 0.0
    beat = 1 + 0.045 * math.sin(n.at * rate) * bool(rate)
    text = text_at(s.text, s.font, far * 0.62, x, y, "center", far * 1.45, gap=1.02)
    path = QPainterPath()
    path.addPolygon(QPolygonF([QPointF(math.sin(k * math.pi / many), -math.cos(k * math.pi / many)) * far * (0.86 if k % 2 else 1.0) for k in range(2 * many)]))
    path.closeSubpath()

    def paint(q):
        q.translate(x, y)
        q.scale(max(1e-3, size * beat), max(1e-3, size * beat))
        q.save()
        q.rotate(n.at * rate * 4)
        q.fillPath(path, QColor(s.color))
        q.restore()
        q.setPen(pen(clear(ink_on(s.color), 0.8), far * 0.02))
        q.drawEllipse(QPointF(0, 0), far * 0.76, far * 0.76)
        q.rotate(s.angle + 3 * math.sin(n.at * rate * 0.7) * bool(rate))
        q.translate(-x, -y)
        if text:
            by = min(1.0, 1.2 * far / (len(text.rows) * text.step))
            q.translate(x, y)
            q.scale(by, by)
            q.translate(-x, -y)
            text.write(q, s.color2)

    return lay(p, paint, QRectF(x - far * 1.1, y - far * 1.1, 2.2 * far, 2.2 * far), s.strength)


@effect("timer", "Timer", "graphic", "A clock runs back to zero, with a ring around it", long=5.0, text=("0:05", "Minutes and seconds"), font=("Bahnschrift", "Font"), color=("#FFFFFF", "Numbers"), color2=("#34E3A0", "Ring"), color3=("#FF3B47", "The last seconds"), size=(0.45, "Size"), amount=(0.55, "Dark behind it"), strength=(0.35, "Shadow"), **MIDDLE, words="stopwatch countdown clock seconds cooking sport")
def timer(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    parts = [int("".join(c for c in v if c.isdigit()) or 0) for v in (_lines(s.text, "5")[0]).split(":")][-3:]
    whole = min(359999, sum(v * 60**k for k, v in enumerate(reversed(parts)))) or 1
    left = max(0.0, whole * (1 - n.share)) if n.length else 0.0
    shown = math.ceil(left - 1e-6)
    words = f"{shown // 3600}:{shown // 60 % 60:02}:{shown % 60:02}" if whole >= 3600 else f"{shown // 60}:{shown % 60:02}"
    far, x, y = between(0.08, 0.36, s.size) * side, s.x * wide, s.y * high
    size, gone, late = spring(coming(n, 0, 0.6)), both(1 - staying(n, 0.25)), shown <= min(3, whole / 4)
    beat = 1 + (0.06 * (1 - (left % 1 or 1)) if late else 0.0)
    ring = QRectF(-far, -far, 2 * far, 2 * far)
    text = text_at(words, s.font, far * 0.72, 0, 0, "center", far * 1.6)

    def paint(q):
        q.translate(x, y)
        q.scale(max(1e-3, size * beat), max(1e-3, size * beat))
        q.setPen(Qt.PenStyle.NoPen)
        q.setBrush(clear("#101218", s.amount))
        q.drawEllipse(ring)
        q.setBrush(Qt.BrushStyle.NoBrush)
        q.setPen(pen(clear("#FFFFFF", 0.2), far * 0.1, False))
        q.drawEllipse(ring)
        q.setPen(pen(s.color3 if late else s.color2, far * 0.1))
        q.drawArc(ring, 90 * 16, round(-360 * 16 * (1 - n.share)))
        text.write(q, s.color3 if late else s.color)

    return lay(p, paint, QRectF(x - far * 1.2, y - far * 1.2, far * 2.4, far * 2.4), s.strength, 1 - gone)
