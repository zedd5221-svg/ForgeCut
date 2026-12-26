"""The Subtitles tab: the text and timing of every subtitle, and how they look."""

import re
from functools import lru_cache

from PySide6.QtCore import QRectF, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontDatabase, QPainter, QStandardItem, QStandardItemModel, QTextCursor, QValidator
from PySide6.QtWidgets import (
    QApplication, QButtonGroup, QColorDialog, QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLineEdit, QPlainTextEdit, QScrollArea, QSlider, QStackedWidget,
    QVBoxLayout, QWidget,
)

from ..captions.look import STYLES, look_for, look_of, style_of
from ..captions.edits import SHORTEST_LINE
from ..captions.shown import Shown, shown_captions
from ..plan.schema import CaptionSettings, EditPlan, Format
from ..plan.timing import Arrangement
from . import theme
from .analysis import TimeList
from .commands import Commands
from .widgets import Button, Empty, clock, label


class ColorButton(Button):
    picked = Signal(str)

    def __init__(self, name: str):
        super().__init__(tip=name)
        self._name, self._color = name, "#FFFFFF"
        self.setProperty("flat", False)
        self.setFixedWidth(52)
        self.clicked.connect(self._choose)

    def set_name(self, name: str) -> None:
        self._name = name
        self.set_color(self._color)

    @property
    def color(self) -> str:
        return self._color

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


@lru_cache(maxsize=1)
def _all_fonts() -> QStandardItemModel:
    """One list for all boxes: with hundreds of fonts, each of its own would take long."""
    fonts = QStandardItemModel(QApplication.instance())
    for family in QFontDatabase.families():
        if QFontDatabase.isSmoothlyScalable(family) and not QFontDatabase.isPrivateFamily(family):
            one = QStandardItem(family)
            one.setFont(QFont(family))
            fonts.appendRow(one)
    return fonts


class FontBox(Choice):
    def __init__(self, name: str = "Font"):
        super().__init__(name)
        self.setMaxVisibleItems(14)
        self.setModel(_all_fonts())
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)

    def show_font(self, family: str) -> None:
        if self.findText(family) < 0:  # it is not on this PC
            self.addItem(family)
        self.setCurrentText(family)


class Look(QWidget):
    changed = Signal(dict, str)  # the new settings, and what kind of change it is

    def __init__(self):
        super().__init__()
        self._vertical = False
        self._showing = False  # while settings are put in, nothing was changed by the user
        self.style_box = Choice("Style")
        for style in STYLES:
            self.style_box.addItem(style.name, style.id)
        self.font_box = FontBox()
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
        self.font_box.show_font(look["font"])
        for bar, value in ((self.size_bar, look["size"] * 1000), (self.up_down, look["y"] * 100), (self.left_right, look["x"] * 100)):
            if not bar.isSliderDown():
                bar.setValue(round(value))
        for name, button in self.colors.items():
            button.set_color(look[name])
        style = style_of(look["style"])
        self.colors["highlight"].setEnabled(style.marks_word or style.marks_strong)
        self.colors["highlight"].set_name("Spoken word" if style.marks_word or not style.marks_strong else "Important words")
        self._showing = False

    def _say(self, changes: dict, kind: str) -> None:
        if not self._showing:
            self.changed.emit(changes, f"look {kind}")


class TimeBox(QDoubleSpinBox):
    """Seconds, written like a clock: 1:02.50"""

    def __init__(self, name: str):
        super().__init__(decimals=3, maximum=360000, singleStep=0.1)
        self.setAccessibleName(name)
        self.setToolTip(name)
        self.setKeyboardTracking(False)
        self.setButtonSymbols(QDoubleSpinBox.ButtonSymbols.NoButtons)
        self.setFocusPolicy(Qt.FocusPolicy.ClickFocus)

    def textFromValue(self, value: float) -> str:
        return clock(value + 0.005)

    def valueFromText(self, text: str) -> float:
        total = 0.0
        for part in text.strip().replace(",", ".").split(":"):
            total = total * 60 + float(part or 0)
        return total

    def validate(self, text: str, at: int):
        good = re.fullmatch(r"\s*(\d+:){0,2}\d*([.,]\d*)?\s*", text)
        return QValidator.State.Acceptable if good else QValidator.State.Invalid, text, at

    def wheelEvent(self, event):
        event.ignore()


