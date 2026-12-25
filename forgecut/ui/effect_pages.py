"""The Inspector pages of zooms, framing, music, sound effects and the sound cleanup."""

from PySide6.QtWidgets import QCheckBox, QHBoxLayout, QWidget

from ..plan.effects import frame_at
from ..plan.schema import EditPlan, LayerEdit
from ..plan.timing import Arrangement, span
from ..project.model import MediaItem
from .commands import Commands
from .fields import Field, Section
from .page import Page
from .subtitles import Choice, TimeBox
from .widgets import Button, label

PERCENT = dict(show_as=100, unit=" %")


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
        self.style.activated.connect(lambda _: commands.set_layers(self.ids, {"style": self.style.currentData()}, "kind of zoom"))
        self.add_fields(
            strength=Field("Strength", 1, 4, 1.2, far=2, tip="100 % is no zoom", **PERCENT),
            focus_x=Field("Left, right", 0, 1, 0.5, **PERCENT),
            focus_y=Field("Up, down", 0, 1, 0.5, **PERCENT),
        )
        self.face = Button("Zoom on the face", "follow")
        self.face.clicked.connect(lambda: commands.focus_on_face(self.ids))
        self.column.addWidget(Section("Zoom", self.style, self.fields["strength"]))
        self.column.addWidget(Section("Where it zooms", self.fields["focus_x"], self.fields["focus_y"], label("Or drag the point on the preview.", "hint", wrap=True), self.face))
        self.finish()

    def show_zooms(self, plan: EditPlan, zooms: list[LayerEdit]) -> None:
        self.show_layers(plan, zooms, "Zoom" if len(zooms) == 1 else f"{len(zooms)} zooms")
        self.style.setCurrentIndex(self.style.findData(zooms[0].settings.style))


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
