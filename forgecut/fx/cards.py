"""Motion graphics with words: name tags, messages, lists, quotes. What the user writes in lines gets its place by itself."""

import math

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPolygonF, QTransform

from .kinds import effect
from .letters import amount_in, rows_in
from .moves import back, both, clamp, coming, out, spring, staying
from .tools import between, pace, unit
from .writing import HEAVY, PLAIN, Pose, clear, drawn_until, ink_on, lay, pen, text_at, text_in, wrapped

FONT = (PLAIN, "Font")
SHADOW = (0.45, "Shadow")
LOW = {"x": (0.07, "Left, right"), "y": (0.8, "Up, down")}
MIDDLE = {"x": (0.5, "Left, right"), "y": (0.5, "Up, down")}


def _lines(text: str, name: str = "", most: int = 12) -> list[str]:
    return (rows_in(text) or [name])[:most]


def _inside(q: QPainter, path: QPainterPath, film: np.ndarray) -> None:
    """The user's picture, so large that it fills a shape."""
    straight = np.ascontiguousarray(film)
    high, wide = straight.shape[:2]
    image = QImage(straight.data, wide, high, straight.strides[0], QImage.Format.Format_ARGB32)
    box = path.boundingRect()
    by = max(box.width() / wide, box.height() / high)
    spot = QRectF(box.center().x() - wide * by / 2, box.center().y() - high * by / 2, wide * by, high * by)
    q.save()
    q.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
    q.setClipPath(path, Qt.ClipOperation.IntersectClip)
    q.drawImage(spot, image)
    q.restore()


def _face(q: QPainter, middle: QPointF, far: float, film, name: str, color: str) -> None:
    """A round picture. Without a file: the first letter of the name."""
    path = QPainterPath()
    path.addEllipse(middle, far, far)
    q.fillPath(path, QColor(color))
    if isinstance(film, np.ndarray):
        _inside(q, path, film)
    elif letter := text_at(next((c for c in name if c.isalnum()), "?").upper(), PLAIN, far * 1.05, middle.x(), middle.y(), "center"):
        letter.write(q, ink_on(color))


def _round(box: QRectF, far: float) -> QPainterPath:
    path = QPainterPath()
    path.addRoundedRect(box, far, far)
    return path


# Name tags


@effect("name_bar", "Name tag", "graphic", "A bar grows, and a box with a name slides out of it", long=4.0, text=("Alex Rivera\nPhotographer", "Name, then what they do"), font=FONT, color=("#FFFFFF", "Text"), color2=("#FF3B5C", "Bar"), color3=("#14161C", "Box"), size=(0.45, "Size"), amount=(0.85, "How solid the box is"), strength=SHADOW, **LOW, words="lower third name title person introduce job")
def name_bar(p, s, n):
    rows, side = _lines(s.text, "Name"), unit(p)
    tall, (high, wide) = between(0.035, 0.12, s.size) * side, p.shape[:2]
    name = text_at(rows[0], s.font, tall, 0, 0, wide=wide * 0.7)
    more = text_at("\n".join(rows[1:]), s.font, tall * 0.55, 0, 0, wide=wide * 0.7) if rows[1:] else None
    pad, bar = 0.45 * tall, 0.14 * tall
    down = tall * 1.05 + (more.step * len(more.rows) + 0.1 * tall if more else 0) + pad * 1.1
    long = max(name.wide, more.wide if more else 0) + pad * 2.2
    left, top = min(s.x * wide, wide - long - bar), s.y * high - down / 2
    name.left, name.first = left + bar + pad, top + pad * 0.55 + tall * 0.55
    if more:
        more.left, more.first = name.left, top + pad * 0.55 + tall * 1.2 + more.step * 0.5
    grow, slide = min(out(coming(n, 0, 0.4)), both(clamp(staying(n) * 2))), min(out(coming(n, 0.4, 0.6)), both(clamp(staying(n) * 2 - 1)))

    def paint(q):
        q.save()
        q.setClipRect(QRectF(left, top - 2, bar + long * slide, down + 4))
        q.fillRect(QRectF(left + bar, top, long, down), clear(s.color3, s.amount))
        q.translate(-(1 - slide) * long * 0.3, 0)
        name.write(q, s.color)
        if more:
            q.setOpacity(1)
            more.write(q, s.color2 if s.amount > 0.4 else s.color)
        q.restore()
        q.fillRect(QRectF(left, top + down * (1 - grow) / 2, bar, down * grow), QColor(s.color2))

    return lay(p, paint, QRectF(left, top, long + bar, down), s.strength)


