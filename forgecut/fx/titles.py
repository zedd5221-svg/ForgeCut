"""Titles: words of the user that come, move and go in many ways."""

import math

import cv2
import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QBrush, QColor, QLinearGradient, QPainterPath, QPolygonF, QTransform

from .kinds import effect
from .letters import rows_in, sheet
from .moves import back, both, bounce, clamp, coming, out, spring, staying
from .tools import between, dice, masked, pace, screen, soft, solid, unit, wobble
from .writing import HEAVY, PLAIN, Pose, Sign, clear, drawn_until, ink_on, lay, pen, text_in

TITLE = ("YOUR TITLE", "Your text")
TWO = ("YOUR TITLE\nand a second line", "Your text")
SHADOW = (0.4, "Shadow")
PLACE = {"x": (0.5, "Left, right"), "y": (0.5, "Up, down")}


def _turn_of(sign, text) -> float:
    """From 0 to 1: when it is the turn of this letter."""
    return sign.number / max(1, len(text.signs) - 1)


def _last(n, much: float = 1.0) -> float:
    """From 0 to 1 while everything goes away."""
    return both(1 - staying(n)) * much


@effect("title_rise", "Rising title", "title", "The lines rise from behind an edge, and a line grows below them", long=3.5, text=TWO, font=(HEAVY, "Font"), color=("#FFFFFF", "Text"), color2=("#FFD23F", "Line"), size=(0.5, "Size"), strength=SHADOW, **PLACE, words="reveal lower intro clean words text")
def title_rise(p, s, n):
    text = text_in(p, s.text, s.font, between(0.06, 0.32, s.size), s.x, s.y)
    if text is None:
        return p
    gone = _last(n)

    def paint(q):
        for row in range(len(text.rows)):
            box = text.box_of(row).adjusted(-0.3 * text.tall, -0.28 * text.tall, 0.3 * text.tall, 0.3 * text.tall)
            q.save()
            q.setClipRect(box)
            text.write(q, s.color, row, lambda sign: Pose(y=1.45 * (1 - out(coming(n, _turn_of(sign, text), 0.7, 0.35))) - 1.45 * gone))
            q.restore()
        wide = text.wide * out(coming(n, 0.4, 0.8)) * (1 - gone)
        line = QRectF(text.left + (text.wide - wide) / 2, text.base(len(text.rows) - 1) + 0.42 * text.tall, wide, max(1.0, 0.075 * text.tall))
        q.fillRect(line, QColor(s.color2))

    return lay(p, paint, text.box.adjusted(-0.4 * text.tall, -0.2 * text.tall, 0.4 * text.tall, 0.4 * text.tall), s.strength)


@effect("title_box", "Title in boxes", "title", "A box runs over every line and leaves the words in it", long=3.5, text=("BIG NEWS\nfor all of you", "Your text"), font=(HEAVY, "Font"), color=("#14161C", "Text"), color2=("#FFD23F", "Boxes"), color3=("#FFFFFF", "Flash"), size=(0.45, "Size"), strength=(0.35, "Shadow"), **PLACE, words="block reveal swipe label highlight")
def title_box(p, s, n):
    text = text_in(p, s.text, s.font, between(0.05, 0.28, s.size), s.x, s.y, most_wide=0.84, gap=1.5)
    if text is None:
        return p
    gone, many = _last(n), len(text.rows)

    def paint(q):
        for row in range(many):
            t = coming(n, row / max(1, many - 1), 0.8, 0.3)
            box = text.box_of(row, 0.34)
            grow, leave = both(clamp(t * 2)), both(clamp(t * 2 - 1))
            shown = QRectF(box.left(), box.top(), box.width() * grow, box.height())
            shown.setLeft(box.left() + box.width() * gone)
            if shown.width() <= 0:
                continue
            q.fillRect(shown, QColor(s.color2))
            q.save()
            q.setClipRect(shown)
            if t > 0.5:
                text.write(q, s.color, row)
            q.restore()
            if leave < 1:
                q.fillRect(QRectF(box.left() + box.width() * leave, box.top(), box.width() * (grow - leave), box.height()), QColor(s.color3))

    return lay(p, paint, text.box.adjusted(-0.5 * text.tall, -0.6 * text.tall, 0.5 * text.tall, 0.6 * text.tall), s.strength)


