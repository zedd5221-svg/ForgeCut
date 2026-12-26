"""Templates of the documentary: choosing one, saving your own, bringing one in and sharing it."""

import logging
import queue
import threading
from pathlib import Path

from PySide6.QtCore import QObject, QRectF, QSize, QStandardPaths, Qt, Signal
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath
from PySide6.QtWidgets import QAbstractButton, QButtonGroup, QCheckBox, QDialog, QFileDialog, QGridLayout, QHBoxLayout, QScrollArea, QVBoxLayout, QWidget

from ..documentary.director import KINDS
from ..documentary.sample import card
from ..documentary.template import SUFFIX, Template, TemplateError, all_templates, bring, delete_own, is_own, write
from . import theme
from .icons import icon
from .widgets import Button, Notice, label

log = logging.getLogger(__name__)
FREE = Template(name="Left to chance", about="Other colors and pages every time you make one")
FILES = f"Templates of documentaries (*{SUFFIX})"
WIDE, HIGH = 480, 270


class Pictures(QObject):
    """The pictures of the cards, drawn in the background and kept."""

    ready = Signal(str)  # key

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self._known: dict[str, QImage | None] = {}
        self._wanted: queue.SimpleQueue = queue.SimpleQueue()
        self._thread: threading.Thread | None = None

    @staticmethod
    def key(template: Template) -> str:
        return template.model_dump_json(exclude={"name", "about"})

    def of(self, template: Template) -> QImage | None:
        """None until it is drawn. `ready` tells when."""
        key = self.key(template)
        if key not in self._known:
            self._known[key] = None
            self._wanted.put((key, template))
            if self._thread is None or not self._thread.is_alive():
                self._thread = threading.Thread(target=self._draw, daemon=True, name="templates")
                self._thread.start()
        return self._known[key]

    def _draw(self) -> None:
        while True:
            try:
                key, template = self._wanted.get(timeout=2)
            except queue.Empty:
                return
            try:
                picture = card(template, WIDE, HIGH)
            except Exception:  # noqa: BLE001 - a card without a picture can still be used
                log.exception("The template %s can't be drawn", template.name)
                continue
            self._known[key] = QImage(picture.tobytes(), WIDE, HIGH, WIDE * 3, QImage.Format.Format_BGR888).copy()
            try:
                self.ready.emit(key)
            except RuntimeError:  # the window is gone
                return


def paint_picture(painter: QPainter, box: QRectF, image: QImage | None, round_: float = 5) -> None:
    painter.save()
    shape = QPainterPath()
    shape.addRoundedRect(box, round_, round_)
    painter.setClipPath(shape)
    painter.fillRect(box, QColor(theme.STAGE))
    if image is not None:
        painter.drawImage(box, image)
    painter.restore()


class TemplateCard(QAbstractButton):
    opened = Signal()  # double click

    def __init__(self, template: Template, pictures: Pictures):
        super().__init__()
        self.template, self._pictures = template, pictures
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setAccessibleName(f"{template.name}: {template.about}")
        self.setToolTip(template.about)

    def sizeHint(self) -> QSize:
        return QSize(238, 134 + 76)

    minimumSizeHint = sizeHint

    def mouseDoubleClickEvent(self, _event):
        self.opened.emit()

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self.click()
            self.opened.emit()
        else:
            super().keyPressEvent(event)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        painter.setPen(QColor(theme.ACCENT if self.isChecked() or self.hasFocus() else theme.BORDER))
        painter.setBrush(QColor(theme.ACCENT_SOFT if self.isChecked() else theme.HOVER if self.underMouse() else theme.RAISED))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 8, 8)
        box = QRectF(5, 5, self.width() - 10, (self.width() - 10) * HIGH / WIDE)
        paint_picture(painter, box, self._pictures.of(self.template))
        font = QFont(self.font())
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor(theme.TEXT))
        top = box.bottom() + 6
        painter.drawText(QRectF(10, top, self.width() - 20, 20), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, painter.fontMetrics().elidedText(self.template.name, Qt.TextElideMode.ElideRight, self.width() - 20))
        small = QFont(self.font())
        small.setPixelSize(theme.SMALL)
        painter.setFont(small)
        painter.setPen(QColor(theme.MUTED))
        painter.drawText(QRectF(10, top + 21, self.width() - 20, self.height() - top - 25), Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, self.template.about)


