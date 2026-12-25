"""The AI chat: ask for a change in your own words, and see what was changed."""

import logging

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import QCheckBox, QDialog, QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QScrollArea, QSizePolicy, QStackedWidget, QVBoxLayout, QWidget

from ..ai.prompt import SYSTEM
from ..ai.session import Outcome, Question, Session
from ..ai.team import TEAM, told
from ..ai.view import summary
from ..plan.changes import Change
from ..plan.schema import EditPlan
from .assistant import Assistant
from .commands import Commands
from .widgets import Button, Empty, Notice, OneLine, label

log = logging.getLogger(__name__)
IDEAS = ("Remove the boring parts", "Make it 30 seconds long", "Start with the strongest line", "Make the subtitles bigger and yellow")
KEPT = 60  # messages in the project file
TALK = 6  # messages the AI remembers
SHOWN = 8  # changes in one list


class Input(QPlainTextEdit):
    """Enter sends, Shift+Enter starts a new line."""

    send = Signal()

    def __init__(self):
        super().__init__()
        self.setAccessibleName("Your instruction")
        self.setPlaceholderText("What should change?")
        self.setTabChangesFocus(True)
        self.setFixedHeight(66)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and not event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.send.emit()
        else:
            super().keyPressEvent(event)


class Bubble(QFrame):
    """One message."""

    def __init__(self, who: str, text: str):
        super().__init__()
        self.setObjectName("mine" if who == "user" else "card")
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(12, 8, 12, 10)
        self.column.setSpacing(4)
        self.text = label(text, wrap=True)
        self.text.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.column.addWidget(self.text)
        self.undo: Button | None = None

    def add_note(self, text: str, name: str = "hint") -> None:
        self.column.addWidget(label(text, name, wrap=True))


class ChangeRow(Button):
    """One change. A click shows it on the timeline."""

    def __init__(self, change: Change, clicked):
        super().__init__(tip=f"{change.text}\nClick to show it on the timeline" if change.ids else change.text)
        self.setProperty("flat", True)
        self.setProperty("row", True)
        self.setAccessibleName(change.text)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        line = QHBoxLayout(self)
        line.setContentsMargins(6, 0, 4, 0)
        words = OneLine(cut=Qt.TextElideMode.ElideRight)
        words.setText(change.text)
        words.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        time = label(f"{int(change.at // 60)}:{int(change.at % 60):02}", "muted")
        time.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        line.addWidget(time)
        line.addWidget(words, 1)
        self.clicked.connect(lambda: clicked(change))


