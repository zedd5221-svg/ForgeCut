"""The Inspector page of one box of a Fusion effect."""

from PySide6.QtWidgets import QCheckBox, QComboBox, QPlainTextEdit

from ..fusion.kinds import BOXES, COLOR_WAYS, SHAPES, knobs_of, moves, title
from ..fx.kinds import KINDS, SAFE_FLASHES, flashes
from ..plan.schema import Effect, EffectSettings, Node, NodeSettings
from ..project.model import MediaItem
from .commands import Commands
from .effects import FLASHES
from .fields import Section
from .knobs import BOX_RANGES, Knobs, blends, slider
from .page import Page
from .subtitles import Choice, ColorButton, FontBox
from .widgets import Button, OneLine, label

NAMES = {
    "opacity": "How solid", "x": "Left, right", "y": "Up, down", "zoom": "Size", "angle": "Turn", "wide": "Wide", "high": "High", "amount": "How much", "soft": "Soft edge",
    "size": "Size", "volume": "Volume", "delay": "Starts after", "source_start": "File starts at", "fade_in": "Fades in", "fade_out": "Fades out",
}  # fmt: skip
SPECIAL = {("mask", "amount"): "From how bright", ("key", "amount"): "How much goes", ("text", "size"): "Size of letters", ("color", "angle"): "Direction"}
NORMAL = NodeSettings()
FILE = "Choose a file…"


