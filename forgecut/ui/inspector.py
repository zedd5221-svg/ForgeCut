"""The Inspector: every setting of what is selected on the timeline, or else the facts of the file."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFormLayout, QGridLayout, QHBoxLayout, QMenu, QScrollArea, QStackedWidget, QWidget

from ..captions.edits import find_line
from ..captions.look import look_of, style_of
from ..captions.shown import Shown
from ..plan.describe import CUT_NAMES, clip_text
from ..plan.effects import frame_of
from ..plan.marks import RAMPS
from ..plan.schema import ClipSettings, EditPlan
from ..plan.timing import Arrangement, Placed, plays
from ..project.model import MediaItem
from . import theme
from .commands import Commands
from .effect_pages import BarsPage, CleanupPage, ColorPage, EffectPage, FramePage, GraphicPage, OverlayPage, SoundPage, TransitionPage, ZoomPage
from .fields import Field, Section
from .node_page import NodePage
from .page import Page
from .room_pages import CameraPage, NullPage
from .subtitles import Choice, LineBox, Look, TimeBox
from .icons import icon
from .widgets import Button, Empty, clock, file_size, label


def media_facts(item: MediaItem) -> list[tuple[str, str]]:
    if item.kind == "image":
        shape = "Vertical" if item.height > item.width else "Square" if item.width == item.height else "Horizontal"
        folder = str(item.path.parent).replace("\\", "\\\u200b")
        return [("Picture", f"{item.width} × {item.height}"), ("Shape", shape), ("File type", item.video_codec.upper()), ("File size", file_size(item.size)), ("Folder", folder)]
    if item.kind == "model":
        return [("3D model", item.video_codec.upper()), ("File size", file_size(item.size)), ("Folder", str(item.path.parent).replace("\\", "\\\u200b"))]
    facts = [("Length", clock(item.duration))]
    if item.kind == "video":
        shape = "Vertical" if item.vertical else "Square" if item.width == item.height else "Horizontal"
        rate = f"{item.fps:g} fps" + (", changes during the video" if item.variable_fps else "")
        facts += [("Picture", f"{item.width} × {item.height}"), ("Shape", shape), ("Frame rate", rate), ("Video type", item.video_codec.upper())]
    if item.has_audio:
        channels = {1: "mono", 2: "stereo"}.get(item.channels, f"{item.channels} channels")
        facts.append(("Sound", f"{item.audio_codec.upper()}, {item.sample_rate / 1000:g} kHz, {channels}"))
    else:
        facts.append(("Sound", "None"))
    folder = str(item.path.parent).replace("\\", "\\\u200b")  # lets a long path continue on the next line
    return [*facts, ("File size", file_size(item.size)), ("Folder", folder)]


def scrolled(page: QWidget) -> QScrollArea:
    scroll = QScrollArea(widgetResizable=True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    scroll.setWidget(page)
    return scroll


BETWEEN = {"none": "Frame generation: off", "mix": "Frame generation: mix two pictures", "make": "Frame generation: make new pictures"}
SLOW = "In slow motion the same picture is shown more than once. Frame generation makes new ones in between, so it stays smooth."


def _repeats(clip: Placed, item: MediaItem, fps: float) -> bool:
    """Somewhere it is so slow that there are fewer pictures in the file than in the video."""
    curve = next((c for c in clip.settings.curves if c.name == "speed"), None)
    slowest = min(m.value for m in curve.marks) if curve else clip.settings.speed
    return bool(item.fps) and slowest * item.fps < fps * 0.8


class ClipPage(Page):
    def __init__(self, commands: Commands):
        super().__init__(commands)
        self.start, self.end = TimeBox("Start in the file"), TimeBox("End in the file")
        for box in (self.start, self.end):
            box.valueChanged.connect(self._trimmed)
        times = QHBoxLayout()
        times.setSpacing(6)
        times.addWidget(label("From", "muted"))
        times.addWidget(self.start, 1)
        times.addWidget(label("to", "muted"))
        times.addWidget(self.end, 1)
        self.column.addLayout(times)
        self._times = times
        percent = dict(show_as=100, unit=" %")
        self.fields = {
            "speed": Field("Speed", 0.1, 10, 1, unit="x", decimals=2, near=0.25, far=4, log=True, tip="The voice keeps its pitch"),
            "volume": Field("Volume", 0, 4, 1, far=2, **percent),
            "fade_in": Field("Fade in", 0, 10, 0, unit=" s", decimals=1, far=3, tip="Of the sound"),
            "fade_out": Field("Fade out", 0, 10, 0, unit=" s", decimals=1, far=3, tip="Of the sound"),
            "scale": Field("Size", 0.1, 10, 1, near=0.25, far=4, log=True, **percent),
            "x": Field("Left, right", -1, 1, 0, **percent),
            "y": Field("Up, down", -1, 1, 0, **percent),
            "rotation": Field("Turn", -180, 180, 0, unit="°", decimals=1),
            "left": Field("Left", 0, 0.95, 0, **percent),
            "right": Field("Right", 0, 0.95, 0, **percent),
            "top": Field("Top", 0, 0.95, 0, **percent),
            "bottom": Field("Bottom", 0, 0.95, 0, **percent),
            "motion_blur": Field("Motion blur", 0, 1, 0, tip="What moves is blurred, like by a slow shutter", **percent),
        }
        self.with_marks(self.fields, ClipSettings.MOVES)
        for name, field in self.fields.items():
            field.changed.connect(lambda value, n=name: self._do.set_clips(self.ids, {n: value}, n.replace("_", " ")))
        f = self.fields
        self._sound = Section("Sound", f["volume"], f["fade_in"], f["fade_out"])
        self._picture = Section("Picture", f["scale"], f["x"], f["y"], f["rotation"])
        self._crop = Section("Crop", f["left"], f["right"], f["top"], f["bottom"])
        self.ramps = Button("Speed ramp…", "ramp", tip="Ready-made ways for the speed to change. After that, shape them in the graph")
        self.ramps.setMenu(self._ramps_menu())
        self.between = Choice("Frame generation: the pictures between two pictures of the file")
        for way, name in BETWEEN.items():
            self.between.addItem(name, way)
        self.between.setToolTip("For slow motion: what is shown between two pictures of the file")
        self.between.activated.connect(lambda _: commands.set_clips(self.ids, {"between": self.between.currentData()}, "frame generation"))
        self.slow = label(SLOW, "hint", wrap=True)
        self._film = Section("Frame generation and blur", self.between, self.slow, f["motion_blur"])
        for part in (Section("Time", f["speed"], self.ramps), self._film, self._sound, self._picture, self._crop):
            self.column.addWidget(part)
        self.more = QWidget()
        row = QHBoxLayout(self.more)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(6)
        for kind, name, tip in (("transform", "X, Y, Z…", "A Transform effect over this clip: zoom, move, turn and tilt by hand"), ("blur", "Blur…", "A Blur effect over this clip")):
            button = Button(name, "zoom" if kind == "transform" else "drop", tip=tip)
            button.clicked.connect(lambda _=False, k=kind: commands.effect_on_clip(self.ids[0], k))
            row.addWidget(button, 1)
        self.framing = Button("Change the framing", "frame", tip="Which part of the picture is in the frame")
        self.framing.clicked.connect(lambda: self._do.editor.select([self._frame]))
        self.column.insertWidget(self.column.indexOf(self._picture), self.framing)
        self.colors = Button("Colors of this clip", "color", tip="A look, brightness and more, only for this clip")
        self.colors.clicked.connect(lambda: self._do.color(clip_ids=self.ids))
        self.column.insertWidget(self.column.indexOf(self.framing), self.colors)
        self.column.insertWidget(self.column.indexOf(self.colors), self.more)
        everything = Button("Reset everything")
        everything.clicked.connect(lambda: self._do.set_clips(self.ids, ClipSettings().model_dump(), "reset clip"))
        self.reset = everything
        self.column.addWidget(everything)
        self.column.addStretch()

    def _ramps_menu(self) -> QMenu:
        menu = QMenu(self)
        for kind, (name, _) in RAMPS.items():
            menu.addAction(name).triggered.connect(lambda _=False, k=kind: self._do.ramp(self.ids, k))
        menu.addSeparator()
        menu.addAction("Always the same speed").triggered.connect(lambda: self._do.clear_marks(self.ids, "speed"))
        return menu

    def show_clips(self, plan: EditPlan, clips: list, media: dict[str, MediaItem]) -> None:
        self._showing = True
        order, first = Arrangement(plan), clips[0]
        placed = [order.clip(c.id) for c in clips]
        settings = placed[0].settings if placed[0] else first.settings
        name = media[first.media_id].path.stem if first.media_id in media else "Missing file"
        length = sum(p.length for p in placed if p)
        special = clip_text(settings) if settings != ClipSettings() else ""
        self.show_head(clips, name if len(clips) == 1 else f"{len(clips)} clips", f"{length:.1f} s" + (f", {special[0].lower()}{special[1:]}" if special and len(clips) == 1 else ""))
        for box, value in ((self.start, first.start), (self.end, first.end)):
            box.setVisible(len(clips) == 1)
            box.setValue(value)
            box.setEnabled(placed[0] is not None)
        for number in (0, 2):
            self._times.itemAt(number).widget().setVisible(len(clips) == 1)
        values = settings.model_dump() | settings.crop.model_dump()
        for field_name, field in self.fields.items():
            field.show_value(values[field_name])
        items = [media.get(c.media_id) for c in clips]
        self._sound.setVisible(any(i and i.has_audio for i in items))
        for part in (self._picture, self._crop, self._film, self.colors):
            part.setVisible(any(i and i.kind == "video" for i in items))
        self.more.setVisible(len(clips) == 1 and self._picture.isVisibleTo(self))
        self.between.setCurrentIndex(self.between.findData(settings.between))
        self.slow.setVisible(settings.between == "none" and bool(placed[0] and items[0]) and _repeats(placed[0], items[0], self._do.shape.fps))
        frame = frame_of(plan, first.id) if len(clips) == 1 else None
        self._frame = frame.id if frame else ""
        self.framing.setVisible(frame is not None)
        self.reset.setEnabled(any(p and p.settings != ClipSettings() for p in placed))
        self.show_moment(always=True)
        self._showing = False

    _showing = False

    def _trimmed(self) -> None:
        if not self._showing and len(self.ids) == 1:
            self._do.trim(self.ids[0], self.start.value(), max(self.end.value(), self.start.value()))


class WordTimes(QWidget):
    """When every word of a subtitle is spoken."""

    changed = Signal(int, float, float)
    marked = Signal(int, bool)  # an important word

    def __init__(self):
        super().__init__()
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(6)
        self._grid.setVerticalSpacing(4)
        self._grid.setColumnStretch(0, 1)
        self._rows: list[tuple] = []
        self._showing = False

    def show_line(self, line: Shown) -> None:
        self._showing = True
        while len(self._rows) < len(line.words):
            number = len(self._rows)
            text, start, end = label(), TimeBox("Start of the word"), TimeBox("End of the word")
            for box in (start, end):
                box.setFixedWidth(84)
                box.valueChanged.connect(lambda _, n=number: self._said(n))
            star = Button(icon_name="star", tip="Important word: it gets its own color")
            star.setProperty("small", True)
            star.clicked.connect(lambda _=False, n=number: self.marked.emit(n, not self._strong[n]))
            for column, part in enumerate((text, start, end, star)):
                self._grid.addWidget(part, number, column)
            self._rows.append((text, start, end, star))
        marks = style_of(line.settings.style).marks_strong
        self._strong = [word.strong for word in line.words]
        for number, row in enumerate(self._rows):
            for part in row:
                part.setVisible(number < len(line.words) and (part is not row[3] or marks))
            if number < len(line.words):
                word = line.words[number]
                row[0].setText(word.text)
                row[1].setValue(word.start)
                row[2].setValue(word.end)
                row[3].setIcon(icon("star_full" if word.strong else "star", theme.ACCENT if word.strong else theme.MUTED))
                row[3].setAccessibleName(f"{word.text}: important word" + (", on" if word.strong else ""))
        self._showing = False

    def _said(self, number: int) -> None:
        if not self._showing:
            _, start, end, _ = self._rows[number]
            self.changed.emit(number, start.value(), end.value())


class CaptionPage(Page):
    def __init__(self, commands: Commands):
        super().__init__(commands)
        self.line = LineBox(commands)
        self.words = WordTimes()
        self.words.changed.connect(lambda number, start, end: commands.set_word(self.ids, number, start, end))
        self.words.marked.connect(lambda number, strong: commands.set_strong(self.ids, number, strong))
        self.look = Look()
        self.look.changed.connect(lambda changes, kind: commands.restyle(changes, f"{kind} {self.ids[0]}", self.ids))
        self.for_all = Button("Use this look for all subtitles", tip="Every subtitle gets this font, size, place and colors")
        self.for_all.clicked.connect(lambda: commands.restyle(look_of(self._settings), "look for all"))
        self.column.addWidget(self.line)
        self.column.addWidget(Section("Words", self.words))
        self.column.addWidget(Section("Look", self.look, self.for_all))
        self.column.addStretch()

    def show_caption(self, plan: EditPlan, captions: list, line: Shown | None, vertical: bool) -> None:
        self.show_head(captions, "Subtitle", "" if line else "Turned off")
        self._settings = captions[0].settings
        self.line.setVisible(line is not None)
        self.words.parentWidget().setVisible(line is not None)
        if line:
            self.line.show_line(line)
            self.words.show_line(line)
        self.look.show_look(self._settings, vertical)


class CutPage(Page):
    """What was removed, and the way back."""

    def __init__(self, commands: Commands):
        super().__init__(commands)
        self.back = Button("Bring it back", "restore", primary=True)
        self.back.clicked.connect(lambda: commands.restore(self.ids))
        self.column.insertWidget(1, self.back)
        self.parts = label(name="muted", wrap=True)
        self.column.addWidget(self.parts)
        self.column.addStretch()
        self.on.hide()

    def show_cuts(self, cuts: list) -> None:
        kind = CUT_NAMES[cuts[0].settings.kind] if cuts[0].type == "cut" else "Clip that is turned off"
        length = sum(c.end - c.start for c in cuts)
        self.show_head(cuts, kind if len(cuts) == 1 else f"{len(cuts)} removed parts", f"{length:.1f} s")
        self.parts.setText("\n".join(f"{c.end - c.start:.1f} s  {c.reason}" for c in cuts) if len(cuts) > 1 else "")
        self.parts.setVisible(len(cuts) > 1)


class MixedPage(Page):
    def __init__(self, commands: Commands):
        super().__init__(commands)
        delete = Button("Delete", "trash")
        delete.clicked.connect(commands.delete)
        self.column.addWidget(delete)
        self.column.addStretch()

    def show_edits(self, edits: list) -> None:
        self.show_head(edits, f"{len(edits)} things selected", "Turn them off, lock or delete them together")


class Inspector(QStackedWidget):
    EMPTY, FACTS, CLIP, CAPTION, CUT, MIXED, ZOOM, FRAME, SOUND, CLEANUP, TRANSITION, COLOR, BARS, GRAPHIC, OVERLAY, EFFECT, BOX, NULL, CAMERA = range(19)

    def __init__(self, commands: Commands):
        super().__init__()
        self._do = commands
        self._item: MediaItem | None = None
        self._facts = QWidget()
        self._form = QFormLayout(self._facts)
        self._form.setContentsMargins(4, 12, 4, 4)
        self._form.setHorizontalSpacing(16)
        self._form.setVerticalSpacing(10)
        self._form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        self.clip, self.caption, self.cut, self.mixed = ClipPage(commands), CaptionPage(commands), CutPage(commands), MixedPage(commands)
        self.zoom, self.frame, self.sound, self.cleanup = ZoomPage(commands), FramePage(commands), SoundPage(commands), CleanupPage(commands)
        self.transition, self.color, self.bars, self.graphic = TransitionPage(commands), ColorPage(commands), BarsPage(commands), GraphicPage(commands)
        self.over, self.effect, self.box = OverlayPage(commands), EffectPage(commands), NodePage(commands)
        self.null, self.camera = NullPage(commands), CameraPage(commands)
        self.addWidget(Empty("sliders", "Nothing selected", "Select a file to see its details."))
        for page in (self._facts, self.clip, self.caption, self.cut, self.mixed, self.zoom, self.frame, self.sound, self.cleanup, self.transition, self.color, self.bars, self.graphic, self.over, self.effect, self.box, self.null, self.camera):
            self.addWidget(scrolled(page))
        commands.editor.selection_changed.connect(self.refresh)
        commands.node_changed.connect(self.refresh)

    def show_item(self, item: MediaItem | None) -> None:
        self._item = item
        while self._form.rowCount():
            self._form.removeRow(0)
        for name, value in media_facts(item) if item else []:
            shown = label(value, wrap=True)
            self._form.addRow(label(name, "muted"), shown)
        self.refresh()

    def refresh(self) -> None:
        """The selection or the plan changed."""
        plan, media = self._do.plan, self._do.media()
        chosen = self._do.edits(self._do.editor.selected)
        page = self._page_for(plan, media, chosen) if chosen else None
        self.setCurrentIndex(page if page is not None else self.FACTS if self._item else self.EMPTY)

    def show_moment(self) -> None:
        """The playhead moved: settings with marks have another value now."""
        page = self.currentWidget()
        if self.isVisible() and isinstance(page, QScrollArea) and isinstance(page.widget(), Page):
            page.widget().show_moment()

    def _page_for(self, plan: EditPlan, media: dict[str, MediaItem], chosen: list) -> int:
        kinds = {("cut" if not plays(e) else "clip") if e.type in ("clip", "cut") else e.type for e in chosen}
        if kinds == {"clip"}:
            self.clip.show_clips(plan, chosen, media)
            return self.CLIP
        if kinds == {"cut"}:
            self.cut.show_cuts(chosen)
            return self.CUT
        if kinds == {"caption"}:
            line = find_line(plan, [e.id for e in chosen])
            if len(chosen) == 1 or (line and {e.id for e in chosen} <= set(line.ids)):
                shape = self._do.shape
                self.caption.show_caption(plan, chosen, line, shape.height > shape.width)
                return self.CAPTION
        if kinds == {"zoom"}:
            self.zoom.show_zooms(plan, chosen)
            return self.ZOOM
        if kinds == {"reframe"} and len(chosen) == 1:
            self.frame.show_frame(plan, chosen[0])
            return self.FRAME
        if kinds in ({"music"}, {"sound"}):
            self.sound.show_sounds(plan, chosen, media)
            return self.SOUND
        if kinds == {"cleanup"}:
            self.cleanup.show_cleanup(plan, chosen[0])
            return self.CLEANUP
        if kinds == {"transition"}:
            self.transition.show_transitions(plan, chosen)
            return self.TRANSITION
        if kinds == {"graphic"}:
            self.graphic.show_graphics(plan, chosen)
            return self.GRAPHIC
        if kinds == {"overlay"}:
            self.over.show_overlays(plan, chosen, media)
            return self.OVERLAY
        if kinds == {"null"}:
            self.null.show_nulls(plan, chosen)
            return self.NULL
        if kinds == {"camera"}:
            self.camera.show_cameras(plan, chosen)
            return self.CAMERA
        if kinds == {"effect"} and (fused := self._do.fusion) and (box := fused.settings.comp.node(self._do.node)):
            self.box.show_box(fused, box, media)
            return self.BOX
        if kinds == {"effect"}:
            self.effect.show_effects(plan, chosen)
            return self.EFFECT
        if kinds == {"color"}:
            self.color.show_colors(plan, chosen)
            return self.COLOR
        if kinds == {"bars"}:
            self.bars.show_bars(plan, chosen[0])
            return self.BARS
        self.mixed.show_edits(chosen)
        return self.MIXED
