"""The media library on the left: every file in the project, with search."""

from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QAbstractListModel, QMimeData, QModelIndex, QRect, QSize, QSortFilterProxyModel, Qt, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QHBoxLayout, QLineEdit, QListView, QMenu, QStackedWidget, QStyle, QStyledItemDelegate

from ..project.model import MediaItem
from . import theme
from .icons import icon
from .widgets import MEDIA_TYPE, Button, Empty, Notice, Panel, clock, label

ROLE = Qt.ItemDataRole.UserRole


@dataclass
class Row:
    path: Path
    item: MediaItem | None = None  # None while the file is still being read
    thumb: QPixmap | None = None
    missing: bool = False
    note: str = ""  # what is happening to it now, shown instead of the details

    def details(self) -> str:
        if self.missing:
            return "File not found"
        if self.item is None:
            return "Reading file…"
        if self.note:
            return self.note
        parts = [clock(self.item.duration)]
        if self.item.kind == "video":
            parts.append(f"{self.item.width}×{self.item.height}")
            if not self.item.has_audio:
                parts.append("No sound")
        else:
            parts.append("Audio")
        return " · ".join(parts)


class LibraryModel(QAbstractListModel):
    def __init__(self):
        super().__init__()
        self.rows: list[Row] = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        row = self.rows[index.row()]
        if role == Qt.ItemDataRole.DisplayRole:
            return row.path.name
        if role == Qt.ItemDataRole.AccessibleDescriptionRole:
            return row.details()
        if role == Qt.ItemDataRole.ToolTipRole:
            return str(row.path)
        return row if role == ROLE else None

    # Files can be dragged to the timeline.

    def flags(self, index):
        row = index.data(ROLE) if index.isValid() else None
        usable = row is not None and row.item is not None and not row.missing
        return super().flags(index) | (Qt.ItemFlag.ItemIsDragEnabled if usable else Qt.ItemFlag.NoItemFlags)

    def mimeTypes(self):
        return [MEDIA_TYPE]

    def mimeData(self, indexes):
        data = QMimeData()
        data.setData(MEDIA_TYPE, " ".join(index.data(ROLE).item.id for index in indexes).encode())
        return data

    def reset(self, rows: list[Row]) -> None:
        self.beginResetModel()
        self.rows = rows
        self.endResetModel()

    def append(self, row: Row) -> None:
        self.beginInsertRows(QModelIndex(), len(self.rows), len(self.rows))
        self.rows.append(row)
        self.endInsertRows()

    def remove(self, row: Row) -> None:
        at = self.rows.index(row)
        self.beginRemoveRows(QModelIndex(), at, at)
        del self.rows[at]
        self.endRemoveRows()

    def changed(self, row: Row) -> None:
        index = self.index(self.rows.index(row))
        self.dataChanged.emit(index, index)

    def find(self, media_id: str) -> Row | None:
        return next((r for r in self.rows if r.item and r.item.id == media_id), None)


class RowPainter(QStyledItemDelegate):
    THUMB = QSize(80, 54)

    def sizeHint(self, option, index):
        return QSize(160, 66)

    def paint(self, painter, option, index):
        row: Row = index.data(ROLE)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        painter.save()
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        box = option.rect.adjusted(0, 1, 0, -1)
        if selected or hovered:
            painter.setPen(QColor(theme.ACCENT) if selected else Qt.PenStyle.NoPen)
            painter.setBrush(QColor(theme.ACCENT_SOFT if selected else theme.RAISED))
            painter.drawRoundedRect(box.adjusted(1, 1, -1, -1), 6, 6)

        frame = QRect(box.left() + 6, box.top() + 5, self.THUMB.width(), self.THUMB.height())
        self._paint_thumb(painter, frame, row)

        text = QRect(frame.right() + 11, box.top() + 11, box.right() - frame.right() - 19, 20)
        painter.setPen(QColor(theme.TEXT))
        painter.setFont(option.font)
        name = painter.fontMetrics().elidedText(row.path.name, Qt.TextElideMode.ElideMiddle, text.width())
        painter.drawText(text, Qt.AlignmentFlag.AlignVCenter, name)

        small = option.font
        small.setPixelSize(theme.SMALL)
        painter.setFont(small)
        painter.setPen(QColor(theme.DANGER if row.missing else theme.MUTED))
        text.translate(0, 21)
        details = painter.fontMetrics().elidedText(row.details(), Qt.TextElideMode.ElideRight, text.width())
        painter.drawText(text, Qt.AlignmentFlag.AlignVCenter, details)
        painter.restore()

    def _paint_thumb(self, painter, frame: QRect, row: Row) -> None:
        shape = QPainterPath()
        shape.addRoundedRect(frame, 4, 4)
        painter.fillPath(shape, QColor(theme.STAGE))
        if row.thumb and not row.missing:
            painter.save()
            painter.setClipPath(shape)
            size = row.thumb.size().scaled(frame.size(), Qt.AspectRatioMode.KeepAspectRatio)
            spot = QRect(0, 0, size.width(), size.height())
            spot.moveCenter(frame.center())
            painter.drawPixmap(spot, row.thumb)
            painter.restore()
            return
        name = "warning" if row.missing else "music" if row.item and row.item.kind == "audio" else "film"
        mark = QRect(0, 0, 20, 20)
        mark.moveCenter(frame.center())
        icon(name, theme.DANGER if row.missing else theme.MUTED).paint(painter, mark)


