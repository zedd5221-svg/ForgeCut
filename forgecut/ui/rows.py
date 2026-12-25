"""A list with two lines of text in every row, and small buttons at its end. Rows are painted, not
made of widgets, so a list of thousands stays quick."""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from PySide6.QtCore import QAbstractListModel, QEvent, QItemSelection, QItemSelectionModel, QModelIndex, QRect, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter
from PySide6.QtWidgets import QAbstractItemView, QListView, QStyle, QStyledItemDelegate, QToolTip

from . import theme
from .icons import icon

ICON = 28  # the width of a small button


@dataclass(frozen=True)
class RowLook:
    title: str
    under: str = ""
    time: str = ""
    color: str = theme.MUTED  # of the mark at the left
    dim: bool = False  # turned off
    icons: tuple[tuple[str, str, str], ...] = ()  # name, color and tooltip


class RowModel(QAbstractListModel):
    def __init__(self, look: Callable[[Any], RowLook]):
        super().__init__()
        self.rows: list = []
        self._look = look

    def rowCount(self, parent=QModelIndex()):
        return 0 if parent.isValid() else len(self.rows)

    def look(self, number: int) -> RowLook:
        return self._look(self.rows[number])

    def data(self, index, role=Qt.ItemDataRole.DisplayRole):
        if index.isValid() and role in (Qt.ItemDataRole.DisplayRole, Qt.ItemDataRole.AccessibleTextRole):
            look = self.look(index.row())
            return ", ".join(part for part in (look.time, look.title, look.under) if part)
        return None

    def change(self, rows: list) -> None:
        """Only what is different, so the list keeps its place."""
        if len(rows) == len(self.rows):
            changed = [n for n, (a, b) in enumerate(zip(self.rows, rows)) if a != b]
            self.rows = rows
            if changed:
                self.dataChanged.emit(self.index(changed[0]), self.index(changed[-1]))
        else:
            self.beginResetModel()
            self.rows = rows
            self.endResetModel()


class _Painter(QStyledItemDelegate):
    def sizeHint(self, _option, _index):
        return QSize(100, 48)

    def paint(self, painter: QPainter, option, index):
        look, box = index.model().look(index.row()), option.rect
        chosen = bool(option.state & QStyle.StateFlag.State_Selected)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        if chosen or option.state & QStyle.StateFlag.State_MouseOver:
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(QColor(theme.ACCENT_SOFT if chosen else theme.RAISED))
            painter.drawRoundedRect(box.adjusted(0, 1, 0, -1), 5, 5)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(theme.DISABLED if look.dim else look.color))
        painter.drawRoundedRect(QRectF(box.left() + 4, box.top() + 9, 3, box.height() - 18), 1.5, 1.5)
        for number, (name, color, _) in enumerate(look.icons):
            icon(name, color).paint(painter, icon_box(box, len(look.icons), number).adjusted(6, 6, -6, -6))
        font = QFont(option.font)
        font.setPixelSize(theme.BODY)
        inside = box.adjusted(14, 6, -8 - ICON * len(look.icons), -6)
        font.setStrikeOut(look.dim)
        painter.setFont(font)
        painter.setPen(QColor(theme.MUTED if look.dim else theme.TEXT))
        painter.drawText(inside, Qt.AlignmentFlag.AlignTop, QFontMetrics(font).elidedText(look.title, Qt.TextElideMode.ElideRight, inside.width()))
        font.setStrikeOut(False)
        font.setPixelSize(theme.SMALL)
        painter.setFont(font)
        small = QFontMetrics(font)
        under, at = inside.adjusted(0, 0, 0, 0), 0
        if look.time:
            painter.setPen(QColor(theme.MUTED))
            painter.drawText(under, Qt.AlignmentFlag.AlignBottom, look.time)
            at = small.horizontalAdvance(look.time) + 10
        painter.setPen(QColor(theme.MUTED))
        painter.drawText(under.adjusted(at, 0, 0, 0), Qt.AlignmentFlag.AlignBottom, small.elidedText(look.under, Qt.TextElideMode.ElideRight, inside.width() - at))
        painter.restore()


