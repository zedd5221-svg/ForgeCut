"""The Inspector pages of zooms, framing, transitions, graphics, overlays, colors, black bars, music, sound effects and the sound cleanup."""

from PySide6.QtCore import Signal
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import QCheckBox, QComboBox, QFileDialog, QHBoxLayout, QLineEdit, QWidget

from ..plan.describe import GRAPHICS, LOOKS, LOOPS, OVERLAYS, TRANSITIONS, WAYS
from ..fx import KINDS as EFFECTS, SAFE_FLASHES, flashes
from ..fx.shapes import called
from ..fx.store import save_own
from ..plan.effects import PASSING, frame_at, longest_transition
from ..plan.schema import BarsSettings, ColorSettings, EditPlan, EffectSettings, GraphicText, LayerEdit, OverlaySettings, SoundSettings, ZoomSettings
from ..plan.timing import Arrangement, passage_of, span
from ..project.model import MediaItem
from ..render.colors import imported
from ..render.room import draws
from .commands import Commands
from .effects import FLASHES, SaveOwn
from .fields import Field, Section
from .knobs import Knobs, blends
from .page import Page
from .subtitles import Choice, ColorButton, TimeBox
from .widgets import Button, OneLine, label

PERCENT = dict(show_as=100, unit=" %")


def in_room(commands: Commands, page: "LayerPage", tilts: bool):
    from .room_pages import InRoom  # it needs the pages from here

    room = InRoom(commands, page, tilts)
    page.add_fields(**room.fields)
    page.with_marks(room.fields, tuple(room.fields))
    return room


class LayerPage(Page):
    """`self.fields` are settings with a slider. The two times are seconds of the finished video."""

    def __init__(self, commands: Commands):
        super().__init__(commands)
        self.fields: dict[str, Field] = {}
        self._showing = False
        self.start, self.end = TimeBox("Start"), TimeBox("End")
        for box in (self.start, self.end):
            box.valueChanged.connect(self._timed)
        self.times = QWidget()
        row = QHBoxLayout(self.times)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        for part, share in ((label("From", "muted"), 0), (self.start, 1), (label("to", "muted"), 0), (self.end, 1)):
            row.addWidget(part, share)
        self.column.addWidget(self.times)

    def add_fields(self, **fields: Field) -> None:
        self.fields |= fields
        for name, field in fields.items():
            field.changed.connect(lambda value, n=name: self._do.set_layers(self.ids, {n: value}, n.replace("_", " ")))

    def finish(self, *extra: Button) -> None:
        for button in extra:
            self.column.addWidget(button)
        delete = Button("Delete", "trash")
        delete.clicked.connect(self._do.delete)
        self.column.addWidget(delete)
        self.column.addStretch()

    def show_layers(self, plan: EditPlan, layers: list[LayerEdit], title: str, about: str = "") -> None:
        self._showing = True
        there = span(layers[0], Arrangement(plan)) if len(layers) == 1 else None
        self.show_head(layers, title, about if layers[0].enabled else "Turned off")
        self.times.setVisible(there is not None)
        if there:
            self._was = there
            self.start.setValue(there[0])
            self.end.setValue(there[1])
        settings = layers[0].settings.model_dump()
        for name, field in self.fields.items():
            field.show_value(settings[name])
        self._showing = False

    def _timed(self) -> None:
        if not self._showing and len(self.ids) == 1:
            start, end = self.start.value(), self.end.value()
            # The boxes show less decimals than the plan has: the one that wasn't changed stays exactly the same.
            start, end = (was if abs(now - was) < 0.006 else now for now, was in zip((start, end), self._was))
            self._do.place_layer(self.ids[0], start, max(end, start + 0.2))


class ZoomPage(LayerPage):
    def __init__(self, commands: Commands):
        super().__init__(commands)
        self.style = Choice("Kind of zoom")
        self.style.addItem("Punch-in: quickly there and back", "punch")
        self.style.addItem("Push-in: slowly closer", "push")
        self.style.addItem("Pull-out: starts close and goes back", "pull")
        self.style.activated.connect(lambda _: commands.set_layers(self.ids, {"style": self.style.currentData()}, "kind of zoom"))
        self.add_fields(
            strength=Field("Strength", 1, 4, 1.2, far=2, tip="100 % is no zoom", **PERCENT),
            focus_x=Field("Left, right", 0, 1, 0.5, **PERCENT),
            focus_y=Field("Up, down", 0, 1, 0.5, **PERCENT),
        )
        self.with_marks(self.fields, ZoomSettings.MOVES)
        self.face = Button("Zoom on the face", "follow")
        self.face.clicked.connect(lambda: commands.focus_on_face(self.ids))
        self.column.addWidget(Section("Zoom", self.style, self.fields["strength"]))
        self.column.addWidget(Section("Where it zooms", self.fields["focus_x"], self.fields["focus_y"], label("Or drag the point on the preview.", "hint", wrap=True), self.face))
        self.finish()

    def show_zooms(self, plan: EditPlan, zooms: list[LayerEdit]) -> None:
        self.show_layers(plan, zooms, "Zoom" if len(zooms) == 1 else f"{len(zooms)} zooms")
        self.style.setCurrentIndex(self.style.findData(zooms[0].settings.style))
        self.show_moment(always=True)


