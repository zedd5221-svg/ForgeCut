"""The Download window: paste links, choose the quality, and watch the queue."""

import shutil
from pathlib import Path

from PySide6.QtCore import QRect, QStandardPaths, Qt, Signal
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPainterPath, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QFileDialog, QFrame, QHBoxLayout, QPlainTextEdit, QProgressBar, QScrollArea, QStackedWidget, QVBoxLayout, QWidget,
)

from .. import APP_NAME
from ..core.settings import Settings
from ..downloader.links import read_links
from ..downloader.queue import Download, DownloadQueue, State
from ..downloader.ytdlp import BEST, installed_version
from . import theme
from .icons import icon
from .widgets import Button, Empty, Notice, OneLine, clock, file_size, label, show_in_folder

LOW_SPACE = 5 * 1024**3


class Picture(QWidget):
    def __init__(self):
        super().__init__()
        self.setFixedSize(112, 63)
        self._picture: QPixmap | None = None

    def show_data(self, data: bytes) -> None:
        picture = QPixmap()
        if picture.loadFromData(data):
            self._picture = picture
            self.update()

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        shape = QPainterPath()
        shape.addRoundedRect(self.rect(), 5, 5)
        painter.fillPath(shape, QColor(theme.STAGE))
        painter.setClipPath(shape)
        spot = QRect(0, 0, 24, 24)
        if self._picture:
            spot.setSize(self._picture.size().scaled(self.size(), Qt.AspectRatioMode.KeepAspectRatio))
        spot.moveCenter(self.rect().center())
        if self._picture:
            painter.drawPixmap(spot, self._picture)
        else:
            icon("film", theme.MUTED).paint(painter, spot)


class Card(QFrame):
    """One video in the queue."""

    start_clicked = Signal(object)  # Download
    cancel_clicked = Signal(object)
    remove_clicked = Signal(object)
    show_clicked = Signal(object)

    def __init__(self, item: Download):
        super().__init__()
        self.setObjectName("card")
        self.item = item
        self.picture = Picture()
        self.title = OneLine("cardTitle")
        self.facts = OneLine("muted")
        self.status = label(name="muted", wrap=True)
        self.bar = QProgressBar(textVisible=False)
        self.bar.setAccessibleName("Download progress")
        self.quality = QComboBox()
        self.quality.setAccessibleName("Quality")
        self.quality.currentIndexChanged.connect(self._quality_chosen)
        self.start = Button("Download", "download")
        self.start.clicked.connect(lambda: self.start_clicked.emit(item))
        self.cancel = Button("Cancel")
        self.cancel.clicked.connect(lambda: self.cancel_clicked.emit(item))
        self.show_file = Button("Show in folder", "open")
        self.show_file.clicked.connect(lambda: self.show_clicked.emit(item))
        self.remove = Button(icon_name="close", tip="Remove from this list")
        self.remove.clicked.connect(lambda: self.remove_clicked.emit(item))

        middle = QVBoxLayout()
        middle.setSpacing(3)
        middle.addStretch()
        for part in (self.title, self.facts, self.bar, self.status):
            middle.addWidget(part)
        middle.addStretch()
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 10, 8, 10)
        row.setSpacing(12)
        row.addWidget(self.picture)
        row.addLayout(middle, 1)
        for part in (self.quality, self.start, self.cancel, self.show_file, self.remove):
            row.addWidget(part)
        item.changed.connect(self.refresh)
        item.picture_ready.connect(self.picture.show_data)
        self.refresh()

    def set_quality(self, quality: str) -> None:
        """Fill the choices once the video is known. Falls back to Best."""
        self.quality.blockSignals(True)
        self.quality.clear()
        for name, text in self.item.info.choices():
            self.quality.addItem(text, name)
        self.quality.setCurrentIndex(max(0, self.quality.findData(quality)))
        self.quality.blockSignals(False)
        self.item.quality = self.quality.currentData()

    def _quality_chosen(self, _index: int) -> None:
        self.item.quality = self.quality.currentData() or BEST

    def refresh(self) -> None:
        item, state, info = self.item, self.item.state, self.item.info
        self.title.setText(info.title if info else item.url)
        if info:
            length = [clock(info.duration).split(".")[0]] if info.duration else []
            self.facts.setText(" · ".join([info.site, *length, *([info.author] if info.author else [])]))
        self.facts.setVisible(bool(info))

        ready = info is not None and state in (State.READY, State.FAILED)
        self.quality.setVisible(ready)
        self.start.setVisible(state in (State.READY, State.FAILED))
        self.start.setText("Try again" if state is State.FAILED else "Download")
        self.cancel.setVisible(item.active)
        self.show_file.setVisible(state is State.DONE)
        self.remove.setVisible(not item.active)

        busy = state is State.DOWNLOADING
        self.bar.setVisible(busy)
        if busy:
            fraction = None if item.progress.finishing else item.progress.fraction
            self.bar.setRange(0, 0 if fraction is None else 1000)  # 0 to 0 shows "busy" without a made-up number
            if fraction is not None:
                self.bar.setValue(round(fraction * 1000))
        text = self._status_text()
        self.status.setText(text)
        self.status.setVisible(bool(text))
        name = "error" if state is State.FAILED else "muted"
        if self.status.objectName() != name:
            self.status.setObjectName(name)
            self.status.style().polish(self.status)

    def _status_text(self) -> str:
        item, progress = self.item, self.item.progress
        if item.state is State.LOOKING:
            return "Looking up the video…"
        if item.state is State.WAITING:
            return "Waiting for its turn"
        if item.state is State.DONE:
            return f"Saved as {item.file.name}"
        if item.state is not State.DOWNLOADING:
            return item.message
        if progress.finishing:
            return "Finishing the file…"
        if progress.fraction is None:
            return "Downloading…" if progress.speed else "Starting…"
        parts = [f"{progress.fraction:.0%}" + (f" of {file_size(progress.size)}" if progress.size else "")]
        if progress.speed:
            parts.append(f"{file_size(int(progress.speed))}/s")
        return " · ".join(parts)


