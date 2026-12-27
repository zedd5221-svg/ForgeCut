"""The style of a reel that the user likes: what can be measured in it, and a template made of that."""

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFileDialog, QFormLayout, QLineEdit, QProgressBar, QWidget

from ..analysis.analyzer import Analyzer
from ..extras.reference import style_of, told
from ..media.probe import VIDEO_TYPES, MediaError, probe
from ..project.model import MediaItem
from .analysis import STEPS
from .extra import Extra, column_of, line_of
from .widgets import Button, Notice, OneLine, label


class ReferenceWindow(Extra):
    saved = Signal(object, str, bool)  # Style, its name, whether it is wanted for the edit at once

    def __init__(self, analyzer: Analyzer, parent: QWidget | None = None):
        super().__init__("The style of a reel you like", parent)
        self.setAcceptDrops(True)
        self._analyzer, self.item, self.style_ = analyzer, None, None
        self._asked = False
        analyzer.changed.connect(self._changed)
        analyzer.failed.connect(self._failed)
        self.notice = Notice()
        self._file = OneLine("cardTitle")
        self.choose = Button("Choose a video…", "folder")
        self.choose.clicked.connect(self._choose)
        self._step = label(name="muted", wrap=True)
        self._bar = QProgressBar(textVisible=False, maximum=1000)
        self._rows = QWidget()
        self._form = QFormLayout(self._rows)
        self._form.setContentsMargins(0, 4, 0, 4)
        self._form.setHorizontalSpacing(18)
        self._form.setVerticalSpacing(8)
        self._form.setLabelAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
        self.name = QLineEdit()
        self.name.setMaxLength(40)
        self.name.setAccessibleName("Name of the template")
        self.name.textChanged.connect(lambda _: self._show_buttons())
        self.keep = Button("Save as a template", "keep")
        self.keep.clicked.connect(lambda: self._save(False))
        self.use = Button("Save, and use it now", "check", primary=True)
        self.use.clicked.connect(lambda: self._save(True))
        close = Button("Close")
        close.clicked.connect(self.reject)
        column_of(
            self, label("ForgeCut measures how a finished video is made: its cuts, zooms, subtitles and colors. Only these numbers are used, never its pictures, words or music. It stays on this PC.", "muted", wrap=True),
            self.notice, line_of((self._file, 1), self.choose), self._step, self._bar, self._rows, None, line_of("Name", (self.name, 1)), line_of(None, close, self.keep, self.use),
        )  # fmt: skip
        self.tidy()

    def open_for(self, has_edit: bool) -> None:
        self._has_edit = has_edit
        self.notice.hide()
        self._show(None)
        self.fit(620, 520)
        self.show()
        self.raise_()

    _has_edit = False

    def _show(self, item: MediaItem | None) -> None:
        self.item, self.style_, self._asked = item, None, False
        self._file.setText(item.path.name if item else "No video chosen yet")
        self._step.setText("" if item else "Choose a reel or video of yours, or one that you downloaded. You can also drop it here.")
        self._bar.setVisible(item is not None)
        self._bar.setValue(0)
        self._fill([])
        self.name.setText(f"Like {item.path.stem}"[:40] if item else "")
        self._show_buttons()

    def _show_buttons(self) -> None:
        ready = self.style_ is not None and bool(self.name.text().strip())
        self.name.setEnabled(self.style_ is not None)
        self.keep.setEnabled(ready)
        self.use.setEnabled(ready and self._has_edit)

    def _fill(self, rows: list[tuple[str, str]]) -> None:
        while self._form.rowCount():
            self._form.removeRow(0)
        for name, text in rows:
            self._form.addRow(label(name, "muted"), label(text, wrap=True))

    def _choose(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "A reel or video you like", "", f"Videos ({' '.join(f'*{t}' for t in VIDEO_TYPES)})")
        if path:
            self.take(Path(path))

    def dragEnterEvent(self, event) -> None:
        if any(url.toLocalFile().lower().endswith(VIDEO_TYPES) for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        if path := next((url.toLocalFile() for url in event.mimeData().urls() if url.toLocalFile().lower().endswith(VIDEO_TYPES)), ""):
            event.acceptProposedAction()
            self.take(Path(path))

    def take(self, path: Path) -> None:
        self.notice.hide()
        self._stop()

        def then(item: MediaItem | None, problem: str) -> None:
            if problem or item.kind != "video":
                self.notice.show_text(problem or "This is not a video.")
                return
            self._show(item)
            self._analyzer.look(item)
            self._go_on()

        self.run(lambda *_: probe(path), then, (MediaError,))

    def _changed(self, media_id: str) -> None:
        if self.item and media_id == self.item.id and self.isVisible() and self.style_ is None:
            self._go_on()

    def _failed(self, media_id: str, message: str) -> None:
        if self.item and media_id == self.item.id and self.isVisible():
            self.notice.show_text(message)
            self._show(None)

    def _go_on(self) -> None:
        found, work = self._analyzer.result(self.item.id), self._analyzer.work(self.item.id)
        if work:
            if work.step:
                place = work.steps.index(work.step) if work.step in work.steps else 0
                self._step.setText(STEPS[work.step])
                self._bar.setValue(round((place + work.done) / max(1, len(work.steps)) * 1000))
            return
        if found is None:
            return
        if found.seen is None or found.cuts is None:
            if not self._asked:
                self._asked = True
                self._step.setText("Starting")
                self._analyzer.look_at_style(self.item)
            return
        self.style_ = style_of(self.item, found, self.name.text())
        self._step.setText("This is how it is made:")
        self._bar.hide()
        self._fill(told(self.item, found))
        self._show_buttons()

    def _save(self, use: bool) -> None:
        self.hide()
        self.saved.emit(self.style_, self.name.text(), use)

    def _stop(self) -> None:
        if self.item and self._analyzer.work(self.item.id):
            self._analyzer.cancel(self.item.id)

    def reject(self) -> None:
        self._stop()
        super().reject()

