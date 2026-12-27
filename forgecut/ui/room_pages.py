"""The Inspector pages of nulls and the camera, and the part of the pages of overlays and effects that says where they
stand in the room: which null they follow, how deep they are, and whether the camera moves them."""

from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QLineEdit, QWidget

from ..plan.cameras import MOVES, NULLS
from ..plan.effects import can_follow, followers
from ..plan.schema import CameraSettings, EditPlan, LayerEdit, NullSettings
from .commands import Commands
from .effect_pages import PERCENT, LayerPage
from .fields import Field, Section
from .subtitles import Choice
from .widgets import Button, label

DEPTH = dict(show_as=100, near=-1.2, far=3, tip="0 is the usual place. Below 0 it is nearer to you: with a camera it moves more. Above 0 it is farther away")
TILT = dict(unit="°", near=-60, far=60)
EDGES = {"mirror": "Beside the video: a mirror", "stretch": "Beside the video: its edge", "black": "Beside the video: black"}
LENSES = ((18, "18 mm, very deep"), (24, "24 mm, deep"), (35, "35 mm"), (50, "50 mm, normal"), (85, "85 mm, flat"), (135, "135 mm, very flat"))


class Follows(Choice):
    """Which null these layers go along with."""

    def __init__(self, commands: Commands):
        super().__init__("The null that it follows")
        self._do, self._ids = commands, ()
        self.setToolTip("It moves, grows and turns together with this null, from how both are now")
        self.activated.connect(self._chosen)

    def show_for(self, layers: list[LayerEdit]) -> None:
        self._ids = tuple(l.id for l in layers)
        self.clear()
        self.addItem("Follows nobody", None)
        for null_id, name in self._do.nulls(self._ids):
            self.addItem(f"Follows {name}", null_id)
        self.addItem("Follow a new null", "")
        tied = {l.follows.id if l.follows else None for l in layers}
        self.setCurrentIndex(max(0, self.findData(next(iter(tied)))) if len(tied) == 1 else -1)

    def _chosen(self, _number: int) -> None:
        chosen = self.currentData()
        self._do.add_null() if chosen == "" else self._do.follow(self._ids, chosen)


class Moves(QWidget):
    """A ready-made move, and the whole of it softer or stronger."""

    def __init__(self, commands: Commands, page: LayerPage, name: str, moves: dict):
        super().__init__()
        self.choice = Choice(name)
        self.choice.setMaxVisibleItems(17)
        for move in moves.values():
            self.choice.addItem(move.name, move.id)
            self.choice.setItemData(self.choice.count() - 1, move.about, 3)  # the tip of the row
        self.choice.activated.connect(lambda _: commands.change_move(page.ids, self.choice.currentData()))
        self.softer, self.more = Button("Softer", tip="The whole move is smaller"), Button("Stronger", tip="The whole move is larger")
        self.softer.clicked.connect(lambda: commands.stronger(page.ids, 0.8))
        self.more.clicked.connect(lambda: commands.stronger(page.ids, 1.25))
        row = QHBoxLayout(self)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        row.addWidget(self.choice, 1)
        for button in (self.softer, self.more):
            button.setProperty("segment", True)
            row.addWidget(button)


