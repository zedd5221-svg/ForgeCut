"""The graph: how the settings of the selected thing change over time.

It opens by itself when a setting has two marks. The marks and the handles of the curve between them can be
dragged. `plan/curves.py` has the curves, and `Commands` changes them.
"""

import math
from dataclasses import dataclass

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QKeyEvent, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QHBoxLayout, QMenu, QScrollArea, QStackedWidget, QToolTip, QVBoxLayout, QWidget

from ..plan import curves, marks, naming
from ..plan.marks import Target
from ..plan.schema import Curve, Mark, Moving, NodeSettings
from . import theme
from .commands import Commands
from .fields import diamond
from .icons import icon
from .widgets import Button, Empty, Panel, label

RULER = 20
LEFT, RIGHT, TOP, BOTTOM = 52, 14, RULER + 12, 12  # pixels around the curves
HOLD = 9  # pixels around a mark that can be held
LEAST = 0.02  # seconds between two marks
OTHERS = ("#6FA3F2", "#8BD67F", "#C79BF2", "#5FC6D6", "#E9DD6A", "#E58CB4", "#F08A72")  # the settings that are not chosen


def nice_steps(low: float, high: float, most: int) -> list[float]:
    """Round values for the lines of the graph."""
    long = max(high - low, 1e-9)
    rough = long / max(1, most)
    unit = 10 ** math.floor(math.log10(rough))
    step = next(unit * k for k in (1, 2, 5, 10) if unit * k >= rough * 0.999)
    first = math.ceil(low / step - 1e-6)
    return [n * step for n in range(first, math.floor(high / step + 1e-6) + 1)]


@dataclass
class Hold:
    """What the mouse holds."""

    kind: str  # "mark", "out" (the handle after a mark), "in" (the one before it) or "time"
    number: int = 0
    mark: Mark | None = None  # as it was
    grip: QPointF | None = None  # where in it the mouse is