@effect("name_slant", "Slanted name tag", "graphic", "Two slanted stripes run in with a name", long=4.0, text=("ALEX RIVERA\nTeam captain", "Name, then what they do"), font=("Impact", "Font"), color=("#FFFFFF", "Text"), color2=("#0B5FFF", "First stripe"), color3=("#FFD23F", "Second stripe"), size=(0.45, "Size"), strength=SHADOW, **LOW, words="lower third sport team name score")
def name_slant(p, s, n):
    rows, side = _lines(s.text, "Name"), unit(p)
    tall, (high, wide) = between(0.04, 0.13, s.size) * side, p.shape[:2]
    name = text_at(rows[0], s.font, tall, 0, 0, wide=wide * 0.7)
    more = text_at(" ".join(rows[1:]), PLAIN, tall * 0.46, 0, 0, wide=wide * 0.6) if rows[1:] else None
    box = QRectF(0, 0, name.wide + 1.5 * tall, 1.5 * tall)
    low = QRectF(0, 0, more.wide + 1.3 * tall, 0.8 * tall) if more else QRectF()
    left, top = min(s.x * wide, wide - max(box.width(), low.width()) - tall), s.y * high - (box.height() + low.height()) / 2
    a, b = (min(out(coming(n, k, 0.55, 0.25)), both(staying(n))) for k in (0, 1))
    lean = 0.26

    def stripe(q, x, y, long, down, color):
        q.setPen(Qt.PenStyle.NoPen)
        q.setBrush(QColor(color))
        q.drawPolygon(QPolygonF([QPointF(x + down * lean, y), QPointF(x + long + down * lean, y), QPointF(x + long, y + down), QPointF(x, y + down)]))

    def paint(q):
        start = left - (left + box.width() + tall) * (1 - a)
        stripe(q, start + 0.14 * tall, top + 0.12 * tall, box.width(), box.height(), s.color3)
        stripe(q, start, top, box.width(), box.height(), s.color2)
        name.left, name.first = start + 0.8 * tall, top + box.height() / 2
        name.write(q, s.color)
        if more:
            begin = left - (left + box.width() + tall) * (1 - b) + 0.35 * tall
            stripe(q, begin, top + box.height() + 0.04 * tall, low.width(), low.height(), s.color3)
            more.left, more.first = begin + 0.6 * tall, top + box.height() + 0.04 * tall + low.height() / 2
            more.write(q, ink_on(s.color3))

    return lay(p, paint, QRectF(0, top - 0.1 * tall, left + max(box.width(), low.width()) + 2 * tall, box.height() + low.height() + 0.4 * tall), s.strength)


@effect("name_line", "Fine name tag", "graphic", "A thin line, with a name that rises above it", long=4.0, text=("Alex Rivera\nWriter and traveler", "Name, then what they do"), font=("Georgia", "Font"), color=("#FFFFFF", "Text"), color2=("#E9C46A", "Line"), size=(0.45, "Size"), strength=(0.6, "Shadow"), **LOW, words="lower third elegant wedding calm documentary name")
def name_line(p, s, n):
    rows, side = _lines(s.text, "Name"), unit(p)
    tall, (high, wide) = between(0.035, 0.12, s.size) * side, p.shape[:2]
    line_y = s.y * high
    name = text_at(rows[0], s.font, tall, 0, line_y - 0.72 * tall, wide=wide * 0.8)
    more = text_at("\n".join(rows[1:]), PLAIN, tall * 0.44, 0, 0, wide=wide * 0.8) if rows[1:] else None
    long = max(name.wide, more.wide if more else 0) + 0.2 * tall
    left = min(s.x * wide, max(0.02 * wide, wide - long - 0.02 * wide))
    name.left = left
    grow, rise = min(out(coming(n, 0, 0.6)), both(clamp(staying(n) * 2))), min(out(coming(n, 0.6, 0.7)), both(clamp(staying(n) * 2 - 1)))
    if more:
        more.left, more.first = left, line_y + 0.5 * tall

    def paint(q):
        q.save()
        q.setClipRect(QRectF(0, line_y - 2 * tall, wide, 2 * tall))
        name.write(q, s.color, None, lambda _: Pose(y=1.5 * (1 - rise)))
        q.restore()
        if more:
            q.save()
            q.setClipRect(QRectF(0, line_y, wide, 4 * tall))
            more.write(q, s.color, None, lambda _: Pose(y=-(1.6 + len(more.rows)) * (1 - rise)))
            q.restore()
        q.fillRect(QRectF(left, line_y - 0.025 * tall, long * grow, max(1.0, 0.05 * tall)), QColor(s.color2))

    return lay(p, paint, QRectF(left - 0.2 * tall, line_y - 1.6 * tall, long + 0.4 * tall, 1.8 * tall + (more.step * len(more.rows) + 0.6 * tall if more else 0)), s.strength)


@effect("name_round", "Name with picture", "graphic", "A round picture rolls in and pulls a name out", long=4.0, text=("Alex Rivera\n@alex.makes", "Name, then your address"), media_id=("", "Your picture"), font=FONT, color=("#14161C", "Text"), color2=("#FF6A3D", "Ring"), color3=("#FFFFFF", "Box"), size=(0.45, "Size"), strength=SHADOW, x=(0.07, "Left, right"), y=(0.8, "Up, down"), words="lower third social media handle profile avatar account instagram")
def name_round(p, s, n):
    rows, side = _lines(s.text, "Name"), unit(p)
    tall, (high, wide) = between(0.035, 0.11, s.size) * side, p.shape[:2]
    name = text_at(rows[0], s.font, tall, 0, 0, wide=wide * 0.6)
    more = text_at(" ".join(rows[1:]), s.font, tall * 0.6, 0, 0, wide=wide * 0.6) if rows[1:] else None
    far, long = 1.25 * tall, max(name.wide, more.wide if more else 0) + 2.4 * tall
    left, middle = min(s.x * wide, wide - long - far), s.y * high
    pop, slide = min(spring(coming(n, 0, 0.7)), both(clamp(staying(n) * 2))), min(out(coming(n, 0.7, 0.6)), both(clamp(staying(n) * 2 - 1)))
    name.left, name.first = left + 2 * far + 0.45 * tall, middle - (0.42 * tall if more else 0)
    if more:
        more.left, more.first = name.left, middle + 0.62 * tall

    def paint(q):
        if slide > 0.01:
            box = QRectF(left + far, middle - far * 0.92, (long + 0.1 * tall) * slide, far * 1.84)
            path = _round(box, min(far * 0.92, box.width() / 2))
            q.fillPath(path, QColor(s.color3))
            q.save()
            q.setClipPath(path)
            q.translate(-(1 - slide) * long * 0.5, 0)
            name.write(q, s.color)
            if more:
                more.write(q, s.color2)
            q.restore()
        if pop > 0.01:
            spot = QPointF(left + far, middle)
            q.setPen(Qt.PenStyle.NoPen)
            q.setBrush(QColor(s.color2))
            q.drawEllipse(spot, far * 1.08 * pop, far * 1.08 * pop)
            _face(q, spot, far * 0.94 * pop, n.film, rows[0], "#2B2E3A")

    return lay(p, paint, QRectF(left - 0.3 * tall, middle - far * 1.4, long + far + 0.6 * tall, far * 2.8), s.strength)


