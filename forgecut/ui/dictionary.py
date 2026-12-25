"""Names and words the speech model often gets wrong, and how to write them."""

from PySide6.QtWidgets import QDialog, QDialogButtonBox, QPlainTextEdit, QVBoxLayout, QWidget

from ..core.settings import Settings
from .widgets import label


def read_rules(text: str) -> dict[str, str]:
    """One on each line: wrong = right."""
    rules = {}
    for line in text.splitlines():
        wrong, equals, right = line.partition("=")
        if equals and wrong.strip() and right.strip():
            rules[" ".join(wrong.lower().split())] = " ".join(right.split())
    return rules


class DictionaryWindow(QDialog):
    def __init__(self, settings: Settings, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Names and words")
        self.setMinimumSize(420, 380)
        self._settings = settings
        self.edit = QPlainTextEdit()
        self.edit.setPlaceholderText("forge cut = ForgeCut\nmark angelo = Marc Angelo")
        self.edit.setPlainText("".join(f"{wrong} = {right}\n" for wrong, right in settings.get("dictionary", {}).items()))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)
        column = QVBoxLayout(self)
        column.setContentsMargins(16, 14, 16, 14)
        column.setSpacing(10)
        column.addWidget(label("One on each line: what the subtitles say, then = and what it should be. New subtitles use it.", "muted", wrap=True))
        column.addWidget(self.edit, 1)
        column.addWidget(buttons)

    def accept(self) -> None:
        self._settings.set("dictionary", read_rules(self.edit.toPlainText()))
        super().accept()
