"""The top of every page of the Inspector."""

from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from ..plan.describe import MAKERS
from .commands import Commands
from .widgets import Button, label


class Page(QWidget):
    """The top of every page: what is selected, who made it and why, and the buttons for every kind of edit."""

    def __init__(self, commands: Commands):
        super().__init__()
        self._do, self.ids = commands, ()
        self.title = label(name="panelTitle", wrap=True)
        self.about = label(name="hint", wrap=True)
        self.on = Button("Turn off", tip="Take it out for now, without losing it")
        self.locked = Button("Lock", tip="Locked edits are never changed by the AI or by Auto Edit")
        for button in (self.on, self.locked):
            button.setProperty("segment", True)
        self.on.clicked.connect(lambda: commands.turn(self.ids, not self._is_on))
        self.locked.clicked.connect(lambda: commands.lock(self.ids, not self._is_locked))
        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        buttons.addWidget(self.on, 1)
        buttons.addWidget(self.locked, 1)
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(4, 10, 6, 6)
        self.column.setSpacing(12)
        head = QVBoxLayout()
        head.setSpacing(3)
        head.addWidget(self.title)
        head.addWidget(self.about)
        self.column.addLayout(head)
        self.column.addLayout(buttons)

    def show_head(self, edits: list, title: str, about: str = "") -> None:
        self.ids = tuple(e.id for e in edits)
        first = edits[0]
        made = {"Auto": "Made by Auto Edit", "AI": "Made by the AI", "Manual": ""}[MAKERS[first.made_by]]
        self.title.setText(title)
        text = " · ".join(part for part in (about, made, first.reason) if part)
        self.about.setText(text)
        self.about.setVisible(bool(text))
        self._is_on, self._is_locked = first.enabled, all(e.locked for e in edits)
        self.on.setText("Turn off" if self._is_on else "Turn on")
        self.locked.setText("Unlock" if self._is_locked else "Lock")
