"""The Analysis tab: starts the analysis, shows its progress, and lists the words,
scenes and silences it found. Clicking one jumps there in the preview."""

from bisect import bisect_right

from PySide6.QtCore import QAbstractListModel, QLocale, QModelIndex, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFontMetrics, QPainter
from PySide6.QtWidgets import QButtonGroup, QComboBox, QHBoxLayout, QListView, QProgressBar, QStackedWidget, QStyle, QStyledItemDelegate, QVBoxLayout, QWidget

from ..analysis.analyzer import Work
from ..analysis.models import SpeechModel
from ..analysis.result import Analysis
from ..project.model import MediaItem
from . import theme
from .widgets import Button, Empty, Notice, clock, file_size, label

ROLE = Qt.ItemDataRole.UserRole
LANGUAGES = (("auto", "Detect the language"), ("en", "English"), ("tl", "Tagalog or Taglish"))
STEPS = {
    "sound": "Listening for silences",
    "scenes": "Finding the scenes",
    "faces": "Looking for faces",
    "seen": "Looking at its zooms, texts and colors",
    "model": "Downloading the speech model",
    "speech": "Writing down the words",
    "beats": "Finding the beat of the music",
    "energy": "Finding the strong parts of the song",
    "singing": "Listening to the words of the song",
    "placing": "Finding when each word is sung",
}


def language_name(code: str) -> str:
    if code == "tl":
        return "Tagalog"  # Windows calls it Filipino
    known = QLocale(code).language()
    return code.upper() if known == QLocale.Language.C else QLocale.languageToString(known)


def short_clock(seconds: float) -> str:
    return clock(seconds)[:-1]


def ready(item: MediaItem, found: Analysis | None, language: str) -> bool:
    """Whether everything Auto Edit needs from this file is known."""
    if found is None or (item.kind == "video" and (found.cuts is None or found.faces is None)):
        return False
    return not item.has_audio or (found.sound is not None and found.transcript is not None and language in (found.transcript.asked, "auto"))


class Rows(QAbstractListModel):
    """Each row is (seconds, text)."""

    def __init__(self):
        super().__init__()
        self.rows: list[tuple[float, str]] = []
        self.playing = -1

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        if role == Qt.ItemDataRole.DisplayRole:
            return self.rows[index.row()][1]
        if role == Qt.ItemDataRole.AccessibleDescriptionRole:
            return short_clock(self.rows[index.row()][0])
        return self.rows[index.row()][0] if role == ROLE else None

    def reset(self, rows: list[tuple[float, str]]) -> None:
        self.beginResetModel()
        self.rows, self.playing = rows, -1
        self.endResetModel()

    def change(self, rows: list[tuple[float, str]]) -> None:
        """Other text in the same places keeps the list where it is."""
        if len(rows) != len(self.rows):
            playing, self.playing = self.playing, -1
            self.reset(rows)
            self.playing = playing if playing < len(rows) else -1
        elif rows != self.rows:
            self.rows = rows
            self.dataChanged.emit(self.index(0), self.index(len(rows) - 1))

    def set_playing(self, row: int) -> None:
        old, self.playing = self.playing, row
        for changed in {old, row} - {-1}:
            if changed < len(self.rows):
                self.dataChanged.emit(self.index(changed), self.index(changed))


