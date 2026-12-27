"""The painted scenes of the genre cards: every person, place and thing in them is drawn here, so no footage of anyone is used.

A scene draws one moment and returns the place that a zoom goes to. `t` is in seconds, and the picture is always WIDE x HIGH.
A new genre can use these, or gets a new function here and a name in SCENES."""

import math
from collections.abc import Callable

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen, QPolygonF, QRadialGradient

from ..render.geometry import smooth

WIDE, HIGH = 320, 180


def _sky(p: QPainter, top: str, bottom: str) -> None:
    fill = QLinearGradient(0, 0, 0, HIGH)
    fill.setColorAt(0, QColor(top))
    fill.setColorAt(1, QColor(bottom))
    p.fillRect(QRectF(0, 0, WIDE, HIGH), fill)


def _light(p: QPainter, x: float, y: float, size: float, color: str, strength: int = 255) -> None:
    glow = QRadialGradient(QPointF(x, y), size)
    first, last = QColor(color), QColor(color)
    first.setAlpha(strength)
    last.setAlpha(0)
    glow.setColorAt(0, first)
    glow.setColorAt(1, last)
    p.fillRect(QRectF(x - size, y - size, size * 2, size * 2), glow)


def _shape(p: QPainter, color: str, *points: tuple[float, float]) -> None:
    p.setBrush(QColor(color))
    p.drawPolygon(QPolygonF([QPointF(x, y) for x, y in points]))


def _box(p: QPainter, color: str, x: float, y: float, w: float, h: float, r: float = 0) -> None:
    p.setBrush(QColor(color))
    p.drawRoundedRect(QRectF(x, y, w, h), r, r)


def _dot(p: QPainter, color: str, x: float, y: float, r: float, high: float | None = None) -> None:
    p.setBrush(QColor(color))
    p.drawEllipse(QPointF(x, y), r, high or r)


def _wave(p: QPainter, color: str, level: float, height: float, length: float, shift: float) -> None:
    path = QPainterPath(QPointF(0, HIGH))
    for x in range(0, WIDE + 8, 8):
        path.lineTo(x, level + height * math.sin((x + shift) / length) + height * 0.4 * math.sin((x + shift) / length * 2.3))
    path.lineTo(WIDE, HIGH)
    p.setBrush(QColor(color))
    p.drawPath(path)


