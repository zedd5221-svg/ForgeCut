"""What the windows for shorts and for many videos have in common: how the videos are made, and how far each one is."""

from pathlib import Path

from PySide6.QtCore import QStandardPaths, Signal
from PySide6.QtWidgets import QCheckBox, QFileDialog, QFormLayout, QWidget

from ..core.settings import Settings
from ..extras import brand as brands
from ..extras.making import ANALYZING, DONE, EDITING, EXPORTING, FAILED, MUSIC, OPENING, STOPPED, WAITING, Recipe, Task
from ..extras.style import STYLES, Style, of_genre, simple, told
from ..genres.store import all_genres
from ..render.presets import PRESETS, preset_of
from .analysis import STEPS, LanguageBox
from .extra import line_of
from .subtitles import Choice
from .widgets import Button, OneLine, clock, label

STAGES = {WAITING: "Waiting", OPENING: "Opening", ANALYZING: "Listening and looking", MUSIC: "Choosing music and sounds", EDITING: "Editing", EXPORTING: "Exporting", DONE: "Done", FAILED: "Could not be made", STOPPED: "Stopped"}
VIDEOS = QStandardPaths.StandardLocation.MoviesLocation


def told_of(task: Task) -> str:
    """How far it is, for its row."""
    if task.stage == FAILED:
        return task.error or STAGES[FAILED]
    if task.stage == DONE:
        return f"Done, {clock(task.length)[:-3]} long"
    text = STEPS.get(task.step, STAGES[task.stage]) if task.stage == ANALYZING else STAGES[task.stage]
    if task.stage in (ANALYZING, EXPORTING) and task.done > 0:
        text += f", {task.done:.0%}"
    if task.left >= 0:
        text += f", {clock(task.left)[:-3]} left"
    return text


