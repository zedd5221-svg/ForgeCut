"""The settings of one effect or transition. The browser and the Inspector use the same ones, and only what the
effect really uses is shown, with the names from `fx/`."""

from collections.abc import Callable

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import QComboBox, QHBoxLayout, QLineEdit, QPlainTextEdit, QVBoxLayout, QWidget

from ..fx.blend import NAMES as BLENDS
from ..fx.kinds import CHOICES, LABELS, SLIDERS
from ..fx.shapes import closest
from ..fx.store import What, kinds, normal
from ..plan.schema import EffectSettings
from ..project.model import MediaItem
from .fields import Field
from .shapes import shape_icon
from .subtitles import Choice, ColorButton, FontBox
from .widgets import Button, OneLine, label

PERCENT = dict(show_as=100, unit=" %")
WHERE = {"all": "On the whole picture", "person": "Only on the person", "behind": "Only behind the person"}
WAYS = {"left": "To the left", "right": "To the right", "up": "Up", "down": "Down"}
EDGES = {"black": "Black around it", "blur": "Blurred picture around it", "mirror": "Mirrored picture around it", "stretch": "Stretched edges around it"}
FADES = ("fade_in", "fade_out")
OWN = ("text", "media_id")  # what the user wrote and chose: "Normal settings" leaves it
MOST_TEXT = next(m.max_length for m in EffectSettings.model_fields["text"].metadata if hasattr(m, "max_length"))
# The lowest and the highest value, the ends of the slider, whether half and double are at the same distance, and how it is shown
SHARE = (0, 1, 0, 1, False, 100, " %", 0)
RANGES = {
    "angle": (-180, 180, -180, 180, False, 1, "°", 1),
    "tilt_x": (-85, 85, -60, 60, False, 1, "°", 1),
    "tilt_y": (-85, 85, -60, 60, False, 1, "°", 1),
    "turn_x": (-3600, 3600, -180, 180, False, 1, "°", 1),
    "turn_y": (-3600, 3600, -180, 180, False, 1, "°", 1),
    "zoom": (0.05, 20, 0.25, 4, True, 100, " %", 0),
    "move_x": (-3, 3, -1, 1, False, 100, " %", 1),
    "move_y": (-3, 3, -1, 1, False, 100, " %", 1),
}
FAR = 3600
KIND_RANGES = {  # of one kind only
    "shape": {
        "angle": (-FAR, FAR, -180, 180, False, 1, "°", 1),
        "wide": (0, 6, 0, 2, False, 100, " %", 1),
        "high": (0, 6, 0, 2, False, 100, " %", 1),
        "count": (3, 24, 3, 12, False, 1, "", 0),
        "border": (0, 0.5, 0, 0.1, False, 100, " %", 1),
        "shift": (-50, 50, -1, 1, False, 100, " %", 0),
        "move_x": (-3, 3, -0.6, 0.6, False, 100, " %", 1),
        "move_y": (-3, 3, -0.6, 0.6, False, 100, " %", 1),
    }
}
SHAPED = ("shape", "becomes", "morph", "wide", "high", "path", "closed", "curves", "move_x", "move_y", "zoom", "angle")  # what makes a shape this one: "Normal settings" leaves it too
BOX_RANGES = {  # of a box in a Fusion effect
    "angle": RANGES["angle"],
    "x": RANGES["move_x"],
    "y": RANGES["move_y"],
    "zoom": (0.02, 20, 0.1, 4, True, 100, " %", 0),
    "wide": (0, 3, 0, 1.5, False, 100, " %", 0),
    "high": (0, 3, 0, 1.5, False, 100, " %", 0),
    "size": (0.01, 2, 0.02, 0.8, False, 100, " %", 1),
    "volume": (0, 4, 0, 2, False, 100, " %", 0),
    "delay": (0, 3600, 0, 5, False, 1, " s", 2),
    "source_start": (0, 86400, 0, 60, False, 1, " s", 1),
    "fade_in": (0, 60, 0, 3, False, 1, " s", 1),
    "fade_out": (0, 60, 0, 3, False, 1, " s", 1),
}


def slider(name: str, text: str, normal: float = 0.5, ranges: dict[str, tuple] = RANGES) -> Field:
    """For a setting of an effect, or with `BOX_RANGES` of a box in a Fusion effect."""
    made = Field(text, 0, 1, normal, long_name=True)
    made.set_range(*ranges.get(name, SHARE))
    return made


def _line(*parts: QWidget, stretch: int = -1) -> QWidget:
    line = QWidget()
    row = QHBoxLayout(line)
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(6)
    for number, part in enumerate(parts):
        row.addWidget(part, 1 if number == stretch else 0)
    if stretch < 0:
        row.addStretch()
    return line