class FramePage(LayerPage):
    """What part of the picture is seen. The fields are for the moment at the playhead."""

    def __init__(self, commands: Commands):
        super().__init__(commands)
        self.x, self.y = Field("Left, right", 0, 1, 0.5, **PERCENT), Field("Up, down", 0, 1, 0.5, **PERCENT)
        for field in (self.x, self.y):
            field.changed.connect(self._moved)
        self.face, self.still = Button("Follow the face", "follow"), Button("Keep still here", "stop", tip="The frame stays where it is now")
        self.face.clicked.connect(lambda: commands.follow_face([self._clip]))
        self.still.clicked.connect(lambda: commands.hold_frame(self._clip, self._moment()))
        self.column.addWidget(Section("Middle of the frame", self.x, self.y, label("Or drag the picture in the preview. Where the frame moves, this changes the moment at the playhead.", "hint", wrap=True)))
        self.column.addWidget(self.face)
        self.column.addWidget(self.still)
        self.finish()

    def show_frame(self, plan: EditPlan, frame: LayerEdit) -> None:
        self._clip, self._plan = frame.clip_id, plan
        moves = len(frame.settings.path) > 1
        self.show_layers(plan, [frame], "Framing", "The frame moves" if moves else "The frame stands still")
        self.times.hide()  # it is as long as its clip
        self.still.setVisible(moves)
        x, y = frame_at(plan, self._clip, self._moment())
        self.x.show_value(x)
        self.y.show_value(y)

    def _moment(self) -> float:
        clip = Arrangement(self._plan).clip(self._clip)
        if clip is None:
            return 0.0
        return clip.to_source(min(max(self._do.playhead, clip.at), clip.until - 0.001))

    def _moved(self) -> None:
        self._do.move_frame(self._plan, self._clip, self._moment(), self.x.box.value() / 100, self.y.box.value() / 100)


class TransitionPage(LayerPage):
    def __init__(self, commands: Commands):
        super().__init__(commands)
        self.kind = Choice("Kind of transition")
        self.kind.setMaxVisibleItems(16)
        self.kind.activated.connect(lambda _: commands.change_transition(self.ids, self.kind.currentData()))
        self.all = Button("See them all…", "transition", tip="Every transition as a little film, and on your own video")
        self.all.clicked.connect(lambda: commands.browse.emit("transition", self.ids))
        self.knobs = Knobs("transition")
        self.knobs.changed.connect(lambda changes, what: commands.set_layers(self.ids, changes, what))
        self.own = SaveOwn("transition")
        self.own.saved.connect(lambda name: save_own("transition", name, self.knobs.settings))
        self.length = Field("Length", 0.1, 5, PASSING, unit=" s", decimals=1, far=2, tip="At most as long as the clips beside it")
        self.length.changed.connect(lambda value: commands.set_length(self.ids, value))
        self.column.addWidget(Section("Transition", self.kind, self.all, self.length))
        self.column.addWidget(self.knobs)
        self.column.addWidget(self.own)
        self.same = Button("Use this between all clips that have one", tip="Every transition between two clips gets this kind and length")
        self.same.clicked.connect(lambda: commands.same_transitions(self.ids[0]))
        self.finish(self.same)

    def show_transitions(self, plan: EditPlan, chosen: list[LayerEdit]) -> None:
        there = passage_of(chosen[0], Arrangement(plan))
        middle = there is not None and there.before is not None and there.after is not None
        about = "Between two clips" if middle else "At the start of the video" if there and there.after else "At the end of the video"
        self.show_layers(plan, chosen, "Transition" if len(chosen) == 1 else f"{len(chosen)} transitions", about if len(chosen) == 1 else "")
        self.times.hide()  # it is at the edge of its clip
        self.kind.clear()
        for kind, name in TRANSITIONS.items():  # at the start and the end there is only one picture
            self.kind.addItem(name if middle else {"crossfade": "Fade", "fade_black": "Fade, black"}.get(kind, name), kind)
        self.kind.setCurrentIndex(self.kind.findData(chosen[0].settings.kind))
        same = len({l.settings.kind for l in chosen}) == 1
        self.knobs.setVisible(same)
        self.own.setVisible(same)
        self.own.back()
        if same:
            self.knobs.show_settings(chosen[0].settings.model_dump())
        self.length.set_far(min(2.0, max(0.2, longest_transition(there))) if there else 2.0)
        self.length.show_value(chosen[0].end - chosen[0].start)
        self.same.setVisible(len(chosen) == 1 and middle and sum(l.type == "transition" for l in plan.layers) > 1)