@effect("title_split", "Cut title", "title", "Two halves of the words slide together", long=3.0, text=TITLE, font=("Impact", "Font"), color=("#FFFFFF", "Text"), color2=("#FF3B5C", "Line"), size=(0.65, "Size"), amount=(0.4, "How far apart"), angle=(-6.0, "Direction of the cut"), strength=SHADOW, **PLACE, words="slice halves katana cut words")
def title_split(p, s, n):
    text = text_in(p, s.text, s.font, between(0.08, 0.5, s.size), s.x, s.y)
    if text is None:
        return p
    side = unit(p)
    come, gone = out(coming(n, 0, 0.75)), _last(n)
    far = between(0.15, 1.2, s.amount) * side * ((1 - come) + gone)
    middle, way = QPointF(text.left + text.wide / 2, text.first + (len(text.rows) - 1) / 2 * text.step), math.radians(s.angle)
    along, up = QPointF(math.cos(way), math.sin(way)), QPointF(math.sin(way), -math.cos(way))
    flash = max(0.0, 1 - abs(coming(n, 0, 0.75) - 0.75) * 4)

    def paint(q):
        for half in (1, -1):
            cut = QPainterPath()
            a, b, high = middle - along * side * 3, middle + along * side * 3, up * side * 3 * half
            cut.addPolygon(QPolygonF([a, b, b + high, a + high]))
            q.save()
            q.translate(along * far * half)
            q.setClipPath(cut)
            text.write(q, s.color)
            q.restore()
        if flash > 0:
            reach = along * (text.wide * 0.62)
            q.setPen(pen(clear(s.color2, flash), side * 0.012 * flash))
            q.drawLine(middle - reach, middle + reach)

    return lay(p, paint, None if far > 1 else text.box.adjusted(-text.wide * 0.15, -text.tall, text.wide * 0.15, text.tall), s.strength, clamp((come + 0.15) * (1 - gone)))


@effect("title_rows", "Rows of outlines", "title", "The words fill the picture in rows that run past each other", long=3.5, fades=(0.2, 0.25), text=TITLE, font=("Impact", "Font"), color=("#FFFFFF", "Middle row"), color2=("#FFFFFF", "Outlines"), size=(0.5, "Size"), speed=(0.25, "Speed"), amount=(0.55, "Dark behind it"), strength=(0.9, "How solid"), words="kinetic typography repeat pattern outline stroke marquee")
def title_rows(p, s, n):
    words = " ".join(rows_in(s.text))
    text = text_in(p, words, s.font, between(0.1, 0.42, s.size), 0.5, 0.5)
    if text is None:
        return p
    high, wide = p.shape[:2]
    each, step = text.wide + 0.35 * text.tall, text.cap * 1.22
    down, line = math.ceil(high / step / 2) + 1, pen(s.color2, text.tall * 0.02)
    outline = QPainterPath()
    for sign in text.signs:
        outline.addPath(text.path(sign))
    rate = pace(0.06, 1.2, s.speed) * unit(p) if s.speed else 0.0

    def paint(q):
        q.fillRect(QRectF(0, 0, wide, high), QColor(0, 0, 0, round(210 * s.amount)))
        for row in range(-down, down + 1):
            way = 1 if row % 2 else -1
            move = (n.at * rate * way + row * 0.37 * each) % each if row else 0.0
            t = out(coming(n, abs(row) / down, 0.5, 0.5))
            q.setOpacity(t)
            copies = range(-math.ceil(wide / each / 2) - 2, math.ceil(wide / each / 2) + 2)
            for k in copies:
                x = k * each + move
                if text.left + x > wide or text.left + x + each < 0:
                    continue
                q.save()
                q.translate(x, row * step)
                q.strokePath(outline, line) if row or k else q.fillPath(outline, QColor(s.color))
                q.restore()
        q.setOpacity(1.0)

    return lay(p, paint, None, 0, s.strength)


