"""The window for a coding edit: choose a song, check its words, and make as many versions as you like. Each one is different."""

import logging
import random
import threading
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np
from PySide6.QtCore import QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QPainter
from PySide6.QtWidgets import QCheckBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QLineEdit, QMenu, QPlainTextEdit, QProgressBar, QScrollArea, QVBoxLayout, QWidget

from ..analysis.analyzer import Analyzer
from ..analysis.models import SpeechModel
from ..analysis.result import Analysis
from ..coding import make
from ..coding.camera import STYLES as CAMERAS
from ..coding.languages import LANGUAGES
from ..coding.make import SHAPES, Design, Sung, Wishes
from ..coding.themes import OWN, names, theme_of, three
from ..coding.typed import typed
from ..coding.write import rewritten
from ..core.ffmpeg import FFmpegError
from ..core.settings import Settings
from ..fx.coding import BACKS
from ..fx.kinds import KINDS
from ..plan.schema import CodeLine, EditPlan, EffectSettings, Format
from ..plan.timing import Arrangement, songs_of
from ..playback.pictures import Scene
from ..playback.player import EditPlayer
from ..project.model import MediaItem
from ..render.sound import open_sound, unpack
from . import theme
from .analysis import STEPS, LanguageBox, TimeList
from .fields import Field
from .icons import icon
from .knobs import slider
from .subtitles import Choice, ColorButton, FontBox, Slide, TimeBox
from .widgets import Button, Notice, OneLine, clock, file_size, label

log = logging.getLogger(__name__)
PARTS = {"15": "The best 15 seconds", "30": "The best 30 seconds", "45": "The best 45 seconds", "60": "The best 60 seconds", "whole": "The whole song", "own": "From here to there"}
SHAPE_NAMES = {"9:16": "Upright, 9:16", "16:9": "Wide, 16:9", "1:1": "Square, 1:1", "4:5": "Upright, 4:5"}
PLACES = {"new": "As a new video", "end": "After my video", "over": "Over my video, with the song", "instead": "Instead of my video"}
EXTRAS = {"": "Nothing beside it", "error": "An error", "suggest": "A menu of words", "ghost": "A pale suggestion", "select": "Marked"}
KNOBS = ("size", "amount", "angle", "strength", "speed", "blur")
LOOKS = {"language": "Written in", "skin": "Colors", "way": "Camera", "shape": "Behind it"}
MOST = 40  # versions that can be gone back to
LONGEST = 8000  # letters of a song: Windows doesn't start a program with much more


@dataclass(frozen=True)
class Base:
    """The edit it is made for. With an `effect_id`, a coding edit in it is changed."""

    plan: EditPlan
    media: dict[str, MediaItem]
    files: dict[str, Path] = field(default_factory=dict)
    sounds: dict[str, np.ndarray] = field(default_factory=dict)
    effect_id: str = ""
    volume: float = 0.8

    @property
    def settings(self) -> EffectSettings | None:
        return next((l.settings for l in self.plan.layers if l.id == self.effect_id), None)


@dataclass(frozen=True)
class Wanted:
    """What the user wants to have."""

    settings: EffectSettings
    place: str  # one of PLACES. It doesn't count when a coding edit is changed
    shape: Format | None
    effect_id: str = ""


def last_designs(settings: Settings) -> list[Design]:
    """The ones that were made last, so the next one looks different."""
    found = settings.get("coding_last", [])
    return [Design(*map(str, one)) for one in found if isinstance(one, list) and len(one) == 4] if isinstance(found, list) else []


def keep_designs(settings: Settings, designs: list[Design]) -> None:
    settings.set("coding_last", [[d.language, d.skin, d.way, d.shape] for d in designs])


class Stage(QWidget):
    """Where it plays."""

    clicked = Signal()
    resized = Signal()

    def __init__(self):
        super().__init__()
        self.setMinimumSize(330, 330)
        self.setAccessibleName("Your coding edit")
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self._image, self.text = QImage(), ""

    def show_picture(self, image: QImage) -> None:
        self._image = image
        self.update()

    def say(self, text: str) -> None:
        """Instead of a picture."""
        self.text = text
        self.update()

    def room(self, wide: int, high: int) -> QSize:
        """How large a picture of this shape is here, in real pixels."""
        return QSize(wide, high).scaled(self.size() * self.devicePixelRatioF(), Qt.AspectRatioMode.KeepAspectRatio)

    def mousePressEvent(self, _event):
        self.clicked.emit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.resized.emit()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform)
        painter.fillRect(self.rect(), QColor(theme.STAGE))
        if self.text:
            painter.setPen(QColor(theme.MUTED))
            painter.drawText(self.rect().adjusted(30, 0, -30, 0), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self.text)
        elif not self._image.isNull():
            size = self._image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
            box = QRectF(0, 0, size.width(), size.height())
            box.moveCenter(QRectF(self.rect()).center())
            painter.drawImage(box, self._image)