class EffectPage(LayerPage):
    """A video effect, with the settings that it uses."""

    def __init__(self, commands: Commands):
        super().__init__(commands)
        self.change = Button("Change the effect…", "fx", tip="Every effect as a little film, and on your own video")
        self.change.clicked.connect(lambda: commands.browse.emit("effect", self.ids))
        self.column.insertWidget(1, self.change)
        self.open = Button("Open its boxes", "fusion", primary=True, tip="The Fusion panel, where you see and change what this effect is made of")
        self.open.clicked.connect(commands.open_fusion)
        self.column.insertWidget(1, self.open)
        self.code = Button("Open the coding edit…", "code", primary=True, tip="Its words, its lines of code, and how it looks")
        self.code.clicked.connect(lambda: commands.code_wanted.emit(self.ids[0], False))
        self.other = Button("Make another one", "dice", tip="Other code, colors and camera, in time with the same song")
        self.other.clicked.connect(lambda: commands.code_wanted.emit(self.ids[0], True))
        self.column.insertWidget(1, self.other)
        self.column.insertWidget(1, self.code)
        self.points = Button("Change its points", "pen", tip="Drag every point of the shape on the preview, and make bends")
        self.points.clicked.connect(lambda: commands.shape_points(self.ids[0]))
        self.column.insertWidget(1, self.points)
        commands.drawing_changed.connect(self._show_points)
        self.name = QLineEdit(maxLength=60)
        self.name.setAccessibleName("Name of the Fusion effect")
        self.name.editingFinished.connect(self._named)
        self.column.insertWidget(1, self.name)
        self.combine = Button("Combine in Fusion", "fusion", tip="Makes one Fusion effect of these. There you can change, mask and connect them")
        self.combine.clicked.connect(lambda: commands.combine(self.ids))
        self.knobs = Knobs("effect", media=commands.media)
        self.knobs.file_wanted.connect(commands.effect_file_wanted)
        self.knobs.changed.connect(self._changed)
        self.with_marks(self.knobs.sliders | self.knobs.fades, EffectSettings.MOVES)
        self.point = label("Or drag the point on the preview.", "hint", wrap=True)
        self.whole = QCheckBox("Over the whole video")
        self.whole.clicked.connect(lambda on: commands.spread_effect(self.ids, on))
        self.warning = label(FLASHES, "alert", wrap=True)
        self.room = in_room(commands, self, False)
        self.own = SaveOwn("effect")
        self.own.saved.connect(lambda name: save_own("effect", name, self.knobs.settings))
        for part in (self.knobs, self.point, self.warning, self.whole, self.room, self.own, self.combine):
            self.column.addWidget(part)
        self.finish()

    def _changed(self, changes: dict, what: str) -> None:
        if "becomes" in changes and self.knobs.settings["kind"] == "shape":
            self._do.turn_into(self.ids, changes["becomes"])
        else:
            self._do.set_layers(self.ids, changes, what)

    def _show_points(self) -> None:
        self.points.setText("The points are done" if self._do.drawing == "points" else "Change its points")

    def _named(self) -> None:
        now, text = self._do.edits(self.ids), " ".join(self.name.text().split())
        if now and text and now[0].settings.comp and text != now[0].settings.text:
            self._do.set_layers(self.ids, {"text": text}, "name of the effect")

    def show_effects(self, plan: EditPlan, chosen: list[LayerEdit]) -> None:
        now, same = chosen[0].settings, len({l.settings.kind for l in chosen}) == 1
        known, whole = EFFECTS.get(now.kind), all(l.clip_id is None for l in chosen)
        fused = len(chosen) == 1 and now.comp is not None
        title = (called(now) if now.kind == "shape" else known.name if known else "Fusion effect" if now.comp else "Unknown effect") if same else f"{len(chosen)} effects"
        self.show_layers(plan, chosen, title, known.about if known and same else "Made of one box" if fused and len(now.comp.nodes) == 3 else f"Made of {len(now.comp.nodes) - 2} boxes" if fused else "")
        for part in (self.open, self.name):
            part.setVisible(fused)
        shaped = same and now.kind == "shape"
        self.points.setVisible(shaped and len(chosen) == 1)
        self._show_points()
        typed = len(chosen) == 1 and now.code is not None
        for part in (self.code, self.other):
            part.setVisible(typed)
        if fused and (not self.name.hasFocus() or self._shown_for != self.ids):
            self.name.setText(now.text)
        self._shown_for = self.ids
        self.combine.setVisible(not fused)
        self.times.setVisible(len(chosen) == 1 and not whole)
        for part in (self.knobs, self.own):
            part.setVisible(same and known is not None or fused)
        self.own.back()
        self.own.suggest(now.text if fused else "")
        if same and known or fused:
            self.knobs.show_settings(now.model_dump())
        self.point.setText("Or drag it on the preview: its corners, its sides, and the round handle that turns it." if shaped else "Or drag the point on the preview.")
        self.point.setVisible(shaped or bool(same and known and "x" in known.knobs and "y" in known.knobs))
        self.room.show_for(chosen, all(draws(l.settings) for l in chosen))
        self.warning.setVisible(any(flashes(l.settings) > SAFE_FLASHES for l in chosen))
        self.whole.setChecked(whole)
        self.show_moment(always=True)


    _shown_for: tuple[str, ...] = ()


