"""Style templates: how an edit looks and sounds, saved for other videos."""

from pathlib import Path

from PySide6.QtCore import QRectF, QSize, QStandardPaths, Qt, Signal
from PySide6.QtGui import QColor, QFont, QPainter
from PySide6.QtWidgets import QAbstractButton, QButtonGroup, QFileDialog, QGridLayout, QLineEdit, QStackedWidget, QWidget

from ..core.shelf import ShelfError
from ..extras.style import STYLES, Style, told
from ..genres.sample import HIGH, WIDE, still
from ..render.colors import Grader
from . import theme
from .effects import as_image
from .extra import Extra, column_of, line_of, scrolled
from .templates import paint_picture
from .widgets import Button, Empty, Notice, label

SUFFIX = ".forgestyle"
FILES = f"Style templates (*{SUFFIX})"


class StyleCard(QAbstractButton):
    opened = Signal()  # double click

    def __init__(self, style: Style):
        super().__init__()
        self.style_, self._image = style, as_image(still(style.genre, Grader()))
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self._about = style.about or told(style)
        self.setAccessibleName(f"{style.name}: {self._about}")
        self.setToolTip(told(style))

    def sizeHint(self) -> QSize:
        return QSize(220, 124 + 82)

    minimumSizeHint = sizeHint

    def mouseDoubleClickEvent(self, _event):
        self.opened.emit()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        painter.setPen(QColor(theme.ACCENT if self.isChecked() or self.hasFocus() else theme.BORDER))
        painter.setBrush(QColor(theme.ACCENT_SOFT if self.isChecked() else theme.HOVER if self.underMouse() else theme.RAISED))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 8, 8)
        box = QRectF(5, 5, self.width() - 10, (self.width() - 10) * HIGH / WIDE)
        paint_picture(painter, box, self._image)
        font = QFont(self.font())
        font.setWeight(QFont.Weight.DemiBold)
        painter.setFont(font)
        painter.setPen(QColor(theme.TEXT))
        top, wide = box.bottom() + 6, self.width() - 20
        painter.drawText(QRectF(10, top, wide, 20), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, painter.fontMetrics().elidedText(self.style_.name, Qt.TextElideMode.ElideRight, wide))
        small = QFont(self.font())
        small.setPixelSize(theme.SMALL)
        painter.setFont(small)
        painter.setPen(QColor(theme.MUTED))
        painter.drawText(QRectF(10, top + 21, wide, self.height() - top - 25), Qt.AlignmentFlag.AlignTop | Qt.TextFlag.TextWordWrap, self._about)


