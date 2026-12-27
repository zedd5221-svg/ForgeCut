"""The best moments of a long video, each with a title and the reason it was picked. The user chooses which ones become reels."""

from dataclasses import replace

from PySide6.QtCore import QSize, Qt, QUrl, Signal
from PySide6.QtGui import QDesktopServices, QImage
from PySide6.QtWidgets import QCheckBox, QFrame, QHBoxLayout, QLineEdit, QProgressBar, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget

from ..ai.provider import AIError, Message
from ..ai.writing import LONGEST, SHORTS, Picks, write
from ..analysis.analyzer import Analyzer
from ..analysis.result import Analysis
from ..auto.cutter import has_speech
from ..core.settings import Settings
from ..extras.making import DONE, FAILED, Maker, Task
from ..extras.shorts import LENGTHS, MOST, Moment, as_lines, find_moments, from_lines
from ..extras.thumbnail import one_picture
from ..plan.schema import Clip, EditPlan
from ..project.model import MediaItem
from .analysis import STEPS, ready
from .assistant import Assistant
from .extra import Extra, Shown, column_of, line_of, scrolled
from .making import RecipeBox, told_of
from .subtitles import Choice
from .widgets import Button, Empty, Notice, OneLine, clock, label


def short_clock(seconds: float) -> str:
    return clock(seconds)[:-3]


class MomentRow(QFrame):
    play = Signal()
    edit = Signal()
    changed = Signal()

    def __init__(self, moment: Moment, number: int):
        super().__init__()
        self.setObjectName("card")
        self._moment, self.task = moment, None
        self.chosen = QCheckBox()
        self.chosen.setChecked(number < 3)
        self.chosen.setAccessibleName(f"Make a reel of moment {number + 1}")
        self.chosen.toggled.connect(lambda _: self.changed.emit())
        self.picture = Shown("", QSize(112, 64), 4)
        self.picture.setFixedSize(112, 64)
        self.picture.setCursor(Qt.CursorShape.PointingHandCursor)
        self.picture.setToolTip("Play it in the preview")
        self.picture.clicked.connect(self.play)
        self.title = QLineEdit(moment.title)
        self.title.setMaxLength(100)
        self.title.setCursorPosition(0)
        self.title.setAccessibleName(f"Title of moment {number + 1}")
        reason = label(moment.reason, "hint", wrap=True)
        self.state = OneLine("muted", Qt.TextElideMode.ElideRight)
        self.state.setText(f"{short_clock(moment.start)} to {short_clock(moment.end)}, {round(moment.length)} seconds")
        play, edit = Button("Play", "play"), Button("Edit this one", "pencil", tip="Makes it the edit of this project, where you can change everything")
        play.clicked.connect(self.play)
        edit.clicked.connect(self.edit)
        middle = QVBoxLayout()
        middle.setSpacing(3)
        middle.addWidget(self.title)
        middle.addWidget(reason)
        middle.addWidget(self.state)
        middle.addStretch()
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        row = QHBoxLayout(self)
        row.setContentsMargins(12, 10, 12, 10)
        row.setSpacing(12)
        row.addWidget(self.chosen, 0, Qt.AlignmentFlag.AlignTop)
        row.addWidget(self.picture, 0, Qt.AlignmentFlag.AlignTop)
        row.addLayout(middle, 1)
        row.addLayout(column := QVBoxLayout())
        column.setSpacing(4)
        column.addWidget(play)
        column.addWidget(edit)
        column.addStretch()
        self.buttons = (play, edit)

    @property
    def moment(self) -> Moment:
        return replace(self._moment, title=self.title.text().strip() or self._moment.title)

    def show_task(self, task: Task) -> None:
        self.task = task
        self.state.setText(told_of(task))