class TextRow(QWidget):
    """One text on the paper, and when it comes in."""

    changed = Signal()
    deleted = Signal()

    def __init__(self):
        super().__init__()
        self.text, self.at = QLineEdit(maxLength=60), TimeBox("When it comes in")
        self.text.setAccessibleName("Text on the paper")
        self.text.setPlaceholderText("Write something")
        self.at.setFixedWidth(84)
        self.remove = Button(icon_name="trash", tip="Delete this text")
        self.remove.setProperty("small", True)
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        for part, share in ((self.text, 1), (self.at, 0), (self.remove, 0)):
            row.addWidget(part, share)
        self.text.textEdited.connect(self.changed)
        self.at.valueChanged.connect(self.changed)
        self.remove.clicked.connect(self.deleted)

    @property
    def written(self) -> str:
        return " ".join(self.text.text().split())


class GraphicPage(LayerPage):
    """Paper with a title or a list on it."""

    MOST = 6
    COLORS = (("color", "Highlighter"), ("accent", "Tape and small pieces"), ("paper", "Paper"))

    def __init__(self, commands: Commands):
        super().__init__(commands)
        self.kind = Choice("Kind of graphic")
        for kind, name in GRAPHICS.items():
            self.kind.addItem(name, kind)
        self.kind.activated.connect(lambda _: commands.set_layers(self.ids, {"kind": self.kind.currentData()}, "kind of graphic"))
        self.column.addWidget(self.kind)
        self._page_of, self._texts, self._shown = "", [], 0
        self.rows = [TextRow() for _ in range(self.MOST)]
        for number, row in enumerate(self.rows):
            row.changed.connect(self._written)
            row.text.editingFinished.connect(lambda n=number, r=row: r.written or r.text.setText(self._texts[n].text))
            row.deleted.connect(lambda n=number: self._write([t for m, t in enumerate(self._texts) if m != n]))
        self.more = Button("Add a line", "add", tip="It comes in at the playhead")
        self.more.clicked.connect(self._add)
        self.texts = Section("Text", *self.rows, self.more)
        self.column.addWidget(self.texts)
        self.add_fields(
            y=Field("Up, down", 0, 1, 0.15, tip="The middle of the title", **PERCENT),
            lower=Field("Person down", 0, 0.4, 0, tip="Moves the person down, so the title has room above the head", **PERCENT),
        )
        self.place = Section("Place", self.fields["y"], self.fields["lower"])
        self.column.addWidget(self.place)
        self.font = Choice("Font of the paper")
        self.font.setMaxVisibleItems(14)
        for family in QFontDatabase.families():
            if QFontDatabase.isSmoothlyScalable(family) and not QFontDatabase.isPrivateFamily(family):
                self.font.addItem(family)
        self.font.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.font.activated.connect(lambda _: commands.set_layers(self.ids, {"font": self.font.currentText()}, "font of the paper"))
        colors, line = QWidget(), QHBoxLayout()
        line.setContentsMargins(0, 0, 0, 0)
        line.setSpacing(6)
        colors.setLayout(line)
        self.colors = {name: ColorButton(text) for name, text in self.COLORS}
        for name, button in self.colors.items():
            button.picked.connect(lambda color, n=name: commands.set_layers(self.ids, {n: color}, f"paper {n}"))
            line.addWidget(button)
        line.addStretch()
        self.other = Button("Lay the paper in another way", "reset")
        self.other.clicked.connect(lambda: commands.set_layers(self.ids, {"seed": (self._seed + 1) % 10000}, "other paper"))
        self.column.addWidget(Section("Look", self.font, colors, self.other))
        self.subtitles = QCheckBox("Show the subtitles on it")
        self.subtitles.clicked.connect(lambda on: commands.set_layers(self.ids, {"subtitles": on}, "subtitles on the paper"))
        self.column.addWidget(self.subtitles)
        self.same = Button("Use this look for all graphics", tip="Every graphic gets this font and these colors")
        self.same.clicked.connect(self._for_all)
        self.finish(self.same)

    def show_graphics(self, plan: EditPlan, chosen: list[LayerEdit]) -> None:
        now, one = chosen[0].settings, len(chosen) == 1
        self.show_layers(plan, chosen, "Paper graphic" if one else f"{len(chosen)} graphics")
        self._showing, self._texts, self._seed = True, list(now.texts), now.seed
        there, same = span(chosen[0], Arrangement(plan)), self._page_of == chosen[0].id
        self._from, self._page_of = there[0] if there else 0.0, chosen[0].id
        self.kind.setCurrentIndex(self.kind.findData(now.kind))
        self._shown = shown = len(now.texts) if now.kind == "list" else min(1, len(now.texts))
        for number, row in enumerate(self.rows):
            row.setVisible(number < shown)
            if number < shown:
                if row.written != now.texts[number].text and not (same and row.text.hasFocus() and not row.written):
                    row.text.setText(now.texts[number].text)
                row.at.setValue(self._from + now.texts[number].at)
        self.texts.setVisible(one)
        self.more.setText("Add a line" if now.kind == "list" else "Add a title")
        self.more.setVisible(shown < (self.MOST if now.kind == "list" else 1))
        self.place.setVisible(now.kind != "list" and bool(now.texts))
        self.fields["lower"].setVisible(now.kind == "behind")
        if self.font.findText(now.font) < 0:  # not on this PC
            self.font.addItem(now.font)
        self.font.setCurrentText(now.font)
        for name, button in self.colors.items():
            button.set_color(getattr(now, name))
        self.subtitles.setChecked(now.subtitles)
        self.same.setVisible(one and sum(l.type == "graphic" for l in plan.layers) > 1)
        self._showing = False

    def _written(self) -> None:
        if self._showing:
            return
        texts = list(self._texts)
        for number, row in enumerate(self.rows[: self._shown]):
            was, at = texts[number], max(0.0, row.at.value() - self._from)
            # A text can't be empty: until the user has written something else, the old one stays. The box shows less decimals than the plan has.
            texts[number] = GraphicText(text=row.written or was.text, at=was.at if abs(at - was.at) < 0.006 else round(at, 3))
        self._write(texts)

    def _write(self, texts: list[GraphicText]) -> None:
        self._do.set_layers(self.ids, {"texts": [t.model_dump() for t in texts]}, "text on the paper")

    def _add(self) -> None:
        last = self._texts[-1].at + 0.6 if self._texts else 0.9
        at = self._do.playhead - self._from
        text = f"Number {len(self._texts) + 1}" if self.kind.currentData() == "list" else "Title"
        self._write([*self._texts, GraphicText(text=text, at=round(at if last <= at < self._was[1] - self._from else last, 3))])

    def _for_all(self) -> None:
        now = next(iter(self._do.edits(self.ids))).settings
        every = [l.id for l in self._do.plan.layers if l.type == "graphic"]
        self._do.set_layers(every, {name: getattr(now, name) for name in ("font", "color", "accent", "paper")}, "look of all graphics")