class TextBox(QPlainTextEdit):
    """The words of one subtitle. Enter goes to the next one."""

    next_wanted = Signal()

    def __init__(self):
        super().__init__()
        self.setAccessibleName("Text of the subtitle")
        self.setPlaceholderText("Click a subtitle to change it")
        self.setTabChangesFocus(True)
        self.setFixedHeight(62)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.next_wanted.emit()
        else:
            super().keyPressEvent(event)

    def insertFromMimeData(self, source):
        self.insertPlainText(" ".join(source.text().split()))


class LineBox(QWidget):
    """The text and the times of one subtitle, to change them."""

    next_wanted = Signal()

    def __init__(self, commands: Commands):
        super().__init__()
        self._do = commands
        self.line: Shown | None = None
        self._base: tuple[EditPlan, tuple[str, ...]] | None = None  # the plan before the user began to type
        self._last: EditPlan | None = None  # the plan after it. The agents may have changed it since then
        self._typing = self._showing = False
        self.text = TextBox()
        self.text.textChanged.connect(self._typed)
        self.text.next_wanted.connect(self.next_wanted)
        self.start, self.end = TimeBox("Start"), TimeBox("End")
        for box in (self.start, self.end):
            box.valueChanged.connect(lambda _, box=box: self._retimed(box))
        times = QHBoxLayout()
        times.setSpacing(6)
        times.addWidget(self.start, 1)
        times.addWidget(label("to", "muted"))
        times.addWidget(self.end, 1)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        column.addWidget(self.text)
        column.addLayout(times)

    def show_line(self, line: Shown | None) -> None:
        self.line = line
        locked = self._do.plan.tracks.subtitles.locked
        for part in (self.text, self.start, self.end):
            part.setEnabled(line is not None and not locked)
        self._showing = True
        self.start.setValue(line.start if line else 0)
        self.end.setValue(line.end if line else 0)
        if not self._typing:
            self._base = (self._do.plan, line.ids) if line else None
            self._last = self._do.plan
            if self.text.toPlainText() != (line.text if line else ""):
                self.text.setPlainText(line.text if line else "")
                self.text.moveCursor(QTextCursor.MoveOperation.End)
        self._showing = False

    def _typed(self) -> None:
        """Always worked out from the plan before the typing, so half-typed words don't disturb the times."""
        if self._showing or self._base is None:
            return
        self._typing = True
        if self._do.plan is not self._last:
            self._base = (self._do.plan, self._base[1])
        plan, ids = self._base
        self._do.type_text(plan, ids, self.text.toPlainText())
        self._last = self._do.plan
        self._typing = False

    def _retimed(self, box: TimeBox) -> None:
        if not self._showing and self.line:
            start, end, length = self.start.value(), self.end.value(), self.line.end - self.line.start
            if end - start < SHORTEST_LINE:  # a start after the end: the whole subtitle goes there
                start, end = (start, start + length) if box is self.start else (end - length, end)
            self._do.set_times(self.line.ids, start, end)
            self.show_line(self.line)  # what was possible


