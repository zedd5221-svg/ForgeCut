"""The resources on the left: the files of the project, pieces that the user kept from edits, and notes, in folders.

There are two places. "This project" is saved with the project. "Always here" is the same in every project, and gives a file
to a project when it is used there. `project/resources.py` has what is saved; this shows it.
"""

import base64
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QAbstractListModel, QMimeData, QModelIndex, QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QAbstractItemView, QButtonGroup, QHBoxLayout, QLineEdit, QListView, QMenu, QPlainTextEdit, QStackedWidget, QStyle, QStyledItemDelegate

from ..core.settings import Settings
from ..fx import name_of as effect_name
from ..plan.describe import KINDS_ONE
from ..plan.schema import new_id
from ..project.model import MediaItem
from ..project.resources import COLORS, LONGEST_NAME, LONGEST_NOTE, Folder, Shelf, Thing, load_own, save_own, tidy_name
from . import theme
from .icons import icon
from .widgets import KIND_TYPE, MEDIA_TYPE, Button, Empty, Notice, Panel, clock, dragged, label

ROLE = Qt.ItemDataRole.UserRole
KINDS = {"video": "Videos", "image": "Pictures", "audio": "Sounds", "model": "3D models", "piece": "Kept pieces", "note": "Notes"}
SORTS = {"added": "As they were added", "name": "By name", "kind": "By kind", "length": "Longest first"}
ICONS = {"audio": "music", "image": "picture", "model": "cube", "piece": "keep", "note": "note"}


@dataclass(eq=False)
class Row:
    path: Path | None
    item: MediaItem | None = None  # None while the file is still being read
    thumb: QPixmap | None = None
    missing: bool = False
    note: str = ""  # what is happening to it now, shown instead of the details
    thing: Thing | None = None  # a kept piece or a note, and no file

    @property
    def id(self) -> str:
        return self.thing.id if self.thing else self.item.id if self.item else ""

    @property
    def name(self) -> str:
        return self.thing.name if self.thing else self.path.name

    @property
    def kind(self) -> str:
        return self.thing.kind if self.thing else self.item.kind if self.item else ""

    @property
    def length(self) -> float:
        return self.thing.piece.length if self.thing and self.thing.piece else self.item.duration if self.item else 0.0

    @property
    def dragged_as(self) -> str:
        """What it is for the place where it is dropped."""
        return ("clips" if self.thing.piece.clips else "layers") if self.thing and self.thing.piece else self.kind

    def details(self) -> str:
        if self.thing:
            return self._thing_details()
        if self.missing:
            return "File not found"
        if self.item is None:
            return "Reading file…"
        if self.note:
            return self.note
        if self.item.kind == "image":
            return f"Picture · {self.item.width}×{self.item.height}"
        if self.item.kind == "model":
            return f"3D model · {self.path.suffix[1:].upper()}"
        parts = [clock(self.item.duration)]
        if self.item.kind == "video":
            parts.append(f"{self.item.width}×{self.item.height}")
            if not self.item.has_audio:
                parts.append("No sound")
        else:
            parts.append("Audio")
        return " · ".join(parts)

    def _thing_details(self) -> str:
        if self.thing.kind == "note":
            more = " ".join(self.thing.text.split("\n")[1:]).strip()
            return more or "Note"
        piece = self.thing.piece
        many = len(piece.clips) or len(piece.layers)
        if piece.clips:
            what = "1 clip" if many == 1 else f"{many} clips"
        elif many > 1:
            what = f"{many} layers"
        else:
            layer = piece.layers[0].layer
            what = effect_name(layer.settings.kind) if layer.type == "effect" else KINDS_ONE[layer.type]
        return f"{what} · {clock(piece.length) if piece.length else 'whole video'}"


@dataclass(eq=False)
class Head:
    """The line of a folder. What is in it comes below."""

    folder: Folder
    count: int

    @property
    def id(self) -> str:
        return self.folder.id

    @property
    def name(self) -> str:
        return self.folder.name

    def details(self) -> str:
        return "Empty folder" if not self.count else "1 thing" if self.count == 1 else f"{self.count} things"


Line = Row | Head


class LibraryModel(QAbstractListModel):
    """The files of the project, in the order in which they came."""

    def __init__(self):
        super().__init__()
        self.rows: list[Row] = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        return self.rows[index.row()].name if index.isValid() and role == Qt.ItemDataRole.DisplayRole else self.rows[index.row()] if index.isValid() and role == ROLE else None

    def mimeData(self, indexes):
        return dragged_data([self.rows[index.row()] for index in indexes])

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


def dragged_data(rows: list[Row]) -> QMimeData:
    data = QMimeData()
    data.setData(MEDIA_TYPE, " ".join(row.id for row in rows).encode())
    data.setData(KIND_TYPE, " ".join(row.dragged_as for row in rows).encode())
    return data