class OverlayPage(LayerPage):
    """A picture or a clip over the video, or a stand-in for one."""

    SAME = ("look", "enter", "leave", "come", "go", "loop", "loop_speed", "loop_strength", "size", "color", "label", "opacity", "shadow", "edge", "edge_color", "blend")
    EDGED = ("sticker", "polaroid", "circle", "neon", "comic", "phone")  # these have an edge that can be wider
    COLORED = ("sticker", "card", "polaroid", "circle", "plain", "phone")  # and these have one in a color of its own

    def __init__(self, commands: Commands):
        super().__init__(commands)
        self.file = OneLine("muted")
        self.replace = Button("Choose a picture or clip…", "picture", primary=True, tip="Your own file in the place of this one. It is also used for the other stand-ins of the same thing")
        self.replace.clicked.connect(lambda: commands.file_wanted.emit(self.ids))
        self.back = Button("Use the stand-in again", "reset")
        self.back.clicked.connect(lambda: commands.stand_in(self.ids))
        self.word = QLineEdit(maxLength=60)
        self.word.setAccessibleName("What it shows")
        self.word.setPlaceholderText("What it shows, such as coffee")
        self.word.editingFinished.connect(self._named)
        self.label = QCheckBox("Write this word below it")
        self.label.clicked.connect(lambda on: commands.set_layers(self.ids, {"label": on}, "word below it"))
        self.color = ColorButton("Color")
        self.color.picked.connect(lambda color: commands.set_layers(self.ids, {"color": color}, "color of the overlay"))
        self.column.insertWidget(1, self.file)
        self.column.insertWidget(2, self.replace)
        self.column.insertWidget(3, self.back)
        line = QWidget()
        row = QHBoxLayout(line)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addWidget(self.word, 1)
        row.addWidget(self.color)
        self.column.addWidget(Section("What it shows", line, self.label))
        self.look, self.enter, self.leave, self.loop = Choice("Look"), Choice("How it comes"), Choice("How it goes"), Choice("What it does while it is there")
        for look, name in OVERLAYS.items():
            self.look.addItem(name, look)
        self.leave.addItem("Goes the same way", "same")
        for way, name in WAYS.items():
            self.enter.addItem(f"Comes: {name[0].lower()}{name[1:]}", way)
            self.leave.addItem(f"Goes: {name[0].lower()}{name[1:]}", way)
        for loop, name in LOOPS.items():
            self.loop.addItem(name, loop)
        for box, name, step in ((self.look, "look", "look of the overlay"), (self.enter, "enter", "how it comes"), (self.leave, "leave", "how it goes"), (self.loop, "loop", "movement of the overlay")):
            box.setMaxVisibleItems(17)
            box.activated.connect(lambda _, b=box, n=name, s=step: commands.set_layers(self.ids, {n: b.currentData()}, s))
        self.edge_color = ColorButton("Color of the edge")
        self.edge_color.picked.connect(lambda color: commands.set_layers(self.ids, {"edge_color": color}, "color of the edge"))
        self.mirror = QCheckBox("Left is right")
        self.mirror.clicked.connect(lambda on: commands.set_layers(self.ids, {"mirror": on}, "mirror the overlay"))
        self.key = QCheckBox("Take out its background (green screen)")
        self.key.setToolTip("Works with any even color behind it: green, blue, white or black")
        self.key.clicked.connect(lambda on: commands.take_out_ground(self.ids, on))
        self.key_color = ColorButton("Color to take out")
        self.key_color.picked.connect(lambda color: commands.set_layers(self.ids, {"key_color": color}, "color of the green screen"))
        self.add_fields(
            key_amount=Field("How exactly", 0, 1, 0.4, **PERCENT),
            key_soft=Field("Soft edge", 0, 1, 0.3, **PERCENT),
            x=Field("Left, right", 0, 1, 0.5, **PERCENT),
            y=Field("Up, down", 0, 1, 0.3, **PERCENT),
            size=Field("Size", 0.08, 2, 0.42, far=1, **PERCENT),
            turn=Field("Turn", -180, 180, 0, near=-30, far=30, unit="°"),
            source_start=Field("Clip starts at", 0, 3600, 0, unit=" s", decimals=1, far=60, tip="Where in the clip it starts"),
        )
        self.add_fields(
            come=Field("Comes in", 0.05, 3, 0.26, unit=" s", decimals=2, far=1.5),
            go=Field("Goes in", 0.05, 3, 0.2, unit=" s", decimals=2, far=1.5),
            loop_speed=Field("Speed", 0, 1, 0.5, **PERCENT),
            loop_strength=Field("Strength", 0, 1, 0.5, **PERCENT),
            opacity=Field("How solid", 0.05, 1, 1, **PERCENT),
            shadow=Field("Shadow", 0, 1, 0.42, **PERCENT),
            edge=Field("Edge", 0, 3, 1, **PERCENT),
        )
        self.with_marks(self.fields, OverlaySettings.MOVES)
        self.blend = blends()
        self.blend.activated.connect(lambda _: commands.set_layers(self.ids, {"blend": self.blend.currentData()}, "blend mode"))
        f = self.fields
        self.look_line = QWidget()
        row = QHBoxLayout(self.look_line)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addWidget(self.look, 1)
        row.addWidget(self.edge_color)
        self.column.addWidget(Section("Look", self.look_line, f["edge"], f["shadow"], f["opacity"], self.blend, self.mirror))
        line = QWidget()
        row = QHBoxLayout(line)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addWidget(self.key, 1)
        row.addWidget(self.key_color)
        self.ground = Section("Background", line, f["key_amount"], f["key_soft"])
        self.column.addWidget(self.ground)
        self.column.addWidget(Section("Movement", self.enter, f["come"], self.leave, f["go"], self.loop, f["loop_speed"], f["loop_strength"]))
        self.room = in_room(commands, self, True)
        self.drag = label("Or drag it on the preview. Its corners change the size.", "hint", wrap=True)
        self.column.addWidget(Section("Place", f["x"], f["y"], f["size"], f["turn"], f["source_start"], self.drag))
        self.column.addWidget(self.room)
        self.same = Button("Use this look for all overlays", tip="Every overlay looks, comes and goes like this one")
        self.same.clicked.connect(self._for_all)
        self.finish(self.same)

    def show_overlays(self, plan: EditPlan, chosen: list[LayerEdit], media: dict[str, MediaItem]) -> None:
        now, one = chosen[0].settings, len(chosen) == 1
        item, waiting = media.get(now.media_id), all(l.settings.stand_in for l in chosen)
        if item and item.kind == "video":
            self.fields["source_start"].set_far(max(1.0, item.duration - 0.5))
        self.show_layers(plan, chosen, (now.shows or "Overlay") if one else f"{len(chosen)} overlays", "Overlay" if one else "")
        self.file.setText("A stand-in. Put your own picture or clip here." if waiting else item.path.name if item else "The file is missing")
        self.file.setVisible(one or waiting)
        self.replace.setText("Choose a picture or clip…" if waiting else "Choose another file…")
        self.back.setVisible(not waiting)
        if not self.word.hasFocus() or self._shown_for != self.ids:
            self.word.setText(now.shows)
        self._shown_for = self.ids
        self.word.parentWidget().setVisible(one)
        self.label.setChecked(now.label)
        self.label.setVisible(not waiting)
        self.color.set_color(now.color)
        self.look.setCurrentIndex(self.look.findData(now.look))
        for box, name in ((self.enter, "enter"), (self.leave, "leave"), (self.loop, "loop")):
            box.setCurrentIndex(box.findData(getattr(now, name)))
        self.mirror.setChecked(now.mirror)
        self.blend.setCurrentIndex(self.blend.findData(now.blend))
        self.mirror.setVisible(not waiting)
        self.ground.setVisible(not waiting)
        self.key.setChecked(now.key)
        self.key_color.set_color(now.key_color)
        for part in (self.key_color, self.fields["key_amount"], self.fields["key_soft"]):
            part.setVisible(now.key)
        self.edge_color.set_color(now.edge_color)
        self.edge_color.setVisible(now.look in self.COLORED)
        f = self.fields
        f["edge"].setVisible(now.look in self.EDGED)
        f["shadow"].setVisible(now.look not in ("full", "neon"))
        f["come"].setVisible(now.enter != "none")
        f["go"].setVisible((now.enter if now.leave == "same" else now.leave) != "none")
        f["loop_speed"].setVisible(now.loop not in ("none", "drift"))
        f["loop_strength"].setVisible(now.loop not in ("none", "spin"))
        whole = now.look == "full"
        for name in ("size", "turn"):
            self.fields[name].setVisible(not whole)
        self.drag.setVisible(not whole)
        self.fields["source_start"].setVisible(bool(item and item.kind == "video"))
        self.room.show_for(chosen)
        self.same.setVisible(one and sum(l.type == "overlay" for l in plan.layers) > 1)
        self.show_moment(always=True)

    _shown_for: tuple[str, ...] = ()

    def _named(self) -> None:
        text, now = self.word.text().strip(), self._do.edits(self.ids)
        if now and text and text != now[0].settings.shows:
            self._do.name_overlay(self.ids, text)

    def _for_all(self) -> None:
        now = next(iter(self._do.edits(self.ids))).settings
        every = [l.id for l in self._do.plan.layers if l.type == "overlay"]
        self._do.set_layers(every, {name: getattr(now, name) for name in self.SAME}, "look of all overlays")


