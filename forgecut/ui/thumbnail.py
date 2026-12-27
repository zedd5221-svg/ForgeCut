"""The thumbnail maker: the clearest pictures of the finished video, and text on the one that the user likes."""

import logging
from pathlib import Path

from PySide6.QtCore import QPointF, QRectF, QSize, QStandardPaths, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen
from PySide6.QtWidgets import QAbstractButton, QButtonGroup, QCheckBox, QFileDialog, QFormLayout, QHBoxLayout, QPlainTextEdit, QProgressBar, QWidget

from ..core.ffmpeg import FFmpegError
from ..extras import thumbnail
from ..extras.brand import Brand, place_of
from ..extras.thumbnail import COUNT, Design, Frame
from ..plan.schema import EditPlan, Format
from ..project.model import MediaItem
from . import theme
from .extra import Extra, Shown, column_of, line_of
from .subtitles import Choice, ColorButton, FontBox, Slide
from .widgets import Button, Notice, clock, label

log = logging.getLogger(__name__)
STYLES = (("outline", "Outline"), ("box", "On a box"), ("shadow", "Shadow"))
STRONG = (("none", "All the same"), ("first", "First line in the strong color"), ("last", "Last line in the strong color"))
FILES = "PNG picture (*.png);;JPG picture (*.jpg)"


class FrameTile(QAbstractButton):
    def __init__(self):
        super().__init__()
        self.frame: Frame | None = None
        self.setCheckable(True)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        self.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_Hover)
        self.setFixedHeight(92)

    def show_frame(self, frame: Frame | None) -> None:
        self.frame = frame
        self.setVisible(frame is not None)
        if frame:
            self.setToolTip(f"At {clock(frame.at)[:-3]}: {frame.why}" if frame.why else f"At {clock(frame.at)[:-3]}")
            self.setAccessibleName(f"Picture at {clock(frame.at)[:-3]}")
        self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        painter.setPen(QPen(QColor(theme.ACCENT if self.isChecked() or self.hasFocus() else theme.BORDER), 2 if self.isChecked() else 1))
        painter.setBrush(QColor(theme.STAGE))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(1, 1, -1, -1), 5, 5)
        if self.frame:
            room = QRectF(self.rect()).adjusted(4, 4, -4, -4)
            size = self.frame.picture.size().scaled(room.size().toSize(), Qt.AspectRatioMode.KeepAspectRatio)
            painter.drawImage(QRectF(room.center().x() - size.width() / 2, room.center().y() - size.height() / 2, size.width(), size.height()), self.frame.picture)


class Stage(Shown):
    """The thumbnail. Its text can be dragged."""

    moved = Signal(float, float)  # the middle of the text, as shares of the picture

    def __init__(self):
        super().__init__("Your thumbnail", QSize(420, 300))
        self.text_at = QRectF()  # shares of the picture
        self._grab: QPointF | None = None
        self.setMouseTracking(True)

    def _share(self, position: QPointF) -> QPointF:
        place = self.place()
        return QPointF((position.x() - place.x()) / max(1.0, place.width()), (position.y() - place.y()) / max(1.0, place.height()))

    def mousePressEvent(self, event):
        at = self._share(event.position())
        if event.button() == Qt.MouseButton.LeftButton and self.text_at.contains(at):
            self._grab = self.text_at.center() - at

    def mouseMoveEvent(self, event):
        at = self._share(event.position())
        self.setCursor(Qt.CursorShape.SizeAllCursor if self._grab is not None or self.text_at.contains(at) else Qt.CursorShape.ArrowCursor)
        if self._grab is not None:
            middle = at + self._grab
            self.moved.emit(min(1.0, max(0.0, middle.x())), min(1.0, max(0.0, middle.y())))

    def mouseReleaseEvent(self, _event):
        self._grab = None