class DownloadsWindow(QDialog):
    """Can stay open while editing. Downloads go on when it is closed."""

    file_ready = Signal(Path)  # a finished video that belongs in the project

    def __init__(self, settings: Settings, parent: QWidget):
        super().__init__(parent)
        self.settings = settings
        self.queue = DownloadQueue(self)
        self.cards: dict[Download, Card] = {}
        self.setWindowTitle(f"Download videos - {APP_NAME}")
        self.resize(820, 640)
        self.setMinimumSize(680, 480)

        page = QVBoxLayout(self)
        page.setContentsMargins(16, 16, 16, 16)
        page.setSpacing(10)
        title = label("YouTube or TikTok links, one on each line", "panelTitle")
        self.links = QPlainTextEdit()
        self.links.setPlaceholderText("Paste links here")
        self.links.setFixedHeight(76)
        self.links.setTabChangesFocus(True)
        title.setBuddy(self.links)
        self.find = Button("Find videos", primary=True, tip="Look up the links (Ctrl+Enter)")
        self.find.clicked.connect(self.find_videos)
        for keys in ("Ctrl+Return", "Ctrl+Enter"):
            QShortcut(QKeySequence(keys), self, self.find_videos)
        page.addWidget(title)
        page.addWidget(self.links)
        under = QHBoxLayout()
        under.addWidget(label("Only download videos you own or have permission to use.", "muted"))
        under.addStretch()
        under.addWidget(self.find)
        page.addLayout(under)
        self.notice = Notice()
        page.addWidget(self.notice)

        self._list = QWidget()
        self._list_layout = QVBoxLayout(self._list)
        self._list_layout.setContentsMargins(0, 0, 4, 0)
        self._list_layout.setSpacing(8)
        self._list_layout.addStretch()
        scroll = QScrollArea(widgetResizable=True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        scroll.setWidget(self._list)
        self._pages = QStackedWidget()
        self._pages.addWidget(Empty("download", "No downloads yet", "Paste a link above. You can choose the quality before it downloads."))
        self._pages.addWidget(scroll)
        page.addWidget(self._pages, 1)

        self._folder = OneLine()
        self._space = label(name="muted")
        change = Button("Change folder", "open")
        change.clicked.connect(self.choose_folder)
        self.start_all = Button("Download all", "download", primary=True)
        self.start_all.clicked.connect(self.download_all)
        where = QHBoxLayout()
        where.setSpacing(10)
        where.addWidget(label("Save to", "muted"))
        where.addWidget(self._folder, 1)
        where.addWidget(self._space)
        where.addWidget(change)
        page.addLayout(where)

        self.add_to_project = QCheckBox("Add finished videos to the open project")
        self.add_to_project.setChecked(settings.get("download_to_project", True))
        self.add_to_project.toggled.connect(lambda on: settings.set("download_to_project", on))
        self._version = label(name="muted")
        self.update_button = Button("Update yt-dlp", tip="Do this when downloads stop working")
        self.update_button.clicked.connect(self._update)
        last = QHBoxLayout()
        last.setSpacing(10)
        last.addWidget(self.add_to_project)
        last.addStretch()
        last.addWidget(self._version)
        last.addWidget(self.update_button)
        last.addWidget(self.start_all)
        page.addLayout(last)

        self.queue.added.connect(self._add_card)
        self.queue.removed.connect(self._remove_card)
        self.queue.changed.connect(self._refresh)
        self.queue.finished.connect(self._finished)
        self.queue.updated.connect(self._updated)
        self._show_version()
        self._refresh()

    # Links

    def find_videos(self) -> None:
        links, problems = read_links(self.links.toPlainText())
        self.notice.hide()
        added = self.queue.look_up(links)
        if links and not added:
            problems.append("Those videos are already in the list")
        if links:
            self.links.clear()
        if problems:
            more = [f"…and {len(problems) - 4} more"] if len(problems) > 4 else []
            self.notice.show_text("\n".join([*problems[:4], *more]))
        elif not links:
            self.notice.show_text("Paste a YouTube or TikTok link first.")
        self.links.setFocus()

    def _add_card(self, item: Download) -> None:
        card = self.cards[item] = Card(item)
        card.start_clicked.connect(self._start)
        card.cancel_clicked.connect(self.queue.cancel)
        card.remove_clicked.connect(self.queue.remove)
        card.show_clicked.connect(lambda d: show_in_folder(d.file))
        self._list_layout.insertWidget(self._list_layout.count() - 1, card)

    def _remove_card(self, item: Download) -> None:
        card = self.cards.pop(item)
        self._list_layout.removeWidget(card)
        card.hide()
        card.deleteLater()

    # Folder

    def folder(self) -> Path:
        if saved := self.settings.get("download_folder"):
            return Path(saved)
        videos = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.MoviesLocation)
        return Path(videos) / APP_NAME / "Downloads"

    def choose_folder(self) -> None:
        start = next((p for p in (self.folder(), *self.folder().parents) if p.is_dir()), Path.home())
        if path := QFileDialog.getExistingDirectory(self, "Save downloads to", str(start)):
            self.set_folder(Path(path))

    def set_folder(self, folder: Path) -> None:
        self.settings.set("download_folder", str(folder))
        self._show_folder()

    def _show_folder(self) -> None:
        folder = self.folder()
        self._folder.setText(str(folder))
        place = next((p for p in (folder, *folder.parents) if p.is_dir()), None)
        free = shutil.disk_usage(place).free if place else 0
        low = free < LOW_SPACE
        self._space.setText(f"Only {file_size(free)} free" if low else f"{file_size(free)} free")
        if self._space.objectName() != (name := "warningText" if low else "muted"):
            self._space.setObjectName(name)
            self._space.style().polish(self._space)

    # Downloads

    def _start(self, item: Download) -> None:
        if item.info:
            self.settings.set("download_quality", item.quality)  # the next videos start with this choice
        self.queue.start(item, self.folder())

    def download_all(self) -> None:
        for item in [d for d in self.queue.items if d.state is State.READY]:
            self.queue.start(item, self.folder())

    def _refresh(self) -> None:
        for item, card in self.cards.items():
            if item.info and not card.quality.count():
                card.set_quality(self.settings.get("download_quality", BEST))
        self._pages.setCurrentIndex(1 if self.cards else 0)
        ready = sum(d.state is State.READY for d in self.queue.items)
        self.start_all.setEnabled(ready > 0)
        self.start_all.setText(f"Download all ({ready})" if ready > 1 else "Download all")
        self.update_button.setEnabled(not self.queue.busy)

    def _finished(self, item: Download) -> None:
        self._show_folder()
        if self.add_to_project.isChecked():
            self.file_ready.emit(item.file)

    # Updating yt-dlp

    def _show_version(self) -> None:
        self._version.setText(f"yt-dlp {installed_version()}")

    def _update(self) -> None:
        self.notice.hide()
        self.queue.update_ytdlp()
        self._version.setText("Updating yt-dlp…")
        self._refresh()

    def _updated(self, _worked: bool, message: str) -> None:
        self._show_version()
        self.notice.show_text(message)
        self._refresh()

    def showEvent(self, event):
        super().showEvent(event)
        self._show_folder()
        self.links.setFocus()