# Social media


@effect("follow", "Follow button", "graphic", "A pointer comes, clicks the button, and it changes", long=3.5, text=("Follow\nFollowing", "Before and after the click"), font=FONT, color=("#FF3B5C", "Button"), color2=("#3A3F4E", "After the click"), size=(0.45, "Size"), strength=SHADOW, x=(0.5, "Left, right"), y=(0.78, "Up, down"), words="subscribe button click social bell channel join")
def follow(p, s, n):
    rows, side = _lines(s.text, "Follow"), unit(p)
    tall, (high, wide) = between(0.04, 0.14, s.size) * side, p.shape[:2]
    click = min(1.35, n.length * 0.45)
    after = n.at > click
    words = rows[min(int(after), len(rows) - 1)]
    x, y = s.x * wide, s.y * high
    text = text_at(words, s.font, tall, x + (0.36 * tall if after and len(rows) > 1 else 0), y, "center", wide * 0.7)
    long = max((text_at(r, s.font, tall, 0, 0, wide=wide * 0.7).wide for r in rows[:2])) + 2.1 * tall
    press = max(0.0, 1 - abs(n.at - click) / 0.12)
    size = min(spring(coming(n, 0, 0.7)), both(staying(n))) * (1 - 0.1 * press)
    ground = s.color2 if after else s.color
    wave = clamp((n.at - click) / 0.5)
    come = out(clamp((n.at - 0.45) / max(0.2, click - 0.6)))
    leave = both(clamp((n.at - click - 0.35) / 0.5))

    def paint(q):
        q.save()
        q.translate(x, y)
        q.scale(max(1e-3, size), max(1e-3, size))
        q.translate(-x, -y)
        box = QRectF(x - long / 2, y - 0.95 * tall, long, 1.9 * tall)
        if 0 < wave < 1:
            far = 0.7 * tall * out(wave)
            q.strokePath(_round(box.adjusted(-far, -far, far, far), 0.5 * tall + far), pen(clear(s.color, 1 - wave), 0.1 * tall))
        q.fillPath(_round(box, 0.5 * tall), QColor(ground))
        text.write(q, ink_on(ground))
        if after and len(rows) > 1:
            left = text.left - 0.72 * tall
            check = QPainterPath(QPointF(left, y))
            check.lineTo(left + 0.18 * tall, y + 0.2 * tall)
            check.lineTo(left + 0.52 * tall, y - 0.22 * tall)
            q.strokePath(drawn_until(check, clamp((n.at - click) / 0.3)), pen(ink_on(ground), 0.13 * tall))
        q.restore()
        if n.at > 0.4 and leave < 1:
            spot = QPointF(x + long * 0.22, y + 0.25 * tall) + QPointF(1.0, 1.3) * (1 - come) * 3.2 * tall + QPointF(0.6, 1.0) * leave * 3 * tall
            q.save()
            q.setOpacity(clamp(come * 3) * (1 - leave))
            big = tall * (1.15 - 0.2 * press)
            arrow = QPolygonF([spot + QPointF(*v) * big for v in ((0, 0), (0, 0.86), (0.2, 0.68), (0.33, 0.98), (0.47, 0.92), (0.34, 0.62), (0.6, 0.6))])
            q.setPen(pen("#14161C", 0.06 * big))
            q.setBrush(QColor("#FFFFFF"))
            q.drawPolygon(arrow)
            q.restore()

    return lay(p, paint, QRectF(x - long / 2 - tall, y - 2 * tall, long + 3.5 * tall, 6.5 * tall), s.strength)


