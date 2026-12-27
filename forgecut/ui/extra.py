"""What the windows of the Extras menu have in common: work in the background, and a picture that fits its place."""

import logging
import threading
from collections.abc import Callable

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath
from PySide6.QtWidgets import QDialog, QHBoxLayout, QScrollArea, QVBoxLayout, QWidget

from . import theme
from .widgets import Button, label

log = logging.getLogger(__name__)
WRONG = "Something went wrong. The log has details (Help > Open log folder)."


class Extra(QDialog):
    """`run` does slow work in a thread. Its result is thrown away when other work was started since, or the window was closed."""

    _came = Signal(int, object, object, str)  # number of the work, what to do with the result, the result, problem
    _moved = Signal(int, float)

    def __init__(self, title: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self._work = 0
        self._came.connect(self._arrived)
        self._moved.connect(lambda number, done: self.show_progress(done) if number == self._work else None)

    def run(self, work: Callable, then: Callable, plain: tuple[type[Exception], ...] = ()) -> None:
        """`work` gets a function for its progress, and one that tells whether it should stop. `then` gets its result, or None and the problem.
        The messages of the errors in `plain` are written for the user."""
        self._work += 1
        this = self._work

        def go() -> None:
            result, problem = None, ""
            try:
                result = work(lambda done: self._moved.emit(this, done), lambda: this != self._work)
            except plain as e:
                problem = str(e)
            except RuntimeError as e:  # the window is gone, or something really is wrong
                log.warning("Stopped: %s", e)
                problem = WRONG
            except Exception:
                log.exception("%s could not finish", self.objectName() or "A window")
                problem = WRONG
            try:
                self._came.emit(this, then, result, problem)
            except RuntimeError:
                pass

        threading.Thread(target=go, daemon=True, name="extra").start()

    def _arrived(self, number: int, then: Callable, result, problem: str) -> None:
        if number == self._work:
            then(result, problem)

    def show_progress(self, done: float) -> None:
        pass

    def forget_work(self) -> None:
        """What is being done doesn't matter any more."""
        self._work += 1

    def reject(self) -> None:
        self.forget_work()
        super().reject()

    def fit(self, wide: int, high: int) -> None:
        """This large, or as large as the screen allows."""
        room = self.screen().availableGeometry() if self.screen() else None
        self.resize(min(wide, room.width() - 60) if room else wide, min(high, room.height() - 80) if room else high)

    def tidy(self) -> None:
        """Enter presses the button that has the focus, and no other."""
        for button in self.findChildren(Button):
            button.setAutoDefault(False)


class Shown(QWidget):
    """A picture, as large as there is room."""

    clicked = Signal()

    def __init__(self, name: str, least: QSize = QSize(240, 160), round_: float = 6):
        super().__init__()
        self._image, self._text, self._round = QImage(), "", round_
        self.setMinimumSize(least)
        self.setAccessibleName(name)

    def show_picture(self, image: QImage | None, text: str = "") -> None:
        """`text` is there while there is no picture."""
        self._image, self._text = image if image is not None else QImage(), text
        self.update()

    @property
    def image(self) -> QImage:
        return self._image

    def place(self) -> QRectF:
        """Where the picture is."""
        if self._image.isNull():
            return QRectF(self.rect())
        size = self._image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
        return QRectF(QPointF((self.width() - size.width()) / 2, (self.height() - size.height()) / 2), size.toSizeF())

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.clicked.emit()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        shape = QPainterPath()
        shape.addRoundedRect(self.place(), self._round, self._round)
        painter.fillPath(shape, QColor(theme.STAGE))
        if self._image.isNull():
            painter.setPen(QColor(theme.MUTED))
            painter.drawText(self.rect().adjusted(12, 12, -12, -12), Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextWordWrap, self._text)
            return
        painter.setClipPath(shape)
        painter.drawImage(self.place(), self._image)


def scrolled(inside: QWidget) -> QScrollArea:
    area = QScrollArea(widgetResizable=True)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    area.setWidget(inside)
    return area


def line_of(*parts, space: int = 8) -> QHBoxLayout:
    """Beside each other. None is the empty room between them."""
    row = QHBoxLayout()
    row.setSpacing(space)
    for part in parts:
        if part is None:
            row.addStretch()
        elif isinstance(part, str):
            row.addWidget(label(part, "muted"))
        elif isinstance(part, tuple):
            row.addWidget(*part)
        elif isinstance(part, QWidget):
            row.addWidget(part)
        else:
            row.addLayout(part)
    return row


def column_of(owner: QWidget, *parts, space: int = 10, edge: tuple[int, int, int, int] = (18, 14, 18, 16)) -> QVBoxLayout:
    column = QVBoxLayout(owner)
    column.setContentsMargins(*edge)
    column.setSpacing(space)
    for part in parts:
        stretch = 0
        if isinstance(part, tuple):
            part, stretch = part
        if part is None:
            column.addStretch()
        elif isinstance(part, QWidget):
            column.addWidget(part, stretch)
        else:
            column.addLayout(part, stretch)
    return column