class NullPage(LayerPage):
    def __init__(self, commands: Commands):
        super().__init__(commands)
        self.name = QLineEdit(maxLength=40)
        self.name.setAccessibleName("Name of the null")
        self.name.setPlaceholderText("Name of the null")
        self.name.editingFinished.connect(self._named)
        self.column.insertWidget(1, self.name)
        self.who = label(name="muted", wrap=True)
        self.show_them = Button("Select what follows it", "link")
        self.show_them.clicked.connect(lambda: commands.editor.select([l.id for l in followers(commands.plan, self.ids[0])]))
        self.column.addWidget(Section("What follows it", self.who, self.show_them))
        self.moves = Moves(commands, self, "How the null moves", NULLS)
        self.column.addWidget(Section("Ready-made", self.moves))
        self.add_fields(
            x=Field("Left, right", -2, 3, 0.5, near=0, far=1, **PERCENT),
            y=Field("Up, down", -2, 3, 0.5, near=0, far=1, **PERCENT),
            size=Field("Size", 0.02, 20, 1, near=0.1, far=4, log=True, **PERCENT),
            turn=Field("Turn", -3600, 3600, 0, near=-180, far=180, unit="°"),
            depth=Field("Depth", -1.8, 12, 0, **DEPTH),
            tilt_x=Field("Tilt back", -85, 85, 0, **TILT),
            tilt_y=Field("To the side", -85, 85, 0, **TILT),
            wiggle=Field("Wiggle", 0, 1, 0, tip="Moves around its place by chance", **PERCENT),
            wiggle_speed=Field("Speed of it", 0, 1, 0.35, **PERCENT),
        )
        self.with_marks(self.fields, NullSettings.MOVES)
        f = self.fields
        self.drag = label("Or drag the cross on the preview. The mouse wheel changes the size.", "hint", wrap=True)
        self.column.addWidget(Section("Place", *(f[n] for n in ("x", "y", "size", "turn")), self.drag))
        self.column.addWidget(Section("In the depth", *(f[n] for n in ("depth", "tilt_x", "tilt_y"))))
        self.column.addWidget(Section("By chance", f["wiggle"], f["wiggle_speed"]))
        self.follows = Follows(commands)
        self.whole = QCheckBox("Over the whole video")
        self.whole.clicked.connect(lambda on: commands.spread_effect(self.ids, on))
        self.column.addWidget(Section("Together", self.follows, self.whole))
        self.finish()

    def show_nulls(self, plan: EditPlan, chosen: list[LayerEdit]) -> None:
        one, now = len(chosen) == 1, chosen[0].settings
        self.show_layers(plan, chosen, (now.name.strip() or "Null") if one else f"{len(chosen)} nulls", "A null. It is never seen" if one else "")
        if not self.name.hasFocus() or self._shown_for != self.ids:
            self.name.setText(now.name)
        self._shown_for = self.ids
        self.name.setVisible(one)
        count = len(followers(plan, chosen[0].id)) if one else 0
        self.who.parentWidget().setVisible(one)
        self.who.setText(f"{count} layer{'s' * (count != 1)}" if count else "Nothing yet. Select a title, a picture or an effect, and choose this null in “In the room” in its settings.")
        self.show_them.setVisible(count > 0)
        self.follows.show_for(chosen)
        self.whole.setChecked(all(l.clip_id is None for l in chosen))
        self.times.setVisible(one and chosen[0].clip_id is not None)
        self.moves.choice.setCurrentIndex(-1)
        self.moves.choice.setPlaceholderText("Choose a move…")
        self.show_moment(always=True)

    _shown_for: tuple[str, ...] = ()

    def _named(self) -> None:
        text, now = " ".join(self.name.text().split()), self._do.edits(self.ids)
        if now and text and text != now[0].settings.name:
            self._do.set_layers(self.ids, {"name": text}, "name of the null")