@effect("title_pop", "Bouncing letters", "title", "Every letter jumps in, in two colors by turns", long=3.0, text=("LET'S GO!", "Your text"), font=(HEAVY, "Font"), color=("#FFFFFF", "First color"), color2=("#FFD23F", "Second color"), color3=("#14161C", "Color of the edge"), size=(0.6, "Size"), amount=(0.5, "Edge"), strength=SHADOW, **PLACE, words="fun cartoon jump letters kids playful")
def title_pop(p, s, n):
    text = text_in(p, s.text, s.font, between(0.07, 0.42, s.size), s.x, s.y)
    if text is None:
        return p
    gone = _last(n)
    turn = dice(s.seed, 0, 4).uniform(-1, 1, max(1, len(text.signs)))

    def move(sign):
        t = coming(n, _turn_of(sign, text), 0.7, 0.5)
        return Pose(y=-0.5 * (1 - bounce(t)), size=max(0.0, spring(t)) * (1 - gone), turn=turn[sign.number] * (6 + 30 * (1 - out(t)) + 50 * gone))

    def paint(q):
        if s.amount:
            text.write(q, s.color3, None, move, pen(s.color3, text.tall * between(0.02, 0.2, s.amount)))
        text.write(q, lambda sign: s.color2 if sign.number % 2 else s.color, None, move)

    return lay(p, paint, text.box.adjusted(-text.tall, -text.tall, text.tall, text.tall), s.strength)


@effect("title_wave", "Waving letters", "title", "The letters go up and down like water", long=3.5, fades=(0.25, 0.25), text=("Feels so good", "Your text"), font=(HEAVY, "Font"), color=("#FFFFFF", "Text"), color2=("#37D0FF", "At the top"), size=(0.5, "Size"), amount=(0.45, "How high"), speed=(0.45, "Speed"), strength=SHADOW, **PLACE, words="sea dance music float letters")
def title_wave(p, s, n):
    text = text_in(p, s.text, s.font, between(0.06, 0.36, s.size), s.x, s.y)
    if text is None:
        return p
    a, b, rate = QColor(s.color), QColor(s.color2), pace(1.2, 11, s.speed) if s.speed else 0.0
    high = lambda sign: math.sin(n.at * rate - sign.number * 0.55 + 1)  # noqa: E731

    def color(sign):
        share = max(0.0, high(sign)) ** 2
        return QColor.fromRgbF(*(u + (v - u) * share for u, v in zip(a.getRgbF()[:3], b.getRgbF()[:3])))

    def paint(q):
        text.write(q, color, None, lambda sign: Pose(y=-0.6 * s.amount * high(sign), turn=7 * s.amount * math.cos(n.at * rate - sign.number * 0.55 + 1)))

    return lay(p, paint, text.box.adjusted(-0.3 * text.tall, -0.7 * text.tall, 0.3 * text.tall, 0.7 * text.tall), s.strength)


@effect("title_type", "Typewriter", "title", "The words are typed, with a blinking line behind them", long=3.5, text=("This is how\nit all began…", "Your text"), font=("Consolas", "Font"), color=("#FFFFFF", "Text"), color2=("#101218", "Behind it"), size=(0.35, "Size"), speed=(0.45, "Typing speed"), amount=(0.7, "Dark behind it"), strength=(0.3, "Shadow"), **PLACE, words="typing code hacker cursor story")
def title_type(p, s, n):
    text = text_in(p, s.text, s.font, between(0.04, 0.24, s.size), s.x, s.y, most_wide=0.84, gap=1.35)
    if text is None:
        return p
    signs, gone = text.signs, _last(n)
    shown = min(len(signs), int(n.at * pace(5, 60, s.speed)) + 1)
    last, typing = signs[shown - 1], shown < len(signs)
    room = 0.45 * text.tall
    box = text.box.adjusted(-room, -room * 0.5, room, room * 0.5)

    def paint(q):
        q.setPen(Qt.PenStyle.NoPen)
        if s.amount:
            q.setBrush(clear(s.color2, 0.95 * s.amount))
            q.drawRoundedRect(box, 0.16 * text.tall, 0.16 * text.tall)
        text.write(q, s.color, None, lambda sign: Pose(there=float(sign.number < shown)))
        if typing or n.at % 0.9 < 0.5:
            x = text.x_of(last.row) + (last.x + last.wide) * text.tall + 0.06 * text.tall
            q.fillRect(QRectF(x, text.base(last.row) - text.cap * 1.12, 0.08 * text.tall, text.cap * 1.3), QColor(s.color))

    return lay(p, paint, box, s.strength, min(1.0, n.at * 12 + 0.3) * (1 - gone))