class Lines(QAbstractListModel):
    """What is shown now: folders, and what is in the open ones."""

    renamed = Signal(object, str)  # the line, and its new name

    def __init__(self):
        super().__init__()
        self.lines: list[Line] = []

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.lines)

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if not index.isValid():
            return None
        line = self.lines[index.row()]
        if role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.EditRole):
            return line.name
        if role == Qt.ItemDataRole.AccessibleTextRole:
            return f"Folder {line.name}" if isinstance(line, Head) else line.name
        if role == Qt.ItemDataRole.AccessibleDescriptionRole:
            return line.details()
        if role == Qt.ItemDataRole.ToolTipRole:
            return (str(line.path) if line.path else line.thing.text or line.name) if isinstance(line, Row) else line.name
        return line if role == ROLE else None

    def setData(self, index, value, role=Qt.ItemDataRole.EditRole):
        if role != Qt.ItemDataRole.EditRole or not index.isValid() or not (name := tidy_name(value)):
            return False
        self.renamed.emit(self.lines[index.row()], name)
        return True

    def flags(self, index):
        flags, line = super().flags(index), index.data(ROLE) if index.isValid() else None
        if isinstance(line, Head):
            return flags | Qt.ItemFlag.ItemIsEditable
        if line is not None and line.id and not line.missing:
            flags |= Qt.ItemFlag.ItemIsDragEnabled
        return flags | Qt.ItemFlag.ItemIsEditable if line is not None and line.kind == "piece" else flags

    def supportedDragActions(self):
        return Qt.DropAction.CopyAction

    def mimeTypes(self):
        return [MEDIA_TYPE, KIND_TYPE]

    def mimeData(self, indexes):
        return dragged_data([line for index in indexes if isinstance(line := index.data(ROLE), Row) and line.id])

    def show_lines(self, lines: list[Line]) -> None:
        self.beginResetModel()
        self.lines = lines
        self.endResetModel()

    def place(self, line: Line | None) -> QModelIndex:
        """Where it is now. A folder has a new line every time."""
        for number, one in enumerate(self.lines):
            if one is line or isinstance(one, Head) and isinstance(line, Head) and one.id == line.id:
                return self.index(number)
        return QModelIndex()

    def changed(self, line: Line) -> None:
        if (index := self.place(line)).isValid():
            self.dataChanged.emit(index, index)


