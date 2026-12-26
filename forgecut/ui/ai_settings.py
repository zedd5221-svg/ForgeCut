"""AI settings: the service, its key, the model, and a limit for every month."""

import logging
import threading

from PySide6.QtCore import QUrl, Signal
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import QComboBox, QDialog, QFrame, QHBoxLayout, QLineEdit, QProgressBar, QRadioButton, QVBoxLayout, QWidget

from ..ai.choice import save_choice
from ..ai.keys import load_key, save_key
from ..ai.provider import AIError, AIModel
from ..ai.providers import all_providers
from ..ai.team import TEAM
from .assistant import Assistant
from .fields import NumberBox
from .widgets import Button, Notice, label

log = logging.getLogger(__name__)
SUGGESTED = ("claude-opus-5-6", "claude-sonnet-5-6")  # chosen first when they are in the list


class AISettings(QDialog):
    _tested = Signal(int, object, str)  # round, models or None, problem

    def __init__(self, assistant: Assistant, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("AI settings")
        self.setFixedWidth(480)
        self._assistant, self._round = assistant, 0
        self._tested.connect(self._show_test)
        self._keys: dict[str, str] = {}  # as typed, saved with Save
        self._models: dict[str, list[AIModel]] = {}

        column = QVBoxLayout(self)
        column.setContentsMargins(20, 16, 20, 16)
        column.setSpacing(10)
        column.addWidget(label("An AI can follow your instructions in the chat, and pick the best parts for Auto Edit. Everything else works without one.", "muted", wrap=True))
        self.service = QComboBox()
        self.service.setAccessibleName("AI service")
        for provider in all_providers().values():
            self.service.addItem(provider.name, provider.id)
        self.service.currentIndexChanged.connect(self._show_service)
        column.addWidget(label("Service"))
        column.addWidget(self.service)

        self._url_name = label("Address")
        self.url = QLineEdit()
        self.url.setAccessibleName("Address of the service")
        column.addWidget(self._url_name)
        column.addWidget(self.url)

        self._key_name = label("API key")
        self.key = QLineEdit(echoMode=QLineEdit.EchoMode.Password)
        self.key.setAccessibleName("API key")
        self.key.textEdited.connect(lambda text: self._keys.__setitem__(self._id, text))
        self.show_key = Button(icon_name="eye", tip="Show the key")
        self.show_key.setCheckable(True)
        self.show_key.toggled.connect(lambda on: self.key.setEchoMode(QLineEdit.EchoMode.Normal if on else QLineEdit.EchoMode.Password))
        self.get_key = Button("Get a key", tip="Opens the website of this service")
        self.get_key.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(self._provider.key_page)))
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self.key, 1)
        row.addWidget(self.show_key)
        row.addWidget(self.get_key)
        column.addWidget(self._key_name)
        column.addLayout(row)
        column.addWidget(label("Your key is kept in the password store of Windows, not in your projects.", "hint", wrap=True))

        self.test = Button("Test connection", tip="Checks the key and loads the list of models")
        self.test.clicked.connect(self.begin_test)
        self._result = label(name="muted", wrap=True)
        row = QHBoxLayout()
        row.addWidget(self.test)
        row.addWidget(self._result, 1)
        column.addLayout(row)
        self.notice = Notice()
        column.addWidget(self.notice)

        self.model = QComboBox()
        self.model.setAccessibleName("Model")
        column.addWidget(label("Model"))
        column.addWidget(self.model)

        self.saver = QRadioButton("Saver: one request makes the whole plan")
        self.team = QRadioButton(f"Team: every agent asks the AI itself, so {len(TEAM)} requests")
        self.team.setToolTip("More detail for difficult instructions in the chat")
        self._warn = label(f"Team uses about {len(TEAM)} times as many tokens. The chat shows how many before you send.", "warningText", wrap=True)
        self.team.toggled.connect(lambda on: (self._warn.setVisible(on), self._fit()))
        column.addWidget(label("How the agents use the AI"))
        column.addWidget(self.saver)
        column.addWidget(self.team)
        column.addWidget(self._warn)

        card = QFrame()
        card.setObjectName("card")
        inside = QVBoxLayout(card)
        inside.setContentsMargins(14, 10, 14, 12)
        inside.setSpacing(6)
        self.limit = NumberBox("Limit for every month", 0, 1_000_000_000, 0, " tokens", 100_000)
        self.limit.setFixedWidth(190)
        self.limit.setGroupSeparatorShown(True)
        row = QHBoxLayout()
        row.addWidget(label("Limit for every month"), 1)
        row.addWidget(self.limit)
        inside.addLayout(row)
        self._bar = QProgressBar(textVisible=False, maximum=1000)
        self._used = label(name="hint", wrap=True)
        inside.addWidget(self._bar)
        inside.addWidget(self._used)
        column.addWidget(card)
        column.addWidget(label("When you use the AI, what you write, the words that are said, the words on your titles and graphics, the times of your clips and effects and, if you want, a few small pictures go to this service. Your video, its sound and file names are never sent.", "hint", wrap=True))

        self.save = Button("Save", primary=True)
        self.save.clicked.connect(self.accept)
        cancel = Button("Cancel")
        cancel.clicked.connect(self.reject)
        self.forget = Button("Remove the key")
        self.forget.clicked.connect(self._remove_key)
        row = QHBoxLayout()
        row.addWidget(self.forget)
        row.addStretch()
        row.addWidget(cancel)
        row.addWidget(self.save)
        column.addLayout(row)
        self._load()

    @property
    def _id(self) -> str:
        return self.service.currentData()

    @property
    def _provider(self):
        return all_providers()[self._id]

    def _load(self) -> None:
        saved = self._assistant.settings.get("ai", {})
        self.url.setText(saved.get("url", "") or all_providers()["custom"].base_url)
        self._chosen = {name: AIModel(**model) for name, model in saved.get("models", {}).items()}
        self.service.setCurrentIndex(max(0, self.service.findData(saved.get("provider", ""))))
        (self.team if self._assistant.team else self.saver).setChecked(True)
        self._warn.setVisible(self._assistant.team)
        usage = self._assistant.usage
        self.limit.setValue(usage.limit)
        self.limit.setSpecialValueText("No limit")
        self.limit.valueChanged.connect(self._show_used)
        self._show_service()
        self._show_used()

    def _show_used(self, *_) -> None:
        used, limit = self._assistant.usage.used, self.limit.value()
        self._bar.setVisible(bool(limit))
        self._bar.setValue(min(1000, round(used / limit * 1000)) if limit else 0)
        self._used.setText(f"Used this month: {used:,} tokens. In this project: {self._assistant.project_tokens:,}.")

    def _show_service(self, *_) -> None:
        self._round += 1
        provider = self._provider
        for part in (self._url_name, self.url):
            part.setVisible(provider.has_url)
        self._key_name.setText("API key" if provider.needs_key else "API key, if the service needs one")
        self.get_key.setVisible(bool(provider.key_page))
        if self._id not in self._keys:
            self._keys[self._id] = load_key(self._id)
        self.show_key.setChecked(False)
        self.key.setText(self._keys[self._id])
        self.forget.setVisible(bool(load_key(self._id)))
        self.notice.hide()
        self._result.clear()
        self.test.setEnabled(True)
        self._fill_models()
        self._fit()

    def _fit(self) -> None:
        """As tall as what is in it. Qt's own way stops at two thirds of the screen, and squeezes the rest."""
        self.layout().activate()
        self.resize(self.width(), max(self.layout().heightForWidth(self.width()), self.layout().minimumSize().height()))

    def _fill_models(self) -> None:
        found, chosen = self._models.get(self._id, []), self._chosen.get(self._id)
        if chosen and chosen.id not in [m.id for m in found]:
            found = [chosen, *found]
        self.model.clear()
        for model in found:
            self.model.addItem(model.name or model.id, model)
        self.model.setEnabled(bool(found))
        self.model.setPlaceholderText("Test the connection first")
        ids = [m.id for m in found]
        first = [chosen.id] if chosen else SUGGESTED
        self.model.setCurrentIndex(next((ids.index(i) for i in first if i in ids), 0) if ids else -1)

    # Testing

    def begin_test(self) -> None:
        self._round += 1
        self.notice.hide()
        key = self.key.text().strip()
        if self._provider.needs_key and not key:
            self.notice.show_text("Paste your API key first.")
            return
        self.test.setEnabled(False)
        self._result.setText("Connecting…")
        threading.Thread(target=self._test, args=(self._round, self._provider, key, self.url.text()), daemon=True).start()

    def _test(self, this: int, provider: type, key: str, url: str) -> None:
        try:
            found = provider(key, url if provider.has_url else "").models()
            self._tested.emit(this, found, "" if found else f"{provider.name} works, but it has no models. Add one there first.")
        except AIError as e:
            self._tested.emit(this, None, e.text)
        except Exception as e:
            log.warning("The test of the AI failed: %s", type(e).__name__)
            self._tested.emit(this, None, "This does not look like an AI service that ForgeCut can use.")

    def _show_test(self, this: int, models: list[AIModel] | None, problem: str) -> None:
        if this != self._round:
            return
        self.test.setEnabled(True)
        self._result.setText("" if problem else f"It works. {len(models)} model{'' if len(models) == 1 else 's'}.")
        if problem:
            self.notice.show_text(problem)
        if models:
            if (chosen := self._chosen.get(self._id)) and chosen.id not in [m.id for m in models]:
                del self._chosen[self._id]  # it doesn't exist any more
            self._models[self._id] = models
            self._fill_models()

    # Saving

    def accept(self) -> None:
        model = self.model.currentData()
        if self._provider.needs_key and not self.key.text().strip():
            self.notice.show_text("Paste your API key first, or press Cancel.")
            return
        if model is None:
            self.notice.show_text("Press Test connection, and then choose a model.")
            return
        try:
            save_key(self._id, self.key.text())
        except AIError as e:
            self.notice.show_text(e.text)
            return
        save_choice(self._assistant.settings, self._id, model, self.url.text().strip() if self._provider.has_url else "")
        self._assistant.usage.set_limit(round(self.limit.value()))
        self._assistant.set_team(self.team.isChecked())
        self._assistant.refresh()
        self._round += 1
        super().accept()

    def reject(self) -> None:
        self._round += 1
        super().reject()

    def _remove_key(self) -> None:
        try:
            save_key(self._id, "")
        except AIError as e:
            self.notice.show_text(e.text)
            return
        self._keys[self._id] = ""
        self._assistant.refresh()
        self._show_service()
        self._result.setText("The key is removed.")