class RecipeBox(QWidget):
    """The template, the format, and where the videos go."""

    changed = Signal()

    def __init__(self, settings: Settings, name: str, reel: bool, folder_name: str):
        """`name` is under what the choices are remembered."""
        super().__init__()
        self._settings, self._name, self._reel, self._folder_name = settings, name, reel, folder_name
        self.styles: list[Style] = []
        self.template = Choice("Template")
        self.template.activated.connect(lambda _: self._show())
        self.format = Choice("Format")
        for preset in PRESETS:
            if preset.id != "custom":
                self.format.addItem(preset.name if preset.id != "same" else "As the template says", preset.id)
        self.format.activated.connect(lambda _: self._show())
        self.about = label(name="hint", wrap=True)
        self.language = LanguageBox()
        self.videos, self.projects = QCheckBox("Finished videos"), QCheckBox("Projects, to change them later")
        self.brand, self.music, self.sounds = QCheckBox("My brand"), QCheckBox("Music from my folder"), QCheckBox("Sound effects from my folder")
        for box in (self.videos, self.projects):
            box.toggled.connect(lambda _: self.changed.emit())
        self._folder = OneLine("muted")
        choose = Button("Change…", "folder")
        choose.clicked.connect(self._choose)
        form = QFormLayout(self)
        form.setContentsMargins(0, 0, 0, 0)
        form.setVerticalSpacing(8)
        form.addRow(label("Template", "muted"), self.template)
        form.addRow(label(), self.about)
        self._format_label = label("Format", "muted")
        form.addRow(self._format_label, self.format)
        form.addRow(label("Language", "muted"), self.language)
        form.addRow(label("Use", "muted"), line_of(self.brand, self.music, self.sounds, None, space=14))
        form.addRow(label("Make", "muted"), line_of(self.videos, self.projects, None, space=14))
        form.addRow(label("Folder", "muted"), line_of((self._folder, 1), choose))
        if reel:  # they are always upright
            self._format_label.hide()
            self.format.hide()

    def load(self, chosen: Style | None = None) -> None:
        """The user's templates first, then one for every genre."""
        saved = self._settings.get(self._name, {})
        shape = "reel" if self._reel else "same"
        self.styles = [*STYLES.all(), simple(shape), *(of_genre(g, shape) for g in all_genres())]
        if chosen and chosen.id not in {s.id for s in self.styles if s.id}:
            self.styles.insert(0, chosen)
        self.template.clear()
        for style in self.styles:
            self.template.addItem(style.name if style.id or style.use is None else f"Genre: {style.name}", style.id or (style.use.id if style.use else "simple"))
        wanted = chosen.id if chosen and chosen.id else saved.get("template", "simple")
        self.template.setCurrentIndex(max(0, self.template.findData(wanted)) if self.template.findData(wanted) >= 0 or chosen else self.template.findData("simple"))
        self.format.setCurrentIndex(max(0, self.format.findData(saved.get("format", "same"))))
        self.language.choose(self._settings.get("speech_language", "auto"))
        self.videos.setChecked(saved.get("videos", True))
        self.projects.setChecked(saved.get("projects", True))
        brand = brands.load()
        for box, there, why in ((self.brand, bool(brand), "Make your brand first: Extras > My brand"), (self.music, self._own("music_folder"), "Choose a music folder in Auto Edit first"), (self.sounds, self._own("sounds_folder"), "Choose a folder with sound effects in Auto Edit first")):
            box.setEnabled(bool(there))
            box.setToolTip("" if there else why)
        self.brand.setChecked(bool(brand) and saved.get("brand", False))
        self.music.setChecked(bool(self._own("music_folder")) and saved.get("music", False))
        self.sounds.setChecked(bool(self._own("sounds_folder")) and saved.get("sounds", False))
        self.folder = Path(saved["folder"]) if saved.get("folder") and Path(saved["folder"]).is_dir() else Path(self._settings.get("export_folder") or QStandardPaths.writableLocation(VIDEOS)) / self._folder_name
        self._show()

    def _own(self, name: str) -> Path | None:
        folder = self._settings.get(name, "")
        return Path(folder) if folder and Path(folder).is_dir() else None

    @property
    def style_(self) -> Style:
        return self.styles[max(0, self.template.currentIndex())]

    def _show(self) -> None:
        self.about.setText(told(self.style_))
        self._folder.setText(str(self.folder))
        self.changed.emit()

    def _choose(self) -> None:
        folder = QFileDialog.getExistingDirectory(self, "Where the videos go", str(self.folder if self.folder.is_dir() else self.folder.parent))
        if folder:
            self.folder = Path(folder)
            self._show()

    @property
    def makes_something(self) -> bool:
        return self.videos.isChecked() or self.projects.isChecked()

    def recipe(self, model: str, card: bool) -> Recipe:
        """What the user chose. It is remembered for the next time."""
        self._settings.set(self._name, {
            "template": self.template.currentData(), "format": self.format.currentData(), "videos": self.videos.isChecked(), "projects": self.projects.isChecked(),
            "brand": self.brand.isChecked(), "music": self.music.isChecked(), "sounds": self.sounds.isChecked(), "folder": str(self.folder),
        })  # fmt: skip
        self._settings.set("speech_language", self.language.currentData())
        style = self.style_.model_copy(update={"music": self.music.isChecked(), "sounds": self.sounds.isChecked(), "brand": self.brand.isChecked()} | ({"shape": "reel", "length": None} if self._reel else {}))
        return Recipe(
            style, self.folder, preset_of("reels" if self._reel else self.format.currentData()), self.videos.isChecked(), self.projects.isChecked(), language=self.language.currentData(), model=model, card=card,
            export_card=self._settings.get("export_card", True), music=self._own("music_folder"), sounds=self._own("sounds_folder"), pictures=self._own("pictures_folder"),
            brand=brands.load() if self.brand.isChecked() else None, dictionary=dict(self._settings.get("dictionary", {})), last_song=self._settings.get("last_song", ""),
        )  # fmt: skip