def blends() -> Choice:
    box = Choice("How it lies on the picture below")
    box.setToolTip("Blend mode: how it comes together with the picture below it")
    for blend, name in BLENDS.items():
        box.addItem(f"Blend: {name[0].lower()}{name[1:]}", blend)
    box.setMaxVisibleItems(12)
    return box


class Knobs(QWidget):
    changed = Signal(dict, str)  # what is new, and a name for the undo step
    file_wanted = Signal(bool)  # the user has to choose a file; True for a 3D model

    def __init__(self, what: What, fades: bool = True, media: Callable[[], dict[str, MediaItem]] = dict, other: bool = True):
        """`media` are the files of the project. Without `other`, a file that isn't there yet is chosen later."""
        super().__init__()
        self._what, self._kind, self._normal, self._media, self._other = what, "", {}, media, other
        self._showing = False
        self.settings: dict = {}
        self._now: dict = {}  # the values at the playhead, of settings that change over time
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        self.text = QLineEdit(maxLength=60)
        self.text.setAccessibleName("Text of the effect")
        self.text.textEdited.connect(lambda text: self._say({"text": text}, "text of the effect"))
        self.lines = QPlainTextEdit()
        self.lines.setFixedHeight(76)
        self.lines.setTabChangesFocus(True)
        self.lines.setAccessibleName("Text of the effect, with several lines")
        self.lines.textChanged.connect(self._written)
        self._hint = OneLine("muted", Qt.TextElideMode.ElideRight)
        self.font_box = FontBox("Font of the effect")
        self.font_box.activated.connect(lambda _: self._say({"font": self.font_box.currentText()}, "font of the effect"))
        self.file = Choice("File in the effect")
        self.file.setMaxVisibleItems(16)
        self.file.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.file.activated.connect(self._file_chosen)
        self._later = label("You can also choose your own file after you added it.", "hint", wrap=True)
        for part in (self.text, self._hint, self.lines, self.font_box, self.file, self._later):
            column.addWidget(part)
        self.choices = {name: Choice(LABELS[name]) for name in CHOICES}
        self.way = self.choices["way"]
        self._choice_names = {name: label(name="muted") for name in CHOICES}
        self._choice_lines = {}
        for name, box in self.choices.items():
            box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            box.setMaxVisibleItems(16)
            box.activated.connect(lambda _, n=name, b=box: self._say({n: b.currentData()}, "direction" if n == "way" and self._what == "transition" else self._called(n)))
            self._choice_lines[name] = _line(self._choice_names[name], box, stretch=1)
            column.addWidget(self._choice_lines[name])
        self.colors = {name: ColorButton(LABELS.get(name, "Color")) for name in ("color", "color2", "color3")}
        self._color_names = {name: label(name="muted") for name in self.colors}
        self._color_lines = {}
        for name, button in self.colors.items():
            button.picked.connect(lambda color, n=name: self._say({n: color}, self._called(n)))
            self._color_lines[name] = _line(self._color_names[name], button, stretch=0)
            column.addWidget(self._color_lines[name])
        names = SLIDERS if what == "effect" else ("strength", "soft")
        self.fields = {name: slider(name, LABELS.get(name, name)) for name in names}
        for name, field in self.fields.items():
            field.changed.connect(lambda value, n=name: self._say({n: value}, self._called(n)))
            column.addWidget(field)
        self._column, self._heads, self._parts = column, {}, ()
        self.edge = Choice("What is seen around the picture")
        for edge, name in EDGES.items():
            self.edge.addItem(name, edge)
        self.edge.activated.connect(lambda _: self._say({"edge": self.edge.currentData()}, "around the picture"))
        column.addWidget(self.edge)
        self.where = Choice("Where the effect is seen")
        for where, name in WHERE.items():
            self.where.addItem(name, where)
        self.where.activated.connect(lambda _: self._say({"where": self.where.currentData()}, "place of the effect"))
        column.addWidget(self.where)
        self.fades = {name: Field(text, 0, 20, 0, unit=" s", decimals=1, far=3, long_name=True) for name, text in zip(FADES, ("Comes in", "Goes away"))} if what == "effect" and fades else {}
        for name, field in self.fades.items():
            field.changed.connect(lambda value, n=name: self._say({n: value}, self._called(n)))
            column.addWidget(field)
        self.opacity: Field | None = None
        if what == "effect" and fades:
            self.opacity = slider("opacity", "How solid", 1)
            self.opacity.changed.connect(lambda value: self._say({"opacity": value}, "how solid"))
            self.blend = blends()
            self.blend.activated.connect(lambda _: self._say({"blend": self.blend.currentData()}, "blend mode"))
            column.addWidget(self.opacity)
            column.addWidget(self.blend)
        self.other = Button("Another pattern", "dice", tip="The same effect, but by chance it looks a little different")
        self.other.clicked.connect(lambda: self._say({"seed": (self.settings.get("seed", 0) + 1) % 10000}, "pattern"))
        self.reset = Button("Normal settings", "reset", tip="All sliders and colors as they are for a new one")
        self.reset.clicked.connect(self._to_normal)
        for button in (self.other, self.reset):
            button.setProperty("segment", True)
        column.addWidget(_line(self.other, self.reset))

    def _arrange(self, parts: tuple[tuple[str, tuple[str, ...]], ...]) -> None:
        """Under headings, when an effect has them, and else in the usual order."""
        if parts == self._parts:
            return
        if not self._parts:
            self._usual = [self._column.itemAt(n).widget() for n in range(self._column.count())]
        for part in (*self._usual, *self._heads.values()):
            self._column.removeWidget(part)
        self._parts, done = parts, set()
        for title, names in parts:
            if title not in self._heads:
                self._heads[title] = label(title, "cardTitle")
                self._heads[title].setContentsMargins(0, 8, 0, 0)
            self._column.addWidget(self._heads[title])
            for part in (self._places(name) for name in names):
                for one in part:
                    self._column.addWidget(one)
                    done.add(one)
        for part in self._usual:
            if part not in done:
                self._column.addWidget(part)

    def _places(self, name: str) -> list[QWidget]:
        """What changes this setting. For a file there are two."""
        if name == "media_id":
            return [self.file, self._later]
        return [({"font": self.font_box, "edge": self.edge} | self._choice_lines | self._color_lines | self.fades | self.sliders)[name]] if name not in FADES or self.fades else []

    def _called(self, name: str) -> str:
        known = kinds(self._what).get(self._kind)
        return known.knobs[name].label.lower() if known and name in known.knobs else name.replace("_", " ")

    @property
    def sliders(self) -> dict[str, Field]:
        return self.fields | ({"opacity": self.opacity} if self.opacity else {})

    def part(self, name: str) -> QWidget:
        """Where this setting is changed."""
        if name == "text":
            return self.lines if self.lines.isVisibleTo(self) else self.text
        if name == "media_id":
            return self.file if self.file.isVisibleTo(self) else self._later
        return ({"font": self.font_box, "edge": self.edge} | self._choice_lines | self._color_lines | self.sliders)[name]

    def show_settings(self, settings: dict, now: dict | None = None) -> None:
        """`now` are other values to show, of settings that change over time."""
        self._showing = True
        kind, self.settings, self._now = settings["kind"], dict(settings), now or {}
        shown_now = settings | self._now
        known = kinds(self._what).get(kind)
        new = kind != self._kind
        if new:
            if self._what == "effect":
                for name in {*KIND_RANGES.get(self._kind, ()), *KIND_RANGES.get(kind, ())}:
                    self.fields[name].set_range(*(KIND_RANGES.get(kind, {}).get(name) or RANGES.get(name, SHARE)))
            self._kind, self._normal = kind, normal(self._what, kind) if known else {}
            self._arrange(getattr(known, "parts", ()))
        knobs = known.knobs if known else {}
        if self._what == "effect" and known:  # the color of a gold thing does nothing
            knobs = {name: knob for name, knob in knobs.items() if known.uses(name, settings)}
        self._show_texts(knobs, settings)
        self._show_choices(knobs, settings, new)
        for name, field in self.fields.items():
            field.setVisible(name in knobs)
            if name in knobs:
                field.rename(knobs[name].label, knobs[name].normal)
                field.show_value(shown_now[name])
        self.edge.setVisible("edge" in knobs)
        if "edge" in knobs:
            self.edge.setCurrentIndex(self.edge.findData(settings["edge"]))
        if self.opacity:
            self.opacity.show_value(shown_now["opacity"])
            self.blend.setCurrentIndex(self.blend.findData(settings["blend"]))
        for name, button in self.colors.items():
            shown = name in knobs
            self._color_lines[name].setVisible(shown)
            if shown:
                self._color_names[name].setText(knobs[name].label)
                button.set_name(knobs[name].label)
                button.set_color(settings[name])
        self.where.setVisible(bool(self._what == "effect" and known and known.sides))
        if self._what == "effect":
            self.where.setCurrentIndex(self.where.findData(settings["where"]))
        for name, field in self.fades.items():
            field.normal = self._normal.get(name, 0.0)
            field.show_value(settings[name])
        used = {title for title, names in self._parts if any(name in FADES or name in knobs for name in names)}
        for title, head in self._heads.items():
            head.setVisible(title in used)
        self.other.setVisible(bool(known and (self._what == "effect" and (kind != "shape" or settings["line"] == "hand") or self._what != "effect" and known.chance)))
        self.reset.setEnabled(any(settings.get(name) != value for name, value in self._normal.items() if name not in self._kept))
        self._showing = False

    def _show_texts(self, knobs: dict, settings: dict) -> None:
        many = "text" in knobs and self._what == "effect" and knobs["text"].many_lines
        self.text.setVisible("text" in knobs and not many)
        for part in (self.lines, self._hint):
            part.setVisible(many)
        if "text" in knobs:
            self.text.setPlaceholderText(knobs["text"].label)
            self._hint.setText(knobs["text"].label)
            if many and self.lines.toPlainText() != settings["text"]:
                self.lines.setPlainText(settings["text"])
                self.lines.moveCursor(QTextCursor.MoveOperation.End)
            elif not many and self.text.text() != settings["text"]:
                self.text.setText(settings["text"])
        self.font_box.setVisible("font" in knobs)
        if "font" in knobs:
            self.font_box.show_font(settings["font"])
        wanted = "media_id" in knobs
        if wanted:
            self._show_files(knobs["media_id"].label, settings["media_id"])
        self.file.setVisible(wanted and (self._other or self.file.count() > 1))
        self._later.setVisible(wanted and not self._other)

    def _show_files(self, name: str, now: str) -> None:
        media, model = self._media(), self._model
        self.file.clear()
        if self._other:
            self.file.addItem(f"{name}: choose a file…" if now not in media else "Choose another file…", None)
        else:
            self.file.addItem(f"{name}: not chosen yet", "")
        for item in sorted(media.values(), key=lambda m: m.path.name.lower()):
            if item.kind == "model" if model else item.flat:
                self.file.addItem(item.path.name, item.id)
        if now and self._other:
            self.file.addItem("Without a file", "")
        self.file.setCurrentIndex(max(0, self.file.findData(now)) if now else 0)

    @property
    def _model(self) -> bool:
        """It shows a 3D file, and no picture."""
        return self._kind == "model_3d"

    def _file_chosen(self, _number: int) -> None:
        chosen = self.file.currentData()
        if chosen is None:
            self._show_files(self._names("media_id"), self.settings["media_id"])  # until there is one, nothing is new
            self.file_wanted.emit(self._model)
        else:
            self._say({"media_id": chosen}, "file of the effect")

    def _show_choices(self, knobs: dict, settings: dict, new: bool) -> None:
        for name, box in self.choices.items():
            self._choice_lines[name].setVisible(name in knobs)
            if name not in knobs:
                continue
            if new:
                box.clear()
                for value, text in (getattr(knobs[name], "options", ()) or WAYS.items()):
                    box.addItem(text, value)
                    if self._kind == "shape" and name in ("shape", "becomes") and value:
                        box.setItemIcon(box.count() - 1, shape_icon(closest(value)))
                called = self._names(name)
                box.setAccessibleName(called)
                self._choice_names[name].setText(called if self._what == "effect" else "Moves")
            box.setCurrentIndex(box.findData(settings[name]))

    def _names(self, name: str) -> str:
        known = kinds(self._what).get(self._kind)
        return known.knobs[name].label if known and name in known.knobs else LABELS.get(name, name)

    def _written(self) -> None:
        if self._showing:
            return
        if len(self.lines.toPlainText()) > MOST_TEXT:
            self._showing = True
            self.lines.setPlainText(self.lines.toPlainText()[:MOST_TEXT])
            self.lines.moveCursor(QTextCursor.MoveOperation.End)
            self._showing = False
        self._say({"text": self.lines.toPlainText()}, "text of the effect")

    def _say(self, changes: dict, what: str) -> None:
        self.show_settings(self.settings | changes, {} if "curves" in changes else self._now | {k: v for k, v in changes.items() if k in self._now})
        self.changed.emit(changes, what)

    @property
    def _kept(self) -> tuple[str, ...]:
        """What "Normal settings" doesn't change."""
        return ("kind", "at", "seed", *OWN, *(SHAPED if self._kind == "shape" else ()))

    def _to_normal(self) -> None:
        self._say({name: value for name, value in self._normal.items() if name not in self._kept}, "normal settings")
