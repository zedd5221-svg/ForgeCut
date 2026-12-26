"""The window for a documentary: write a text, or choose a video or a sound, and ForgeCut makes the maps, charts and pages for it.

Everything is made on this PC. What is used becomes ordinary layers on the timeline.
"""

import json
import logging
import random
import re
import threading
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path

import numpy as np
from PySide6.QtCore import QMimeData, Qt, QTimer, Signal
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QCheckBox, QDialog, QFrame, QHBoxLayout, QLineEdit, QMenu, QPlainTextEdit, QProgressBar, QScrollArea, QVBoxLayout, QWidget

from ..analysis.analyzer import Analyzer
from ..analysis.models import SpeechModel
from ..analysis.result import Analysis, file_key, load
from ..auto.edit import add_after
from ..auto.folders import Wanted as WantedFiles, gather
from ..auto.overlays import Own, over_items, own_of, said_names
from ..captions.layout import fits
from ..core.ffmpeg import FFmpegError
from ..core.paths import app_dir, temp_dir
from ..core.process import Run, python_exe
from ..core.settings import Settings
from ..documentary import make, sounds
from ..documentary.director import KINDS, LOOKS, Scene, main_text, replaced
from ..documentary.getting import Stopped, get_voices, whole_size
from ..documentary.make import MOST, SHAPES, Ground, Wishes
from ..documentary.speak import LONGEST, SILENT, WINDOWS, SpeakJob, windows_voices
from ..documentary.template import FINE, STYLE, Template, TemplateError, all_templates, is_own, save_own
from ..documentary.voice import KNOWN, NORMAL, VoiceError, ready
from ..fx.documentary import PATTERNS, PRINTS
from ..fx.maps import CAPS, MAPS
from ..media.probe import AUDIO_TYPES, IMAGE_TYPES, VIDEO_TYPES, MediaError, probe
from ..plan.schema import EditPlan, Format
from ..plan.timing import Arrangement
from ..playback.pictures import Scene as Shown
from ..playback.player import EditPlayer
from ..project.model import MediaItem
from ..render.sound import open_sound, unpack
from . import theme
from .analysis import STEPS, LanguageBox, TimeList
from .coding import SHAPE_NAMES, Base, Stage, _card, _row
from .fields import Field
from .icons import icon
from .subtitles import Choice, ColorButton, FontBox, Slide
from .templates import FREE, Kinds, Pictures, TemplateGallery, Thumb
from .widgets import Button, Notice, OneLine, clock, file_size, label

log = logging.getLogger(__name__)
PLACES = {"new": "As a new video", "over": "Over my video", "instead": "Instead of my video", "end": "After my video"}
COVER = {"few": "Now and then", "normal": "About half of the time", "many": "Most of the time", "all": "All the time"}
MUSIC = {"": "No music", **{key: f"{name} music" for key, name in sounds.MOODS.items()}}
HINTS = {
    "map": "Places in lines: Cebu, * Cebu for a ring, or Cebu: a note. Any place: My town @ 10.3, 123.9", "route": "Manila > Cebu", "number": "The number, then what it is", "share": "12 of 100, 1 in 4 or 35%, then words",
    "columns": "A title, then a name and a number in each line", "line": "A title, then a year and a number in each line", "compare": "A name and a number in each line", "timeline": "A year and what happened in each line", "year": "The year, then a few words",
    "portrait": "The name, then what they do", "photo": "An emoji until you choose a picture, then the label", "things": "An emoji and a name in each line", "list": "One point in each line", "boxes": "The top, then what is below it",
    "headline": "Stars mark *important* words", "quote": "The words, then who said them", "words": "Stars mark *important* words", "chapter": "The title. With two lines, the first one is small",
}  # fmt: skip
WITH_PICTURE = ("photo", "portrait", "things")
MOST_VERSIONS = 40
TUNES = 12  # for every mood
FILES = AUDIO_TYPES + VIDEO_TYPES
SOUND, SMALL = "documentary-music", "documentary-sound-"  # what plays before the files are written


@dataclass(frozen=True)
class Wanted:
    """What the user wants to have: a plan, and the files in it that the project doesn't have yet."""

    plan: EditPlan
    files: tuple[MediaItem, ...]
    place: str
    start: float = 0.0  # where it begins


@dataclass(frozen=True)
class Version:
    wishes: Wishes
    scenes: tuple[Scene, ...]
    touched: dict[int, Scene] = field(default_factory=dict)  # the scenes that the user changed


class Paper(QPlainTextEdit):
    """Text only. A file that is pasted or dropped here is opened."""

    files = Signal(object)  # Path

    def insertFromMimeData(self, source: QMimeData) -> None:
        if path := _file_in(source):
            self.files.emit(path)
        else:
            self.insertPlainText(source.text())

    def canInsertFromMimeData(self, source: QMimeData) -> bool:
        return source.hasText() or _file_in(source) is not None


def _file_in(source: QMimeData) -> Path | None:
    return next((Path(url.toLocalFile()) for url in source.urls() if url.isLocalFile()), None) if source.hasUrls() else None