@effect("chat", "Chat messages", "graphic", "Messages appear one after the other, with dots while somebody writes", long=5.0, text=("Are you coming tonight?\n> Yes! What time?\nAt 8, bring music 🎵\n> 👍", "One in every line, yours with >"), font=FONT, color=("#E9EAEE", "Their bubbles"), color2=("#2F7BFF", "Your bubbles"), size=(0.45, "Size"), amount=(0.55, "How wide"), strength=(0.3, "Shadow"), **MIDDLE, words="message text sms bubble talk conversation phone")
def chat(p, s, n):
    rows, side = _lines(s.text, "", 24), unit(p)
    if not rows[0]:
        return p
    (high, wide), tall = p.shape[:2], between(0.028, 0.09, s.size) * side
    broad = between(0.35, 0.95, s.amount) * min(wide, 1.35 * side)
    left, each = s.x * wide - broad / 2, min(1.3, max(0.35, (n.length - 1.0) / len(rows)))
    made, y = [], 0.0
    for k, row in enumerate(rows):
        mine = row.startswith(">")
        words = wrapped(row.lstrip("> "), s.font, tall, broad * 0.74) or " "
        text = text_at(words, s.font, tall, 0, 0, gap=1.25)
        down = (text.step * len(text.rows) if text else tall) + 0.75 * tall
        long = max(1.9 * tall, (text.wide if text else tall) + 1.3 * tall)
        made.append((text, mine, y, long, down))
        y += down + 0.32 * tall
    # the last ones that are there are in the middle: older ones go up
    room = min(y, 0.86 * high)
    seen = clamp((n.at + 0.02) / each / len(rows)) * len(rows)
    whole = int(seen)
    bottom = lambda k: made[k][2] + made[k][4] if k >= 0 else 0.0  # noqa: E731
    now = bottom(min(whole, len(rows) - 1))
    before = bottom(whole - 1)
    up = max(0.0, before + (now - before) * both(clamp((seen - whole) * 3)) - room)
    top, gone = s.y * high - room / 2, both(1 - staying(n))

    def paint(q):
        q.setClipRect(QRectF(0, top - 0.3 * tall, wide, room + 0.6 * tall))
        for k, (text, mine, spot, long, down) in enumerate(made[: whole + 1]):
            t = clamp((n.at + 1 / 60 - k * each) / 0.35)
            if t <= 0 or spot + down - up < -tall:
                continue
            writes = not mine and n.at - k * each < min(0.55, each * 0.55)
            wide_now = 2.6 * tall if writes else long
            x, size, ground = (left + broad - wide_now if mine else left), back(t), s.color2 if mine else s.color
            box = QRectF(x, top + spot - up, wide_now, 1.75 * tall if writes else down)
            q.save()
            q.setOpacity(clamp(t * 3) * (1 - gone))
            corner = QPointF(box.right() if mine else box.left(), box.bottom())
            q.translate(corner)
            q.scale(max(1e-3, size), max(1e-3, size))
            q.translate(-corner)
            path = _round(box, min(0.8 * tall, box.height() / 2))
            sharp = _round(QRectF(corner.x() - (0.8 * tall if mine else 0), corner.y() - 0.8 * tall, 0.8 * tall, 0.8 * tall), 0.16 * tall)
            q.fillPath(path.united(sharp), QColor(ground))
            if writes:
                q.setPen(Qt.PenStyle.NoPen)
                for d in range(3):
                    q.setBrush(clear(ink_on(ground), 0.35 + 0.45 * max(0.0, math.sin(n.at * 9 - d * 0.9))))
                    q.drawEllipse(QPointF(box.left() + (0.8 + 0.5 * d) * tall, box.center().y()), 0.16 * tall, 0.16 * tall)
            elif text:
                text.left, text.first = box.left() + 0.65 * tall, box.top() + 0.375 * tall + text.step / 2
                base = q.opacity()
                text.write(q, ink_on(ground), None, lambda _: Pose(there=base))
            q.restore()

    return lay(p, paint, QRectF(left - tall, top - tall, broad + 2 * tall, room + 2 * tall), s.strength)


@effect("notice", "Phone message", "graphic", "A message drops from above, like on a phone", long=3.5, text=("New message\nYou won't believe what just happened!", "Title, then the message"), media_id=("", "Your picture"), font=FONT, color=("#FFFFFF", "Card"), color2=("#34C759", "Picture without a file"), size=(0.45, "Size"), amount=(0.92, "How solid"), strength=SHADOW, x=(0.5, "Left, right"), y=(0.14, "Up, down"), words="notification alert push banner phone message")
def notice(p, s, n):
    rows, side = _lines(s.text, "New message"), unit(p)
    (high, wide), tall = p.shape[:2], between(0.026, 0.075, s.size) * side
    long = min(0.92 * wide, 15 * tall)
    title = text_at(rows[0], s.font, tall, 0, 0, wide=long - 5.2 * tall)
    words = wrapped(" ".join(rows[1:]), s.font, tall * 0.86, long - 4.6 * tall) if rows[1:] else ""
    more = text_at(words, s.font, tall * 0.86, 0, 0, gap=1.28) if words else None
    down = max(3.4 * tall, 1.9 * tall + (more.step * len(more.rows) if more else 0) + 0.5 * tall)
    t, gone = back(coming(n, 0, 0.6), 1.2), both(1 - staying(n))
    left, top = s.x * wide - long / 2, s.y * high - down / 2
    top -= (top + down + 0.08 * side) * (1 - t + gone)
    ink = ink_on(s.color)

    def paint(q):
        box = QRectF(left, top, long, down)
        q.fillPath(_round(box, 0.95 * tall), clear(s.color, s.amount))
        icon = QRectF(left + 0.7 * tall, top + 0.7 * tall, 2 * tall, 2 * tall)
        path = _round(icon, 0.5 * tall)
        q.fillPath(path, QColor(s.color2))
        if isinstance(n.film, np.ndarray):
            _inside(q, path, n.film)
        else:
            _bubble(q, icon.adjusted(0.42 * tall, 0.45 * tall, -0.42 * tall, -0.5 * tall), ink_on(s.color2))
        title.left, title.first = left + 3.3 * tall, top + 1.18 * tall
        title.write(q, ink)
        if more:
            more.left, more.first = title.left, top + 1.85 * tall + more.step / 2
            more.write(q, clear(ink, 0.72))
        if now := text_at("now", s.font, tall * 0.72, left + long - 0.8 * tall, top + 1.18 * tall, "right"):
            now.write(q, clear(ink, 0.5))

    return lay(p, paint, QRectF(left, top, long, down), s.strength)