@effect("title_neon", "Neon sign", "title", "Glass tubes flicker and then glow", long=3.5, text=("Open late", "Your text"), font=("Segoe Script", "Font"), color=("#FF3DCB", "Light"), color2=("#FFFFFF", "Tube"), size=(0.5, "Size"), amount=(0.6, "Glow"), speed=(0.4, "Flickers"), strength=(1.0, "How solid"), **PLACE, words="light tube bar club night sign glow")
def title_neon(p, s, n):
    text = text_in(p, s.text, s.font, between(0.07, 0.4, s.size), s.x, s.y)
    if text is None:
        return p
    turn = dice(s.seed, int(n.at * 18), 7).random(max(1, text.words))
    start = clamp(n.at / 0.9)

    def lit(sign):
        dark = turn[sign.word] > 0.25 + 0.75 * start or (turn[sign.word] > 1 - 0.07 * s.speed and start >= 1)
        return Pose(there=0.12 if dark else 1.0)

    def paint(q):
        text.write(q, s.color, None, lit, pen(s.color, text.tall * 0.075))
        text.write(q, s.color2, None, lit, pen(s.color2, text.tall * 0.026))

    done = lay(p, paint, text.box.adjusted(-0.2 * text.tall, -0.2 * text.tall, 0.2 * text.tall, 0.2 * text.tall), 0.3, s.strength * (1 - _last(n)), glow=1.4 * s.amount)
    return done


@effect("title_colors", "Flowing colors", "title", "Three colors flow through the words", long=3.5, fades=(0.3, 0.3), text=TITLE, font=(HEAVY, "Font"), color=("#FF4D6D", "First color"), color2=("#FFC52E", "Second color"), color3=("#3DB8FF", "Third color"), size=(0.6, "Size"), speed=(0.45, "Speed"), angle=(20.0, "Direction"), strength=SHADOW, **PLACE, words="gradient rainbow modern apple shiny")
def title_colors(p, s, n):
    text = text_in(p, s.text, s.font, between(0.07, 0.42, s.size), s.x, s.y)
    if text is None:
        return p
    long, way = max(text.wide, text.tall * 3), math.radians(s.angle)
    move = n.at * pace(0.12, 2.0, s.speed) * long if s.speed else 0.0
    along = QPointF(math.cos(way), math.sin(way))
    start = QPointF(text.left, text.first) + along * move
    flow = QLinearGradient(start, start + along * long)
    flow.setSpread(QLinearGradient.Spread.RepeatSpread)
    for at, color in ((0, s.color), (0.33, s.color2), (0.67, s.color3), (1, s.color)):
        flow.setColorAt(at, QColor(color))
    size = 0.92 + 0.08 * out(coming(n))

    def paint(q):
        text.write(q, QBrush(flow), None, lambda sign: Pose(y=0.25 * (1 - out(coming(n, _turn_of(sign, text), 0.6, 0.3))), size=size))

    return lay(p, paint, text.box, s.strength)


