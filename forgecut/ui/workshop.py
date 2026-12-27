"""What the windows of the coding edit and the documentary share: the choices on the left, a page at a time,
the picture in the middle, and what was made on the right."""

from pathlib import Path

from PySide6.QtCore import QMimeData, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import QButtonGroup, QComboBox, QDialog, QFrame, QHBoxLayout, QLabel, QPlainTextEdit, QProgressBar, QScrollArea, QStackedWidget, QVBoxLayout, QWidget

from ..playback.player import EditPlayer
from . import theme
from .icons import icon
from .subtitles import Choice, Slide
from .widgets import Button, Notice, OneLine, clock, label

SWATCH = QSize(44, 16)


def beside(*parts, stretch: tuple[int, ...] = (0,)) -> QHBoxLayout:
    made = QHBoxLayout()
    made.setSpacing(6)
    for number, part in enumerate(parts):
        made.addWidget(part, 1 if number in stretch else 0)
    return made


def card(title: str, *parts, column: QVBoxLayout | None = None, grows: QWidget | None = None) -> QFrame:
    """With `grows`, this part takes the rest of the page."""
    made = QFrame()
    made.setObjectName("card")
    inside = QVBoxLayout(made)
    inside.setContentsMargins(12, 9, 12, 12)
    inside.setSpacing(8)
    if title:
        inside.addWidget(label(title, "cardTitle"))
    for part in parts:
        inside.addWidget(part, 1 if part is grows else 0) if isinstance(part, QWidget) else inside.addLayout(part)
    if column is not None:
        column.addWidget(made, 1 if grows else 0)
    return made


def swatch(ground: str, colors: tuple[str, ...]) -> QIcon:
    """Small dots of the colors on their ground, for a list."""
    picture = QPixmap(SWATCH * 3)
    picture.fill(Qt.GlobalColor.transparent)
    painter = QPainter(picture)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.scale(3, 3)
    painter.setPen(QPen(QColor(theme.BORDER_STRONG), 1))
    painter.setBrush(QColor(ground))
    painter.drawRoundedRect(QRectF(0.5, 0.5, SWATCH.width() - 1, SWATCH.height() - 1), 4, 4)
    painter.setPen(Qt.PenStyle.NoPen)
    for number, color in enumerate(colors):
        painter.setBrush(QColor(color))
        painter.drawEllipse(QPointF(SWATCH.width() * (number + 1) / (len(colors) + 1), SWATCH.height() / 2), 3.6, 3.6)
    painter.end()
    return QIcon(picture)


def file_in(source: QMimeData) -> Path | None:
    return next((Path(url.toLocalFile()) for url in source.urls() if url.isLocalFile()), None) if source.hasUrls() else None


class Paper(QPlainTextEdit):
    """Text only. A file that is pasted or dropped here is opened."""

    files = Signal(object)  # Path

    def insertFromMimeData(self, source: QMimeData) -> None:
        if path := file_in(source):
            self.files.emit(path)
        else:
            self.insertPlainText(source.text())

    def canInsertFromMimeData(self, source: QMimeData) -> bool:
        return source.hasText() or file_in(source) is not None


