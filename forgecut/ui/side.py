"""The right side: a tab for what is selected, the analysis, the subtitles, the edits and the chat."""

from collections.abc import Callable

from PySide6.QtWidgets import QTabWidget

from .analysis import AnalysisPanel
from .commands import Commands
from .edit_list import EditsPanel
from .inspector import Inspector
from .subtitles import SubtitlesPanel
from .widgets import Empty, Panel


class SidePanel(Panel):
    def __init__(self, commands: Commands, words: Callable[[str], list], facts: Callable[[], tuple]):
        """`words` gives the words of a media file. `facts` is what the check for problems needs."""
        super().__init__()
        self.inspector = Inspector(commands)
        self.analysis = AnalysisPanel()
        self.subtitles = SubtitlesPanel(commands, words)
        self.edits = EditsPanel(commands, facts)
        self.edits.edits.opened.connect(lambda: self.tabs.setCurrentWidget(self.inspector))
        self.tabs = QTabWidget()
        self.tabs.setDocumentMode(True)
        self.tabs.tabBar().setDrawBase(False)
        self.tabs.tabBar().setExpanding(False)
        self.tabs.addTab(self.inspector, "Inspector")
        self.tabs.addTab(self.analysis, "Analysis")
        self.tabs.addTab(self.subtitles, "Subtitles")
        self.tabs.addTab(self.edits, "Edits")
        self.tabs.addTab(Empty("chat", "AI Chat", "Ask for changes in your own words. Coming in Phase 7."), "Chat")
        self.body.setContentsMargins(8, 4, 8, 8)
        self.body.addWidget(self.tabs)