class RowPainter(QStyledItemDelegate):
    """The time on the left, and text that takes as many lines as it needs."""

    PAD = 7
    FLAGS = Qt.TextFlag.TextWordWrap

    def __init__(self, view: QListView):
        super().__init__(view)
        self._view = view

    def _time_width(self, index) -> int:
        last = index.model().rows[-1][0]
        return QFontMetrics(self._view.font()).horizontalAdvance(short_clock(last).replace("1", "0")) + 8

    def sizeHint(self, option, index):
        width = self._view.viewport().width()
        room = max(40, width - self._time_width(index) - 2 * self.PAD)  # the same as in paint
        text = QFontMetrics(option.font).boundingRect(QRect(0, 0, room, 10000), self.FLAGS, index.data())
        return QSize(width, text.height() + 2 * self.PAD)

    def paint(self, painter, option, index):
        playing = index.model().playing == index.row()
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if selected or playing or option.state & QStyle.StateFlag.State_MouseOver:
            painter.setPen(QColor(theme.BORDER_STRONG) if selected else Qt.PenStyle.NoPen)  # the chosen row, and the one that plays, look different
            painter.setBrush(QColor(theme.ACCENT_SOFT if playing else theme.RAISED))
            painter.drawRoundedRect(QRectF(option.rect).adjusted(0.5, 1.5, -0.5, -1.5), 5, 5)
        inside = option.rect.adjusted(self.PAD, self.PAD, -self.PAD, -self.PAD)
        small = option.font
        size = small.pixelSize()
        small.setPixelSize(theme.SMALL)
        painter.setFont(small)
        painter.setPen(QColor(theme.ACCENT if playing else theme.MUTED))
        painter.drawText(inside.adjusted(0, 2, 0, 0), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignTop, short_clock(index.data(ROLE)))
        small.setPixelSize(size if size > 0 else theme.BODY)
        painter.setFont(small)
        painter.setPen(QColor(theme.TEXT))
        painter.drawText(inside.adjusted(self._time_width(index), 0, 0, 0), self.FLAGS, index.data())
        painter.restore()


class TimeList(QListView):
    jump = Signal(float)  # seconds

    def __init__(self):
        super().__init__()
        self.rows = Rows()
        self.setModel(self.rows)
        self.setItemDelegate(RowPainter(self))
        self.setMouseTracking(True)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)  # so the width, and the line breaks, stay the same
        self.clicked.connect(lambda index: self.jump.emit(index.data(ROLE)))

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.currentIndex().isValid():
            self.jump.emit(self.currentIndex().data(ROLE))
        else:
            super().keyPressEvent(event)

    def follow(self, seconds: float) -> None:
        """Mark the row that is playing."""
        # The preview stops at whole frames, so after a jump it can be a little before the row.
        row = bisect_right(self.rows.rows, seconds + 0.05, key=lambda r: r[0]) - 1
        if row != self.rows.playing:
            self.rows.set_playing(row)
            if row >= 0 and not self.underMouse():  # don't scroll away from what the user is reading
                self.scrollTo(self.rows.index(row))


class LanguageBox(QComboBox):
    def __init__(self):
        super().__init__()
        self.setAccessibleName("Spoken language")
        for code, name in LANGUAGES:
            self.addItem(name, code)

    def choose(self, code: str) -> None:
        self.setCurrentIndex(max(0, self.findData(code)))


