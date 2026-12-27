"""Many videos at once: one template, one queue."""

from pathlib import Path

from PySide6.QtCore import QRect, QSize, Qt, QUrl, Signal
from PySide6.QtGui import QColor, QDesktopServices, QPainter
from PySide6.QtWidgets import QAbstractItemView, QFileDialog, QListWidget, QListWidgetItem, QStackedWidget, QStyle, QStyledItemDelegate, QWidget

from ..core.settings import Settings
from ..extras.making import DONE, FAILED, STOPPED, Maker, Task
from ..extras.style import Style
from ..media.importer import media_in
from ..media.probe import VIDEO_TYPES
from . import theme
from .extra import Extra, column_of, line_of
from .making import RecipeBox, told_of
from .widgets import Button, Empty, Notice, label

TASK = Qt.ItemDataRole.UserRole


class TaskRow(QStyledItemDelegate):
    """The name of a video, how far it is, and a bar."""

    def sizeHint(self, _option, _index) -> QSize:
        return QSize(200, 52)

    def paint(self, painter: QPainter, option, index) -> None:
        task: Task = index.data(TASK)
        painter.save()
        box = option.rect
        if option.state & QStyle.StateFlag.State_Selected:
            painter.fillRect(box, QColor(theme.ACCENT_SOFT))
        inside = box.adjusted(12, 6, -12, -6)
        painter.setPen(QColor(theme.TEXT))
        painter.drawText(QRect(inside.x(), inside.y(), inside.width(), 20), Qt.AlignmentFlag.AlignVCenter, painter.fontMetrics().elidedText(task.name, Qt.TextElideMode.ElideMiddle, inside.width()))
        font = painter.font()
        font.setPixelSize(theme.SMALL)
        painter.setFont(font)
        painter.setPen(QColor(theme.DANGER if task.stage == FAILED else theme.QUIET if task.stage == DONE else theme.MUTED))
        painter.drawText(QRect(inside.x(), inside.y() + 20, inside.width(), 16), Qt.AlignmentFlag.AlignVCenter, painter.fontMetrics().elidedText(told_of(task), Qt.TextElideMode.ElideRight, inside.width()))
        if not task.over and task.done > 0:
            bar = QRect(inside.x(), inside.bottom() - 1, inside.width(), 3)
            painter.fillRect(bar, QColor(theme.BORDER))
            painter.fillRect(QRect(bar.x(), bar.y(), round(bar.width() * task.done), 3), QColor(theme.ACCENT))
        painter.restore()


