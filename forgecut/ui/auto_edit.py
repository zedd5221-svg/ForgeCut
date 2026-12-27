"""The Auto Edit window: choose the steps, watch the progress, see what was done."""

import logging
import threading
from dataclasses import dataclass, replace
from pathlib import Path

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QAbstractButton, QButtonGroup, QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QProgressBar, QRadioButton, QStackedWidget, QVBoxLayout, QWidget,
)

from ..analysis.analyzer import Analyzer
from ..analysis.models import SpeechModel
from ..analysis.result import Analysis
from ..ai.prompt import SYSTEM, best_parts
from ..ai.provider import AIError
from ..auto.best_parts import with_ai
from ..auto.edit import TARGETS, Options, Report, add_after, auto_edit, playing_clips, report
from ..auto.folders import Found, Wanted, as_song, gather, sound_files
from ..auto.overlays import over_items, own_of, said_names
from ..captions.layout import fits, lay_out, paint
from ..captions.look import STYLES, Style, look_for
from ..extras import brand as brands
from ..extras.style import Style as Template, told as told_style
from ..core.settings import Settings
from ..plan.brand import apart, together
from ..media.probe import AUDIO_TYPES, IMAGE_TYPES, VIDEO_TYPES, MediaError
from ..genres.genre import CLEAN
from ..genres.tryout import Video
from ..plan.schema import CaptionSettings, ColorSettings, EditPlan, GenreUse
from ..project.model import MediaItem
from . import theme
from .analysis import STEPS, LanguageBox, language_name, ready
from .assistant import Assistant
from .genres import Chosen, Still, chosen_of, remember
from .subtitles import Choice
from .widgets import Button, Notice, OneLine, clock, file_size, label

log = logging.getLogger(__name__)
SHAPES = (("same", "Same", "The picture stays as wide and high as it is"), ("reel", "Reel 9:16", "Vertical, 1080 × 1920. The frame follows the face"),
          ("cinema", "Film 16:9", "Wide, for television and YouTube"), ("wide", "Film 2.39:1", "16:9 with black bars, like in the cinema"))  # fmt: skip
STRENGTH_NAMES = (("light", "Light", "Only long silences and clear “um” sounds"),
                  ("normal", "Normal", "Silences, filler words, repeated sentences and mistakes"),
                  ("aggressive", "Aggressive", "Also short pauses and words like “you know”"))  # fmt: skip


@dataclass(frozen=True)
class Target:
    """What is edited. With a `base`, the result comes after the edit that is there already."""

    plan: EditPlan
    media: dict[str, MediaItem]
    has_manual: bool = False
    base: EditPlan | None = None


class StyleTile(QAbstractButton):
    """A small picture of a subtitle style, painted the same way as in the video."""

    def __init__(self, style: Style):
        super().__init__()
        self.style_id, self._style = style.id, style
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setAccessibleName(f"{style.name}: {style.about}")
        self.setToolTip(style.about)
        self.setMinimumHeight(78)

    def sizeHint(self):
        return QSize(190, 78)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QColor(theme.ACCENT if self.isChecked() or self.hasFocus() else theme.BORDER))
        painter.setBrush(QColor(theme.ACCENT_SOFT if self.isChecked() else theme.HOVER if self.underMouse() else theme.RAISED))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 6, 6)
        look = look_for(self.style_id, False) | {"y": 0.5}
        settings = CaptionSettings.model_construct(**look, words=(), joined=False)
        texts = ["big", "words"] if self._style.most_words <= 3 else ["Your", "words", "here"]
        # As if this tile were the lower part of a small video.
        scale = self.width() / 640
        painter.save()
        painter.translate(0, (self.height() - 20) / 2 - 180 * scale)
        painter.scale(scale, scale)
        block = lay_out(texts, settings.model_copy(update={"size": 0.115 if self._style.most_words > 3 else 0.12}), 640, 360)
        paint(painter, block, settings.model_copy(update={"size": 0.115 if self._style.most_words > 3 else 0.12}), 360, 1)
        painter.restore()
        font = self.font()
        font.setPixelSize(theme.SMALL)
        painter.setFont(font)
        painter.setPen(QColor(theme.TEXT if self.isChecked() else theme.MUTED))
        painter.drawText(self.rect().adjusted(0, 0, 0, -6), Qt.AlignmentFlag.AlignHCenter | Qt.AlignmentFlag.AlignBottom, self._style.name)