def _bubble(q: QPainter, box: QRectF, color: str) -> None:
    path = _round(QRectF(box.left(), box.top(), box.width(), box.height() * 0.8), box.height() * 0.3)
    tail = QPainterPath()
    tail.addPolygon(QPolygonF([QPointF(box.left() + box.width() * 0.2, box.top() + box.height() * 0.6), QPointF(box.left() + box.width() * 0.5, box.top() + box.height() * 0.75), QPointF(box.left() + box.width() * 0.16, box.bottom())]))
    q.fillPath(path.united(tail), QColor(color))


@effect("comment", "Comment card", "graphic", "A card with a comment, a face and a heart that gets red", long=4.0, text=("Alex Rivera\nThis is the best video I have seen this year!\n12,480", "Name, comment, number of likes"), media_id=("", "Their picture"), font=FONT, color=("#FFFFFF", "Card"), color2=("#FF3B5C", "Heart"), size=(0.45, "Size"), strength=SHADOW, x=(0.5, "Left, right"), y=(0.72, "Up, down"), words="reply social question tiktok instagram youtube likes")
def comment(p, s, n):
    rows, side = _lines(s.text, "Name"), unit(p)
    (high, wide), tall = p.shape[:2], between(0.026, 0.075, s.size) * side
    likes = amount_in(rows[-1]) if len(rows) > 2 else None
    likes = likes if likes and not likes.name else None
    long = min(0.9 * wide, 16 * tall)
    title = text_at(rows[0], s.font, tall * 0.8, 0, 0, wide=long - 5 * tall)
    words = wrapped("\n".join(rows[1 : len(rows) - bool(likes)]), s.font, tall, long - 4.6 * tall)
    more = text_at(words, s.font, tall, 0, 0, gap=1.28) if words else None
    down = 1.9 * tall + (more.step * len(more.rows) if more else 0) + (1.7 * tall if likes else 0.6 * tall)
    size = min(spring(coming(n, 0, 0.8)), both(staying(n)))
    x, y = s.x * wide, s.y * high
    left, top, ink = x - long / 2, y - down / 2, ink_on(s.color)
    loved = clamp((n.at - min(1.3, n.length * 0.35)) / 0.35)

    def paint(q):
        q.translate(x, y)
        q.scale(max(1e-3, size), max(1e-3, size))
        q.rotate(-3 * (1 - out(coming(n, 0, 0.8))))
        q.translate(-x, -y)
        q.fillPath(_round(QRectF(left, top, long, down), 0.8 * tall), QColor(s.color))
        _face(q, QPointF(left + 1.9 * tall, top + 1.75 * tall), 1.05 * tall, n.film, rows[0], "#6C7BFF")
        title.left, title.first = left + 3.5 * tall, top + 1.15 * tall
        title.write(q, clear(ink, 0.6))
        if more:
            more.left, more.first = title.left, top + 1.75 * tall + more.step / 2
            more.write(q, ink)
        if likes:
            spot = QPointF(left + 4 * tall, top + down - 1.05 * tall)
            _heart(q, spot, 0.5 * tall * (1 + 0.5 * math.sin(loved * math.pi)), s.color2 if loved > 0 else "", clear(ink, 0.6), 0.1 * tall)
            count = likes.at(out(clamp((n.at - 0.4) / 1.4)))
            if number := text_at(count, s.font, tall * 0.8, spot.x() + 0.9 * tall, spot.y()):
                number.write(q, clear(ink, 0.7))

    return lay(p, paint, QRectF(left - tall, top - tall, long + 2 * tall, down + 2 * tall), s.strength, clamp(size * 3))


def heart_path(middle: QPointF, far: float) -> QPainterPath:
    path = QPainterPath(QPointF(0, 0.95))
    path.cubicTo(-1.7, -0.15, -0.85, -1.35, 0, -0.45)
    path.cubicTo(0.85, -1.35, 1.7, -0.15, 0, 0.95)
    return QTransform().translate(middle.x(), middle.y()).scale(far, far).map(path)


def _heart(q: QPainter, middle: QPointF, far: float, color: str, line, thick: float) -> None:
    path = heart_path(middle, far)
    q.fillPath(path, QColor(color)) if color else q.strokePath(path, pen(line, thick))