class Pages(QWidget):
    """Buttons in a row, and the page of the one that is pressed. A page scrolls only when the window is too low for it."""

    def __init__(self, name: str):
        super().__init__()
        self.setAccessibleName(name)
        self._keys: list[str] = []
        self.buttons = QButtonGroup(self)
        self._row = QHBoxLayout()
        self._row.setSpacing(4)
        self.stack = QStackedWidget()
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(10)
        column.addLayout(self._row)
        column.addWidget(self.stack, 1)
        self.buttons.idToggled.connect(lambda number, on: self.stack.setCurrentIndex(number) if on else None)

    def add(self, key: str, text: str, icon_name: str, tip: str) -> QVBoxLayout:
        """Gives the column of the new page."""
        button = Button(text, icon_name, tip=tip)
        button.setCheckable(True)
        button.setProperty("page", True)
        button.setIconSize(QSize(17, 17))
        self._row.addWidget(button, 1)
        inside = QWidget()
        column = QVBoxLayout(inside)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(10)
        scroll = QScrollArea(widgetResizable=True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        scroll.setWidget(inside)
        bar = scroll.verticalScrollBar()
        bar.rangeChanged.connect(lambda _, most: column.setContentsMargins(0, 0, 8 if most > 0 else 0, 0))
        self.stack.addWidget(scroll)
        self._keys.append(key)
        self.buttons.addButton(button, len(self._keys) - 1)
        if len(self._keys) == 1:
            button.setChecked(True)
        return column

    @property
    def page(self) -> str:
        return self._keys[self.stack.currentIndex()]

    def show_page(self, key: str) -> None:
        self.buttons.button(self._keys.index(key)).setChecked(True)


class Stage(QWidget):
    """Where it plays. Before there is something, it says what to do first."""

    clicked = Signal()
    resized = Signal()

    ROUND = 8

    def __init__(self):
        super().__init__()
        self.setMinimumSize(300, 300)
        self._image, self.text = QImage(), ""
        self._picture, self.title, self._about = QLabel(), label("", "emptyTitle", wrap=True), label("", "emptyText", wrap=True)
        self.go = Button(primary=True)  # the first step
        self.go.setProperty("flat", False)
        self._first = QWidget()
        column = QVBoxLayout(self._first)
        column.setContentsMargins(28, 20, 28, 20)
        column.setSpacing(6)
        column.addStretch()
        for part in (self._picture, self.title, self._about):
            part.setAlignment(Qt.AlignmentFlag.AlignCenter)
            column.addWidget(part)
        column.addSpacing(10)
        column.addWidget(self.go, 0, Qt.AlignmentFlag.AlignCenter)
        column.addStretch()
        whole = QVBoxLayout(self)
        whole.setContentsMargins(0, 0, 0, 0)
        whole.addWidget(self._first)
        self._first.hide()
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def show_picture(self, image: QImage) -> None:
        self._image = image
        self.update()

    def say(self, text: str, title: str = "", icon_name: str = "", button: str = "") -> None:
        """Instead of a picture. Without a text, the picture is shown."""
        self.text = text
        self._about.setText(text)
        self.title.setText(title)
        self.title.setVisible(bool(title))
        self._picture.setVisible(bool(icon_name))
        if icon_name:
            self._picture.setPixmap(icon(icon_name, theme.MUTED).pixmap(QSize(36, 36)))
        self.go.setText(button)
        self.go.setVisible(bool(button))
        self._first.setVisible(bool(text))
        self.setCursor(Qt.CursorShape.ArrowCursor if text else Qt.CursorShape.PointingHandCursor)
        self.update()

    def room(self, wide: int, high: int) -> QSize:
        """How large a picture of this shape is here, in real pixels."""
        return QSize(wide, high).scaled(self.size() * self.devicePixelRatioF(), Qt.AspectRatioMode.KeepAspectRatio)

    def mousePressEvent(self, _event):
        if not self.text:
            self.clicked.emit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.resized.emit()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.Antialiasing)
        if self.text:  # files can be dropped here
            painter.setPen(QPen(QColor(theme.BORDER), 1.5, Qt.PenStyle.DashLine))
            painter.setBrush(QColor(theme.PANEL))
            painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), self.ROUND, self.ROUND)
        elif not self._image.isNull():
            size = self._image.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio)
            box = QRectF(0, 0, size.width(), size.height())
            box.moveCenter(QRectF(self.rect()).center())
            shape = QPainterPath()
            shape.addRoundedRect(box, self.ROUND, self.ROUND)
            painter.setClipPath(shape)
            painter.drawImage(box, self._image)


