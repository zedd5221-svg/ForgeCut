"""One setting in the Inspector: a name, a slider, the exact value, and a button that resets it.
A setting that can change over time also has a button for its marks."""

import math

from PySide6.QtCore import QPointF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QDoubleSpinBox, QHBoxLayout, QMenu, QSizePolicy, QVBoxLayout, QWidget

from . import theme
from .icons import icon
from .subtitles import Slide
from .widgets import Button, OneLine, label

STEPS = 1000


class NumberBox(QDoubleSpinBox):
    def __init__(self, name: str, low: float, high: float, decimals: int, unit: str, step: float):
        super().__init__(decimals=decimals, minimum=low, maximum=high, singleStep=step, suffix=unit)
        self.setAccessibleName(name)
        self.setKeyboardTracking(False)
        self.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)
        self.setFixedWidth(74)
        self.setAlignment(Qt.AlignmentFlag.AlignRight)

    def wheelEvent(self, event):
        event.ignore()


def diamond(painter: QPainter, x: float, y: float, half: float, edge: QColor, inside: QColor | None = None) -> None:
    """The sign of a mark, everywhere in the window."""
    painter.setPen(QPen(edge, 1.4))
    painter.setBrush(inside if inside is not None else Qt.BrushStyle.NoBrush)
    painter.drawPolygon(QPolygonF([QPointF(x, y - half), QPointF(x + half, y), QPointF(x, y + half), QPointF(x - half, y)]))


class MarkButton(Button):
    """Hollow: no marks. In color: it changes over time. Filled: there is a mark at the playhead."""

    WIDE = 20

    def __init__(self, name: str):
        super().__init__(tip=" ")
        self.state = "none"  # or "some" and "here"
        self.setProperty("mark", True)
        self.setFixedSize(self.WIDE, 24)
        self.name_it(name)

    def name_it(self, name: str) -> None:
        self._name = name
        self.show_state(self.state)

    def show_state(self, state: str) -> None:
        self.state = state
        what = {"none": "Put a mark. Two marks make it move from one value to the other", "some": "Put a mark here", "here": "Take this mark away"}[state]
        self.setToolTip(f"{what}. Right-click for more")
        self.setAccessibleName(f"{self._name}: {what.split('.')[0].lower()}")
        self.update()

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color = QColor(theme.MUTED if self.state == "none" else theme.ACCENT)
        if self.state == "none" and not self.underMouse():
            color = color.darker(125)
        middle = self.rect().center()
        diamond(painter, middle.x() + 0.5, middle.y() + 0.5, 4.6, color, color if self.state == "here" else None)


