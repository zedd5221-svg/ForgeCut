"""The Subtitles tab: how the subtitles look."""

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPainter
from PySide6.QtWidgets import QColorDialog, QComboBox, QFormLayout, QHBoxLayout, QScrollArea, QSlider, QStackedWidget, QVBoxLayout, QWidget

from ..captions.look import STYLES, look_for, look_of, style_of
from ..plan.schema import CaptionSettings, EditPlan, Format
from . import theme
from .widgets import Button, Empty, label


class ColorButton(Button):
    picked = Signal(str)

    def __init__(self, name: str):
        super().__init__(tip=name)
        self._name, self._color = name, "#FFFFFF"
        self.setProperty("flat", False)
        self.setFixedWidth(52)
        self.clicked.connect(self._choose)

    def set_color(self, color: str) -> None:
        self._color = color
        self.setAccessibleName(f"{self._name}: {color}")
        self.setToolTip(f"{self._name}: {color}")
        self.update()

    def _choose(self) -> None:
        color = QColorDialog.getColor(QColor(self._color), self, self._name)
        if color.isValid():
            self.set_color(color.name().upper())
            self.picked.emit(self._color)

    def paintEvent(self, event):
        super().paintEvent(event)
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QColor(theme.BORDER_STRONG))
        painter.setBrush(QColor(self._color) if self.isEnabled() else QColor(theme.RAISED))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(8.5, 8.5, -8.5, -8.5), 3, 3)


class Slide(QSlider):
    """The mouse wheel scrolls the page, and doesn't change a setting by accident."""

    def __init__(self, name: str, low: int, high: int):
        super().__init__(Qt.Orientation.Horizontal, minimum=low, maximum=high)
        self.setAccessibleName(name)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)

    def wheelEvent(self, event):
        event.ignore()


class Choice(QComboBox):
    def __init__(self, name: str):
        super().__init__()
        self.setAccessibleName(name)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)

    def wheelEvent(self, event):
        event.ignore()


class Look(QWidget):
    changed = Signal(dict, str)  # the new settings, and what kind of change it is

    def __init__(self):
        super().__init__()
        self._vertical = False
        self._showing = False  # while settings are put in, nothing was changed by the user
        self.style_box = Choice("Style")
        for style in STYLES:
            self.style_box.addItem(style.name, style.id)
        self.font_box = Choice("Font")
        self.font_box.setMaxVisibleItems(14)
        for family in QFontDatabase.families():
            if QFontDatabase.isSmoothlyScalable(family) and not QFontDatabase.isPrivateFamily(family):
                self.font_box.addItem(family)
                self.font_box.setItemData(self.font_box.count() - 1, QFont(family), Qt.ItemDataRole.FontRole)
        self.font_box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.size_bar = Slide("Size", 20, 160)  # thousandths of the video height
        self.up_down = Slide("Up and down", 5, 95)  # percent
        self.left_right = Slide("Left and right", 5, 95)
        self.colors = {"color": ColorButton("Text color"), "highlight": ColorButton("Spoken word"), "outline": ColorButton("Outline")}
        colors = QHBoxLayout()
        colors.setSpacing(6)
        for name, button in self.colors.items():
            button.picked.connect(lambda color, n=name: self._say({n: color}, n))
            colors.addWidget(button)
        colors.addStretch()
        reset = Button("Back to the style's own look")
        reset.clicked.connect(lambda: self._say(look_for(self.style_box.currentData(), self._vertical), "reset"))

        self.style_box.currentIndexChanged.connect(lambda _: self._say(look_for(self.style_box.currentData(), self._vertical), "style"))
        self.font_box.currentTextChanged.connect(lambda family: self._say({"font": family}, "font"))
        self.size_bar.valueChanged.connect(lambda value: self._say({"size": value / 1000}, "size"))
        self.up_down.valueChanged.connect(lambda value: self._say({"y": value / 100}, "y"))
        self.left_right.valueChanged.connect(lambda value: self._say({"x": value / 100}, "x"))

        form = QFormLayout(self)
        form.setContentsMargins(4, 8, 4, 4)
        form.setHorizontalSpacing(14)
        form.setVerticalSpacing(8)
        rows = (("Style", self.style_box), ("Font", self.font_box), ("Size", self.size_bar), ("Colors", colors), ("Up, down", self.up_down), ("Left, right", self.left_right))
        for name, part in rows:
            form.addRow(label(name, "muted"), part)
        form.addRow(label(), reset)

    def show_look(self, settings: CaptionSettings, vertical: bool) -> None:
        self._showing, self._vertical = True, vertical
        look = look_of(settings)
        self.style_box.setCurrentIndex(self.style_box.findData(look["style"]))
        if self.font_box.findText(look["font"]) < 0:  # made on another PC
            self.font_box.addItem(look["font"])
        self.font_box.setCurrentText(look["font"])
        for bar, value in ((self.size_bar, look["size"] * 1000), (self.up_down, look["y"] * 100), (self.left_right, look["x"] * 100)):
            if not bar.isSliderDown():
                bar.setValue(round(value))
        for name, button in self.colors.items():
            button.set_color(look[name])
        self.colors["highlight"].setEnabled(style_of(look["style"]).marks_word)
        self._showing = False

    def _say(self, changes: dict, kind: str) -> None:
        if not self._showing:
            self.changed.emit(changes, f"look {kind}")


class SubtitlesPanel(QStackedWidget):
    look_changed = Signal(dict, str)

    def __init__(self):
        super().__init__()
        self.look = Look()
        self.look.changed.connect(self.look_changed)
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 0, 0, 0)
        column.addWidget(self.look)
        column.addStretch()
        scroll = QScrollArea(widgetResizable=True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        scroll.setWidget(page)
        self.addWidget(Empty("words", "No subtitles yet", "Press Auto Edit to make them from the speech in your video."))
        self.addWidget(scroll)

    def sizeHint(self):
        return QSize(300, 400)

    def show_plan(self, plan: EditPlan, shape: Format) -> None:
        first = next((layer for layer in plan.layers if layer.type == "caption"), None)
        if first:
            self.look.show_look(first.settings, shape.height > shape.width)
        self.setCurrentIndex(1 if first else 0)