class Workshop(QDialog):
    """`make_*` build the parts, in any order, and `put_together` puts them into the window.
    What is made is in `self.now`, which is None before there is something."""

    LEFT, RIGHT = (350, 430), (290, 430)  # the least and the most that they are wide

    def __init__(self, title: str, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle(title)
        self.setAcceptDrops(True)
        self.notice = Notice()
        self.pages = Pages("Choices")
        self.player = EditPlayer(self)
        self.player.picture.connect(lambda image: self.stage.show_picture(image))
        self.player.moved.connect(self._moved)
        self.player.playing_changed.connect(lambda on: self.play.setIcon(icon("pause" if on else "play")))
        self._later = QTimer(self, singleShot=True)  # while something is typed or moved

    now = None

    def make_left(self, *footer: QWidget) -> QWidget:
        """The pages. Below them, and always seen: what is going on, and the button that begins it."""
        self._step = OneLine("muted")
        self._bar = QProgressBar(maximum=1000, textVisible=False)
        self.stop = Button("Cancel")
        self.stop.clicked.connect(self._cancel)
        self._busy = QFrame()
        self._busy.setObjectName("card")
        busy = QVBoxLayout(self._busy)
        busy.setContentsMargins(12, 8, 8, 8)
        busy.setSpacing(4)
        texts = QVBoxLayout()
        texts.setSpacing(6)
        texts.addWidget(self._step)
        texts.addWidget(self._bar)
        line = QHBoxLayout()
        line.setSpacing(10)
        line.addLayout(texts, 1)
        line.addWidget(self.stop)
        busy.addLayout(line)
        self._busy.hide()
        left = QWidget()
        left.setMinimumWidth(self.LEFT[0])
        left.setMaximumWidth(self.LEFT[1])
        column = QVBoxLayout(left)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(10)
        column.addWidget(self.pages, 1)
        for part in (self.notice, self._busy, *footer):
            column.addWidget(part)
        return left

    def make_middle(self, name: str, more: str) -> QWidget:
        self.stage = Stage()
        self.stage.setAccessibleName(name)
        self.stage.clicked.connect(self.toggle)
        self.stage.resized.connect(self._fit_picture)
        self.play = Button(icon_name="play", tip="Play or pause")
        self.play.clicked.connect(self.toggle)
        self.place = Slide(f"Place in {name[0].lower()}{name[1:]}", 0, 1000)
        self.place.sliderMoved.connect(lambda value: self.player.seek(value / 1000 * self.player.length))
        self.time = label("0:00 / 0:00", "muted")
        self.before = Button(icon_name="back", tip="The version before")
        self.before.clicked.connect(lambda: self._go_to(self.at - 1))
        self.after = Button(icon_name="next", tip="The next version")
        self.after.clicked.connect(lambda: self._go_to(self.at + 1))
        self._count = label("", "muted")
        self.more = Button("Make another one", "dice", tip=more)
        self.more.clicked.connect(self.another)
        self._controls = QWidget()
        column = QVBoxLayout(self._controls)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        column.addLayout(beside(self.play, self.place, self.time, stretch=(1,)))
        versions = beside(self.before, self._count, self.after, self.more, stretch=())
        versions.insertStretch(3, 1)
        column.addLayout(versions)
        middle = QWidget()
        column = QVBoxLayout(middle)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        column.addWidget(self.stage, 1)
        column.addWidget(self._controls)
        return middle

    def make_right(self, title: str, rows: QWidget, one: QWidget, pick: str) -> QWidget:
        """`rows` is the list of what was made, and `one` changes the row that is chosen."""
        self._side = QFrame()
        self._side.setObjectName("panel")
        self._side.setMinimumWidth(self.RIGHT[0])
        self._side.setMaximumWidth(self.RIGHT[1])
        self._pick = label(pick, "hint", wrap=True)
        self._pick.setContentsMargins(6, 0, 6, 4)
        self._many = label("", "muted")
        top = beside(label(title, "panelTitle"), self._many, stretch=(0,))
        top.setContentsMargins(6, 0, 6, 0)
        column = QVBoxLayout(self._side)
        column.setContentsMargins(8, 10, 8, 8)
        column.setSpacing(7)
        column.addLayout(top)
        column.addWidget(rows, 1)
        column.addWidget(one)
        column.addWidget(self._pick)
        return self._side

    def make_bottom(self, about: str) -> QHBoxLayout:
        self.places = Choice("Where it goes")
        self._where = label("Put it", "muted")
        self.use = Button("Put it on the timeline", "timeline", primary=True, tip="Every part of it becomes a layer that you can change")
        self.use.clicked.connect(self._use)
        close = Button("Close")
        close.clicked.connect(self.reject)
        self._about = label(about, "hint")
        made = beside(self._about, self._where, self.places, close, self.use, stretch=())
        made.setSpacing(8)
        made.insertStretch(1, 1)
        return made

    def put_together(self, left: QWidget, middle: QWidget, right: QWidget, bottom: QHBoxLayout) -> None:
        self._sides = QHBoxLayout()
        self._sides.setSpacing(14)
        for part, share in ((left, 5), (middle, 6), (right, 5)):
            self._sides.addWidget(part, share)
        column = QVBoxLayout(self)
        column.setContentsMargins(16, 14, 16, 14)
        column.setSpacing(12)
        column.addLayout(self._sides, 1)
        column.addLayout(bottom)
        for box in self.findChildren(QComboBox):  # long names don't make the window wider
            box.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
            box.setMinimumContentsLength(16 if box is self.places else 7)
        for button in self.findChildren(Button):  # Enter in a line of text presses no button
            button.setAutoDefault(False)

    def open_as(self, wide: int, high: int) -> None:
        room = self.screen().availableGeometry() if self.screen() else None
        self.resize(min(wide, room.width() - 40) if room else wide, min(high, room.height() - 60) if room else high)
        self.open()

    # What it shows

    def _show_there(self, there: bool, many: int = 0) -> None:
        """The list, and what plays it, come when there is something."""
        count = len(self.versions)
        self._side.setVisible(there)
        self._controls.setVisible(there)
        self._many.setText(str(many) if many else "")
        self._count.setText(f"Version {self.at + 1} of {count}" if count > 1 else "")
        for button, on in ((self.before, self.at > 0), (self.after, self.at < count - 1)):
            button.setVisible(count > 1)
            button.setEnabled(on)

    def _show_places(self, on: bool) -> None:
        for part in (self._where, self.places):
            part.setVisible(on)

    def _fit_picture(self) -> None:
        if scene := self.player.scene:
            wide = scene.shape.width > 1.2 * scene.shape.height
            self._sides.setStretch(1, 12 if wide else 6)
            size = self.stage.room(scene.shape.width, scene.shape.height)
            self.player.set_size(max(2, size.width()), max(2, size.height()))

    def _moved(self, seconds: float) -> None:
        long = self.player.length
        self.time.setText(f"{clock(seconds)[:-3]} / {clock(long)[:-3]}")
        if not self.place.isSliderDown():
            self.place.setValue(round(seconds / long * 1000) if long else 0)

    def toggle(self) -> None:
        if self.now:
            self.player.pause() if self.player.playing else self.player.play()

    # Files that are dropped

    def dragEnterEvent(self, event) -> None:
        if file_in(event.mimeData()):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        if path := file_in(event.mimeData()):
            event.acceptProposedAction()
            self.take_path(path)

    def text_of(self, path: Path, longest: int) -> str | None:
        """Of a text file. It says so when it can't be read."""
        try:
            return path.read_text(encoding="utf-8-sig", errors="replace")[: longest + 1]
        except OSError:
            self.notice.show_text("This file can't be read.")
            return None
