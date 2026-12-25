"""The Inspector: every setting of what is selected on the timeline, or else the facts of the file."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFormLayout, QGridLayout, QHBoxLayout, QScrollArea, QStackedWidget, QVBoxLayout, QWidget

from ..captions.edits import find_line
from ..captions.look import look_of
from ..captions.shown import Shown
from ..plan.describe import CUT_NAMES, MAKERS, clip_text
from ..plan.schema import ClipSettings, EditPlan
from ..plan.timing import Arrangement, plays
from ..project.model import MediaItem
from .commands import Commands
from .fields import Field, Section
from .subtitles import LineBox, Look, TimeBox
from .widgets import Button, Empty, clock, file_size, label


def media_facts(item: MediaItem) -> list[tuple[str, str]]:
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


class Page(QWidget):
    """The top of every page: what is selected, who made it and why, and the buttons for every kind of edit."""

    def __init__(self, commands: Commands):
        super().__init__()
        self._do, self.ids = commands, ()
        self.title = label(name="panelTitle", wrap=True)
        self.about = label(name="hint", wrap=True)
        self.on = Button("Turn off", tip="Take it out for now, without losing it")
        self.locked = Button("Lock", tip="Locked edits are never changed by the AI or by Auto Edit")
        for button in (self.on, self.locked):
            button.setProperty("segment", True)
        self.on.clicked.connect(lambda: commands.turn(self.ids, not self._is_on))
        self.locked.clicked.connect(lambda: commands.lock(self.ids, not self._is_locked))
        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        buttons.addWidget(self.on, 1)
        buttons.addWidget(self.locked, 1)
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(4, 10, 6, 6)
        self.column.setSpacing(12)
        head = QVBoxLayout()
        head.setSpacing(3)
        head.addWidget(self.title)
        head.addWidget(self.about)
        self.column.addLayout(head)
        self.column.addLayout(buttons)

    def show_head(self, edits: list, title: str, about: str = "") -> None:
        self.ids = tuple(e.id for e in edits)
        first = edits[0]
        made = {"Auto": "Made by Auto Edit", "AI": "Made by the AI", "Manual": ""}[MAKERS[first.made_by]]
        self.title.setText(title)
        text = " · ".join(part for part in (about, made, first.reason) if part)
        self.about.setText(text)
        self.about.setVisible(bool(text))
        self._is_on, self._is_locked = first.enabled, all(e.locked for e in edits)
        self.on.setText("Turn off" if self._is_on else "Turn on")
        self.locked.setText("Unlock" if self._is_locked else "Lock")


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
        }
        for name, field in self.fields.items():
            field.changed.connect(lambda value, n=name: self._do.set_clips(self.ids, {n: value}, n.replace("_", " ")))
        f = self.fields
        self._sound = Section("Sound", f["volume"], f["fade_in"], f["fade_out"])
        self._picture = Section("Picture", f["scale"], f["x"], f["y"], f["rotation"])
        self._crop = Section("Crop", f["left"], f["right"], f["top"], f["bottom"])
        for part in (Section("Time", f["speed"]), self._sound, self._picture, self._crop):
            self.column.addWidget(part)
        everything = Button("Reset everything")
        everything.clicked.connect(lambda: self._do.set_clips(self.ids, ClipSettings().model_dump(), "reset clip"))
        self.reset = everything
        self.column.addWidget(everything)
        self.column.addStretch()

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
        for part in (self._picture, self._crop):
            part.setVisible(any(i and i.kind == "video" for i in items))
        self.reset.setEnabled(any(p and p.settings != ClipSettings() for p in placed))
        self._showing = False

    _showing = False

    def _trimmed(self) -> None:
        if not self._showing and len(self.ids) == 1:
            self._do.trim(self.ids[0], self.start.value(), max(self.end.value(), self.start.value()))


class WordTimes(QWidget):
    """When every word of a subtitle is spoken."""

    changed = Signal(int, float, float)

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
            for column, part in enumerate((text, start, end)):
                self._grid.addWidget(part, number, column)
            self._rows.append((text, start, end))
        for number, row in enumerate(self._rows):
            for part in row:
                part.setVisible(number < len(line.words))
            if number < len(line.words):
                word = line.words[number]
                row[0].setText(word.text)
                row[1].setValue(word.start)
                row[2].setValue(word.end)
        self._showing = False

    def _said(self, number: int) -> None:
        if not self._showing:
            _, start, end = self._rows[number]
            self.changed.emit(number, start.value(), end.value())


class CaptionPage(Page):
    def __init__(self, commands: Commands):
        super().__init__(commands)
        self.line = LineBox(commands)
        self.words = WordTimes()
        self.words.changed.connect(lambda number, start, end: commands.set_word(self.ids, number, start, end))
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
    EMPTY, FACTS, CLIP, CAPTION, CUT, MIXED = range(6)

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
        self.addWidget(Empty("sliders", "Nothing selected", "Select a file to see its details."))
        for page in (self._facts, self.clip, self.caption, self.cut, self.mixed):
            self.addWidget(scrolled(page))
        commands.editor.selection_changed.connect(self.refresh)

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
        self.mixed.show_edits(chosen)
        return self.MIXED