class Library(Panel):
    import_clicked = Signal()
    selected = Signal(object)  # MediaItem, or None when nothing is selected
    clicked = Signal(object)  # MediaItem, also when it was selected already
    locate_clicked = Signal(object)  # MediaItem
    show_clicked = Signal(object)  # MediaItem
    analyze_clicked = Signal(object)  # MediaItem
    add_clicked = Signal(object)  # MediaItem, to put on the timeline
    remove_clicked = Signal(object)  # MediaItem

    def __init__(self):
        super().__init__()
        self.model = LibraryModel()
        self._shown = QSortFilterProxyModel()
        self._shown.setSourceModel(self.model)
        self._shown.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)

        self._count = label(name="muted")
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(label("Media", "panelTitle"))
        top.addWidget(self._count)
        top.addStretch()
        self.body.addLayout(top)

        self.search = QLineEdit()
        self.search.setPlaceholderText("Search media")
        self.search.setAccessibleName("Search media")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self._filter)
        self.body.addWidget(self.search)

        self.view = QListView()
        self.view.setModel(self._shown)
        self.view.setItemDelegate(RowPainter(self.view))
        self.view.setMouseTracking(True)
        self.view.setUniformItemSizes(True)
        self.view.setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        self.view.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.view.setAccessibleName("Media in this project")
        self.view.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.view.customContextMenuRequested.connect(self._menu)
        self.view.selectionModel().currentChanged.connect(self._current_changed)
        self.view.clicked.connect(lambda index: self.clicked.emit(self.row_of(index).item))
        self.view.setDragEnabled(True)
        self.view.setDragDropMode(QListView.DragDropMode.DragOnly)

        first = Button("Import media", "add", primary=True)
        first.clicked.connect(self.import_clicked)
        self._pages = QStackedWidget()
        self._pages.addWidget(Empty("film", "No media yet", "Drop videos or music here, or pick them from your PC.", first))
        self._pages.addWidget(self.view)
        self._pages.addWidget(Empty("film", "No match", "No media has that name."))
        self.body.addWidget(self._pages, 1)

        self.notice = Notice()
        self.body.addWidget(self.notice)
        for signal in (self.model.rowsInserted, self.model.rowsRemoved, self.model.modelReset):
            signal.connect(self._refresh)
        self._refresh()

    def row_of(self, index: QModelIndex) -> Row | None:
        return index.data(ROLE) if index.isValid() else None

    def current(self) -> Row | None:
        return self.row_of(self.view.currentIndex())

    def select(self, media_id: str) -> None:
        row = self.model.find(media_id)
        if row:
            self.view.setCurrentIndex(self._shown.mapFromSource(self.model.index(self.model.rows.index(row))))

    def refresh_current(self) -> None:
        self._current_changed(self.view.currentIndex())

    def _filter(self, text: str) -> None:
        self._shown.setFilterFixedString(text.strip())
        self._refresh()

    def _refresh(self, *_) -> None:
        total = len(self.model.rows)
        self._count.setText(str(total) if total else "")
        self.search.setVisible(total > 0)
        first = self._pages.currentIndex() == 0 and total > 0
        self._pages.setCurrentIndex(0 if not total else 1 if self._shown.rowCount() else 2)
        if first:
            self.view.setFocus()

    def _current_changed(self, index: QModelIndex, _old=None) -> None:
        row = self.row_of(index)
        self.selected.emit(row.item if row else None)

    def remove_current(self) -> None:
        row = self.current()
        if row and row.item:
            self.remove_clicked.emit(row.item)

    def _menu(self, at) -> None:
        row = self.row_of(self.view.indexAt(at))
        if not row or not row.item:
            return
        menu = QMenu(self)
        if row.missing:
            choices = {menu.addAction("Locate file…"): self.locate_clicked}
        else:
            choices = {menu.addAction("Add to the timeline"): self.add_clicked, menu.addAction("Analyze"): self.analyze_clicked, menu.addAction("Show in folder"): self.show_clicked}
        menu.addSeparator()
        choices[menu.addAction("Remove from project")] = self.remove_clicked
        chosen = menu.exec(self.view.viewport().mapToGlobal(at))
        if chosen:
            choices[chosen].emit(row.item)