def icon_box(row: QRect, count: int, number: int) -> QRect:
    return QRect(row.right() - 4 - ICON * (count - number), row.center().y() - ICON // 2, ICON, ICON)


class RowList(QListView):
    picked = Signal()  # the user chose other rows
    opened = Signal(int)  # double-click or Enter
    icon_clicked = Signal(int, int)  # row, number of the button

    def __init__(self, look: Callable[[Any], RowLook], many: bool = False):
        super().__init__()
        self.rows = RowModel(look)
        self.setModel(self.rows)
        self.setItemDelegate(_Painter(self))
        self.setUniformItemSizes(True)
        self.setMouseTracking(True)
        self.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection if many else QAbstractItemView.SelectionMode.SingleSelection)
        self.setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._showing = False
        self.selectionModel().selectionChanged.connect(lambda *_: None if self._showing else self.picked.emit())

    def chosen(self) -> list[int]:
        return sorted(index.row() for index in self.selectionModel().selectedIndexes())

    def show_rows(self, rows: list) -> None:
        self._showing = True
        self.rows.change(rows)
        self._showing = False

    def show_chosen(self, numbers: list[int], scroll: bool = True) -> None:
        if numbers == self.chosen():
            return
        self._showing = True
        area = QItemSelection()
        for number in numbers:
            area.select(self.rows.index(number), self.rows.index(number))
        self.selectionModel().select(area, QItemSelectionModel.SelectionFlag.ClearAndSelect)
        if numbers:
            self.selectionModel().setCurrentIndex(self.rows.index(numbers[0]), QItemSelectionModel.SelectionFlag.NoUpdate)
            if scroll:
                self.scrollTo(self.rows.index(numbers[0]))
        self._showing = False

    def icon_at(self, spot) -> tuple[int, int] | None:
        index = self.indexAt(spot)
        if index.isValid():
            count, box = len(self.rows.look(index.row()).icons), self.visualRect(index)
            for number in range(count):
                if icon_box(box, count, number).contains(spot):
                    return index.row(), number
        return None

    def mousePressEvent(self, event):
        found = self.icon_at(event.position().toPoint())
        if found and event.button() == Qt.MouseButton.LeftButton:
            self.icon_clicked.emit(*found)
        else:
            super().mousePressEvent(event)

    def mouseDoubleClickEvent(self, event):
        if found := self.icon_at(event.position().toPoint()):
            self.icon_clicked.emit(*found)  # a quick second click on a button is another click
        elif event.button() == Qt.MouseButton.LeftButton and (index := self.indexAt(event.position().toPoint())).isValid():
            self.opened.emit(index.row())  # Qt's own signal is lost when the first click changed the list

    def mouseMoveEvent(self, event):
        if not event.buttons():
            self.viewport().setCursor(Qt.CursorShape.PointingHandCursor if self.icon_at(event.position().toPoint()) else Qt.CursorShape.ArrowCursor)
        super().mouseMoveEvent(event)

    def viewportEvent(self, event):
        if event.type() == QEvent.Type.ToolTip:
            index, found = self.indexAt(event.pos()), self.icon_at(event.pos())
            text = self.rows.look(found[0]).icons[found[1]][2] if found else self._full(index.row()) if index.isValid() else ""
            QToolTip.showText(event.globalPos(), text, self.viewport()) if text else QToolTip.hideText()
            return True
        return super().viewportEvent(event)

    def _full(self, number: int) -> str:
        look = self.rows.look(number)
        return "\n".join(part for part in (look.title, look.under) if part)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.currentIndex().isValid():
            self.opened.emit(self.currentIndex().row())
        else:
            super().keyPressEvent(event)