class ChatPanel(QWidget):
    settings_wanted = Signal()
    analyze_wanted = Signal()
    answered = Signal(object, object, object)  # EditPlan that was asked about, EditPlan with the edits of the AI, MediaItems it uses
    asking = Signal()  # a question is about to be made from the edit
    thinking = Signal(str)  # what the AI is doing. Empty when it is done
    undo_wanted = Signal(object)  # the plan that must be there for it

    NONE, TALKING = range(2)

    def __init__(self, commands: Commands, assistant: Assistant):
        super().__init__()
        self._do, self._assistant = commands, assistant
        self.session = Session(assistant.usage, self)
        self.session.progressed.connect(self._show_progress)
        self.session.finished.connect(self._finished)
        self.session.failed.connect(self._failed)
        self._question: Question | None = None
        self._last: Bubble | None = None  # the newest one with changes
        self._result: EditPlan | None = None
        self._project = None
        self._shown = 0

        connect = Button("Connect an AI", "chat", primary=True)
        connect.clicked.connect(self.settings_wanted)
        none = Empty("chat", "Edit by asking", "Say what you want in your own words: “remove the boring parts”, “make it 30 seconds”. You need a key of an AI service, or a free AI on this PC.", connect)

        self._column = QVBoxLayout()
        self._column.setContentsMargins(0, 0, 4, 0)
        self._column.setSpacing(8)
        inside = QWidget()
        inside.setLayout(self._column)
        self._column.addStretch()
        self.scroll = QScrollArea()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.scroll.setWidget(inside)
        self.scroll.verticalScrollBar().rangeChanged.connect(lambda _, top: self.scroll.verticalScrollBar().setValue(top))

        self.ideas = QWidget()
        column = QVBoxLayout(self.ideas)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        column.addWidget(label("For example:", "muted"))
        for idea in IDEAS:
            button = Button(idea)
            button.clicked.connect(lambda _=False, text=idea: self.ask(text))
            column.addWidget(button)
        self.busy = QFrame()
        self.busy.setObjectName("card")
        row = QHBoxLayout(self.busy)
        row.setContentsMargins(12, 6, 6, 6)
        self._doing = label(name="muted", wrap=True)
        self.stop = Button("Stop")
        self.stop.clicked.connect(self.cancel)
        row.addWidget(self._doing, 1)
        row.addWidget(self.stop)
        self.busy.hide()

        self.notice = Notice()
        self.hear = QFrame()
        self.hear.setObjectName("card")
        row = QHBoxLayout(self.hear)
        row.setContentsMargins(12, 6, 6, 6)
        listen = Button("Analyze")
        listen.clicked.connect(self.analyze_wanted)
        row.addWidget(label("The AI can't know yet what is said in your video.", "muted", wrap=True), 1)
        row.addWidget(listen)

        self.chip = Button(icon_name="close", tip="Ask about the whole video instead")
        self.chip.setProperty("flat", False)
        self.chip.setProperty("segment", True)
        self.chip.setCheckable(True)
        self.chip.setLayoutDirection(Qt.LayoutDirection.RightToLeft)
        self.chip.clicked.connect(lambda: self._do.editor.select(()))
        self.input = Input()
        self.input.send.connect(lambda: self.ask())
        self.input.textChanged.connect(self._changed)
        self.pictures = QCheckBox("Send small pictures")
        self.pictures.setToolTip("Up to 12 small pictures from your edit, so the AI knows what it looks like")
        self.pictures.setChecked(assistant.settings.get("ai_pictures", False))
        self.pictures.toggled.connect(lambda on: (assistant.settings.set("ai_pictures", on), self._changed()))
        self.unlock = QCheckBox("Change locked items")
        self.unlock.setToolTip("Let the AI also change what you locked or changed by hand")
        self.unlock.toggled.connect(self._changed)
        self.cost = OneLine("muted")
        self.sent = Button("What is sent", tip="Read exactly what goes to the AI")
        self.sent.setProperty("segment", True)
        self.sent.clicked.connect(self.show_sent)
        self.send = Button("Send", primary=True)
        self.send.clicked.connect(lambda: self.ask())
        self.model = OneLine("muted")
        change = Button(icon_name="sliders", tip="AI settings")
        change.setProperty("small", True)
        change.clicked.connect(self.settings_wanted)

        talk = QWidget()
        column = QVBoxLayout(talk)
        column.setContentsMargins(0, 4, 0, 0)
        column.setSpacing(6)
        row = QHBoxLayout()
        row.addWidget(self.model, 1)
        row.addWidget(change)
        column.addLayout(row)
        column.addWidget(self.scroll, 1)
        column.addWidget(self.ideas)
        column.addWidget(self.busy)
        column.addWidget(self.notice)
        column.addWidget(self.hear)
        column.addWidget(self.chip, 0, Qt.AlignmentFlag.AlignLeft)
        column.addWidget(self.input)
        row = QHBoxLayout()
        row.setSpacing(12)
        row.addWidget(self.pictures)
        row.addWidget(self.unlock)
        row.addStretch()
        column.addLayout(row)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self.cost, 1)
        row.addWidget(self.sent)
        row.addWidget(self.send)
        column.addLayout(row)

        self.pages = QStackedWidget()
        self.pages.addWidget(none)
        self.pages.addWidget(talk)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.addWidget(self.pages)
        self._soon = QTimer(self, singleShot=True, interval=200)
        self._soon.timeout.connect(self._count)
        assistant.changed.connect(self._show_state)
        commands.editor.changed.connect(self._edit_changed)
        commands.editor.selection_changed.connect(self._show_chip)
        self._edit_changed()
        self._show_chip()
        self._show_state()

    # What is on screen

    def _show_state(self) -> None:
        choice, usage = self._assistant.choice, self._assistant.usage
        self.pages.setCurrentIndex(self.TALKING if choice or self._history() else self.NONE)
        self.model.setText(choice.name if choice else "No AI is connected")
        self.pictures.setVisible(self._assistant.sees())
        if usage.warning:
            self.notice.show_text(usage.warning)
        self._changed()

    def _history(self) -> list[dict]:
        return self._do.editor.project.extra.get("chat", [])

    def _edit_changed(self) -> None:
        project = self._do.editor.project
        if project is not self._project:  # another project was opened
            self._project = project
            self.cancel()
            self._clear()
            for said in self._history():
                bubble = self._say(said["who"], said["text"])
                if said.get("changes"):
                    bubble.add_note(" · ".join(said["changes"]))
            self._show_state()
        if self._last and self._last.undo:
            self._last.undo.setEnabled(self._do.plan == self._result)
        self._changed()

    def _clear(self) -> None:
        self._last = self._result = None
        while self._column.count() > 1:
            self._column.takeAt(0).widget().setParent(None)

    def _say(self, who: str, text: str) -> Bubble:
        bubble = Bubble(who, text)
        self._column.insertWidget(self._column.count() - 1, bubble)
        return bubble

    def _show_chip(self) -> None:
        count = len(self._do.selected_clips()) + len(self._do.selected_lines()) + len(self._do.selected_layers()) + bool(self._do.selected_cuts())
        self.chip.setVisible(bool(count))
        self.chip.setChecked(True)
        self.chip.setText(f"Only the {'selected item' if count == 1 else f'{count} selected items'}")
        self._changed()

    def _changed(self, *_) -> None:
        text, plan = self.input.toPlainText().strip(), self._do.plan
        self.send.setEnabled(bool(text and plan.video and self._assistant.choice and not self.session.busy))
        self.ideas.setVisible(not self._history() and not self.session.busy and bool(plan.video))
        self._soon.start()

    def showEvent(self, event):
        super().showEvent(event)
        self._soon.start()

    def _ask_about(self, text: str) -> Question:
        talk = []
        for said in self._history()[-TALK:]:
            done = f" (You changed: {'; '.join(said['changes'])})" if said.get("changes") else ""
            talk.append(("User" if said["who"] == "user" else "You", said["text"][:600] + done[:600]))
        chosen = self._do.editor.selected if self.chip.isVisibleTo(self) else ()
        return self._assistant.question(self._do.plan, text, chosen, tuple(talk), self.unlock.isChecked(), self.pictures.isChecked())

    def _count(self) -> None:
        """What a message costs, before it is sent."""
        if not self.isVisible():
            return
        plan = self._do.plan
        self.sent.setEnabled(bool(plan.video))
        if not plan.video:
            self.cost.setText("Put a video on the timeline first")
            self.hear.hide()
            return
        question = self._ask_about(self.input.toPlainText())
        self.hear.setVisible(not question.view.lines and any(self._do.media()[m].has_audio for m in plan.media_ids() if m in self._do.media()))
        team = f", {len(TEAM)} requests" if self._assistant.team else ""
        self.cost.setText(f"Sends about {self._assistant.estimate(question):,} tokens{team}")
        self.cost.setToolTip(f"This goes to {self._assistant.choice.provider.name if self._assistant.choice else 'the AI'}: {summary(question.view, len(question.pictures))}. Your video, its sound and file names are never sent.")

    def show_sent(self) -> None:
        question = self._ask_about(self.input.toPlainText() or "(your instruction)")
        window = QDialog(self)
        window.setWindowTitle("What is sent")
        window.resize(640, 560)
        column = QVBoxLayout(window)
        column.setContentsMargins(16, 14, 16, 14)
        name = self._assistant.choice.provider.name if self._assistant.choice else "the AI"
        column.addWidget(label(f"This text goes to {name}: {summary(question.view, len(question.pictures))}, about {self._assistant.estimate(question):,} tokens. Also what you write here, and whether you chose folders with music and sound effects. Never your video, its sound or file names.", "muted", wrap=True))
        text = QPlainTextEdit(readOnly=True)
        line = "=" * 40
        asked = [question.message().text]
        if self._assistant.team:
            asked = [f"Request {n + 1}, for the {role.name}" + (" (it gets the edit as the one before left it)" if n else "") + f"\n\n{told(question, role).message().text}" for n, role in enumerate(TEAM)]
        text.setPlainText(f"\n\n{line}\n\n".join([SYSTEM, *asked]))
        column.addWidget(text, 1)
        done = Button("Close", primary=True)
        done.clicked.connect(window.accept)
        column.addWidget(done, 0, Qt.AlignmentFlag.AlignRight)
        window.open()

    # Asking

    def ask(self, text: str = "") -> None:
        text = text or self.input.toPlainText().strip()
        choice = self._assistant.choice
        if not text or self.session.busy or not self._do.plan.video:
            return
        if choice is None:
            self.settings_wanted.emit()
            return
        self.notice.hide()
        self.asking.emit()
        self._question = self._ask_about(text)
        self._say("user", text)
        self._keep("user", text)
        self.input.clear()
        self.session.start(choice, self._question, self._assistant.team)
        self.busy.show()
        self._doing.setText(f"Asking {choice.provider.name}…")
        self._changed()

    def cancel(self) -> None:
        self.thinking.emit("")
        if self.session.busy:
            self.session.stop()
            self.busy.hide()
            self._changed()

    def _show_progress(self, text: str, letters: int) -> None:
        self.thinking.emit(text)
        self._doing.setText(f"{text}…" + (f" {letters:,} letters written" if letters else ""))

    def _keep(self, who: str, text: str, changes: list[str] = ()) -> None:
        said = {"who": who, "text": text} | ({"changes": list(changes)} if changes else {})
        self._do.editor.remember("chat", [*self._history(), said][-KEPT:])

    def _failed(self, kind: str, text: str) -> None:
        self.thinking.emit("")
        self.busy.hide()
        self._assistant.changed.emit()
        bubble = self._say("ai", text)
        fix = Button("AI settings" if kind in ("key", "credits", "model", "limit") else "Try again")
        if kind in ("key", "credits", "model", "limit"):
            fix.clicked.connect(self.settings_wanted)
        else:
            fix.clicked.connect(lambda: self.ask(self._question.instruction))
        bubble.column.addWidget(fix, 0, Qt.AlignmentFlag.AlignLeft)
        self._changed()

    def _finished(self, outcome: Outcome) -> None:
        self.thinking.emit("")
        self.busy.hide()
        self._assistant.count(outcome.tokens)
        before, after = self._question.view.plan, outcome.applied.plan
        self._outcome = outcome
        if after == before:
            self.show_changes([], None)
        else:
            self.answered.emit(before, after, list(outcome.applied.sounds))

    def show_changes(self, changed: list[Change], result: EditPlan | None, notes: tuple[str, ...] = ()) -> None:
        """What the AI said and what is different now. `result` is the plan that Undo takes back."""
        outcome = self._outcome
        bubble = self._say("ai", outcome.answer.say.strip() or ("Done." if changed else "I did not change anything."))
        for change in changed[:SHOWN]:
            bubble.column.addWidget(ChangeRow(change, lambda c: self._do.jump(c.ids) if c.ids else None))
        if len(changed) > SHOWN:
            bubble.add_note(f"and {len(changed) - SHOWN} more. The Edits tab has them all.")
        for note in (*outcome.applied.skipped, *notes):
            bubble.add_note(note, "warningText")
        if result is not None:
            if self._last and self._last.undo:
                self._last.undo.setEnabled(False)
            bubble.undo = Button("Undo", "undo", tip="Take these changes back")
            bubble.undo.clicked.connect(lambda: self._undo(bubble))
            bubble.column.addWidget(bubble.undo, 0, Qt.AlignmentFlag.AlignLeft)
            self._last, self._result = bubble, result
        self._keep("ai", outcome.answer.say.strip(), [c.text for c in changed[:SHOWN]])
        self._changed()

    def _undo(self, bubble: Bubble) -> None:
        self.undo_wanted.emit(self._result)
        bubble.undo.setText("Taken back")
        bubble.undo.setEnabled(False)
        self._last = None
        self._keep("user", "(I took these changes back)")