class ShortsWindow(Extra):
    play_wanted = Signal(object, object)  # MediaItem, Moment
    edit_wanted = Signal(object, object)

    def __init__(self, settings: Settings, assistant: Assistant, analyzer: Analyzer, maker: Maker, model, card, parent: QWidget | None = None):
        super().__init__("Shorts from a long video", parent)
        self._settings, self._assistant, self._analyzer, self._maker, self._model, self._card = settings, assistant, analyzer, maker, model, card
        self.item: MediaItem | None = None
        self.rows: list[MomentRow] = []
        self._finding = self._asked = self._mine = False
        analyzer.changed.connect(self._analysis_changed)
        analyzer.failed.connect(self._analysis_failed)
        maker.changed.connect(self._made)
        maker.finished.connect(self._finished)
        assistant.changed.connect(self._show_ai)
        self._name = OneLine("cardTitle")
        self.notice = Notice()
        self.length = Choice("How long a short is")
        for seconds in LENGTHS:
            self.length.addItem(f"About {seconds} seconds", seconds)
        self.length.setCurrentIndex(max(0, self.length.findData(settings.get("shorts_length", 30))))
        self.length.activated.connect(lambda _: self._show_ai())
        self.with_ai = QCheckBox("Let the AI choose")
        self.with_ai.toggled.connect(self._show_ai)
        self.find_button = Button("Find the best moments", "magic", primary=True)
        self.find_button.clicked.connect(self.find_moments)
        self.cancel = Button("Cancel")
        self.cancel.clicked.connect(self._cancel_finding)
        self._sends = label(name="hint", wrap=True)
        self._step, self._bar = label(name="muted", wrap=True), QProgressBar(textVisible=False, maximum=1000)
        inside = QWidget()
        self._list = column_of(inside, None, space=8, edge=(0, 0, 6, 0))
        self._pages = QStackedWidget()
        self._empty = Empty("film", "No moments yet", "ForgeCut looks for parts that stand on their own: a question and its answer, a story, a strong line. Then you choose which ones to make.")
        self._pages.addWidget(self._empty)
        self._pages.addWidget(scrolled(inside))
        self.options = RecipeBox(settings, "shorts", True, "ForgeCut Shorts")
        self.options.changed.connect(self._show_buttons)
        self._told = label(name="muted", wrap=True)
        self.folder = Button("Open folder", "folder")
        self.folder.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.options.folder))))
        self.stop = Button("Stop", "stop")
        self.stop.clicked.connect(maker.stop)
        close = Button("Close")
        close.clicked.connect(self.reject)
        self.start = Button("Make reels", "export", primary=True)
        self.start.clicked.connect(self.begin)
        column_of(
            self, self._name, line_of(self.length, self.with_ai, None, self.cancel, self.find_button), self._sends, self._step, self._bar, self.notice, (self._pages, 1),
            self.options, line_of((self._told, 1), self.folder, self.stop, close, self.start),
        )  # fmt: skip
        self.tidy()

    def open_for(self, item: MediaItem) -> None:
        if not self._mine and not self._finding and (self.item is None or self.item.id != item.id):
            self.item = item
            self._fill([])
            self._empty.set_text("ForgeCut looks for parts that stand on their own: a question and its answer, a story, a strong line. Then you choose which ones to make.")
            self._told.setText("")
        self._name.setText(self.item.path.name)
        self.notice.hide()
        if not self._mine:
            self.options.load()
        self._analyzer.look(self.item)
        self._show_ai()
        self._show_buttons()
        self.fit(780, 760)
        self.show()
        self.raise_()

    @property
    def found(self) -> Analysis | None:
        return self._analyzer.result(self.item.id) if self.item else None

    # Finding

    def _show_ai(self, *_) -> None:
        choice = self._assistant.choice
        self.with_ai.setVisible(choice is not None)
        text = ""
        if choice is not None:
            self.with_ai.setText(f"Let {choice.name} choose")
            if self.with_ai.isChecked():
                found = self.found
                if found and found.transcript and found.transcript.lines:
                    tokens = self._assistant.usage.estimate(choice.provider.id, self._system(), [Message("user", as_lines(found.transcript)[:LONGEST])])
                    text = f"{choice.name} gets what is said in the video, with its times: about {tokens:,} tokens. No video, no sound and no file name."
                else:
                    text = f"{choice.name} gets what is said in the video, with its times. No video, no sound and no file name."
        self._sends.setText(text)
        self._sends.setVisible(bool(text))

    def _system(self) -> str:
        return SHORTS.format(most=MOST, length=self.length.currentData())

    def find_moments(self) -> None:
        self.notice.hide()
        self._settings.set("shorts_length", self.length.currentData())
        self._finding, self._asked = True, False
        self._show_buttons()
        self._go_on()

    def _cancel_finding(self) -> None:
        if self._finding:
            self._finding = False
            self.forget_work()
            if self.item and self._asked:
                self._analyzer.cancel(self.item.id)
        self._show_buttons()

    def _analysis_changed(self, media_id: str) -> None:
        if self.item and media_id == self.item.id:
            if self._finding:
                self._go_on()
            elif self.isVisible():
                self._show_ai()

    def _analysis_failed(self, media_id: str, message: str) -> None:
        if self._finding and self.item and media_id == self.item.id:
            self._finding = False
            self.notice.show_text(message)
            self._show_buttons()

    def _go_on(self) -> None:
        item, found, work = self.item, self.found, self._analyzer.work(self.item.id)
        if work:
            self._step.setText(f"First, ForgeCut gets to know the video. {STEPS.get(work.step, 'Starting')}…")
            place = work.steps.index(work.step) if work.step in work.steps else 0
            self._bar.setValue(round((place + work.done) / max(1, len(work.steps)) * 1000))
            return
        if found is None:
            return
        if not ready(item, found, self.options.language.currentData()):
            if self._asked:
                self._finding = False
                self.notice.show_text("This video could not be analyzed.")
                self._show_buttons()
                return
            self._asked = True
            self._step.setText("Starting…")
            self._analyzer.analyze(item, self._model().id, self.options.language.currentData(), self._card())
            return
        self._bar.setValue(1000)
        choice, length, system, usage = self._assistant.choice, self.length.currentData(), self._system(), self._assistant.usage
        asks = choice is not None and self.with_ai.isChecked() and has_speech(found)
        self._step.setText(f"{choice.name} is reading what is said…" if asks else "Looking for the best moments…")

        def work_on(_, stopped):
            if not asks:
                return find_moments(item, found, length), 0
            answer, tokens = write(choice, system, as_lines(found.transcript)[:LONGEST], Picks, usage, stopped=stopped)
            return from_lines(item, found.transcript, [(m.first, m.last, m.title, m.reason) for m in answer.moments]), tokens

        self.run(work_on, self._came_back, (AIError,))

    def _came_back(self, result, problem: str) -> None:
        self._finding = False
        if problem:
            self.notice.show_text(problem)
        else:
            moments, tokens = result
            if tokens:
                self._assistant.count(tokens)
            self._fill(moments)
            if not moments:
                self._empty.set_text("No part of this video stands on its own. Try another length.")
        self._show_buttons()

    def _fill(self, moments: list[Moment]) -> None:
        for row in self.rows:
            self._list.removeWidget(row)
            row.setParent(None)
        self.rows = [MomentRow(m, n) for n, m in enumerate(moments)]
        for number, row in enumerate(self.rows):
            self._list.insertWidget(number, row)
            row.play.connect(lambda r=row: self.play_wanted.emit(self.item, r.moment))
            row.edit.connect(lambda r=row: self.edit_wanted.emit(self.item, r.moment))
            row.changed.connect(self._show_buttons)
            for button in row.buttons:
                button.setAutoDefault(False)
        self._pages.setCurrentIndex(1 if self.rows else 0)
        if self.rows:
            self._get_pictures()

    def _get_pictures(self) -> None:
        item, times = self.item, [r.moment.start + min(1.0, r.moment.length / 3) for r in self.rows]
        whole = EditPlan(video=(Clip(media_id=item.id, start=0, end=item.duration),))

        def work(_, stopped) -> list[QImage | None]:
            found = []
            for at in times:
                if stopped():
                    break
                frame = one_picture(whole, {item.id: item}, at)
                found.append(frame.picture.scaledToHeight(128, Qt.TransformationMode.SmoothTransformation) if frame else None)
            return found

        def then(found, _problem: str) -> None:
            for row, picture in zip(self.rows, found or (), strict=False):
                row.picture.show_picture(picture)

        self.run(work, then)

    # Making them

    @property
    def chosen(self) -> list[MomentRow]:
        return [r for r in self.rows if r.chosen.isChecked()]

    def _show_buttons(self) -> None:
        count = len(self.chosen)
        self._step.setVisible(self._finding)
        self._bar.setVisible(self._finding)
        self.cancel.setVisible(self._finding)
        for part in (self.length, self.with_ai, self.find_button):
            part.setEnabled(not self._finding and not self._mine)
        self.options.setEnabled(not self._mine and not self._finding)
        self.options.setVisible(bool(self.rows))
        self.find_button.setText("Find other moments" if self.rows else "Find the best moments")
        for row in self.rows:
            row.chosen.setEnabled(not self._mine)
            row.title.setEnabled(not self._mine)
        self.stop.setVisible(self._mine)
        self.start.setVisible(bool(self.rows) and not self._mine)
        self.start.setText(f"Make {count} reel{'s' * (count != 1)}" if count else "Make reels")
        self.start.setEnabled(count > 0 and self.options.makes_something and not self._maker.busy and not self._finding)
        self.folder.setVisible(any(r.task and r.task.stage == DONE for r in self.rows))
        if self._maker.busy and not self._mine:
            self._told.setText("ForgeCut is still making your other videos. This can start after them.")

    def begin(self) -> None:
        if self._maker.busy or not self.chosen:
            return
        self.notice.hide()
        tasks = []
        for row in self.chosen:
            moment = row.moment
            row.show_task(Task(moment.title, self.item.path, self.item, (moment.start, moment.end)))
            tasks.append(row.task)
        self._mine = True
        self._show_buttons()
        self._maker.start(tasks, self.options.recipe(self._model().id, self._card()))

    def _made(self, task: Task) -> None:
        for row in self.rows if self._mine else ():
            if row.task and row.task.id == task.id:
                row.show_task(task)
        if self._mine:
            self._told.setText(f"{sum(t.stage == DONE for t in self._maker.tasks)} of {len(self._maker.tasks)} are done.")

    def _finished(self) -> None:
        if self._mine:
            self._mine = False
            tasks = self._maker.tasks
            failed = sum(t.stage == FAILED for t in tasks)
            self._told.setText(f"{sum(t.stage == DONE for t in tasks)} of {len(tasks)} are done" + (f", {failed} could not be made" if failed else "") + ".")
            if self._maker.last_song:
                self._settings.set("last_song", self._maker.last_song)
        self._show_buttons()

    def reject(self) -> None:
        self._cancel_finding()
        super().reject()

