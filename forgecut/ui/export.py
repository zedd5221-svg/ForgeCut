"""The export window: name, size and subtitles, then the progress, then where the video is."""

import re
import shutil
from collections import Counter
from pathlib import Path

from PySide6.QtCore import QStandardPaths, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLineEdit, QProgressBar, QStackedWidget, QVBoxLayout, QWidget

from .. import APP_NAME
from ..captions.ass import write_ass
from ..captions.layout import lay_out_shown
from ..captions.look import written
from ..captions.shown import on_picture, shown_captions, srt
from ..core.settings import Settings
from ..plan.schema import EditPlan, Format
from ..plan.timing import Arrangement, format_of
from ..project.model import MediaItem
from ..render.exporter import Exporter, megabits, new_folder
from ..render.worker import ExportJob
from .widgets import Button, Notice, OneLine, clock, file_size, label, show_in_folder

SUBTITLES = (("burned", "On the video"), ("both", "On the video, and as an .srt file"), ("srt", "Only as an .srt file"), ("none", "No subtitles"))
SIZES = (2160, 1080, 720)  # the short side
MB = 1024**2


def scaled(shape: Format, short: int) -> Format:
    factor = short / min(shape.width, shape.height)
    return Format(width=round(shape.width * factor / 2) * 2, height=round(shape.height * factor / 2) * 2, fps=shape.fps)


def free_name(folder: Path, name: str) -> str:
    """Never proposes the name of a video that is there already."""
    names, number = name, 2
    while (folder / f"{names}.mp4").exists():
        names, number = f"{name} {number}", number + 1
    return names


def safe_name(text: str) -> str:
    return re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", text).strip(" .")[:150]


def make_job(plan: EditPlan, media: dict[str, MediaItem], shape: Format, out: Path, subtitles: str, card: bool) -> ExportJob:
    """Written with the text layout of the preview, so the subtitles come out the same."""
    lines, burned = shown_captions(Arrangement(plan)), on_picture(Arrangement(plan))
    ass = write_ass(burned, shape.width, shape.height, shape.fps) if burned and subtitles in ("burned", "both") else None
    text = None
    if lines and subtitles in ("srt", "both"):
        rows = [[" ".join(written(line.words[n].text, line.settings) for n in row.words) for row in lay_out_shown(line, shape.width, shape.height).lines] for line in lines]
        text = srt(plan, rows)
    used = plan.media_ids()
    return ExportJob(folder=new_folder(), out=out, plan=plan, media=[m for m in media.values() if m.id in used], shape=shape, ass=ass, srt=text, card=card)