class NodePage(Page):
    def __init__(self, commands: Commands):
        super().__init__(commands)
        self.on.clicked.disconnect()
        self.on.clicked.connect(self._turn)
        self.locked.hide()
        self.back = Button("The whole effect", "fusion", tip="The settings of the Fusion effect that this box is part of")
        self.back.clicked.connect(lambda: commands.pick_node(""))
        self.column.insertWidget(0, self.back)
        self.kind = Choice("Which effect")
        self.kind.setMaxVisibleItems(18)
        for known in sorted(KINDS.values(), key=lambda k: k.name):
            self.kind.addItem(known.name, known.id)
        self.kind.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.kind.activated.connect(self._other_effect)
        self.knobs = Knobs("effect", media=commands.media)
        self.knobs.file_wanted.connect(commands.effect_file_wanted)
        for fade in self.knobs.fades.values():
            fade.hide()
        self.knobs.changed.connect(self._say)
        self.warning = label(FLASHES, "alert", wrap=True)
        for part in (self.kind, self.knobs, self.warning):
            self.column.addWidget(part)

        self.text = QPlainTextEdit()
        self.text.setFixedHeight(64)
        self.text.setAccessibleName("Text of the box")
        self.text.setPlaceholderText("Write something")
        self.text.textChanged.connect(self._written)
        self.font = FontBox("Font of the text")
        self.font.activated.connect(lambda _: self._say({"font": self.font.currentText()}, "font of the text"))
        self.file = Choice("File of the box")
        self.file.setMaxVisibleItems(16)
        self.file.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.file.activated.connect(self._file_chosen)
        self.none = OneLine("alert")
        self.choices: dict[str, Choice] = {"shape": Choice("Kind of mask"), "way": Choice("Kind of color"), "fit": Choice("How it fills the video"), "blend": blends()}
        for name, names in (("shape", SHAPES), ("way", COLOR_WAYS), ("fit", {"cover": "Fills the whole video", "inside": "All of it is seen"})):
            for value, text in names.items():
                self.choices[name].addItem(text, value)
        for name, box in self.choices.items():
            box.activated.connect(lambda _, n=name, b=box: self._say({n: b.currentData()}, f"{n} of the box"))
        self.colors = {"color": ColorButton("Color"), "color2": ColorButton("Second color")}
        for name, button in self.colors.items():
            button.picked.connect(lambda color, n=name: self._say({n: color}, f"{n} of the box"))
        self.checks = {"invert": QCheckBox("The other way around"), "loop": QCheckBox("Starts again when it is over")}
        for name, box in self.checks.items():
            box.clicked.connect(lambda on, n=name: self._say({n: on}, f"{n} of the box"))
        self.sliders = {name: slider(name, text, getattr(NORMAL, name), BOX_RANGES) for name, text in NAMES.items()}
        for name, field in self.sliders.items():
            field.changed.connect(lambda value, n=name: self._say({n: value}, f"{NAMES[n].lower()} of the box"))
        line = Section("", *self.colors.values())
        for part in (self.text, self.font, self.file, self.none, *self.choices.values()):
            self.column.addWidget(part)
        self._colors = line
        for part in (line, *self.sliders.values(), *self.checks.values()):
            self.column.addWidget(part)
        self.drag = label("You can also drag it on the preview.", "hint", wrap=True)
        self.drag.hide()
        self.remove = Button("Delete this box", "trash")
        self.remove.clicked.connect(self._remove)
        self.column.addWidget(self.remove)
        self.column.addStretch()
        self._plain, self._effect, self._showing = {}, {}, False
        self.with_marks(self.sliders, NodeSettings.MOVES)
        self._plain, self.moving = self.moving, {}
        self.with_marks(self.knobs.sliders, EffectSettings.MOVES)
        self._effect, self.moving = self.moving, {}

    # Showing it

    def show_box(self, edit: Effect, node: Node, media: dict[str, MediaItem]) -> None:
        self._showing = True
        self.node, effect = node.id, node.kind == "effect" and node.settings.comp is None
        self.show_head([edit], title(node), BOXES[node.kind].about if node.kind != "effect" else KINDS[node.settings.kind].about if node.settings.kind in KINDS else "")
        self.about.setText(BOXES[node.kind].about if node.kind != "effect" else self.about.text())
        self.on.setText("Turn off" if node.on else "Turn on")
        self.on.setVisible(node.kind not in ("video", "result"))
        self.remove.setVisible(node.kind not in ("video", "result"))
        self.back.setText(edit.settings.text or "The whole effect")
        self._is_node_on = node.on
        for part in (self.kind, self.knobs):
            part.setVisible(effect)
        self.warning.setVisible(node.kind == "effect" and flashes(node.settings) > SAFE_FLASHES)
        self.moving = self._effect if node.kind == "effect" else self._plain
        if effect:
            self.kind.setCurrentIndex(self.kind.findData(node.settings.kind))
            self.knobs.show_settings(node.settings.model_dump())
            for fade in self.knobs.fades.values():
                fade.hide()
        knobs = set(knobs_of(node)) if node.kind != "effect" else set()
        s = node.settings if node.kind != "effect" else NORMAL
        self.text.setVisible("text" in knobs)
        if self.text.toPlainText() != s.text:
            self.text.setPlainText(s.text)
        self.font.setVisible("font" in knobs)
        self.font.show_font(s.font)
        self._show_files(node, s, media, "media_id" in knobs)
        for name, box in self.choices.items():
            box.setVisible(name in knobs)
            box.setCurrentIndex(box.findData(getattr(s, name)))
        for name, button in self.colors.items():
            button.setVisible(name in knobs)
            button.set_color(getattr(s, name))
        self._colors.setVisible("color" in knobs)
        for name, box in self.checks.items():
            box.setVisible(name in knobs)
            box.setChecked(getattr(s, name))
        for name, field in self.sliders.items():
            field.setVisible(name in knobs)
            field.rename(SPECIAL.get((node.kind, name), NAMES[name]), getattr(NORMAL, name))
            field.show_value(getattr(s, name))
        self._showing = False
        self._can_move = set(moves(node))
        self.show_moment(always=True)

    def _show_files(self, node: Node, s: NodeSettings, media: dict[str, MediaItem], wanted: bool) -> None:
        self.file.setVisible(wanted)
        self.none.setVisible(wanted and s.media_id not in media)
        if not wanted:
            return
        sound = node.kind == "sound"
        self.none.setText("The file is missing." if s.media_id else "Nothing is heard until you choose a file." if sound else "Nothing is seen until you choose a file.")
        self.file.clear()
        self.file.addItem(FILE, "")
        for item in sorted(media.values(), key=lambda m: m.path.name.lower()):
            if item.kind == "audio" if sound else item.kind in ("image", "video"):
                self.file.addItem(item.path.name, item.id)
        if sound and s.media_id in media and self.file.findData(s.media_id) < 0:  # the sound of a video
            self.file.addItem(media[s.media_id].path.name, s.media_id)
        self.file.setCurrentIndex(max(0, self.file.findData(s.media_id)))
        item = media.get(s.media_id)
        self.sliders["source_start"].setEnabled(bool(item and item.duration))
        if item and item.duration:
            self.sliders["source_start"].set_far(max(1.0, item.duration - 0.1))

    # Changing it

    def _say(self, changes: dict, what: str) -> None:
        if not self._showing and self.node:
            self._do.set_boxes([self.node], changes, what)

    def _written(self) -> None:
        if not self._showing:
            self._say({"text": self.text.toPlainText()[:120]}, "text of the box")

    def _file_chosen(self, _number: int) -> None:
        if chosen := self.file.currentData():
            self._say({"media_id": chosen, "source_start": 0}, "file of the box")
        else:
            self._do.box_file_wanted.emit(self._now().kind == "sound")

    def _now(self) -> Node | None:
        effect = self._do.fusion
        return effect.settings.comp.node(self.node) if effect else None

    def _other_effect(self, _number: int) -> None:
        self._do.change_box(self.node, self.kind.currentData())

    def _turn(self) -> None:
        self._do.turn_boxes([self.node], not self._is_node_on)

    def _remove(self) -> None:
        self._do.remove_boxes([self.node])
