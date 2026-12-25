"""One setting in the Inspector: a name, a slider, the exact value, and a button that resets it."""

import math

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtWidgets import QDoubleSpinBox, QHBoxLayout, QVBoxLayout, QWidget

from . import theme
from .icons import icon
from .subtitles import Slide
from .widgets import Button, label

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


class Field(QWidget):
    """`show_as` is what one unit of the setting is in the box: 100 for percent. `near` and `far` are the ends of
    the slider, when they are closer than what the box allows. A `log` slider has half and double at the same distance."""

    changed = Signal(float)

    def __init__(self, name: str, low: float, high: float, normal: float, show_as: float = 1, unit: str = "", decimals: int = 0, near: float | None = None,
                 far: float | None = None, log: bool = False, tip: str = ""):  # fmt: skip
        super().__init__()
        self.name, self.normal, self._show_as, self._log = name, normal, show_as, log
        self._near, self._far = low if near is None else near, high if far is None else far
        self._showing = False
        self.slide = Slide(name, 0, STEPS)
        self.box = NumberBox(name, low * show_as, high * show_as, decimals, unit, 10**-decimals * (5 if decimals == 0 else 1))
        self.slide.valueChanged.connect(self._slid)
        self.box.valueChanged.connect(lambda value: self._say(value / show_as))
        self.reset = Button(icon_name="reset", tip=f"Reset {name.lower()}")
        self.reset.setIcon(icon("reset", theme.MUTED))
        self.reset.setIconSize(QSize(16, 16))
        self.reset.setProperty("small", True)
        self.reset.clicked.connect(lambda: self._say(normal))
        text = label(name, "muted")
        text.setFixedWidth(84)
        if tip:
            text.setToolTip(tip)
            self.slide.setToolTip(tip)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        for part in (text, self.slide, self.box, self.reset):
            row.addWidget(part, 1 if part is self.slide else 0)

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