class Curves(QWidget):
    """The painted part."""

    seek = Signal(float)  # a moment of the finished video
    picked = Signal()  # another mark is chosen

    def __init__(self, commands: Commands):
        super().__init__()
        self._do = commands
        self.target: Target | None = None
        self.settings: Moving | None = None
        self.name = ""
        self.reach = (0.0, 1.0)  # when it plays, in the seconds of its marks
        self.now = 0.0
        self.chosen: int | None = None  # the number of a mark
        self._view = (0.0, 1.0)  # the moments at the left and the right
        self._values = (0.0, 1.0)  # at the bottom and the top
        self._hold: Hold | None = None
        self._over: Hold | None = None
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(180, 96)
        self.setAccessibleName("Graph of the marks")

    # What is shown

    def show(self, target: Target, settings: Moving, name: str, reach: tuple[float, float], now: float) -> None:
        if (target, name) != (self.target, self.name):
            self.chosen = None
            self._hold = None
        fresh = target != self.target or self.reach[1] - self.reach[0] < 1e-6
        moved = reach != self.reach
        self.target, self.settings, self.name, self.reach, self.now = target, settings, name, reach, now
        if fresh or moved and self._hold is None:
            self.fit()
        if self._hold is None:
            self._values = self._range()
        if self.chosen is not None and (self.curve is None or self.chosen >= len(self.curve.marks)):
            self.chosen = None
        self.picked.emit()
        self.update()

    @property
    def curve(self) -> Curve | None:
        return curves.curve_of(self.settings, self.name) if self.settings else None

    def fit(self) -> None:
        self._view = self.reach
        self.update()

    def set_now(self, now: float) -> None:
        if abs(now - self.now) > 1e-6:
            self.now = now
            self.update()

    def _range(self) -> tuple[float, float]:
        """The lowest and the highest value, with some room."""
        lowest, highest = curves.limits(type(self.settings), self.name)
        curve = self.curve
        if curve is None:
            value = getattr(self.settings, self.name)
            low = high = value
        else:
            seen = np.clip(curves.values_at(curve, np.linspace(curve.marks[0].at, curve.marks[-1].at, 300)), lowest, highest)
            low, high = float(seen.min()), float(seen.max())
        least = {"rotation": 20, "angle": 20, "turn": 20, "tilt_x": 20, "tilt_y": 20, "speed": 1, "ratio": 0.5}.get(self.name, 0.2)
        if high - low < least:
            middle = (low + high) / 2
            low, high = middle - least / 2, middle + least / 2
        room = (high - low) * 0.18
        return max(lowest - room * 0.3, low - room), min(highest + room * 0.3, high + room)

    # From moments and values to pixels

    @property
    def _box(self) -> QRectF:
        return QRectF(LEFT, TOP, max(20, self.width() - LEFT - RIGHT), max(20, self.height() - TOP - BOTTOM))

    def _x(self, at: float) -> float:
        box, (a, b) = self._box, self._view
        return box.left() + (at - a) / (b - a) * box.width()

    def _at(self, x: float) -> float:
        box, (a, b) = self._box, self._view
        return a + (x - box.left()) / box.width() * (b - a)

    def _y(self, value: float) -> float:
        box, (low, high) = self._box, self._values
        return box.bottom() - (value - low) / (high - low) * box.height()

    def _value(self, y: float) -> float:
        box, (low, high) = self._box, self._values
        return low + (box.bottom() - y) / box.height() * (high - low)

    def place_of(self, number: int) -> QPointF:
        mark = self.curve.marks[number]
        return QPointF(self._x(mark.at), self._y(mark.value))

    def handles(self, number: int) -> dict[str, QPointF]:
        """The grips of the curves beside this mark."""
        there, all_marks = {}, self.curve.marks
        if number + 1 < len(all_marks) and not all_marks[number].hold:
            a, b = all_marks[number], all_marks[number + 1]
            there["out"] = QPointF(self._x(a.at + a.bend[0] * (b.at - a.at)), self._y(a.value + a.bend[1] * (b.value - a.value)))
        if number and not all_marks[number - 1].hold:
            a, b = all_marks[number - 1], all_marks[number]
            there["in"] = QPointF(self._x(a.at + a.bend[2] * (b.at - a.at)), self._y(a.value + a.bend[3] * (b.value - a.value)))
        return there

    # Painting

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        box = self._box
        painter.fillRect(self.rect(), QColor(theme.WINDOW))
        if self.settings is None or self._view[1] <= self._view[0]:
            return
        font = painter.font()
        font.setPixelSize(11)
        painter.setFont(font)
        shown = naming.shown(self.settings, self.name)
        self._paint_grid(painter, box, shown)
        painter.save()
        painter.setClipRect(box.adjusted(-6, -TOP + RULER, 6, BOTTOM))
        for number, other in enumerate(c for c in self.settings.curves if c.name != self.name):
            self._paint_other(painter, other, QColor(OTHERS[number % len(OTHERS)]))
        if curve := self.curve:
            self._paint_curve(painter, curve, box)
        painter.restore()
        self._paint_now(painter, box)

    def _paint_grid(self, painter: QPainter, box: QRectF, shown: naming.Shown) -> None:
        soft, text = QColor(theme.BORDER), QColor(theme.MUTED)
        for value in nice_steps(*self._values, max(2, int(box.height() / 34))):
            y = self._y(value)
            painter.setPen(QPen(soft, 1))
            painter.drawLine(QPointF(box.left(), y), QPointF(box.right(), y))
            painter.setPen(text)
            painter.drawText(QRectF(0, y - 8, LEFT - 8, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, shown.text(value))
        start = self.reach[0]
        for passed in nice_steps(self._view[0] - start, self._view[1] - start, max(2, int(box.width() / 78))):
            x = self._x(passed + start)
            painter.setPen(QPen(soft, 1))
            painter.drawLine(QPointF(x, RULER - 5), QPointF(x, box.bottom() + BOTTOM - 4))
            painter.setPen(text)
            painter.drawText(QRectF(x + 4, 1, 80, RULER - 4), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"{passed:.2f}".rstrip("0").rstrip(".") + " s")
        dark = QColor(0, 0, 0, 90)  # before it starts and after its end
        for a, b in ((box.left() - 6, self._x(self.reach[0])), (self._x(self.reach[1]), box.right() + 6)):
            if b - a > 1:
                painter.fillRect(QRectF(a, RULER, b - a, self.height() - RULER), dark)

    def _line(self, curve: Curve, box: QRectF, low: float, high: float, bottom: float, tall: float) -> QPolygonF:
        xs = np.arange(box.left() - 4, box.right() + 5, 1.5)
        a, b = self._view
        moments = a + (xs - box.left()) / box.width() * (b - a)
        lowest, highest = curves.limits(type(self.settings), curve.name)
        ys = bottom - (np.clip(curves.values_at(curve, moments), lowest, highest) - low) / (high - low) * tall
        return QPolygonF([QPointF(float(x), float(y)) for x, y in zip(xs, ys)])

    def _paint_other(self, painter: QPainter, curve: Curve, color: QColor) -> None:
        """Faint, and as tall as the graph, so its form can be compared."""
        box = self._box
        seen = curves.values_at(curve, np.linspace(curve.marks[0].at, curve.marks[-1].at, 200))
        low, high = float(seen.min()), float(seen.max())
        if high - low < 1e-6:
            low, high = low - 1, high + 1
        color.setAlpha(110)
        painter.setPen(QPen(color, 1.3))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawPolyline(self._line(curve, box, low, high, box.bottom() - box.height() * 0.1, box.height() * 0.8))

    def _paint_curve(self, painter: QPainter, curve: Curve, box: QRectF) -> None:
        accent, low = QColor(theme.ACCENT), self._values[0]
        line = self._line(curve, box, *self._values, box.bottom(), box.height())
        path = QPainterPath(QPointF(line.first().x(), self._y(low) + BOTTOM))
        for point in line:
            path.lineTo(point)
        path.lineTo(line.last().x(), self._y(low) + BOTTOM)
        under = QColor(theme.ACCENT)
        under.setAlpha(26)
        painter.fillPath(path, under)
        painter.setPen(QPen(accent, 2))
        painter.drawPolyline(line)
        if self.chosen is not None:
            here = self.place_of(self.chosen)
            for kind, spot in self.handles(self.chosen).items():
                hot = self._over is not None and self._over.kind == kind
                painter.setPen(QPen(QColor(theme.TEXT), 1))
                painter.drawLine(here, spot)
                painter.setBrush(QColor(theme.TEXT) if hot else QColor(theme.WINDOW))
                painter.drawEllipse(spot, 4.5, 4.5)
        for number in range(len(curve.marks)):
            spot = self.place_of(number)
            hot = self._over is not None and self._over.kind == "mark" and self._over.number == number
            half = 6.5 if number == self.chosen or hot else 5.5
            diamond(painter, spot.x(), spot.y(), half, QColor(theme.TEXT) if number == self.chosen else QColor(theme.WINDOW), accent)

    def _paint_now(self, painter: QPainter, box: QRectF) -> None:
        x = self._x(self.now)
        if not box.left() - 1 <= x <= box.right() + 1:
            return
        painter.setPen(QPen(QColor(theme.ACCENT), 1.4))
        painter.drawLine(QPointF(x, RULER - 6), QPointF(x, self.height()))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(theme.ACCENT))
        painter.drawPolygon(QPolygonF([QPointF(x - 5, RULER - 14), QPointF(x + 5, RULER - 14), QPointF(x + 5, RULER - 7), QPointF(x, RULER - 1), QPointF(x - 5, RULER - 7)]))
        shown = naming.shown(self.settings, self.name)
        text = shown.text(curves.value_of(self.settings, self.name, self.now))
        wide = painter.fontMetrics().horizontalAdvance(text) + 12
        y = min(max(self._y(curves.value_of(self.settings, self.name, self.now)) - 24, RULER + 1), self.height() - 20)
        left = x + 8 if x + 10 + wide < self.width() else x - 8 - wide
        painter.setBrush(QColor(theme.RAISED))
        painter.drawRoundedRect(QRectF(left, y, wide, 18), 4, 4)
        painter.setPen(QColor(theme.TEXT))
        painter.drawText(QRectF(left, y, wide, 18), Qt.AlignmentFlag.AlignCenter, text)

    # The mouse

    def under(self, spot: QPointF) -> Hold | None:
        if self.settings is None:
            return None
        if spot.y() < RULER or abs(spot.x() - self._x(self.now)) < 5 and self._mark_under(spot) is None and self._handle_under(spot) is None:
            return Hold("time")
        return self._handle_under(spot) or self._mark_under(spot)

    def _handle_under(self, spot: QPointF) -> Hold | None:
        if self.curve is None or self.chosen is None:
            return None
        near = [(math.dist((spot.x(), spot.y()), (p.x(), p.y())), kind) for kind, p in self.handles(self.chosen).items()]
        far, kind = min(near, default=(99.0, ""))
        return Hold(kind, self.chosen) if far <= HOLD else None

    def _mark_under(self, spot: QPointF) -> Hold | None:
        if self.curve is None:
            return None
        near = [(math.dist((spot.x(), spot.y()), (p.x(), p.y())), n) for n in range(len(self.curve.marks)) for p in (self.place_of(n),)]
        far, number = min(near)
        return Hold("mark", number) if far <= HOLD + 2 else None

    def mousePressEvent(self, event):
        spot = event.position()
        found = self.under(spot)
        if event.button() != Qt.MouseButton.LeftButton:
            return
        if found is None:
            self.pick(None)
            return
        if found.kind == "time":
            self._hold = found
            self._seek(spot.x())
            return
        if found.kind == "mark":
            self.pick(found.number)
            place = self.place_of(found.number)
        else:
            place = self.handles(found.number)[found.kind]
        self._hold = Hold(found.kind, found.number, self.curve.marks[found.number], spot - place)

    def mouseMoveEvent(self, event):
        spot = event.position()
        if self._hold is None:
            over = self.under(spot)
            self._over = over
            self.setCursor(Qt.CursorShape.SizeHorCursor if over and over.kind == "time" else Qt.CursorShape.OpenHandCursor if over else Qt.CursorShape.ArrowCursor)
            self.update()
            return
        if self._hold.kind == "time":
            self._seek(spot.x())
        elif self.curve is not None:
            to = spot - self._hold.grip
            if self._hold.kind == "mark":
                self._drag_mark(to, event.modifiers())
            else:
                self._drag_handle(to)

    def mouseReleaseEvent(self, _event):
        self._hold = None
        if self.settings is not None:
            self._values = self._range()
        self.update()

    def leaveEvent(self, _event):
        self._over = None
        self.update()

    def _seek(self, x: float) -> None:
        at = min(max(self._at(x), self.reach[0]), self.reach[1])
        out = marks.out_at(self._do.plan, self.target, at, self._do.order)
        if out is not None:
            fps = self._do.shape.fps
            self.seek.emit(min(max(0.0, round(out * fps) / fps), max(0.0, self._do.order.length - 0.5 / fps)))

    def _drag_mark(self, to: QPointF, keys) -> None:
        """Up and down is the value, and left and right the moment. With Shift only one of them. It snaps to the playhead."""
        number, was = self._hold.number, self._hold.mark
        at, value = self._at(to.x()), self._value(min(max(to.y(), RULER), self.height()))
        if keys & Qt.KeyboardModifier.ShiftModifier:
            if abs(to.x() - self._x(was.at)) > abs(to.y() - self._y(was.value)):
                value = was.value
            else:
                at = was.at
        if not keys & Qt.KeyboardModifier.AltModifier and abs(self._x(at) - self._x(self.now)) < 7:
            at = self.now
        shown = naming.shown(self.settings, self.name)
        value = round(value * shown.times, shown.decimals) / shown.times
        self.move(number, at, value)

    def move(self, number: int, at: float, value: float) -> None:
        """A mark stays between the ones beside it."""
        all_marks = self.curve.marks
        low = all_marks[number - 1].at + LEAST if number else min(self.reach[0], all_marks[0].at)
        high = all_marks[number + 1].at - LEAST if number + 1 < len(all_marks) else max(self.reach[1], all_marks[-1].at)
        lowest, highest = curves.limits(type(self.settings), self.name)
        new = all_marks[number].model_copy(update={"at": round(min(max(at, low), high), 5), "value": min(highest, max(lowest, value))})
        self._say(tuple(new if n == number else m for n, m in enumerate(all_marks)), "move a mark")

    def _drag_handle(self, to: QPointF) -> None:
        after = self._hold.kind == "out"
        number = self._hold.number if after else self._hold.number - 1
        all_marks = self.curve.marks
        a, b = all_marks[number], all_marks[number + 1]
        x = min(1.0, max(0.0, (self._at(to.x()) - a.at) / (b.at - a.at)))
        far = b.value - a.value
        bend = list(a.bend)
        spot = 0 if after else 2
        bend[spot] = round(x, 3)
        if abs(far) > 1e-6:
            y = min(4.0, max(-3.0, (self._value(to.y()) - a.value) / far))
            edge = 0.0 if after else 1.0
            bend[spot + 1] = edge if abs(y - edge) * abs(self._y(b.value) - self._y(a.value)) < 5 else round(y, 3)  # it snaps to flat
        self._say(tuple(m.model_copy(update={"bend": tuple(bend)}) if n == number else m for n, m in enumerate(all_marks)), "shape the curve")

    def _say(self, new: tuple[Mark, ...], what: str) -> None:
        self._do.set_marks(self.target, self.name, new, what)

    def mouseDoubleClickEvent(self, event):
        """A new mark on the curve."""
        found = self.under(event.position())
        if self.settings is None or event.button() != Qt.MouseButton.LeftButton or found and found.kind != "time":
            return
        self._hold = None
        at = min(max(self._at(event.position().x()), self.reach[0]), self.reach[1])
        self.add(at, curves.value_of(self.settings, self.name, at))

    def add(self, at: float, value: float) -> None:
        done = curves.put_mark(self.settings, self.name, round(at, 5), value, LEAST)
        self._say(curves.curve_of(done, self.name).marks, "put a mark")
        if (now := self.curve) is not None:
            self.pick(curves.near(now, at, LEAST))

    def pick(self, number: int | None) -> None:
        if number != self.chosen:
            self.chosen = number
            self.picked.emit()
            self.update()

    def wheelEvent(self, event):
        """With Ctrl closer, and otherwise along the time."""
        turn = event.angleDelta().y() or event.angleDelta().x()
        a, b = self._view
        long = b - a
        whole = max(0.01, self.reach[1] - self.reach[0])
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            middle = self._at(event.position().x())
            new = min(whole * 1.6, max(0.1, long * 0.85 ** (turn / 120)))
            a = middle - (middle - a) * new / long
        else:
            new = long
            a -= turn / 120 * long * 0.12
        a = min(max(a, self.reach[0] - whole * 0.3), self.reach[1] + whole * 0.3 - new)
        self._view = (a, a + new)
        event.accept()
        self.update()

    def contextMenuEvent(self, event):
        found = self._mark_under(QPointF(event.pos()))
        if found:
            self.pick(found.number)
            self.menu().exec(event.globalPos())

    # What the buttons and the keys do with the mark that is chosen

    def menu(self) -> QMenu:
        menu = QMenu(self)
        for kind, (name, _) in curves.BENDS.items():
            menu.addAction(name).triggered.connect(lambda _=False, k=kind: self.bend(k))
        menu.addAction("Stays, then jumps").triggered.connect(lambda: self.bend("hold"))
        if self.chosen is not None:
            menu.addSeparator()
            menu.addAction(icon("trash", theme.MUTED), "Take this mark away").triggered.connect(self.drop)
        return menu

    def bend(self, kind: str) -> None:
        """The way from the chosen mark to the next one, or of all of them when none is chosen."""
        if self.curve is None:
            return
        last = len(self.curve.marks) - 1
        only = None if self.chosen is None else min(self.chosen, max(0, last - 1))
        change = {"hold": True} if kind == "hold" else {"hold": False, "bend": curves.BENDS[kind][1]}
        self._say(tuple(m.model_copy(update=change) if only is None or n == only else m for n, m in enumerate(self.curve.marks)), "shape the curve")

    def drop(self) -> None:
        if self.curve is not None and self.chosen is not None:
            number = self.chosen
            if len(self.curve.marks) == 1:
                self._do.set_marks(self.target, self.name, (), "take a mark away")
            else:
                self._say(tuple(m for n, m in enumerate(self.curve.marks) if n != number), "take a mark away")
            self.pick(None)

    def keyPressEvent(self, event: QKeyEvent):
        key, curve = event.key(), self.curve
        if curve is None or self.chosen is None:
            super().keyPressEvent(event)
            return
        mark, frame = curve.marks[self.chosen], 1 / self._do.shape.fps
        up = (self._values[1] - self._values[0]) / 50
        moves = {Qt.Key.Key_Left: (-frame, 0), Qt.Key.Key_Right: (frame, 0), Qt.Key.Key_Up: (0, up), Qt.Key.Key_Down: (0, -up)}
        if key in moves:
            self.move(self.chosen, mark.at + moves[key][0], mark.value + moves[key][1])
        elif key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.drop()
        elif key == Qt.Key.Key_Escape:
            self.pick(None)
        else:
            super().keyPressEvent(event)

    def event(self, event):
        # These keys belong to the chosen mark, and not to the menus.
        if event.type() == event.Type.ShortcutOverride and self.chosen is not None and event.key() in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down, Qt.Key.Key_Delete):
            event.accept()
            return True
        if event.type() == event.Type.ToolTip:
            found = self.under(QPointF(event.pos()))
            text = {"mark": "Drag it. Shift: only one way. Right-click for ready-made curves", "in": "Drag to shape the curve", "out": "Drag to shape the curve"}.get(found.kind if found else "", "")
            QToolTip.showText(event.globalPos(), text, self)
            return True
        return super().event(event)


