"""Small parts shared by the panels."""

import subprocess
from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QSizePolicy, QVBoxLayout, QWidget

from . import theme
from .icons import icon


MEDIA_TYPE = "application/x-forgecut-media"  # what is dragged from the resources to the timeline or the preview: ids
KIND_TYPE = "application/x-forgecut-kinds"  # and what each of them is


class Button(QPushButton):
    """Space always plays the video, so a focused button is pressed with Enter.
    Clicking a button doesn't take the keyboard away from what the user was doing."""

    def __init__(self, text: str = "", icon_name: str = "", primary: bool = False, tip: str = ""):
        super().__init__(text)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setIconSize(QSize(20, 20))
        if icon_name:
            self.setIcon(icon(icon_name, theme.ON_ACCENT if primary else theme.TEXT))
        if primary:
            self.setProperty("primary", True)
        if not text:
            self.setProperty("flat", True)
            self.setAccessibleName(tip)
        self.setToolTip(tip)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
        else:
            super().keyPressEvent(event)


class Panel(QFrame):
    def __init__(self):
        super().__init__()
        self.setObjectName("panel")
        self.body = QVBoxLayout(self)
        self.body.setContentsMargins(12, 10, 12, 12)
        self.body.setSpacing(8)


def label(text: str = "", name: str = "", wrap: bool = False) -> QLabel:
    made = QLabel(text)
    made.setTextFormat(Qt.TextFormat.PlainText)  # file names may contain < and &
    if name:
        made.setObjectName(name)
    made.setWordWrap(wrap)
    return made


def dragged(event) -> list[str]:
    """The ids of what is dragged from the resources."""
    return bytes(event.mimeData().data(MEDIA_TYPE)).decode().split()


def dragged_kinds(event, media: dict) -> set[str]:
    """What it is: the kinds of `MediaItem`, and "clips", "layers" or "note" for what the user kept."""
    told = bytes(event.mimeData().data(KIND_TYPE)).decode().split()
    return set(told) or {media[i].kind for i in dragged(event) if i in media}


class OneLine(QLabel):
    """Text that ends in "…" when there is no room, with the full text as a tooltip."""

    def __init__(self, name: str = "", cut: Qt.TextElideMode = Qt.TextElideMode.ElideMiddle):
        super().__init__()
        self._cut = cut
        self.setObjectName(name)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)

    def setText(self, text: str) -> None:
        super().setText(text)
        self.setToolTip(text)

    def paintEvent(self, _event):
        painter = QPainter(self)
        text = self.fontMetrics().elidedText(self.text(), self._cut, self.width())
        painter.setPen(self.palette().color(self.foregroundRole()))
        painter.drawText(self.rect(), Qt.AlignmentFlag.AlignVCenter, text)


class Empty(QWidget):
    """What a panel shows when there is nothing in it yet."""

    def __init__(self, icon_name: str, title: str, text: str, button: QPushButton | None = None):
        super().__init__()
        picture = QLabel()
        picture.setPixmap(icon(icon_name, theme.MUTED).pixmap(QSize(32, 32)))
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.setSpacing(6)
        layout.addStretch()
        self._text = label(text, "emptyText", wrap=True)
        for part in (picture, label(title, "emptyTitle", wrap=True), self._text):
            part.setAlignment(Qt.AlignmentFlag.AlignCenter)
            layout.addWidget(part)
        if button:
            layout.addSpacing(8)
            layout.addWidget(button, alignment=Qt.AlignmentFlag.AlignCenter)
        layout.addStretch()

    def set_text(self, text: str) -> None:
        self._text.setText(text)


class Notice(QFrame):
    """A message that stays until the user closes it, near the thing it is about."""

    shown = Signal()

    def __init__(self):
        super().__init__()
        self.setObjectName("notice")
        self._text = label(wrap=True)
        close = Button(icon_name="close", tip="Dismiss")
        close.clicked.connect(self.hide)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 6, 4, 6)
        layout.addWidget(self._text, 1)
        layout.addWidget(close, 0, Qt.AlignmentFlag.AlignTop)
        self.hide()

    def show_text(self, text: str) -> None:
        self._text.setText(text)
        self.show()
        self.shown.emit()

    def text(self) -> str:
        return self._text.text()


def show_in_folder(file: Path) -> None:
    # Explorer has its own rules for quotes, so this one is written out by hand.
    subprocess.Popen(f'explorer /select,"{file}"')


def clock(seconds: float) -> str:
    """1:02:03.45, or 2:03.45 when under an hour."""
    hundredths = max(0, int(seconds * 100 + 1e-6))
    rest, hundredths = divmod(hundredths, 100)
    minutes, secs = divmod(rest, 60)
    hours, minutes = divmod(minutes, 60)
    head = f"{hours}:{minutes:02}" if hours else f"{minutes}"
    return f"{head}:{secs:02}.{hundredths:02}"


def file_size(count: int) -> str:
    size = float(count)
    for unit in ("bytes", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            break
        size /= 1024
    return f"{size:.0f} {unit}" if unit in ("bytes", "KB") else f"{size:.1f} {unit}"