class AutoEdit(QDialog):
    finished_edit = Signal(object, object)  # EditPlan, to apply, and the MediaItems that came from the folders
    review_clicked = Signal()
    export_clicked = Signal()
    dictionary_clicked = Signal()
    try_again_clicked = Signal()  # with other settings, instead of this result
    settings_clicked = Signal()  # of the AI
    genre_clicked = Signal()

    _planned = Signal(int, object, object, str)  # try, EditPlan or None, Report or None, problem
    _gathered = Signal(int, object, str)  # try, Found or None, problem
    _asking = Signal(int, str, int)  # try, what the AI does, letters
    _asked_ai = Signal(int, int, str)  # try, tokens, why the AI could not help

    OPTIONS, WORKING, DONE = range(3)

    def __init__(self, settings: Settings, analyzer: Analyzer, model, card, assistant: Assistant, parent: QWidget | None = None, known=list):
        """`model` and `card` are asked when an analysis starts, because the user can change them. `known` gives the media of the project."""
        super().__init__(parent)
        self.setWindowTitle("Auto Edit")
        self.setFixedWidth(820)
        self._settings, self._analyzer, self._model, self._card, self._assistant = settings, analyzer, model, card, assistant
        self._target: Target | None = None
        self.edited: Target | None = None  # what the last edit was made of
        self._try = 0  # a cancelled one must not finish later
        self._planned.connect(self._plan_ready)
        self._asking.connect(self._show_asking)
        self._asked_ai.connect(self._ai_done)
        self._known, self._own = known, None  # `_own` is what was found in the folders
        self._gathered.connect(self._files_ready)
        self._ai_problem = ""
        self.genre_now, self._film_genre = Chosen(CLEAN, None), False
        self._template: Template | None = None  # its exact subtitles and sound cleanup are used, as long as nothing else is chosen
        self._kit: brands.Kit | None = None
        analyzer.changed.connect(self._analysis_changed)
        analyzer.failed.connect(self._analysis_failed)
        self.pages = QStackedWidget()
        for page in (self._make_options(), self._make_working(), self._make_done()):
            self.pages.addWidget(page)
        column = QVBoxLayout(self)
        column.setContentsMargins(20, 16, 20, 20)
        column.addWidget(self.pages)
        self._load()

    # Building the pages

    def _card_frame(self) -> tuple[QFrame, QVBoxLayout]:
        card = QFrame()
        card.setObjectName("card")
        inside = QVBoxLayout(card)
        inside.setContentsMargins(14, 10, 14, 12)
        inside.setSpacing(8)
        return card, inside

    def _make_options(self) -> QWidget:
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(12)
        self._what = OneLine("muted")
        self.notice = Notice()
        column.addWidget(self._what)
        self._from = QWidget()
        row = QHBoxLayout(self._from)
        row.setContentsMargins(0, 0, 0, 0)
        self._from_name = label(name="muted", wrap=True)
        without = Button("Without it", tip="The settings stay. Only the exact look of its subtitles goes")
        without.clicked.connect(lambda: self._use_template(None))
        row.addWidget(self._from_name, 1)
        row.addWidget(without)
        self._from.hide()
        column.addWidget(self._from)
        column.addWidget(self.notice)
        sides = QHBoxLayout()
        sides.setSpacing(12)
        left, right = QVBoxLayout(), QVBoxLayout()
        for side in (left, right):
            side.setSpacing(12)
            sides.addLayout(side, 1)
        column.addLayout(sides)

        card, inside = self._card_frame()
        inside.addWidget(label("Shape", "cardTitle"))
        self.shapes = QButtonGroup(self)
        row = QHBoxLayout()
        row.setSpacing(6)
        for number, (_, name, tip) in enumerate(SHAPES):
            button = Button(name, tip=tip)
            button.setCheckable(True)
            button.setProperty("segment", True)
            self.shapes.addButton(button, number)
            row.addWidget(button, 1)
        self.shapes.idClicked.connect(self._shape_chosen)
        inside.addLayout(row)
        self._shape_about = label(name="hint", wrap=True)
        inside.addWidget(self._shape_about)
        left.addWidget(card)

        card, inside = self._card_frame()
        row = QHBoxLayout()
        row.setSpacing(10)
        self._genre_picture = Still()
        self._genre_name, self._genre_about = OneLine("cardTitle", Qt.TextElideMode.ElideRight), label(name="hint", wrap=True)
        self.genre = Button("Genre…", "genre", tip="The feeling of the edit: how fast it is, its zooms, transitions, colors, subtitles and music")
        self.genre.clicked.connect(self.genre_clicked)
        top, texts = QHBoxLayout(), QVBoxLayout()
        texts.setSpacing(2)
        texts.addWidget(self._genre_name)
        top.addWidget(self._genre_about, 1, Qt.AlignmentFlag.AlignTop)
        top.addWidget(self.genre, 0, Qt.AlignmentFlag.AlignBottom)
        texts.addLayout(top, 1)
        row.addWidget(self._genre_picture, 0, Qt.AlignmentFlag.AlignTop)
        row.addLayout(texts, 1)
        inside.addLayout(row)
        left.addWidget(card)

        card, inside = self._card_frame()
        self.cut = QCheckBox("Auto Cut")
        self._cut_about = label(name="hint", wrap=True)
        self.strengths = QButtonGroup(self)
        row = QHBoxLayout()
        row.setSpacing(6)
        for number, (_, name, tip) in enumerate(STRENGTH_NAMES):
            button = Button(name, tip=tip)
            button.setCheckable(True)
            button.setProperty("segment", True)
            self.strengths.addButton(button, number)
            row.addWidget(button, 1)
        self.strengths.idToggled.connect(lambda number, on: self._cut_about.setText(STRENGTH_NAMES[number][2] + ".") if on else None)
        self.length = QComboBox()
        self.length.setAccessibleName("Length of the finished video")
        self.length.addItem("Keep the full length", None)
        for seconds in TARGETS:
            self.length.addItem(f"At most {seconds} seconds", seconds)
        inside.addWidget(self.cut)
        inside.addLayout(row)
        inside.addWidget(self._cut_about)
        inside.addWidget(self.length)
        self.best = QCheckBox("Let the AI keep the best parts")
        self.best.toggled.connect(self._show_ai)
        self._best_about = label(name="hint", wrap=True)
        self._connect = Button("Connect an AI")
        self._connect.clicked.connect(self.settings_clicked)
        row = QHBoxLayout()
        row.addWidget(self._best_about, 1)
        row.addWidget(self._connect, 0, Qt.AlignmentFlag.AlignTop)
        inside.addWidget(self.best)
        inside.addLayout(row)
        self._assistant.changed.connect(self._show_ai)
        self._cut_parts = [*self.strengths.buttons(), self.length, self._cut_about, self.best, self._best_about]
        self.cut.toggled.connect(self._show_choices)
        left.addWidget(card)
        left.addStretch()

        card, inside = self._card_frame()
        self.subtitles = QCheckBox("Auto Subtitles")
        self.styles = QButtonGroup(self)
        grid = QGridLayout()
        grid.setSpacing(8)
        for number, style in enumerate(STYLES):
            tile = StyleTile(style)
            self.styles.addButton(tile, number)
            grid.addWidget(tile, number // 3, number % 3)
        self.language = LanguageBox()
        words = Button("Names and words…", tip="Fix names and words that are often misheard")
        words.clicked.connect(self.dictionary_clicked)
        row = QHBoxLayout()
        row.addWidget(self.language, 1)
        row.addWidget(words)
        inside.addWidget(self.subtitles)
        inside.addLayout(grid)
        inside.addLayout(row)
        self._subtitle_parts = [*self.styles.buttons(), self.language, words]
        self.subtitles.toggled.connect(self._show_choices)
        right.addWidget(card)

        card, inside = self._card_frame()
        self.effects = QCheckBox("Auto Effects")
        self.zooms = QCheckBox("Zooms")
        self.transitions, self.graphics, self.colors = QCheckBox("Transitions"), QCheckBox("Graphics"), QCheckBox("Color look")
        self.overlays, self.video_effects = QCheckBox("Overlays"), QCheckBox("Video effects")
        self.clean = QCheckBox("Clean up the sound")
        self.clean.setToolTip("Less noise, an even voice, and the loudness that websites use")
        self.music, self.sounds, self.pictures = Choice("Music"), Choice("Sound effects"), Choice("Pictures and clips for the overlays")
        self.music.activated.connect(lambda _: self._folder_chosen(self.music, "music_folder", "Choose your music folder"))
        self.sounds.activated.connect(lambda _: self._folder_chosen(self.sounds, "sounds_folder", "Choose your folder with sound effects"))
        self.pictures.activated.connect(lambda _: self._folder_chosen(self.pictures, "pictures_folder", "Choose your folder with pictures and clips"))
        inside.addWidget(self.effects)
        grid = QGridLayout()
        grid.setVerticalSpacing(0)
        self.my_brand = QCheckBox("My brand")
        for number, box in enumerate((self.zooms, self.transitions, self.video_effects, self.graphics, self.overlays, self.colors, self.clean, self.my_brand)):
            grid.addWidget(box, number // 3, number % 3)
        inside.addLayout(grid)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self.music, 1)
        row.addWidget(self.sounds, 1)
        inside.addLayout(row)
        inside.addWidget(self.pictures)
        inside.addWidget(label("Overlays show what is said, with your own files that are named after it, such as coffee.jpg. For the rest it makes stand-ins that you can replace.", "hint", wrap=True))
        inside.addWidget(label("Only use music, sounds and pictures that you may use.", "hint", wrap=True))
        self._effect_parts = [self.zooms, self.clean, self.music, self.sounds]
        for box in (self.effects, self.zooms, self.transitions, self.video_effects, self.graphics, self.overlays, self.colors, self.clean):
            box.toggled.connect(self._show_choices)
        right.addWidget(card)
        right.addStretch()

        self._again = QWidget()
        again = QVBoxLayout(self._again)
        again.setContentsMargins(2, 0, 0, 0)
        again.setSpacing(2)
        self.keep = QRadioButton("Keep my manual edits")
        self.over = QRadioButton("Start over from the original")
        again.addWidget(self.keep)
        again.addWidget(self.over)
        column.addWidget(self._again)

        self.start = Button("Auto Edit", "magic", primary=True)
        self.start.setMinimumHeight(42)
        self.start.clicked.connect(self.begin)
        column.addWidget(self.start)
        self._hint = label(name="hint", wrap=True)
        self._hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column.addWidget(self._hint)
        return page

    def _make_working(self) -> QWidget:
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(150, 0, 150, 0)
        column.setSpacing(10)
        self._step = label(name="emptyTitle", wrap=True)
        self._bar = QProgressBar(textVisible=False, maximum=1000)
        self._note = label(name="muted", wrap=True)
        cancel = Button("Cancel")
        cancel.clicked.connect(self.cancel)
        column.addStretch()
        for part in (self._step, self._bar, self._note):
            column.addWidget(part)
        column.addWidget(cancel, 0, Qt.AlignmentFlag.AlignLeft)
        column.addStretch()
        return page

    def _make_done(self) -> QWidget:
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(150, 0, 150, 0)
        column.setSpacing(10)
        self._result = label(name="bigNumber")
        self._result.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._details = label(name="emptyText", wrap=True)
        self._details.setAlignment(Qt.AlignmentFlag.AlignCenter)
        review = Button("Review edits", "play", primary=True, tip="Close this and watch your edit")
        review.clicked.connect(lambda: (self.accept(), self.review_clicked.emit()))
        export = Button("Export…", "export")
        export.clicked.connect(lambda: (self.accept(), self.export_clicked.emit()))
        again = Button("Change the settings")
        again.clicked.connect(self.try_again_clicked)
        column.addStretch()
        column.addWidget(label("Your edit is ready", "emptyTitle"), 0, Qt.AlignmentFlag.AlignCenter)
        column.addWidget(self._result)
        column.addWidget(self._details)
        self._stand_ins = label(name="hint", wrap=True)
        self._stand_ins.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column.addWidget(self._stand_ins)
        self._ai_told = label(name="warningText", wrap=True)
        self._ai_told.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column.addWidget(self._ai_told)
        column.addSpacing(10)
        for button in (review, export, again):
            column.addWidget(button)
        column.addStretch()
        return page

    # Choices

    def _load(self) -> None:
        saved = self._settings.get("auto_edit", {})
        self.cut.setChecked(saved.get("cut", True))
        self.best.setChecked(saved.get("best", False))
        self.subtitles.setChecked(saved.get("subtitles", True))
        ids = [s[0] for s in STRENGTH_NAMES]
        self.strengths.button(ids.index(saved["strength"]) if saved.get("strength") in ids else 1).setChecked(True)
        styles = [s.id for s in STYLES]
        self.styles.button(styles.index(saved["style"]) if saved.get("style") in styles else 0).setChecked(True)
        self.keep.setChecked(True)
        self.effects.setChecked(saved.get("effects", True))
        self.zooms.setChecked(saved.get("zooms", True))
        self.clean.setChecked(saved.get("clean", True))
        self.transitions.setChecked(saved.get("transitions", True))
        self.graphics.setChecked(saved.get("graphics", True))
        self.colors.setChecked(saved.get("colors", True))
        self.overlays.setChecked(saved.get("overlays", True))
        self.video_effects.setChecked(saved.get("video_effects", True))
        self.my_brand.setChecked(saved.get("brand", False))
        self.show_brand()
        self._fill_folders(saved.get("music", ""), saved.get("sounds", False), saved.get("pictures", False))
        self._before_reel: tuple[int, int] | None = None  # style and length
        self._genre_shape = ""  # chosen together with a genre, and not by the user
        shapes = [s[0] for s in SHAPES]
        self.shapes.button(shapes.index(saved["shape"]) if saved.get("shape") in shapes else int(saved.get("reel", False))).setChecked(True)
        self._film_genre = False  # chosen together with a cinematic shape, and not by the user
        try:
            use = GenreUse(**saved["genre"]) if saved.get("genre") else None
        except (TypeError, ValueError):
            use = None
        self._show_genre(chosen_of(use))
        self.length.setCurrentIndex(max(0, self.length.findData(saved.get("length"))))
        self._show_choices()

    # Shape

    @property
    def shape(self) -> str:
        return SHAPES[self.shapes.checkedId()][0]

    @property
    def reel(self) -> bool:
        return self.shape == "reel"

    def _go_to_shape(self, shape: str) -> None:
        number = [s[0] for s in SHAPES].index(shape)
        self.shapes.button(number).setChecked(True)
        self._shape_chosen(number)

    def _shape_chosen(self, _number: int) -> None:
        """A reel is short, with big words, and a film gets the Cinematic genre. All of it can be changed after this."""
        self._genre_shape = ""
        if self._before_reel:
            self.styles.button(self._before_reel[0]).setChecked(True)
            self.length.setCurrentIndex(self._before_reel[1])
            self._before_reel = None
        film = self.shape in ("cinema", "wide")
        if self._film_genre and not film:
            self.set_genre(Chosen(CLEAN, None))
        elif film and self.genre_now.use is None:
            self.set_genre(chosen_of(GenreUse(id="cinematic", name="Cinematic")))
            self._film_genre = self.genre_now.use is not None
        if self.reel:
            self._before_reel = self.styles.checkedId(), self.length.currentIndex()
            if self.genre_now.use is None:
                self._choose_style("bold_reel")
            if self.length.currentData() is None:
                self.length.setCurrentIndex(self.length.findData(60))
        self._show_choices()

    # Genre

    def _choose_style(self, style: str) -> None:
        self.styles.button([s.id for s in STYLES].index(style)).setChecked(True)

    def _show_genre(self, chosen: Chosen) -> None:
        self.genre_now, self._film_genre = chosen, False
        name = chosen.use.name if chosen.use else "No genre"
        level = f", {chosen.use.level}" if chosen.use and chosen.use.level != "normal" else ""
        self._genre_name.setText(name + level)
        self._genre_about.setText(chosen.genre.about if chosen.use else "Simple cuts and calm zooms")
        self._genre_picture.show_genre(chosen.genre)

    def set_genre(self, chosen: Chosen) -> None:
        """It sets how much is cut and the style of the subtitles, and some genres also the shape. What the user changes after that wins."""
        self._show_genre(chosen)
        wanted = chosen.genre.suits.shape if chosen.use else ""
        if self._genre_shape and self._genre_shape != wanted and self.shape == self._genre_shape:  # back to what it was
            self._go_to_shape("same")
        if wanted and self.shape == "same" and not (self._target and self._target.base):
            self._go_to_shape(wanted)
            self._genre_shape = wanted
        self.strengths.button([s[0] for s in STRENGTH_NAMES].index(chosen.genre.cutting.strength)).setChecked(True)
        self._choose_style(chosen.genre.captions.style if chosen.use or not self.reel else "bold_reel")
        self._show_choices()

    def video(self, files: dict[str, Path]) -> Video | None:
        """What a genre can be tried on."""
        if self._target is None:
            return None
        base = self._target.base
        plan = self._target.plan.changed(format=base.format) if base and self.shape == "same" else self._target.plan
        return Video(plan, self._target.media, self.shape, files=files, pictures=over_items(self._known(), plan))

    # Music, sound effects and pictures. The data of a choice is a file, "folder" for one from the folder, "" for none, or "choose".

    def _folder(self, name: str) -> Path | None:
        folder = self._settings.get(name, "")
        return Path(folder) if folder and Path(folder).is_dir() else None

    @property
    def pictures_folder(self) -> Path | None:
        return self._folder("pictures_folder") if self.pictures.currentData() == "folder" else None

    def _fill_folders(self, music: str, sounds: bool, pictures: bool) -> None:
        folder = self._folder("music_folder")
        self.music.clear()
        self.music.addItem("No music", "")
        if folder:
            self.music.addItem(f"Pick one from {folder.name}", "folder")
            for file in sound_files(folder)[:300]:
                self.music.addItem(file.stem, str(file))
        self.music.addItem("Choose a music folder…", "choose")
        folder = self._folder("sounds_folder")
        self.sounds.clear()
        self.sounds.addItem("No sound effects", "")
        if folder:
            self.sounds.addItem(f"Sounds from {folder.name}", "folder")
        self.sounds.addItem("Choose a sound folder…", "choose")
        folder = self._folder("pictures_folder")
        self.pictures.clear()
        self.pictures.addItem("Pictures and clips of this project", "")
        if folder:
            self.pictures.addItem(f"Also pictures and clips from {folder.name}", "folder")
        self.pictures.addItem("Choose a folder with pictures and clips…", "choose")
        for box in (self.music, self.sounds, self.pictures):
            box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            box.setMinimumContentsLength(12)
        self.music.setCurrentIndex(max(0, self.music.findData(music)))
        self.sounds.setCurrentIndex(max(0, self.sounds.findData("folder" if sounds else "")))
        self.pictures.setCurrentIndex(max(0, self.pictures.findData("folder" if pictures else "")))
        self._folders_before = self._folders_now()

    def _folders_now(self) -> dict[QComboBox, str]:
        return {box: box.currentData() for box in (self.music, self.sounds, self.pictures)}

    def _folder_chosen(self, box: QComboBox, name: str, title: str) -> None:
        now = self._folders_now()
        if box.currentData() == "choose":
            folder = QFileDialog.getExistingDirectory(self, title, self._settings.get(name, ""))
            now[box] = "folder" if folder else self._folders_before[box]
            if folder:
                self._settings.set(name, folder)
            self._fill_folders(now[self.music], now[self.sounds] == "folder", now[self.pictures] == "folder")
            types, what = (IMAGE_TYPES + VIDEO_TYPES, "pictures or clips") if box is self.pictures else (AUDIO_TYPES, "sound files")
            if folder and not sound_files(Path(folder), types):
                self.notice.show_text(f"There are no {what} in that folder.")
        self._folders_before = now

    def _wanted(self) -> Wanted | None:
        """The files that have to be found first."""
        on = self.effects.isChecked()
        song, folder = self.music.currentData() if on else "", self._folder("sounds_folder") if on and self.sounds.currentData() == "folder" else None
        song = self._folder("music_folder") if song == "folder" else Path(song) if song else None
        pictures = self.pictures_folder if on and self._has_overlays() else None
        if song is None and folder is None and pictures is None:
            return None
        length = sum(i.duration for i in self._target.media.values())
        said = said_names(self._analyzer.result(m) for m in self._target.media) if pictures else frozenset()
        return Wanted(song, folder, min(length, self.length.currentData() or length), self._settings.get("last_song", ""), self.genre_now.genre.music.moods, pictures, said)

    def _has_overlays(self) -> bool:
        return self.overlays.isChecked() and self.genre_now.genre.overlays.style != "none"

    def options(self) -> Options:
        return Options(
            cut=self.cut.isChecked(), strength=STRENGTH_NAMES[self.strengths.checkedId()][0], target=self.length.currentData(),
            subtitles=self.subtitles.isChecked(), style=STYLES[self.styles.checkedId()].id, keep_manual=self.keep.isChecked(),
            shape=self.shape, genre=self.genre_now.genre, use=self.genre_now.use,
            **{name: self.effects.isChecked() and box.isChecked() for name, box in (("zooms", self.zooms), ("transitions", self.transitions), ("graphics", self.graphics), ("overlays", self.overlays), ("video_effects", self.video_effects), ("colors", self.colors), ("cleanup", self.clean))},
            music=as_song(self._own.song, self._analyzer.result(self._own.song.id)) if self._own and self._own.song else None,
            effects=self._own.as_effects() if self._own else (), own=self._own_pictures(), **self._from_template(),
        )  # fmt: skip

    # A template, and the brand

    def use_style(self, style: Template) -> None:
        """Everything is set as in the template, and can still be changed."""
        self._before_reel, self._genre_shape = None, ""
        shape = style.shape if style.shape in {s[0] for s in SHAPES} else "same"
        self.shapes.button([s[0] for s in SHAPES].index(shape if not (self._target and self._target.base) or shape != "same" else "same")).setChecked(True)
        self._show_genre(Chosen(style.genre, style.use))
        if style.use is None:
            self._genre_name.setText("From the template")
            self._genre_about.setText("How fast it is, its zooms and colors")
        self.cut.setChecked(style.cut)
        self.strengths.button([s[0] for s in STRENGTH_NAMES].index(style.genre.cutting.strength)).setChecked(True)
        if style.length and self.length.findData(style.length) < 0:
            self.length.addItem(f"At most {style.length} seconds", style.length)
        self.length.setCurrentIndex(max(0, self.length.findData(style.length)))
        self.subtitles.setChecked(style.subtitles)
        self._choose_style(style.words.style if style.words else style.genre.captions.style)
        parts = ((self.zooms, style.zooms), (self.transitions, style.transitions), (self.video_effects, style.video_effects), (self.graphics, style.graphics), (self.overlays, style.overlays), (self.colors, style.colors), (self.clean, style.cleanup is not None))
        self.effects.setChecked(any(on for _, on in parts) or style.music or style.sounds)
        for box, on in parts:
            box.setChecked(on)
        self._fill_folders(self.music.currentData() or "folder" if style.music else "", style.sounds, self.pictures.currentData() == "folder")
        self.my_brand.setChecked(style.brand and self.my_brand.isEnabled())
        self._use_template(style)

    def _use_template(self, style: Template | None) -> None:
        self._template = style
        self._from.setVisible(style is not None)
        if style:
            missing = [name for name, wanted, there in (("a music folder", style.music, self._folder("music_folder")), ("a folder with sound effects", style.sounds, self._folder("sounds_folder")), ("your brand", style.brand, self.my_brand.isEnabled())) if wanted and not there]
            self._from_name.setText(f"From your template “{style.name}”: {told_style(style)}." + (f" It also wants {' and '.join(missing)}." if missing else ""))
        self._show_choices()

    def _from_template(self) -> dict:
        style = self._template
        if style is None:
            return {}
        same = style.words is not None and style.words.style == STYLES[self.styles.checkedId()].id
        return {"words": style.words.over if same else None, "cleaning": style.cleanup}

    def show_brand(self) -> None:
        there = bool(brands.load())
        self.my_brand.setEnabled(there)
        self.my_brand.setToolTip("Your logo, intro, outro, font and colors" if there else "Make your brand first: Extras > My brand")
        if not there:
            self.my_brand.setChecked(False)

    def _own_pictures(self) -> tuple:
        """Of the project first, and then from the folder."""
        if self._target is None:
            return ()
        items = {i.id: i for i in (*over_items(self._known(), self._target.plan), *(self._own.pictures if self._own else ()))}
        return own_of(items.values(), self.pictures_folder)

    def _show_choices(self, *_) -> None:
        for part in self._cut_parts:
            part.setEnabled(self.cut.isChecked())
        for part in self._subtitle_parts:
            part.setEnabled(self.subtitles.isChecked())
        for part in self._effect_parts:
            part.setEnabled(self.effects.isChecked())
        feel = self.genre_now.genre
        passing = bool(feel.transitions.kinds or feel.transitions.opening or feel.transitions.closing)
        for box, has in ((self.transitions, passing), (self.graphics, feel.graphics.style != "none"), (self.overlays, feel.overlays.style != "none"), (self.video_effects, bool(feel.effects.kinds or feel.effects.words or feel.effects.whole)), (self.colors, feel.colors != ColorSettings())):
            box.setEnabled(self.effects.isChecked() and has)
            box.setToolTip("" if has else f"{feel.name if self.genre_now.use else 'Without a genre there are'} {'has ' if self.genre_now.use else ''}none. Choose a genre that has them.")
        self.pictures.setEnabled(self.effects.isChecked() and self._has_overlays())
        self.start.setEnabled(self.cut.isChecked() or self.subtitles.isChecked() or self.effects.isChecked() or self.shape != "same")
        self._shape_about.setText({"reel": "The frame follows the face. You can move it by hand later.", "wide": "16:9, with black bars above and below the picture."}.get(self.shape, ""))
        self._shape_about.setVisible(bool(self._shape_about.text()))
        self._show_ai()

    @property
    def asks_ai(self) -> bool:
        return self.cut.isChecked() and self.best.isChecked() and self._assistant.choice is not None

    def _show_hint(self) -> None:
        listens = self._target is not None and any(i.has_audio for i in self._target.media.values())
        model: SpeechModel = self._model()
        first = f"The first time, this downloads the speech model ({file_size(model.size)})." if listens and not model.ready else ""
        self._hint.setText(first or ("Only the AI step leaves this PC." if self.asks_ai else "Everything happens on this PC."))

    def _show_ai(self, *_) -> None:
        """Also what is sent, and about how much, before anything is sent."""
        choice = self._assistant.choice
        self.best.setEnabled(self.cut.isChecked() and choice is not None)
        self._connect.setVisible(choice is None)
        if choice is None:
            self._best_about.setText("It removes boring and off-topic parts. This needs an AI service.")
        elif not self.best.isChecked() or not self._target:
            self._best_about.setText(f"{choice.name} reads what is said, and removes boring and off-topic parts.")
        else:
            words = sum(len(f.transcript.words) for m in self._target.media if (f := self._analyzer.result(m)) and f.transcript)
            guess = words * 6 if words else sum(i.duration for i in self._target.media.values()) * 15  # letters
            tokens = round(guess / 3.5 + (len(SYSTEM) + len(best_parts(60)) + 4500) / 3.5, -2)
            self._best_about.setText(f"Sends the words and times of your video to {choice.name}: about {tokens:,.0f} tokens. The video itself is not sent.")
        self._show_hint()
        self._fit()

    def _fit(self) -> None:
        """The window is as high as its texts need. Qt doesn't work that out for pages in a stack."""
        inside = self.layout().contentsMargins()
        self.pages.setMinimumHeight(self.pages.widget(self.OPTIONS).layout().totalHeightForWidth(self.width() - inside.left() - inside.right()))
        self.adjustSize()

    def show_for(self, target: Target) -> None:
        if self.pages.currentIndex() == self.WORKING:  # still busy with the last one
            self.show()
            return
        self._target = target
        if target is not self.edited:  # not when the settings of the last one are changed
            self._use_template(None)
        self.show_brand()
        names = [item.path.name for item in target.media.values()]
        self._what.setText(names[0] if len(names) == 1 else f"{len(names)} files on the timeline")
        self._again.setVisible(target.has_manual or target.base is not None)
        self.keep.setText("Add it after my edit" if target.base else "Keep my manual edits")
        self.over.setText("Replace my edit with it" if target.base else "Start over from the original")
        self.keep.setChecked(True)
        use = (target.base or target.plan).genre
        if use is not None and use != self.genre_now.use and chosen_of(use).use:  # the genre this edit has already
            self.set_genre(chosen_of(use))
        self._show_ai()
        found = [self._analyzer.result(m) for m in target.media]
        asked = next((f.transcript.asked for f in found if f and f.transcript), None)
        self.language.choose(asked or self._settings.get("speech_language", "auto"))
        self._show_hint()
        self.notice.hide()
        self.pages.setCurrentIndex(self.OPTIONS)
        self.show()
        self._fit()
        self.start.setFocus()

    # Working

    def begin(self) -> None:
        choice = self.options()
        self._settings.set("auto_edit", {
            "best": self.best.isChecked(), "cut": choice.cut, "strength": choice.strength, "subtitles": choice.subtitles, "style": choice.style, "shape": self.shape, "length": choice.target,
            "effects": self.effects.isChecked(), "zooms": self.zooms.isChecked(), "clean": self.clean.isChecked(), "music": self.music.currentData(), "sounds": self.sounds.currentData() == "folder",
            "transitions": self.transitions.isChecked(), "graphics": self.graphics.isChecked(), "overlays": self.overlays.isChecked(), "video_effects": self.video_effects.isChecked(), "pictures": self.pictures.currentData() == "folder", "colors": self.colors.isChecked(), "brand": self.my_brand.isChecked(), "genre": choice.use.model_dump(mode="json") if choice.use else None,
        })  # fmt: skip
        self._settings.set("speech_language", self.language.currentData())
        if choice.use:
            remember(self._settings, choice.use.id)
        self.notice.hide()
        self._try += 1
        self.pages.setCurrentIndex(self.WORKING)
        self._show_step("Starting", 0, "")
        self._asked: set[str] = set()
        self._own: Found | None = None
        self._go_on()

    def _go_on(self) -> None:
        """Analyze what isn't analyzed yet, and then make the plan."""
        if self.pages.currentIndex() != self.WORKING:
            return
        language = self.language.currentData()
        for media_id, item in self._target.media.items():
            if ready(item, self._analyzer.result(media_id), language):
                continue
            if self._analyzer.work(media_id):
                return
            if media_id in self._asked and self._analyzer.result(media_id) is not None:
                self._problem(f"{item.path.name} could not be analyzed.")
                return
            if media_id not in self._asked:
                self._asked.add(media_id)
                self._analyzer.analyze(item, self._model().id, language, self._card())
            return
        if not self._ready_files():
            return
        self._show_step("Making the edits", 1, "")
        self._ai_problem = ""
        target, choice, this = self._target, self.options(), self._try
        found = {m: self._analyzer.result(m) for m in target.media}
        dictionary = self._settings.get("dictionary", {})
        brand = brands.load() if self.my_brand.isChecked() else None
        threading.Thread(target=self._plan, args=(this, target, found, choice, dictionary, self._assistant.choice if self.asks_ai else None, brand), daemon=True).start()

    def _ready_files(self) -> bool:
        """The music, sound effects and pictures are found, and the beats of the music are known."""
        if self._own is None:
            wanted = self._wanted()
            if wanted is None:
                self._own = Found()
                return True
            self._show_step("Choosing " + ("music and sounds" if wanted.song or wanted.effects else "pictures"), 1, "")
            threading.Thread(target=self._gather, args=(self._try, wanted, list(self._known())), daemon=True).start()
            return False
        song = self._own.song
        if song is None:
            return True
        self._analyzer.look(song)
        found = self._analyzer.result(song.id)
        if (found is None or found.beats is None or found.sound is None) and song.id not in self._asked:
            self._asked.add(song.id)
            self._show_step(STEPS["beats"], 0, song.path.name)
            self._analyzer.listen_to_music(song)
        return self._analyzer.work(song.id) is None  # without beats it is still music

    def _gather(self, this: int, wanted: Wanted, known: list[MediaItem]) -> None:
        try:
            self._gathered.emit(this, gather(wanted, known, lambda: this != self._try), "")
        except MediaError as e:
            self._gathered.emit(this, None, str(e))
        except Exception:
            log.exception("Could not look in the folders")
            self._gathered.emit(this, None, "Your folders could not be read. The log has details (Help > Open log folder).")

    def _files_ready(self, this: int, found: Found | None, problem: str) -> None:
        if this != self._try or self.pages.currentIndex() != self.WORKING:
            return
        if found is None:
            self._problem(problem)
            return
        self._own = found
        if found.song:
            self._settings.set("last_song", str(found.song.path))
        self._go_on()

    def _plan(self, this: int, target: Target, found: dict[str, Analysis], choice: Options, dictionary: dict[str, str], ai, brand: brands.Brand | None = None) -> None:
        try:
            kit = brands.open_kit(brand, self._known()) if brand else None
            self._kit = kit
            joins = target.base is not None and choice.keep_manual
            start = target.plan.changed(format=target.base.format) if joins else target.plan  # new clips get the shape of the edit
            choice = replace(choice, brand=kit)
            if ai:
                plan, tokens, problem = with_ai(start, target.media, found, choice, fits, dictionary, ai, self._assistant.usage, self._assistant.question,
                                                lambda text, size: self._asking.emit(this, text, size), lambda: this != self._try)  # fmt: skip
                self._asked_ai.emit(this, tokens, problem)
            else:
                plan = auto_edit(start, target.media, found, choice, fits, dictionary)
            if playing_clips(plan):
                told = report(plan, target.media)
                if joins:  # one intro and one outro, around all of it
                    plan, mine = apart(plan)
                    base, there = apart(target.base)
                    media = {i.id: i for i in self._known()} | target.media
                    plan = add_after(base, plan, media, {m: f for m in media if (f := self._analyzer.result(m))})
                    plan = together(plan, mine if kit else there)
                self._planned.emit(this, plan, told, "")
            else:
                self._planned.emit(this, None, None, "Nothing would be left with these settings. Try Light, or switch Auto Cut off.")
        except AIError:
            pass  # the user pressed Cancel
        except Exception:
            log.exception("Auto Edit failed")
            self._planned.emit(this, None, None, "Something went wrong. The log has details (Help > Open log folder).")

    def _plan_ready(self, this: int, plan: EditPlan | None, told: Report | None, problem: str) -> None:
        if this != self._try or self.pages.currentIndex() != self.WORKING:
            return
        if plan is None:
            self._problem(problem)
            return
        self._result.setText(f"{clock(told.before)[:-1]}  →  {clock(told.after)[:-1]}")
        parts = [self.genre_now.use.name] if self.genre_now.use else []
        parts.append(_count(told.cuts, "cut"))
        if self.subtitles.isChecked():
            parts.append(_count(told.captions, "subtitle"))
            languages = {f.transcript.language for m in self._target.media if (f := self._analyzer.result(m)) and f.transcript and f.transcript.lines}
            parts += [language_name(code) for code in sorted(languages)]
        parts += [_count(n, name) for n, name in ((told.zooms, "zoom"), (told.transitions, "transition"), (told.effects, "effect"), (told.graphics, "graphic"), (told.overlays, "overlay"), (told.sounds, "sound effect")) if n]
        if told.music:
            parts.append("music")
        self._details.setText(" · ".join(parts))
        one, many = "1 overlay is a stand-in. Double-click it", f"{told.stand_ins} overlays are stand-ins. Double-click one"
        self._stand_ins.setText(f"{one if told.stand_ins == 1 else many} on the timeline to put your own picture or clip there." if told.stand_ins else "")
        self._stand_ins.setVisible(bool(told.stand_ins))
        self._ai_told.setText(f"The AI could not help, so this is the edit without it. {self._ai_problem}" if self._ai_problem else "")
        self._ai_told.setVisible(bool(self._ai_problem))
        self.edited = self._target
        self.pages.setCurrentIndex(self.DONE)
        used = plan.media_ids()
        self.finished_edit.emit(plan, [item for item in (*(self._own.items if self._own else ()), *(self._kit.items if self._kit else ())) if item.id in used])

    @property
    def told(self) -> str:
        """What came out of it, in a line or two."""
        return "\n".join(part for part in (f"{self._result.text()}  ({self._details.text()})", self._stand_ins.text(), self._ai_told.text()) if part)

    def _show_asking(self, this: int, text: str, letters: int) -> None:
        if this == self._try and self.pages.currentIndex() == self.WORKING:
            self._show_step("Director is thinking", 1, f"The AI chooses the best parts. {text}" + (f", {letters:,} letters written." if letters else "…"))

    def _ai_done(self, this: int, tokens: int, problem: str) -> None:
        if tokens:
            self._assistant.count(tokens)
        if this == self._try:
            self._ai_problem = problem

    def _show_step(self, text: str, done: float, note: str) -> None:
        self._step.setText(text)
        self._bar.setValue(round(done * 1000))
        self._note.setText(note)

    def _is_song(self, media_id: str) -> bool:
        return bool(self._own and self._own.song and self._own.song.id == media_id and media_id in self._asked)

    def _analysis_changed(self, media_id: str) -> None:
        if self.pages.currentIndex() != self.WORKING or not self._target or (media_id not in self._target.media and not self._is_song(media_id)):
            return
        work = self._analyzer.work(media_id)
        if not work:
            self._go_on()
        elif self._is_song(media_id):
            self._show_step(STEPS["beats"], work.done, self._own.song.path.name)
        elif work.step:
            many = len(self._target.media) > 1
            note = f"Step {work.steps.index(work.step) + 1} of {len(work.steps)}" + (f" · {self._target.media[media_id].path.name}" if many else "")
            if work.step == "model":
                note = f"{file_size(int(work.done * self._model().size))} of {file_size(self._model().size)}. This is only needed once."
            self._show_step(STEPS[work.step], work.done, note)

    def _analysis_failed(self, media_id: str, message: str) -> None:
        if self.pages.currentIndex() == self.WORKING and self._target and media_id in self._target.media:
            self._problem(message)
        elif self.pages.currentIndex() == self.WORKING and self._is_song(media_id):
            log.warning("No beats for the music: %s", message)

    def _problem(self, text: str) -> None:
        self._try += 1
        self.pages.setCurrentIndex(self.OPTIONS)
        self.notice.show_text(text)
        self._fit()

    def cancel(self) -> None:
        self._try += 1
        self.pages.setCurrentIndex(self.OPTIONS)
        for media_id in self._asked:
            self._analyzer.cancel(media_id)

    def reject(self) -> None:
        if self.pages.currentIndex() == self.WORKING:
            self.cancel()
        super().reject()


def _count(number: int, name: str) -> str:
    return f"{number} {name}" + ("" if number == 1 else "s")