class CameraPage(LayerPage):
    def __init__(self, commands: Commands):
        super().__init__(commands)
        self.moves = Moves(commands, self, "Move of the camera", MOVES)
        self.what = label(name="hint", wrap=True)
        self.column.addWidget(Section("Move", self.moves, self.what))
        self.add_fields(
            x=Field("Left, right", -3, 4, 0.5, near=0, far=1, **PERCENT),
            y=Field("Up, down", -3, 4, 0.5, near=0, far=1, **PERCENT),
            z=Field("Forward", -10, 12, 0, show_as=100, near=-2, far=3, tip="Through the depth: what is near grows more than what is far"),
            zoom=Field("Lens zoom", 0.1, 12, 1, near=0.5, far=4, log=True, tip="By the lens only: everything grows the same", **PERCENT),
            turn=Field("Roll", -3600, 3600, 0, near=-180, far=180, unit="°"),
            tilt_x=Field("Up, down", -85, 85, 0, tip="Goes around the picture, over it or under it", **TILT),
            tilt_y=Field("Sideways", -85, 85, 0, tip="Goes around the picture, to the left or the right", **TILT),
            focus=Field("Sharp at", -1.8, 12, 0, show_as=100, near=-1.2, far=3, tip="The depth that is sharp. 0 is the usual place of titles and pictures"),
            blur=Field("Blur", 0, 1, 0, tip="How soft everything is that is nearer or farther", **PERCENT),
            shake=Field("Shake", 0, 1, 0, **PERCENT),
            shake_speed=Field("Speed of it", 0, 1, 0.4, **PERCENT),
            behind=Field("Video depth", 0, 12, 1, show_as=100, far=4, tip="How far the video is behind the titles and pictures. It keeps its size, but moves less"),
            trail=Field("Motion blur", 0, 1, 0.35, tip="When the camera moves quickly", **PERCENT),
            come=Field("Comes in", 0, 20, 0, unit=" s", decimals=1, far=3, tip="How long it takes to get to its place"),
            go=Field("Goes back", 0, 20, 0, unit=" s", decimals=1, far=3, tip="How long it takes to get back at the end"),
        )
        self.with_marks(self.fields, CameraSettings.MOVES)
        f = self.fields
        self.drag = label("Or drag the picture on the preview. The mouse wheel goes forward and back.", "hint", wrap=True)
        self.column.addWidget(Section("Where it is", *(f[n] for n in ("x", "y", "z", "turn")), self.drag))
        self.way = Choice("Around what it turns")
        self.way.addItem("Goes around the picture", "orbit")
        self.way.addItem("Stays, and looks around", "head")
        self.way.activated.connect(lambda _: commands.set_layers(self.ids, {"way": self.way.currentData()}, "way of the camera"))
        self.column.addWidget(Section("Angle", self.way, f["tilt_x"], f["tilt_y"]))
        self.focus_video, self.focus_front = Button("Sharp: the video"), Button("Sharp: in front")
        self.focus_video.clicked.connect(lambda: commands.set_layers(self.ids, {"focus": self._behind}, "focus of the camera"))
        self.focus_front.clicked.connect(lambda: commands.set_layers(self.ids, {"focus": 0.0}, "focus of the camera"))
        line = QWidget()
        row = QHBoxLayout(line)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        for button in (self.focus_video, self.focus_front):
            button.setProperty("segment", True)
            row.addWidget(button)
        self.column.addWidget(Section("Focus", f["blur"], f["focus"], line))
        self.lens, self.edge = Choice("Lens"), Choice("Beside the video")
        self.lens.activated.connect(lambda _: self.lens.currentData() and commands.set_layers(self.ids, {"lens": self.lens.currentData()}, "lens of the camera"))
        for edge, name in EDGES.items():
            self.edge.addItem(name, edge)
        self.edge.activated.connect(lambda _: commands.set_layers(self.ids, {"edge": self.edge.currentData()}, "beside the video"))
        self.column.addWidget(Section("Lens and depth", self.lens, f["zoom"], f["behind"], self.edge))
        self.column.addWidget(Section("Feel", f["shake"], f["shake_speed"], f["trail"], f["come"], f["go"]))
        self.follows = Follows(commands)
        self.whole = QCheckBox("Over the whole video")
        self.whole.clicked.connect(lambda on: commands.spread_effect(self.ids, on))
        self.column.addWidget(Section("Together", self.follows, self.whole))
        self.finish()

    _behind = 1.0

    def show_cameras(self, plan: EditPlan, chosen: list[LayerEdit]) -> None:
        one, now = len(chosen) == 1, chosen[0].settings
        self.show_layers(plan, chosen, "Camera" if one else f"{len(chosen)} cameras", "It sees everything but the subtitles" if one else "")
        self._behind = now.behind
        self.moves.choice.setCurrentIndex(self.moves.choice.findData(now.move or "free"))
        self.what.setText(MOVES[now.move or "free"].about if (now.move or "free") in MOVES else "")
        self.way.setCurrentIndex(self.way.findData(now.way))
        self.edge.setCurrentIndex(self.edge.findData(now.edge))
        self.lens.clear()
        for mm, name in LENSES:
            self.lens.addItem(name, float(mm))
        if self.lens.findData(now.lens) < 0:
            self.lens.addItem(f"{now.lens:g} mm", now.lens)
        self.lens.setCurrentIndex(self.lens.findData(now.lens))
        self.follows.show_for(chosen)
        self.whole.setChecked(all(l.clip_id is None for l in chosen))
        self.times.setVisible(one and chosen[0].clip_id is not None)
        self.show_moment(always=True)


class InRoom(Section):
    """For what lies over the video: a null to follow, the depth, and whether the camera moves it."""

    def __init__(self, commands: Commands, page: LayerPage, tilts: bool):
        self.follows = Follows(commands)
        self.fields = {"depth": Field("Depth", -1.8, 12, 0, **DEPTH)}
        if tilts:
            self.fields |= {"tilt_x": Field("Tilt back", -85, 85, 0, **TILT), "tilt_y": Field("To the side", -85, 85, 0, **TILT)}
        self.flat = QCheckBox("Stays on the screen")
        self.flat.setToolTip("The camera doesn't move it, like the subtitles")
        self.flat.clicked.connect(lambda on: commands.set_flat(page.ids, on))
        super().__init__("In the room", self.follows, *self.fields.values(), self.flat)

    def show_for(self, layers: list[LayerEdit], drawn: bool = True) -> None:
        self.setVisible(all(map(can_follow, layers)))
        self.follows.show_for(layers)
        self.flat.setChecked(all(l.flat for l in layers))
        for field in self.fields.values():
            field.setVisible(drawn)
