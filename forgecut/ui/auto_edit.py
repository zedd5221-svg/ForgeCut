"""The Auto Edit window: choose the steps, watch the progress, see what was done."""

import logging
import threading
from dataclasses import dataclass

from PySide6.QtCore import QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import (
    QAbstractButton, QButtonGroup, QCheckBox, QComboBox, QDialog, QFrame, QGridLayout, QHBoxLayout, QProgressBar, QRadioButton, QStackedWidget, QVBoxLayout, QWidget,
)

from ..analysis.analyzer import Analyzer
from ..analysis.models import SpeechModel
from ..analysis.result import Analysis
from ..ai.prompt import SYSTEM, best_parts
from ..ai.provider import AIError
from ..auto.best_parts import with_ai
from ..auto.edit import TARGETS, Options, Report, auto_edit, playing_clips, report
from ..captions.layout import fits, lay_out, paint
from ..captions.look import STYLES, Style, look_for
from ..core.settings import Settings
from ..plan.schema import CaptionSettings, EditPlan
from ..project.model import MediaItem
from . import theme
from .analysis import STEPS, LanguageBox, language_name
from .assistant import Assistant
from .widgets import Button, Notice, OneLine, clock, file_size, label

log = logging.getLogger(__name__)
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


def ready(item: MediaItem, found: Analysis | None, language: str) -> bool:
    """Whether everything Auto Edit needs from this file is known."""
    if found is None or (item.kind == "video" and found.cuts is None):
        return False
    return not item.has_audio or (found.sound is not None and found.transcript is not None and language in (found.transcript.asked, "auto"))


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
    finished_edit = Signal(object)  # EditPlan, to apply
    review_clicked = Signal()
    export_clicked = Signal()
    dictionary_clicked = Signal()
    try_again_clicked = Signal()  # with other settings, instead of this result
    settings_clicked = Signal()  # of the AI

    _planned = Signal(int, object, object, str)  # try, EditPlan or None, Report or None, problem
    _asking = Signal(int, str, int)  # try, what the AI does, letters
    _asked_ai = Signal(int, int, str)  # try, tokens, why the AI could not help

    OPTIONS, WORKING, DONE = range(3)

    def __init__(self, settings: Settings, analyzer: Analyzer, model, card, assistant: Assistant, parent: QWidget | None = None):
        """`model` and `card` are asked when an analysis starts, because the user can change them."""
        super().__init__(parent)
        self.setWindowTitle("Auto Edit")
        self.setFixedWidth(480)
        self._settings, self._analyzer, self._model, self._card, self._assistant = settings, analyzer, model, card, assistant
        self._target: Target | None = None
        self._try = 0  # a cancelled one must not finish later
        self._planned.connect(self._plan_ready)
        self._asking.connect(self._show_asking)
        self._asked_ai.connect(self._ai_done)
        self._ai_problem = ""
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
        column.addWidget(self.notice)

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
        column.addWidget(card)

        card, inside = self._card_frame()
        self.subtitles = QCheckBox("Auto Subtitles")
        self.styles = QButtonGroup(self)
        grid = QGridLayout()
        grid.setSpacing(8)
        for number, style in enumerate(STYLES):
            tile = StyleTile(style)
            self.styles.addButton(tile, number)
            grid.addWidget(tile, number // 2, number % 2)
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
        column.addWidget(card)

        card, inside = self._card_frame()
        effects = QCheckBox("Auto Effects")
        effects.setEnabled(False)
        inside.addWidget(effects)
        inside.addWidget(label("Zooms, transitions, colors and music. Coming in Phase 9.", "hint", wrap=True))
        column.addWidget(card)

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
        self._show_choices()

    def options(self) -> Options:
        return Options(
            cut=self.cut.isChecked(), strength=STRENGTH_NAMES[self.strengths.checkedId()][0], target=self.length.currentData(),
            subtitles=self.subtitles.isChecked(), style=STYLES[self.styles.checkedId()].id, keep_manual=self.keep.isChecked(),
        )  # fmt: skip

    def _show_choices(self, *_) -> None:
        for part in self._cut_parts:
            part.setEnabled(self.cut.isChecked())
        for part in self._subtitle_parts:
            part.setEnabled(self.subtitles.isChecked())
        self.start.setEnabled(self.cut.isChecked() or self.subtitles.isChecked())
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
        self.adjustSize()

    def show_for(self, target: Target) -> None:
        if self.pages.currentIndex() == self.WORKING:  # still busy with the last one
            self.show()
            return
        self._target = target
        names = [item.path.name for item in target.media.values()]
        self._what.setText(names[0] if len(names) == 1 else f"{len(names)} files on the timeline")
        self._again.setVisible(target.has_manual or target.base is not None)
        self.keep.setText("Add it after my edit" if target.base else "Keep my manual edits")
        self.over.setText("Replace my edit with it" if target.base else "Start over from the original")
        self.keep.setChecked(True)
        self._show_ai()
        found = [self._analyzer.result(m) for m in target.media]
        asked = next((f.transcript.asked for f in found if f and f.transcript), None)
        self.language.choose(asked or self._settings.get("speech_language", "auto"))
        self._show_hint()
        self.notice.hide()
        self.pages.setCurrentIndex(self.OPTIONS)
        self.show()
        self.adjustSize()

    # Working

    def begin(self) -> None:
        choice = self.options()
        self._settings.set("auto_edit", {"best": self.best.isChecked(), "cut": choice.cut, "strength": choice.strength, "subtitles": choice.subtitles, "style": choice.style})
        self._settings.set("speech_language", self.language.currentData())
        self.notice.hide()
        self._try += 1
        self.pages.setCurrentIndex(self.WORKING)
        self._show_step("Starting", 0, "")
        self._asked: set[str] = set()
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
        self._show_step("Making the edits", 1, "")
        self._ai_problem = ""
        target, choice, this = self._target, self.options(), self._try
        found = {m: self._analyzer.result(m) for m in target.media}
        dictionary = self._settings.get("dictionary", {})
        threading.Thread(target=self._plan, args=(this, target, found, choice, dictionary, self._assistant.choice if self.asks_ai else None), daemon=True).start()

    def _plan(self, this: int, target: Target, found: dict[str, Analysis], choice: Options, dictionary: dict[str, str], ai) -> None:
        try:
            if ai:
                plan, tokens, problem = with_ai(target.plan, target.media, found, choice, fits, dictionary, ai, self._assistant.usage, self._assistant.question,
                                                lambda text, size: self._asking.emit(this, text, size), lambda: this != self._try)  # fmt: skip
                self._asked_ai.emit(this, tokens, problem)
            else:
                plan = auto_edit(target.plan, target.media, found, choice, fits, dictionary)
            if playing_clips(plan):
                told = report(plan, target.media)
                if target.base and choice.keep_manual:
                    plan = target.base.model_copy(update={"video": target.base.video + plan.video, "layers": target.base.layers + plan.layers})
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
        parts = [_count(told.cuts, "cut")]
        if self.subtitles.isChecked():
            parts.append(_count(told.captions, "subtitle"))
            languages = {f.transcript.language for m in self._target.media if (f := self._analyzer.result(m)) and f.transcript and f.transcript.lines}
            parts += [language_name(code) for code in sorted(languages)]
        self._details.setText(" · ".join(parts))
        self._ai_told.setText(f"The AI could not help, so this is the edit without it. {self._ai_problem}" if self._ai_problem else "")
        self._ai_told.setVisible(bool(self._ai_problem))
        self.edited = self._target
        self.pages.setCurrentIndex(self.DONE)
        self.finished_edit.emit(plan)

    @property
    def told(self) -> str:
        """What came out of it, in a line or two."""
        return "\n".join(part for part in (f"{self._result.text()}  ({self._details.text()})", self._ai_told.text()) if part)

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

    def _analysis_changed(self, media_id: str) -> None:
        if self.pages.currentIndex() != self.WORKING or not self._target or media_id not in self._target.media:
            return
        work = self._analyzer.work(media_id)
        if not work:
            self._go_on()
        elif work.step:
            many = len(self._target.media) > 1
            note = f"Step {work.steps.index(work.step) + 1} of {len(work.steps)}" + (f" · {self._target.media[media_id].path.name}" if many else "")
            if work.step == "model":
                note = f"{file_size(int(work.done * self._model().size))} of {file_size(self._model().size)}. This is only needed once."
            self._show_step(STEPS[work.step], work.done, note)

    def _analysis_failed(self, media_id: str, message: str) -> None:
        if self.pages.currentIndex() == self.WORKING and self._target and media_id in self._target.media:
            self._problem(message)

    def _problem(self, text: str) -> None:
        self._try += 1
        self.pages.setCurrentIndex(self.OPTIONS)
        self.notice.show_text(text)

    def cancel(self) -> None:
        self._try += 1
        self.pages.setCurrentIndex(self.OPTIONS)
        for media_id in self._target.media:
            if media_id in self._asked:
                self._analyzer.cancel(media_id)

    def reject(self) -> None:
        if self.pages.currentIndex() == self.WORKING:
            self.cancel()
        super().reject()


def _count(number: int, name: str) -> str:
    return f"{number} {name}" + ("" if number == 1 else "s")