@effect("search", "Search bar", "graphic", "Somebody types a question into a search field", long=3.5, text=("how to edit like a pro", "What is typed"), font=FONT, color=("#FFFFFF", "Field"), color2=("#2F7BFF", "Magnifying glass"), size=(0.45, "Size"), speed=(0.45, "Typing speed"), strength=SHADOW, **MIDDLE, words="google browser find question type internet")
def search(p, s, n):
    words, side = " ".join(_lines(s.text)), unit(p)
    (high, wide), tall = p.shape[:2], between(0.03, 0.1, s.size) * side
    whole = text_at(words, s.font, tall, 0, 0, wide=0.78 * wide - 3 * tall)
    long = min(0.92 * wide, max(8 * tall, (whole.wide if whole else 0) + 4.2 * tall))
    grow, gone = out(coming(n, 0, 0.6)), both(1 - staying(n))
    x, y = s.x * wide, s.y * high
    left, down = x - long / 2, 2.1 * tall
    shown = min(len(whole.signs), max(0, int((n.at - 0.45) * pace(5, 45, s.speed)) + 1)) if whole and n.at > 0.45 else 0
    ink = ink_on(s.color)

    def paint(q):
        now = down + (long - down) * grow
        box = QRectF(x - now / 2, y - down / 2, now, down)
        path = _round(box, down / 2)
        q.fillPath(path, QColor(s.color))
        q.setClipPath(path)
        spot = QPointF(x + (now / 2 - 1.15 * tall) * grow, y)
        q.setPen(pen(s.color2, 0.15 * tall))
        q.drawEllipse(spot + QPointF(-0.08, -0.08) * tall, 0.36 * tall, 0.36 * tall)
        q.drawLine(spot + QPointF(0.2, 0.2) * tall, spot + QPointF(0.48, 0.48) * tall)
        if whole and grow > 0.6:
            whole.left, whole.first = left + 1.0 * tall, y
            whole.write(q, ink, None, lambda sign: Pose(there=float(sign.number < shown)))
            last = whole.signs[max(0, shown - 1)]
            if shown < len(whole.signs) or n.at % 0.9 < 0.5:
                end = whole.left + ((last.x + last.wide) * whole.tall if shown else 0) + 0.08 * tall
                q.fillRect(QRectF(end, y - 0.52 * tall, 0.07 * tall, 1.04 * tall), QColor(s.color2))

    return lay(p, paint, QRectF(left, y - down / 2, long, down), s.strength, clamp(grow * 4) * (1 - gone))


# Lists and cards

MARKS = {"check": "Check marks", "number": "Numbers", "dot": "Dots", "arrow": "Arrows", "cross": "Crosses"}


@effect("list_points", "List", "graphic", "Points of a list come one after the other", long=5.0, text=("What you need\nA good idea\nA phone with a camera\nTen minutes of time", "Title, then the points"), font=FONT, shape=("check", "Marks", MARKS), color=("#FFFFFF", "Text"), color2=("#34C759", "Color of the marks"), color3=("#14161C", "Card"), size=(0.45, "Size"), amount=(0.75, "Dark behind it"), strength=(0.35, "Shadow"), **MIDDLE, words="bullet points checklist todo steps tips agenda")
def list_points(p, s, n):
    rows, side = _lines(s.text, "List", 14), unit(p)
    (high, wide), tall = p.shape[:2], between(0.03, 0.1, s.size) * side
    points = rows[1:]
    longest = max((text_at(r, s.font, tall, 0, 0).wide for r in points), default=0) + 1.7 * tall
    head = text_at(rows[0], s.font, tall * 1.25, 0, 0)
    by = min(1.0, 0.82 * wide / max(longest, head.wide), 0.86 * high / (tall * (3.4 + 1.65 * len(points))))
    tall *= by
    head = text_at(rows[0], s.font, tall * 1.25, 0, 0)
    long, down = max(longest * by, head.wide) + 2.2 * tall, tall * (3.2 + 1.65 * len(points))
    left, top = s.x * wide - long / 2, s.y * high - down / 2
    grow, gone = out(coming(n, 0, 0.5)), both(1 - staying(n))
    each = min(1.0, max(0.12, (n.length * 0.62) / max(1, len(points))))

    def paint(q):
        q.fillPath(_round(QRectF(left, top, long, down * (0.3 + 0.7 * grow)), 0.6 * tall), clear(s.color3, s.amount * grow))
        head.left, head.first = left + 1.1 * tall, top + 1.35 * tall
        head.write(q, s.color, None, lambda _: Pose(x=-0.6 * (1 - grow), there=grow))
        for k, row in enumerate(points):
            t = clamp((n.at - 0.35 - k * each) / 0.4)
            if t <= 0:
                break
            y = top + tall * (3.1 + 1.65 * k)
            text = text_at(row, s.font, tall, left + 2.8 * tall, y)
            text.write(q, s.color, None, lambda _, t=t: Pose(x=0.8 * (1 - out(t)), there=out(t)))
            _mark(q, s.shape, QPointF(left + 1.65 * tall, y), 0.46 * tall, s.color2, t, k + 1)

    return lay(p, paint, QRectF(left, top, long, down), s.strength, 1 - gone)


def _mark(q: QPainter, kind: str, at: QPointF, far: float, color: str, t: float, number: int) -> None:
    size = max(1e-3, spring(t))
    q.save()
    q.translate(at)
    if kind == "number":
        q.scale(size, size)
        q.setPen(Qt.PenStyle.NoPen)
        q.setBrush(QColor(color))
        q.drawEllipse(QPointF(0, 0), far * 1.15, far * 1.15)
        text_at(str(number), PLAIN, far * 1.35, 0, 0, "center").write(q, ink_on(color))
    elif kind == "dot":
        q.scale(size, size)
        q.setPen(Qt.PenStyle.NoPen)
        q.setBrush(QColor(color))
        q.drawEllipse(QPointF(0, 0), far * 0.45, far * 0.45)
    else:
        path = QPainterPath()
        lines = {"arrow": [((-0.8, 0), (0.8, 0)), ((0.2, -0.6), (0.8, 0), (0.2, 0.6))], "cross": [((-0.6, -0.6), (0.6, 0.6)), ((0.6, -0.6), (-0.6, 0.6))]}.get(kind, [((-0.8, 0.05), (-0.2, 0.65), (0.9, -0.6))])
        for line in lines:
            path = QPainterPath(QPointF(*line[0]) * far)
            for point in line[1:]:
                path.lineTo(QPointF(*point) * far)
            q.strokePath(drawn_until(path, both(t)), pen(color, far * 0.34))
    q.restore()