@effect("title_words", "Word by word", "title", "One word after the other fills the picture, on changing colors", long=3.0, text=("THIS IS HOW WE DO IT", "Your text"), font=("Impact", "Font"), color=("#FFD23F", "First color"), color2=("#14161C", "Second color"), color3=("#FF3B5C", "Third color"), size=(0.75, "Size"), amount=(1.0, "Colors behind it"), sides=True, words="kinetic typography flash lyrics fast one word")
def title_words(p, s, n):
    words = [w for row in rows_in(s.text) for w in row.split()]
    if not words:
        return p
    each = n.length / len(words)
    k = min(len(words) - 1, int(n.at / each + 1e-6))
    t = clamp((n.at - k * each + 1 / 60) / each)
    tones = (s.color, s.color2, s.color3)
    ground = tones[(k if each >= 0.2 else int(n.at * 5)) % 3]  # colors that change faster would flash
    text = text_in(p, words[k], s.font, between(0.2, 1.1, s.size), 0.5, 0.5, most_wide=0.86, most_high=0.8)
    if text is None:
        return p
    ink = ink_on(ground) if s.amount > 0.5 else ground
    high, wide = p.shape[:2]
    kind, come = k % 4, out(clamp(t * each / 0.22))
    far = 1 - come

    def paint(q):
        if s.amount:
            q.fillRect(QRectF(0, 0, wide, high), clear(ground, s.amount))
        q.translate(wide / 2, high / 2)
        size = 1 + 0.06 * t
        if kind == 0:
            q.scale(size + 1.2 * far, size + 1.2 * far)
        elif kind == 1:
            q.translate(-wide * far, 0)
            q.scale(size, size)
        elif kind == 2:
            q.rotate(-14 * far)
            q.scale(size * (0.4 + 0.6 * come), size * (0.4 + 0.6 * come))
        else:
            q.translate(0, high * far)
            q.scale(size, size)
        q.translate(-wide / 2, -high / 2)
        text.write(q, ink)

    return lay(p, paint, None, 0 if s.amount > 0.5 else 0.4)


@effect("title_echo", "Echo title", "title", "Outlines of the words follow them like an echo", long=3.0, text=TITLE, font=("Impact", "Font"), color=("#FFFFFF", "Text"), color2=("#FF3DCB", "First echo"), color3=("#2FE3FF", "Last echo"), size=(0.6, "Size"), amount=(0.5, "How many"), angle=(90.0, "Direction"), speed=(0.4, "Speed"), strength=(0.25, "Shadow"), **PLACE, words="trail copies repeat outline stack shadow")
def title_echo(p, s, n):
    text = text_in(p, s.text, s.font, between(0.08, 0.42, s.size), s.x, s.y, most_high=0.6)
    if text is None:
        return p
    many, gone, way = round(between(2, 9, s.amount)), _last(n), math.radians(s.angle)
    a, b = QColor(s.color2), QColor(s.color3)
    outline = QPainterPath()
    for sign in text.signs:
        outline.addPath(text.path(sign))
    rate = pace(0.8, 7, s.speed) if s.speed else 0.0
    come = spring(coming(n, 0, 0.9))

    def paint(q):
        for k in range(many, 0, -1):
            share = (k - 1) / max(1, many - 1)
            far = text.tall * 0.17 * k * (come + 0.18 * math.sin(n.at * rate - k * 0.5)) * (1 - gone)
            tone = QColor.fromRgbF(*(u + (v - u) * share for u, v in zip(a.getRgbF()[:3], b.getRgbF()[:3])), (1 - 0.7 * share) * (1 - gone) * clamp(come * 2))
            q.strokePath(QTransform.fromTranslate(math.cos(way) * far, math.sin(way) * far).map(outline), pen(tone, text.tall * 0.018))
        q.setOpacity(clamp(come * 3) * (1 - gone))
        q.fillPath(outline, QColor(s.color))

    return lay(p, paint, None, s.strength)


@effect("title_film", "Cinema title", "title", "The letters slowly drift apart, like in a movie", long=4.5, fades=(0.9, 0.9), text=("THE BEGINNING", "Your text"), font=("Segoe UI Light", "Font"), color=("#F6F1E6", "Text"), size=(0.35, "Size"), amount=(0.45, "How far apart"), strength=(0.45, "Shadow"), **PLACE, words="movie tracking elegant slow credits calm")
def title_film(p, s, n):
    most = between(0.04, 0.75, s.amount)
    text = text_in(p, s.text, s.font, between(0.04, 0.28, s.size), s.x, s.y, gap=1.7, apart=most)
    if text is None:
        return p
    closer = most * 0.45 * (1 - out(n.share)) / (most + 0.55)  # as a share of how far a letter is from the middle

    def move(sign):
        return Pose(x=-(sign.x + sign.wide / 2 - text.rows[sign.row].wide / 2) * closer)

    return lay(p, lambda q: text.write(q, s.color, None, move), text.box, s.strength)


