"""The export window: name, size and subtitles, then the progress, then where the video is."""

import logging
import re
import shutil
import threading
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from PySide6.QtCore import QStandardPaths, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QCheckBox, QComboBox, QDialog, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLineEdit, QProgressBar, QStackedWidget, QVBoxLayout, QWidget

from .. import APP_NAME
from ..captions.shown import shown_captions
from ..core.settings import Settings
from ..plan.schema import EditPlan, Format
from ..plan.timing import Arrangement, format_of
from ..project.model import MediaItem
from ..render.exporter import Exporter, megabits
from ..render.job import free_name, make_job, safe_name
from ..render.presets import PRESETS, QUALITIES, RATES, SIZES, file_factor, preset_of, scaled, shape_for
from .widgets import Button, Notice, OneLine, clock, file_size, label, show_in_folder

log = logging.getLogger(__name__)
SUBTITLES = (("burned", "On the video"), ("both", "On the video, and as an .srt file"), ("srt", "Only as an .srt file"), ("none", "No subtitles"))
NAMES = {2160: "4K", 1440: "1440p", 1080: "1080p", 720: "720p", 480: "480p"}
MB = 1024**2


def seconds_of(text: str) -> float | None:
    """What the user typed: 90, 1:30 or 0:01:30.5."""
    if not re.fullmatch(r"\s*(\d+:){0,2}\d+([.,]\d+)?\s*", text):
        return None
    total = 0.0
    for part in text.strip().replace(",", ".").split(":"):
        total = total * 60 + float(part)
    return total


def as_time(seconds: float) -> str:
    tenths = round(seconds * 10)
    return f"{tenths // 600}:{tenths // 10 % 60:02}.{tenths % 10}"