class ColorPage(LayerPage):
    def __init__(self, commands: Commands):
        super().__init__(commands)
        self.look = Choice("Color look")
        self.look.activated.connect(self._chosen)
        self.add_fields(
            intensity=Field("Intensity", 0, 1, 1, tip="How strong the look is", **PERCENT),
            brightness=Field("Brightness", -1, 1, 0, **PERCENT),
            contrast=Field("Contrast", -1, 1, 0, **PERCENT),
            saturation=Field("Saturation", -1, 1, 0, **PERCENT),
            temperature=Field("Temperature", -1, 1, 0, tip="Colder or warmer", **PERCENT),
            vignette=Field("Vignette", 0, 1, 0, tip="Darker corners", **PERCENT),
            grain=Field("Grain", 0, 1, 0, tip="The fine noise of film", **PERCENT),
        )
        self.with_marks(self.fields, ColorSettings.MOVES)
        f = self.fields
        self.column.addWidget(Section("Look", self.look, f["intensity"]))
        self.column.addWidget(Section("Colors", f["brightness"], f["contrast"], f["saturation"], f["temperature"]))
        self.column.addWidget(Section("Film", f["vignette"], f["grain"]))
        everything = Button("Reset everything")
        everything.clicked.connect(lambda: commands.set_layers(self.ids, ColorSettings().model_dump(), "reset colors"))
        self.finish(everything)

    def show_colors(self, plan: EditPlan, colors: list[LayerEdit]) -> None:
        about = "" if len(colors) > 1 else "For the whole video" if colors[0].clip_id is None else "Only for this clip"
        self.show_layers(plan, colors, "Colors", about)
        now = colors[0].settings
        self.look.clear()
        for look, name in LOOKS.items():
            if look != "custom":
                self.look.addItem(name, (look, ""))
        for name in dict.fromkeys([*imported(), *([now.lut] if now.look == "custom" and now.lut else [])]):
            self.look.addItem(name.removesuffix(".cube"), ("custom", name))
        self.look.addItem("Add a .cube file…", None)
        wanted = (now.look, now.lut if now.look == "custom" else "")
        self._shown = next((n for n in range(self.look.count()) if self.look.itemData(n) and tuple(self.look.itemData(n)) == wanted), 0)
        self.look.setCurrentIndex(self._shown)
        self.fields["intensity"].setEnabled(now.look != "none")
        self.show_moment(always=True)

    def _chosen(self, _number: int) -> None:
        if chosen := self.look.currentData():
            self._do.set_layers(self.ids, {"look": chosen[0], "lut": chosen[1]}, "color look")
            return
        file, _ = QFileDialog.getOpenFileName(self, "Choose a color look", "", "Color looks (*.cube)")
        self.use_file(file)

    def use_file(self, file: str) -> None:
        name = self._do.import_look(file) if file else ""
        if name:
            self._do.set_layers(self.ids, {"look": "custom", "lut": name}, "color look")
        self.look.setCurrentIndex(self._shown)  # what is really used