class StylesWindow(Extra):
    use_wanted = Signal(object)  # Style, for the edit that is open
    batch_wanted = Signal(object)  # Style, for many videos
    reference_wanted = Signal()

    def __init__(self, parent: QWidget | None = None):
        super().__init__("Style templates", parent)
        self.setAcceptDrops(True)
        self._now: Style | None = None  # the style of the edit that is open
        self.cards: dict[str, StyleCard] = {}
        self._group = QButtonGroup(self)
        self._group.buttonClicked.connect(lambda _: self._show_buttons())
        self.notice = Notice()
        self.name = QLineEdit(placeholderText="Name, such as My reels")
        self.name.setMaxLength(40)
        self.name.setAccessibleName("Name of the new template")
        self.name.textChanged.connect(lambda _: self._show_buttons())
        self.name.returnPressed.connect(self.save_edit)
        self.keep = Button("Save the style of this edit", "keep")
        self.keep.clicked.connect(self.save_edit)
        self._about = label(name="hint", wrap=True)
        inside = QWidget()
        self._grid = QGridLayout(inside)
        self._grid.setContentsMargins(0, 0, 6, 0)
        self._grid.setSpacing(10)
        self._scroll = scrolled(inside)
        learn = Button("From a reel you like…", "eye")
        learn.clicked.connect(self.reference_wanted)
        self._pages = QStackedWidget()
        self._pages.addWidget(self._scroll)
        self._pages.addWidget(Empty("genre", "No templates yet", "Make an edit look the way you like, then save its style here. Or take the style of a reel that you like."))
        self.learn = learn
        self.bring = Button("Add from a file…", "folder", tip="A template that someone gave you. You can also drop it here")
        self.bring.clicked.connect(self._choose_file)
        self.share = Button("Save as a file…", "export", tip="One small file that others can add to their ForgeCut. It holds only settings, none of your videos or words")
        self.share.clicked.connect(self._save_file)
        self.remove = Button("Delete", "trash", tip="Deletes this template. Your videos stay as they are")
        self.remove.clicked.connect(self._delete)
        self.many = Button("Use on many videos…", "layers")
        self.many.clicked.connect(lambda: self._send(self.batch_wanted))
        self.use = Button("Use on this edit…", "check", primary=True, tip="Opens Auto Edit with everything from this template")
        self.use.clicked.connect(lambda: self._send(self.use_wanted))
        column_of(
            self, label("A template keeps the cutting, subtitles, colors, zooms, effects, sound and music settings of an edit, so your next videos look the same.", "muted", wrap=True), self.notice,
            line_of((self.name, 1), self.keep, learn), self._about, (self._pages, 1), line_of(self.bring, self.share, self.remove, None, self.many, self.use),
        )  # fmt: skip
        self.tidy()

    def open_for(self, now: Style | None) -> None:
        """`now` is the style of the open edit. None when there is no edit."""
        self._now = now
        self.notice.hide()
        self.name.setEnabled(now is not None)
        self._about.setText(f"In this edit: {told(now)}" if now else "Open or make an edit first, to save its style.")
        self.fit(980, 640)
        self.load()
        self.show()
        self.raise_()

    @property
    def chosen(self) -> Style | None:
        return next((c.style_ for c in self.cards.values() if c.isChecked()), None)

    def load(self, chosen: str = "") -> None:
        for old in self.cards.values():
            self._group.removeButton(old)
            self._grid.removeWidget(old)
            old.setParent(None)
        self.cards = {}
        for number, style in enumerate(STYLES.all()):
            card = StyleCard(style)
            card.opened.connect(lambda: self._send(self.use_wanted))
            self._group.addButton(card)
            self._grid.addWidget(card, number // 4, number % 4, Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
            self.cards[style.id] = card
        self._grid.setColumnStretch(3, 1)
        self._grid.setRowStretch(len(self.cards) // 4 + 1, 1)
        if self.cards:
            self.cards.get(chosen, next(iter(self.cards.values()))).setChecked(True)
        self._pages.setCurrentIndex(0 if self.cards else 1)
        self._show_buttons()

    def _show_buttons(self) -> None:
        there = self.chosen is not None
        for button in (self.share, self.remove, self.many):
            button.setEnabled(there)
        self.use.setEnabled(there and self._now is not None)
        self.keep.setEnabled(self._now is not None and bool(self.name.text().strip()))

    def save_edit(self) -> None:
        if self._now is None or not self.name.text().strip():
            return
        self.save(self._now, self.name.text())

    def save(self, style: Style, name: str) -> None:
        self.notice.hide()
        try:
            saved = STYLES.save(style, name, style.about)
        except ShelfError as e:
            self.notice.show_text(str(e))
            return
        self.name.clear()
        self.load(saved.id)
        self._scroll.ensureWidgetVisible(self.cards[saved.id])

    def _send(self, signal) -> None:
        style = self.chosen
        if style is None or signal is self.use_wanted and self._now is None:
            return
        self.hide()
        signal.emit(style)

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
            self.load(STYLES.bring(path).id)
        except ShelfError as e:
            self.notice.show_text(str(e))

    def _save_file(self) -> None:
        style = self.chosen
        name = "".join(c for c in style.name if c.isalnum() or c in " -_").strip() or "Style"
        start = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.DocumentsLocation)) / f"{name}{SUFFIX}"
        path, _ = QFileDialog.getSaveFileName(self, "Save the template as a file", str(start), FILES)
        if path:
            self.write(Path(path))

    def write(self, path: Path) -> None:
        self.notice.hide()
        try:
            STYLES.write(self.chosen, path)
            self.notice.show_text(f"Saved as {path.name}. Others add it here, with “Add from a file”.")
        except ShelfError as e:
            self.notice.show_text(str(e))

    def _delete(self) -> None:
        STYLES.delete(self.chosen.id)
        self.load()