class Lines(QWidget):
    """The list of subtitles, and what can be done with the one that is selected."""

    def __init__(self, commands: Commands):
        super().__init__()
        self._do = commands
        self.lines: list[Shown] = []
        self.list = TimeList()
        self.list.jump.connect(lambda _: self._open(self.list.currentIndex().row()))
        self.box = LineBox(commands)
        self.box.next_wanted.connect(lambda: self._open(self.number + 1))
        self.text, self.start, self.end = self.box.text, self.box.start, self.box.end
        self.buttons = {}
        row = QHBoxLayout()
        row.setSpacing(6)
        for name, tip, what in (
            ("Split", "Split at the playhead, or in the middle", lambda: self._do.split_line(self.current.ids, self._do.playhead)),
            ("Merge", "Make one subtitle of this one and the next", lambda: self._do.merge_line(self.current.ids)),
            ("Add", "Add a subtitle at the playhead", self._do.add_line),
            ("Delete", "Delete this subtitle (Del)", self._do.delete),
        ):
            button = self.buttons[name] = Button(name, tip=tip)
            button.setProperty("segment", True)
            button.clicked.connect(lambda _=False, do=what: do())
            row.addWidget(button, 1)

        self.find, self.replace = QLineEdit(), QLineEdit()
        self.find.setPlaceholderText("Find")
        self.replace.setPlaceholderText("Replace with")
        self.find.setAccessibleName("Find")
        self.replace.setAccessibleName("Replace with")
        self.find.textChanged.connect(lambda text: self._replace_button.setEnabled(bool(text.strip())))
        self.replace.returnPressed.connect(self._replace_all)
        self._replace_button = Button("Replace all", tip="Everywhere in this video. Only whole words are replaced.")
        self._replace_button.setEnabled(False)
        self._replace_button.clicked.connect(self._replace_all)
        self._count = label(name="hint")
        fields = QHBoxLayout()
        fields.setSpacing(6)
        fields.addWidget(self.find, 1)
        fields.addWidget(self.replace, 1)
        under = QHBoxLayout()
        under.addWidget(self._count, 1)
        under.addWidget(self._replace_button)

        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        column.addWidget(self.list, 1)
        column.addWidget(self.box)
        column.addLayout(row)
        column.addSpacing(4)
        column.addLayout(fields)
        column.addLayout(under)

    @property
    def number(self) -> int:
        """The place in the list of the selected subtitle, or -1."""
        chosen = self._do.editor.selected
        return next((n for n, line in enumerate(self.lines) if chosen & set(line.ids)), -1)

    @property
    def current(self) -> Shown | None:
        return self.lines[self.number] if self.number >= 0 else None

    def show_lines(self, lines: list[Shown]) -> None:
        bar = self.list.verticalScrollBar()
        place = bar.value()
        self.lines = lines
        self.list.rows.change([(line.start, line.text) for line in lines])
        bar.setValue(place)
        self.show_selected()

    def show_selected(self) -> None:
        number, line = self.number, self.current
        if number >= 0:
            index = self.list.rows.index(number)
            self.list.setCurrentIndex(index)
            self.list.scrollTo(index)
        else:
            self.list.clearSelection()
        locked = self._do.plan.tracks.subtitles.locked
        for name in ("Split", "Merge", "Delete"):
            self.buttons[name].setEnabled(line is not None and not locked)
        self.buttons["Add"].setEnabled(not locked)
        self.box.show_line(line)

    def _open(self, number: int) -> None:
        if 0 <= number < len(self.lines):
            self._do.editor.select(self.lines[number].ids)
            self._do.show_line(self.lines[number])

    def fix(self) -> None:
        self.text.setFocus()
        self.text.selectAll()

    def _replace_all(self) -> None:
        if self.find.text().strip():
            count = self._do.replace_text(self.find.text(), self.replace.text())
            self._count.setText("Not found" if not count else "1 replaced" if count == 1 else f"{count} replaced")