@effect("quote", "Quote", "graphic", "A quote with large quotation marks, and who said it", long=5.0, text=("Make something\nyou would love\nto watch yourself.\nYour name", "The quote, last line: who said it"), font=("Georgia", "Font"), color=("#FFFFFF", "Text"), color2=("#FFD23F", "Marks and name"), color3=("#101218", "Behind it"), size=(0.45, "Size"), amount=(0.55, "Dark behind it"), strength=(0.35, "Shadow"), **MIDDLE, words="saying words wise motivation speech")
def quote(p, s, n):
    rows, side = _lines(s.text, "", 14), unit(p)
    if not rows[0]:
        return p
    who, said = (rows[-1], rows[:-1]) if len(rows) > 1 else ("", rows)
    text = text_in(p, "\n".join(said), s.font, between(0.045, 0.16, s.size), s.x, s.y, most_wide=0.78 if p.shape[1] > p.shape[0] else 0.68, most_high=0.6, gap=1.32)  # the marks need room beside it
    tall, gone = text.tall, both(1 - staying(n))
    many = max(1, text.words)
    name = text_at("— " + who, PLAIN, tall * 0.62, text.left + text.wide / 2, text.base(len(text.rows) - 1) + 1.25 * tall, "center") if who else None

    def move(sign):
        t = out(coming(n, sign.word / many, 0.6, min(1.8, n.length * 0.35)))
        return Pose(y=0.35 * (1 - t), there=t)

    def paint(q):
        q.fillRect(QRectF(0, 0, p.shape[1], p.shape[0]), clear(s.color3, 0.9 * s.amount * out(coming(n, 0, 0.5))))
        mark = spring(coming(n, 0, 0.8))
        for sign, spot, way in (("“", QPointF(text.left - 0.1 * tall, text.box.top() + 0.1 * tall), "right"), ("”", QPointF(text.left + text.wide + 0.1 * tall, text.base(len(text.rows) - 1) + 0.75 * tall), "left")):
            if big := text_at(sign, "Georgia", 2.6 * tall * max(0.02, mark), spot.x(), spot.y() + 0.5 * tall, way):
                big.write(q, clear(s.color2, 0.9))
        text.write(q, s.color, None, move)
        if name:
            t = out(coming(n, 1, 0.6, min(2.0, n.length * 0.4)))
            name.write(q, s.color2, None, lambda _: Pose(x=-0.8 * (1 - t), there=t))

    return lay(p, paint, None, s.strength, 1 - gone)


@effect("chapter", "Chapter card", "graphic", "Color panels cover the picture, with a number and a title, and open again", long=3.0, text=("1\nThe idea", "Number, then the title"), font=(HEAVY, "Font"), color=("#FFFFFF", "Text"), color2=("#2F3BFF", "First panel"), color3=("#14161C", "Second panel"), size=(0.5, "Size"), amount=(0.35, "Slanted"), strength=(1.0, "How solid"), words="part section intro number divider episode")
def chapter(p, s, n):
    rows, side = _lines(s.text, "1"), unit(p)
    high, wide = p.shape[:2]
    big = text_in(p, rows[0], s.font, between(0.2, 0.75, s.size), 0.5, 0.42 if rows[1:] else 0.5)
    more = text_in(p, "\n".join(rows[1:]), s.font, between(0.06, 0.18, s.size), 0.5, 0.74) if rows[1:] else None
    lean = s.amount * 0.5 * high
    long = wide + 2 * lean

    def panel(q, come, go, color):
        left, right = -lean + long * go, -lean + long * come
        if right <= left:
            return
        q.setPen(Qt.PenStyle.NoPen)
        q.setBrush(QColor(color))
        q.drawPolygon(QPolygonF([QPointF(left + lean, 0), QPointF(right + lean, 0), QPointF(right - lean, high), QPointF(left - lean, high)]))

    a, b = (both(coming(n, k, 0.45, 0.16)) for k in (0, 1))
    c, d = (both(clamp((1 - staying(n, 0.75)) * 1.35 - 0.35 * k)) for k in (1, 0))
    t, gone = coming(n, 1, 0.7, 0.4), clamp((1 - staying(n, 0.9)) * 3)

    def paint(q):
        panel(q, a, c, s.color2)
        panel(q, b, d, s.color3)
        if big:
            big.write(q, s.color2 if QColor(s.color2) != QColor(s.color3) else s.color, None, lambda _: Pose(y=0.4 * (1 - out(t)), size=0.7 + 0.3 * back(t), there=out(t) * (1 - gone)))
        if more:
            u = coming(n, 1, 0.7, 0.6)
            more.write(q, s.color, None, lambda sign: Pose(y=0.9 * (1 - out(u)), there=out(u) * (1 - gone)))

    return lay(p, paint, None, 0, s.strength)


