"""The pieces of a documentary: pages, labels, charts, dots, a timeline. Each is a layer of its own, so each can be moved and changed.

The colors stay few: ink, paper and one strong color. Things come with a wipe or grow, and never stand quite still.
"""

import math
import re
from functools import lru_cache

import cv2
import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainterPath, QPen, QPolygonF

from .cards import _inside
from .kinds import effect
from .letters import EMOJI, Amount, amount_in, drawing, rows_in
from .maps import CAPS
from .moves import both, clamp, coming, out, spring, staying
from .tools import between, bgr, clouds, dice, grey, inked, screen, solid, specks, three, times, two_colors, unit, view
from .writing import PLAIN, Pose, Text, _rows, clear, drawn_until, ink_on, lay, pen, text_at, wrapped

INK, PAPER, RED, YELLOW = "#15171C", "#F3EFE6", "#E0342B", "#FFD52E"
SERIF, SLAB = "Georgia", "Rockwell"
FONT = (CAPS, "Font")
MIDDLE = {"x": (0.5, "Left, right"), "y": (0.5, "Up, down")}


def _put(text: str, family: str, tall: float, x: float, y: float, align: str = "left", wide: float | None = None, gap: float = 1.16, apart: float = 0.0) -> Text | None:
    """Text in pixels, with room between its letters. `wide` is the most it can have."""
    rows = _rows(text, family or PLAIN, round(apart, 3))
    if not rows or not any(r.signs for r in rows):
        return None
    most = max(r.wide for r in rows)
    tall = max(3.0, min(tall, wide / most) if wide else tall)
    return Text(rows, family or PLAIN, tall, tall * gap, x - most * tall * {"left": 0.0, "center": 0.5, "right": 1.0}[align], y, align)


def _fit(text: str, family: str, tall: float, wide: float, high: float, x: float, y: float, align: str = "left", gap: float = 1.16) -> Text | None:
    """In as many lines as it needs, and smaller when it still doesn't fit."""
    for _ in range(9):
        made = _put(wrapped(text, family, tall, wide), family, tall, x, y, align, wide, gap)
        if made is None or len(made.rows) * made.step <= high:
            return made
        tall *= 0.88
    return made


def marked(text: str) -> tuple[str, set[int]]:
    """Without the stars, and the numbers of the words between them: "the *old* map"."""
    done, words, on = [], set(), False
    for line in rows_in(text):
        row = []
        for word in line.split():
            starts, ends = word.startswith("*"), re.search(r"\*\W*$", word) is not None and len(word) > 1
            on = on or starts
            if on:
                words.add(sum(len(r.split()) for r in done) + len(row))
            on = on and not ends
            row.append(word.replace("*", "") or "*")
        done.append(" ".join(row))
    return "\n".join(done), words


def _marker(q, text: Text, words: set[int], share: float, color: str, solid_: float = 1.0) -> None:
    """A felt pen goes over some words, one after another."""
    if not words or share <= 0:
        return
    runs, last = [], None
    for sign in text.signs:
        if sign.word in words:
            if last and last[0] == sign.row and sign.word - last[3] <= 1:
                last[2], last[3] = sign.x + sign.wide, sign.word
            else:
                last = [sign.row, sign.x, sign.x + sign.wide, sign.word]
                runs.append(last)
    long, done = sum(r[2] - r[1] for r in runs), 0.0
    q.setPen(Qt.PenStyle.NoPen)
    q.setBrush(clear(color, solid_))
    for row, a, b, _ in runs:
        part = clamp((share * long - done) / max(1e-6, b - a))
        done += b - a
        if part <= 0:
            continue
        x, base, tall = text.x_of(row), text.base(row), text.tall
        left, right = x + (a - 0.12) * tall, x + (a - 0.12 + (b - a + 0.24) * part) * tall
        top, low = base - text.cap - 0.17 * tall, base + 0.2 * tall
        q.drawPolygon(QPolygonF([QPointF(left, top + 0.05 * tall), QPointF(right, top), QPointF(right - 0.05 * tall, low - 0.03 * tall), QPointF(left + 0.03 * tall, low)]))


def _wipe(q, box: QRectF, share: float, paint, from_right: bool = False) -> None:
    """Only a part of a box is seen, from one side."""
    if share <= 0:
        return
    q.save()
    wide = box.width() * share
    q.setClipRect(QRectF(box.right() - wide if from_right else box.left(), box.top(), wide, box.height()), Qt.ClipOperation.IntersectClip)
    paint()
    q.restore()


UNITS = re.compile(r"^(?:km²|km2|km|m²|sq\.? ?km|square (?:kilomet(?:er|re)s|miles|met(?:er|re)s)|kilomet(?:er|re)s|met(?:er|re)s|miles|hectares|tons?|tonnes|kg|years?|days?|hours?|pesos|dollars|euros|thousand|million|billion|trillion|milyon|bilyon|libo|degrees|°C|°F|m|bn|k)(?!\w)(?:\s(?:pesos|dollars|euros|people|tons?|tonnes|km²|years))?", re.I)


def _amount(row: str) -> Amount | None:
    """The number of a line with its unit, so "km²" stands beside the number and not beside the name."""
    a = amount_in(row)
    if a is None or a.after:
        return a
    digits = [m for m in re.finditer(r"\d[\d,. ]*", row)]
    rest = row[digits[-1].end() :].strip() if digits else ""
    if m := UNITS.match(rest):
        name = a.name[: -len(rest)].strip() if rest and a.name.endswith(rest) else a.name
        left = rest[m.end() :].strip()
        return Amount(f"{name} {left}".strip(" :-=|"), a.value, a.before, f" {m[0]}", a.decimals, a.comma)
    return a


def _numbers(text: str, most: int = 12) -> tuple[list[str], list[Amount], list[str]]:
    """The title above the numbers, the lines with a number, and what is written below them."""
    before, found, after = [], [], []
    for row in rows_in(text)[:most]:
        amount = _amount(row)
        if re.match(r"(?i)source|pinagmulan|note", row) or found and (amount is None or not amount.name):
            after.append(row)
        elif amount is not None and amount.name and (found or not before or not re.search(r"[A-Za-z]{3}.*\s.*[A-Za-z]{3}.*\s.*[A-Za-z]{3}", amount.name)):
            found.append(amount)
        else:
            before.append(row)
    return before, found, after


# Pages

PATTERNS = {"grid": "Squares with crosses", "dots": "Dots", "lines": "Lines", "none": "Nothing"}


@lru_cache(maxsize=4)
def _grain(high: int, wide: int, seed: int) -> np.ndarray:
    """Paper that is not quite even: 128 is as it was."""
    shade = cv2.resize(clouds(high, wide, seed, cells=2.2), (wide, high), interpolation=cv2.INTER_CUBIC)
    fine = specks(np.zeros((high, wide, 1), np.uint8), seed, 0, 900).astype(np.float32) / 255
    return np.clip(128 + (shade - 0.5) * 26 + (fine - 0.5) * 30, 0, 255).astype(np.uint8)


@effect("doc_page", "Page", "story", "A page of paper with fine squares, as the ground for everything else", long=5.0, fades=(0.3, 0.0), color=(PAPER, "Page"), color2=("#B9B1A2", "Color of the lines"), shape=("grid", "Pattern", PATTERNS), size=(0.45, "Size of the squares"), amount=(0.5, "Lines"), strength=(0.5, "Paper"), speed=(0.35, "Drift"), words="documentary background paper grid board dark plain")
def doc_page(p, s, n):
    (high, wide), side = p.shape[:2], unit(p)
    out_ = solid(p, s.color)
    if s.shape != "none" and s.amount > 0:
        cell = between(0.055, 0.32, s.size) * side
        far = between(0, 0.03, s.speed) * side * n.at
        x0, y0 = (wide / 2 - far) % cell, (high / 2 - far * 0.6) % cell
        mask, thick = np.zeros((high, wide), np.uint8), max(1, round(side / 700))

        def at(v: float) -> int:
            return round(v * 16)

        rows, columns = np.arange(y0, high, cell), np.arange(x0, wide, cell)
        if s.shape == "dots":
            for y in rows:
                for x in columns:
                    cv2.circle(mask, (at(x), at(y)), at(side * 0.0032), 255, -1, cv2.LINE_AA, 4)
        else:
            for y in rows:
                cv2.line(mask, (0, at(y)), (at(wide), at(y)), 95, thick, cv2.LINE_AA, 4)
            if s.shape == "grid":
                for x in columns:
                    cv2.line(mask, (at(x), 0), (at(x), at(high)), 95, thick, cv2.LINE_AA, 4)
                arm, odd = side * 0.011, round((high / 2 - far * 0.6 - y0) / cell)
                even = round((wide / 2 - far - x0) / cell)
                for j, y in enumerate(rows):
                    for i, x in enumerate(columns):
                        if (j - odd) % 2 == 0 and (i - even) % 2 == 0:
                            cv2.line(mask, (at(x - arm), at(y)), (at(x + arm), at(y)), 255, thick, cv2.LINE_AA, 4)
                            cv2.line(mask, (at(x), at(y - arm)), (at(x), at(y + arm)), 255, thick, cv2.LINE_AA, 4)
        out_ = inked(out_, mask, s.color2, min(1.0, 1.4 * s.amount))
    if s.strength > 0:
        paper = cv2.convertScaleAbs(_grain(high, wide, s.seed % 50), alpha=s.strength, beta=128 * (1 - s.strength))
        out_ = cv2.multiply(out_, three(paper), scale=1 / 128)
    return out_