class SubtitlesPanel(QStackedWidget):
    def __init__(self, commands: Commands, words):
        """`words` gives the spoken words of a media file, for the transcript."""
        from .transcript import Transcript

        super().__init__()
        self._do = commands
        self.lines = Lines(commands)
        self.look = Look()
        self.look.changed.connect(self._restyle)
        self.scope = QButtonGroup(self)
        scope = QHBoxLayout()
        scope.setSpacing(6)
        for number, (name, tip) in enumerate((("All subtitles", "Change how all of them look"), ("Only this one", "Change only the selected subtitle"))):
            button = Button(name, tip=tip)
            button.setCheckable(True)
            button.setProperty("segment", True)
            self.scope.addButton(button, number)
            scope.addWidget(button, 1)
        self.scope.button(0).setChecked(True)
        self.scope.idClicked.connect(lambda _: self._show_look())
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 2, 0, 0)
        column.addLayout(scope)
        column.addWidget(self.look)
        column.addStretch()
        scroll = QScrollArea(widgetResizable=True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        scroll.setWidget(page)

        self.views = QStackedWidget()
        self.transcript = Transcript(commands, words)
        self.views.addWidget(self.lines)
        self.views.addWidget(self.transcript)
        self.views.addWidget(scroll)
        self.segments = QButtonGroup(self)
        row = QHBoxLayout()
        row.setSpacing(6)
        for number, name in enumerate(("Text", "Transcript", "Look")):
            button = Button(name)
            button.setCheckable(True)
            button.setProperty("segment", True)
            self.segments.addButton(button, number)
            row.addWidget(button, 1)
        self._first = Button("Add a subtitle", "add")
        self._first.clicked.connect(commands.add_line)
        self.none = Empty("words", "No subtitles yet", "Press Auto Edit to make them from the speech in your video, or add them yourself.", self._first)
        self.views.addWidget(self.none)
        self.segments.idToggled.connect(lambda _, on: self._show_view() if on else None)
        self.segments.button(0).setChecked(True)
        main = QWidget()
        inside = QVBoxLayout(main)
        inside.setContentsMargins(0, 10, 0, 0)
        inside.setSpacing(8)
        inside.addLayout(row)
        inside.addWidget(self.views, 1)

        self.addWidget(Empty("words", "No subtitles yet", "Import a video first."))
        self.addWidget(main)
        commands.editor.selection_changed.connect(self.show_selection)

    def show_plan(self, plan: EditPlan, shape: Format) -> None:
        self._vertical = shape.height > shape.width
        lines = shown_captions(Arrangement(plan), all_tracks=True)
        self.lines.show_lines(lines)
        self._any = any(layer.type == "caption" for layer in plan.layers)
        self.setCurrentIndex(1 if plan.video else 0)
        self.transcript.refresh()
        self._show_view()
        self._show_look()

    _any = False

    def _show_view(self) -> None:
        """The transcript is there without subtitles too."""
        number = self.segments.checkedId()
        self.views.setCurrentIndex(number if self._any or number == 1 else self.views.indexOf(self.none))

    def show_selection(self) -> None:
        self.lines.show_selected()
        self._show_look()

    def _show_look(self) -> None:
        line = self.lines.current
        self.scope.button(1).setEnabled(line is not None)
        if line is None:
            self.scope.button(0).setChecked(True)
        one = line if self.scope.checkedId() == 1 else None
        settings = one.settings if one else next((layer.settings for layer in self._do.plan.layers if layer.type == "caption"), None)
        if settings:
            self.look.show_look(settings, self._vertical)

    def _restyle(self, changes: dict, kind: str) -> None:
        one = self.lines.current if self.scope.checkedId() == 1 else None
        self._do.restyle(changes, f"{kind} {one.ids[0]}" if one else kind, one.ids if one else None)

    def fix_text(self) -> None:
        self.segments.button(0).setChecked(True)
        self.lines.fix()

    def follow(self, seconds: float) -> None:
        self.transcript.follow(seconds)
        if self.isVisible() and self.views.currentIndex() == 0:
            now = next((n for n, line in enumerate(self.lines.lines) if line.start <= seconds + 0.02 < line.end), -1)
            if now != self.lines.list.rows.playing:
                self.lines.list.rows.set_playing(now)
                if now >= 0 and not self.lines.list.underMouse() and not self.lines.text.hasFocus():
                    self.lines.list.scrollTo(self.lines.list.rows.index(now))
