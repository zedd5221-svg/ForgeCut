"""The post helper: three titles, a caption and hashtags for the finished video."""

from dataclasses import dataclass, replace

from PySide6.QtCore import Signal
from PySide6.QtGui import QGuiApplication
from PySide6.QtWidgets import QButtonGroup, QLineEdit, QPlainTextEdit, QRadioButton, QWidget

from ..ai.provider import AIError, Message
from ..ai.writing import POST
from ..extras import post
from ..extras.post import About, Post
from .assistant import Assistant
from .extra import Extra, column_of, line_of
from .widgets import Button, Notice, label

NOTHING = "Nobody speaks in this video. Say in a few words what it is about, then ForgeCut can write something."


@dataclass(frozen=True)
class _Row:
    choose: QRadioButton
    text: QLineEdit


class PostWindow(Extra):
    changed = Signal(object)  # Post, to be kept in the project
    settings_wanted = Signal()  # of the AI

    def __init__(self, assistant: Assistant, parent: QWidget | None = None):
        super().__init__("Titles, caption and hashtags", parent)
        self._assistant, self._video, self._by_ai, self._showing = assistant, About(), False, False
        self.notice = Notice()
        self.note = QLineEdit(placeholderText="Such as: my trip to Baguio with friends")
        self.note.setMaxLength(300)
        self.note.setAccessibleName("What the video is about")
        self.note.textChanged.connect(lambda _: self._show_ai())
        self.here = Button("Write it on this PC", "pencil", tip="Takes the strongest lines and words of your video. Nothing is sent")
        self.here.clicked.connect(self.write_here)
        self.ask = Button("Write it with AI", "magic", primary=True)
        self.ask.clicked.connect(self.write_with_ai)
        self.connect_ai = Button("Connect an AI…")
        self.connect_ai.clicked.connect(self.settings_wanted)
        self._sends = label(name="hint", wrap=True)
        self.titles: list[_Row] = []
        self._group = QButtonGroup(self)
        rows = []
        for number in range(3):
            row = _Row(QRadioButton(), QLineEdit())
            row.text.setMaxLength(120)
            row.text.setAccessibleName(f"Title {number + 1}")
            row.choose.setAccessibleName(f"Use title {number + 1}")
            row.text.textEdited.connect(lambda _: self._edited())
            self._group.addButton(row.choose, number)
            copy = Button(icon_name="copy", tip="Copy this title")
            copy.clicked.connect(lambda _=False, r=row: self.copy(r.text.text(), "The title"))
            self.titles.append(row)
            rows.append(line_of(row.choose, (row.text, 1), copy))
        self.titles[0].choose.setChecked(True)
        self.caption = QPlainTextEdit()
        self.caption.setAccessibleName("Caption")
        self.caption.setTabChangesFocus(True)
        self.caption.textChanged.connect(self._edited)
        self.tags = QLineEdit()
        self.tags.setAccessibleName("Hashtags")
        self.tags.textEdited.connect(lambda _: self._edited())
        copy_caption, copy_tags = Button("Copy", "copy"), Button("Copy", "copy")
        copy_caption.clicked.connect(lambda: self.copy(self.caption.toPlainText(), "The caption"))
        copy_tags.clicked.connect(lambda: self.copy(self.tags.text(), "The hashtags"))
        self._said = label(name="hint")
        self.everything = Button("Copy all", "copy", tip="The chosen title, the caption and the hashtags")
        self.everything.clicked.connect(lambda: self.copy(self.whole(), "All of it"))
        close = Button("Close")
        close.clicked.connect(self.reject)
        head = lambda text, button=None: line_of(label(text, "cardTitle"), None, *([button] if button else []))  # noqa: E731
        column_of(
            self, label("What is the video about? You can leave this empty when somebody speaks in it.", "muted", wrap=True), self.note, line_of(self.here, self.ask, self.connect_ai, None), self._sends, self.notice,
            head("Titles"), *rows, head("Caption", copy_caption), (self.caption, 1), head("Hashtags", copy_tags), self.tags, line_of(self._said, None, close, self.everything),
        )  # fmt: skip
        assistant.changed.connect(self._show_ai)
        self.tidy()

    def open_for(self, video: About, saved: Post) -> None:
        self._video = video
        self.notice.hide()
        self._busy(False)
        self._said.setText("")
        self.show_post(saved)
        self._show_ai()
        self.fit(620, 640)
        self.show()
        self.raise_()

    @property
    def video(self) -> About:
        return replace(self._video, note=self.note.text().strip())

    def post(self) -> Post:
        titles = tuple(r.text.text().strip() for r in self.titles)
        return Post(titles=titles if any(titles) else (), caption=self.caption.toPlainText().strip(), hashtags=tuple(t.lstrip("#") for t in self.tags.text().split() if t.strip("#")), by_ai=self._by_ai)

    def whole(self) -> str:
        now = self.post()
        title = self.titles[max(0, self._group.checkedId())].text.text().strip()
        return "\n\n".join(part for part in (title, now.caption, " ".join(f"#{t}" for t in now.hashtags)) if part)

    def show_post(self, one: Post) -> None:
        self._showing = True
        self._by_ai = one.by_ai
        for row, title in zip(self.titles, (*one.titles, "", "", ""), strict=False):
            row.text.setText(title)
            row.text.setCursorPosition(0)
        self.caption.setPlainText(one.caption)
        self.tags.setText(" ".join(f"#{t}" for t in one.hashtags))
        self.tags.setCursorPosition(0)
        self._showing = False

    def _edited(self) -> None:
        if not self._showing:
            self.changed.emit(self.post())

    def copy(self, text: str, what: str) -> None:
        if text.strip():
            QGuiApplication.clipboard().setText(text)
            self._said.setText(f"{what} is copied." if not what.endswith("hashtags") else "The hashtags are copied.")

    # Writing

    def _show_ai(self) -> None:
        choice = self._assistant.choice
        self.ask.setVisible(choice is not None)
        self.connect_ai.setVisible(choice is None)
        if choice is None:
            self._sends.setText("An AI service writes better ones. Without it, they are made of the words in your video.")
            return
        self.ask.setText(f"Write it with {choice.name}")
        tokens = self._assistant.usage.estimate(choice.provider.id, POST, [Message("user", post.sent(self.video))])
        self._sends.setText(f"{choice.name} gets what is said in the finished video and your line above: about {tokens:,} tokens. No video, no sound and no file names.")

    def _busy(self, on: bool) -> None:
        for part in (self.here, self.ask, self.note):
            part.setEnabled(not on)

    def write_here(self) -> None:
        self.notice.hide()
        if not self.video:
            self.notice.show_text(NOTHING)
            return
        self._take(post.own_words(self.video))

    def write_with_ai(self) -> None:
        self.notice.hide()
        choice, video, usage = self._assistant.choice, self.video, self._assistant.usage
        if not video:
            self.notice.show_text(NOTHING)
            return
        self._busy(True)
        self._said.setText(f"{choice.name} is writing…")

        def then(result, problem: str) -> None:
            self._busy(False)
            self._said.setText("")
            if problem:
                self.notice.show_text(problem)
                return
            made, tokens = result
            self._assistant.count(tokens)
            self._take(made)

        self.run(lambda _, stopped: post.by_ai(choice, video, usage, stopped=stopped), then, (AIError,))

    def _take(self, made: Post) -> None:
        self.show_post(made)
        self.titles[0].choose.setChecked(True)
        self.changed.emit(made)