# Words


@effect("doc_chapter", "Chapter title", "story", "Letters are typed beside a small square, and a line of light goes over the page", long=3.6, fades=(0.25, 0.25), text=("PART ONE\nThe islands", "A small line, then the title"), font=FONT, color=("#FFFFFF", "Text"), color2=(RED, "Square"), color3=("#0D0E11", "Page"), size=(0.5, "Size"), amount=(1.0, "How solid the page is"), speed=(0.5, "Typing speed"), x=(0.1, "Left, right"), y=(0.5, "Up, down"), words="documentary title card intro section opening")
def doc_chapter(p, s, n):
    (high, wide), side, rows = p.shape[:2], unit(p), rows_in(s.text) or ["Chapter"]
    small, large = (rows[0], "\n".join(rows[1:])) if len(rows) > 1 else ("", rows[0])
    if s.amount > 0:
        p = cv2.addWeighted(p, 1 - s.amount, solid(p, s.color3), s.amount, 0)
    left, tall = s.x * wide, between(0.05, 0.19, s.size) * side
    right = max(0.25 * wide, wide - left - 0.06 * wide)
    title = _fit(large.upper(), s.font, tall, right, 0.6 * high, left, s.y * high, gap=1.08)
    if title is None:
        return p
    tall = title.tall
    top = title.first - 0.62 * tall
    above = _put(small.upper(), s.font, max(0.036 * side, 0.3 * tall), left, top - 0.42 * tall, wide=right, apart=0.22) if small else None
    letters, pace_ = title.signs, between(9, 60, s.speed)
    begin = 0.35
    typed = (n.at - begin) * pace_
    square = 0.26 * tall
    scan = (n.at / max(1.2, n.length)) * 1.25 - 0.1
    line_color = ink_on(s.color3)

    def paint(q):
        if s.amount > 0:
            cell = 0.17 * side
            q.setPen(pen(clear(line_color, 0.07 * s.amount), max(1.0, side / 800), False))
            for k in range(int(wide / cell) + 2):
                q.drawLine(QPointF(k * cell, 0), QPointF(k * cell, high))
            for k in range(int(high / cell) + 2):
                q.drawLine(QPointF(0, k * cell), QPointF(wide, k * cell))
            q.setPen(pen(clear(line_color, 0.34 * s.amount), max(1.0, side / 700), False))
            for i in range(0, int(wide / cell) + 2, 2):
                for j in range(1, int(high / cell) + 2, 2):
                    a, b, arm = i * cell, j * cell, 0.012 * side
                    q.drawLine(QPointF(a - arm, b), QPointF(a + arm, b))
                    q.drawLine(QPointF(a, b - arm), QPointF(a, b + arm))
            q.setPen(pen(clear(line_color, 0.4 * s.amount), max(1.0, side / 420), False))
            q.drawLine(QPointF(scan * wide, 0), QPointF(scan * wide, high))
        q.setPen(Qt.PenStyle.NoPen)
        pop = spring(clamp((n.at - 0.1) / 0.5))
        q.fillRect(QRectF(left - 1.55 * square * (1 if left > 2 * square else 0) + square * (1 - pop) / 2, (top - 0.42 * tall if above else top + 0.12 * tall) - square / 2 + square * (1 - pop) / 2 - (0 if above or left > 2 * square else 0.5 * tall), square * pop, square * pop), QColor(s.color2))
        if above:
            above.write(q, s.color, None, lambda g: Pose(there=clamp((n.at - 0.2) * 30 - g.number)))
        title.write(q, s.color, None, lambda g: Pose(there=clamp(typed - g.number)))
        last = max(0, min(len(letters) - 1, int(typed)))
        if n.at > begin and (typed < len(letters) or int(n.at * 2.4) % 2 == 0) and n.left > 0.2:
            sign = letters[last]
            x = title.x_of(sign.row) + (sign.x + (sign.wide if typed >= len(letters) else 0) + 0.08) * tall
            q.fillRect(QRectF(x, title.base(sign.row) - title.cap, 0.07 * tall, title.cap), QColor(s.color2))

    return lay(p, paint, None, 0.35 * (1 - s.amount))


@effect("doc_name", "Documentary name tag", "story", "A small square, a name in capitals and a fine line below it", long=4.0, text=("MARIA SANTOS\nHistorian", "Name, then what they do"), font=FONT, color=("#FFFFFF", "Text"), color2=(YELLOW, "Square"), size=(0.45, "Size"), strength=(0.55, "Shadow"), x=(0.08, "Left, right"), y=(0.84, "Up, down"), words="documentary lower third interview person expert introduce")
def doc_name(p, s, n):
    rows, side, (high, wide) = rows_in(s.text) or ["Name"], unit(p), p.shape[:2]
    tall = between(0.04, 0.12, s.size) * side
    left = s.x * wide + 0.75 * tall
    name = _put(rows[0].upper(), s.font, tall, left, s.y * high, wide=max(0.2 * wide, 0.95 * wide - left), apart=0.1)
    more = _put("\n".join(rows[1:]), PLAIN, 0.5 * tall, left, s.y * high + 0.95 * tall, wide=max(0.2 * wide, 0.95 * wide - left)) if rows[1:] else None
    if name is None:
        return p
    go = both(staying(n))
    a, b, c = (min(out(coming(n, k, 0.45, 0.6)), go) for k in (0, 0.5, 1))
    square = 0.42 * tall

    def paint(q):
        q.setPen(Qt.PenStyle.NoPen)
        q.fillRect(QRectF(left - 0.75 * tall, name.base(0) - name.cap / 2 - square / 2, square * a, square), QColor(s.color2))
        _wipe(q, name.box, b, lambda: name.write(q, s.color))
        if more:
            _wipe(q, more.box, c, lambda: more.write(q, s.color))

    return lay(p, paint, None, s.strength)


@effect("doc_year", "Year and place", "story", "A year or a place appears in the corner, beside a small square", long=4.0, text=("1898\nManila Bay", "The year, then the place"), font=FONT, color=("#FFFFFF", "Text"), color2=(RED, "Square"), size=(0.45, "Size"), strength=(0.5, "Shadow"), x=(0.08, "Left, right"), y=(0.13, "Up, down"), words="documentary date time stamp location corner")
def doc_year(p, s, n):
    rows, side, (high, wide) = rows_in(s.text) or ["1900"], unit(p), p.shape[:2]
    tall = between(0.05, 0.2, s.size) * side
    left = s.x * wide
    room = max(0.2 * wide, 0.95 * wide - left)
    first = _put(rows[0].upper(), s.font, tall, left + 0.42 * tall, s.y * high, wide=room, apart=0.06)
    more = _put("\n".join(rows[1:]).upper(), s.font, 0.42 * tall, left + 0.42 * tall, s.y * high + 0.86 * tall, wide=room, apart=0.14) if rows[1:] else None
    if first is None:
        return p
    go = clamp(staying(n) * 1.4)
    square = 0.2 * tall
    year = re.fullmatch(r"(\d{3,4})(s?)", rows[0].strip())
    roll = out(clamp(n.at / 0.9))

    def paint(q):
        q.setPen(Qt.PenStyle.NoPen)
        pop = spring(clamp(n.at / 0.45)) * go
        q.fillRect(QRectF(left, first.base(0) - first.cap, square * pop, square * pop), QColor(s.color2))
        shown = first
        if year and roll < 1:  # the last years run by
            shown = _put(f"{round(int(year[1]) - 40 * (1 - roll))}{year[2]}", s.font, first.tall, first.left, s.y * high, apart=0.06) or first
        shown.write(q, s.color, None, lambda g: Pose(there=min(go, clamp((n.at - 0.12) * 9 - 0.4 * g.number)) if not year else min(go, clamp((n.at - 0.1) * 8))))
        if more:
            more.write(q, s.color, None, lambda g: Pose(there=min(go, clamp((n.at - 0.55) * 34 - g.number))))

    return lay(p, paint, None, s.strength)