@effect("title_code", "Secret code", "title", "Signs change until the right letters are found", long=3.0, text=("ACCESS GRANTED", "Your text"), font=("Consolas", "Font"), color=("#4DFF88", "Text"), color2=("#1E8F4A", "While it searches"), size=(0.45, "Size"), speed=(0.45, "Speed"), amount=(0.5, "Glow"), strength=(0.4, "Shadow"), **PLACE, words="hacker decode scramble matrix cyber random")
def title_code(p, s, n):
    text = text_in(p, s.text, s.font, between(0.05, 0.32, s.size), s.x, s.y)
    if text is None:
        return p
    signs, gone = text.signs, _last(n)
    found = n.at * pace(5, 40, s.speed)
    turn = dice(s.seed, int(n.at * 20), 11).integers(0, 1 << 30, max(1, len(signs)))
    order = dice(s.seed, 0, 12).permutation(len(signs))
    code = "ABCDEFGHKLMNPRSTUVXYZ0123456789#$%&@*+=<>/"

    def paint(q):
        for sign in signs:
            open_ = order[sign.number] < found - 3 and gone < 0.05
            seen = sign if open_ else Sign(code[int(turn[sign.number]) % len(code)], sign.x, sign.wide, sign.row, sign.word, sign.number)
            path = text.path(seen)
            q.setOpacity(clamp((found + 6 - order[sign.number]) / 6) * (1 - gone))
            q.fillPath(path, QColor(s.color if open_ else s.color2))
        q.setOpacity(1.0)

    return lay(p, paint, text.box, s.strength, glow=s.amount)


@effect("title_marker", "Marked text", "title", "A marker runs over the lines, one after the other", long=3.5, fades=(0.15, 0.25), text=("The most important\nthing is this", "Your text"), font=(PLAIN, "Font"), color=("#14161C", "Text"), color2=("#FFE14D", "Marker"), size=(0.4, "Size"), speed=(0.45, "Speed"), strength=(0.25, "Shadow"), **PLACE, words="highlighter pen yellow quote important")
def title_marker(p, s, n):
    text = text_in(p, s.text, s.font, between(0.05, 0.28, s.size), s.x, s.y, most_wide=0.84, gap=1.42)
    if text is None:
        return p
    long = 1 / pace(0.8, 6, s.speed)
    turn = dice(s.seed, 0, 21)

    def paint(q):
        for row in range(len(text.rows)):
            t = both(clamp((n.at + 1 / 60 - row * long * 0.8) / long))
            box = text.box_of(row, 0.24)
            a, b, c, d = turn.uniform(-0.06, 0.06, 4) * text.tall
            right = box.left() + box.width() * t
            if t > 0:
                q.setPen(Qt.PenStyle.NoPen)
                q.setBrush(QColor(s.color2))
                q.drawPolygon(QPolygonF([QPointF(box.left() - 0.05 * text.tall + a, box.top() + b), QPointF(right, box.top() + c), QPointF(right + 0.09 * text.tall * t, box.bottom() + d), QPointF(box.left() + b, box.bottom() + a)]))
            q.save()
            q.setClipRect(QRectF(box.left() - text.tall, box.top() - text.tall, right - box.left() + text.tall * 1.05, box.height() + 2 * text.tall))
            text.write(q, s.color, row)
            q.restore()

    return lay(p, paint, text.box.adjusted(-0.5 * text.tall, -0.3 * text.tall, 0.5 * text.tall, 0.3 * text.tall), s.strength)