def _person(p: QPainter, x: float, y: float, size: float, shirt: str, t: float, hair: str = "#2B1D18", skin: str = "#D79A72", wave: float = 0.0, dark: bool = False) -> None:
    """`y` is the chin, and `size` the height of the head."""
    s = size
    if dark:
        shirt = hair = skin = "#0A0C10"
    _box(p, shirt, x - s * 0.95, y + s * 0.18, s * 1.9, s * 2.6, s * 0.55)
    _box(p, skin, x - s * 0.18, y - s * 0.1, s * 0.36, s * 0.45, s * 0.1)
    if wave:
        pen = QPen(QColor(skin), s * 0.26)
        pen.setCapStyle(Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        up = math.sin(t * 7) * 0.25
        p.drawLine(QPointF(x + s * 0.8, y + s * 0.7), QPointF(x + s * (1.35 + up), y - s * wave))
        p.setPen(Qt.PenStyle.NoPen)
    _dot(p, hair, x, y - s * 0.62, s * 0.47, s * 0.55)
    _dot(p, skin, x, y - s * 0.5, s * 0.39, s * 0.5)
    _shape(p, hair, (x - s * 0.44, y - s * 0.62), (x - s * 0.3, y - s * 1.08), (x + s * 0.3, y - s * 1.1), (x + s * 0.46, y - s * 0.62), (x + s * 0.2, y - s * 0.84), (x - s * 0.2, y - s * 0.8))
    if not dark:
        for side in (-1, 1):
            _dot(p, "#221A18", x + side * s * 0.15, y - s * 0.52, s * 0.045)
        talk = 0.03 + 0.07 * abs(math.sin(t * 9))
        _dot(p, "#7A2F2A", x, y - s * 0.22, s * 0.11, s * talk)


def _street(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#7FB6E6", "#F6D9B4")
    _light(p, 250, 62, 90, "#FFE3AE", 200)
    for number, (x, w, h, color) in enumerate(((-10, 52, 96, "#7388A8"), (40, 38, 74, "#8E9BB5"), (76, 56, 112, "#5F7596"), (200, 50, 88, "#8A94AE"), (246, 44, 118, "#667B9B"), (288, 50, 80, "#7F8FAC"))):
        x = (x - t * 9 + 60) % 400 - 60
        _box(p, color, x, 138 - h, w, h + 10)
        for row in range(int(h // 18)):
            for column in range(int(w // 13)):
                if (row * 3 + column * 5 + number) % 4:
                    _box(p, "#F7E2A8", x + 5 + column * 12, 146 - h + row * 17, 6, 8)
    _box(p, "#4C525E", 0, 138, WIDE, 42)
    for n in range(6):
        _box(p, "#E9E4D4", (n * 70 - t * 90) % 420 - 60, 164, 34, 4)
    x = (t * 78 + 40) % 460 - 80
    _box(p, "#D8543F", x, 128, 62, 20, 7)
    _box(p, "#F0B7A8", x + 14, 117, 32, 15, 6)
    for wheel in (13, 48):
        _dot(p, "#1D1F25", x + wheel, 148, 7)
    _person(p, 118, 104, 32, "#2F8F83", t, wave=0.6)
    return 118, 88


def _cafe(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#8A5A3C", "#C98F5E")
    for x in (40, 130, 268):
        _box(p, "#3E2718", x - 0.8, 0, 1.6, 30)
        _light(p, x, 38, 46, "#FFD98F", 190)
        _dot(p, "#FFF0C9", x, 36, 6)
    _box(p, "#5B3823", 0, 60, WIDE, 4)
    for n in range(9):
        _box(p, ("#D9C3A5", "#A44A3B", "#4F7F78")[n % 3], 10 + n * 37, 44, 13, 16, 2)
    _person(p, 128, 104, 36, "#E3B23C", t, hair="#4A2A1A", skin="#E8B38C")
    _box(p, "#3B2316", 0, 146, WIDE, 34)
    _box(p, "#F4EDE2", 214, 124, 34, 26, 6)
    p.setPen(QPen(QColor("#F4EDE2"), 4))
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawEllipse(QPointF(251, 136), 7, 8)
    for n in range(3):
        steam = QPainterPath(QPointF(222 + n * 9, 120))
        for y in range(0, 34, 4):
            steam.lineTo(222 + n * 9 + 4 * math.sin(y / 7 + t * 3 + n), 120 - y)
        p.setPen(QPen(QColor(255, 255, 255, 70), 3))
        p.drawPath(steam)
    p.setPen(Qt.PenStyle.NoPen)
    return 128, 86


def _stage(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#160B33", "#4A1650")
    beat = 0.5 + 0.5 * math.cos(t * math.tau * 2)
    for n, color in enumerate(("#FF4FA0", "#38D6FF", "#FFD23F", "#7C5BFF")):
        turn = math.sin(t * 2.4 + n * 1.6) * 70
        soft = QColor(color)
        soft.setAlpha(70 + int(70 * beat))
        x = 44 + n * 78
        p.setBrush(soft)
        p.drawPolygon(QPolygonF([QPointF(x, 0), QPointF(x + turn - 30, HIGH), QPointF(x + turn + 30, HIGH)]))
        _dot(p, "#FFFFFF", x, 3, 5)
    _light(p, 160, 90, 90, "#FF8AD0", int(60 + 90 * beat))
    jump = abs(math.sin(t * math.tau)) * 14
    _person(p, 160, 92 - jump, 30, "#F2F2F7", t * 2, hair="#111018", skin="#B9775A", wave=1.1)
    for n in range(12):
        bounce = abs(math.sin(t * math.tau + n * 0.9)) * 9
        _dot(p, "#0B0714", 10 + n * 28, 168 - bounce, 11)
        if n % 2:
            _box(p, "#0B0714", 14 + n * 28, 138 - bounce, 5, 28, 2)
    return 160, 74


def _hills(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#5D8CC4", "#F9C98B")
    _light(p, 214, 78, 88, "#FFF1C4", 230)
    _dot(p, "#FFF6DC", 214, 78, 13)
    for n, x in enumerate((30, 130, 280)):
        for part in range(3):
            _dot(p, "#FCE9D2", (x + part * 15 + t * (3 + n)) % 380 - 30, 34 + n * 11 - part % 2 * 4, 14, 6)
    _shape(p, "#7D90B8", (-10, 130), (50, 66), (96, 104), (150, 52), (206, 112), (262, 74), (340, 130))
    _shape(p, "#C9D3E8", (150, 52), (136, 65), (148, 70), (156, 64), (166, 69))
    _wave(p, "#5C7F63", 122, 9, 44, t * 6)
    _wave(p, "#3E6249", 140, 8, 31, 90 + t * 12)
    _wave(p, "#24402F", 158, 6, 23, 30 + t * 22)
    x = 96 + t * 5
    _dot(p, "#12201A", x, 133, 3.4)
    _box(p, "#12201A", x - 3, 136, 6, 15, 2.5)
    return x, 130


def _sea(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#24446E", "#F0A16B")
    _light(p, 90, 92, 100, "#FFD9A0", 220)
    _dot(p, "#FFEFC8", 90, 90, 17)
    _box(p, "#2E5C78", 0, 98, WIDE, 82)
    for n in range(11):
        wide = 50 - n * 3
        _box(p, "#F7C68E", 90 - wide / 2 + 7 * math.sin(t * 2 + n), 101 + n * 6, wide, 1.8, 1)
    x, tilt = 206 + t * 4, math.sin(t * 1.6) * 3
    p.save()
    p.translate(x, 106)
    p.rotate(tilt)
    _shape(p, "#F6EFE3", (0, -52), (0, -6), (30, -6))
    _shape(p, "#D9CDBB", (-3, -44), (-3, -6), (-20, -6))
    _shape(p, "#5A2E22", (-26, -3), (36, -3), (26, 8), (-18, 8))
    p.restore()
    _wave(p, "#24506B", 126, 4, 26, t * 24)
    _wave(p, "#183C54", 150, 5, 21, 40 + t * 40)
    return x, 80


def _room(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#E9DCC6", "#D7C3A3")
    _box(p, "#A9D5E8", 22, 18, 66, 60, 3)
    _box(p, "#FFFFFF", 53, 18, 3, 60)
    _box(p, "#C46A4A", 226, 22, 58, 40, 2)
    _dot(p, "#F3D27A", 255, 42, 12)
    _box(p, "#9C7B57", 0, 138, WIDE, 42)
    _box(p, "#4E7C94", 176, 100, 122, 50, 12)
    _box(p, "#5B8DA8", 168, 118, 18, 34, 8)
    lean = math.sin(t * 2.2) * 4
    _person(p, 116 + lean, 98, 40, "#D9604C", t, hair="#5A3A22", skin="#F0C19B", wave=0.4)
    return 116, 78


def _forest(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#1F2E44", "#5E7188")
    _light(p, 212, 46, 74, "#DCE6F2", 190)
    _dot(p, "#EEF3F8", 212, 46, 13)
    for depth, (color, step, wide) in enumerate((("#46586C", 27, 7), ("#2A3A4A", 43, 11), ("#141D28", 74, 19))):
        for n in range(-1, 14):
            x = n * step - (t * (3 + depth * 5)) % step + (n * 37 % 11)
            _shape(p, color, (x, HIGH), (x + wide * 0.25, 0), (x + wide * 0.75, 0), (x + wide, HIGH))
            _shape(p, color, (x + wide * 0.5, 50 + n * 13 % 40), (x + wide * 1.9, 24 + n * 13 % 40), (x + wide * 0.6, 60 + n * 13 % 40))
    for n in range(4):
        soft = QColor("#AFC0D2")
        soft.setAlpha(34)
        p.setBrush(soft)
        p.drawEllipse(QPointF((n * 110 + t * 14) % 430 - 50, 146 + n % 2 * 12), 96, 15)
    _person(p, 164, 118, 15, "", t, dark=True)
    for side in (-1, 1):
        _dot(p, "#F3F7FF", 164 + side * 2.6, 110, 1.1)
    return 164, 112


def _hall(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#2B2620", "#191613")
    for n in range(5):  # the walls of a corridor
        a, b = n / 5, (n + 1) / 5
        shade = 74 - n * 11
        for x0, x1 in ((160 - 160 * (1 - a * 0.8), 160 - 160 * (1 - b * 0.8)), (160 + 160 * (1 - a * 0.8), 160 + 160 * (1 - b * 0.8))):
            _shape(p, QColor(shade, int(shade * 0.88), int(shade * 0.72)).name(), (x0, 90 - 90 * (1 - a * 0.8)), (x1, 90 - 90 * (1 - b * 0.8)), (x1, 90 + 90 * (1 - b * 0.8)), (x0, 90 + 90 * (1 - a * 0.8)))
    _box(p, "#3A2A1C", 146, 74, 28, 34, 1)
    flicker = 0.35 + 0.65 * (math.sin(t * 11) + math.sin(t * 27) > -0.4)
    _light(p, 160, 66, 70, "#FFD68A", int(190 * flicker))
    _box(p, "#FFF2D0", 152, 60, 16, 3, 1)
    _box(p, "#0B0906", 156, 78 - 2, 9, 32)
    _dot(p, "#E8C96A", 170, 92, 1.4)
    return 160, 88


def _desk(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#DCE6EE", "#C2D0DC")
    _box(p, "#B08A62", 0, 150, WIDE, 30)
    _box(p, "#23282F", 50, 16, 220, 126, 7)
    _box(p, "#FFFFFF", 56, 22, 208, 114, 2)
    _box(p, "#3E6FB8", 56, 22, 208, 13)
    _box(p, "#23282F", 144, 142, 32, 12)
    for n in range(5):
        _box(p, "#C9D3DE", 64, 44 + n * 16, 52 - n * 5 % 19, 6, 2)
    pressed = t % 3 > 1.6
    _box(p, "#EAF0F7", 130, 44, 124, 60, 3)
    _box(p, "#2E9E6B" if pressed else "#E9873C", 164, 108, 58, 18, 5)
    share = smooth(min(1.0, (t % 3) / 1.5))
    x, y = 136 + 58 * share, 60 + 58 * share
    if pressed:
        ring = QColor("#2E9E6B")
        ring.setAlpha(max(0, int(200 - (t % 3 - 1.6) * 260)))
        p.setPen(QPen(ring, 2.5))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(194, 118), 8 + (t % 3 - 1.6) * 34, 8 + (t % 3 - 1.6) * 34)
        p.setPen(Qt.PenStyle.NoPen)
    _shape(p, "#14181E", (x, y), (x, y + 17), (x + 4.5, y + 13), (x + 8, y + 20), (x + 11, y + 18.5), (x + 7.5, y + 12), (x + 13, y + 11.5))
    return 194, 112


def _speaker(p: QPainter, t: float) -> None:
    _person(p, 160, 132 + math.sin(t * 2.4) * 1.5, 50, "#27406B", t, wave=0.35)


def _studio(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#4B4038", "#2E2824")
    _box(p, "#7FA6C4", 22, 18, 64, 74, 2)
    _box(p, "#4B4038", 52, 18, 4, 74)
    _box(p, "#6B4A35", 236, 40, 70, 5)
    for n, color in enumerate(("#C96F4A", "#D9B36A", "#5F8C7C", "#A9B7C6")):
        _box(p, color, 242 + n * 13, 18 + n % 2 * 5, 10, 22 - n % 2 * 5, 1)
    _light(p, 274, 92, 66, "#FFC981", 210)
    _box(p, "#F3D8A6", 262, 80, 24, 24, 4)
    _speaker(p, t)
    return 160, 104


def _line(p: QPainter, color: str, width: float, *points: tuple[float, float]) -> None:
    pen = QPen(QColor(color), width)
    pen.setCapStyle(Qt.PenCapStyle.RoundCap)
    pen.setJoinStyle(Qt.PenJoinStyle.RoundJoin)
    p.setPen(pen)
    p.setBrush(Qt.BrushStyle.NoBrush)
    p.drawPolyline(QPolygonF([QPointF(x, y) for x, y in points]))
    p.setPen(Qt.PenStyle.NoPen)


def _clear(color: str, strength: int) -> QColor:
    """A color that lets the picture through."""
    soft = QColor(color)
    soft.setAlpha(max(0, min(255, strength)))
    return soft


def _summit(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#2A2F6B", "#FF9E5E")
    _light(p, 176, 112, 130, "#FFD28A", 240)
    for n in range(12):  # rays of the sun
        a = n / 12 * math.tau + t * 0.12
        p.setBrush(_clear("#FFE9B8", 38))
        p.drawPolygon(QPolygonF([QPointF(176, 112), QPointF(176 + 240 * math.cos(a), 112 + 240 * math.sin(a)), QPointF(176 + 240 * math.cos(a + 0.14), 112 + 240 * math.sin(a + 0.14))]))
    _dot(p, "#FFF3D0", 176, 112, 20)
    _shape(p, "#6A5A92", (-10, 180), (40, 104), (84, 142), (128, 112), (190, 180))
    _shape(p, "#6A5A92", (190, 180), (262, 108), (330, 170), (330, 180))
    _shape(p, "#2C2547", (40, 180), (108, 122), (142, 94), (178, 94), (214, 126), (290, 180))
    up = 3 * math.sin(t * 3)
    for side in (-1, 1):
        _line(p, "#120F22", 4, (160, 70), (160 + side * 15, 50 - up))
        _line(p, "#120F22", 5, (160, 80), (160 + side * 6, 95))
    _box(p, "#120F22", 154, 60, 12, 24, 5)
    _dot(p, "#120F22", 160, 53, 6)
    return 160, 74


def _campfire(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#0B1230", "#25305C")
    for n in range(34):
        _dot(p, "#FFFFFF", n * 97 % 320, n * 53 % 92, 0.6 + 0.6 * abs(math.sin(t * 2 + n)))
    for n in range(9):
        _shape(p, "#0A1020", (n * 42 - 22, 128), (n * 42, 58 + n * 29 % 24), (n * 42 + 22, 128))
    _box(p, "#1B2233", 0, 124, WIDE, 56)
    glow = 0.8 + 0.2 * math.sin(t * 13) * math.sin(t * 7)
    _light(p, 216, 140, 120, "#FF9A3C", int(170 * glow))
    _person(p, 104, 104, 34, "#8E3B46", t, hair="#3A2214", skin="#E0A070", wave=0.5)
    _line(p, "#4A2C1A", 8, (190, 160), (242, 150))
    _line(p, "#5E3820", 8, (190, 150), (242, 160))
    for size, color in ((1.0, "#E8482B"), (0.72, "#FF9A2E"), (0.42, "#FFE27A")):
        sway = 6 * math.sin(t * 9 + size * 4)
        flame = QPainterPath(QPointF(216 - 20 * size, 150))
        flame.quadTo(QPointF(216 - 24 * size, 124), QPointF(216 + sway, 150 - 62 * size * glow))
        flame.quadTo(QPointF(216 + 24 * size, 124), QPointF(216 + 20 * size, 150))
        p.setBrush(QColor(color))
        p.drawPath(flame)
    for n in range(8):
        high = (t * 34 + n * 17) % 90
        _dot(p, "#FFC46B", 216 + 16 * math.sin(n * 2.4 + t * 2), 118 - high, 1.6 * (1 - high / 90))
    return 104, 86


def _chase(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#1A1420", "#E8602C")
    boom = 0.5 + 0.5 * math.sin(t * 3.2)
    _light(p, 78, 74, 74 + 26 * boom, "#FFC247", 235)
    for n in range(7):
        a = n * 0.9 + t * 0.4
        _dot(p, ("#FFDE7A", "#F2742B", "#3B2024")[n % 3], 78 + 24 * math.cos(a), 74 + 17 * math.sin(a), 15 + 6 * boom - n)
    for n in range(8):
        x = (n * 52 - t * 60) % 416 - 60
        _box(p, "#16131D", x, 62 + n * 31 % 34, 44, 90)
    _box(p, "#25222B", 0, 122, WIDE, 58)
    for n in range(6):
        _box(p, "#C9B27A", (n * 74 - t * 340) % 444 - 60, 156, 42, 4)
    for n in range(9):
        p.setBrush(_clear("#FFFFFF", 70))
        p.drawRect(QRectF((n * 61 - t * 520) % 460 - 90, 66 + n * 11, 60, 1.4))
    shake = 1.5 * math.sin(t * 31)
    for x, color, glass in ((214 + 8 * math.sin(t * 1.7), "#C22A2F", "#2A1418"), (66 + 14 * math.sin(t * 1.1), "#1D2733", "#7FA6C8")):
        y = 128 + shake
        _shape(p, color, (x - 44, y + 12), (x - 42, y - 2), (x - 22, y - 5), (x - 10, y - 18), (x + 16, y - 18), (x + 28, y - 4), (x + 46, y + 1), (x + 47, y + 12))
        _shape(p, glass, (x - 17, y - 4), (x - 8, y - 15), (x + 14, y - 15), (x + 22, y - 4))
        for wheel in (-26, 28):
            _dot(p, "#0B0A0E", x + wheel, y + 12, 9)
            _dot(p, "#8C8A92", x + wheel + 2 * math.cos(t * 40), y + 12 + 2 * math.sin(t * 40), 3)
        _light(p, x + 50, y + 2, 26, "#FFF0B8", 170)
    return 214, 122


def _couple(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#7A4E8C", "#FFB7A0")
    _light(p, 160, 104, 120, "#FFE2B0", 220)
    _dot(p, "#FFEBC4", 160, 104, 26)
    for row in range(2):
        path = [(x, 18 + row * 20 + 14 * math.sin(math.pi * (x % 160) / 160)) for x in range(0, WIDE + 1, 10)]
        _line(p, "#4B2F52", 1, *path)
        for n, (x, y) in enumerate(path[1::2]):
            _light(p, x, y + 3, 10, "#FFE8A6", 120 + int(90 * math.sin(t * 2 + n + row)))
            _dot(p, "#FFF4CF", x, y + 3, 2.2)
    _wave(p, "#5A3A66", 140, 5, 38, t * 5)
    near = 3 * math.sin(t * 1.1)
    _person(p, 134 + near, 112, 27, "#3A2344", t, dark=True)
    _person(p, 178 - near, 116, 25, "#3A2344", t, dark=True)
    _shape(p, "#0A0C10", (164 - near, 122), (192 - near, 122), (206 - near, 180), (152 - near, 180))
    for n in range(12):
        x, y = (n * 71 + t * 16) % 340 - 10, (n * 43 + t * 22) % 190 - 5
        p.setBrush(_clear("#FF8FA8", 200))
        p.drawEllipse(QPointF(x, y), 3.4, 1.8 + math.sin(t * 3 + n))
    return 157, 102


def _rain(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#3B4656", "#232A36")
    for n in range(7):
        _light(p, 188 + n * 41 % 130, 34 + n * 29 % 90, 17, ("#8FB4D9", "#D9A66A", "#7E8FB0")[n % 3], 130)
    _box(p, "#151A22", 168, 0, 5, HIGH)
    _box(p, "#151A22", 168, 82, WIDE - 168, 4)
    for n in range(26):  # drops that run down the window
        x, y = 176 + n * 53 % 140, (n * 37 + t * (18 + n * 7 % 23)) % 200 - 14
        p.setBrush(_clear("#C8DAEE", 90))
        p.drawRoundedRect(QRectF(x, y - 13, 1.3, 13), 0.6, 0.6)
        p.setBrush(_clear("#E3EEF9", 190))
        p.drawEllipse(QPointF(x + 0.6, y), 1.7, 2.3)
    _box(p, "#1B202A", 0, 0, 168, HIGH)
    _light(p, 150, 78, 96, "#7F9DBF", 90)
    _person(p, 108, 112 + math.sin(t * 1.2), 44, "#3D4A5F", 0, hair="#17130F", skin="#B78A70")
    fall = t * 0.45 % 1
    p.setBrush(_clear("#D6EBFF", int(230 * (1 - fall))))
    p.drawEllipse(QPointF(116, 93 + 22 * fall), 1.7, 2.6)
    return 110, 92


def _archive(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#6E5B45", "#4C3D2E")
    p.save()
    p.translate(104, 92)
    p.rotate(-4)
    _box(p, "#E6D7B4", -88, -62, 176, 122, 2)
    for land in (((-70, -30), (-34, -44), (-10, -20), (-28, 8), (-52, 18), (-72, 0)), ((6, -36), (48, -42), (72, -14), (52, 12), (30, 4), (12, -12)), ((-20, 26), (10, 20), (26, 40), (-6, 50))):
        _shape(p, "#B7A072", *land)
    steps = [(-52, -8), (-24, -22), (8, -4), (34, -20), (54, -8)]
    seen = min(1.0, t % 4 / 2.4) * (len(steps) - 1)
    whole = int(seen)
    road = steps[: whole + 1]
    if whole < len(steps) - 1:
        (x0, y0), (x1, y1), part = steps[whole], steps[whole + 1], seen - whole
        road = [*road, (x0 + (x1 - x0) * part, y0 + (y1 - y0) * part)]
    if len(road) > 1:
        _line(p, "#B8352A", 2.6, *road)
    _dot(p, "#B8352A", *road[-1], 4)
    p.restore()
    p.save()
    p.translate(236, 94)
    p.rotate(6 + math.sin(t * 0.8))
    _box(p, "#F5EFE0", -44, -54, 88, 106)
    _box(p, "#8E8674", -37, -47, 74, 78)
    p.setClipRect(QRectF(-37, -47, 74, 78))
    _person(p, 0, 6, 30, "#4A443A", 0, hair="#2B2721", skin="#CFC5AF")
    p.restore()
    _box(p, "#C8A24A", 226, 34, 20, 9, 2)
    return 236, 90


def _retro(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#2B1055", "#F2598B")
    sun = QLinearGradient(0, 30, 0, 118)
    sun.setColorAt(0, QColor("#FFE45C"))
    sun.setColorAt(1, QColor("#FF4F8B"))
    p.setBrush(sun)
    p.drawEllipse(QPointF(160, 80), 46, 46)
    for n in range(5):
        _box(p, "#C94A86", 110, 82 + n * 9, 100, 1.5 + n * 0.8)
    _box(p, "#170A33", 0, 118, WIDE, 62)
    for n in range(-9, 10):
        _line(p, "#35E0F0", 1.1, (160 + n * 15, 118), (160 + n * 62, 180))
    for n in range(6):
        far = ((n + t * 1.4) % 6) / 6
        _line(p, "#35E0F0", 0.8 + far, (0, 118 + 62 * far**2.2), (WIDE, 118 + 62 * far**2.2))
    beat = 1.5 * abs(math.sin(t * 6))
    _box(p, "#24262E", 104, 104, 112, 50, 6)
    _box(p, "#C8CBD6", 110, 96, 100, 5, 2)
    for x in (130, 190):
        _dot(p, "#8D93A5", x, 131, 16 + beat)
        _dot(p, "#1A1B21", x, 131, 11 + beat)
        _dot(p, "#FF5D8F", x, 131, 4)
    _box(p, "#F4E6B0", 149, 122, 22, 15, 2)
    for side in (-5, 5):
        _line(p, "#1A1B21", 1.4, (160 + side - 2.4 * math.cos(t * 5), 129 - 2.4 * math.sin(t * 5)), (160 + side + 2.4 * math.cos(t * 5), 129 + 2.4 * math.sin(t * 5)))
    return 160, 122


def _beach(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#2FA8E0", "#C6F0F2")
    _light(p, 262, 34, 60, "#FFFBE0", 230)
    _dot(p, "#FFF7C9", 262, 34, 13)
    fly = (t * 34) % 420 - 50
    _box(p, "#FFFFFF", fly - 16, 30, 32, 6, 3)
    _shape(p, "#E3EDF5", (fly - 2, 33), (fly - 12, 43), (fly - 6, 43), (fly + 8, 33))
    _shape(p, "#FF7043", (fly - 16, 32), (fly - 21, 23), (fly - 15, 23), (fly - 9, 31))
    p.setBrush(_clear("#FFFFFF", 120))
    p.drawRoundedRect(QRectF(fly - 70, 32, 46, 1.6), 0.8, 0.8)
    _box(p, "#1BB2B8", 0, 92, WIDE, 50)
    _shape(p, "#2F8F5B", (120, 93), (150, 72), (176, 80), (204, 66), (246, 93))
    _wave(p, "#7DE3DC", 118, 3, 30, t * 22)
    _wave(p, "#F7E3B0", 134 + 3 * math.sin(t * 1.4), 3, 48, 20)
    sway = 5 * math.sin(t * 1.3)
    trunk = [(52, 172), (60, 138), (72, 104), (88 + sway * 0.4, 72)]
    _line(p, "#8A5A34", 7, *trunk)
    top = (88 + sway * 0.4, 72)
    for n, (dx, dy) in enumerate(((-46, 4), (-36, -20), (-10, -32), (22, -28), (44, -10), (40, 14), (-28, 22))):
        leaf = QPainterPath(QPointF(*top))
        leaf.quadTo(QPointF(top[0] + dx * 0.6, top[1] + dy * 0.6 - 13), QPointF(top[0] + dx + sway, top[1] + dy + 8))
        leaf.quadTo(QPointF(top[0] + dx * 0.5, top[1] + dy * 0.5), QPointF(*top))
        p.setBrush(QColor(("#1F8A4C", "#2BA35C")[n % 2]))
        p.drawPath(leaf)
    _shape(p, "#E8453C", (206, 128), (240, 104), (274, 128))
    _shape(p, "#FFFFFF", (228, 128), (240, 104), (252, 128))
    _line(p, "#6B4A2E", 2.4, (240, 106), (240, 160))
    return 240, 118


def _kitchen(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#F6DDB5", "#EDBE86")
    for row in range(3):
        for column in range(9):
            _box(p, ("#F9EAD0", "#F3DDB8")[(row + column) % 2], column * 37 - 4, row * 28, 35, 26, 2)
    _box(p, "#5A3A28", 0, 128, WIDE, 52)
    _light(p, 160, 132, 76, "#FF9A3C", 150)
    _box(p, "#23252B", 226, 106, 80, 9, 4)
    _shape(p, "#2F3239", (92, 100), (234, 100), (220, 134), (106, 134))
    _dot(p, "#3E424B", 163, 101, 71, 12)
    _dot(p, "#C8511F", 163, 102, 62, 9)
    for n in range(9):
        up = max(0.0, math.sin(t * 3.4 + n * 0.5)) * 34
        x = 114 + n * 12.4
        color = ("#D93A2B", "#F2C230", "#4E9E3E", "#F3E3C0")[n % 4]
        p.save()
        p.translate(x, 98 - up)
        p.rotate(t * 160 + n * 50)
        _box(p, color, -6, -4, 12, 8, 2.5)
        p.restore()
    for n in range(4):
        path = QPainterPath(QPointF(126 + n * 24, 84))
        for y in range(0, 60, 5):
            path.lineTo(126 + n * 24 + 6 * math.sin(y / 11 + t * 2.6 + n), 84 - y)
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.setPen(QPen(_clear("#FFFFFF", 90), 5))
        p.drawPath(path)
        p.setPen(Qt.PenStyle.NoPen)
    for n, color in enumerate(("#D93A2B", "#E8533F", "#4E9E3E")):
        _dot(p, color, 34 + n * 22, 148 - n % 2 * 4, 12)
    return 163, 98


def _game(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#3A2C8F", "#7A5BD6")
    for n in range(14):
        _box(p, "#FFFFFF", (n * 47 - t * 8) % 330, n * 23 % 80, 3, 3)
    for n in range(8):
        x = (n * 48 - t * 26) % 384 - 48
        for step in range(3):
            _box(p, "#2A1F6B", x + step * 8, 112 - step * 12, 48 - step * 16, 12)
    for n in range(12):
        x = (n * 32 - t * 70) % 384 - 32
        if n % 6 != 4:
            _box(p, "#3FBF5F", x, 140, 32, 8)
            _box(p, "#8A5230", x, 148, 32, 32)
            _box(p, "#6E3E22", x + 6, 156, 8, 6)
    for n in range(3):
        x = (n * 128 - t * 70) % 384 - 40
        for block in range(3):
            _box(p, "#F0A63A", x + block * 14, 92, 13, 13)
            _box(p, "#FFD27A", x + block * 14 + 2, 94, 4, 4)
        wide = 5 * abs(math.cos(t * 5 + n))
        _box(p, "#FFE24A", x + 20 - wide, 70, wide * 2, 11)
    jump = abs(math.sin(t * 3.1)) * 40
    dots = ("..rrrr..", ".rrrrrr.", "..ssks..", ".ssssss.", "..bbbb..", ".rbbbbr.", "..bbbb..", "..k..k..")
    colors = {"r": "#FF4757", "s": "#FFD3A8", "k": "#1B1730", "b": "#2ED1FF"}
    for row, line in enumerate(dots):
        for column, one in enumerate(line):
            if one != ".":
                _box(p, colors[one], 124 + column * 4, 108 - jump + row * 4, 4.2, 4.2)
    for n in range(3):
        _box(p, "#FF4757", 12 + n * 14, 12, 10, 8)
    _box(p, "#1B1730", 214, 12, 92, 9)
    _box(p, "#8CFF4D", 216, 14, 88 * (0.35 + 0.55 * abs(math.sin(t * 0.7))), 5)
    return 140, 112 - jump * 0.5


def _field(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#16305E", "#4C82C4")
    for n in range(60):
        _dot(p, ("#E8D9C0", "#D8584A", "#F2C14E", "#7FB6E6")[n % 4], n * 37 % 320, 46 + n * 23 % 34 - 2 * abs(math.sin(t * 5 + n)), 2.6)
    for x in (26, 294):
        _light(p, x, 16, 52, "#FFFFFF", 220)
        _box(p, "#DDE6F0", x - 14, 11, 28, 9, 2)
    for n in range(8):
        _box(p, ("#2E8B46", "#37A053")[n % 2], (n * 48 - t * 40) % 384 - 48, 84, 48.5, 96)
    _line(p, "#F4FBF2", 2, (0, 98), (WIDE, 98))
    _line(p, "#FFFFFF", 3.4, (250, 132), (250, 74), (312, 74), (312, 132))
    for n in range(6):
        _line(p, "#C8E3D0", 0.7, (250 + n * 12, 76), (250 + n * 12, 130))
        _line(p, "#C8E3D0", 0.7, (252, 80 + n * 10), (311, 80 + n * 10))
    step = math.sin(t * 9)
    x = 118
    for side in (-1, 1):
        _line(p, "#C98A62", 6.5, (x, 124), (x + 11 * side * step, 140), (x + 17 * side * step - 5, 156))
        _line(p, "#C98A62", 5, (x + 2, 92), (x - 15 * side * step, 104), (x - 8 * side * step + 8, 96))
    _box(p, "#F2F2F2", x - 11, 116, 21, 14, 4)
    _box(p, "#F04438", x - 11, 84, 22, 34, 7)
    _dot(p, "#C98A62", x + 3, 73, 9)
    _dot(p, "#1C1512", x + 1, 69, 9.5, 7)
    away = t * 0.55 % 1
    bx, by = 150 + 128 * away, 150 - 100 * math.sin(math.pi * 0.62 * away)
    _dot(p, "#FFFFFF", bx, by, 7.5 - 2 * away)
    for n in range(3):
        _dot(p, "#1C1F26", bx + 3.6 * math.cos(t * 9 + n * 2.1), by + 3.6 * math.sin(t * 9 + n * 2.1), 1.5)
    return 128, 104


def _runway(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#F3D6DC", "#E9B9C6")
    for n, x in enumerate((34, 92, 228, 286)):
        _box(p, "#FBEFF1", x - 14, 0, 28, 120, 14)
        _light(p, x, 26, 34, "#FFFFFF", 150 + int(80 * math.sin(t * 2 + n * 1.7)))
    _shape(p, "#FFFFFF", (116, 104), (204, 104), (262, 180), (58, 180))
    _shape(p, "#F6E3E7", (128, 104), (192, 104), (226, 180), (94, 180))
    walk = math.sin(t * 5)
    x, y = 160 + 3 * walk, 28 + abs(walk) * 1.5
    for side in (-1, 1):
        _line(p, "#E7B08F", 6, (x + side * 4, y + 98), (x + side * 4 + 3 * side * walk, y + 128 - max(0, side * walk) * 5))
        _shape(p, "#1D1720", (x + side * 4 - 5 + 3 * side * walk, y + 132), (x + side * 4 + 5 + 3 * side * walk, y + 132), (x + side * 4 + 3 * side * walk, y + 122))
    _shape(p, "#B8174F", (x - 10, y + 34), (x + 10, y + 34), (x + 30 + 5 * walk, y + 108), (x - 30 + 5 * walk, y + 108))
    _shape(p, "#D42A68", (x - 3, y + 40), (x + 6, y + 40), (x + 14 + 5 * walk, y + 108), (x - 6 + 5 * walk, y + 108))
    _line(p, "#E7B08F", 4.6, (x - 11, y + 38), (x - 21, y + 56), (x - 13, y + 66))
    _line(p, "#E7B08F", 4.6, (x + 11, y + 38), (x + 19 + 3 * walk, y + 68))
    _box(p, "#E7B08F", x - 3, y + 24, 6, 12, 2)
    _dot(p, "#2A1712", x, y + 14, 13, 16)
    _dot(p, "#E7B08F", x, y + 15, 8.5, 11)
    _dot(p, "#B8174F", x, y + 21, 2.6, 1.1)
    _box(p, "#1D1720", x - 9, y + 11, 18, 4, 2)
    return x, y + 26


def _neon(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#07060F", "#1A0B2E")
    beat = 0.5 + 0.5 * math.cos(t * math.tau * 2)
    for n, color in enumerate(("#FF2E88", "#22D3FF")):
        turn = 10 * math.sin(t + n * 2)
        for wide, strength in ((13, 40), (7, 90), (2.6, 255)):
            p.setPen(QPen(_clear(color, strength), wide))
            p.setBrush(Qt.BrushStyle.NoBrush)
            if n:
                p.drawPolygon(QPolygonF([QPointF(160 + 78 * math.cos(a * math.tau / 3 - math.pi / 2), 98 + turn / 4 + 78 * math.sin(a * math.tau / 3 - math.pi / 2)) for a in range(3)]))
            else:
                p.drawEllipse(QPointF(160, 86), 66 + 4 * beat, 66 + 4 * beat)
    p.setPen(Qt.PenStyle.NoPen)
    for n in range(22):
        high = 8 + 34 * abs(math.sin(t * 6 + n * 1.3))
        _box(p, ("#FF2E88", "#A44BFF", "#22D3FF")[n % 3], 6 + n * 14.3, HIGH - high, 9, high, 2)
    _person(p, 160, 104, 36, "#15131F", t, hair="#E9E4FF", skin="#C78BA8")
    _line(p, "#C78BA8", 8, (190, 128), (184, 106))
    _line(p, "#D9DCE6", 5, (181, 112), (175, 100))
    _dot(p, "#8A90A3", 173, 97, 6)
    return 160, 88


def _wedding(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#CFE6F5", "#FBF4E8")
    _box(p, "#A9CE9A", 0, 128, WIDE, 52)
    _shape(p, "#FFFFFF", (134, 128), (186, 128), (226, 180), (94, 180))
    for n in range(17):
        a = math.pi * n / 16
        x, y = 160 - 66 * math.cos(a), 98 - 78 * math.sin(a)
        for part in range(3):
            _dot(p, ("#F6B8C6", "#FFFFFF", "#7FAF74", "#F28FA8")[(n + part) % 4], x + 6 * math.cos(part * 2.1 + n), y + 6 * math.sin(part * 2.1 + n), 6)
    for x in (92, 225):
        _box(p, "#E9DCC8", x, 98, 4, 34)
    _box(p, "#23283A", 126, 88, 28, 56, 8)
    _shape(p, "#FFFFFF", (134, 90), (147, 90), (140, 108))
    _dot(p, "#E3AF8C", 140, 74, 10, 12)
    _dot(p, "#2C1C14", 140, 66, 10.5, 7)
    _shape(p, "#FFFFFF", (170, 88), (188, 88), (212, 146), (156, 146))
    p.setBrush(_clear("#FFFFFF", 170))
    p.drawPolygon(QPolygonF([QPointF(178, 60), QPointF(194, 74), QPointF(208 + 3 * math.sin(t * 2), 128), QPointF(184, 112)]))
    _dot(p, "#F0C2A0", 179, 74, 9.5, 11.5)
    _dot(p, "#5A3420", 180, 66, 10.5, 7)
    for n, color in enumerate(("#F28FA8", "#FFFFFF", "#F6D36B", "#F28FA8")):
        _dot(p, color, 158 + n * 5, 112 + n % 2 * 4, 4.4)
    for n in range(26):
        x, y = (n * 59 + 14 * math.sin(t * 2 + n)) % 320, (n * 41 + t * 34) % 190 - 6
        p.save()
        p.translate(x, y)
        p.rotate(t * 130 + n * 40)
        _box(p, ("#F2C14E", "#F28FA8", "#8FC7E8", "#FFFFFF")[n % 4], -2.6, -1.4, 5.2, 2.8)
        p.restore()
    return 160, 88


def _podcast(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#2F3A3D", "#1E2628")
    for row in range(4):
        for column in range(8):
            _box(p, ("#38464A", "#2B3639")[(row + column) % 2], column * 41 - 4, row * 27 - 6, 39, 25, 3)
    _light(p, 160, 24, 80, "#FFB766", 150)
    _box(p, "#FF8A3D", 128, 14, 64, 17, 5)
    _box(p, "#FFFFFF", 146, 20, 28, 5, 2)
    _dot(p, "#FFFFFF", 138, 22.5, 3 + 0.8 * math.sin(t * 5))
    first = t % 3 < 1.5
    _person(p, 82, 108, 34, "#C9683F", t if first else 0, hair="#241711", skin="#C98F6B")
    _person(p, 238, 108, 34, "#4F8C8A", 0 if first else t, hair="#8A5A2E", skin="#F0C6A2")
    for x, side in ((82, 1), (238, -1)):  # headphones and microphones
        p.setPen(QPen(QColor("#111417"), 4))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawArc(QRectF(x - 17, 66, 34, 36), 0, 180 * 16)
        p.setPen(Qt.PenStyle.NoPen)
        for ear in (-17, 17):
            _box(p, "#111417", x + ear - 4, 82, 8, 14, 3)
        _line(p, "#7C858A", 3, (x + side * 56, 146), (x + side * 46, 112), (x + side * 27, 106))
        _box(p, "#15181B", x + side * 24 - 6, 98, 12, 17, 5)
    _box(p, "#7A4E31", 0, 146, WIDE, 34)
    talking = 82 if first else 238
    for n in range(7):
        high = 3 + 9 * abs(math.sin(t * 8 + n))
        _box(p, "#FF8A3D", talking - 21 + n * 6.4, 162 - high / 2, 3.6, high, 1.6)
    return talking, 88


def _product(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#FFC93C", "#FF8F3C")
    _dot(p, "#FFDD7A", 160, 84, 74)
    _dot(p, "#FFE9A8", 160, 84, 52)
    _shape(p, "#E0702A", (0, 150), (WIDE, 142), (WIDE, 180), (0, 180))
    _dot(p, "#FFF6E2", 160, 150, 58, 11)
    _box(p, "#FBE4BF", 102, 150, 116, 16)
    _dot(p, "#FBE4BF", 160, 166, 58, 11)
    p.save()
    p.translate(160, 96 + 3 * math.sin(t * 1.8))
    p.rotate(4 * math.sin(t * 1.3))
    glass = QLinearGradient(-22, 0, 22, 0)
    for place, color in ((0, "#0E5E62"), (0.35 + 0.2 * math.sin(t * 1.6), "#4BD0C4"), (1, "#0B4A50")):
        glass.setColorAt(place, QColor(color))
    p.setBrush(glass)
    p.drawRoundedRect(QRectF(-22, -34, 44, 86), 10, 10)
    _box(p, "#1B1B22", -10, -54, 20, 21, 4)
    _box(p, "#FFFFFF", -17, -8, 34, 32, 3)
    _box(p, "#FF6A3D", -11, -1, 22, 4, 2)
    _box(p, "#0E5E62", -11, 7, 22, 2.4, 1)
    _box(p, "#0E5E62", -11, 13, 14, 2.4, 1)
    p.restore()
    for n in range(5):
        a = t * 0.9 + n * math.tau / 5
        x, y, big = 160 + 88 * math.cos(a), 84 + 40 * math.sin(a), 3 + 3 * abs(math.sin(t * 3 + n))
        _shape(p, "#FFFFFF", (x, y - big * 1.6), (x + big * 0.4, y - big * 0.4), (x + big * 1.6, y), (x + big * 0.4, y + big * 0.4), (x, y + big * 1.6), (x - big * 0.4, y + big * 0.4), (x - big * 1.6, y), (x - big * 0.4, y - big * 0.4))
    return 160, 92


def _classroom(p: QPainter, t: float) -> tuple[float, float]:
    _sky(p, "#F4E9D2", "#E6D3AE")
    _box(p, "#A9713F", 34, 12, 190, 96, 3)
    _box(p, "#2F6B4F", 40, 18, 178, 84)
    share = min(1.0, t % 3 / 1.8)
    _line(p, "#F2F7EE", 2, (54, 88), (54, 34))
    _line(p, "#F2F7EE", 2, (54, 88), (124, 88))
    for n, high in enumerate((18, 30, 25, 44)):
        now = high * min(1.0, max(0.0, share * 4 - n))
        _box(p, ("#F6D365", "#F29E8E", "#9BD8E8", "#F2F7EE")[n], 62 + n * 15, 87 - now, 10, now)
    for n in range(4):
        _box(p, "#DDEBDD", 140, 34 + n * 13, (62, 48, 56, 36)[n] * min(1.0, max(0.0, share * 4 - n)), 3, 1)
    _box(p, "#B98552", 0, 146, WIDE, 34)
    _shape(p, "#7A5236", (208, 146), (238, 104), (252, 104), (282, 146))
    _shape(p, "#C4432F", (236, 107), (254, 107), (260, 124), (246, 117), (232, 126))
    for n in range(10):
        up = (t * 0.9 + n / 10) % 1
        _dot(p, ("#FF6B35", "#FFB627")[n % 2], 245 + (n % 5 - 2) * 13 * up, 104 - 46 * math.sin(math.pi * 0.85 * up), 3.4 * (1 - up) + 1)
    _person(p, 158, 122, 32, "#3D6BB3", t, hair="#1E1512", skin="#C68A62", wave=0.35)
    return 158, 102


SCENES: dict[str, Callable[[QPainter, float], tuple[float, float]]] = {
    "street": _street, "cafe": _cafe, "stage": _stage, "hills": _hills, "sea": _sea, "room": _room, "forest": _forest, "hall": _hall, "desk": _desk, "studio": _studio,
    "summit": _summit, "campfire": _campfire, "chase": _chase, "couple": _couple, "rain": _rain, "archive": _archive, "retro": _retro, "beach": _beach, "kitchen": _kitchen,
    "game": _game, "field": _field, "runway": _runway, "neon": _neon, "wedding": _wedding, "podcast": _podcast, "product": _product, "classroom": _classroom,
}  # fmt: skip