@effect("doc_source", "Source", "story", "Where a picture or a number comes from, tiny in a corner", long=4.0, text=("Source: your archive", "Source"), font=FONT, color=("#FFFFFF", "Text"), color2=("#0D0E11", "Box"), size=(0.35, "Size"), amount=(0.8, "How solid the box is"), x=(0.04, "Left, right"), y=(0.96, "Up, down"), words="documentary credit reference footnote archive")
def doc_source(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    tall = between(0.018, 0.05, s.size) * side
    words = _put("\n".join(rows_in(s.text)[:3]) or "Source", s.font, tall, s.x * wide + 0.5 * tall, 0, wide=0.9 * wide, apart=0.06)
    long, down = words.wide + tall, len(words.rows) * words.step + 0.5 * tall
    left, top = min(s.x * wide, wide - long), min(s.y * high, high - down)
    words.left, words.first = left + 0.5 * words.tall, top + 0.25 * tall + words.step / 2
    share = min(out(clamp(n.at / 0.4)), both(staying(n)))
    box = QRectF(left, top, long, down)

    def paint(q):
        def inside():
            q.fillRect(box, clear(s.color2, s.amount))
            words.write(q, s.color)

        _wipe(q, box, share, inside)

    return lay(p, paint, box)


@effect("doc_label", "Label", "story", "Every line has a box of its own, and the boxes wipe in one after another", long=4.0, text=("The old port\nof Manila", "Up to six lines"), font=FONT, color=("#FFFFFF", "Text"), color2=(RED, "Boxes"), size=(0.5, "Size"), strength=(0.0, "Shadow"), x=(0.08, "Left, right"), y=(0.72, "Up, down"), words="documentary tag caption text box explain")
def doc_label(p, s, n):
    side, (high, wide) = unit(p), p.shape[:2]
    tall = between(0.032, 0.14, s.size) * side
    left = s.x * wide
    room = max(0.25 * wide, 0.96 * wide - left)
    words = _put("\n".join(rows_in(wrapped(s.text, s.font, tall, room - 0.7 * tall))[:6]) or "Label", s.font, tall, left + 0.35 * tall, s.y * high, wide=room - 0.7 * tall, gap=1.36)
    tall, many = words.tall, len(words.rows)
    go = both(staying(n))
    first = QRectF(left, words.base(0) - words.cap - 0.33 * tall, words.wide + 0.7 * tall, many * words.step)

    def paint(q):
        for k, row in enumerate(words.rows):
            box = QRectF(left, words.base(k) - words.cap - 0.3 * tall, row.wide * tall + 0.7 * tall, words.cap + 0.6 * tall)
            share = min(out(coming(n, k / max(1, many - 1) if many > 1 else 0, 0.45, 0.16 * many)), go)

            def inside(k=k, box=box):
                q.fillRect(box, QColor(s.color2))
                words.write(q, s.color, k)

            _wipe(q, box, share, inside)

    return lay(p, paint, first.adjusted(-2, -2, 2, 2), s.strength)


@effect("doc_headline", "Headline", "story", "A printed headline, and a yellow marker goes over the *important* words", long=5.0, text=("The day that *changed everything* in Manila\nMorning edition", "Headline with *marked* words, small line"), font=(SERIF, "Font"), color=(INK, "Ink"), color2=("#FBFAF5", "Paper"), color3=(YELLOW, "Marker"), size=(0.5, "Size"), angle=(-1.5, "Turned"), amount=(0.6, "Text below it"), strength=(0.55, "Shadow"), **MIDDLE, words="documentary newspaper article news press highlight print")
def doc_headline(p, s, n):
    (high, wide), side = p.shape[:2], unit(p)
    rows = rows_in(s.text) or ["Headline"]
    title, words = marked(rows[0])
    page = min(0.9 * wide, 1.25 * side, 0.86 * high * 1.25)
    tall = between(0.05, 0.17, s.size) * page
    pad = 0.07 * page
    head = _fit(title, s.font, tall, page - 2 * pad, 0.5 * high, 0, 0, gap=1.14)
    small = _put(" · ".join(rows[1:]).replace("*", "") or " ", PLAIN, 0.03 * page, 0, 0, wide=page - 2 * pad) if rows[1:] else None
    text_high = len(head.rows) * head.step
    body = s.amount * 0.42 * page
    tall_page = pad * 1.5 + (0.075 * page if small else 0.02 * page) + text_high + body + (0.03 * page if body else 0.02 * page) + pad * 0.5
    if tall_page > 0.94 * high:
        body = max(0.0, body - (tall_page - 0.94 * high))
        tall_page = min(tall_page, 0.94 * high)
    left, top = s.x * wide - page / 2, s.y * high - tall_page / 2
    come, go = out(clamp(n.at / 0.55)), both(staying(n))
    zoom = 1 + 0.012 * n.at
    mark = both(clamp((n.at - min(1.1, 0.25 * n.length)) / max(0.5, min(1.5, 0.3 * n.length))))
    lines = dice(s.seed, 0, 5).uniform(0.86, 1.0, 200)

    def paint(q):
        q.translate(s.x * wide, s.y * high + (1 - come) * 0.12 * high)
        q.rotate(s.angle + 1.6 * (1 - come))
        q.scale(zoom, zoom)
        q.translate(-s.x * wide, -s.y * high)
        q.fillRect(QRectF(left, top, page, tall_page), QColor(s.color2))
        y = top + pad
        q.setPen(Qt.PenStyle.NoPen)
        if small:
            q.fillRect(QRectF(left + pad, y, page - 2 * pad, 0.004 * page), QColor(s.color))
            small.left, small.first = left + pad, y + 0.035 * page
            small.write(q, s.color)
            y += 0.062 * page
            q.fillRect(QRectF(left + pad, y, page - 2 * pad, 0.0015 * page), QColor(s.color))
        y += 0.02 * page
        head.left, head.first = left + pad, y + head.step / 2
        _marker(q, head, words, mark, s.color3)
        head.write(q, s.color)
        y += text_high + 0.035 * page
        if body > 0.03 * page:
            columns, gap = 3, 0.03 * page
            long = (page - 2 * pad - gap * (columns - 1)) / columns
            step, k = 0.024 * page, 0
            for c in range(columns):
                a, b = left + pad + c * (long + gap), y
                if c == 1 and body > 0.2 * page:  # a picture in the middle column
                    q.fillRect(QRectF(a, b, long, 0.14 * page), clear(s.color, 0.3))
                    b += 0.165 * page
                while b < y + body - step:
                    q.fillRect(QRectF(a, b, long * (lines[k % 200] if k % 6 != 5 else 0.55), 0.0085 * page), clear(s.color, 0.32))
                    b += step
                    k += 1

    return lay(p, paint, None, s.strength, min(come * 1.6, 1.0) * go)


@effect("doc_quote", "Printed quote", "story", "Words of somebody in printed letters, with their name below", long=5.0, text=("We were always *connected* by the sea\nMaria Santos, historian", "The words, then who said them"), font=(SERIF, "Font"), color=(INK, "Text"), color2=(YELLOW, "Marker"), color3=(RED, "Quotation mark"), size=(0.5, "Size"), strength=(0.0, "Shadow"), **MIDDLE, words="documentary citation said speech marker highlight")
def doc_quote(p, s, n):
    (high, wide), side = p.shape[:2], unit(p)
    rows = rows_in(s.text) or ["Quote"]
    said, words = marked(rows[0] if len(rows) < 3 else " ".join(rows[:-1]))
    who = rows[-1] if len(rows) > 1 else ""
    tall, room = between(0.05, 0.16, s.size) * side, min(0.82 * wide, 1.5 * side)
    text = _fit(said, s.font, tall, room, 0.62 * high, 0, s.y * high, gap=1.3)
    if text is None:
        return p
    tall = text.tall
    left = s.x * wide - max(text.wide, 0.5 * room) / 2
    text.left = left
    by = _put(who.replace("*", "").upper(), CAPS, max(0.034 * side, 0.36 * tall), left + 0.1 * side, text.first + (len(text.rows) - 0.5) * text.step + 0.75 * tall, wide=room - 0.1 * side, apart=0.1) if who else None
    quote = _put("“", SERIF, 2.6 * tall, left - 0.1 * tall, 0)
    go, many = both(staying(n)), text.words
    said_in = max(0.5, min(0.24 * many, n.length * 0.45))
    mark = both(clamp((n.at - said_in * 0.8 - 0.25) / 0.8))

    def paint(q):
        quote.first = text.first - 0.95 * tall
        quote.write(q, s.color3, None, lambda _: Pose(there=min(1.0, 3 * n.at), size=spring(clamp(n.at / 0.5))))
        _marker(q, text, words, mark, s.color2)

        def move(g):
            t = out(clamp((n.at - 0.15 - said_in * g.word / max(1, many)) / 0.35))
            return Pose(there=t, y=0.18 * (1 - t))

        text.write(q, s.color, None, move)
        if by:
            t = out(clamp((n.at - said_in - 0.2) / 0.5))
            q.fillRect(QRectF(left, by.base(0) - by.cap / 2 - 0.0022 * side, 0.075 * side * t, 0.0044 * side), QColor(s.color3))
            _wipe(q, by.box, t, lambda: by.write(q, s.color))

    return lay(p, paint, None, s.strength, go)


@effect("doc_words", "Large words", "story", "A sentence word by word, with a marker over the *important* ones", long=4.0, text=("Why is *everything* here?", "A sentence with *marked* words"), font=FONT, color=(INK, "Text"), color2=(YELLOW, "Marker"), size=(0.55, "Size"), speed=(0.5, "How quickly it comes"), strength=(0.0, "Shadow"), **MIDDLE, words="documentary statement question sentence kinetic big text")
def doc_words(p, s, n):
    (high, wide), side = p.shape[:2], unit(p)
    said, words = marked(s.text or "Words")
    room = min(0.84 * wide, 1.5 * side)
    text = _fit(said, s.font, between(0.06, 0.24, s.size) * side, room, 0.7 * high, 0, s.y * high, gap=1.14)
    if text is None:
        return p
    text.left = s.x * wide - text.wide / 2
    go, many = both(staying(n)), max(1, text.words)
    all_ = min(many * between(0.34, 0.08, s.speed), 0.6 * n.length)
    mark = both(clamp((n.at - all_ - 0.1) / 0.6))
    zoom = 1 + 0.008 * n.at

    def paint(q):
        q.translate(s.x * wide, s.y * high)
        q.scale(zoom, zoom)
        q.translate(-s.x * wide, -s.y * high)
        _marker(q, text, words, mark, s.color2)
        text.write(q, s.color, None, lambda g: Pose(there=clamp((n.at - all_ * g.word / many) * 9), y=0.22 * (1 - out(clamp((n.at - all_ * g.word / many) / 0.3)))))

    return lay(p, paint, None, s.strength, go)


# Numbers


@effect("doc_number", "Large number", "story", "A number counts up, with a line and a few words below it", long=4.0, text=("7,641\nislands", "The number, then what it is"), font=FONT, color=(INK, "Number"), color2=(RED, "Line"), color3=("#5A5F6A", "Words"), size=(0.55, "Size"), speed=(0.5, "Counting speed"), strength=(0.0, "Shadow"), **MIDDLE, words="documentary statistic count data figure")
def doc_number(p, s, n):
    (high, wide), side = p.shape[:2], unit(p)
    rows = rows_in(s.text) or ["100"]
    amount, tall = _amount(rows[0]), between(0.14, 0.52, s.size) * side
    middle = s.x * wide
    rest = f" {amount.name}" if amount and amount.name else ""
    end = (amount.at(1) if amount else rows[0]) + rest
    full = _put(end, s.font, tall, middle, s.y * high, "center", 0.88 * wide)
    tall = full.tall
    t = out(clamp((n.at + 1 / 60) / between(2.4, 0.4, s.speed)))
    now = _put((amount.at(t) + rest) if amount and not (amount.value == int(amount.value) and 1000 <= amount.value <= 2100 and not amount.comma and not amount.before) else rows[0], s.font, tall, middle, s.y * high, "center", 0.92 * wide)
    more = _fit(" ".join(rows[1:]), s.font, min(0.085 * side, 0.36 * tall), min(0.8 * wide, 1.3 * side), 0.3 * high, middle, 0, "center") if rows[1:] else None
    go, come, line = both(staying(n)), out(clamp(n.at / 0.35)), out(clamp((n.at - 0.25) / 0.7))
    low = full.base(0) + 0.24 * tall

    def paint(q):
        now.write(q, s.color, None, lambda _: Pose(there=come, y=0.12 * (1 - come)))
        long = min(full.wide, 0.5 * wide)
        q.fillRect(QRectF(middle - long / 2, low, long * line, 0.011 * side), QColor(s.color2))
        if more:
            more.first = low + 0.055 * side + more.step / 2
            more.write(q, s.color3, None, lambda g: Pose(there=clamp((n.at - 0.5) * 4 - 0.25 * g.word)))

    return lay(p, paint, None, s.strength, go)


NUMBERS = "Title, then a name and number in a line"


def _heading(q, before: list[str], left: float, y: float, side: float, wide: float, ink: str, accent: str, share: float) -> None:
    """The title of a chart, with a small line above it."""
    if not before:
        return
    q.fillRect(QRectF(left, y - 0.036 * side, 0.07 * side * share, 0.008 * side), QColor(accent))
    if title := _put(before[0], CAPS, 0.078 * side, left, y + 0.035 * side, wide=wide):
        _wipe(q, title.box, share, lambda: title.write(q, ink))
    if before[1:] and (more := _put(" ".join(before[1:]), PLAIN, 0.03 * side, left, y + 0.105 * side, wide=wide)):
        more.write(q, ink, None, lambda _: Pose(there=0.7 * share))


@effect("doc_columns", "Columns", "story", "Columns grow from a line, the last one in the strong color", long=5.0, text=("People in the Philippines, in millions\n1980 48\n2000 78\n2020 110\nSource: your source", NUMBERS), color=("#3F4C5C", "Columns"), color2=(RED, "Strong color"), color3=(INK, "Text"), size=(0.72, "Size"), amount=(0.62, "Width of the columns"), strength=(0.0, "Shadow"), **MIDDLE, words="documentary chart bar graph statistic data comparison infographic")
def doc_columns(p, s, n):
    (high, wide), side = p.shape[:2], unit(p)
    before, found, after = _numbers(s.text)
    if not found:
        return p
    long, tall = min(0.88 * wide, between(0.5, 1.6, s.size) * side), min(0.8 * high, between(0.4, 1.35, s.size) * side)
    left, top = s.x * wide - long / 2, s.y * high - tall / 2
    ground, ceiling = top + tall * 0.88, top + tall * (0.3 if before else 0.12)
    most, many = max(1e-9, max(abs(a.value) for a in found)), len(found)
    step = long / many
    go, head = both(staying(n)), out(clamp(n.at / 0.6))

    def paint(q):
        _heading(q, before, left, top + 0.04 * side, side, long, s.color3, s.color2, head)
        for k in range(5):  # fine lines behind them
            y = ground - (ground - ceiling) * k / 4
            q.fillRect(QRectF(left, y, long * head, max(1.0, 0.0022 * side)), clear(s.color3, 0.16 if k else 0.0))
        for k, a in enumerate(found):
            t = out(coming(n, k / max(1, many - 1), 0.75, min(1.4, 0.24 * many)))
            strong = k == many - 1 if many > 2 else abs(a.value) == most
            up_, bar = (ground - ceiling) * abs(a.value) / most * t, step * between(0.25, 0.95, s.amount)
            x = left + step * (k + 0.5)
            q.fillRect(QRectF(x - bar / 2, ground - up_, bar, up_), QColor(s.color2 if strong else s.color))
            if t > 0.02 and (number := _put(a.at(t), CAPS, min(0.062 * side, 0.36 * step), x, 0, "center", step * 0.94)):
                number.first = ground - up_ - 0.8 * number.tall
                box = number.box_of(0, 0.26)
                q.fillRect(box, QColor(s.color3 if not strong else s.color2))
                number.write(q, ink_on(s.color3 if not strong else s.color2), None, lambda _, t=t: Pose(there=clamp(t * 3)))
            if name := _put(wrapped(a.name, CAPS, 0.046 * side, step * 1.15), CAPS, 0.046 * side, x, ground + 0.05 * side, "center", step * 0.94):
                name.first = ground + 0.05 * side
                name.write(q, s.color3, None, lambda _, t=t: Pose(there=clamp(t * 3)))
        q.fillRect(QRectF(left, ground, long * head, 0.005 * side), QColor(s.color3))
        if after and (more := _put(" ".join(after), CAPS, 0.026 * side, left, top + tall * 1.0, wide=long)):
            more.write(q, s.color3, None, lambda _: Pose(there=0.6 * head))

    return lay(p, paint, None, s.strength, go)


@effect("doc_line", "Line over time", "story", "A line runs through the years, and a box shows where it ends", long=5.0, text=("Price of rice, pesos a kilo\n2016 37\n2018 44\n2020 41\n2022 43\n2024 56", NUMBERS), color=(RED, "Line"), color2=("#8A909C", "Fine lines"), color3=(INK, "Text"), size=(0.72, "Size"), amount=(0.45, "Color below the line"), strength=(0.0, "Shadow"), **MIDDLE, words="documentary chart graph trend growth years statistic data infographic")
def doc_line(p, s, n):
    (high, wide), side = p.shape[:2], unit(p)
    before, found, after = _numbers(s.text)
    if len(found) < 2:
        return p
    long, tall = min(0.86 * wide, between(0.5, 1.6, s.size) * side), min(0.8 * high, between(0.4, 1.3, s.size) * side)
    left, top = s.x * wide - long / 2, s.y * high - tall / 2
    ground, ceiling = top + tall * 0.88, top + tall * (0.34 if before else 0.14)
    values = [a.value for a in found]
    low, most = min(values), max(values)
    low = low - 0.25 * (most - low) if most > low else low - 1
    low = 0.0 if 0 < min(values) and low < 0 else low
    room, step = 0.06 * long, long * 0.88 / (len(found) - 1)
    spots = [QPointF(left + room + step * k, ground - (ground - ceiling) * (v - low) / max(1e-9, most - low)) for k, v in enumerate(values)]
    go, head = both(staying(n)), out(clamp(n.at / 0.6))
    t = both(clamp((n.at - 0.35) / max(0.8, min(2.4, 0.45 * n.length))))
    path = QPainterPath(spots[0])
    for spot in spots[1:]:
        path.lineTo(spot)

    def paint(q):
        _heading(q, before, left, top + 0.04 * side, side, long, s.color3, s.color, head)
        thin = QPen(QColor(s.color2), max(1.0, 0.0024 * side), Qt.PenStyle.DotLine)
        q.setPen(thin)
        for k in range(1, 5):
            y = ground - (ground - ceiling) * k / 4
            q.drawLine(QPointF(left, y), QPointF(left + long * head, y))
        gone = path.pointAtPercent(t) if t > 0 else spots[0]
        q.setPen(Qt.PenStyle.NoPen)
        line = drawn_until(path, t) if 0 < t < 1 else path
        if t > 0:
            if s.amount > 0:
                under = QPainterPath(line)
                under.lineTo(gone.x(), ground)
                under.lineTo(spots[0].x(), ground)
                q.fillPath(under, clear(s.color, 0.42 * s.amount))
            q.strokePath(line, pen(s.color, 0.011 * side))
        skip = max(1, math.ceil(0.125 * side / step))
        for k, (spot, a) in enumerate(zip(spots, found)):
            on = clamp((gone.x() - spot.x()) / (0.3 * step) + 1) if t > 0 else 0.0
            q.setBrush(QColor(s.color))
            q.setPen(Qt.PenStyle.NoPen)
            if len(found) <= 12:
                q.drawEllipse(spot, 0.011 * side * on, 0.011 * side * on)
            if (k % skip == 0 and k <= len(found) - 1 - skip or k == len(found) - 1) and (name := _put(a.name, CAPS, 0.044 * side, spot.x(), ground + 0.05 * side, "center", step * skip * 1.05)):
                name.write(q, s.color3, None, lambda _, on=on: Pose(there=0.3 * head + 0.7 * on))
        q.fillRect(QRectF(left, ground, long * head, 0.005 * side), QColor(s.color3))
        a, b = found[0], found[-1]
        now = Amount(b.name, a.value + (b.value - a.value) * t if t < 1 else b.value, b.before, b.after, b.decimals, b.comma)
        if t > 0 and (number := _put(now.at(1), CAPS, 0.07 * side, 0, gone.y() - 0.085 * side)):
            number.left = min(max(left, gone.x() - number.wide / 2), left + long - number.wide)
            box = number.box_of(0, 0.3)
            q.fillRect(box, QColor(s.color3))
            number.write(q, ink_on(s.color3))
        if after and (more := _put(" ".join(after), CAPS, 0.026 * side, left, top + tall * 1.0, wide=long)):
            more.write(q, s.color3, None, lambda _: Pose(there=0.6 * head))

    return lay(p, paint, None, s.strength, go)


def share_in(text: str) -> tuple[int, int, str]:
    """How many of how many: "12 of 100", "1 in 4", "35%". And the words that are left."""
    rest = " ".join(rows_in(text))
    if m := re.search(r"(\d[\d,]*)\s*(?:out of|of every|in every|of|in|sa|/)\s*(\d[\d,]*)", rest):
        some, every = (int(v.replace(",", "")) for v in m.groups())
    elif m := re.search(r"(\d+(?:\.\d+)?)\s*(?:%|percent|porsyento)", rest):
        some, every = round(float(m[1])), 100
    elif m := re.search(r"\d+", rest):
        some, every = int(m[0]), 100
    else:
        return 0, 100, rest
    if every > 400:
        some, every = round(100 * some / every), 100
    return min(some, max(1, every)), max(1, every), " ".join((rest[: m.start()] + rest[m.end() :]).split())


SIGNS = {"dots": "Dots", "people": "People", "squares": "Squares"}


@effect("doc_dots", "So many of 100", "story", "A field of dots or people, and some of them take the strong color", long=4.5, text=("12 of 100\npeople live in Metro Manila", "12 of 100, 1 in 4 or 35%, then words"), shape=("dots", "Made of", SIGNS), color=("#C3BDB0", "The others"), color2=(RED, "Strong color"), color3=(INK, "Text"), size=(0.7, "Size"), strength=(0.0, "Shadow"), **MIDDLE, words="documentary percent share people population statistic waffle chart infographic")
def doc_dots(p, s, n):
    (high, wide), side = p.shape[:2], unit(p)
    some, every, words = share_in(s.text)
    columns = (20 if s.shape == "people" and wide > high else 10) if every == 100 else max(1, round(math.sqrt(every * (1.0 if s.shape != "people" else 1.7))))
    if every <= 5:
        columns = every
    rows = math.ceil(every / columns)
    long = min(0.8 * wide, between(0.4, 1.05, s.size) * side)
    cell = min(long / columns, 0.62 * high / rows * (0.56 if s.shape == "people" else 1), 0.3 * side)
    down = cell * (1.75 if s.shape == "people" else 1.0)
    text = _fit(words, CAPS, 0.07 * side, min(0.86 * wide, 1.3 * side), 0.2 * high, 0, 0, "center") if words else None
    below = 0.05 * side + len(text.rows) * text.step if text else 0
    left, top = s.x * wide - cell * columns / 2, s.y * high - (down * rows + below) / 2
    go = both(staying(n))
    chosen = min(0.45 * n.length, 1.1)

    def paint(q):
        q.setPen(Qt.PenStyle.NoPen)
        for k in range(every):
            i, j = k % columns, k // columns
            come = out(clamp((n.at - 0.45 * (i + j) / (columns + rows)) / 0.3))
            if come <= 0:
                continue
            mine = clamp((n.at - chosen - 0.7 * k / max(1, some)) / 0.18) if k < some else 0.0
            x, y = left + cell * (i + 0.5), top + down * (j + 0.5)
            far = cell * 0.34 * come * (1 + 0.25 * math.sin(math.pi * mine))
            color = QColor(s.color2 if mine > 0.5 else s.color)
            q.setBrush(color)
            if s.shape == "squares":
                q.drawRect(QRectF(x - far, y - far, 2 * far, 2 * far))
            elif s.shape == "people":
                q.drawEllipse(QPointF(x, y - 1.35 * far), 0.62 * far, 0.62 * far)
                body = QPainterPath()
                body.addRoundedRect(QRectF(x - 0.95 * far, y - 0.55 * far, 1.9 * far, 2.5 * far), 0.8 * far, 0.8 * far)
                q.drawPath(body)
            else:
                q.drawEllipse(QPointF(x, y), far, far)
        if text:
            text.left, text.first = s.x * wide - text.wide / 2, top + down * rows + 0.05 * side + text.step / 2
            text.write(q, s.color3, None, lambda g: Pose(there=clamp((n.at - chosen) * 5 - 0.35 * g.word)))

    return lay(p, paint, None, s.strength, go)


AREAS = {"circles": "Circles", "squares": "Squares", "bars": "Bars"}


@effect("doc_compare", "How large beside it", "story", "Two or more things as large as their numbers", long=4.5, text=("Philippines 300,000 km²\nJapan 378,000 km²", "A name and a number in a line"), shape=("circles", "Drawn as", AREAS), color=("#3F4C5C", "The first"), color2=(RED, "The largest"), color3=(INK, "Text"), size=(0.6, "Size"), strength=(0.0, "Shadow"), **MIDDLE, words="documentary compare size area versus difference infographic")
def doc_compare(p, s, n):
    (high, wide), side = p.shape[:2], unit(p)
    before, found, after = _numbers(s.text, 7)
    found = found[:4]
    if not found:
        return p
    most, many, upright = max(1e-9, max(abs(a.value) for a in found)), len(found), high > wide
    go = both(staying(n))
    far = between(0.16, 0.42, s.size) * side  # half of the largest one
    parts = [(math.sqrt(abs(a.value) / most) if s.shape != "bars" else 1.0) for a in found]
    if s.shape == "bars":
        far, upright = far * 0.42, True
    room = [max(2 * far * k, 0.13 * side) + (0.13 * side if upright else 0.0) for k in parts]
    if upright and sum(room) > 0.8 * high or not upright and sum(room) + 0.06 * side * many > 0.9 * wide:
        by = 0.8 * high / sum(room) if upright else 0.9 * wide / (sum(room) + 0.06 * side * many)
        far, room = far * by, [r * by for r in room]
    place = (s.y * high - sum(room) / 2) if upright else (s.x * wide - sum(room) / 2 - 0.03 * side * (many - 1))

    def paint(q):
        at = place
        q.setPen(Qt.PenStyle.NoPen)
        if before and (title := _put(" ".join(before), CAPS, 0.06 * side, s.x * wide, (at if upright else s.y * high - far) - 0.09 * side, "center", 0.86 * wide)):
            title.write(q, s.color3, None, lambda _: Pose(there=clamp(n.at * 3)))
        for k, (a, share, space) in enumerate(zip(found, parts, room)):
            t = spring(coming(n, k / max(1, many - 1), 0.9, 0.7)) if many > 1 else spring(coming(n, 0, 0.9))
            color = QColor(s.color2 if abs(a.value) == most else s.color)
            q.setBrush(color)
            r = far * share * t
            if upright:
                x, y = s.x * wide, at + (space - 0.12 * side * (space / max(1.0, space))) / 2
                label = at + space - 0.075 * side
            else:
                x, y = at + space / 2, s.y * high
                label = s.y * high + far + 0.055 * side
            if s.shape == "circles":
                q.drawEllipse(QPointF(x, y), r, r)
            elif s.shape == "squares":
                q.drawRect(QRectF(x - r, y - r, 2 * r, 2 * r))
            else:
                long = 0.84 * min(wide, 1.5 * side)
                q.drawRect(QRectF(s.x * wide - long / 2, y - 0.8 * far, long * abs(a.value) / most * clamp(t), 1.6 * far))
            there = clamp((n.at - 0.35 * k - 0.3) * 4)
            if name := _put(f"{a.name}\n{a.at(clamp(t))}" if s.shape != "bars" else f"{a.name}  {a.at(clamp(t))}", CAPS, 0.05 * side, x if s.shape != "bars" else s.x * wide - 0.42 * min(wide, 1.5 * side), label, "center" if s.shape != "bars" else "left", 0.86 * wide if upright else space + 0.05 * side, gap=1.05):
                name.write(q, s.color3, None, lambda _, there=there: Pose(there=there))
            at += space + (0 if upright else 0.06 * side)
        if after and (more := _put(" ".join(after), CAPS, 0.026 * side, s.x * wide, min(0.95 * high, (at if upright else s.y * high + far + 0.12 * side) + 0.04 * side), "center", 0.86 * wide)):
            more.write(q, s.color3, None, lambda _: Pose(there=0.6))

    return lay(p, paint, None, s.strength, go)


# How things hang together


@effect("doc_timeline", "Timeline", "story", "A dotted line runs from year to year, and stops at each of them", long=7.0, text=("1521 Magellan arrives\n1565 Spain stays\n1898 Independence is declared\n1946 A republic", "A year and what happened, in lines"), font=FONT, color=(INK, "Text"), color2=(RED, "Now"), color3=("#8A909C", "Line"), size=(0.55, "Size"), strength=(0.0, "Shadow"), **MIDDLE, words="documentary history years events date story chronology")
def doc_timeline(p, s, n):
    (high, wide), side = p.shape[:2], unit(p)
    events = []
    for row in rows_in(s.text)[:12]:
        m = re.match(r"(.{0,12}?\d[\d/.\-–]*s?(?:\s?(?:BC|AD|BCE|CE))?)[\s:,–-]+(.*)", row)
        events.append((m[1].strip(), m[2].strip()) if m else ("", row))
    if not events:
        return p
    many, tall = len(events), between(0.07, 0.24, s.size) * side
    step = min(0.62 * wide, 0.85 * side)
    each = max(0.2, (n.length - 1.0) / many)
    slide = 0.55 * min(1.0, each / 1.2)
    now = min(many - 1, sum(both(clamp((n.at - 0.3 - each * k) / slide)) for k in range(1, many)))
    go, begin = both(staying(n)), out(clamp(n.at / 0.6))
    y, middle = s.y * high, s.x * wide

    def paint(q):
        line = QPen(QColor(s.color3), 0.005 * side, Qt.PenStyle.CustomDashLine, Qt.PenCapStyle.RoundCap)
        line.setDashPattern([0.1, 2.6])
        q.setPen(line)
        a, b = middle - now * step, middle + (many - 1 - now) * step
        shift = max(0.0, -0.02 * wide - a)
        dash = 0.005 * side * 2.7
        start = a + math.floor(shift / dash) * dash  # the dots go with the line
        end = min(b, 1.02 * wide)
        if end > start:
            q.drawLine(QPointF(start, y), QPointF(start + (end - start) * begin, y))
        q.setPen(pen(s.color2, 0.007 * side))
        if middle > max(start, 0):
            q.drawLine(QPointF(max(start, -0.02 * wide), y), QPointF(middle * begin if now < 0.01 else middle, y)) if now > 0.01 else None
        q.setPen(Qt.PenStyle.NoPen)
        for k, (when, what) in enumerate(events):
            x = middle + (k - now) * step
            near = max(0.0, 1 - abs(k - now))
            if not -step < x < wide + step:
                continue
            there = (0.28 + 0.72 * near) * begin
            q.setBrush(QColor(s.color2 if k <= now + 0.02 else s.color3))
            q.drawEllipse(QPointF(x, y), (0.012 + 0.012 * near) * side, (0.012 + 0.012 * near) * side)
            size = 0.72 + 0.28 * near
            if when and (year := _put(when, s.font, tall * size, x, y - 0.045 * side - 0.55 * tall * size, "center", step * 0.96)):
                year.write(q, s.color2 if near > 0.5 else s.color, None, lambda _, there=there: Pose(there=there))
            if what and (words := _fit(what, s.font, 0.44 * tall * size, step * 0.9, 0.4 * high, x, 0, "center")):
                words.first = y + 0.06 * side + words.step / 2
                words.write(q, s.color, None, lambda _, there=there: Pose(there=there))

    return lay(p, paint, None, s.strength, go)


@effect("doc_boxes", "Who is above whom", "story", "Boxes hang together with lines, from the top to the bottom", long=5.0, text=("President\nVice president\nSenate\nHouse", "The top, then what is below it"), font=FONT, color=("#FFFFFF", "Text"), color2=("#12676B", "Boxes"), color3=(RED, "The top box"), size=(0.55, "Size"), amount=(0.5, "Lines"), strength=(0.25, "Shadow"), **MIDDLE, words="documentary organization chart hierarchy structure network group parts tree")
def doc_boxes(p, s, n):
    (high, wide), side = p.shape[:2], unit(p)
    rows = [r.replace("*", "") for r in rows_in(s.text)[:9]] or ["Top"]
    tall, below = between(0.032, 0.085, s.size) * side, rows[1:]
    columns = max(1, min(len(below), int(wide / (0.4 * side)) if wide > high else 2))
    lines = math.ceil(len(below) / columns) if below else 0
    long, down = min(0.9 * wide, columns * 6.4 * tall), 1.9 * tall
    gap = 1.5 * tall
    top = s.y * high - (down + lines * (down + gap)) / 2
    go = both(staying(n))
    line = ink_on(s.color) if s.amount > 0 else s.color2

    def box(q, text: str, x: float, y: float, color: str, share: float, most: float) -> None:
        words = _put(text, s.font, tall, x, y, "center", most - tall)
        half = min(most, max(3.6 * tall, words.wide + 1.2 * tall)) / 2
        shape = QRectF(x - half, y - down / 2, 2 * half, down)
        _wipe(q, shape, share, lambda: (q.fillRect(shape, QColor(color)), words.write(q, s.color)))

    def paint(q):
        x, y = s.x * wide, top + down / 2
        step = long / columns
        for k, _ in enumerate(below):
            i, j = k % columns, k // columns
            row = min(columns, len(below) - j * columns)
            bx, by = x + (i - (row - 1) / 2) * step, y + (j + 1) * (down + gap)
            t = out(coming(n, k / max(1, len(below)), 0.6, 0.9 + 0.12 * len(below)))
            if s.amount > 0:
                path = QPainterPath(QPointF(x, y + down / 2))
                turn = by - down / 2 - gap / 2
                path.lineTo(x, turn)
                path.lineTo(bx, turn)
                path.lineTo(bx, by - down / 2)
                q.strokePath(drawn_until(path, t), pen(clear(s.color2, clamp(2 * s.amount)), 0.006 * side, False))
        q.setPen(Qt.PenStyle.NoPen)
        for k, text in enumerate(below):
            i, j = k % columns, k // columns
            row = min(columns, len(below) - j * columns)
            bx, by = x + (i - (row - 1) / 2) * step, y + (j + 1) * (down + gap)
            box(q, text, bx, by, s.color2, clamp(2 * out(coming(n, k / max(1, len(below)), 0.6, 0.9 + 0.12 * len(below))) - 0.9), 0.94 * step)
        box(q, rows[0], x, y, s.color3, out(clamp(n.at / 0.45)), 0.9 * wide)

    del line
    return lay(p, paint, None, s.strength, go)


@effect("doc_points", "Numbered points", "story", "A title, and points with round numbers that come one after another", long=6.0, text=("Three reasons\nThe sea was the road\nTrade came by ship\nThe land was hard to cross", "The title, then the points"), font=FONT, color=(INK, "Text"), color2=(RED, "Numbers"), size=(0.62, "Size"), strength=(0.0, "Shadow"), **MIDDLE, words="documentary list reasons steps facts bullet")
def doc_points(p, s, n):
    (high, wide), side = p.shape[:2], unit(p)
    rows = rows_in(s.text)[:8] or ["Points"]
    tall, room = between(0.04, 0.1, s.size) * side, min(0.86 * wide, 1.4 * side)
    title = _fit(rows[0], s.font, 1.35 * tall, room, 0.3 * high, 0, 0)
    points = [_fit(row, s.font, tall, room - 2.1 * tall, 0.3 * high, 0, 0, gap=1.1) for row in rows[1:]]
    heights = [max(1.75 * tall, len(t.rows) * t.step + 0.75 * tall) for t in points]
    total = len(title.rows) * title.step + 0.6 * tall + sum(heights)
    by = min(1.0, 0.86 * high / total)
    left, top = s.x * wide - room / 2, s.y * high - total / 2
    go, each = both(staying(n)), max(0.25, (n.length - 1.6) / max(1, len(points)))
    each = min(each, 1.6)

    def paint(q):
        q.translate(s.x * wide, s.y * high)
        q.scale(by, by)
        q.translate(-s.x * wide, -s.y * high)
        title.left, title.first = left, top + title.step / 2
        _wipe(q, title.box, out(clamp(n.at / 0.5)), lambda: title.write(q, s.color))
        y = top + len(title.rows) * title.step + 0.6 * tall
        for k, (text, tall_) in enumerate(zip(points, heights)):
            t = clamp((n.at - 0.45 - each * k) / 0.45)
            if t > 0:
                middle, far = y + tall_ / 2, 0.68 * tall * spring(t)
                q.setPen(Qt.PenStyle.NoPen)
                q.setBrush(QColor(s.color2))
                q.drawEllipse(QPointF(left + 0.68 * tall, middle), far, far)
                if number := _put(str(k + 1), s.font, 0.8 * tall, left + 0.68 * tall, middle, "center"):
                    number.write(q, ink_on(s.color2), None, lambda _, t=t: Pose(there=clamp(2 * t - 0.6)))
                text.left, text.first = left + 2.1 * tall, middle - (len(text.rows) - 1) / 2 * text.step
                text.write(q, s.color, None, lambda _, t=t: Pose(there=out(t), x=-0.3 * (1 - out(t))))
            y += tall_

    return lay(p, paint, None, s.strength, go)


# Pictures

PRINTS = {"bw": "Black and white", "dots": "Printed dots", "two": "Two colors", "color": "As it is"}


@lru_cache(maxsize=6)
def _nobody(size: int) -> np.ndarray:
    """A head and shoulders, until the user gives a picture."""
    from .letters import sheet

    def paint(q):
        q.setPen(Qt.PenStyle.NoPen)
        q.fillRect(QRectF(0, 0, size, size), QColor("#C9C4BA"))
        q.setBrush(QColor("#6F6C67"))
        q.drawEllipse(QRectF(size * 0.13, size * 0.68, size * 0.74, size * 0.7))
        q.setBrush(QColor("#8A8680"))
        q.drawEllipse(QPointF(size * 0.5, size * 0.42), size * 0.18, size * 0.225)

    return sheet(size, size, paint)


@lru_cache(maxsize=12)
def _drawn(what: str, wide: int, high: int) -> np.ndarray:
    """A stand-in: a large sign on a plain ground, such as the picture of a ship."""
    from .letters import sheet

    def paint(q):
        q.fillRect(QRectF(0, 0, wide, high), QColor("#D8D2C4"))
        q.setPen(Qt.PenStyle.NoPen)
        q.setBrush(QColor("#BDB6A6"))
        q.drawEllipse(QPointF(wide / 2, high * 0.5), min(wide, high) * 0.4, min(wide, high) * 0.4)

    page = sheet(wide, high, paint)
    if what:
        size = int(min(wide, high) * 0.66)
        sign = cv2.resize(drawing(what, 320), (size, size), interpolation=cv2.INTER_AREA)
        x, y = (wide - size) // 2, (high - size) // 2
        part = page[y : y + size, x : x + size]
        solid_ = 255 - sign[..., 3:4].astype(np.uint16)
        part[:] = np.minimum(255, sign.astype(np.uint16) + part * solid_ // 255).astype(np.uint8)
    return page


def _sign(text: str) -> tuple[str, str]:
    """The emoji at the start of a line, and the rest of it."""
    m = re.match(r"([\U0001F000-\U0001FAFF\u2600-\u27BF\u2B00-\u2BFF][\uFE0F\u200D\U0001F000-\U0001FAFF\u2600-\u27BF]*)\s*(.*)", text, re.S)
    return (m[1], m[2]) if m else ("", text)


def _printed(picture: np.ndarray, how: str, dark: str, light: str, fine: float) -> np.ndarray:
    """In black and white, in dots, or in two colors. Keeps how solid it is."""
    colors = picture[..., :3]
    if how == "color":
        return picture
    shade = cv2.createCLAHE(1.6, (4, 4)).apply(grey(np.ascontiguousarray(colors)))
    if how == "two":
        made = two_colors(shade, dark, light)
    elif how == "dots":
        high, wide = shade.shape
        x, y = np.meshgrid(np.arange(wide, dtype=np.float32), np.arange(high, dtype=np.float32))
        turn = 2 * math.pi / max(3.0, fine) * math.sqrt(0.5)
        wave = np.cos((x + y) * turn) * np.cos((x - y) * turn) * 0.25 + 0.5
        made = two_colors(np.clip((shade.astype(np.float32) / 255 * 1.1 - 0.05 - wave) * 255 * 3.0 + 128, 0, 255).astype(np.uint8), dark, light)
    else:
        made = three(cv2.convertScaleAbs(shade, alpha=1.08, beta=-8))
    if picture.shape[2] == 4:
        much = picture[..., 3:4]
        made = np.dstack([(made.astype(np.uint16) * much // 255).astype(np.uint8), much])
    return np.ascontiguousarray(made)


def _with_all(picture: np.ndarray) -> np.ndarray:
    return picture if picture.shape[2] == 4 else np.dstack([picture, np.full(picture.shape[:2], 255, np.uint8)])


def _small(film: np.ndarray, most: float) -> np.ndarray:
    """Not larger than it is seen: everything after this is quicker."""
    by = most / max(film.shape[:2])
    return cv2.resize(film, None, fx=by, fy=by, interpolation=cv2.INTER_AREA) if by < 0.8 else film


@effect("doc_photo", "Photo with a frame", "story", "Your picture as an old print with a thick frame, that slowly comes closer", long=5.0, text=("🚢 The port\nabout 1900", "Emoji until you add a file, label lines"), media_id=("", "Your picture or clip"), shape=("bw", "Printed as", PRINTS), color=("#FFFFFF", "Text of the label"), color2=(RED, "Label"), color3=(INK, "Frame and dark color"), size=(0.62, "Size"), amount=(0.35, "Frame"), angle=(-1.2, "Turned"), strength=(0.6, "Shadow"), **MIDDLE, words="documentary archive picture image print old frame polaroid slide")
def doc_photo(p, s, n):
    (high, wide), side = p.shape[:2], unit(p)
    sign, words = _sign(s.text)
    far = between(0.34, 1.0, s.size) * side
    if isinstance(n.film, np.ndarray):
        film = _small(_with_all(n.film), far * 1.35)
    else:
        a, b = (round(far), round(far * 0.76)) if wide >= high else (round(far * 0.86), round(far))
        film = _drawn(sign, max(8, a), max(8, b))
    ratio = min(max(film.shape[1] / film.shape[0], 0.6), 1.9)
    long, down = (far, far / ratio) if ratio >= 1 else (far * ratio, far)
    film = _printed(film, s.shape, s.color3, "#F4EFE2", 0.011 * side)
    come, go = out(clamp(n.at / 0.6)), both(staying(n))
    edge, zoom = 0.055 * side * s.amount, 1.03 + 0.014 * n.at
    x, y = s.x * wide, s.y * high
    box = QRectF(x - long / 2, y - down / 2, long, down)
    tall = 0.058 * side
    label = _put("\n".join(rows_in(words)[:3]), CAPS, tall, box.left() + 0.35 * tall, 0, wide=long * 0.92, gap=1.36) if words.strip() else None

    def paint(q):
        q.translate(x, y + 0.1 * high * (1 - come))
        q.rotate(s.angle * (2 - come))
        q.scale(1 + 0.004 * n.at, 1 + 0.004 * n.at)
        q.translate(-x, -y)
        q.fillRect(box.adjusted(-edge, -edge, edge, edge), QColor(s.color3))
        path, inner = QPainterPath(), box
        path.addRect(inner)
        q.save()
        q.setClipRect(inner, Qt.ClipOperation.IntersectClip)
        q.translate(x, y)
        q.scale(zoom, zoom)
        q.translate(-x, -y)
        _inside(q, path, film)
        q.restore()
        if label:
            label.first = box.bottom() - 0.2 * tall - (len(label.rows) - 1) * label.step
            for k, row in enumerate(label.rows):
                t = out(clamp((n.at - 0.6 - 0.14 * k) / 0.4))
                back = QRectF(box.left() - edge * 1.2, label.base(k) - label.cap - 0.3 * tall, row.wide * label.tall + 0.7 * tall + edge * 1.2, label.cap + 0.6 * tall)
                _wipe(q, back, t, lambda k=k, back=back: (q.fillRect(back, QColor(s.color2)), label.write(q, s.color, k)))

    return lay(p, paint, None, s.strength, min(1.0, come * 1.5) * go)


@effect("doc_portrait", "Round portrait", "story", "A face in a ring, printed in two colors, with a name in boxes", long=4.5, text=("José Rizal\nWriter", "Name, then what they do"), media_id=("", "Your picture or clip"), shape=("two", "Printed as", PRINTS), color=(INK, "Dark color"), color2=("#E9C15A", "Light color"), color3=(RED, "Ring and boxes"), size=(0.55, "Size"), strength=(0.35, "Shadow"), x=(0.5, "Left, right"), y=(0.44, "Up, down"), words="documentary person face people who president leader head")
def doc_portrait(p, s, n):
    (high, wide), side = p.shape[:2], unit(p)
    far = between(0.1, 0.36, s.size) * side
    film = _small(_with_all(n.film), far * 2.4) if isinstance(n.film, np.ndarray) else _nobody(max(16, round(far * 2)))
    film = _printed(film, s.shape, s.color, s.color2, 0.011 * side)
    t, go, ring = spring(clamp(n.at / 0.8)), both(staying(n)), both(clamp((n.at - 0.15) / 0.9))
    x, y = s.x * wide, s.y * high
    rows = rows_in(s.text)[:4]
    tall = between(0.035, 0.08, s.size) * side
    name = _put("\n".join(rows), CAPS, tall, x, y + far + 1.5 * tall, "center", 0.86 * wide, gap=1.36) if rows else None

    def paint(q):
        path = QPainterPath()
        path.addEllipse(QPointF(x, y), far * t, far * t)
        q.fillPath(path, QColor(s.color2))
        _inside(q, path, film)
        q.setBrush(Qt.BrushStyle.NoBrush)
        q.setPen(pen(s.color3, 0.05 * far + 0.004 * side, False))
        around = 1.1 * far
        q.drawArc(QRectF(x - around, y - around, 2 * around, 2 * around), 90 * 16, -round(360 * 16 * ring))
        q.setPen(Qt.PenStyle.NoPen)
        if name:
            for k, row in enumerate(name.rows):
                name_box = name.box_of(k, 0.0).adjusted(-0.35 * name.tall, -0.3 * name.tall, 0.35 * name.tall, 0.3 * name.tall)
                u = out(clamp((n.at - 0.55 - 0.15 * k) / 0.4))
                color = s.color3 if k == 0 else s.color
                _wipe(q, name_box, u, lambda k=k, b=name_box, c=color: (q.fillRect(b, QColor(c)), name.write(q, ink_on(c), k)))

    return lay(p, paint, None, s.strength, go)


@effect("doc_cut", "Printed cut-out", "story", "A thing cut out of a magazine, with a round spot of color behind it", long=4.0, text=("🏝️", "An emoji, until you add a file"), media_id=("", "Your cut-out picture"), shape=("two", "Printed as", PRINTS), color=(INK, "Dark color"), color2=("#F6EFDD", "Light color"), color3=("#E9B93C", "Spot"), size=(0.55, "Size"), amount=(0.7, "The spot"), angle=(-4.0, "Turned"), strength=(0.45, "Shadow"), **MIDDLE, words="documentary illustration object thing icon collage sticker magazine")
def doc_cut(p, s, n):
    (high, wide), side = p.shape[:2], unit(p)
    far = between(0.2, 0.95, s.size) * side
    sign, _ = _sign(s.text)
    film = _small(_with_all(n.film), far * 1.2) if isinstance(n.film, np.ndarray) else cv2.resize(drawing(sign or (rows_in(s.text) or ["?"])[0][:2], 512), (max(8, round(far)),) * 2, interpolation=cv2.INTER_AREA)
    film = _printed(film, s.shape, s.color, s.color2, 0.012 * side)
    t, go = spring(clamp((n.at - 0.12) / 0.8)), both(staying(n))
    x, y = s.x * wide, s.y * high
    by = far / max(film.shape[:2])
    a, b = film.shape[1] * by, film.shape[0] * by
    float_ = math.sin(n.at * 1.1) * 0.006 * side

    def paint(q):
        q.setPen(Qt.PenStyle.NoPen)
        if s.amount > 0:
            q.setBrush(QColor(s.color3))
            r = far * between(0.3, 0.68, s.amount) * spring(clamp(n.at / 0.7))
            q.drawEllipse(QPointF(x + 0.05 * far, y + 0.03 * far), r, r)
        q.translate(x, y + float_ + 0.35 * far * (1 - t))
        q.rotate(s.angle + 9 * (1 - t))
        q.scale(max(0.01, t) * (1 + 0.006 * n.at), max(0.01, t) * (1 + 0.006 * n.at))
        path = QPainterPath()
        path.addRect(QRectF(-a / 2, -b / 2, a, b))
        _inside(q, path, film)

    return lay(p, paint, None, s.strength, min(1.0, 4 * t) * go)


@effect("doc_ring", "Ring with a note", "story", "A thin ring is drawn around a place in the picture, and a line runs to a note", long=4.0, text=("Look here", "The note"), font=FONT, color=("#FFFFFF", "Ring and line"), color2=(RED, "Box"), color3=("#FFFFFF", "Text"), size=(0.4, "Size of the ring"), angle=(-40.0, "Where the note is"), amount=(0.4, "Length of the line"), strength=(0.5, "Shadow"), x=(0.45, "Left, right"), y=(0.45, "Up, down"), words="documentary highlight circle mark detail point pointer")
def doc_ring(p, s, n):
    (high, wide), side = p.shape[:2], unit(p)
    far, turn = between(0.03, 0.34, s.size) * side, math.radians(s.angle)
    x, y = s.x * wide, s.y * high
    ring, line, box_ = both(clamp(n.at / 0.6)), out(clamp((n.at - 0.45) / 0.35)), out(clamp((n.at - 0.7) / 0.4))
    long = between(0.03, 0.4, s.amount) * side
    a = QPointF(x + math.cos(turn) * far, y + math.sin(turn) * far)
    b = QPointF(x + math.cos(turn) * (far + long), y + math.sin(turn) * (far + long))
    tall, right = 0.052 * side, math.cos(turn) >= 0
    words = _put("\n".join(rows_in(s.text)[:4]) or " ", s.font, tall, 0, 0, wide=0.6 * wide)
    if words:
        box = QRectF(0, 0, words.wide + 0.9 * tall, len(words.rows) * words.step + 0.5 * tall)
        box.moveTo(b.x() if right else b.x() - box.width(), b.y() - box.height() / 2)
        box.moveTo(min(max(box.left(), 0.01 * wide), 0.99 * wide - box.width()), min(max(box.top(), 0.01 * high), 0.99 * high - box.height()))
        words.left, words.first = box.left() + 0.45 * tall, box.top() + 0.25 * tall + words.step / 2
    go = both(staying(n))

    def paint(q):
        q.setPen(pen(s.color, 0.007 * side))
        q.drawArc(QRectF(x - far, y - far, 2 * far, 2 * far), round(-s.angle * 16), round(360 * 16 * ring))
        if line > 0:
            q.drawLine(a, a + (b - a) * line)
        q.setPen(Qt.PenStyle.NoPen)
        if words:
            _wipe(q, box, box_, lambda: (q.fillRect(box, QColor(s.color2)), words.write(q, s.color3)), not right)

    return lay(p, paint, None, s.strength, go)


@effect("archive", "Archive film", "color", "Grey and grainy, with black sides, like news from the past", whole=True, long=4.0, mixes=True, strength=1.0, amount=(0.5, "Grain and scratches"), size=(1.0, "Black sides"), color=("#F2E9D8", "Color of the light"), speed=(0.4, "Trembling"), words="documentary old news film history black white 4:3 footage newsreel")
def archive(p, s, n):
    (high, wide), side = p.shape[:2], unit(p)
    step = int(n.at * 12)
    shake = dice(s.seed, step, 3).uniform(-1, 1, 3) * s.speed
    out_ = view(p, 1.03, 0.25 * shake[2], shake[0] * 0.004 * side, shake[1] * 0.004 * side)
    shade = cv2.GaussianBlur(grey(out_), (0, 0), max(0.4, side * 0.0011))
    shade = cv2.LUT(shade, np.clip(((np.arange(256) / 255 - 0.5) * 1.22 + 0.5) * 235 + 12 + 6 * shake[1], 0, 255).astype(np.uint8))
    if s.amount > 0:
        noise = cv2.GaussianBlur(specks(p, s.seed, step, 560), (0, 0), max(0.5, side / 1400))
        shade = cv2.addWeighted(shade, 1.0, noise, 0.34 * s.amount, -128 * 0.34 * s.amount)
    out_ = two_colors(shade, "#0A0908", s.color)
    if s.amount > 0.05:
        chance = dice(s.seed, step, 9)
        light = np.zeros_like(shade)
        for _ in range(int(chance.integers(0, 1 + round(4 * s.amount)))):
            x, y, r = chance.uniform(0, wide), chance.uniform(0, high), chance.uniform(0.0008, 0.003) * side
            cv2.circle(light, (int(x), int(y)), max(1, round(r)), 190, -1, cv2.LINE_AA)
        if chance.random() < 0.5 * s.amount:
            x = chance.uniform(0.1, 0.9) * wide
            cv2.line(light, (int(x), 0), (int(x + 0.004 * side), high), 70, max(1, side // 700), cv2.LINE_AA)
        out_ = screen(out_, three(light))
    if s.size > 0:
        most = 4 / 3 if wide >= high else 3 / 4
        cut = max(0.0, (wide - high * most) / 2 if wide / high > most else 0.0), max(0.0, (high - wide / most) / 2 if wide / high < most else 0.0)
        a, b = round(cut[0] * s.size), round(cut[1] * s.size)
        if a:
            out_[:, :a] = out_[:, wide - a :] = 0
        if b:
            out_[:b] = out_[high - b :] = 0
    return out_