@effect("title_round", "Round text", "title", "The words turn in a circle", long=4.0, text=("NEW VIDEO • EVERY FRIDAY • ", "Your text"), font=(HEAVY, "Font"), color=("#FFFFFF", "Text"), color2=("#FF3B5C", "Middle"), size=(0.45, "Size"), amount=(0.4, "Size of the letters"), speed=(0.4, "Turns"), strength=SHADOW, x=(0.5, "Left, right"), y=(0.5, "Up, down"), words="circle badge sticker stamp ring rotate")
def title_round(p, s, n):
    side, far = unit(p), between(0.1, 0.42, s.size) * unit(p)
    words = " ".join(rows_in(s.text)) + " "
    text = text_in(p, words, s.font, 1.0, most_wide=50, most_high=50)
    if text is None:
        return p
    tall = between(0.12, 0.42, s.amount) * far
    long = text.wide / text.tall * tall + tall * 0.35
    around = 2 * math.pi * (far - tall * 0.35)
    tall = min(tall, tall * around / long) if long > around else tall
    times = max(1, int(around // (text.wide / text.tall * tall + tall * 0.3)))
    size = spring(coming(n, 0, 0.8)) * (1 - _last(n))
    turn = n.at * pace(8, 160, s.speed) if s.speed else 0.0
    middle = QPointF(s.x * p.shape[1], s.y * p.shape[0])

    def paint(q):
        q.translate(middle)
        q.scale(max(1e-3, size), max(1e-3, size))
        q.setPen(Qt.PenStyle.NoPen)
        q.setBrush(QColor(s.color2))
        q.drawEllipse(QPointF(0, 0), (far - tall * 1.35) * 0.9, (far - tall * 1.35) * 0.9)
        by = tall / text.tall
        for copy in range(times):
            for sign in text.signs:
                at = (sign.x + sign.wide / 2) * tall / around * 360 if times == 1 and long > around * 0.8 else (sign.x + sign.wide / 2) / (text.wide / text.tall) * 360 / times
                q.save()
                q.rotate(turn + copy * 360 / times + at)
                q.translate(0, -(far - tall * 0.35))
                q.scale(by, by)
                q.translate(-(text.x_of(0) + (sign.x + sign.wide / 2) * text.tall), -(text.base(0) - text.cap / 2))
                q.fillPath(text.path(sign), QColor(s.color))
                q.restore()

    return lay(p, paint, QRectF(middle.x() - far * 1.2, middle.y() - far * 1.2, far * 2.4, far * 2.4), s.strength)


@effect("title_window", "Video in the letters", "title", "The video is only seen through the words, then they fly apart", long=3.0, text=("TRAVEL", "Your text"), font=("Impact", "Font"), color=("#FFFFFF", "Around it"), size=(0.8, "Size"), amount=(0.5, "Flies apart at the end"), strength=(1.0, "How solid"), words="mask window knockout reveal cut out see through")
def title_window(p, s, n):
    text = text_in(p, s.text, s.font, between(0.15, 1.1, s.size), 0.5, 0.5, most_wide=0.92)
    if text is None:
        return p
    high, wide = p.shape[:2]
    t = clamp(1 - n.left / max(0.2, min(1.0, n.length * 0.35)))
    grow = (0.94 + 0.06 * out(coming(n, 0, 1.2)) + 0.03 * n.share) * (1 + 45 * s.amount * t**3)

    def paint(q):
        q.translate(wide / 2, high / 2)
        q.scale(grow, grow)
        q.translate(-wide / 2, -high / 2)
        text.write(q, "#FFFFFF")

    there = cv2.bitwise_not(sheet(wide, high, paint)[..., 3])
    much = s.strength * out(clamp(n.at / 0.35 + 0.1)) * (1 - clamp(t * 1.5 - 0.5) if s.amount < 0.15 else 1.0) * (1 - clamp((t - 0.8) * 5))
    return masked(p, solid(p, s.color), cv2.convertScaleAbs(there, alpha=much))


@effect("title_drawn", "Drawn title", "title", "A pen draws the outline of the words, then they are filled", long=3.5, text=("Hello!", "Your text"), font=("Segoe Script", "Font"), color=("#FFFFFF", "Text"), color2=("#FFD23F", "Pen"), size=(0.6, "Size"), speed=(0.4, "Speed"), strength=SHADOW, **PLACE, words="handwriting written pen draw signature line")
def title_drawn(p, s, n):
    text = text_in(p, s.text, s.font, between(0.07, 0.45, s.size), s.x, s.y)
    if text is None:
        return p
    long, gone = 1 / pace(0.35, 3, s.speed), _last(n)
    line = pen(s.color2, text.tall * 0.022)

    def paint(q):
        for sign in text.signs:
            t = clamp((n.at + 1 / 60) / long * 1.6 - 0.6 * _turn_of(sign, text))
            path = text.path(sign)
            for piece in path.toSubpathPolygons():
                whole = QPainterPath()
                whole.addPolygon(piece)
                q.strokePath(drawn_until(whole, both(t)), line)
            if t > 0.75:
                q.setOpacity(both((t - 0.75) * 4))
                q.fillPath(path, QColor(s.color))
                q.setOpacity(1.0)

    return lay(p, paint, text.box, s.strength, 1 - gone)


@effect("title_glitch", "Broken title", "title", "Parts of the words jump to the side, in wrong colors", long=2.5, text=("ERROR 404", "Your text"), font=("Impact", "Font"), color=("#FFFFFF", "Text"), color2=("#FF2F55", "First color"), color3=("#22E3FF", "Second color"), size=(0.6, "Size"), amount=(0.5, "How broken"), speed=(0.5, "Speed"), strength=(0.3, "Shadow"), **PLACE, words="glitch error rgb split cyber digital")
def title_glitch(p, s, n):
    text = text_in(p, s.text, s.font, between(0.08, 0.45, s.size), s.x, s.y)
    if text is None:
        return p
    step = int(n.at * pace(4, 26, s.speed))
    turn, gone = dice(s.seed, step, 31), _last(n)
    calm = 0.35 if turn.random() > 0.45 else 1.0
    much = (0.05 + 0.95 * s.amount) * (calm if 0.4 < n.at and gone < 0.01 else 1.6)
    box = text.box
    cuts = np.sort(turn.uniform(0, 1, 5))
    edges = [0.0, *cuts, 1.0]
    moves = turn.normal(0, 0.16, len(edges) - 1) * text.tall * much * (turn.random(len(edges) - 1) < 0.6)
    apart = (0.02 + 0.06 * much) * text.tall * (0.6 + 0.4 * wobble(n.at, 9, s.seed))
    outline = QPainterPath()
    for sign in text.signs:
        outline.addPath(text.path(sign))
    there = min(1.0, n.at * 10 + 0.3) * (1 - gone)

    def paint(q):
        for a, b, move in zip(edges, edges[1:], moves):
            q.save()
            q.setClipRect(QRectF(0, box.top() + box.height() * a, p.shape[1], box.height() * (b - a)))
            q.translate(move, 0)
            for off, color in ((-apart, s.color2), (apart, s.color3), (0.0, s.color)):
                q.fillPath(QTransform.fromTranslate(off, off * 0.25).map(outline), QColor(color))
            q.restore()

    return lay(p, paint, None, s.strength, there)


@effect("title_smoke", "Title out of light", "title", "The words appear out of a bright glow", long=3.5, text=TITLE, font=(HEAVY, "Font"), color=("#FFFFFF", "Text"), color2=("#5AA9FF", "Color of the glow"), size=(0.55, "Size"), amount=(0.6, "Glow"), strength=(0.3, "Shadow"), **PLACE, words="glow blur soft reveal magic energy trailer")
def title_smoke(p, s, n):
    text = text_in(p, s.text, s.font, between(0.07, 0.42, s.size), s.x, s.y)
    if text is None:
        return p
    side, t = unit(p), min(out(coming(n, 0, 1.1)), both(staying(n, 0.6)))
    image = sheet(p.shape[1], p.shape[0], lambda q: text.write(q, s.color2, None, lambda sign: Pose(size=1 + 0.25 * (1 - t))))
    far = side * (0.012 + 0.09 * (1 - t))
    light = cv2.addWeighted(soft(image[..., :3], far), 1.6 * s.amount, soft(image[..., :3], far * 0.35), 0.9 * s.amount, 0)
    done = screen(p, cv2.convertScaleAbs(light, alpha=clamp(t * 3)))
    return lay(done, lambda q: text.write(q, s.color, None, lambda sign: Pose(size=1 + 0.25 * (1 - t))), text.box.adjusted(-0.4 * text.tall, -0.4 * text.tall, 0.4 * text.tall, 0.4 * text.tall), s.strength, clamp((t - 0.35) * 1.8))
