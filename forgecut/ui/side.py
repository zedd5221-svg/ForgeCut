"""The right side: a tab for the file, its analysis, the subtitles, the edits and the chat."""

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QFormLayout, QScrollArea, QStackedWidget, QTabWidget, QWidget

from ..project.model import MediaItem
from .analysis import AnalysisPanel
from .subtitles import SubtitlesPanel
from .widgets import Empty, Panel, clock, file_size, label


def media_facts(item: MediaItem) -> list[tuple[str, str]]:
    facts = [("Length", clock(item.duration))]
    if item.kind == "video":
        shape = "Vertical" if item.vertical else "Square" if item.width == item.height else "Horizontal"
        rate = f"{item.fps:g} fps" + (", changes during the video" if item.variable_fps else "")
        facts += [("Picture", f"{item.width} × {item.height}"), ("Shape", shape), ("Frame rate", rate), ("Video type", item.video_codec.upper())]
    if item.has_audio:
        channels = {1: "mono", 2: "stereo"}.get(item.channels, f"{item.channels} channels")
        facts.append(("Sound", f"{item.audio_codec.upper()}, {item.sample_rate / 1000:g} kHz, {channels}"))
    else:
        facts.append(("Sound", "None"))
    folder = str(item.path.parent).replace("\\", "\\\u200b")  # lets a long path continue on the next line
    return [*facts, ("File size", file_size(item.size)), ("Folder", folder)]


class Inspector(QStackedWidget):
    def __init__(self):
        super().__init__()
        self._facts = QWidget()
        self._form = QFormLayout(self._facts)
        self._form.setContentsMargins(4, 12, 4, 4)
        self._form.setHorizontalSpacing(16)
        self._form.setVerticalSpacing(10)
        self._form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft)
        scroll = QScrollArea(widgetResizable=True)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        scroll.setWidget(self._facts)
        self.addWidget(Empty("sliders", "Nothing selected", "Select a file to see its details."))
        self.addWidget(scroll)

    def show_item(self, item: MediaItem | None) -> None:
        while self._form.rowCount():
            self._form.removeRow(0)
        for name, value in media_facts(item) if item else []:
            shown = label(value, wrap=True)
            self._form.addRow(label(name, "muted"), shown)
        self.setCurrentIndex(1 if item else 0)


class SidePanel(Panel):
    def __init__(self):
        super().__init__()
        self.inspector = Inspector()
        self.analysis = AnalysisPanel()
        self.subtitles = SubtitlesPanel()
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setDrawBase(False)
        self.tabs.tabBar().setExpanding(False)
        self.tabs.addTab(self.inspector, "Inspector")
        self.tabs.addTab(self.analysis, "Analysis")
        self.tabs.addTab(self.subtitles, "Subtitles")
        self.tabs.addTab(Empty("list", "No edits yet", "Every cut, subtitle and effect will be listed here. Coming in Phase 6."), "Edits")
        self.tabs.addTab(Empty("chat", "AI Chat", "Ask for changes in your own words. Coming in Phase 7."), "Chat")
        self.body.setContentsMargins(8, 4, 8, 8)
        self.body.addWidget(self.tabs)


class TimelinePlace(Panel):
    def __init__(self):
        super().__init__()
        self.setMinimumHeight(120)
        self.body.addWidget(Empty("timeline", "Timeline", "Your clips and every edit will show here. Coming in Phase 5."))