class Graph(Panel):
    """The curves, with the list of the settings beside them."""

    seek = Signal(float)
    closed = Signal()

    def __init__(self, commands: Commands):
        super().__init__()
        self._do = commands
        self.setMinimumWidth(330)
        self.curves = Curves(commands)
        self.curves.seek.connect(self.seek)
        self.curves.picked.connect(self._show_buttons)
        self.title = label("Graph", "panelTitle")
        self.before, self.after = Button(icon_name="back", tip="Go to the mark before"), Button(icon_name="next", tip="Go to the next mark")
        self.before.clicked.connect(lambda: self._step(-1))
        self.after.clicked.connect(lambda: self._step(1))
        self.put = Button(icon_name="mark", tip="Put a mark at the playhead, or take it away")
        self.put.clicked.connect(self._put)
        self.bend = Button("Curve", tip="Ready-made curves: for the way after the chosen mark, or for all of them")
        self.bend_menu = QMenu(self)
        self.bend_menu.aboutToShow.connect(self._fill_bends)
        self.bend.setMenu(self.bend_menu)
        self.trash = Button(icon_name="trash", tip="Take the chosen mark away (Del)")
        self.trash.clicked.connect(self.curves.drop)
        self.fit = Button(icon_name="fit", tip="Fit everything. Ctrl and the mouse wheel zoom in")
        self.fit.clicked.connect(self.curves.fit)
        close = Button(icon_name="close", tip="Close the graph")
        close.clicked.connect(self.closed)
        top = QHBoxLayout()
        top.setSpacing(2)
        top.addWidget(self.title, 1)
        for button in (self.before, self.put, self.after, self.bend, self.trash, self.fit, close):
            button.setProperty("small", True)
            top.addWidget(button)
        self._rows: dict[str, Button] = {}
        self._list = QWidget()
        self._column = QVBoxLayout(self._list)
        self._column.setContentsMargins(0, 0, 0, 0)
        self._column.setSpacing(2)
        self.more = Button("Add", "add", tip="Another setting that changes over time")
        self.more.setProperty("row", True)
        self.more_menu = QMenu(self)
        self.more_menu.aboutToShow.connect(self._fill_more)
        self.more.setMenu(self.more_menu)
        self._column.addWidget(self.more)
        self._column.addStretch()
        scroll = QScrollArea(widgetResizable=True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setWidget(self._list)
        scroll.setFixedWidth(122)
        scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        body = QWidget()
        row = QHBoxLayout(body)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addWidget(scroll)
        row.addWidget(self.curves, 1)
        self.pages = QStackedWidget()
        self.pages.addWidget(Empty("graph", "Nothing moves here yet", "Select a clip or an effect. In the Inspector, press the ◆ beside a setting, move the playhead, and change the setting."))
        self.pages.addWidget(body)
        self.body.setContentsMargins(10, 6, 8, 8)
        self.body.setSpacing(4)
        self.body.addLayout(top)
        self.body.addWidget(self.pages, 1)
        commands.setting_changed.connect(lambda: self.refresh(commands.setting))

    @property
    def moves(self) -> bool:
        """The selected thing has a setting with two marks."""
        settings = marks.settings_of(self._do.plan, self._do.target) if self._do.target else None
        return settings is not None and any(len(c.marks) > 1 for c in settings.curves)

    @property
    def count(self) -> int:
        """How many marks the selected thing has."""
        settings = marks.settings_of(self._do.plan, self._do.target) if self._do.target else None
        return sum(len(c.marks) for c in settings.curves) if settings is not None else 0

    def refresh(self, wanted: str = "") -> None:
        """The plan or the selection changed."""
        do = self._do
        target = do.target
        settings = marks.settings_of(do.plan, target) if target else None
        reach = marks.reach_of(do.plan, target, do.order) if settings is not None else None
        there = [c.name for c in settings.curves] if settings is not None else []
        if reach is None or not there:
            self.pages.setCurrentIndex(0)
            self.title.setText("Graph")
            self.curves.target, self.curves.settings = None, None
            self._show_buttons()
            return
        same = self.curves.target == target and self.curves.name in there
        name = wanted if wanted in there else self.curves.name if same else do.setting if do.setting in there else max(settings.curves, key=lambda c: len(c.marks)).name
        self.pages.setCurrentIndex(1)
        self._show_names(settings, there, name)
        self.curves.show(target, settings, name, reach, marks.time_at(do.plan, target, do.playhead, do.order) or 0.0)

    def _show_names(self, settings: Moving, there: list[str], chosen: str) -> None:
        for name in [n for n in self._rows if n not in there]:
            button = self._rows.pop(name)
            self._column.removeWidget(button)
            button.setParent(None)
        for place, name in enumerate(there):
            if name not in self._rows:
                button = self._rows[name] = Button()
                button.setProperty("flat", False)
                button.setProperty("row", True)
                button.setCheckable(True)
                button.clicked.connect(lambda _=False, n=name: self.refresh(n))
                self._column.insertWidget(place, button)
            button, text = self._rows[name], naming.shown(settings, name).name
            button.setText(button.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, 92))
            button.setToolTip(f"{text}: {len(settings.curves[place].marks)} marks")
            button.setAccessibleName(text)
            button.setChecked(name == chosen)
        self.title.setText(naming.shown(settings, chosen).name)

    def set_playhead(self) -> None:
        if self.isVisible() and self.curves.target is not None:
            at = marks.time_at(self._do.plan, self.curves.target, self._do.playhead, self._do.order)
            if at is not None:
                self.curves.set_now(at)

    def _show_buttons(self) -> None:
        there = self.curves.target is not None and self.curves.curve is not None
        for button in (self.before, self.after, self.put, self.bend, self.fit):
            button.setEnabled(there)
        self.trash.setEnabled(there and self.curves.chosen is not None)

    def _step(self, way: int) -> None:
        target = self.curves.target
        self._do.step_mark([target.edit], way, self.curves.name, target.node)

    def _put(self) -> None:
        target = self.curves.target
        self._do.toggle_mark([target.edit], self.curves.name, target.node)

    def _fill_bends(self) -> None:
        self.bend_menu.clear()
        for action in self.curves.menu().actions():
            self.bend_menu.addAction(action)

    def _fill_more(self) -> None:
        self.more_menu.clear()
        target = self._do.target
        settings = marks.settings_of(self._do.plan, target) if target else None
        if settings is None:
            return
        there = {c.name for c in settings.curves}
        for name in movable(self._do.plan, target):
            if name not in there:
                self.more_menu.addAction(naming.shown(settings, name).name).triggered.connect(lambda _=False, n=name: self._do.toggle_mark([target.edit], n, target.node))


def movable(plan, target: Target) -> list[str]:
    """What the selected thing can change over time."""
    settings = marks.settings_of(plan, target)
    if isinstance(settings, NodeSettings):
        from ..fusion.kinds import moves

        whole = marks.settings_of(plan, Target(target.edit))
        return moves(whole.comp.node(target.node))
    return naming.can_move(settings) if settings is not None else []