class BarsPage(LayerPage):
    RATIOS = ((2.39, "2.39:1, like in the cinema"), (2.0, "2:1"), (1.85, "1.85:1"), (4 / 3, "4:3, old television"), (1.0, "1:1, square"))

    def __init__(self, commands: Commands):
        super().__init__(commands)
        self.ratios = Choice("Shape between the bars")
        for ratio, name in self.RATIOS:
            self.ratios.addItem(name, round(ratio, 3))
        self.ratios.addItem("My own", None)
        self.ratios.activated.connect(lambda _: self.ratios.currentData() and commands.set_layers(self.ids, {"ratio": self.ratios.currentData()}, "letterbox"))
        self.add_fields(ratio=Field("Width", 0.4, 4, 2.39, unit=":1", decimals=2, near=1, far=3, tip="How wide the picture is for a height of 1"))
        self.with_marks(self.fields, BarsSettings.MOVES)
        self.column.addWidget(Section("Between the bars", self.ratios, self.fields["ratio"]))
        self.finish()

    def show_bars(self, plan: EditPlan, bars: LayerEdit) -> None:
        self.show_layers(plan, [bars], "Black bars", "For the whole video")
        found = next((n for n, (ratio, _) in enumerate(self.RATIOS) if abs(ratio - bars.settings.ratio) < 0.006), len(self.RATIOS))
        self.ratios.setCurrentIndex(found)
        self.show_moment(always=True)