class BatchWindow(Extra):
    open_wanted = Signal(object)  # Path of a project

    def __init__(self, settings: Settings, maker: Maker, model, card, parent: QWidget | None = None):
        super().__init__("Many videos at once", parent)
        self.setAcceptDrops(True)
        self._settings, self._maker, self._model, self._card = settings, maker, model, card
        self._mine = False  # whether the maker works for this window
        maker.changed.connect(self._changed)
        maker.finished.connect(self._finished)
        self.notice = Notice()
        self.list = QListWidget()
        self.list.setAccessibleName("Videos")
        self.list.setItemDelegate(TaskRow(self.list))
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.ExtendedSelection)
        self.list.itemSelectionChanged.connect(self._show_buttons)
        self.list.itemDoubleClicked.connect(self._open_item)
        self._pages = QStackedWidget()
        choose = Button("Add videos…", "add")
        choose.clicked.connect(self._choose_files)
        self._pages.addWidget(Empty("layers", "No videos yet", "Drop videos or folders here. Every one of them is analyzed, edited and exported with the same template.", choose))
        self._pages.addWidget(self.list)
        self.add = Button("Add videos…", "add")
        self.add.clicked.connect(self._choose_files)
        self.add_folder = Button("Add a folder…", "folder")
        self.add_folder.clicked.connect(self._choose_folder)
        self.remove = Button("Remove", "trash", tip="Takes it off this list. The file stays where it is")
        self.remove.clicked.connect(self._remove)
        self.open_project = Button("Open the project", "open", tip="To change the edit of this video by hand")
        self.open_project.clicked.connect(lambda: self._open_item(self.list.currentItem()))
        self.options = RecipeBox(settings, "batch", False, "ForgeCut")
        self.options.changed.connect(self._show_buttons)
        self._told = label(name="muted", wrap=True)
        self.folder = Button("Open folder", "folder")
        self.folder.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(self.options.folder))))
        self.stop = Button("Stop", "stop")
        self.stop.clicked.connect(self._stop)
        self.close_button = Button("Close")
        self.close_button.clicked.connect(self.reject)
        self.start = Button("Make them", "magic", primary=True)
        self.start.clicked.connect(self.begin)
        column_of(
            self, label("The original files are never changed. You can close this window while it works.", "muted", wrap=True), self.notice, (self._pages, 1),
            line_of(self.add, self.add_folder, self.remove, None, self.open_project), self.options, line_of((self._told, 1), self.folder, self.stop, self.close_button, self.start),
        )  # fmt: skip
        self.tidy()

    def open_for(self, style: Style | None = None) -> None:
        self.notice.hide()
        if not self._mine:
            self.options.load(style)
        self.fit(760, 720)
        self._show_buttons()
        self.show()
        self.raise_()

    @property
    def tasks(self) -> list[Task]:
        return [self.list.item(n).data(TASK) for n in range(self.list.count())]

    # The list

    def take(self, paths) -> None:
        """Files and folders. What is there already is not added again."""
        have = {str(t.path).lower() for t in self.tasks if not t.over}
        fresh = [p for p in dict.fromkeys(media_in([Path(p) for p in paths])) if p.suffix.lower() in VIDEO_TYPES and str(p).lower() not in have]
        for path in fresh:
            item = QListWidgetItem()
            task = Task(path.stem, path)
            item.setData(TASK, task)
            item.setData(Qt.ItemDataRole.AccessibleTextRole, task.name)
            self.list.addItem(item)
        if not fresh:
            self.notice.show_text("There are no new videos in it.")
        else:
            self.notice.hide()
        self._show_buttons()

    def dragEnterEvent(self, event) -> None:
        if not self._mine and event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event) -> None:
        event.acceptProposedAction()
        self.take([url.toLocalFile() for url in event.mimeData().urls() if url.isLocalFile()])

    def _choose_files(self) -> None:
        paths, _ = QFileDialog.getOpenFileNames(self, "Choose videos", "", f"Videos ({' '.join(f'*{t}' for t in VIDEO_TYPES)})")
        if paths:
            self.take(paths)

    def _choose_folder(self) -> None:
        if folder := QFileDialog.getExistingDirectory(self, "Choose a folder with videos"):
            self.take([folder])

    def _remove(self) -> None:
        for item in self.list.selectedItems():
            self.list.takeItem(self.list.row(item))
        self._show_buttons()

    def _open_item(self, item: QListWidgetItem | None) -> None:
        task = item.data(TASK) if item else None
        if task and task.project and task.project.is_file():
            self.open_wanted.emit(task.project)

    def _show_buttons(self) -> None:
        tasks, now = self.tasks, self.list.currentItem()
        waiting = sum(not t.over or t.stage == STOPPED for t in tasks)
        self._pages.setCurrentIndex(1 if tasks else 0)
        for part in (self.add, self.add_folder, self.options):
            part.setEnabled(not self._mine)
        self.remove.setEnabled(not self._mine and bool(self.list.selectedItems()))
        task = now.data(TASK) if now else None
        self.open_project.setEnabled(bool(task and task.project))
        self.stop.setVisible(self._mine)
        self.start.setVisible(not self._mine)
        self.start.setText(f"Make {waiting} video{'s' * (waiting != 1)}" if waiting else "Make them")
        self.start.setEnabled(waiting > 0 and self.options.makes_something and not self._maker.busy)
        self.folder.setVisible(any(t.stage == DONE for t in tasks))
        if not self._mine and self._maker.busy:
            self._told.setText("ForgeCut is still making your shorts. This can start after them.")

    # Working

    def begin(self) -> None:
        if self._maker.busy:
            return
        for n in range(self.list.count()):  # those that were stopped are tried again
            old: Task = self.list.item(n).data(TASK)
            if old.stage == STOPPED:
                self.list.item(n).setData(TASK, Task(old.name, old.path, old.item))
        self.notice.hide()
        self._mine = True
        self._show_buttons()
        self._show_count()
        self._maker.start([t for t in self.tasks if not t.over], self.options.recipe(self._model().id, self._card()))

    def _show_count(self) -> None:
        mine = self._maker.tasks if self._maker.busy else self.tasks
        done, failed = sum(t.stage == DONE for t in mine), sum(t.stage == FAILED for t in mine)
        self._told.setText(f"{done} of {len(mine)} are done" + (f", {failed} could not be made" if failed else "") + ".")

    def _changed(self, task: Task) -> None:
        if self._mine:
            self.list.viewport().update()
            self._show_count()

    def _finished(self) -> None:
        if self._mine:
            self._mine = False
            if self._maker.last_song:
                self._settings.set("last_song", self._maker.last_song)
            self._show_count()
        self._show_buttons()

    def _stop(self) -> None:
        self._maker.stop()