class Thumb(QWidget):
    """The picture of the template that is used."""

    def __init__(self, pictures: Pictures):
        super().__init__()
        self._pictures, self._template = pictures, FREE
        self.setFixedSize(128, 72)
        pictures.ready.connect(lambda _: self.update())

    def show_template(self, template: Template) -> None:
        self._template = template
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        paint_picture(painter, QRectF(self.rect()), self._pictures.of(self._template))


class Kinds(QWidget):
    """Which scenes come more often, and which never. A click goes to the next of the three."""

    changed = Signal(tuple, tuple)

    def __init__(self):
        super().__init__()
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        grid.setSpacing(5)
        self.often: set[str] = set()
        self.never: set[str] = set()
        self.buttons: dict[str, Button] = {}
        for number, kind in enumerate(k for k in KINDS if k != "speaker"):
            button = Button(KINDS[kind])
            button.setIconSize(QSize(14, 14))
            button.clicked.connect(lambda _=False, k=kind: self._next(k))
            self.buttons[kind] = button
            grid.addWidget(button, number // 2, number % 2)
        self.show_kinds((), ())

    def show_kinds(self, often, never) -> None:
        self.often, self.never = set(often), set(never)
        for kind, button in self.buttons.items():
            state = "More often" if kind in self.often else "Never" if kind in self.never else "Now and then"
            button.setIcon(icon(*(("star_full", theme.ACCENT) if kind in self.often else ("close", theme.DANGER) if kind in self.never else ("dot", theme.MUTED))))
            button.setToolTip(f"{state}. Click to change it")
            button.setAccessibleName(f"{KINDS[kind]}: {state}")

    def _next(self, kind: str) -> None:
        if kind in self.often:
            self.often.discard(kind)
            self.never.add(kind)
        elif kind in self.never:
            self.never.discard(kind)
        else:
            self.often.add(kind)
        self.show_kinds(self.often, self.never)
        self.changed.emit(*(tuple(k for k in KINDS if k in some) for some in (self.often, self.never)))


class TemplateGallery(QDialog):
    chosen = Signal(object, bool)  # Template, whether its example text is wanted

    def __init__(self, pictures: Pictures, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("Templates")
        self.setAcceptDrops(True)
        self._pictures = pictures
        self.cards: dict[str, TemplateCard] = {}
        self._group = QButtonGroup(self)
        self._group.buttonClicked.connect(lambda _: self._show_buttons())
        pictures.ready.connect(lambda _: [one.update() for one in self.cards.values()])
        inside = QWidget()
        self._grid = QGridLayout(inside)
        self._grid.setContentsMargins(0, 0, 6, 0)
        self._grid.setSpacing(10)
        self._scroll = QScrollArea(widgetResizable=True)
        self._scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self._scroll.setWidget(inside)
        self.notice = Notice()
        self.with_text = QCheckBox("With its example text")
        self.with_text.setToolTip("The text shows what this template is good at. Then change it to yours")
        self.bring = Button("Add from a file…", "folder", tip="A template that someone gave you. You can also drop it here")
        self.bring.clicked.connect(self._choose_file)
        self.share = Button("Save as a file…", "export", tip="One small file that others can add to their ForgeCut. Its example text goes with it")
        self.share.clicked.connect(self._save_file)
        self.remove = Button("Delete", "trash", tip="Deletes this template of yours. Your videos stay as they are")
        self.remove.clicked.connect(self._delete)
        close = Button("Close")
        close.clicked.connect(self.reject)
        self.use = Button("Use this template", "check", primary=True)
        self.use.clicked.connect(self._use)
        row = QHBoxLayout()
        row.setSpacing(8)
        for part in (self.bring, self.share, self.remove):
            row.addWidget(part)
        row.addStretch()
        for part in (self.with_text, close, self.use):
            row.addWidget(part)
        column = QVBoxLayout(self)
        column.setContentsMargins(18, 14, 18, 16)
        column.setSpacing(10)
        column.addWidget(label("A template decides the colors, letters, scenes, music and voice. You can change all of it afterwards, and save it as your own.", "muted", wrap=True))
        column.addWidget(self.notice)
        column.addWidget(self._scroll, 1)
        column.addLayout(row)
        for button in self.findChildren(Button):  # Enter presses the one that has the focus, and no other
            button.setAutoDefault(False)

    def open_for(self, template_id: str, wants_text: bool) -> None:
        self.notice.hide()
        self.with_text.setChecked(wants_text)
        room = self.screen().availableGeometry() if self.screen() else None
        self.resize(min(1040, room.width() - 60) if room else 1040, min(780, room.height() - 80) if room else 780)
        self._load(template_id)
        self.open()
        self.cards[self.now.id].setFocus()
        self._scroll.ensureWidgetVisible(self.cards[self.now.id])

    @property
    def now(self) -> Template:
        return next((c.template for c in self.cards.values() if c.isChecked()), FREE)

    def _load(self, chosen: str) -> None:
        for old in self.cards.values():
            self._group.removeButton(old)
            self._grid.removeWidget(old)
            old.setParent(None)
        self.cards = {}
        for number, template in enumerate((FREE, *all_templates())):
            one = TemplateCard(template, self._pictures)
            one.opened.connect(self._use)
            self._group.addButton(one)
            self._grid.addWidget(one, number // 4, number % 4)
            self.cards[template.id] = one
        for row in range(self._grid.rowCount()):
            self._grid.setRowStretch(row, 0)
        self._grid.setRowStretch(len(self.cards) // 4 + 1, 1)
        now = self.cards.get(chosen, self.cards[FREE.id])
        now.setChecked(True)
        self._show_buttons()

    def _show_buttons(self) -> None:
        now = self.now
        self.share.setEnabled(now.id != FREE.id)
        self.remove.setVisible(is_own(now.id))
        self.with_text.setEnabled(bool(now.text))

    def _use(self) -> None:
        now = self.now
        self.accept()
        self.chosen.emit(now, self.with_text.isChecked() and bool(now.text))

    # Files of others, and for others

    def dragEnterEvent(self, event) -> None:
        if any(url.toLocalFile().lower().endswith(SUFFIX) for url in event.mimeData().urls()):
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        if path := next((url.toLocalFile() for url in event.mimeData().urls() if url.toLocalFile().lower().endswith(SUFFIX)), ""):
            event.acceptProposedAction()
            self.take(Path(path))

    def _choose_file(self) -> None:
        path, _ = QFileDialog.getOpenFileName(self, "Add a template", QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DownloadLocation), FILES)
        if path:
            self.take(Path(path))

    def take(self, path: Path) -> None:
        self.notice.hide()
        try:
            template = bring(path)
        except TemplateError as e:
            self.notice.show_text(str(e))
            return
        self._load(template.id)
        self._scroll.ensureWidgetVisible(self.cards[template.id])

    def _save_file(self) -> None:
        now = self.now
        name = "".join(c for c in now.name if c.isalnum() or c in " -_").strip() or "Template"
        start = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)) / f"{name}{SUFFIX}"
        path, _ = QFileDialog.getSaveFileName(self, "Save the template as a file", str(start), FILES)
        if path:
            self.notice.hide()
            try:
                write(now, Path(path))
            except TemplateError as e:
                self.notice.show_text(str(e))
                return
            self.notice.show_text(f"Saved as {Path(path).name}. Others add it here, with “Add from a file”.")

    def _delete(self) -> None:
        delete_own(self.now.id)
        self._load(FREE.id)