class LinePainter(QStyledItemDelegate):
    THUMB = QSize(80, 54)
    HEAD = 34

    def __init__(self, library: "Library"):
        super().__init__(library.view)
        self._library = library

    def sizeHint(self, option, index):
        line, wide = index.data(ROLE), self._library.view.viewport().width()
        if isinstance(line, Head):
            return QSize(wide, self.HEAD)
        if not self._library.large:
            return QSize(160, 66)
        columns = max(1, wide // 110)
        card = (wide - 2) // columns  # Qt starts a new line when they fit exactly
        return QSize(card, round((card - 12) * 9 / 16) + 50)

    def createEditor(self, parent, option, index):
        box = QLineEdit(parent)
        box.setMaxLength(LONGEST_NAME)
        box.setAccessibleName("New name")
        return box

    def updateEditorGeometry(self, editor, option, index):
        rect = option.rect
        editor.setGeometry(rect.adjusted(24, 1, -4, -1) if isinstance(index.data(ROLE), Head) else QRect(rect.left() + 4, rect.top() + 4, rect.width() - 8, 30))

    def paint(self, painter, option, index):
        line = index.data(ROLE)
        painter.save()
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        selected = bool(option.state & QStyle.StateFlag.State_Selected)
        hovered = bool(option.state & QStyle.StateFlag.State_MouseOver)
        box = option.rect.adjusted(1, 1, -1, -1)
        aimed = isinstance(line, Head) and self._library.view.aim == line.id
        if selected or hovered or aimed:
            painter.setPen(QColor(theme.ACCENT) if selected or aimed else Qt.PenStyle.NoPen)
            painter.setBrush(QColor(theme.ACCENT_SOFT if selected or aimed else theme.RAISED))
            painter.drawRoundedRect(box, 6, 6)
        if isinstance(line, Head):
            self._paint_head(painter, option, box, line)
        else:
            tag = self._library.here.tag(line.id)
            (self._paint_card if self._library.large else self._paint_row)(painter, option, box, line, tag)
            if tag.star or hovered:
                spot = star_box(option.rect).toRect()
                icon("star_full" if tag.star else "star", theme.WARNING if tag.star else theme.MUTED).paint(painter, spot)
        painter.restore()

    def _paint_head(self, painter, option, box: QRect, line: Head) -> None:
        middle = box.center().y()
        icon("down" if line.folder.open else "next", theme.MUTED).paint(painter, QRect(box.left() + 3, middle - 7, 14, 14))
        icon("folder", theme.LABELS.get(line.folder.color, theme.TEXT)).paint(painter, QRect(box.left() + 21, middle - 9, 18, 18))
        small = option.font
        count, text = str(line.count), QRect(box.left() + 46, box.top(), box.width() - 84, box.height())
        painter.setPen(QColor(theme.TEXT))
        painter.setFont(option.font)
        painter.drawText(text, Qt.AlignmentFlag.AlignVCenter, painter.fontMetrics().elidedText(line.name, Qt.TextElideMode.ElideRight, text.width()))
        small.setPixelSize(theme.SMALL)
        painter.setFont(small)
        painter.setPen(QColor(theme.MUTED))
        painter.drawText(box.adjusted(0, 0, -10, 0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, count)

    def _paint_row(self, painter, option, box: QRect, row: Row, tag) -> None:
        inside = 14 if tag.folder and self._library.foldered else 0
        frame = QRect(box.left() + 5 + inside, box.top() + 4, self.THUMB.width(), self.THUMB.height())
        self._paint_thumb(painter, frame, row, tag)
        text = QRect(frame.right() + 11, box.top() + 10, box.right() - frame.right() - 30, 20)
        self._paint_text(painter, option, text, row)

    def _paint_card(self, painter, option, box: QRect, row: Row, tag) -> None:
        frame = QRect(box.left() + 5, box.top() + 5, box.width() - 10, round((box.width() - 10) * 9 / 16))
        self._paint_thumb(painter, frame, row, tag)
        self._paint_text(painter, option, QRect(frame.left() + 2, frame.bottom() + 3, frame.width() - 4, 19), row)

    def _paint_text(self, painter, option, text: QRect, row: Row) -> None:
        painter.setPen(QColor(theme.TEXT))
        painter.setFont(option.font)
        cut = Qt.TextElideMode.ElideRight if row.thing else Qt.TextElideMode.ElideMiddle  # the end of the name of a file says what it is
        painter.drawText(text, Qt.AlignmentFlag.AlignVCenter, painter.fontMetrics().elidedText(row.name, cut, text.width()))
        small = option.font
        small.setPixelSize(theme.SMALL)
        painter.setFont(small)
        painter.setPen(QColor(theme.DANGER if row.missing else theme.MUTED))
        text.translate(0, 19)
        painter.drawText(text, Qt.AlignmentFlag.AlignVCenter, painter.fontMetrics().elidedText(row.details(), Qt.TextElideMode.ElideRight, text.width()))

    def _paint_thumb(self, painter, frame: QRect, row: Row, tag) -> None:
        shape = QPainterPath()
        shape.addRoundedRect(QRectF(frame), 4, 4)
        painter.fillPath(shape, QColor(theme.NOTE if row.kind == "note" else theme.STAGE))
        painter.save()
        painter.setClipPath(shape)
        if row.kind == "note":
            self._paint_note(painter, frame, row)
        elif row.thumb and not row.missing:
            size = row.thumb.size().scaled(frame.size(), Qt.AspectRatioMode.KeepAspectRatio)
            spot = QRect(0, 0, size.width(), size.height())
            spot.moveCenter(frame.center())
            painter.drawPixmap(spot, row.thumb)
        else:
            mark = QRect(0, 0, 20, 20)
            mark.moveCenter(frame.center())
            icon("warning" if row.missing else ICONS.get(row.kind, "film"), theme.DANGER if row.missing else theme.MUTED).paint(painter, mark)
        if tag.color:
            painter.fillRect(QRect(frame.left(), frame.top(), 5, frame.height()), QColor(theme.LABELS[tag.color]))
        painter.restore()
        if row.kind == "piece" and row.thumb:  # so it doesn't look like a file
            corner = QRect(frame.right() - 19, frame.bottom() - 19, 17, 17)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(0, 0, 0, 170))
            painter.drawRoundedRect(corner, 4, 4)
            icon("keep", theme.ACCENT).paint(painter, corner.adjusted(2, 2, -2, -2))

    def _paint_note(self, painter, frame: QRect, row: Row) -> None:
        font = painter.font()
        font.setPixelSize(9 if not self._library.large else 11)
        painter.setFont(font)
        painter.setPen(QColor(theme.ON_NOTE))
        painter.drawText(frame.adjusted(9, 4, -5, -4), Qt.TextFlag.TextWordWrap | Qt.AlignmentFlag.AlignTop, row.thing.text[:160] or "Empty note")


def star_box(rect: QRect) -> QRectF:
    return QRectF(rect.right() - 25, rect.top() + 7, 17, 17)


class ShelfView(QListView):
    star_clicked = Signal(object)  # Row
    into_folder = Signal(object, str)  # the ids that were dropped, and the id of the folder, or "" for none

    def __init__(self):
        super().__init__()
        self.aim = ""  # the folder over which something is dragged
        self.setMouseTracking(True)
        self.setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)  # if it came and went, the cards would jump
        bar = self.verticalScrollBar()
        bar.rangeChanged.connect(lambda low, high: bar.setEnabled(high > low))
        bar.setEnabled(False)
        self.setResizeMode(QListView.ResizeMode.Adjust)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.setEditTriggers(QAbstractItemView.EditTrigger.EditKeyPressed)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.setDragDropMode(QAbstractItemView.DragDropMode.DragDrop)
        self.setDefaultDropAction(Qt.DropAction.CopyAction)

    def line_at(self, at: QPoint) -> Line | None:
        index = self.indexAt(at)
        return index.data(ROLE) if index.isValid() else None

    def mousePressEvent(self, event):
        line, at = self.line_at(event.position().toPoint()), event.position()
        if event.button() == Qt.MouseButton.LeftButton and isinstance(line, Row) and line.id and star_box(self.visualRect(self.indexAt(at.toPoint()))).adjusted(-4, -4, 4, 4).contains(at):
            self.star_clicked.emit(line)
            event.accept()
            return
        super().mousePressEvent(event)

    # Something of the shelf dropped on a folder. Files from Windows go to the main window.

    def dragEnterEvent(self, event):
        if event.source() is self and event.mimeData().hasFormat(MEDIA_TYPE):
            event.acceptProposedAction()
        else:
            event.ignore()

    def dragMoveEvent(self, event):
        if event.source() is not self:
            event.ignore()
            return
        self._aim_at(self.folder_at(event.position().toPoint()))
        event.acceptProposedAction()

    def dragLeaveEvent(self, event):
        self._aim_at("")
        event.accept()

    def dropEvent(self, event):
        folder = self.folder_at(event.position().toPoint())
        self._aim_at("")
        if event.source() is self:
            event.acceptProposedAction()
            self.into_folder.emit(dragged(event), folder)
        else:
            event.ignore()

    def folder_at(self, at: QPoint) -> str:
        """The folder there: its line, or the one of something in it."""
        number = self.indexAt(at).row()
        lines = self.model().lines
        if number < 0:
            return ""
        if isinstance(lines[number], Head):
            return lines[number].id
        return self._folder_of(lines[number]) if self._folder_of else ""

    _folder_of: Callable[[Row], str] | None = None

    def _aim_at(self, folder: str) -> None:
        if folder != self.aim:
            self.aim = folder
            self.viewport().update()