class SoundPage(LayerPage):
    """Music and sound effects."""

    def __init__(self, commands: Commands):
        super().__init__(commands)
        self.add_fields(
            volume=Field("Volume", 0, 4, 0.3, far=1.5, **PERCENT),
            fade_in=Field("Fade in", 0, 20, 0, unit=" s", decimals=1, far=5),
            fade_out=Field("Fade out", 0, 20, 0, unit=" s", decimals=1, far=5),
            source_start=Field("Starts at", 0, 3600, 0, unit=" s", decimals=1, far=60, tip="Where in the file it starts"),
        )
        self.with_marks(self.fields, SoundSettings.MOVES)
        self.duck = Field("Lower it", 0, 1, 0.6, tip="How much quieter the music gets when someone speaks", **PERCENT)
        self.duck.changed.connect(lambda value: commands.set_layers(self.ids, {"duck": value}, "music under speech"))
        f = self.fields
        self.column.addWidget(Section("Sound", f["volume"], f["fade_in"], f["fade_out"], f["source_start"]))
        self.under = Section("When someone speaks", self.duck)
        self.column.addWidget(self.under)
        self.finish()

    def show_sounds(self, plan: EditPlan, sounds: list[LayerEdit], media: dict[str, MediaItem]) -> None:
        music = sounds[0].type == "music"
        item = media.get(sounds[0].settings.media_id)
        name = item.path.stem if item else "Missing file"
        self.fields["volume"].normal = 0.3 if music else 1
        if item:
            self.fields["source_start"].set_far(max(1.0, item.duration - 0.5))
        self.show_layers(plan, sounds, name if len(sounds) == 1 else f"{len(sounds)} sounds", "Music" if music else "Sound effect")
        self.under.setVisible(music)
        if music:
            self.duck.show_value(sounds[0].settings.duck)
        self.show_moment(always=True)


class CleanupPage(LayerPage):
    def __init__(self, commands: Commands):
        super().__init__(commands)
        self.add_fields(
            noise=Field("Less noise", 0, 1, 0.7, tip="Takes away hiss, hum and fans", **PERCENT),
            even=Field("Even voice", 0, 1, 0.6, tip="Quiet and loud speech come closer together", **PERCENT),
        )
        self.normal = QCheckBox("Same loudness as other videos")
        self.loudness = Field("Loudness", -30, -8, -14, unit=" LUFS", near=-24, far=-9, tip="Most websites play videos at about -14")
        self.normal.clicked.connect(lambda on: commands.set_layers(self.ids, {"loudness": -14.0 if on else None}, "loudness"))
        self.loudness.changed.connect(lambda value: commands.set_layers(self.ids, {"loudness": value}, "loudness"))
        f = self.fields
        self.column.addWidget(Section("Voice", f["noise"], f["even"]))
        self.column.addWidget(Section("The whole video", self.normal, self.loudness))
        self.finish()

    def show_cleanup(self, plan: EditPlan, cleanup: LayerEdit) -> None:
        self.show_layers(plan, [cleanup], "Sound cleanup", "For the whole video")
        self.times.hide()
        wanted = cleanup.settings.loudness
        self.normal.setChecked(wanted is not None)
        self.loudness.setEnabled(wanted is not None)
        self.loudness.show_value(-14 if wanted is None else wanted)