class ThumbnailWindow(Extra):
    designed = Signal(object)  # Design, to be kept in the project

    def __init__(self, parent: QWidget | None = None):
        super().__init__("Thumbnail", parent)
        self.design, self._showing = Design(), False
        self._plan: EditPlan | None = None
        self._media: dict[str, MediaItem] = {}
        self._at, self._brand, self._logo = 0.0, Brand(), QImage()
        self.notice = Notice()
        self._told = label("", "muted", wrap=True)
        self._bar = QProgressBar(textVisible=False, maximum=1000)
        self.tiles = [FrameTile() for _ in range(COUNT + 1)]  # the last one is the picture at the playhead
        self._group = QButtonGroup(self)
        row = QHBoxLayout()
        row.setSpacing(8)
        for number, tile in enumerate(self.tiles):
            self._group.addButton(tile, number)
            row.addWidget(tile, 1)
        self._group.idClicked.connect(lambda _: self._paint())
        self.stage = Stage()
        self.stage.moved.connect(lambda x, y: self.change(x=round(x, 4), y=round(y, 4)))
        self.text = QPlainTextEdit()
        self.text.setPlaceholderText("Your text. A new line goes below it")
        self.text.setAccessibleName("Text on the thumbnail")
        self.text.setTabChangesFocus(True)
        self.text.setFixedHeight(74)
        self.text.textChanged.connect(lambda: self.change(text=self.text.toPlainText()[:200]))
        self.font_box = FontBox("Font of the thumbnail")
        self.font_box.activated.connect(lambda _: self.change(font=self.font_box.currentText()))
        self.size_bar, self.turn_bar = Slide("Size of the text", 4, 45), Slide("Turn the text", -15, 15)
        self.size_bar.valueChanged.connect(lambda v: self.change(size=v / 100))
        self.turn_bar.valueChanged.connect(lambda v: self.change(turn=float(v)))
        self.style_box, self.strong_box = Choice("Style of the text"), Choice("Which line is strong")
        for box, options, field in ((self.style_box, STYLES, "style"), (self.strong_box, STRONG, "strong")):
            for value, name in options:
                box.addItem(name, value)
            box.activated.connect(lambda _, b=box, f=field: self.change(**{f: b.currentData()}))
        self.colors = {"color": ColorButton("Letters"), "accent": ColorButton("Strong color"), "dark": ColorButton("Edge or shadow")}
        for name, button in self.colors.items():
            button.picked.connect(lambda color, n=name: self.change(**{n: color}))
        self.capitals, self.logo = QCheckBox("CAPITALS"), QCheckBox("My logo")
        self.capitals.toggled.connect(lambda on: self.change(capitals=on))
        self.logo.toggled.connect(lambda on: self.change(logo=on))
        side = QWidget()
        side.setFixedWidth(290)
        form = QFormLayout()
        form.setVerticalSpacing(9)
        form.addRow(self.text)
        form.addRow(label("Font", "muted"), self.font_box)
        form.addRow(label("Size", "muted"), self.size_bar)
        form.addRow(label("Turn", "muted"), self.turn_bar)
        form.addRow(label("Style", "muted"), self.style_box)
        form.addRow(label("Lines", "muted"), self.strong_box)
        form.addRow(label("Colors", "muted"), line_of(*self.colors.values(), None, space=6))
        form.addRow(line_of(self.capitals, self.logo, None, space=16))
        column_of(side, form, label("Drag the text on the picture to move it.", "hint", wrap=True), None, edge=(0, 0, 0, 0))
        self.save = Button("Save the picture…", "export", primary=True)
        self.save.clicked.connect(self._choose_place)
        close = Button("Close")
        close.clicked.connect(self.reject)
        column_of(self, self._told, self._bar, row, self.notice, (line_of((self.stage, 1), side, space=16), 1), line_of(None, close, self.save))
        self.tidy()

    def open_for(self, plan: EditPlan, media: dict[str, MediaItem], at: float, design: Design, brand: Brand) -> None:
        """`at` is where the playhead is."""
        if self.isVisible() and plan == self._plan:
            self.raise_()
            return
        same = plan == self._plan and any(t.frame for t in self.tiles)
        self._plan, self._media, self._at, self._brand = plan, dict(media), at, brand
        self._logo = QImage(str(file)) if (file := brand.file("logo")) else QImage()
        self.logo.setVisible(not self._logo.isNull())
        self.notice.hide()
        self._show_design(design)
        self.fit(960, 680)
        self.show()
        self.raise_()
        if not same:
            for tile in self.tiles:
                tile.show_frame(None)
        self._look(same)

    def show_progress(self, done: float) -> None:
        self._bar.setValue(round(done * 1000))

    def _look(self, same: bool) -> None:
        plan, media, at = self._plan, self._media, self._at
        self._told.setText("Looking for the clearest pictures…" if not same else "Getting the picture at the playhead…")
        self._bar.setVisible(not same)
        self._bar.setValue(0)
        self.save.setEnabled(any(t.frame for t in self.tiles))
        self._paint()

        def work(progress, stopped):
            here = thumbnail.one_picture(plan, media, at)
            return here, None if same else thumbnail.clearest(plan, media, progress, stopped)

        def then(result, problem: str) -> None:
            self._bar.hide()
            if problem or result is None:
                self._told.setText("The pictures could not be read.")
                self.notice.show_text(problem or "There is no picture in this edit.")
                return
            here, found = result
            if found is not None:
                for tile, frame in zip(self.tiles, (*found, *(None,) * COUNT), strict=False):
                    tile.show_frame(frame)
            self.tiles[-1].show_frame(here)
            count = sum(t.frame is not None for t in self.tiles[:-1])
            self._told.setText(f"The {count} clearest pictures, and the one at the playhead. Choose one." if count else "The picture at the playhead.")
            if self.frame is None and (first := next((t for t in self.tiles if t.frame), None)):
                first.setChecked(True)
            self.save.setEnabled(self.frame is not None)
            self._paint()

        self.run(work, then, (FFmpegError,))

    @property
    def frame(self) -> Frame | None:
        now = self._group.checkedButton()
        return now.frame if now else None

    # The text

    def change(self, **changes) -> None:
        if self._showing:
            return
        self.design = self.design.model_copy(update=changes)
        self._paint()

    def _show_design(self, design: Design) -> None:
        self._showing = True
        self.design = design
        if self.text.toPlainText() != design.text:
            self.text.setPlainText(design.text)
        self.font_box.show_font(design.font)
        self.size_bar.setValue(round(design.size * 100))
        self.turn_bar.setValue(round(design.turn))
        self.style_box.setCurrentIndex(self.style_box.findData(design.style))
        self.strong_box.setCurrentIndex(self.strong_box.findData(design.strong))
        for name, button in self.colors.items():
            button.set_color(getattr(design, name))
        self.capitals.setChecked(design.capitals)
        self.logo.setChecked(design.logo)
        self._showing = False

    def _logo_at(self, wide: int, high: int) -> tuple[float, float, float, float] | None:
        if self._logo.isNull():
            return None
        x, y = place_of(self._brand, self._logo.width() / self._logo.height(), Format(width=wide // 2 * 2, height=high // 2 * 2, fps=30))
        return x, y, self._brand.size, 1.0

    def _made(self) -> QImage | None:
        frame = self.frame
        if frame is None:
            return None
        return thumbnail.draw(frame.picture, self.design, self._logo, self._logo_at(frame.picture.width(), frame.picture.height()))

    def _paint(self) -> None:
        made = self._made()
        if made is not None:
            box = thumbnail.text_box(self.design, made.width(), made.height())
            self.stage.text_at = QRectF(box.x() / made.width(), box.y() / made.height(), box.width() / made.width(), box.height() / made.height()) if self.design.text.strip() else QRectF()
        self.stage.show_picture(made, "Your thumbnail comes here")

    # The file

    def _choose_place(self) -> None:
        start = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.PicturesLocation)) / "Thumbnail.png"
        path, _ = QFileDialog.getSaveFileName(self, "Save the thumbnail", str(start), FILES)
        if path:
            self.write(Path(path))

    def write(self, path: Path) -> None:
        self.notice.hide()
        try:
            thumbnail.save(self._made(), path)
        except OSError as e:
            log.warning("The thumbnail could not be saved: %s", e)
            self.notice.show_text("The picture could not be saved. Choose another folder, or check that the drive has free space.")
            return
        self.designed.emit(self.design)
        self._told.setText(f"Saved as {path.name}.")

    def reject(self) -> None:
        self.designed.emit(self.design)
        super().reject()