def _card(title: str, *parts, column: QVBoxLayout | None = None) -> QFrame:
    card = QFrame()
    card.setObjectName("card")
    inside = QVBoxLayout(card)
    inside.setContentsMargins(12, 9, 12, 11)
    inside.setSpacing(7)
    inside.addWidget(label(title, "cardTitle"))
    for part in parts:
        inside.addWidget(part) if isinstance(part, QWidget) else inside.addLayout(part)
    if column is not None:
        column.addWidget(card)
    return card


def _row(*parts, stretch: tuple[int, ...] = (0,)) -> QHBoxLayout:
    row = QHBoxLayout()
    row.setSpacing(6)
    for number, part in enumerate(parts):
        row.addWidget(part, 1 if number in stretch else 0)
    return row


class CodingWindow(QDialog):
    used = Signal(object)  # Wanted
    file_wanted = Signal()  # a song that is not in the project yet

    _sound_ready = Signal(int, str, object)  # round, media id, the sound or None

    def __init__(self, settings: Settings, analyzer: Analyzer, model: Callable[[], SpeechModel], card: Callable[[], bool], media: Callable[[], list[MediaItem]], parent: QWidget | None = None):
        """`model` and `card` are asked when it starts to listen, because the user can change them."""
        super().__init__(parent)
        self.setWindowTitle("Coding edit")
        self._settings, self._analyzer, self._model, self._card, self._media = settings, analyzer, model, card, media
        self.base = Base(EditPlan(), {})
        self.item: MediaItem | None = None
        self.song: Sung | None = None  # None before its words are known
        self.versions: list[EffectSettings] = []
        self.at = 0
        self._showing = False  # the window puts in values, not the user
        self._round, self._sounds = 0, {}
        self._given = ""  # the words that the song has now
        self._heard = ("", "")  # with which model and for which language it was listened to
        self._pinned: dict[str, float] = {}  # the sliders that the user moved
        self._mine: tuple[str, ...] | None = None  # the colors that the user chose
        self._silent = False  # the user wants none of its words
        self._began = False  # it listens because this window asked for it
        self._tried = False  # it starts by itself only once for a song, or a failure would never end
        self._sound_ready.connect(self._sound_arrived)
        analyzer.changed.connect(self._analysis_changed)
        analyzer.failed.connect(self._analysis_failed)
        self.player = EditPlayer(self)
        self.player.picture.connect(lambda image: self.stage.show_picture(image))
        self.player.moved.connect(self._moved)
        self.player.playing_changed.connect(lambda on: self.play.setIcon(icon("pause" if on else "play")))
        self._later = QTimer(self, singleShot=True, interval=260)  # while a slider moves
        self._later.timeout.connect(self._write_again)

        sides = QHBoxLayout()
        sides.setSpacing(14)
        sides.addWidget(self._make_choices())
        sides.addLayout(self._make_middle(), 1)
        sides.addWidget(self._make_lines())
        column = QVBoxLayout(self)
        column.setContentsMargins(16, 14, 16, 14)
        column.setSpacing(12)
        column.addLayout(sides, 1)
        column.addLayout(self._make_bottom())
        self._load()

    # Building the window

    def _make_choices(self) -> QWidget:
        inside = QWidget()
        column = QVBoxLayout(inside)
        column.setContentsMargins(0, 0, 8, 0)
        column.setSpacing(10)
        self.notice = Notice()
        column.addWidget(self.notice)

        self.song_name = OneLine("muted")
        self.choose = Button("Choose a song…", "music", tip="A song of the project, or a file")
        self.choose.clicked.connect(self._choose_song)
        self.speech = LanguageBox()
        self.speech.setAccessibleName("Language of the song")
        self.speech.activated.connect(lambda _: self._show_song())
        self.listen = Button("Listen to the song", "words", primary=True, tip="Finds the words, when each one is sung, and the beat")
        self.listen.clicked.connect(lambda: self.hear())
        self._step = OneLine("muted")
        self._bar = QProgressBar(maximum=1000, textVisible=False)
        self.stop = Button("Cancel")
        self.stop.clicked.connect(self._cancel)
        self._busy = QWidget()
        busy = QVBoxLayout(self._busy)
        busy.setContentsMargins(0, 0, 0, 0)
        busy.setSpacing(5)
        busy.addWidget(self._step)
        busy.addLayout(_row(self._bar, self.stop))
        self.hint = label(name="hint", wrap=True)
        _card("Song", self.song_name, self.choose, _row(self.speech, self.listen), self._busy, self.hint, column=column)

        self.part = Choice("Part of the song")
        for key, name in PARTS.items():
            self.part.addItem(name, key)
        self.part.activated.connect(lambda _: self._part_chosen())
        self.begin, self.end = TimeBox("Where it starts in the song"), TimeBox("Where it stops in the song")
        for box in (self.begin, self.end):
            box.valueChanged.connect(self._part_typed)
        _card("Part of the song", self.part, _row(label("From", "muted"), self.begin, label("to", "muted"), self.end, stretch=(1, 3)), column=column)

        self.words = QPlainTextEdit()
        self.words.setAccessibleName("Words of the song")
        self.words.setPlaceholderText("The words appear here after listening. You can also paste them.")
        self.words.setFixedHeight(150)
        self.words.setTabChangesFocus(True)
        self.words.textChanged.connect(self._words_changed)
        self.fit = Button("Fit to the song", "magic", tip="Finds again when each of these words is sung")
        self.fit.clicked.connect(self._fit_words)
        about = label("Correct what was heard wrong, or paste the right words: then every word is in time. Leave it empty to type on the beat only.", "hint", wrap=True)
        _card("Words", self.words, about, self.fit, column=column)

        looks = QGridLayout()
        looks.setSpacing(6)
        self.boxes: dict[str, Choice] = {}
        self._names = {"language": {l.id: l.name for l in LANGUAGES.values()}, "skin": names(), "way": dict(CAMERAS), "shape": dict(BACKS)}
        for line, (name, text) in enumerate(LOOKS.items()):
            box = self.boxes[name] = Choice(text)
            box.addItem("Surprise me", "")
            for key, called in self._names[name].items():
                box.addItem(called, key)
            box.setMaxVisibleItems(16)
            box.activated.connect(lambda _, n=name: self._look_chosen(n))
            looks.addWidget(label(text, "muted"), line, 0)
            looks.addWidget(box, line, 1)
        self.font_box = FontBox()
        self.font_box.activated.connect(lambda _: self._set({"font": self.font_box.currentText()}))
        looks.addWidget(label("Font", "muted"), len(LOOKS), 0)
        looks.addWidget(self.font_box, len(LOOKS), 1)
        looks.setColumnStretch(1, 1)
        knobs = KINDS[make.KIND].knobs
        self.colors = {name: ColorButton(knobs[name].label) for name in ("color", "color2", "color3")}
        for name, button in self.colors.items():
            button.picked.connect(lambda _: self._colored())
        self._own_colors = QWidget()
        mine = _row(label("Names, texts, commands", "muted"), *self.colors.values())
        mine.setContentsMargins(0, 0, 0, 0)
        self._own_colors.setLayout(mine)
        self.fields: dict[str, Field] = {}
        for name in KNOBS:
            made = self.fields[name] = slider(name, knobs[name].label, knobs[name].normal)
            made.changed.connect(lambda value, n=name: self._slid(n, value))
        self.fields["extras"] = slider("extras", "Errors and menus", 0.55)
        self.fields["extras"].changed.connect(lambda _: self._later.start())
        self.fill = QCheckBox("Type on the beat where nobody sings")
        self.fill.setChecked(True)
        self.fill.clicked.connect(self._write_again)
        self.chance = Button("Let chance decide everything", "dice", tip="Takes your choices for the look back")
        self.chance.clicked.connect(self._all_by_chance)
        _card("Look", looks, self._own_colors, *self.fields.values(), self.fill, self.chance, column=column)

        self.title, self.maker = QLineEdit(maxLength=80), QLineEdit(maxLength=60)
        for box, name, text in ((self.title, "Name of the song", "Name of the file in the editor"), (self.maker, "Your name", "Your name, or nothing")):
            box.setAccessibleName(name)
            box.setPlaceholderText(text)
            box.editingFinished.connect(self._named)
        self.shapes = Choice("Shape of the video")
        for key, name in SHAPE_NAMES.items():
            self.shapes.addItem(name, key)
        self.shapes.activated.connect(lambda _: self._show_now())
        self._shape_card = _card("Shape of the video", self.shapes)
        _card("Names", self.title, self.maker, column=column)
        column.addWidget(self._shape_card)
        column.addStretch()
        scroll = QScrollArea(widgetResizable=True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        scroll.setWidget(inside)
        scroll.setFixedWidth(376)
        return scroll

    def _make_middle(self) -> QVBoxLayout:
        column = QVBoxLayout()
        column.setSpacing(8)
        self.stage = Stage()
        self.stage.clicked.connect(self.toggle)
        self.stage.resized.connect(self._fit_picture)
        self.play = Button(icon_name="play", tip="Play or pause")
        self.play.clicked.connect(self.toggle)
        self.place = Slide("Place in the edit", 0, 1000)
        self.place.sliderMoved.connect(lambda value: self.player.seek(value / 1000 * self.player.length))
        self.time = label("0:00 / 0:00", "muted")
        column.addWidget(self.stage, 1)
        column.addLayout(_row(self.play, self.place, self.time, stretch=(1,)))
        self.before = Button(icon_name="back", tip="The version before")
        self.before.clicked.connect(lambda: self._go_to(self.at - 1))
        self.after = Button(icon_name="next", tip="The next version")
        self.after.clicked.connect(lambda: self._go_to(self.at + 1))
        self._count = label("", "muted")
        self.more = Button("Make another one", "dice", tip="Another language, other colors, another camera and other code, in time with the same song")
        self.more.clicked.connect(self.another)
        row = _row(self.before, self._count, self.after, self.more, stretch=())
        row.insertStretch(3, 1)
        column.addLayout(row)
        return column

    def _make_lines(self) -> QWidget:
        side = QWidget()
        side.setFixedWidth(330)
        column = QVBoxLayout(side)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(7)
        column.addWidget(label("Lines of code", "cardTitle"))
        self.lines = TimeList()
        self.lines.setAccessibleName("Lines of code")
        self.lines.jump.connect(lambda t: self.player.seek(t))
        self.lines.selectionModel().currentChanged.connect(lambda *_: self._show_line())
        column.addWidget(self.lines, 1)
        self.line = QFrame()
        self.line.setObjectName("card")
        inside = QVBoxLayout(self.line)
        inside.setContentsMargins(12, 10, 12, 11)
        inside.setSpacing(7)
        self.code = QLineEdit(maxLength=200)
        self.code.setAccessibleName("This line of code")
        self.code.editingFinished.connect(lambda: self._change_line(code=self.code.text()))
        self.extra = Choice("What the editor shows beside it")
        for key, name in EXTRAS.items():
            self.extra.addItem(name, key)
        self.extra.activated.connect(lambda _: self._extra_chosen())
        self.note = QLineEdit(maxLength=60)
        self.note.setAccessibleName("What the error says")
        self.note.setPlaceholderText("What the error says")
        self.note.editingFinished.connect(lambda: self._change_line(note=self.note.text().strip()))
        self.starts = TimeBox("When this line starts")
        self.starts.valueChanged.connect(self._line_moved)
        self.other = Button("Another way", "dice", tip="Writes the same words as other code")
        self.other.clicked.connect(self._another_way)
        self.add = Button(icon_name="add", tip="A new line after this one. It is typed right after it")
        self.add.clicked.connect(self._add_line)
        self.remove = Button(icon_name="trash", tip="Delete this line")
        self.remove.clicked.connect(self._remove_line)
        inside.addWidget(self.code)
        inside.addWidget(self.extra)
        inside.addWidget(self.note)
        inside.addLayout(_row(label("Starts at", "muted"), self.starts, stretch=(1,)))
        inside.addLayout(_row(self.other, self.add, self.remove))
        column.addWidget(self.line)
        self._pick = label("Click a line to change it.", "hint", wrap=True)
        column.addWidget(self._pick)
        return side

    def _make_bottom(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)
        self.places = Choice("Where it goes")
        self.places.activated.connect(lambda _: self._show_now())
        self.use = Button("Use it", "check", primary=True)
        self.use.clicked.connect(self._use)
        close = Button("Close")
        close.clicked.connect(self.reject)
        self._about = label("", "hint")
        row.addWidget(self._about)
        row.addStretch()
        row.addWidget(self.places)
        row.addWidget(close)
        row.addWidget(self.use)
        return row

    # Opening and closing

    def open_for(self, item: MediaItem | None, base: Base) -> None:
        self.setWindowTitle("Coding edit")
        old = base.settings
        self.base, self._sounds = base, dict(base.sounds)
        self._showing = True
        self.places.clear()
        for key, name in PLACES.items():
            if (key == "new") != bool(Arrangement(base.plan).clips):
                self.places.addItem(name, key)
        self._showing = False
        for part in (self.places, self._shape_card):
            part.setVisible(old is None)
        self.use.setText("Use it" if old is None else "Use this version")
        if old is not None:
            self._show_wishes(old)
        self._mine = self._three(old) if old and old.skin == OWN else None
        self.versions, self.at = [old] if old else [], 0
        self._take(item, keep=True)
        room = self.screen().availableGeometry() if self.screen() else None
        self.resize(min(1260, room.width() - 40) if room else 1260, min(800, room.height() - 60) if room else 800)
        self.open()

    def take_song(self, item: MediaItem) -> None:
        """Another song."""
        self._take(item, keep=False)

    def _take(self, item: MediaItem | None, keep: bool) -> None:
        self.notice.hide()
        self.player.pause()
        old = self.now.code if keep and self.now else None
        self.item, self.song, self._began, self._tried, self._silent, self._given = item, None, False, False, False, ""
        if not keep:
            self.versions, self.at = [], 0
        self._showing = True
        self.words.setPlainText("")
        self.title.setText(old.title if old else make.title_of(item.path.stem) if item else "")
        if old:
            self.maker.setText(old.maker)
            self.part.setCurrentIndex(self.part.findData("own"))
            self.begin.setValue(old.begin)
            self.end.setValue(old.end)
        elif self.part.currentData() == "own":
            self.part.setCurrentIndex(self.part.findData("30"))
        self._showing = False
        self._round += 1
        if item:
            self.speech.choose(self._settings.get("song_language", "auto"))
            if item.id not in self._sounds:
                threading.Thread(target=self._read_sound, args=(self._round, item), daemon=True, name="song").start()
            self._analyzer.look(item)
        self._show_song()
        self._show_now(0.0)
        if item and (found := self._analyzer.result(item.id)) is not None and not self._analyzer.work(item.id):
            self._known(found)

    def done(self, result: int) -> None:
        self.player.pause()
        self.player.set_scene(None, {})
        self._later.stop()
        self._round += 1
        if self._began and self.item and self._analyzer.work(self.item.id):
            self._analyzer.cancel(self.item.id)
        self._keep()
        super().done(result)

    def close_player(self) -> None:
        """When the app closes."""
        self._round += 1
        self.player.close()

    def _read_sound(self, this: int, item: MediaItem) -> None:
        try:
            found = unpack(item, stopped=lambda: this != self._round)
            sound = open_sound(found) if found else None
        except (FFmpegError, OSError, ValueError) as e:
            log.warning("The song %s can't be played: %s", item.path.name, e)
            sound = None
        self._sound_ready.emit(this, item.id, sound)

    def _sound_arrived(self, this: int, media_id: str, sound) -> None:
        if this == self._round and sound is not None:
            self._sounds[media_id] = sound
            if self.now:
                self._show_now()

    # The song

    def _choose_song(self) -> None:
        menu, songs = QMenu(self), [i for i in self._media() if i.has_audio and i.plays]
        for item in sorted(songs, key=lambda i: (i.kind != "audio", i.path.name.lower()))[:30]:
            menu.addAction(icon("music" if item.kind == "audio" else "film", theme.MUTED), item.path.name.replace("&", "&&"), lambda i=item: self.take_song(i))
        if songs:
            menu.addSeparator()
        menu.addAction(icon("open", theme.MUTED), "Open a file…", self.file_wanted.emit)
        menu.exec(self.choose.mapToGlobal(self.choose.rect().bottomLeft()))

    def hear(self, lyrics: str = "") -> None:
        """Listens to the song. With `lyrics`, it finds when each of these words is sung."""
        if self.item is None or self._analyzer.work(self.item.id):
            return
        self.notice.hide()
        self._settings.set("song_language", self.speech.currentData())
        self._began = self._tried = True
        self.player.pause()
        self._analyzer.hear_song(self.item, self._model().id, self.speech.currentData(), self._card(), lyrics)

    def _cancel(self) -> None:
        if self.item:
            self._began = False
            self._analyzer.cancel(self.item.id)

    def _analysis_changed(self, media_id: str) -> None:
        if not self.isVisible() or self.item is None or media_id != self.item.id:
            return
        found = self._analyzer.result(media_id)
        if self._analyzer.work(media_id) is None and found is not None:
            self._known(found)
        self._show_song()

    def _analysis_failed(self, media_id: str, message: str) -> None:
        if self.isVisible() and self.item and media_id == self.item.id:
            self._began = False
            self.notice.show_text(message)
            self._show_song()

    def _known(self, found: Analysis) -> None:
        """What is known about the song now."""
        began, self._began = self._began, False
        if found.sung is None:
            if self.song is None and not self._tried and self.item.path.is_file() and self._model().ready and not self.versions:
                self.hear()  # nothing has to be downloaded, so it can start
            return
        song = make.sung_in(self.item.id, self.item.duration, found)
        if song == self.song and not began:
            return
        fresh, self.song, self._silent, self._heard = self.song is None, song, False, (found.sung.model, found.sung.asked)
        self._given = found.lyrics.text if found.lyrics else "\n".join(line.text for line in found.sung.lines)
        self._showing = True
        self.words.setPlainText(self._given)
        self._showing = False
        if self.part.currentData() != "own":
            self._put_part()
        self._show_song()
        if not song.lines and began:
            self.notice.show_text("No words were heard, so it types on the beat. You can paste the words and press Fit to the song.")
        if not self.versions:
            self.another()
        elif not fresh or began:
            self._write_again()

    def _show_song(self) -> None:
        item, work = self.item, self._analyzer.work(self.item.id) if self.item else None
        self.song_name.setText(item.path.name if item else "No song yet")
        self.choose.setText("Choose another song…" if item else "Choose a song…")
        gone = item is not None and not item.path.is_file()
        model = self._model()
        again = self.song is None or self._heard != (model.id, self.speech.currentData())  # otherwise it would hear the same
        for part in (self.speech, self.listen):
            part.setVisible(item is not None and work is None)
        self.listen.setText("Listen again" if self.song else "Listen to the song")
        self.listen.setEnabled(not gone and again)
        self._busy.setVisible(work is not None)
        self.hint.setText(
            "The file was not found." if gone else f"The first time, this downloads the speech model ({file_size(model.size)})." if again and not model.ready and work is None
            else "Any song on this PC. It stays here: nothing is sent to the internet." if item is None else ""
        )  # fmt: skip
        self.hint.setVisible(bool(self.hint.text()))
        if work:
            self._step.setText("Waiting for another file" if not work.run else STEPS[work.step] if work.step else "Starting")
            count = f"{work.steps.index(work.step) + 1} of {len(work.steps)}" if work.step in work.steps else ""
            self._step.setToolTip(f"Step {count}" if count else "")
            share = (work.steps.index(work.step) + work.done) / len(work.steps) if work.step in work.steps else 0
            self._bar.setValue(round(share * 1000))
        self._words_changed()
        for part in (self.more, self.part, self.begin, self.end):
            part.setEnabled(self.song is not None)
        self.use.setEnabled(self.now is not None and not gone)
        if self.now is None:
            self.stage.say("Listening to the song…" if work else "Choose a song first." if item is None else "Listen to the song, and your first coding edit appears here.")
        else:
            self.stage.say("")

    def _words_changed(self) -> None:
        if self._showing:
            return
        now = "" if self._silent else self._given
        busy = self.item is not None and self._analyzer.work(self.item.id) is not None
        self.fit.setEnabled(self.item is not None and not busy and self.words.toPlainText().strip() != now.strip())

    def _fit_words(self) -> None:
        text = self.words.toPlainText().strip()
        if len(text) > LONGEST:
            self.words.setPlainText(text := text[:LONGEST].strip())
        if text:
            self.hear(text)
        elif self.song:  # it only types on the beat
            self._silent = True
            self.song = replace(self.song, lines=())
            self._write_again()
            self._words_changed()

    # Which part

    def _part_chosen(self) -> None:
        self._put_part()
        self._write_again()

    def _put_part(self) -> None:
        """The times of what was chosen in the list."""
        key = self.part.currentData()
        if self.song is None or key == "own":
            return
        begin, end = (0.0, self.song.duration) if key == "whole" else make.best_part(self.song, float(key))
        self._showing = True
        self.begin.setValue(begin)
        self.end.setValue(end)
        self._showing = False

    def _part_typed(self) -> None:
        if self._showing or self.song is None:
            return
        self._showing = True
        self.part.setCurrentIndex(self.part.findData("own"))
        self.begin.setValue(min(self.begin.value(), self.song.duration - 1))
        self.end.setValue(min(max(self.end.value(), self.begin.value() + 1), self.song.duration))
        self._showing = False
        self._later.start()

    # Versions

    @property
    def now(self) -> EffectSettings | None:
        return self.versions[self.at] if self.versions else None

    @property
    def shape(self) -> Format:
        if self.base.effect_id or self.places.currentData() in ("end", "over"):
            return self._theirs
        width, height = SHAPES[self.shapes.currentData()]
        return Format(width=width, height=height, fps=30)

    @property
    def _theirs(self) -> Format:
        return Scene(self.base.plan, self.base.media).shape

    def wishes(self) -> Wishes:
        """What the user chose. The rest is left to chance."""
        pinned = {name: box.currentData() for name, box in self.boxes.items()}
        knobs = {name: self._pinned.get(name) for name in KNOBS if name != "angle"}
        return Wishes(
            self.begin.value(), self.end.value(), **pinned, font=self.font_box.currentText(), title=self.title.text().strip(), maker=self.maker.text().strip(), extras=self.fields["extras"].box.value() / 100,
            fill=self.fill.isChecked(), colors=self._mine if self.boxes["skin"].currentData() == OWN else None, **knobs,
        )  # fmt: skip

    def another(self) -> None:
        """Something else, with the same song."""
        if self.song is None:
            return
        before = last_designs(self._settings)
        made = make.made(self.song, self.wishes(), random.randrange(10_000_000), before)
        made = made.model_copy(update={"angle": self._pinned.get("angle", 0.0)})
        keep_designs(self._settings, make.remembered(before, made))
        first = self.now is None
        self._add_version(made)
        self._show_now(0.0)
        if not first or self.item.id in self._sounds:
            self.player.play()

    def _add_version(self, settings: EffectSettings) -> None:
        self.versions = [*self.versions, settings][-MOST:]
        self.at = len(self.versions) - 1
        self._show_wishes(settings)

    def _go_to(self, number: int) -> None:
        if 0 <= number < len(self.versions):
            self.at = number
            self._show_wishes(self.now)
            self._show_now()

    def _write_again(self) -> None:
        """The same look with other lines: another part of the song, other words or another language."""
        self._later.stop()
        if self.now is None or self.song is None:
            return
        language = self.boxes["language"].currentData() or self.now.code.language
        code = make.code_of(self.song, self.wishes(), language, self.now.seed)
        if code != self.now.code:
            begins = code.begin != self.now.code.begin
            self._add_version(self.now.model_copy(update={"code": code}))
            self._show_now(0.0 if begins else None)

    def _set(self, changes: dict) -> None:
        """The same version, a little different."""
        if self.now is None or self._showing:
            return
        self.versions[self.at] = EffectSettings.model_validate(self.now.model_copy(update=changes).model_dump())
        self._own_colors.setVisible(self.now.skin == OWN)
        self._name_chance()
        self._show_now()

    def _set_lines(self, lines: list[CodeLine], row: int) -> None:
        self.versions[self.at] = make.with_lines(self.now, lines)
        self._show_now()
        if lines:
            self.lines.setCurrentIndex(self.lines.rows.index(min(row, len(lines) - 1)))

    def _look_chosen(self, name: str) -> None:
        value = self.boxes[name].currentData()
        if name == "language":
            self._write_again()
        elif value == OWN:  # begins with the colors that are there
            self._mine = self._mine or three(theme_of(self.now.skin, *self._three(self.now)))
            self._set({name: value, **dict(zip(self.colors, self._mine))})
            self._show_wishes(self.now)
        elif value:
            self._set({name: value})
        else:
            self._name_chance()

    def _three(self, settings: EffectSettings) -> tuple[str, ...]:
        return tuple(getattr(settings, name) for name in self.colors)

    def _colored(self) -> None:
        self._mine = tuple(button.color for button in self.colors.values())
        self._set(dict(zip(self.colors, self._mine)))

    def _slid(self, name: str, value: float) -> None:
        self._pinned[name] = value  # it stays like this in the next ones
        self._set({name: value})

    def _all_by_chance(self) -> None:
        for box in self.boxes.values():
            box.setCurrentIndex(0)
        self._pinned.clear()
        self._name_chance()
        self.another()

    def _named(self) -> None:
        now = self.now
        if now and (now.code.title, now.code.maker) != (self.title.text().strip(), self.maker.text().strip()):
            code = make.code_of(self.song, self.wishes(), now.code.language, now.seed) if self.song else None
            old = make.code_of(self.song, replace(self.wishes(), title=now.code.title, maker=now.code.maker), now.code.language, now.seed) if self.song else None
            if code and old.lines == now.code.lines:  # nothing was changed by hand
                self._set({"code": code})
            else:
                self._set({"code": now.code.model_copy(update={"title": self.title.text().strip(), "maker": self.maker.text().strip()})})

    # What is shown

    def _show_wishes(self, settings: EffectSettings) -> None:
        self._showing = True
        for name in KNOBS:
            self.fields[name].show_value(getattr(settings, name))
        self.font_box.show_font(settings.font)
        for name, button in self.colors.items():
            button.set_color(getattr(settings, name))
        self._own_colors.setVisible(settings.skin == OWN)
        for name, box in self.boxes.items():  # one that was chosen shows what this version has
            if box.currentData():
                box.setCurrentIndex(max(0, box.findData(settings.code.language if name == "language" else getattr(settings, name))))
        if settings.code:
            self.begin.setValue(settings.code.begin)
            self.end.setValue(settings.code.end)
            self.title.setText(settings.code.title)
            self.maker.setText(settings.code.maker)
        self._showing = False
        self._name_chance(settings)

    def _name_chance(self, settings: EffectSettings | None = None) -> None:
        """What chance decided, in the boxes where the user chose nothing."""
        if now := settings or self.now:
            for name, box in self.boxes.items():
                known = self._names[name].get(now.code.language if name == "language" else getattr(now, name), "")
                box.setItemText(0, f"Surprise me ({known})" if known and not box.currentData() else "Surprise me")

    def _plan(self) -> EditPlan:
        """What plays here: the coding edit alone, or over the video of the user."""
        base, now, shape = self.base.plan, self.now, self.shape
        if self.base.effect_id:
            plan = make.changed(base, self.base.effect_id, now)
            if not any(c.edit.media_id == now.code.media_id for c in Arrangement(plan).clips) and songs_of(Arrangement(plan), now.code.media_id):
                return plan
        elif self.places.currentData() == "over":
            return make.put(base, now, "over")[0]
        return make.put(EditPlan(), now, "new", shape)[0]

    def _offset(self) -> float:
        """Where the song starts in what plays here."""
        played = songs_of(self.player.scene.order, self.now.code.media_id) if self.player.scene else []
        return played[0].start if played else 0.0

    def _show_now(self, at: float | None = None) -> None:
        now = self.now
        self._count.setText(f"Version {self.at + 1} of {len(self.versions)}" if len(self.versions) > 1 else "")
        self.before.setVisible(len(self.versions) > 1)
        self.after.setVisible(len(self.versions) > 1)
        self.before.setEnabled(self.at > 0)
        self.after.setEnabled(self.at < len(self.versions) - 1)
        self.use.setEnabled(now is not None)
        self.play.setEnabled(now is not None)
        self._shape_card.setEnabled(self.places.currentData() not in ("end", "over"))
        if now is None:
            self.player.set_scene(None, {})
            self.stage.show_picture(QImage())
            self.lines.rows.reset([])
            self._show_line()
            return
        self.stage.say("")
        media = self.base.media | ({self.item.id: self.item} if self.item else {})
        self.player.set_volume(self.base.volume)
        self.player.set_scene(Scene(self._plan(), media, self.base.files), self._sounds, at)
        if at == 0.0 and self._offset():
            self.player.seek(self._offset())
        self._fit_picture()
        self._moved(self.player.position)
        row, rows, last = self.lines.currentIndex().row(), [], now.code.begin
        for line, made in zip(now.code.lines, typed(now.code).rows):
            last = line.words[0].start if line.words else max(last, float(made.times[0]) if len(made.times) else made.come)
            rows.append((max(0.0, last - now.code.begin + self._offset()), "    " * line.depth + (line.code or " ")))
        if rows != self.lines.rows.rows:
            self.lines.rows.reset(rows)
            if 0 <= row < len(rows):
                self.lines.setCurrentIndex(self.lines.rows.index(row))
        self._show_line()

    def _fit_picture(self) -> None:
        if scene := self.player.scene:
            size = self.stage.room(scene.shape.width, scene.shape.height)
            self.player.set_size(max(2, size.width()), max(2, size.height()))

    def _moved(self, seconds: float) -> None:
        long = self.player.length
        self.time.setText(f"{clock(seconds)[:-1]} / {clock(long)[:-1]}")
        if not self.place.isSliderDown():
            self.place.setValue(round(seconds / long * 1000) if long else 0)
        self.lines.follow(seconds)

    def toggle(self) -> None:
        if self.now:
            self.player.pause() if self.player.playing else self.player.play()

    # One line

    def _row(self) -> int:
        row = self.lines.currentIndex().row()
        return row if self.now and 0 <= row < len(self.now.code.lines) else -1

    def _show_line(self) -> None:
        row = self._row()
        self.line.setVisible(row >= 0)
        self._pick.setVisible(row < 0 and self.now is not None)
        if row < 0:
            return
        line = self.now.code.lines[row]
        self._showing = True
        self.code.setText(line.code)
        self.extra.setCurrentIndex(self.extra.findData(line.extra))
        self.note.setText(line.note)
        self.note.setVisible(line.extra == "error")
        self.starts.setEnabled(bool(line.words))
        self.other.setEnabled(bool(line.words))
        self.starts.setValue(self.lines.rows.rows[row][0])
        self._showing = False

    def _change_line(self, **changes) -> None:
        row = self._row()
        if row < 0 or self._showing:
            return
        lines = list(self.now.code.lines)
        new = lines[row].model_copy(update=changes)
        if new != lines[row]:
            lines[row] = new
            self._set_lines(lines, row)

    def _extra_chosen(self) -> None:
        extra, row = self.extra.currentData(), self._row()
        if row >= 0:
            note = self.now.code.lines[row].note
            self._change_line(extra=extra, note=note or "something is wrong here" if extra == "error" else note)

    def _line_moved(self) -> None:
        row = self._row()
        if row >= 0 and not self._showing:
            start = self.starts.value() - self._offset() + self.now.code.begin
            self._set_lines(make.retimed(self.now.code.lines, row, start), row)

    def _another_way(self) -> None:
        if (row := self._row()) >= 0:
            lines = list(self.now.code.lines)
            lines[row] = rewritten(lines[row], self.now.code.language, random.Random())
            self._set_lines(lines, row)

    def _add_line(self) -> None:
        if (row := self._row()) >= 0:
            lines = list(self.now.code.lines)
            before, after = LANGUAGES[self.now.code.language].comment
            self._set_lines([*lines[: row + 1], CodeLine(code=f"{before}your line{after}", depth=lines[row].depth), *lines[row + 1 :]], row + 1)
            self.code.setFocus()
            self.code.selectAll()

    def _remove_line(self) -> None:
        if (row := self._row()) >= 0:
            lines = list(self.now.code.lines)
            self._set_lines(lines[:row] + lines[row + 1 :], row)

    # The end

    def _use(self) -> None:
        if self._later.isActive():
            self._write_again()
        if self.now:
            wanted = Wanted(self.now, self.places.currentData() or "new", None if self.base.effect_id else self.shape, self.base.effect_id)
            self.accept()
            self.used.emit(wanted)

    def _keep(self) -> None:
        """What the next one starts with."""
        kept = {"part": self.part.currentData(), "shape": self.shapes.currentData(), "maker": self.maker.text().strip(), "font": self.font_box.currentText(), "fill": self.fill.isChecked(), "extras": self.fields["extras"].box.value() / 100}
        self._settings.set("coding_window", kept)

    def _load(self) -> None:
        kept = self._settings.get("coding_window", {})
        kept = kept if isinstance(kept, dict) else {}
        self._showing = True
        self.part.setCurrentIndex(max(0, self.part.findData(kept.get("part", "30") if kept.get("part") != "own" else "30")))
        self.shapes.setCurrentIndex(max(0, self.shapes.findData(kept.get("shape", "9:16"))))
        self.maker.setText(str(kept.get("maker", ""))[:60])
        self.font_box.show_font(str(kept.get("font") or KINDS[make.KIND].knobs["font"].normal))
        self.fill.setChecked(kept.get("fill") is not False)
        extras = kept.get("extras", 0.55)
        self.fields["extras"].show_value(min(1.0, max(0.0, extras)) if isinstance(extras, (int, float)) else 0.55)
        self._own_colors.hide()
        self._showing = False
        self._show_now()
        self._show_song()