class DocumentaryWindow(QDialog):
    used = Signal(object)  # Wanted
    file_wanted = Signal(object)  # the file types: something that is not in the project yet
    path_given = Signal(object)  # Path, dropped or pasted here

    _voice_line = Signal(object, str)  # Run, text
    _voice_ended = Signal(object, int, str)
    _voices_found = Signal(object)
    _getting = Signal(float)  # how much of the natural voices is there
    _got = Signal(str)  # they are there, or what went wrong
    _read = Signal(int, object, object, object)  # round, MediaItem, Analysis, its sound
    _arranged = Signal(int, object, object)  # round, Ground or None, pictures
    _tune_ready = Signal(object, object)  # key, sound

    def __init__(self, settings: Settings, analyzer: Analyzer, model: Callable[[], SpeechModel], card: Callable[[], bool], media: Callable[[], list[MediaItem]], parent: QWidget | None = None):
        """`model` and `card` are asked when it starts to listen, because the user can change them."""
        super().__init__(parent)
        self.setWindowTitle("Documentary")
        self.setAcceptDrops(True)
        self._settings, self._analyzer, self._model, self._card_on, self._media = settings, analyzer, model, card, media
        self.base = Base(EditPlan(), {})
        self.item: MediaItem | None = None  # what is heard: a file of the user, or what the narrator read
        self.found: Analysis | None = None
        self.ground: Ground | None = None
        self.own: tuple[Own, ...] = ()
        self.versions: list[Version] = []
        self.at = 0
        self.run: Run | None = None  # the narrator
        self._spoken = ""  # the text that was read, with its voice
        self._sounds: dict[str, np.ndarray] = {}
        self._tunes: dict[tuple, np.ndarray] = {}
        self._making: set[tuple] = set()
        self._round, self._arrangement, self._arranging = 0, 0, False
        self._small_sounds: dict[str, np.ndarray] = {}
        self._showing = False  # the window puts in values, not the user
        self._began = False  # it listens because this window asked for it
        self._picture_for = -1  # the scene that waits for a file
        self._windows: list[str] | None = None
        self._stop_getting: threading.Event | None = None  # there while the natural voices are downloaded
        self.template = FREE  # what was chosen last
        self._fine: dict = {}  # the part of the look that is under "More of the look", see `FINE`
        self.pictures = Pictures(self)
        self.gallery: TemplateGallery | None = None
        self._read.connect(self._heard)
        self._arranged.connect(self._ground_ready)
        self._tune_ready.connect(self._tune_arrived)
        self._voice_line.connect(self._voice_said)
        self._voice_ended.connect(self._voice_stopped)
        self._voices_found.connect(self._show_windows)
        self._getting.connect(lambda share: self._get_bar.setValue(round(1000 * share)))
        self._got.connect(self._voices_here)
        analyzer.changed.connect(self._analysis_changed)
        analyzer.failed.connect(self._analysis_failed)
        self.player = EditPlayer(self)
        self.player.picture.connect(lambda image: self.stage.show_picture(image))
        self.player.moved.connect(self._moved)
        self.player.playing_changed.connect(lambda on: self.play.setIcon(icon("pause" if on else "play")))
        self._later = QTimer(self, singleShot=True, interval=350)  # while a text is typed
        self._later.timeout.connect(self._scene_written)

        sides = QHBoxLayout()
        sides.setSpacing(14)
        sides.addWidget(self._make_choices())
        sides.addLayout(self._make_middle(), 1)
        sides.addWidget(self._make_scenes())
        column = QVBoxLayout(self)
        column.setContentsMargins(16, 14, 16, 14)
        column.setSpacing(12)
        column.addLayout(sides, 1)
        column.addLayout(self._make_bottom())
        for button in self.findChildren(Button):  # Enter in a line of text presses no button
            button.setAutoDefault(False)
        self._load()

    # Building the window

    def _make_choices(self) -> QWidget:
        inside = QWidget()
        column = QVBoxLayout(inside)
        column.setContentsMargins(0, 0, 8, 0)
        column.setSpacing(10)
        self.notice = Notice()
        column.addWidget(self.notice)
        self._make_template(column)

        self.source = Choice("Made from")
        self.source.addItem("A text or information", "text")
        self.source.addItem("A video or a sound", "file")
        self.source.activated.connect(lambda _: self._source_chosen())
        self.text = Paper()
        self.text.setAccessibleName("Text of the documentary")
        self.text.setPlaceholderText("Paste or write what the video is about. Names of places, years and numbers become maps and charts. A short line without a full stop becomes a title.")
        self.text.setFixedHeight(190)
        self.text.setTabChangesFocus(True)
        self.text.textChanged.connect(self._text_changed)
        self.text.files.connect(self.take_path)
        self.long = label("", "hint", wrap=True)
        self.voice = Choice("Voice")
        self.voice.activated.connect(lambda _: self._voice_chosen())
        self.example = Button("Example text", "note", tip="Puts in the text of the template. Ctrl+Z in the text brings yours back")
        self.example.clicked.connect(self._put_example)
        self.get = Button(f"Get the natural voices ({file_size(whole_size())})", "download", tip="Ten voices that sound like people. They are downloaded once, from GitHub and PyPI, and then work without internet")
        self.get.clicked.connect(self._get_voices)
        self._get_bar = QProgressBar(maximum=1000, textVisible=False)
        cancel = Button("Cancel")
        cancel.clicked.connect(lambda: self._stop_getting.set() if self._stop_getting else None)
        self._getting_line = QWidget()
        getting = QVBoxLayout(self._getting_line)
        getting.setContentsMargins(0, 0, 0, 0)
        getting.setSpacing(5)
        getting.addWidget(label("Getting the natural voices. You can go on meanwhile.", "muted", wrap=True))
        getting.addLayout(_row(self._get_bar, cancel))
        self.speed = Field("Speed of the voice", 0.7, 1.35, 1.0, 100, " %", long_name=True)
        self.speed.changed.connect(lambda _: self._text_changed())
        self.read = Button("Make my documentary", "magic", primary=True, tip="Reads the text aloud and makes a picture for every sentence")
        self.read.clicked.connect(self.speak)
        self._texts = QWidget()
        texts = QVBoxLayout(self._texts)
        texts.setContentsMargins(0, 0, 0, 0)
        texts.setSpacing(7)
        texts.addWidget(self.text)
        texts.addLayout(_row(self.long, self.example))
        for part in (self.voice, self.get, self._getting_line, self.speed, self.read):
            texts.addWidget(part)

        self.file_name = OneLine("muted")
        self.choose = Button("Choose a video or sound…", "film", tip="A file of the project or from this PC. You can also drop it here")
        self.choose.clicked.connect(self._choose_file)
        self.speech = LanguageBox()
        self.listen = Button("Make my documentary", "magic", primary=True, tip="Listens to what is said and makes pictures for it")
        self.listen.clicked.connect(self.hear)
        self.cut = QCheckBox("Cut out silences and mistakes")
        self.cut.clicked.connect(lambda: self._arrange())
        self._files = QWidget()
        files = QVBoxLayout(self._files)
        files.setContentsMargins(0, 0, 0, 0)
        files.setSpacing(7)
        for part in (self.file_name, self.choose, self.speech, self.cut, self.listen):
            files.addWidget(part)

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
        self.hint = label("", "hint", wrap=True)
        _card("What it is made from", self.source, self._texts, self._files, self._busy, self.hint, column=column)

        self.look = Choice("Look")
        self.look.addItem("Surprise me", "")
        for key, look in LOOKS.items():
            self.look.addItem(look.name, key)
        self.look.activated.connect(lambda _: self._wish(look=self.look.currentData()))
        self.accent = ColorButton("Strong color")
        self.accent.picked.connect(lambda color: self._wish(accent=color))
        self.usual = Button(icon_name="reset", tip="The color of the look")
        self.usual.clicked.connect(lambda: self._wish(accent=""))
        self.shapes = Choice("Shape of the video")
        for key, name in SHAPE_NAMES.items():
            self.shapes.addItem(name, key)
        self.shapes.activated.connect(lambda _: self._arrange())
        self.more_look = Button("More of the look", "down", tip="Pages, maps, letters, and which scenes you want")
        self.more_look.setCheckable(True)
        self.more_look.toggled.connect(self._show_finer)
        _card("Look", self.look, _row(label("Strong color", "muted"), self.accent, self.usual), self.shapes, self.more_look, self._make_finer(), column=column)

        self.title, self.credit = QLineEdit(maxLength=90), QLineEdit(maxLength=90)
        for box, name, text in ((self.title, "Title", "Title at the beginning, or nothing"), (self.credit, "Source", "Where the numbers are from, or nothing")):
            box.setAccessibleName(name)
            box.setPlaceholderText(text)
        self.title.editingFinished.connect(lambda: self._wish(title=self.title.text().strip()))
        self.credit.editingFinished.connect(lambda: self._wish(source=self.credit.text().strip()))
        _card("Names", self.title, self.credit, column=column)

        self.captions = QCheckBox("Subtitles")
        self.captions.clicked.connect(lambda: self._arrange())
        self.cover = Choice("How much of the video is covered")
        for key, name in COVER.items():
            self.cover.addItem(name, key)
        self.cover.activated.connect(lambda _: self._wish(cover=self.cover.currentData()))
        self._cover_line = QWidget()
        cover = _row(label("Pictures", "muted"), self.cover, stretch=(1,))
        cover.setContentsMargins(0, 0, 0, 0)
        self._cover_line.setLayout(cover)
        self.mine = QCheckBox("Use my pictures and clips")
        self.mine.setToolTip("Files of the project and of your pictures folder that are called like something that is said")
        self.mine.clicked.connect(lambda: self._arrange())
        self.music = Choice("Music")
        for key, name in MUSIC.items():
            self.music.addItem(name, key)
        self.music.activated.connect(lambda _: self._show_now())
        self.tune = Button(icon_name="dice", tip="Another tune")
        self.tune.clicked.connect(self._another_tune)
        self.effects = QCheckBox("Small sounds")
        self.effects.clicked.connect(lambda: self._show_now())
        made = label("ForgeCut makes the music and the sounds itself, so they are free to use.", "hint", wrap=True)
        _card("With it", self.captions, self._cover_line, self.mine, _row(self.music, self.tune), self.effects, made, column=column)
        column.addStretch()
        scroll = QScrollArea(widgetResizable=True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        scroll.setWidget(inside)
        scroll.setFixedWidth(376)
        return scroll

    def _make_template(self, column: QVBoxLayout) -> None:
        """What everything begins with, and saving your own."""
        self.thumb = Thumb(self.pictures)
        self.template_name, self.template_about = OneLine("emptyTitle", Qt.TextElideMode.ElideRight), label("", "hint", wrap=True)
        texts = QVBoxLayout()
        texts.setSpacing(2)
        texts.addWidget(self.template_name)
        texts.addWidget(self.template_about)
        texts.addStretch()
        top = _row(self.thumb, stretch=())
        top.setSpacing(10)
        top.addLayout(texts, 1)
        self.choose_template = Button("Choose…", "grid", tip="Ready-made templates, yours, and those of others")
        self.choose_template.clicked.connect(self._open_gallery)
        self.back = Button(icon_name="reset", tip="As the template was")
        self.back.clicked.connect(lambda: self.use_template(self.template))
        self.save_template = Button("Save mine…", "save", tip="Everything that is chosen here becomes a template of your own")
        self.save_template.clicked.connect(self._ask_name)
        self.own_name = QLineEdit(maxLength=40, placeholderText="Name of your template")
        self.own_name.setAccessibleName("Name of your template")
        self.own_name.returnPressed.connect(self._save_template)
        self.own_text = QCheckBox("With my text as its example")
        self.own_text.setChecked(True)
        save, cancel = Button("Save", primary=True), Button("Cancel")
        save.clicked.connect(self._save_template)
        cancel.clicked.connect(lambda: self._naming.hide())
        self._naming = QWidget()
        naming = QVBoxLayout(self._naming)
        naming.setContentsMargins(0, 0, 0, 0)
        naming.setSpacing(6)
        naming.addLayout(_row(self.own_name, save, cancel))
        naming.addWidget(self.own_text)
        self._naming.hide()
        _card("Template", top, _row(self.choose_template, self.save_template, self.back), self._naming, column=column)

    def _make_finer(self) -> QWidget:
        self.finer = QWidget()
        column = QVBoxLayout(self.finer)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(7)
        self.colors: dict[str, tuple[ColorButton, Button]] = {}
        for key, name in (("page", "Page"), ("other", "Page now and then"), ("land", "Land on a map")):
            button, usual = ColorButton(name), Button(icon_name="reset", tip="The color of the look")
            button.picked.connect(lambda color, k=key: self._wish(**{k: color}))
            usual.clicked.connect(lambda _=False, k=key: self._wish(**{k: ""}))
            self.colors[key] = button, usual
            column.addLayout(_row(label(name, "muted"), button, usual))
        self.maps, self.pattern, self.print = Choice("Maps"), Choice("Pattern of the page"), Choice("Pictures are printed")
        for box, key, name, usual, choices in ((self.maps, "map", "Maps", "As in the look", MAPS), (self.pattern, "pattern", "Pattern", "Left to chance", PATTERNS), (self.print, "print", "Pictures", "Left to chance", PRINTS)):
            box.addItem(usual, "")
            for value, shown in choices.items():
                box.addItem(shown, value)
            box.activated.connect(lambda _, b=box, k=key: self._wish(**{k: b.currentData()}))
            column.addLayout(_row(label(name, "muted"), box, stretch=(1,)))
        self.font_box, self.usual_font = FontBox("Letters"), Button(icon_name="reset", tip="The usual letters")
        self.font_box.activated.connect(lambda _: self._wish(font=self.font_box.currentText()))
        self.usual_font.clicked.connect(lambda: self._wish(font=""))
        column.addLayout(_row(label("Letters", "muted"), self.font_box, self.usual_font, stretch=(1,)))
        self.kinds = Kinds()
        self.kinds.changed.connect(lambda often, never: self._wish(often=often, never=never))
        column.addWidget(label("Scenes: a star comes more often, a cross never. Click to change.", "hint", wrap=True))
        column.addWidget(self.kinds)
        self.finer.hide()
        return self.finer

    def _show_finer(self, on: bool) -> None:
        self.finer.setVisible(on)
        self.more_look.setText("Less" if on else "More of the look")

    def _make_middle(self) -> QVBoxLayout:
        column = QVBoxLayout()
        column.setSpacing(8)
        self.stage = Stage()
        self.stage.setAccessibleName("Your documentary")
        self.stage.clicked.connect(self.toggle)
        self.stage.resized.connect(self._fit_picture)
        self.play = Button(icon_name="play", tip="Play or pause")
        self.play.clicked.connect(self.toggle)
        self.place = Slide("Place in the documentary", 0, 1000)
        self.place.sliderMoved.connect(lambda value: self.player.seek(value / 1000 * self.player.length))
        self.time = label("0:00 / 0:00", "muted")
        column.addWidget(self.stage, 1)
        column.addLayout(_row(self.play, self.place, self.time, stretch=(1,)))
        self.before = Button(icon_name="back", tip="The version before")
        self.before.clicked.connect(lambda: self._go_to(self.at - 1))
        self.after = Button(icon_name="next", tip="The next version")
        self.after.clicked.connect(lambda: self._go_to(self.at + 1))
        self._count = label("", "muted")
        self.more = Button("Make another one", "dice", tip="The same words with other scenes, and another look when it is left to chance")
        self.more.clicked.connect(self.another)
        row = _row(self.before, self._count, self.after, self.more, stretch=())
        row.insertStretch(3, 1)
        column.addLayout(row)
        return column

    def _make_scenes(self) -> QWidget:
        side = QWidget()
        side.setFixedWidth(330)
        column = QVBoxLayout(side)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(7)
        column.addWidget(label("Scenes", "cardTitle"))
        self.list = TimeList()
        self.list.setAccessibleName("Scenes")
        self.list.jump.connect(self._jump)
        self.list.selectionModel().currentChanged.connect(lambda *_: self._show_scene())
        column.addWidget(self.list, 1)
        self.scene = QFrame()
        self.scene.setObjectName("card")
        inside = QVBoxLayout(self.scene)
        inside.setContentsMargins(12, 10, 12, 11)
        inside.setSpacing(7)
        self.said = label("", "hint", wrap=True)
        self.kind = Choice("What is shown")
        self.kind.setMaxVisibleItems(20)
        self.kind.activated.connect(lambda _: self._change(kind=self.kind.currentData()))
        self.words = QPlainTextEdit()
        self.words.setAccessibleName("Text of this scene")
        self.words.setFixedHeight(92)
        self.words.setTabChangesFocus(True)
        self.words.textChanged.connect(lambda: None if self._showing else self._later.start())
        self.how = label("", "hint", wrap=True)
        self.picture = Button("Choose your picture…", "picture", tip="A picture or clip of yours in this scene")
        self.picture.clicked.connect(self._choose_picture)
        self.no_picture = Button(icon_name="close", tip="Without this picture")
        self.no_picture.clicked.connect(lambda: self._change(picture=""))
        self.other = Button("Another way", "dice", tip="The same scene with other details")
        self.other.clicked.connect(lambda: self._change(seed=random.randrange(1, 9999)))
        self.page = Button("Other page", "color", tip="Changes between the light and the dark page")
        self.page.clicked.connect(lambda: (row := self._row()) >= 0 and self._change(other=not self.now.scenes[row].other))
        inside.addWidget(self.said)
        inside.addWidget(self.kind)
        inside.addWidget(self.words)
        inside.addWidget(self.how)
        inside.addLayout(_row(self.picture, self.no_picture))
        inside.addLayout(_row(self.other, self.page, stretch=(0, 1)))
        column.addWidget(self.scene)
        self._pick = label("Click a scene to change it. After “Use it”, every part of it is a layer on the timeline.", "hint", wrap=True)
        column.addWidget(self._pick)
        return side

    def _make_bottom(self) -> QHBoxLayout:
        row = QHBoxLayout()
        row.setSpacing(8)
        self.places = Choice("Where it goes")
        self.places.activated.connect(lambda _: self._arrange())
        self.use = Button("Use it", "check", primary=True)
        self.use.clicked.connect(self._use)
        close = Button("Close")
        close.clicked.connect(self.reject)
        self._about = label("Made on this PC, without internet and without an AI service.", "hint")
        row.addWidget(self._about)
        row.addStretch()
        row.addWidget(self.places)
        row.addWidget(close)
        row.addWidget(self.use)
        return row

    # Opening and closing

    def open_for(self, base: Base, item: MediaItem | None = None) -> None:
        """For a file, or as it was left. The first time it begins with the video that is in the edit."""
        self.base = base
        self._sounds = dict(base.sounds) | {k: v for k, v in self._sounds.items() if self.item and k == self.item.id}
        self.notice.hide()
        if self._windows is None:
            self._windows = []
            threading.Thread(target=lambda: _tell(self._voices_found, windows_voices()), daemon=True, name="voices").start()
        room = self.screen().availableGeometry() if self.screen() else None
        self.resize(min(1300, room.width() - 40) if room else 1300, min(820, room.height() - 60) if room else 820)
        self.open()
        if self.from_text:
            self.text.setFocus()
        if item is None and self.item is None and not self.text.toPlainText().strip():
            clips = Arrangement(base.plan).clips
            item = base.media.get(clips[0].edit.media_id) if clips else None
        if item is not None and (self.item is None or item.id != self.item.id):
            self.take(item)
        else:
            self._put_places()
            self._show_source()
            self._arrange() if self.item else self._show_now()

    def done(self, result: int) -> None:
        self.player.pause()
        self.player.set_scene(None, {})
        self._later.stop()
        self._round += 1
        self._arranging = False
        self._stop_voice()
        if self._began and self.item and self._analyzer.work(self.item.id):
            self._analyzer.cancel(self.item.id)
        self._began = False
        self._keep()
        super().done(result)

    def close_player(self) -> None:
        """When the app closes."""
        self._round += 1
        if self._stop_getting:
            self._stop_getting.set()
        self._stop_voice(wait=True)
        self.player.close()

    def dragEnterEvent(self, event) -> None:
        if _file_in(event.mimeData()):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        if path := _file_in(event.mimeData()):
            event.acceptProposedAction()
            self.take_path(path)

    def take_path(self, path: Path) -> None:
        """Dropped or pasted here: a video, a sound, or a text file."""
        if path.suffix.lower() == ".json":
            self._open_gallery()
            self.gallery.take(path)
        elif path.suffix.lower() in (".txt", ".md"):
            try:
                self.text.setPlainText(path.read_text(encoding="utf-8-sig", errors="replace")[: LONGEST + 1])
            except OSError:
                self.notice.show_text("This file can't be read.")
                return
            self.source.setCurrentIndex(0)
            self._show_source()
        elif path.suffix.lower() in FILES:
            self.path_given.emit(path)
        else:
            self.notice.show_text("Drop a video, a sound, a text file or a template here.")

    # Templates

    def as_template(self) -> Template:
        """Everything that is chosen now."""
        chosen = {
            "look": self.look.currentData() or "", "accent": self._accent, **self._fine, "captions": self.captions.isChecked(), "cover": self.cover.currentData(), "shape": self.shapes.currentData(),
            "music": self.music.currentData() or "", "sounds": self.effects.isChecked(), "voice": self._wanted_voice, "speed": round(self.speed.box.value() / 100, 2),
        }  # fmt: skip
        return Template(id=self.template.id, name=self.template.name, about=self.template.about, text=self.template.text, **chosen)

    def _open_gallery(self) -> None:
        if self.gallery is None:
            self.gallery = TemplateGallery(self.pictures, self)
            self.gallery.chosen.connect(self.use_template)
            self.gallery.finished.connect(lambda _: self._templates_seen())
        self.player.pause()
        self.gallery.open_for(self.template.id, self._is_example())

    def _templates_seen(self) -> None:
        """One that was deleted there is only what is chosen here."""
        if self.template.id and self.template.id not in {t.id for t in all_templates()}:
            self.template = FREE
            self._show_template()

    def _is_example(self) -> bool:
        """The user has not written anything yet."""
        text = self.text.toPlainText().strip()
        return not text or text in {t.text.strip() for t in all_templates()}

    def use_template(self, template: Template, with_text: bool = False) -> None:
        """Everything that it says is put into the window. It can be changed afterwards."""
        self.template = template
        self._put_in(template)
        if with_text:
            self.source.setCurrentIndex(0)
            self._put_example()
        self._show_source()
        if self.item is not None:
            self._arrange()
        else:
            self._show_now()

    def _put_example(self) -> None:
        cursor = self.text.textCursor()
        cursor.select(cursor.SelectionType.Document)
        cursor.insertText(self.template.text)
        cursor.setPosition(0)
        self.text.setTextCursor(cursor)

    def _put_in(self, chosen: Template) -> None:
        self._showing = True
        self._accent, self._fine = chosen.accent, {name: getattr(chosen, name) for name in FINE}
        self.speed.show_value(chosen.speed)
        for box, value in ((self.look, chosen.look), (self.shapes, chosen.shape), (self.cover, chosen.cover), (self.music, chosen.music)):
            box.setCurrentIndex(max(0, box.findData(value)))
        self.captions.setChecked(chosen.captions)
        self.effects.setChecked(chosen.sounds)
        self._showing = False
        self._fill_voices(chosen.voice)

    def _show_template(self) -> None:
        now = self.as_template()
        changed = now != self.template.model_copy(update={"id": now.id})
        self.thumb.show_template(now)
        self.template_name.setText(f"{self.template.name}, changed" if changed and self.template.id else self.template.name if not changed else "My own choice")
        self.template_about.setText(self.template.about if self.template.id or not changed else "Save it to use it again")
        self.back.setVisible(changed)
        self.example.setVisible(bool(self.template.text) and self.text.toPlainText().strip() != self.template.text.strip())

    def _ask_name(self) -> None:
        self._naming.show()
        self.own_name.setText(self.template.name if is_own(self.template.id) else "")
        self.own_text.setVisible(bool(self.text.toPlainText().strip()))
        self.own_name.setFocus()

    def _save_template(self) -> None:
        if not self.own_name.text().strip():
            self.own_name.setFocus()
            return
        text = self.text.toPlainText().strip()[:LONGEST] if self.own_text.isChecked() else ""
        about = self.template.about if is_own(self.template.id) else f"Made from {self.template.name}" if self.template.id else "My own"
        try:
            self.template = save_own(self.as_template().model_copy(update={"text": text}), self.own_name.text(), about)
        except TemplateError as e:
            self.notice.show_text(str(e))
            return
        self._naming.hide()
        self._show_template()

    # What it is made from

    @property
    def from_text(self) -> bool:
        return self.source.currentData() == "text"

    def _source_chosen(self) -> None:
        """The other way to begin. What was made stays until something new is made."""
        self.notice.hide()
        self._show_source()

    def take(self, item: MediaItem) -> None:
        """A video or a sound."""
        self._forget()
        self.source.setCurrentIndex(self.source.findData("file"))
        self.item = item
        self.speech.choose(self._settings.get("documentary_language", "auto"))
        self._put_places()
        self._show_source()
        self._show_now()
        self._analyzer.look(item)
        if (found := self._analyzer.result(item.id)) is not None and not self._analyzer.work(item.id):
            self._known(found)

    def _forget(self) -> None:
        self._stop_voice()
        self.player.pause()
        self._round += 1
        self.item = self.found = self.ground = None
        self._spoken, self.versions, self.at, self._arranging, self._began = "", [], 0, False, False
        self.notice.hide()

    def _choose_file(self) -> None:
        menu, files = QMenu(self), [i for i in self._media() if i.has_audio and i.plays]
        for item in sorted(files, key=lambda i: (i.kind != "video", i.path.name.lower()))[:30]:
            menu.addAction(icon("music" if item.kind == "audio" else "film", theme.MUTED), item.path.name.replace("&", "&&"), lambda i=item: self.take(i))
        if files:
            menu.addSeparator()
        menu.addAction(icon("open", theme.MUTED), "Open a file…", lambda: self.file_wanted.emit(FILES))
        menu.exec(self.choose.mapToGlobal(self.choose.rect().bottomLeft()))

    def _show_source(self) -> None:
        text, item = self.from_text, self.item
        work = self._analyzer.work(item.id) if item and not self._is_read(item) else None
        reads = self.run is not None
        self._texts.setVisible(text)
        self._files.setVisible(not text)
        self._busy.setVisible(reads or work is not None or self._arranging)
        self.stop.setVisible(reads or work is not None)
        mine = item if item and not self._is_read(item) else None
        gone = mine is not None and not mine.path.is_file()
        self.file_name.setText(mine.path.name if mine else "No file yet")
        self.choose.setText("Choose another file…" if mine else "Choose a video or sound…")
        known = mine is not None and self.found is not None and make.spoken([self.found])
        for part in (self.speech, self.listen):
            part.setVisible(mine is not None and work is None and not known)
        self.listen.setEnabled(not gone)
        self.cut.setVisible(mine is not None and self.places.currentData() != "over")
        model = self._model()
        self.hint.setText(
            "" if text or known or work else "The file was not found." if gone else f"The first time, this downloads the speech model ({file_size(model.size)})." if mine and not model.ready
            else "Any video or sound with speech. It stays on this PC."
        )  # fmt: skip
        self.hint.setVisible(bool(self.hint.text()))
        self._cover_line.setVisible(bool(self.ground and self.ground.speaker))
        if work:
            self._step.setText("Waiting for another file" if not work.run else STEPS[work.step] if work.step else "Starting")
            self._bar.setRange(0, 1000)
            share = (work.steps.index(work.step) + work.done) / len(work.steps) if work.step in work.steps else 0
            self._bar.setValue(round(share * 1000))
        elif self._arranging and not reads:
            self._step.setText("Making the scenes")
            self._bar.setRange(0, 0)
        self._text_changed()
        if self.now is None:
            self.stage.say(
                "Reading your text…" if reads else "Listening to what is said…" if work else "Making the scenes…" if self._arranging
                else "Write or paste a text, and press Make my documentary." if text else "Choose a video or a sound first." if mine is None else "Press Make my documentary."
            )  # fmt: skip
        else:
            self.stage.say("")

    def _is_read(self, item: MediaItem) -> bool:
        """The narrator made this file."""
        return bool(self._spoken) and item is self.item

    # The narrator

    def _job(self) -> SpeakJob:
        return SpeakJob(text=self.text.toPlainText().strip(), voice=self.voice.currentData() or NORMAL, speed=round(self.speed.box.value() / 100, 2))

    def _text_changed(self) -> None:
        if self._showing:
            return
        text = self.text.toPlainText().strip()
        words = len(text.split())
        link = re.fullmatch(r"(?:https?://|www\.)\S+", text)
        seconds = words / 2.6 / max(0.5, self.speed.box.value() / 100)
        self.long.setText(
            "This is a link. Download the video first, with Download at the top of the window. Then choose it here as a video." if link
            else f"This is too long: {len(text):,} letters. The most is {LONGEST:,}." if len(text) > LONGEST
            else f"{words} words, about {clock(seconds)[:-3]} minutes" if words else "Nothing is sent to the internet."
        )  # fmt: skip
        same = self._job().model_dump_json() == self._spoken
        self.read.setEnabled(bool(re.search(r"\w", text)) and not link and len(text) <= LONGEST and self.run is None and not (same and self.versions))
        self.read.setText("Make it with this text" if self.versions and self._spoken else "Make my documentary")
        self.speed.setEnabled(self.voice.currentData() is not None)
        self._show_template()

    def speak(self) -> None:
        """Reads the text aloud in a program of its own."""
        job = self._job()
        if not re.search(r"\w", job.text) or self.run is not None:
            return
        self._forget()
        self._keep()
        file = temp_dir() / f"speak {random.randrange(10**9)}.json"
        try:
            file.write_text(job.model_dump_json(), encoding="utf-8")
        except OSError:
            self.notice.show_text("The text could not be saved. The drive may be full.")
            return
        self._spoken = job.model_dump_json()
        self._bar.setRange(0, 1000)
        self._bar.setValue(0)
        self._step.setText("Reading the text aloud" if job.voice != SILENT else "Measuring how long it takes to read")
        self.run = Run([python_exe(), "-X", "utf8", "-u", "-m", "forgecut.documentary.speak", str(file)], app_dir(), self._voice_line.emit, lambda run, code, text: (file.unlink(missing_ok=True), self._voice_ended.emit(run, code, text)), background=True)
        self._show_source()
        self._show_now()

    def _voice_said(self, run: Run, text: str) -> None:
        if run is not self.run:
            return
        try:
            told = json.loads(text)
        except ValueError:
            return
        if "done" in told:
            self._bar.setValue(round(1000 * float(told["done"])))
        elif "error" in told:
            self.notice.show_text(str(told["error"]))
        elif "file" in told:
            this, path = self._round, Path(told["file"])
            threading.Thread(target=self._open_spoken, args=(this, path), daemon=True, name="narration").start()

    def _open_spoken(self, this: int, path: Path) -> None:
        try:
            item, found = probe(path), load(file_key(path))
            _tell(self._read, this, item, found, open_sound(unpack(item)))
        except (MediaError, FFmpegError, OSError, ValueError, TypeError) as e:
            log.warning("What was read can't be opened: %s", e)
            _tell(self._read, this, None, None, None)

    def _voice_stopped(self, run: Run, code: int, errors: str) -> None:
        if run is not self.run:
            return
        self.run = None
        if code:
            log.error("The narrator ended with %s: %s", code, errors[-2000:])
            self._spoken = ""
            if not self.notice.isVisibleTo(self):
                self.notice.show_text("The voice stopped. Choose another voice, or no voice. The log has details.")
        else:
            self._arranging = self.item is None or self._arranging
        self._show_source()

    def _stop_voice(self, wait: bool = False) -> None:
        if run := self.run:
            self.run = None
            self._spoken = ""
            run.stop(wait)

    def _show_windows(self, voices: list[str]) -> None:
        self._windows = voices
        self._fill_voices(self._wanted_voice)

    def _voice_chosen(self) -> None:
        self._wanted_voice = self.voice.currentData()
        self._text_changed()

    def _get_voices(self) -> None:
        """The natural voices, for a PC that doesn't have them yet. It goes on when this window is closed."""
        self.notice.hide()
        self._stop_getting = stop = threading.Event()
        self._get_bar.setValue(0)

        def work():
            try:
                get_voices(lambda share: _tell(self._getting, share), stop)
                _tell(self._got, "")
            except Stopped:
                _tell(self._got, "")
            except VoiceError as e:
                _tell(self._got, str(e))
            except Exception:  # noqa: BLE001 - the window must hear about it
                log.exception("The voices could not be downloaded")
                _tell(self._got, "The voices could not be downloaded. The log has details.")

        threading.Thread(target=work, daemon=True, name="voices").start()
        self._fill_voices(self._wanted_voice)

    def _voices_here(self, problem: str) -> None:
        self._stop_getting = None
        if problem:
            self.notice.show_text(problem)
        self._fill_voices(self._wanted_voice)

    def _fill_voices(self, chosen: str) -> None:
        self._showing = True
        self.voice.clear()
        if ready():
            for key, name in ({NORMAL: KNOWN[NORMAL]} | KNOWN).items():
                self.voice.addItem(name, key)
        for name in self._windows or ():
            self.voice.addItem(f"{name.removeprefix('Microsoft ').removesuffix(' Desktop')}, voice of Windows", WINDOWS + name)
        self.voice.addItem("Nobody speaks: words on the screen", SILENT)
        self._wanted_voice = chosen
        self.voice.setCurrentIndex(max(0, self.voice.findData(chosen)))
        self._showing = False
        self.get.setVisible(not ready() and self._stop_getting is None)
        self._getting_line.setVisible(self._stop_getting is not None)
        self._text_changed()

    # A file of the user

    def hear(self) -> None:
        if self.item is None or self._analyzer.work(self.item.id):
            return
        self.notice.hide()
        self._settings.set("documentary_language", self.speech.currentData())
        self._began = True
        self._analyzer.analyze(self.item, self._model().id, self.speech.currentData(), self._card_on())

    def _cancel(self) -> None:
        if self.run:
            self._stop_voice()
        elif self.item:
            self._began = False
            self._analyzer.cancel(self.item.id)
        self._show_source()

    def _analysis_changed(self, media_id: str) -> None:
        if not self.isVisible() or self.item is None or media_id != self.item.id or self._is_read(self.item):
            return
        if self._analyzer.work(media_id) is None and (found := self._analyzer.result(media_id)) is not None:
            self._known(found)
        self._show_source()

    def _analysis_failed(self, media_id: str, message: str) -> None:
        if self.isVisible() and self.item and media_id == self.item.id:
            self._began = False
            self.notice.show_text(message)
            self._show_source()

    def _known(self, found: Analysis) -> None:
        """What is said in the file."""
        began, self._began = self._began, False
        if not make.spoken([found]):
            if found.transcript is not None and began:
                self.notice.show_text("No speech was heard in this file. You can write a text instead.")
            return
        if self.found is not None and found.transcript == self.found.transcript:
            return
        self.found = found
        if self.item.id not in self._sounds:
            this, item = self._round, self.item
            threading.Thread(target=self._open_sound, args=(this, item, found), daemon=True, name="sound").start()
        self._arrange()

    def _open_sound(self, this: int, item: MediaItem, found: Analysis) -> None:
        try:
            file = unpack(item, stopped=lambda: this != self._round)
            sound = open_sound(file) if file else None
        except (FFmpegError, OSError, ValueError) as e:
            log.warning("The sound of %s can't be played: %s", item.path.name, e)
            sound = None
        _tell(self._read, this, item, found, sound)

    def _heard(self, this: int, item: MediaItem | None, found: Analysis | None, sound) -> None:
        """Its sound can be played now. For the narrator, this is also the first time the file is known."""
        if this != self._round:
            return
        if item is None:
            self._spoken, self._arranging = "", False
            self.notice.show_text("The voice could not be saved. The drive may be full.")
            self._show_source()
            return
        if sound is not None:
            self._sounds[item.id] = sound
        if self.item is None:
            self.item, self.found = item, found
            self._put_places()
            self._arrange()
        elif self.versions:
            self._show_now()

    # Clips, subtitles and scenes

    def _put_places(self) -> None:
        clips, now = Arrangement(self.base.plan).clips, self.places.currentData()
        there = self.item is not None and any(c.edit.media_id == self.item.id for c in clips)
        self.places.clear()
        for key, name in PLACES.items():
            if key == "new" and not clips or key == "over" and there or key in ("instead", "end") and clips:
                self.places.addItem(name, key)
        self.places.setCurrentIndex(max(0, self.places.findData(now)))
        if there and now in (None, "new"):
            self.places.setCurrentIndex(self.places.findData("over"))
        self.places.setVisible(self.places.count() > 1)

    def _arrange(self) -> None:
        """The clips and subtitles for what was chosen, and what is said when. In the background."""
        if self.item is None or self.found is None:
            return
        self._arrangement = this = self._arrangement + 1
        self._arranging = True
        over = self.places.currentData() == "over"
        self.shapes.setEnabled(not over)
        media = self.base.media | {self.item.id: self.item}
        found = {m: r for m in self.base.plan.media_ids() if (r := self._analyzer.result(m))} | {self.item.id: self.found}
        flat = list(over_items(self._media(), self.base.plan)) if self.mine.isChecked() else []
        folder = self._settings.get("pictures_folder", "") if self.mine.isChecked() else ""
        cut = self.cut.isChecked() and not self._is_read(self.item)
        work = (this, self.item, media, found, self.base.plan if over else None, self.shapes.currentData(), self.captions.isChecked(), cut, flat, folder, self._settings.get("dictionary", {}))
        threading.Thread(target=self._arrange_now, args=work, daemon=True, name="documentary").start()
        self._show_source()

    def _arrange_now(self, this, item, media, found, plan, shape, captions, cut, flat, folder, dictionary) -> None:
        try:
            ground = make.ground_of_plan(plan, media, found, captions, fits, dictionary) if plan else make.ground_of_file(item, found, shape, captions, fits, cut, dictionary)
        except Exception:  # noqa: BLE001 - the window must hear about it
            log.exception("The documentary could not be arranged")
            _tell(self._arranged, this, None, ())
            return
        own = [o for o in own_of(flat) if o.item.id != item.id]
        if folder and Path(folder).is_dir():
            try:
                files = gather(WantedFiles(pictures=Path(folder), said=said_names(found.values())), media.values()).pictures
                own += [o for o in own_of(files, Path(folder)) if o.names and o.item.path not in {i.path for i in flat}]
            except (MediaError, OSError) as e:
                log.warning("The pictures folder can't be used: %s", e)
        _tell(self._arranged, this, ground, tuple(own))

    def _ground_ready(self, this: int, ground: Ground | None, own: tuple[Own, ...]) -> None:
        if this != self._arrangement or self.item is None or not self.isVisible():
            return
        self._arranging = False
        if ground is None or not ground.beats:
            self.notice.show_text("Nothing is said here that could be shown." if ground else "The scenes could not be made. The log has details.")
            self._show_source()
            return
        same = self.ground is not None and [b.text for b in self.ground.beats] == [b.text for b in ground.beats]
        self.ground, self.own = ground, own
        if not self.versions:
            self.another()
        else:
            wishes = self._wishes(self.now.wishes.seed)
            self._put_version(wishes, self.now.touched if same else {})
        self._show_source()

    # Versions

    @property
    def now(self) -> Version | None:
        return self.versions[self.at] if self.versions else None

    def _wishes(self, seed: int) -> Wishes:
        return Wishes(seed, self.look.currentData() or "", self._accent, self.title.text().strip(), self.credit.text().strip(), self.captions.isChecked(), self.cover.currentData(), **self._fine)

    @property
    def design(self) -> make.Design:
        return make.design_of(self.now.wishes, self.ground.plan.format or Shown(self.ground.plan, self._all_media()).shape)

    def _all_media(self) -> dict[str, MediaItem]:
        """Also what is only in this window."""
        mine = {self.item.id: self.item} if self.item else {}
        return self.base.media | mine | {o.item.id: o.item for o in self.own} | {i.id: i for i in self._media()} | self._made_items()

    def another(self) -> None:
        """Other scenes for the same words."""
        if self.ground is None:
            return
        first = self.now is None
        self.versions = [*self.versions, self._version(self._wishes(random.randrange(1, 1_000_000)), {})][-MOST_VERSIONS:]
        self.at = len(self.versions) - 1
        self._show_now(0.0)
        if not first or self.item.id in self._sounds:
            self.player.play()

    def _version(self, wishes: Wishes, touched: dict[int, Scene]) -> Version:
        """The scenes that the user changed stay, at the time where they are now."""
        scenes = list(make.scenes_for(self.ground, wishes, self.own))
        kept = {n: replace(s, beat=scenes[n].beat, start=scenes[n].start, end=scenes[n].end) for n, s in touched.items() if n < len(scenes)}
        return Version(wishes, tuple(kept.get(n, s) for n, s in enumerate(scenes)), kept)

    def _put_version(self, wishes: Wishes, touched: dict[int, Scene]) -> None:
        self.versions[self.at] = self._version(wishes, touched)
        self._show_now()

    def _wish(self, **changes) -> None:
        """Something about the whole documentary."""
        if self._showing:
            return
        if "accent" in changes:
            self._accent = changes["accent"]
        self._fine |= {k: v for k, v in changes.items() if k in FINE}
        if self.now is None or self.ground is None:
            self._show_colors()
            return
        new = replace(self.now.wishes, **changes)
        if new == self.now.wishes:
            return
        if changes.keys() <= {"source", *STYLE} - {"often", "never", "captions", "cover"}:  # the same scenes
            self.versions[self.at] = replace(self.now, wishes=new)
            self._show_now()
        else:
            self._put_version(new, self.now.touched)

    def _go_to(self, number: int) -> None:
        if 0 <= number < len(self.versions):
            self.at = number
            wishes = self.now.wishes
            self._showing = True
            self.look.setCurrentIndex(max(0, self.look.findData(wishes.look)))
            self.title.setText(wishes.title)
            self.credit.setText(wishes.source)
            self.cover.setCurrentIndex(max(0, self.cover.findData(wishes.cover)))
            self._accent, self._fine = wishes.accent, {name: getattr(wishes, name) for name in FINE}
            self._showing = False
            self._show_now()

    # Music and sounds

    def _tune_key(self) -> tuple | None:
        mood = self.music.currentData()
        if not mood or self.ground is None or self.now is None:
            return None
        seed = (self._tune if self._tune is not None else self.now.wishes.seed) % TUNES
        return mood, seed, min(sounds.LONGEST, float(int(self.ground.length) + 1))

    def _another_tune(self) -> None:
        now = self._tune if self._tune is not None else self.now.wishes.seed if self.now else 0
        self._tune = (now % TUNES + 1) % TUNES
        self._show_now()

    def _make_tune(self, key: tuple) -> None:
        if key in self._tunes or key in self._making:
            return
        self._making.add(key)

        def work():
            try:
                made = sounds.as_played(sounds.make_music(key[2], key[1], key[0]))
            except (MemoryError, ValueError):
                log.exception("The music could not be made")
                made = None
            _tell(self._tune_ready, key, made)

        threading.Thread(target=work, daemon=True, name="music").start()

    def _tune_arrived(self, key: tuple, sound) -> None:
        self._making.discard(key)
        if sound is None:
            return
        self._tunes = dict([*self._tunes.items()][-3:]) | {key: sound}
        if self.isVisible() and key == self._tune_key():
            self._show_now()

    def _small(self) -> dict[str, np.ndarray]:
        if not self._small_sounds:
            self._small_sounds = {name: sounds.as_played(sounds.make_sound(name)) for name in sounds.SOUNDS}
        return self._small_sounds

    def _made_items(self) -> dict[str, MediaItem]:
        """The music and the small sounds, as if they were files."""
        done = {}
        if key := self._tune_key():
            done[SOUND] = _as_file(SOUND, key[2])
        if self.effects.isChecked():
            done |= {SMALL + name: _as_file(SMALL + name, len(sound) / sounds.RATE) for name, sound in self._small().items()}
        return done

    # What is shown

    def plan(self) -> EditPlan:
        """What plays here."""
        small = {name: (SMALL + name, len(sound) / sounds.RATE) for name, sound in self._small().items()} if self.effects.isChecked() else {}
        key = self._tune_key()
        return make.put(self.ground.plan, self.now.scenes, self.design, small, SOUND if key and key in self._tunes else "")

    def _show_now(self, at: float | None = None) -> None:
        now = self.now if self.ground else None
        self._count.setText(f"Version {self.at + 1} of {len(self.versions)}" if len(self.versions) > 1 else "")
        self.before.setVisible(len(self.versions) > 1)
        self.after.setVisible(len(self.versions) > 1)
        self.before.setEnabled(self.at > 0)
        self.after.setEnabled(self.at < len(self.versions) - 1)
        for part in (self.use, self.play, self.more):
            part.setEnabled(now is not None)
        self.tune.setEnabled(bool(self.music.currentData()))
        self._show_colors()
        if now is None:
            self.player.set_scene(None, {})
            self.stage.show_picture(QImage())
            self.list.rows.reset([])
            self._show_scene()
            return
        self.stage.say("")
        if key := self._tune_key():
            self._make_tune(key)
        heard = self._sounds | {SMALL + name: sound for name, sound in self._small().items()} | ({SOUND: self._tunes[key]} if key in self._tunes else {})
        self.player.set_volume(self.base.volume)
        self.player.set_scene(Shown(self.plan(), self._all_media(), self.base.files), heard, at)
        self._fit_picture()
        self._moved(self.player.position)
        design, rows = self.design, []
        for scene in now.scenes:
            text = " · ".join(r.strip() for r in main_text(scene, design).replace("*", "").split("\n") if r.strip()) if scene.kind != "speaker" else scene.beat.text
            rows.append((scene.start, f"{KINDS[scene.kind]}: {text}"[:120]))
        if rows != self.list.rows.rows:
            row = self.list.currentIndex().row()
            self.list.rows.change(rows)
            if 0 <= row < len(rows) and self.list.currentIndex().row() != row:
                self.list.setCurrentIndex(self.list.rows.index(row))
        self._show_scene()

    def _show_colors(self) -> None:
        wishes = self.now.wishes if self.now else self._wishes(1)
        design = make.design_of(wishes, Format(width=1080, height=1920, fps=30))
        look = design.look
        self.accent.set_color(self._accent or LOOKS[look].accent)
        self.usual.setEnabled(bool(self._accent))
        for key, (button, usual) in self.colors.items():
            button.set_color(getattr(design.of, key) if key != "land" else self._fine["land"] or self._accent or design.of.land)
            usual.setEnabled(bool(self._fine[key]))
        for box, key in ((self.maps, "map"), (self.pattern, "pattern"), (self.print, "print")):
            box.setCurrentIndex(max(0, box.findData(self._fine[key])))
        self.font_box.show_font(self._fine["font"] or CAPS)
        self.usual_font.setEnabled(bool(self._fine["font"]))
        self.kinds.show_kinds(self._fine["often"], self._fine["never"])
        self._show_template()
        self.look.setItemText(0, f"Surprise me ({LOOKS[look].name})" if self.now and not wishes.look else "Surprise me")

    def _fit_picture(self) -> None:
        if scene := self.player.scene:
            size = self.stage.room(scene.shape.width, scene.shape.height)
            self.player.set_size(max(2, size.width()), max(2, size.height()))

    def _moved(self, seconds: float) -> None:
        long = self.player.length
        self.time.setText(f"{clock(seconds)[:-3]} / {clock(long)[:-3]}")
        if not self.place.isSliderDown():
            self.place.setValue(round(seconds / long * 1000) if long else 0)
        self.list.follow(seconds)

    def toggle(self) -> None:
        if self.now:
            self.player.pause() if self.player.playing else self.player.play()

    # One scene

    def _row(self) -> int:
        row = self.list.currentIndex().row()
        return row if self.now and 0 <= row < len(self.now.scenes) else -1

    def _jump(self, seconds: float) -> None:
        """To the moment where the scene is complete, or to its start while it plays."""
        scene = next((s for s in self.now.scenes if abs(s.start - seconds) < 0.001), None) if self.now else None
        self.player.seek(seconds if scene is None or self.player.playing else scene.start + 0.7 * (scene.end - scene.start))

    def _show_scene(self) -> None:
        row = self._row()
        self.scene.setVisible(row >= 0)
        self._pick.setVisible(row < 0 and self.now is not None)
        if row < 0:
            return
        scene = self.now.scenes[row]
        self._showing = True
        said = scene.beat.text
        self.said.setText(f"“{said if len(said) < 160 else said[:157] + '…'}”")
        fitting = [scene.kind, *(k for k in scene.options if k != scene.kind)]
        kinds = [k for k in KINDS if k != "speaker" or self.ground.speaker]
        self.kind.clear()
        for key in (*(k for k in kinds if k in fitting), *(k for k in kinds if k not in fitting)):
            if key not in fitting and self.kind.count() == len([k for k in kinds if k in fitting]):
                self.kind.insertSeparator(self.kind.count())
            self.kind.addItem(KINDS[key], key)
        self.kind.setCurrentIndex(self.kind.findData(scene.kind))
        text = main_text(scene, self.design)
        if self.words.toPlainText() != text and not (self.words.hasFocus() and self._later.isActive()):
            self.words.setPlainText(text)
        shows = scene.kind != "speaker"
        self.words.setVisible(shows)
        self.how.setVisible(shows)
        self.how.setText(HINTS.get(scene.kind, ""))
        own = scene.kind in WITH_PICTURE
        self.picture.setVisible(own)
        self.no_picture.setVisible(own and bool(scene.picture))
        item = self._all_media().get(scene.picture)
        self.picture.setText(f"{item.path.name[:26]}" if item else "Choose your picture…")
        self.other.setVisible(shows)
        self.page.setVisible(shows and scene.kind not in ("map", "route", "chapter"))
        self._showing = False

    def _change(self, **changes) -> None:
        row = self._row()
        if row < 0 or self._showing:
            return
        self._later.stop()
        scenes = replaced(self.now.scenes, row, **changes)
        if scenes[row] == self.now.scenes[row]:
            return
        self.versions[self.at] = Version(self.now.wishes, scenes, self.now.touched | {row: scenes[row]})
        self._show_now(None if self.player.playing else scenes[row].start + 0.7 * (scenes[row].end - scenes[row].start))

    def _scene_written(self) -> None:
        row = self._row()
        if row < 0 or self._showing:
            return
        text = self.words.toPlainText().strip()[:400]
        if text != main_text(self.now.scenes[row], self.design):
            self._change(text=text)

    def _choose_picture(self) -> None:
        self._picture_for = self._row()
        menu, there = QMenu(self), over_items(self._media(), self.base.plan)
        for item in sorted(there, key=lambda i: i.path.name.lower())[:30]:
            menu.addAction(icon("picture" if item.kind == "image" else "film", theme.MUTED), item.path.name.replace("&", "&&"), lambda i=item: self.take_picture(i))
        if there:
            menu.addSeparator()
        menu.addAction(icon("open", theme.MUTED), "Open a file…", lambda: self.file_wanted.emit(IMAGE_TYPES + VIDEO_TYPES))
        menu.exec(self.picture.mapToGlobal(self.picture.rect().bottomLeft()))

    def take_picture(self, item: MediaItem) -> None:
        """For the scene that asked for it."""
        if self.now and 0 <= self._picture_for < len(self.now.scenes) and item.flat:
            self.list.setCurrentIndex(self.list.rows.index(self._picture_for))
            self._change(picture=item.id)

    # The end

    def _use(self) -> None:
        if self._later.isActive():
            self._later.stop()
            self._scene_written()
        if self.now is None or self.ground is None:
            return
        try:
            wanted = self._written()
        except (OSError, MediaError) as e:
            log.warning("The music and sounds can't be saved: %s", e)
            self.notice.show_text("The music and sounds could not be saved. The drive may be full.")
            return
        self.accept()
        self.used.emit(wanted)

    def _written(self) -> Wanted:
        """With real files for the music and the sounds, on the drive of the app."""
        media, files = self._all_media(), []
        known = {str(i.path).lower(): i for i in self._media()}

        def of(path: Path) -> MediaItem:
            item = known.get(str(path).lower()) or probe(path)
            files.append(item)
            return item

        key, music = self._tune_key(), ""
        if key:
            mood, seed, long = key
            music = of(sounds.music_file(long, seed, mood, self._tunes.get(key))).id
        wanted = {name for name, _ in make.sounds_of(self.now.scenes)} if self.effects.isChecked() else set()
        small = {name: (item.id, item.duration) for name in sorted(wanted) for item in (of(sounds.sound_file(name)),)}
        plan = make.put(self.ground.plan, self.now.scenes, self.design, small, music)
        files += [media[m] for m in plan.media_ids() if m in media and m not in {f.id for f in files}]
        place, start = self.places.currentData() or "new", 0.0
        if place == "end":
            start = Arrangement(self.base.plan).length
            found = {m: r for m in self.base.plan.media_ids() if (r := self._analyzer.result(m))} | {self.item.id: self.found}
            plan = add_after(self.base.plan, plan, media | {f.id: f for f in files}, found)
        return Wanted(plan, tuple(files), place, start)

    def _keep(self) -> None:
        """What the next one starts with."""
        chosen = self.as_template().model_dump(mode="json", exclude={"id", "name", "about", "text"})
        kept = {"text": self.text.toPlainText()[:LONGEST], "mine": self.mine.isChecked(), "cut": self.cut.isChecked(), "template": self.template.id, "chosen": chosen}
        self._settings.set("documentary_window", kept)

    def _load(self) -> None:
        kept = self._settings.get("documentary_window", {})
        kept = kept if isinstance(kept, dict) else {}
        self._tune, chosen = None, kept.get("chosen")
        self.template = next((t for t in all_templates() if t.id == kept.get("template")), FREE)
        try:
            now = Template(name="Kept", **chosen) if isinstance(chosen, dict) else self.template
        except (ValueError, TypeError):  # from another version of ForgeCut
            now = self.template
        self._showing = True
        self.text.setPlainText(str(kept.get("text", "")))
        self.mine.setChecked(kept.get("mine") is not False)
        self.cut.setChecked(kept.get("cut") is not False)
        self._put_in(now)
        self._show_now()
        self._show_source()


def _tell(signal, *what) -> None:
    """From a thread, which can take longer than the window is there."""
    try:
        signal.emit(*what)
    except RuntimeError:
        log.info("The window of the documentary is gone")


def _as_file(name: str, seconds: float) -> MediaItem:
    return MediaItem(id=name, path=Path(f"{name}.wav"), kind="audio", duration=seconds, size=0, modified=0, audio_codec="pcm_s16le", sample_rate=sounds.RATE, channels=2)


assert set(COVER) == set(MOST) and set(SHAPE_NAMES) == set(SHAPES)