class Field(QWidget):
    """`show_as` is what one unit of the setting is in the box: 100 for percent. `near` and `far` are the ends of
    the slider, when they are closer than what the box allows. A `log` slider has half and double at the same distance."""

    changed = Signal(float)
    marked = Signal()  # put a mark at the playhead, or take it away
    asked = Signal(str)  # "before", "after", "clear" or "graph", about its marks

    def __init__(self, name: str, low: float, high: float, normal: float, show_as: float = 1, unit: str = "", decimals: int = 0, near: float | None = None,
                 far: float | None = None, log: bool = False, tip: str = "", long_name: bool = False):  # fmt: skip
        super().__init__()
        self.name, self.normal, self._show_as, self._log = name, normal, show_as, log
        self._near, self._far = low if near is None else near, high if far is None else far
        self._showing = False
        self.slide = Slide(name, 0, STEPS)
        self.box = NumberBox(name, low * show_as, high * show_as, decimals, unit, 10**-decimals * (5 if decimals == 0 else 1))
        self.slide.valueChanged.connect(self._slid)
        self.box.valueChanged.connect(lambda value: self._say(value / self._show_as))
        self.reset = Button(icon_name="reset", tip=f"Reset {name.lower()}")
        self.reset.setIcon(icon("reset", theme.MUTED))
        self.reset.setIconSize(QSize(16, 16))
        self.reset.setProperty("small", True)
        self.reset.clicked.connect(lambda: self._say(self.normal))
        self._text = text = OneLine("muted", Qt.TextElideMode.ElideRight)
        text.setText(name)
        text.setFixedWidth(116 if long_name else 84)
        text.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        if long_name:
            self.box.setFixedWidth(66)
        if tip:
            text.setToolTip(tip)
            self.slide.setToolTip(tip)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        for part in (text, self.slide, self.box, self.reset):
            row.addWidget(part, 1 if part is self.slide else 0)
        self.mark: MarkButton | None = None

    def can_have_marks(self) -> None:
        """It gets the button for them."""
        self.mark = MarkButton(self.name)
        self.mark.clicked.connect(self.marked)
        self.mark.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.mark.customContextMenuRequested.connect(lambda at: self.marks_menu().exec(self.mark.mapToGlobal(at)))
        self.layout().setSpacing(5)
        self.layout().addWidget(self.mark)

    def leave_room(self) -> None:
        """As wide as the others, that can have marks."""
        self.layout().setSpacing(5)
        self.layout().addSpacing(MarkButton.WIDE)

    def marks_menu(self) -> QMenu:
        menu, some = QMenu(self), self.mark.state != "none"
        for text, what in (("Go to the mark before", "before"), ("Go to the next mark", "after"), ("Show it in the graph", "graph"), ("Take all marks away", "clear")):
            action = menu.addAction(text)
            action.setEnabled(some)
            action.triggered.connect(lambda _=False, w=what: self.asked.emit(w))
        return menu

    def show_marks(self, state: str) -> None:
        if self.mark and self.mark.state != state:
            self.mark.show_state(state)

    def _place(self, value: float) -> int:
        value = min(max(value, self._near), self._far)
        if self._log:
            return round(math.log(value / self._near) / math.log(self._far / self._near) * STEPS)
        return round((value - self._near) / (self._far - self._near) * STEPS)

    def _slid(self, place: int) -> None:
        if self._showing:
            return
        share = place / STEPS
        value = self._near * (self._far / self._near) ** share if self._log else self._near + (self._far - self._near) * share
        if abs(place - self._place(self.normal)) <= 12:  # it sticks a little to the normal value
            value = self.normal
        shown = round(value * self._show_as, self.box.decimals())
        self._say(shown / self._show_as)

    def _say(self, value: float) -> None:
        if not self._showing:
            self.show_value(value)
            self.changed.emit(value)

    def rename(self, name: str, normal: float) -> None:
        """The same slider for something else."""
        self.normal = normal
        if name != self.name:
            self.name = name
            self._text.setText(name)
            self.slide.setAccessibleName(name)
            self.box.setAccessibleName(name)
            self.reset.setToolTip(f"Reset {name.lower()}")
            self.reset.setAccessibleName(f"Reset {name.lower()}")
            if self.mark:
                self.mark.name_it(name)

    def set_range(self, low: float, high: float, near: float, far: float, log: bool, show_as: float, unit: str, decimals: int) -> None:
        """The same slider for a setting with other limits."""
        self._near, self._far, self._log, self._show_as, self._showing = near, far, log, show_as, True
        self.box.setDecimals(decimals)
        self.box.setRange(low * show_as, high * show_as)
        self.box.setSuffix(unit)
        self._showing = False

    def set_far(self, far: float) -> None:
        self._far = far
        self.box.setMaximum(far * self._show_as)

    def show_value(self, value: float) -> None:
        self._showing = True
        if not self.slide.isSliderDown():
            self.slide.setValue(self._place(value))
        self.box.setValue(value * self._show_as)
        self.reset.setEnabled(abs(value - self.normal) > 1e-6)
        self._showing = False


class Section(QWidget):
    """A title with settings under it."""

    def __init__(self, title: str, *parts: QWidget):
        super().__init__()
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        head = label(title, "cardTitle")
        column.addWidget(head)
        for part in parts:
            column.addWidget(part)