@effect("steps", "Steps on a line", "graphic", "A line runs from step to step, and each of them lights up", long=5.0, text=("Plan\nFilm\nEdit\nShare", "One step in every line"), font=FONT, color=("#FFFFFF", "Text"), color2=("#2F7BFF", "Line"), color3=("#FFFFFF", "Steps to come"), size=(0.45, "Size"), amount=(0.5, "Dark behind it"), strength=(0.4, "Shadow"), x=(0.5, "Left, right"), y=(0.8, "Up, down"), words="timeline process roadmap progress history years")
def steps(p, s, n):
    rows, side = _lines(s.text, "Step", 9), unit(p)
    (high, wide), tall = p.shape[:2], between(0.028, 0.085, s.size) * side
    many = len(rows)
    texts = [text_at(r, s.font, tall, 0, 0) for r in rows]
    step = min(max(t.wide for t in texts) + 1.3 * tall, 0.92 * wide / many)
    tall_now = min(tall, min((step - 0.3 * tall) / max(1e-6, t.wide) * tall for t in texts))
    long = step * (many - 1)
    left, y = s.x * wide - long / 2, s.y * high
    grow, gone = out(coming(n, 0, 0.5)), both(1 - staying(n))
    share = clamp((n.at - 0.4) / max(0.4, n.length * 0.7 - 0.4)) * (many - 1) if many > 1 else 1.0
    now = int(share) + both(clamp((share % 1) * 1.8)) if share < many - 1 else share

    def paint(q):
        if s.amount:
            q.fillPath(_round(QRectF(left - step * 0.55, y - 1.4 * tall, long + step * 1.1, 3.6 * tall), 0.6 * tall), clear("#0E1016", 0.85 * s.amount * grow))
        q.setPen(pen(clear(s.color3, 0.35), 0.16 * tall))
        q.drawLine(QPointF(left, y), QPointF(left + long * grow, y))
        q.setPen(pen(s.color2, 0.2 * tall))
        if now > 0:
            q.drawLine(QPointF(left, y), QPointF(left + step * min(now, many - 1), y))
        for k, row in enumerate(rows):
            on = clamp((now - k) * 6 + (1 if k == 0 else 0.4))
            spot = QPointF(left + step * k, y)
            q.setPen(Qt.PenStyle.NoPen)
            q.setBrush(clear(s.color3, grow))
            q.drawEllipse(spot, 0.34 * tall * grow, 0.34 * tall * grow)
            if on > 0:
                q.setBrush(QColor(s.color2))
                far = 0.55 * tall * spring(on)
                q.drawEllipse(spot, far, far)
                _mark(q, "check", spot, 0.28 * tall, ink_on(s.color2), on, k)
            text = text_at(row, s.font, tall_now, spot.x(), y + 1.25 * tall, "center")
            text.write(q, s.color, None, lambda _, on=on: Pose(there=grow * (0.45 + 0.55 * on)))

    return lay(p, paint, QRectF(left - step * 0.6, y - 1.5 * tall, long + step * 1.2, 4 * tall), s.strength, 1 - gone)


@effect("versus", "Versus", "graphic", "Two sides crash together with VS between them", long=3.0, text=("TEAM A\nTEAM B", "Left side, then right side"), font=("Impact", "Font"), color=("#1E5BFF", "Left side"), color2=("#FF2F47", "Right side"), color3=("#FFFFFF", "Text"), size=(0.55, "Size"), amount=(0.8, "How solid the colors are"), strength=(0.5, "Shadow"), words="vs battle fight compare duel sport against")
def versus(p, s, n):
    rows = (_lines(s.text, "A") + ["B"])[:2]
    (high, wide), side = p.shape[:2], unit(p)
    upright = high > wide
    t, gone = coming(n, 0, 0.5), both(1 - staying(n))
    far = (1 - out(t)) * 1.1 + gone * 1.1
    hit = max(0.0, 1 - abs(n.at - 0.42) / 0.25)
    shake = QPointF(math.sin(n.at * 70), math.cos(n.at * 83)) * side * 0.012 * hit
    lean = 0.12 * (wide if upright else high)

    def paint(q):
        q.translate(shake)
        for k, (row, color) in enumerate(zip(rows, (s.color, s.color2))):
            way = -1 if k == 0 else 1
            q.save()
            q.translate(0 if upright else way * far * wide, way * far * high if upright else 0)
            m, e = (high / 2, wide) if upright else (wide / 2, high)
            edge = [(-e * 0.05, m + lean), (e * 1.05, m - lean)]
            out_ = -0.1 * 2 * m if k == 0 else 2.1 * m
            shape = [*edge, (e * 1.05, out_), (-e * 0.05, out_)]
            q.setPen(Qt.PenStyle.NoPen)
            q.setBrush(clear(color, s.amount))
            q.drawPolygon(QPolygonF([QPointF(a, b) if upright else QPointF(b, a) for a, b in shape]))
            x, y = (0.5, 0.25 + 0.5 * k) if upright else (0.24 + 0.52 * k, 0.5)
            if text := text_in(p, row, s.font, between(0.08, 0.34, s.size), x, y, most_wide=0.8 if upright else 0.36):
                text.write(q, s.color3)
            q.restore()
        size = spring(clamp((n.at - 0.4) / 0.6)) * (1 - gone)
        if size > 0.01:
            q.translate(wide / 2, high / 2)
            q.scale(size, size)
            q.setPen(pen("#14161C", side * 0.012))
            q.setBrush(QColor(s.color3))
            far_ = between(0.07, 0.17, s.size) * side
            q.drawEllipse(QPointF(0, 0), far_, far_)
            text_at("VS", "Impact", far_ * 1.05, 0, 0, "center").write(q, "#14161C")

    return lay(p, paint, None, s.strength)
