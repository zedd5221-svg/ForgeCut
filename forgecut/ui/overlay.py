"""The cursors of the agents, painted on a sheet over the whole window. The mouse goes right through it.

These are pictures inside this window. The real mouse and keyboard of the user are never moved or used.
"""

from dataclasses import dataclass, field

from PySide6.QtCore import QPointF, QRect, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from ..plan.schema import Agent
from . import theme

NAMES = {
    Agent.DIRECTOR: "Director", Agent.CUTTER: "Cutter", Agent.SUBTITLE: "Subtitle", Agent.EFFECTS: "Effects",
    Agent.COLOR: "Color", Agent.SOUND: "Sound", Agent.CHECKER: "Checker",
}  # fmt: skip
ARROW = ((0, 0), (0, 17), (4.6, 12.8), (7.8, 19.4), (10.6, 18.1), (7.5, 11.6), (13.6, 11.2))
WIDEST = 260  # pixels of a bubble
FULL, LESS, LEAST = range(3)  # how much is painted: a slow PC gets less


@dataclass
class Pointer:
    agent: Agent
    x: float
    y: float
    text: str = ""
    press: float = 0.0  # above 0 while it does something, up to 1
    target: QRectF | None = None  # what it is about to change, or changing
    alpha: float = 1.0
    cursor: bool = True  # with reduced motion there is only the highlight
    trail: list[tuple[float, float]] = field(default_factory=list)
    slider: tuple[str, float] | None = None  # the name of a setting that it moves, and where that is now, 0 to 1


@dataclass
class _Laid:
    pointer: Pointer
    tag: QRectF
    bubble: QRectF | None
    text: str
    area: QRectF