class AnalysisPanel(QStackedWidget):
    analyze_clicked = Signal(str)  # the language to listen for
    cancel_clicked = Signal()
    jump = Signal(float)  # seconds

    EMPTY, START, BUSY, RESULTS, LOADING, STILL = range(6)

    def __init__(self):
        super().__init__()
        self._item: MediaItem | None = None
        self._found: Analysis | None = None
        self._model: SpeechModel | None = None
        self._lists: list[list[tuple[float, str]]] = [[], [], []]
        self.notice = Notice()  # moves between the pages below
        self.addWidget(Empty("words", "Nothing selected", "Select a file to find its words, scenes and silences."))
        self.addWidget(self._make_start())
        self.addWidget(self._make_busy())
        self.addWidget(self._make_results())
        self.addWidget(QWidget())
        self.addWidget(Empty("picture", "This is a picture", "It has nothing to analyze. Right-click it in the resources to show it over your video."))

    # Building the pages

    def _make_start(self) -> QWidget:
        self.start_language = LanguageBox()
        self.start_button = Button("Analyze", "words", primary=True, tip="Find the words, scenes and silences (Ctrl+T)")
        self.start_button.clicked.connect(lambda: self.analyze_clicked.emit(self.start_language.currentData()))
        controls = QWidget()
        column = QVBoxLayout(controls)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        column.addWidget(self.start_language)
        column.addWidget(self.start_button)
        self._start_hint = label(name="hint", wrap=True)
        self._start_hint.setAlignment(Qt.AlignmentFlag.AlignCenter)
        column.addWidget(self._start_hint)
        self._start_page = QWidget()
        page = QVBoxLayout(self._start_page)
        page.setContentsMargins(0, 8, 0, 0)
        page.addWidget(Empty("words", "Not analyzed yet", "Finds the words, scenes and silences. It works on this PC, and your file is not changed.", controls), 1)
        return self._start_page

    def _make_busy(self) -> QWidget:
        self._step = label(name="emptyTitle", wrap=True)
        self._step_note = label(name="muted", wrap=True)
        self._bar = QProgressBar(textVisible=False, maximum=1000)
        cancel = Button("Cancel")
        cancel.clicked.connect(self.cancel_clicked)
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(12, 8, 12, 8)
        column.setSpacing(10)
        column.addStretch()
        column.addWidget(self._step)
        column.addWidget(self._bar)
        column.addWidget(self._step_note)
        column.addWidget(cancel, 0, Qt.AlignmentFlag.AlignLeft)
        column.addStretch()
        return page

    def _make_results(self) -> QWidget:
        self._summary = label(name="muted", wrap=True)
        self.segments = QButtonGroup(self)
        row = QHBoxLayout()
        row.setSpacing(6)
        for number, name in enumerate(("Words", "Scenes", "Silences")):
            button = Button(name)
            button.setCheckable(True)
            button.setProperty("segment", True)
            self.segments.addButton(button, number)
            row.addWidget(button, 1)
        self.segments.idToggled.connect(lambda number, on: self._show_list() if on else None)
        self.list = TimeList()
        self.list.jump.connect(self.jump)
        self._nothing = label(name="emptyText", wrap=True)
        self._nothing.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._views = QStackedWidget()
        self._views.addWidget(self.list)
        self._views.addWidget(self._nothing)

        self.again_language = LanguageBox()
        self.again_language.currentIndexChanged.connect(self._show_again)
        self.again_button = Button("Listen again")
        self.again_button.clicked.connect(lambda: self.analyze_clicked.emit(self.again_language.currentData()))
        self._again = QWidget()
        again = QHBoxLayout(self._again)
        again.setContentsMargins(0, 0, 0, 0)
        again.addWidget(self.again_language, 1)
        again.addWidget(self.again_button)

        page = QWidget()
        self._results_layout = QVBoxLayout(page)
        self._results_layout.setContentsMargins(0, 10, 0, 0)
        self._results_layout.setSpacing(8)
        self._results_layout.addWidget(self._summary)
        self._results_layout.addLayout(row)
        self._results_layout.addWidget(self._views, 1)
        self._results_layout.addWidget(self._again)
        return page

    # Showing a file

    def show_file(self, item: MediaItem | None, missing: bool, found: Analysis | None, work: Work | None, model: SpeechModel, language: str) -> None:
        """`found` is None while the saved results are being read."""
        other = not item or not self._item or self._item.id != item.id
        if other or work:
            self.notice.hide()
        if other:
            self._found = None
            self.start_language.choose(language)
            self.again_language.choose(found.transcript.asked if found and found.transcript else language)
        self._item, self._model = item, model
        if item is None:
            self._found = None
            self.setCurrentIndex(self.EMPTY)
        elif not item.plays:
            self._found = None
            self.setCurrentIndex(self.STILL)
        elif work:
            self._show_work(work)
        elif found is None:
            if other:
                self.setCurrentIndex(self.LOADING)  # for a moment
        elif found.sound or found.cuts is not None or found.transcript:
            self._show_results(found, missing)
        else:
            self._found = None
            self.start_language.setVisible(item.has_audio)
            self.start_button.setEnabled(not missing)
            first_time = item.has_audio and not model.ready
            self._start_hint.setText(
                "The file was not found." if missing else f"The first time, this downloads the speech model ({file_size(model.size)})." if first_time else ""
            )
            self._start_page.layout().addWidget(self.notice)
            self.setCurrentIndex(self.START)

    def _show_work(self, work: Work) -> None:
        if not work.run:
            text, note = "Waiting", "Another file is being analyzed first."
        elif not work.step:
            text, note = "Starting", ""
        else:
            text = STEPS[work.step]
            note = f"{work.done:.0%}"
            if work.step == "model":
                size = self._model.size
                note = f"{file_size(int(work.done * size))} of {file_size(size)}. This is only needed once."
            elif len(work.steps) > 1:
                note = f"Step {work.steps.index(work.step) + 1} of {len(work.steps)} · {note}"
        self._step.setText(text)
        self._step_note.setText(note)
        self._bar.setValue(round(work.done * 1000) if work.step else 0)
        self.setCurrentIndex(self.BUSY)

    def _show_results(self, found: Analysis, missing: bool) -> None:
        item, text = self._item, found.transcript
        self._results_layout.addWidget(self.notice)
        if found != self._found:
            self._found = found
            silences = found.sound.silences if found.sound else ()
            starts = [0.0, *(found.cuts or ())]
            self._lists = [
                [(line.start, line.text) for line in text.lines] if text else [],
                [(a, f"Scene {n}, {b - a:.1f} s") for n, (a, b) in enumerate(zip(starts, [*starts[1:], item.duration]), 1)] if found.cuts is not None else [],
                [(s.start, f"{s.length:.1f} s of silence") for s in silences],
            ]
            for number, name in enumerate(("Words", "Scenes", "Silences")):
                count = len(self._lists[number])
                self.segments.button(number).setText(f"{name} {count}" if number and count else name)
            parts = []
            if text and text.lines:
                parts += [language_name(text.language), f"{len(text.words)} words"]
            if silences:
                parts.append(f"{sum(s.length for s in silences):.1f} s of silence")
            loudness = found.sound.loudness if found.sound else None
            self._summary.setToolTip("" if loudness is None else f"Loudness: {loudness:.0f} LUFS. Most websites play videos at about -14.")
            self._summary.setText(" · ".join(parts))
            self._summary.setVisible(bool(parts))
            if text:
                self.again_language.choose(text.asked)
            if self.segments.checkedId() < 0 or not self._lists[self.segments.checkedId()]:
                self.segments.button(next((n for n in range(3) if self._lists[n]), 0)).setChecked(True)
            self._show_list()
        self._again.setVisible(item.has_audio)
        self._again.setEnabled(not missing)
        self._show_again()
        self.setCurrentIndex(self.RESULTS)

    def _show_list(self) -> None:
        number = self.segments.checkedId()
        self.list.rows.reset(self._lists[number])
        if not self._lists[number] and self._item and self._found:
            if number == 0:
                text = "This file has no sound." if not self._item.has_audio else "No speech was found." if self._found.transcript else "The words were not written down yet."
            elif number == 1:
                text = "This is a sound file, so it has no scenes." if self._item.kind == "audio" else "The scenes were not looked for yet."
            else:
                text = "This file has no sound." if not self._item.has_audio else "There is no silence longer than 0.4 seconds."
            self._nothing.setText(text)
        self._views.setCurrentIndex(0 if self._lists[number] else 1)

    def _show_again(self, *_) -> None:
        if not self._found or not self._model:
            return
        text = self._found.transcript
        unfinished = text is None or (self._item.kind == "video" and (self._found.cuts is None or self._found.faces is None))
        self.again_button.setText("Finish" if unfinished else "Listen again")
        changed = text is not None and (text.asked, text.model) != (self.again_language.currentData(), self._model.id)
        self.again_button.setEnabled(unfinished or changed)
        self.again_button.setToolTip(
            "Do the parts that are missing" if unfinished
            else f"Write the words down again with {self._model.name}" if changed
            else "To try again, choose another language here, or another speech model in Tools > PC check"
        )  # fmt: skip

    def follow(self, ms: int) -> None:
        if self.currentIndex() == self.RESULTS and self.isVisible():
            self.list.follow(ms / 1000)