class ExportWindow(QDialog):
    look_clicked = Signal()  # at the problems that were found

    OPTIONS, WORKING, DONE = range(3)

    def __init__(self, settings: Settings, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Export")
        self.setFixedWidth(480)
        self._settings = settings
        self._plan: EditPlan | None = None
        self._media: dict[str, MediaItem] = {}
        self._shape: Format | None = None
        self.exporter = Exporter(self)
        self.exporter.progress.connect(self._show_progress)
        self.exporter.encoder.connect(lambda name: self._with.setText(f"Using: {name}"))
        self.exporter.finished.connect(self._finished)
        self.exporter.failed.connect(self._failed)
        self.pages = QStackedWidget()
        for page in (self._make_options(), self._make_working(), self._make_done()):
            self.pages.addWidget(page)
        column = QVBoxLayout(self)
        column.setContentsMargins(20, 16, 20, 20)
        column.addWidget(self.pages)

    # Building the pages

    def _make_options(self) -> QWidget:
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(14)
        self.notice = Notice()
        column.addWidget(self.notice)
        form = QFormLayout()
        form.setVerticalSpacing(12)
        form.setHorizontalSpacing(16)
        self.name = QLineEdit()
        self.name.textChanged.connect(self._show_facts)
        self._folder_text = OneLine()
        change = Button("Change…")
        change.clicked.connect(self._choose_folder)
        place = QHBoxLayout()
        place.addWidget(self._folder_text, 1)
        place.addWidget(change)
        self.size = QComboBox()
        self.size.setAccessibleName("Size of the video")
        self.size.currentIndexChanged.connect(self._show_facts)
        self.subtitles = QComboBox()
        self.subtitles.setAccessibleName("Subtitles")
        for code, name in SUBTITLES:
            self.subtitles.addItem(name, code)
        self.card = QCheckBox("Use the graphics card when it can (faster)")
        for name, part in (("Name", self.name), ("Folder", place), ("Size", self.size), ("Subtitles", self.subtitles), ("", self.card)):
            form.addRow(label(name, "muted") if name else label(), part)
        column.addLayout(form)
        self._facts = label(name="hint", wrap=True)
        column.addWidget(self._facts)
        self.found = QFrame()
        self.found.setObjectName("card")
        inside = QHBoxLayout(self.found)
        inside.setContentsMargins(12, 8, 8, 8)
        self._found_text = label(wrap=True)
        self.look = Button("Look at them")
        self.look.clicked.connect(lambda: (self.accept(), self.look_clicked.emit()))
        inside.addWidget(self._found_text, 1)
        inside.addWidget(self.look)
        column.addWidget(self.found)
        self.start = Button("Export", "export", primary=True)
        self.start.setMinimumHeight(42)
        self.start.clicked.connect(self.begin)
        column.addWidget(self.start)
        return page

    def _make_working(self) -> QWidget:
        page = QWidget()
        column = QVBoxLayout(page)
        column.setSpacing(10)
        self._step = label(name="emptyTitle", wrap=True)
        self._bar = QProgressBar(textVisible=False, maximum=1000)
        self._left = label(name="muted")
        self._with = label(name="hint")
        cancel = Button("Cancel")
        cancel.clicked.connect(self.cancel)
        column.addStretch()
        for part in (self._step, self._bar, self._left, self._with):
            column.addWidget(part)
        column.addWidget(cancel, 0, Qt.AlignmentFlag.AlignLeft)
        column.addStretch()
        return page

    def _make_done(self) -> QWidget:
        page = QWidget()
        column = QVBoxLayout(page)
        column.setSpacing(10)
        self._done_name = OneLine("emptyTitle")
        self._done_facts = label(name="emptyText", wrap=True)
        folder = Button("Open folder", "open", primary=True)
        folder.clicked.connect(lambda: show_in_folder(self._out))
        play = Button("Play", "play")
        play.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self._out))))
        close = Button("Close")
        close.clicked.connect(self.accept)
        column.addStretch()
        column.addWidget(label("Your video is ready", "muted"))
        column.addWidget(self._done_name)
        column.addWidget(self._done_facts)
        column.addSpacing(8)
        for button in (folder, play, close):
            column.addWidget(button)
        column.addStretch()
        return page

    # Choices

    def _default_folder(self) -> Path:
        videos = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.MoviesLocation)
        return Path(self._settings.get("export_folder") or Path(videos) / APP_NAME / "Exports")

    def show_for(self, plan: EditPlan, media: dict[str, MediaItem], name: str) -> None:
        if self.exporter.busy:
            self.show()
            self.raise_()
            return
        self._plan, self._media = plan, media
        self._shape = format_of(plan, media.get)
        self._length = Arrangement(plan).length
        self._folder = self._default_folder()
        self.size.blockSignals(True)
        self.size.clear()
        short = min(self._shape.width, self._shape.height)
        self.size.addItem(f"Same as the video ({self._shape.width} × {self._shape.height})", self._shape)
        for side in SIZES:
            if side < short:
                small = scaled(self._shape, side)
                self.size.addItem(f"{'4K' if side == 2160 else f'{side}p'} ({small.width} × {small.height})", small)
        self.size.blockSignals(False)
        has_captions = bool(shown_captions(Arrangement(plan)))
        self.subtitles.setEnabled(has_captions)
        self.subtitles.setCurrentIndex(max(0, self.subtitles.findData(self._settings.get("export_subtitles", "burned"))) if has_captions else len(SUBTITLES) - 1)
        self.card.setChecked(self._settings.get("export_card", True))
        self.name.setText(free_name(self._folder, safe_name(name) or "My video"))
        self.notice.hide()
        self._show_facts()
        self.pages.setCurrentIndex(self.OPTIONS)
        self.show()
        self.adjustSize()
        self.name.setFocus()
        self.name.selectAll()

    _problems: list | None = None  # None while the check is busy
    _seen = _waiting = False

    def checking(self) -> None:
        """The check for problems has begun."""
        self._problems, self._seen, self._waiting = None, False, False
        self._found_text.setText("Checking your edit for problems…")
        self.look.hide()
        self.start.setText("Export")

    def show_problems(self, problems: list, stand_ins: int = 0) -> None:
        """`stand_ins` is how many overlays are only drawings. Those can stay."""
        self._problems = problems
        left = f" {'1 overlay is' if stand_ins == 1 else f'{stand_ins} overlays are'} still a drawing: replace {'it' if stand_ins == 1 else 'them'} on the timeline, or keep {'it' if stand_ins == 1 else 'them'}." if stand_ins else ""
        self.look.setVisible(bool(problems))
        if problems:
            counts = Counter(p.title for p in problems).most_common(3)
            names = ", ".join(f"{name.lower()}" + (f" ({count})" if count > 1 else "") for name, count in counts)
            self._found_text.setText(f"{'1 problem' if len(problems) == 1 else f'{len(problems)} problems'} found: {names}.{left}")
            self.start.setText("Export anyway")
        else:
            self._found_text.setText(f"No problems found in your edit.{left}")
        waiting, self._waiting = self._waiting, False
        if waiting and self.isVisible() and self.pages.currentIndex() == self.OPTIONS:
            self.start.setEnabled(True)
            if not problems:
                self.begin()

    def _choose_folder(self) -> None:
        start = self._folder if self._folder.is_dir() else self._folder.parent
        if folder := QFileDialog.getExistingDirectory(self, "Folder for the video", str(start)):
            self._folder = Path(folder)
            self._settings.set("export_folder", str(self._folder))
            self.name.setText(free_name(self._folder, self.name.text()))
            self._show_facts()

    def _bytes(self) -> int:
        shape = self.size.currentData() or self._shape
        return round(megabits(shape.width, shape.height, shape.fps) * 1e6 / 8 * self._length)

    def _show_facts(self, *_) -> None:
        if self._plan is None:
            return
        self._folder_text.setText(str(self._folder))
        self._facts.setText(f"{clock(self._length)} long, about {file_size(self._bytes())}. MP4 (H.264 and AAC), which plays everywhere.")
        self.start.setEnabled(bool(safe_name(self.name.text())))

    def begin(self) -> None:
        if self._problems is None:  # it goes on by itself when nothing is found
            self._waiting = True
            self.start.setEnabled(False)
            return
        name = safe_name(self.name.text())
        try:
            self._folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            self.notice.show_text("This folder can't be made. Choose another one.")
            return
        free, needed = shutil.disk_usage(self._folder).free, self._bytes() * 2 + 100 * MB
        if free < needed:
            self.notice.show_text(f"There is too little space on {self._folder.drive}: {file_size(free)} free, about {file_size(needed)} needed. Choose another folder, or free some space.")
            return
        out = self._folder / f"{name}.mp4"
        if out.exists():
            if out in {m.path for m in self._media.values()}:
                self.notice.show_text("One of your original videos has this name. Choose another one.")
                return
            other = free_name(self._folder, name)
            self.name.setText(other)
            self.notice.show_text(f"There is already a video called {name}. Press Export again to save this one as {other}.")
            return
        self._settings.set("export_subtitles", self.subtitles.currentData()) if self.subtitles.isEnabled() else None
        self._settings.set("export_card", self.card.isChecked())
        self._out = out
        self._with.setText("")
        self._show_progress("sound", 0, -1)
        self.pages.setCurrentIndex(self.WORKING)
        self.exporter.start(make_job(self._plan, self._media, self.size.currentData(), out, self.subtitles.currentData(), self.card.isChecked()))

    # Working

    def _show_progress(self, stage: str, done: float, left: float) -> None:
        self._step.setText("Preparing the sound" if stage == "sound" else "Making your video")
        self._bar.setValue(round((done * 0.05 if stage == "sound" else 0.05 + done * 0.95) * 1000))
        time_left = "" if left < 0 else "Almost done" if left < 3 else f"About {_words_for(left)} left"
        self._left.setText(time_left or "Working out how long it takes…")
        self.setWindowTitle(f"{done:.0%} - Export" if stage == "video" else "Export")

    def _finished(self, out: Path) -> None:
        self.setWindowTitle("Export")
        self._done_name.setText(out.name)
        extra = f", and {out.with_suffix('.srt').name}" if out.with_suffix(".srt").is_file() and self.subtitles.currentData() in ("srt", "both") else ""
        self._done_facts.setText(f"{file_size(out.stat().st_size)} in {out.parent}{extra}")
        self.pages.setCurrentIndex(self.DONE)
        self.show()

    def _failed(self, message: str) -> None:
        self.setWindowTitle("Export")
        self.pages.setCurrentIndex(self.OPTIONS)
        self.notice.show_text(message)
        self.show()

    def cancel(self) -> None:
        self.exporter.cancel()
        self.setWindowTitle("Export")
        self.pages.setCurrentIndex(self.OPTIONS)

    def reject(self) -> None:
        """Closing the window doesn't stop the export; it comes back when it is done."""
        super().reject()


def _words_for(seconds: float) -> str:
    if seconds < 60:
        return f"{round(seconds)} seconds"
    minutes = round(seconds / 60)
    return "1 minute" if minutes == 1 else f"{minutes} minutes" if minutes < 90 else f"{minutes / 60:.1f} hours"