class Painting:
    """Works out where everything goes, and paints it. The replay uses it too."""

    def __init__(self):
        self.level = FULL
        font = QFont("Segoe UI")
        font.setPixelSize(theme.SMALL)
        self.font, self.bold = font, QFont(font)
        self.bold.setWeight(QFont.Weight.DemiBold)

    def lay_out(self, pointers: list[Pointer], width: float, height: float) -> list[_Laid]:
        done: list[_Laid] = []
        text, bold = QFontMetricsF(self.font), QFontMetricsF(self.bold)
        for one in pointers:
            area = QRectF(one.target.adjusted(-4, -4, 4, 4)) if one.target else QRectF()
            tag, bubble, words = QRectF(), None, ""
            if one.cursor:
                words = text.elidedText(one.text, Qt.TextElideMode.ElideRight, WIDEST) if one.text else ""
                wide = bold.horizontalAdvance(NAMES[one.agent]) + 14
                broad = max(wide, text.horizontalAdvance(words) + 18 if words else 0, 176 if one.slider else 0)
                deep = 24 + (22 if one.slider else 0)
                tall = 20 + (deep + 2 if words else 0)
                taken = [d.tag.united(d.bubble) if d.bubble else d.tag for d in done if d.pointer.cursor]
                places = [(one.x + 13, one.y + 14), (one.x + 13, one.y - tall - 6), (one.x - broad - 8, one.y + 14), (one.x - broad - 8, one.y - tall - 6)]
                places += [(one.x + 13, one.y - tall - 6 - n * 50) for n in range(1, 4)]
                boxes = [QRectF(min(max(4.0, x), max(4.0, width - broad - 4)), min(max(4.0, y), max(4.0, height - tall - 4)), broad, tall) for x, y in places]
                box = next((b for b in boxes if not any(b.adjusted(-3, -3, 3, 3).intersects(t) for t in taken)), boxes[0])
                tag = QRectF(box.left(), box.top(), wide, 20)
                bubble = QRectF(box.left(), box.top() + 22, broad, deep) if words else None
                area = area.united(box.adjusted(-4, -4, 6, 6)).united(QRectF(one.x - 22, one.y - 22, 46, 46))
                for x, y in one.trail:
                    area = area.united(QRectF(x - 6, y - 6, 12, 12))
            done.append(_Laid(one, tag, bubble, words, area))
        return done

    def paint(self, painter: QPainter, laid: list[_Laid]) -> None:
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        for one in laid:
            self._target(painter, one.pointer)
        for one in laid:
            if one.pointer.cursor:
                self._cursor(painter, one)
        painter.setOpacity(1)

    def _target(self, painter: QPainter, one: Pointer) -> None:
        if not one.target:
            return
        painter.setOpacity(one.alpha * (0.35 + 0.65 * one.press))
        color = QColor(theme.AGENTS[one.agent])
        soft = QColor(color)
        soft.setAlpha(round(20 + 50 * one.press))
        painter.setPen(QPen(color, 2))
        painter.setBrush(soft)
        painter.drawRoundedRect(one.target, 5, 5)

    def _cursor(self, painter: QPainter, laid: _Laid) -> None:
        one = laid.pointer
        color = QColor(theme.AGENTS[one.agent])
        painter.setPen(Qt.PenStyle.NoPen)
        if self.level == FULL:
            painter.setBrush(color)
            for number, (x, y) in enumerate(one.trail):
                painter.setOpacity(one.alpha * 0.22 * (number + 1) / len(one.trail))
                painter.drawEllipse(QPointF(x, y), 4, 4)
        if self.level != LEAST and one.press > 0:  # a ring, like a click
            painter.setOpacity(one.alpha * (1 - one.press) * 0.9)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.setPen(QPen(color, 2))
            painter.drawEllipse(QPointF(one.x, one.y), 4 + 15 * one.press, 4 + 15 * one.press)
        shape = QPolygonF([QPointF(one.x + x, one.y + y) for x, y in ARROW])
        if self.level == FULL:
            painter.setOpacity(one.alpha * 0.4)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0))
            painter.drawPolygon(shape.translated(1.5, 2.5))
        painter.setOpacity(one.alpha)
        painter.setPen(QPen(QColor(theme.STAGE), 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        painter.setBrush(color)
        painter.drawPolygon(shape)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawRoundedRect(laid.tag, 5, 5)
        painter.setFont(self.bold)
        painter.setPen(QColor(theme.WINDOW))
        painter.drawText(laid.tag, Qt.AlignmentFlag.AlignCenter, NAMES[one.agent])
        if laid.bubble:
            painter.setPen(QPen(color, 1))
            painter.setBrush(QColor(theme.WINDOW))
            painter.drawRoundedRect(laid.bubble, 6, 6)
            painter.setFont(self.font)
            painter.setPen(QColor(theme.TEXT))
            line = QRectF(laid.bubble.left() + 9, laid.bubble.top(), laid.bubble.width() - 13, 24)
            painter.drawText(line, Qt.AlignmentFlag.AlignVCenter, laid.text)
            if one.slider:
                self._slider(painter, line.translated(0, 21).adjusted(0, 0, -6, -4), *one.slider, color)

    def _slider(self, painter: QPainter, area: QRectF, name: str, value: float, color: QColor) -> None:
        text = QFontMetricsF(self.font).elidedText(name, Qt.TextElideMode.ElideRight, 88)
        painter.setPen(QColor(theme.MUTED))
        painter.drawText(area, Qt.AlignmentFlag.AlignVCenter, text)
        left, middle = area.left() + 96, area.center().y()
        knob = left + 5 + (area.right() - left - 10) * min(1.0, max(0.0, value))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(theme.BORDER))
        painter.drawRoundedRect(QRectF(left, middle - 2, area.right() - left, 4), 2, 2)
        painter.setBrush(color)
        painter.drawRoundedRect(QRectF(left, middle - 2, knob - left, 4), 2, 2)
        painter.drawEllipse(QPointF(knob, middle), 5, 5)


class Overlay(QWidget):
    def __init__(self, parent: QWidget):
        super().__init__(parent)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.painting = Painting()
        self._laid: list[_Laid] = []
        self.hide()

    @property
    def pointers(self) -> list[Pointer]:
        return [one.pointer for one in self._laid]

    def show_pointers(self, pointers: list[Pointer]) -> None:
        """Only the places that are different are painted again, so the window under it stays quick."""
        old = [one.area for one in self._laid]
        self._laid = self.painting.lay_out(pointers, self.width(), self.height())
        if self._laid and self.isHidden():
            self.setGeometry(self.parentWidget().rect())
            self.show()
            self.raise_()
        for area in (*old, *(one.area for one in self._laid)):
            if not area.isEmpty():
                self.update(area.toAlignedRect().intersected(QRect(0, 0, self.width(), self.height())))
        if not self._laid and self.isVisible():
            self.hide()

    def paintEvent(self, _event):
        if self._laid:
            self.painting.paint(QPainter(self), self._laid)