class ExportWindow(QDialog):
    look_clicked = Signal()  # at the problems that were found
    _made = Signal(int, object, str)  # number of the try, ExportJob, problem

    OPTIONS, WORKING, DONE = range(3)

    def __init__(self, settings: Settings, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Export")
        self.setFixedWidth(500)
        self._settings = settings
        self._plan: EditPlan | None = None
        self._media: dict[str, MediaItem] = {}
        self._shape: Format | None = None  # of the edit
        self._upright: Callable[[EditPlan], EditPlan] | None = None
        self._try = 0
        self._made.connect(self._job_ready)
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
        form = self._form = QFormLayout()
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
        self.preset = QComboBox()
        self.preset.setAccessibleName("What the video is for")
        for preset in PRESETS:
            self.preset.addItem(preset.name, preset.id)
        self.preset.currentIndexChanged.connect(self._preset_chosen)
        self._preset_about = label(name="hint", wrap=True)
        self.upright = QCheckBox("Make it vertical. The frame follows the face")
        self.upright.setToolTip("Only in this file. Your edit keeps its shape.")
        self.upright.toggled.connect(self._show_facts)
        self.size, self.rate, self.quality = QComboBox(), QComboBox(), QComboBox()
        for box, name in ((self.size, "Size of the video"), (self.rate, "Frame rate"), (self.quality, "Quality")):
            box.setAccessibleName(name)
            box.currentIndexChanged.connect(self._show_facts)
        for code, name, _, _ in QUALITIES:
            self.quality.addItem(name, code)
        self._custom = QWidget()
        own = QHBoxLayout(self._custom)
        own.setContentsMargins(0, 0, 0, 0)
        own.addWidget(self.size, 2)
        own.addWidget(self.rate, 1)
        own.addWidget(self.quality, 1)
        self.whole = QComboBox()
        self.whole.setAccessibleName("How much of the video")
        self.whole.currentIndexChanged.connect(self._part_chosen)
        self.begins, self.ends = QLineEdit(), QLineEdit()
        for field, name in ((self.begins, "From"), (self.ends, "To")):
            field.setAccessibleName(name)
            field.setToolTip("Minutes and seconds, such as 1:30")
            field.textChanged.connect(self._show_facts)
        self._part = QWidget()
        times = QHBoxLayout(self._part)
        times.setContentsMargins(0, 0, 0, 0)
        for part in (label("From", "muted"), self.begins, label("to", "muted"), self.ends):
            times.addWidget(part)
        self.subtitles = QComboBox()
        self.subtitles.setAccessibleName("Subtitles")
        for code, name in SUBTITLES:
            self.subtitles.addItem(name, code)
        self.card = QCheckBox("Use the graphics card when it can (faster)")
        for name, part in (("Name", self.name), ("Folder", place), ("For", self.preset), ("", self._preset_about), ("", self.upright), ("", self._custom), ("Part", self.whole), ("", self._part), ("Subtitles", self.subtitles), ("", self.card)):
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

    def show_for(self, plan: EditPlan, media: dict[str, MediaItem], name: str, part: tuple[float, float] | None = None, upright: Callable[[EditPlan], EditPlan] | None = None) -> None:
        """`part` are the seconds that the user has selected. `upright` makes a vertical video of an edit."""
        if self.exporter.busy:
            self.show()
            self.raise_()
            return
        self._plan, self._media = plan, media
        self._shape = format_of(plan, media.get)
        self._length = Arrangement(plan).length
        self._folder = self._default_folder()
        self._upright = upright
        for box in (self.size, self.rate, self.whole):
            box.blockSignals(True)
            box.clear()
        for side in sorted({*SIZES, min(self._shape.width, self._shape.height)}, reverse=True):
            now = scaled(self._shape, side)
            self.size.addItem(f"{NAMES.get(side, 'As it is')} ({now.width} × {now.height})", side)
        self.rate.addItem(f"{self._shape.fps:.4g} fps, as it is", None)
        for rate in RATES:
            if abs(rate - self._shape.fps) > 0.1:
                self.rate.addItem(f"{rate} fps", rate)
        self.whole.addItem("The whole video", False)
        self.whole.addItem("Only a part", True)
        saved = self._settings.get("export_custom", {})
        self.size.setCurrentIndex(max(0, self.size.findData(saved.get("size", min(self._shape.width, self._shape.height)))))
        self.rate.setCurrentIndex(max(0, self.rate.findData(saved.get("rate"))))
        self.quality.setCurrentIndex(max(0, self.quality.findData(saved.get("quality", "normal"))))
        for box in (self.size, self.rate, self.whole):
            box.blockSignals(False)
        begin, end = part or (0.0, self._length)
        self.begins.setText(as_time(begin))
        self.ends.setText(as_time(min(self._length, end)))
        self._form.setRowVisible(self._part, False)
        self.upright.setChecked(True)
        self.preset.setCurrentIndex(max(0, self.preset.findData(self._settings.get("export_preset", "same"))))
        self._preset_chosen()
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

    @property
    def makes_upright(self) -> bool:
        """The edit is wide, and this file becomes vertical."""
        return bool(preset_of(self.preset.currentData()).tall and self._upright and not self._is_upright() and self.upright.isChecked())

    def _is_upright(self) -> bool:
        return self._shape.height * 9 >= self._shape.width * 15

    @property
    def shape(self) -> Format:
        """Of the file."""
        preset = preset_of(self.preset.currentData())
        if preset.id == "custom":
            return scaled(self._shape, self.size.currentData(), self.rate.currentData())
        own = Format(width=1080, height=1920, fps=self._shape.fps) if self.makes_upright else self._shape
        return shape_for(preset, own)

    @property
    def file_quality(self) -> str:
        preset = preset_of(self.preset.currentData())
        return self.quality.currentData() if preset.id == "custom" else preset.quality

    @property
    def part(self) -> tuple[float, float] | None:
        """The seconds that are exported. None is the whole video, or times that make no sense."""
        if not self.whole.currentData():
            return None
        begin, end = seconds_of(self.begins.text()), seconds_of(self.ends.text())
        if begin is None or end is None or end - begin < 0.1 or begin >= self._length:
            return None
        return begin, min(self._length, end)

    def _preset_chosen(self, *_) -> None:
        if self._plan is None:
            return
        preset = preset_of(self.preset.currentData())
        self._form.setRowVisible(self._custom, preset.id == "custom")
        self._form.setRowVisible(self.upright, bool(preset.tall and self._upright and not self._is_upright()))
        self._show_facts()

    def _part_chosen(self, *_) -> None:
        self._form.setRowVisible(self._part, bool(self.whole.currentData()))
        if self.whole.currentData():
            self.begins.setFocus()
            self.begins.selectAll()
        self._show_facts()

    def _bytes(self) -> int:
        shape, part = self.shape, self.part
        return round(megabits(shape.width, shape.height, shape.fps) * file_factor(self.file_quality) * 1e6 / 8 * (part[1] - part[0] if part else self._length))

    def _show_facts(self, *_) -> None:
        if self._plan is None:
            return
        self._folder_text.setText(str(self._folder))
        preset, shape, part = preset_of(self.preset.currentData()), self.shape, self.part
        largest = max((min(i.width, i.height) for e in self._plan.video if (i := self._media.get(e.media_id))), default=0)
        more = f" Your video itself is {NAMES.get(largest, f'{largest}p')}, so it will not get sharper." if preset.id == "youtube_4k" and largest < 2000 else ""
        if preset.tall and not self.makes_upright and not self._is_upright():
            more = " Your edit is not vertical, so phones show it small."
        elif preset.id.startswith("youtube") and shape.height > shape.width:
            more = " Your edit is vertical, so YouTube shows it as a Short."
        self._preset_about.setText(preset.about + more)
        wrong = bool(self.whole.currentData()) and part is None
        long = part[1] - part[0] if part else self._length
        self._facts.setText("Write the times like 0:05 and 1:30, the first one before the second." if wrong else f"{shape.width} × {shape.height}, {shape.fps:.4g} fps. {clock(long)} long, about {file_size(self._bytes())}. MP4 (H.264 and AAC), which plays everywhere.")
        self.start.setEnabled(bool(safe_name(self.name.text())) and not wrong)
        self._fit()

    def _fit(self) -> None:
        """As high as the texts and rows need. Qt doesn't work that out for pages in a stack."""
        edge, page = self.layout().contentsMargins(), self.pages.widget(self.OPTIONS).layout()
        page.invalidate()
        page.activate()
        self.pages.setMinimumHeight(page.totalHeightForWidth(self.width() - edge.left() - edge.right()))
        self.adjustSize()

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
        self._settings.set("export_preset", self.preset.currentData())
        if self.preset.currentData() == "custom":
            self._settings.set("export_custom", {"size": self.size.currentData(), "rate": self.rate.currentData(), "quality": self.quality.currentData()})
        self._out = out
        self._with.setText("")
        self._show_progress("sound", 0, -1)
        self.pages.setCurrentIndex(self.WORKING)
        self._try += 1
        args = (self._media, self.shape, out, self.subtitles.currentData(), self.card.isChecked(), self.file_quality, self.part)
        if self.makes_upright:
            self._step.setText("Following the face")
            threading.Thread(target=self._make_upright, args=(self._try, self._plan, args), daemon=True, name="upright").start()
        else:
            self.exporter.start(make_job(self._plan, *args))

    def _make_upright(self, this: int, plan: EditPlan, args: tuple) -> None:
        try:
            self._made.emit(this, make_job(self._upright(plan), *args), "")
        except Exception:
            log.exception("Could not make it vertical")
            self._made.emit(this, None, "It could not be made vertical. The log has details (Help > Open log folder).")

    def _job_ready(self, this: int, job, problem: str) -> None:
        if this != self._try or self.pages.currentIndex() != self.WORKING:
            if job:
                shutil.rmtree(job.folder, ignore_errors=True)
        elif problem:
            self._failed(problem)
        else:
            self.exporter.start(job)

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
        self._try += 1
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