class NoteBox(QPlainTextEdit):
    def __init__(self):
        super().__init__()
        self.setFixedHeight(120)
        self.setTabChangesFocus(True)
        self.setPlaceholderText("Write your note here. Its first line is its name.")
        self.setAccessibleName("Text of the note")


class Library(Panel):
    import_clicked = Signal()
    import_into = Signal(str)  # the id of a folder
    selected = Signal(object)  # MediaItem, or None when nothing is selected
    clicked = Signal(object)  # MediaItem, also when it was selected already
    locate_clicked = Signal(object)  # MediaItem
    show_clicked = Signal(object)  # MediaItem
    analyze_clicked = Signal(object)  # MediaItem
    add_clicked = Signal(object)  # MediaItem, to put on the timeline
    coding_clicked = Signal(object)  # MediaItem, a song whose words are typed as code
    documentary_clicked = Signal(object)  # MediaItem, a video or sound with speech
    shorts_clicked = Signal(object)  # MediaItem, a long video
    over_clicked = Signal(object)  # MediaItem, to show over the video
    remove_clicked = Signal(object)  # MediaItem
    put_clicked = Signal(object)  # Thing, to use in the edit
    keep_clicked = Signal()  # keep what is selected on the timeline
    to_project_clicked = Signal(object)  # a MediaItem or a Thing that is always here
    changed = Signal()  # the shelf of the project
    thumbs_wanted = Signal(object)  # MediaItems that are always here

    PROJECT, OWN = 0, 1

    def __init__(self, settings: Settings):
        super().__init__()
        self._settings = settings
        self.sure: Callable[[str], bool] = lambda _question: True  # asks the user before something is gone for good
        self.shelf, self.own = Shelf(), load_own()
        self._things: dict[str, Row] = {}  # the rows of pieces and notes, by id
        self._own_rows = {f.id: Row(f.path, f) for f in self.own.files}
        self._quiet = self._noting = False
        self.kind, self.color, self.starred = "", "", False  # what is shown of all
        self.sort = settings.get("resources_sort", "added")
        self.large = settings.get("resources_view", "list") == "large"
        self.model = LibraryModel()
        self.lines = Lines()
        self.lines.renamed.connect(self._renamed)
        self._later = QTimer(self, interval=700, singleShot=True)
        self._later.timeout.connect(self.save_own)

        self.body.addLayout(self._make_top())
        self.body.addLayout(self._make_places())
        self.body.addLayout(self._make_search())
        self._make_view()
        first = Button("Import media", "add", primary=True)
        first.clicked.connect(self.import_clicked)
        own_first = Button("Import files", "add", primary=True)
        own_first.clicked.connect(self.import_clicked)
        self._pages = QStackedWidget()
        self._pages.addWidget(Empty("film", "No media yet", "Drop videos, music, pictures or 3D models here, or pick them from your PC.", first))
        self._pages.addWidget(self.view)
        self._pages.addWidget(Empty("film", "No match", "Nothing here has that name or label."))
        self._pages.addWidget(Empty("keep", "Always at hand", "Logos, music, titles or notes that you need in every project. Right-click something and choose “Keep for every project”.", own_first))
        self.body.addWidget(self._pages, 1)
        self.note_box = NoteBox()
        self.note_box.textChanged.connect(self._noted)
        self.note_box.hide()
        self.body.addWidget(self.note_box)
        self.notice = Notice()
        self.body.addWidget(self.notice)
        for signal in (self.model.rowsInserted, self.model.rowsRemoved):
            signal.connect(self.rebuild)
        self.model.modelReset.connect(self._start_over)
        self.model.dataChanged.connect(self._came)
        self.rebuild()

    # Building it

    def _make_top(self) -> QHBoxLayout:
        self._count = label(name="muted")
        self.large_button = Button(icon_name="grid", tip="Large pictures")
        self.large_button.setCheckable(True)
        self.large_button.setChecked(self.large)
        self.large_button.clicked.connect(self._show_large)
        folder = Button(icon_name="folder_new", tip="New folder")
        folder.clicked.connect(lambda: self.new_folder())
        self.more = QMenu(self)
        self.more.aboutToShow.connect(self._fill_more)
        more = Button(icon_name="add", tip="Add something here")
        more.setMenu(self.more)
        top = QHBoxLayout()
        top.setSpacing(2)
        top.addWidget(label("Resources", "panelTitle"))
        top.addSpacing(6)
        top.addWidget(self._count)
        top.addStretch()
        for button in (self.large_button, folder, more):
            button.setProperty("small", True)
            top.addWidget(button)
        return top

    def _make_places(self) -> QHBoxLayout:
        self.places = QButtonGroup(self)
        line = QHBoxLayout()
        line.setSpacing(6)
        for number, (name, tip) in enumerate((("This project", "Saved with this project"), ("Always here", "The same in every project: your logos, music, titles and notes"))):
            button = Button(name, tip=tip)
            button.setCheckable(True)
            button.setProperty("segment", True)
            self.places.addButton(button, number)
            line.addWidget(button, 1)
        self.places.button(self.PROJECT).setChecked(True)
        self.places.idClicked.connect(self.show_place)
        return line

    def _make_search(self) -> QHBoxLayout:
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search")
        self.search.setAccessibleName("Search the resources")
        self.search.setClearButtonEnabled(True)
        self.search.textChanged.connect(self.rebuild)
        self.filters = QMenu(self)
        self.filters.aboutToShow.connect(self._fill_filters)
        self.filter = Button(icon_name="filter", tip="Show only some of them, or sort them")
        self.filter.setMenu(self.filters)
        line = QHBoxLayout()
        line.setSpacing(6)
        line.addWidget(self.search, 1)
        line.addWidget(self.filter)
        return line

    def _make_view(self) -> None:
        self.view = ShelfView()
        self.view.setModel(self.lines)
        self.view.setItemDelegate(LinePainter(self))
        self.view.setAccessibleName("Resources")
        self.view._folder_of = lambda row: self.here.tag(row.id).folder
        self.view.customContextMenuRequested.connect(lambda at: self.menu_for(self.view.line_at(at)).exec(self.view.viewport().mapToGlobal(at)))
        self.view.selectionModel().currentChanged.connect(self._current_changed)
        self.view.clicked.connect(self._clicked)
        self.view.doubleClicked.connect(lambda index: self._opened(index.data(ROLE)))
        self.view.star_clicked.connect(lambda row: self._give([row.id], star=not self.here.tag(row.id).star))
        self.view.into_folder.connect(lambda ids, folder: self._give(ids, folder=folder))
        self._lay_out()

    def _lay_out(self) -> None:
        self.view.setFlow(QListView.Flow.LeftToRight if self.large else QListView.Flow.TopToBottom)
        self.view.setWrapping(self.large)
        self.view.scheduleDelayedItemsLayout()

    # What is here

    @property
    def place(self) -> int:
        return self.places.checkedId()

    @property
    def here(self) -> Shelf:
        """The shelf that is shown."""
        return self.own if self.place == self.OWN else self.shelf

    @property
    def narrowed(self) -> bool:
        return bool(self.search.text().strip() or self.kind or self.color or self.starred)

    @property
    def foldered(self) -> bool:
        return bool(self.here.folders) and not self.narrowed

    def use(self, shelf: Shelf) -> None:
        """Of another project."""
        self.shelf = shelf
        self.kind, self.color, self.starred = "", "", False
        self.places.button(self.PROJECT).setChecked(True)
        self._show_filter()

    def rows(self) -> list[Row]:
        """All that is in this place, in the order in which it came."""
        files = self.model.rows if self.place == self.PROJECT else [self._own_rows[f.id] for f in self.own.files]
        return [*files, *map(self._row_of_thing, self.here.things)]

    def _row_of_thing(self, thing: Thing) -> Row:
        row = self._things.get(thing.id)
        if row is None:
            row = self._things[thing.id] = Row(None, thing=thing)
            if thing.picture:
                row.thumb = QPixmap()
                row.thumb.loadFromData(base64.b64decode(thing.picture))
        row.thing = thing
        return row

    def find(self, media_id: str) -> Row | None:
        """A file, in this project or always here."""
        return self.model.find(media_id) or self._own_rows.get(media_id)

    def of(self, one_id: str) -> MediaItem | Thing | None:
        """What is dragged from here and is not a file of this project."""
        return self.shelf.thing(one_id) or self.own.thing(one_id) or self.own.file(one_id)

    def changed_row(self, row: Row) -> None:
        self.lines.changed(row)

    def _fits(self, row: Row) -> bool:
        tag, text = self.here.tag(row.id), self.search.text().strip().lower()
        words = f"{row.name} {row.thing.text or row.details()}".lower() if row.thing else row.name.lower()
        return text in words and self.kind in ("", row.kind) and self.color in ("", tag.color) and (tag.star or not self.starred)

    def _sorted(self, rows: list[Row]) -> list[Row]:
        order = {
            "name": lambda r: r.name.lower(),
            "kind": lambda r: (list(KINDS).index(r.kind) if r.kind in KINDS else 9, r.name.lower()),
            "length": lambda r: (-r.length, r.name.lower()),
        }
        return sorted(rows, key=order[self.sort]) if self.sort in order else rows

    def _came(self, index: QModelIndex) -> None:
        """A picture of a file or its length is there now. A name that is being typed stays."""
        self.lines.changed(self.model.rows[index.row()])
        if (self.narrowed or self.sort != "added") and self.view.state() != QListView.State.EditingState:
            self.rebuild()

    def rebuild(self, *_) -> None:
        """Shows what is here now. What was selected stays selected."""
        rows, shelf = self.rows(), self.here
        shown, lines = self._sorted([r for r in rows if self._fits(r)]), []
        if self.foldered:
            inside: dict[str, list[Row]] = {f.id: [] for f in shelf.folders}
            loose = [r for r in shown if (folder := shelf.tag(r.id).folder) not in inside or inside[folder].append(r)]
            for folder in sorted(shelf.folders, key=lambda f: f.name.lower()):
                lines += [Head(folder, len(inside[folder.id])), *(inside[folder.id] if folder.open else ())]
            shown = loose
        lines += shown
        self._swap(lines)
        total, page = len(rows), self._pages.currentIndex()
        self._count.setText(str(total) if total else "")
        self.search.setVisible(total > 0)
        self.filter.setVisible(total > 0)
        self._pages.setCurrentIndex(1 if lines else 2 if total else 3 if self.place == self.OWN else 0)
        if page in (0, 3) and lines and self.isVisible():
            self.view.setFocus()

    def _swap(self, lines: list[Line]) -> None:
        view, bar = self.view, self.view.verticalScrollBar()
        now, number, top = self._line(view.currentIndex()), view.currentIndex().row(), bar.value()
        chosen = [self._line(i) for i in view.selectedIndexes()]
        self._quiet = True
        try:
            self.lines.show_lines(lines)
            there = self.lines.place(now) if now is not None else QModelIndex()
            if there.isValid():
                view.selectionModel().setCurrentIndex(there, view.selectionModel().SelectionFlag.NoUpdate)
                for line in chosen:
                    if (index := self.lines.place(line)).isValid():
                        view.selectionModel().select(index, view.selectionModel().SelectionFlag.Select)
                view.doItemsLayout()
                bar.setValue(top)
        finally:
            self._quiet = False
        if now is None or there.isValid():
            return
        near = next((n for n in (min(number, len(lines) - 1), number - 1, 0) if 0 <= n < len(lines) and isinstance(lines[n], Row)), None)
        if near is None or self.narrowed or isinstance(now, Row) and now in self.rows():  # only hidden: what the preview shows stays there
            self._show_note(None)
            if isinstance(now, Row) and now not in self.rows():
                self.selected.emit(None)
        else:
            view.setCurrentIndex(self.lines.index(near))

    def _start_over(self) -> None:
        self._quiet = True
        self.lines.show_lines([])
        self._quiet = False
        self._show_note(None)
        self.rebuild()

    def _line(self, index: QModelIndex) -> Line | None:
        return index.data(ROLE) if index.isValid() else None

    def row_of(self, index: QModelIndex) -> Row | None:
        return line if isinstance(line := self._line(index), Row) else None

    def current(self) -> Row | None:
        return self.row_of(self.view.currentIndex())

    def chosen(self) -> list[Row]:
        """All rows that are selected, from the top."""
        return [line for index in sorted(self.view.selectedIndexes(), key=lambda i: i.row()) if isinstance(line := self._line(index), Row)]

    def select(self, media_id: str) -> None:
        """A file of this project. Its folder is opened."""
        row = self.model.find(media_id)
        if row is None:
            return
        if self.place != self.PROJECT:
            self.show_place(self.PROJECT)
        self._reveal(row)

    def _reveal(self, row: Row) -> None:
        folder = self.here.folder(self.here.tag(row.id).folder)
        if folder and not folder.open:
            self.here.change_folder(folder.id, open=True)
            self._changed()
        if (index := self.lines.place(row)).isValid():
            self.view.setCurrentIndex(index)

    def refresh_current(self) -> None:
        self._current_changed(self.view.currentIndex())

    def _current_changed(self, index: QModelIndex, _old=None) -> None:
        if self._quiet:
            return
        line = self._line(index)
        self._show_note(line.thing if isinstance(line, Row) and line.kind == "note" else None)
        if line is None or isinstance(line, Row) and not line.thing:
            self.selected.emit(line.item if line else None)

    def _clicked(self, index: QModelIndex) -> None:
        line = self._line(index)
        if isinstance(line, Head):
            self.here.change_folder(line.id, open=not line.folder.open)
            self._changed()
        elif line and not line.thing:
            self.clicked.emit(line.item)

    def _opened(self, line: Line | None) -> None:
        """A double click."""
        if isinstance(line, Row) and line.kind == "piece":
            self.put_clicked.emit(line.thing)
        elif isinstance(line, Row) and line.kind == "note":
            self.note_box.setFocus()

    def show_place(self, place: int) -> None:
        self.places.button(place).setChecked(True)
        if place == self.OWN:
            for row in self._own_rows.values():
                row.missing = not row.path.is_file()
            if waiting := [r.item for r in self._own_rows.values() if r.thumb is None and not r.missing]:
                self.thumbs_wanted.emit(waiting)
        self._quiet = True  # the preview still shows what it showed
        self.lines.show_lines([])
        self._quiet = False
        self._show_note(None)
        self.rebuild()

    def _show_large(self, on: bool) -> None:
        self.large = on
        self._settings.set("resources_view", "large" if on else "list")
        self._lay_out()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self.large:
            self.view.scheduleDelayedItemsLayout()

    # Notes

    def _show_note(self, thing: Thing | None) -> None:
        self._note = thing.id if thing else ""
        self.note_box.setVisible(thing is not None)
        if thing and self.note_box.toPlainText() != thing.text:
            self._noting = True
            self.note_box.setPlainText(thing.text)
            self._noting = False
        if thing:  # there is less room for the list now
            QTimer.singleShot(0, self, lambda: self.view.scrollTo(self.view.currentIndex()))

    _note = ""

    def _noted(self) -> None:
        if self._noting or not self.here.thing(self._note):
            return
        text = self.note_box.toPlainText()[:LONGEST_NOTE]
        self.here.change_thing(self._note, text=text, name=tidy_name(next((l for l in text.split("\n") if l.strip()), "")) or "Note")
        row = self._row_of_thing(self.here.thing(self._note))
        self.lines.changed(row)
        self._say_changed()

    def new_note(self, folder: str = "") -> None:
        thing = Thing(kind="note", name="Note")
        self.add_thing(thing, folder)
        self.note_box.setFocus()

    # Changing it

    def _say_changed(self) -> None:
        if self.place == self.OWN:
            self._later.start()
        else:
            self.changed.emit()

    def _changed(self) -> None:
        self._say_changed()
        self.rebuild()

    def save_own(self) -> None:
        if self._later.isActive():
            self._later.stop()
        save_own(self.own)

    def finish(self) -> None:
        """Before the window closes."""
        if self._later.isActive():
            self.save_own()

    def _give(self, ids: list[str], **what) -> None:
        if not ids:
            return
        self.here.give(ids, **what)
        if folder := self.here.folder(what.get("folder", "")):
            self.here.change_folder(folder.id, open=True)
        self._changed()

    def into(self, ids: list[str], folder: str) -> None:
        """Files of the project that were just imported."""
        if folder and self.shelf.folder(folder):
            self.shelf.give(ids, folder=folder)
            self.changed.emit()
            if self.place == self.PROJECT:
                self.rebuild()

    def new_folder(self, ids: list[str] = (), name: str = "New folder") -> Folder:
        """With these in it. Its name can be typed at once."""
        folder = self.here.folder_named(name, new=True)
        self.here.give(ids, folder=folder.id)
        if self.narrowed:
            self._show_all()
        self._changed()
        index = self.lines.place(Head(folder, 0))
        self.view.setCurrentIndex(index)
        self.view.edit(index)
        return folder

    def add_thing(self, thing: Thing, folder: str = "", own: bool | None = None) -> None:
        """A kept piece or a note comes to the shelf that is shown, or to one of them."""
        if own is not None and own != (self.place == self.OWN):
            self.show_place(self.OWN if own else self.PROJECT)
        if self.narrowed:
            self._show_all()
        self.here.things.append(thing)
        if folder:
            self.here.give([thing.id], folder=folder)
        self._changed()
        self._reveal(self._row_of_thing(thing))

    def add_own(self, item: MediaItem, thumb: QPixmap | None = None, folder: str = "") -> None:
        """A file that is always here. The same file is only there once."""
        there = next((f for f in self.own.files if str(f.path).lower() == str(item.path).lower()), None)
        if there is None:
            there = item.model_copy(update={"id": new_id()}) if self.model.find(item.id) else item
            self.own.files.append(there)
            self._own_rows[there.id] = Row(there.path, there, thumb)
        if folder and self.own.folder(folder):
            self.own.give([there.id], folder=folder)
        self._later.start()
        if self.place == self.OWN:
            self.rebuild()

    def replace_own(self, media_id: str, found: MediaItem) -> None:
        """The file was somewhere else."""
        item = found.model_copy(update={"id": media_id})
        self.own.files = [item if f.id == media_id else f for f in self.own.files]
        self._own_rows[media_id] = Row(item.path, item)
        self._later.start()
        if self.place == self.OWN:
            self.rebuild()
            self.thumbs_wanted.emit([item])

    def _renamed(self, line: Line, name: str) -> None:
        if isinstance(line, Head):
            self.here.change_folder(line.id, name=name)
        else:
            self.here.change_thing(line.id, name=name)
        QTimer.singleShot(0, self, self._changed)  # the box for the name has to close first

    def rename(self, line: Line) -> None:
        self.view.edit(self.lines.place(line))

    def remove_current(self) -> None:
        """What is selected leaves this place. A folder leaves what is in it."""
        line = self._line(self.view.currentIndex())
        if isinstance(line, Head):
            self.here.drop_folder(line.id)
            self._changed()
            return
        rows = self.chosen()
        files = [r.item for r in rows if r.item and not r.thing] if self.place == self.PROJECT else []
        gone = [r for r in rows if r.item not in files and r.id]
        for item in files:
            self.remove_clicked.emit(item)
        precious = [r for r in gone if r.kind == "piece" or r.kind == "note" and r.thing.text.strip()]
        what = f"“{precious[0].name}”" if len(precious) == 1 else f"these {len(precious)} things"
        if gone and (not precious or self.sure(f"Delete {what}? You can't get it back." if len(precious) == 1 else f"Delete {what}? You can't get them back.")):
            self.here.drop([r.id for r in gone])
            for row in gone:
                self._things.pop(row.id, None)
                self._own_rows.pop(row.id, None)
            self._changed()

    # Menus

    def _show_all(self) -> None:
        self.kind, self.color, self.starred = "", "", False
        self.search.clear()
        self._show_filter()

    def _show_filter(self) -> None:
        self.filter.setIcon(icon("filter", theme.ACCENT if self.kind or self.color or self.starred else theme.TEXT))

    def _narrow(self, **what) -> None:
        for name, value in what.items():
            setattr(self, name, value)
        self._show_filter()
        self.rebuild()

    def _fill_filters(self) -> None:
        menu = self.filters
        menu.clear()

        def add(to: QMenu, name: str, on: bool, do, picture=None) -> None:
            action = to.addAction(name, do)
            action.setCheckable(True)
            action.setChecked(on)
            if picture:
                action.setIcon(picture)

        add(menu, "Show everything", not (self.kind or self.color or self.starred), lambda: self._narrow(kind="", color="", starred=False))
        for kind, name in KINDS.items():
            add(menu, name, self.kind == kind, lambda k=kind: self._narrow(kind="" if self.kind == k else k))
        menu.addSeparator()
        add(menu, "Only with a star", self.starred, lambda: self._narrow(starred=not self.starred))
        colors = menu.addMenu("Only with the color")
        for color, name in COLORS.items():
            add(colors, name, self.color == color, lambda c=color: self._narrow(color="" if self.color == c else c))
        menu.addSeparator()
        sorts = menu.addMenu("Sort")
        for sort, name in SORTS.items():
            add(sorts, name, self.sort == sort, lambda s=sort: (self._settings.set("resources_sort", s), self._narrow(sort=s)))

    def _fill_more(self, menu: QMenu | None = None, folder: str = "") -> None:
        if menu is None:
            menu = self.more
            menu.clear()
        menu.addAction(icon("add", theme.MUTED), "Import files…", lambda: self.import_into.emit(folder))
        menu.addAction(icon("folder_new", theme.MUTED), "New folder", lambda: self.new_folder())
        menu.addAction(icon("note", theme.MUTED), "New note", lambda: self.new_note(folder))
        if self.place == self.PROJECT:
            menu.addAction(icon("keep", theme.MUTED), "Keep what is selected on the timeline", self.keep_clicked.emit)

    def menu_for(self, line: Line | None) -> QMenu:
        menu = QMenu(self)
        if line is None:
            self._fill_more(menu)
        elif isinstance(line, Head):
            menu.addAction("Rename\tF2", lambda: self.rename(line))
            self._fill_colors(menu, line.folder.color, lambda c: (self.here.change_folder(line.id, color=c), self._changed()))
            menu.addAction("Import into this folder…", lambda: self.import_into.emit(line.id))
            menu.addAction("New note in it", lambda: self.new_note(line.id))
            menu.addSeparator()
            menu.addAction("Delete the folder, not what is in it", lambda: (self.here.drop_folder(line.id), self._changed()))
        elif line.id:
            rows = self.chosen()
            self._fill_row_menu(menu, line, rows if line in rows else [line])
        return menu

    def _fill_row_menu(self, menu: QMenu, row: Row, rows: list[Row]) -> None:
        own, ids = self.place == self.OWN, [r.id for r in rows if r.id]
        if len(rows) == 1:
            self._fill_single(menu, row)
        elif usable := [r for r in rows if r.item and not r.missing and r.item.plays]:
            menu.addAction("Add them to the timeline", lambda: [self.add_clicked.emit(r.item) for r in usable])
        menu.addSeparator()
        folders = menu.addMenu("Move to a folder")
        for folder in sorted(self.here.folders, key=lambda f: f.name.lower()):
            folders.addAction(icon("folder", theme.LABELS.get(folder.color, theme.MUTED)), folder.name.replace("&", "&&"), lambda f=folder.id: self._give(ids, folder=f))
        if self.here.folders:
            folders.addSeparator()
        folders.addAction("New folder", lambda: self.new_folder(ids))
        if any(self.here.tag(i).folder for i in ids):
            folders.addAction("Out of its folder" if len(ids) == 1 else "Out of their folders", lambda: self._give(ids, folder=""))
        self._fill_colors(menu, self.here.tag(row.id).color, lambda c: self._give(ids, color=c))
        starred = all(self.here.tag(i).star for i in ids)
        menu.addAction("Take the star away" if starred else "Give it a star" if len(ids) == 1 else "Give them a star", lambda: self._give(ids, star=not starred))
        if own:
            menu.addAction("Add to this project", lambda: [self.to_project_clicked.emit(r.thing or r.item) for r in rows])
        else:
            menu.addAction("Keep for every project", lambda: self.keep_always(rows))
        menu.addSeparator()
        menu.addAction("Delete" if row.thing else "Take away from here" if own else "Remove from project", self.remove_current if row in self.chosen() else lambda: (self.view.setCurrentIndex(self.lines.place(row)), self.remove_current()))

    def _fill_single(self, menu: QMenu, row: Row) -> None:
        if row.missing:
            menu.addAction("Locate file…", lambda: self.locate_clicked.emit(row.item))
        elif row.kind == "note":
            menu.addAction("Write", self.note_box.setFocus)
        elif row.kind == "piece":
            menu.addAction("Put into the video", lambda: self.put_clicked.emit(row.thing))
            menu.addAction("Rename\tF2", lambda: self.rename(row))
        else:
            item = row.item
            if item.plays:
                menu.addAction("Add to the timeline", lambda: self.add_clicked.emit(item))
            if item.flat or item.kind == "model":
                menu.addAction("Show over the video", lambda: (self.over_clicked if item.flat else self.add_clicked).emit(item))
            if item.plays:
                menu.addAction("Analyze", lambda: self.analyze_clicked.emit(item))
            if item.kind == "video":
                menu.addAction("Make shorts of this…", lambda: self.shorts_clicked.emit(item))
            if item.plays and item.has_audio:
                menu.addAction("Make a documentary of this…", lambda: self.documentary_clicked.emit(item))
                menu.addAction("Make a coding edit of this song…", lambda: self.coding_clicked.emit(item))
            menu.addAction("Show in folder", lambda: self.show_clicked.emit(item))

    def _fill_colors(self, menu: QMenu, now: str, use: Callable[[str], None]) -> None:
        colors = menu.addMenu("Color")
        for color, name in {"": "None", **COLORS}.items():
            action = colors.addAction(name, lambda c=color: use(c))
            action.setCheckable(True)
            action.setChecked(color == now)
            if color:
                action.setIcon(icon("dot", theme.LABELS[color]))

    def keep_always(self, rows: list[Row]) -> None:
        """Copies of these on the shelf for all projects. Files stay where they are."""
        for row in rows:
            if row.thing:
                needs = row.thing.piece.media_ids if row.thing.piece else ()
                files = tuple(r.item for r in self.model.rows if r.item and r.item.id in needs)
                self.own.things.append(row.thing.model_copy(update={"id": new_id(), "files": files}))
            elif row.item and not row.missing:
                self.add_own(row.item, row.thumb)
        self._later.start()
        self.notice.show_text("They are in “Always here” now." if len(rows) > 1 else "It is in “Always here” now.")
