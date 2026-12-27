"""The main window: puts the panels together and handles the project file."""

import base64
import logging
import random
import threading
from collections.abc import Callable, Iterable
from dataclasses import replace
from pathlib import Path

from PySide6.QtCore import QPoint, QPointF, QRectF, QSize, QStandardPaths, Qt, QUrl, Signal
from PySide6.QtGui import QAction, QDesktopServices, QKeySequence, QPixmap
from PySide6.QtWidgets import QFileDialog, QFrame, QHBoxLayout, QLabel, QMainWindow, QMenu, QMenuBar, QMessageBox, QSplitter, QStackedWidget, QVBoxLayout, QWidget

from .. import APP_NAME
from ..analysis.analyzer import Analyzer
from ..analysis.result import Analysis
from ..auto.edit import with_genre
from ..auto.overlays import Own, over_items, own_of
from ..auto.reframe import shaped
from ..auto.subtitles import tidy_words
from ..captions.layout import fits
from ..coding import make
from ..coding.make import Wishes
from ..core.paths import PROJECT_SUFFIX, log_dir
from ..core.settings import Settings
from ..downloader.queue import Download
from ..fx.sample import still
from ..fx.tryout import Place
from ..genres.genre import CLEAN
from ..genres.tryout import Video
from ..live.run import INSTANT, Entry, Run
from ..live.steps import Spot, Step
from ..media.importer import Importer, media_in
from ..media.probe import AUDIO_TYPES, IMAGE_TYPES, MEDIA_TYPES, MODEL_TYPES, VIDEO_TYPES
from ..plan.brand import apart, is_brand
from ..plan.changes import changes
from ..plan.effects import cleanup_of
from ..plan.edits import Gap, drop_media, used_by_clips
from ..plan.pieces import Piece
from ..plan.schema import Agent, Clip, EditPlan, GenreUse, MadeBy, new_id
from ..plan.timing import Arrangement, format_of, plays, span
from ..playback.loudness import Loudness
from ..playback.pictures import Scene
from ..project.versions import Version
from ..project.autosave import Autosave, find_lost
from ..project.editor import Editor
from ..project.model import MediaItem, Project
from ..project.resources import KEY, Thing, shelf_of
from ..project.store import ProjectError, open_project, save_project
from ..render.copies import Copies
from ..render.sound import Extra, sounds_of, speech_of
from . import theme
from .activity import ActivityPanel, fill_options
from .ai_settings import AISettings
from .assistant import Assistant
from .auto_edit import AutoEdit, Target
from .bottom import Bottom
from .coding import Base, CodingWindow, Wanted as WantedCode, keep_designs, last_designs
from .documentary import DocumentaryWindow, Wanted as WantedDocumentary
from .commands import Commands
from .dictionary import DictionaryWindow
from .downloads import DownloadsWindow
from .export import ExportWindow
from .extras import Extras
from .effects import EffectBrowser, Picked, as_image, as_jpeg
from .fusion import FusionPanel
from .genres import Chosen, GenreGallery
from .graph import Graph
from .handles import Handles
from .icons import logo
from .layers import LayersPanel
from .library import Library, Row
from .live import LiveView, in_picture, is_look
from .overlay import Overlay
from .pc_check import Choices, PCCheck
from .preview import SHAPES, Preview
from .replay import Recording, ReplayWindow
from .review import ReviewBar
from .side import SidePanel
from .timeline import Timeline, fill_fusion, fill_transitions
from .widgets import Button, label, show_in_folder

TYPES = {"video": VIDEO_TYPES, "audio": AUDIO_TYPES, "image": IMAGE_TYPES, "model": MODEL_TYPES}
KIND_NAMES = {"video": "Video", "audio": "Sound", "image": "Picture", "model": "3D model"}
PROJECT_FILTER = f"ForgeCut projects (*{PROJECT_SUFFIX})"

log = logging.getLogger(__name__)


def original(plan: EditPlan, media: dict[str, MediaItem]) -> EditPlan:
    """The files of an edit as they were, one after another."""
    ids = [m for m in dict.fromkeys(e.media_id for e in plan.video if not is_brand(e)) if m in media]
    return EditPlan(format=format_of(plan, media.get), video=tuple(Clip(media_id=m, start=0, end=media[m].duration) for m in ids))


def _patterns(types: tuple[str, ...]) -> str:
    return " ".join(f"*{t}" for t in types)


class MainWindow(QMainWindow):
    _regenred = Signal(object, object, object)  # the edit before, the edit in the other genre or None, and what was Chosen

    def __init__(self, settings: Settings):
        super().__init__()
        with theme.styled_once():
            self._build(settings)
        self._restore_view()
        self.preview.volume_changed.connect(lambda percent, muted: self.settings.set("volume", [percent, muted]))
        self._show_project_name()

    def _build(self, settings: Settings) -> None:
        self.settings = settings
        self.project = Project()
        self._relinking: dict[Path, str] = {}  # new path -> id of the media it stands in for
        self._failures: list[str] = []  # files the last import could not add
        self.importer = Importer(self)
        self.importer.probed.connect(self._probed)
        self.importer.failed.connect(self._import_failed)
        self.importer.thumb_ready.connect(self._thumb_ready)

        self.choices = Choices(settings)
        self.pc_check: PCCheck | None = None  # made when it is first opened
        self.analyzer = Analyzer(self)
        self.analyzer.changed.connect(self._analysis_changed)
        self.analyzer.failed.connect(self._analysis_failed)
        self.editor = Editor(self.project, self)
        self.editor.changed.connect(self._edit_changed)
        self.loudness = Loudness(self)
        self.copies = Copies(self)
        self.copies.changed.connect(self._show_edit)
        self.copies.progress.connect(lambda text, done: self.preview.note.setText(f"{text}… {done:.0%}" if text else ""))

        self.autosave = Autosave(lambda: self.project, self)
        self.library = Library(settings)
        self._into: dict[Path, str] = {}  # the folder in the resources for files that are being imported
        self._for_own: dict[Path, tuple[str, str]] = {}  # files for every project: the id of the one that was somewhere else, and a folder
        self.preview = Preview()
        self.commands = Commands(self.editor, self._media, lambda: self.preview.edit_position, self.analyzer.result, self)
        self.commands.said.connect(self._say)
        self.commands.go_to.connect(self._go_to)
        self._word_cache: dict[str, tuple] = {}
        self._speech_cache: dict[str, tuple] = {}
        self.assistant = Assistant(settings, self.editor, self._media, self._words_of, self.analyzer.result, self)
        self.side = SidePanel(self.commands, self._words_of, self._check_facts, self.assistant)
        self.side.chat.settings_wanted.connect(self.open_ai_settings)
        self.side.chat.analyze_wanted.connect(self._analyze_edit)
        self.side.chat.answered.connect(self._ai_edited)
        self.side.chat.undo_wanted.connect(self._undo_ai)
        self._glowing: EditPlan | None = None  # the plan whose changes glow
        self.timeline = Timeline(self.commands, self._media, self._snap_points, self._beats)
        self.timeline.sound_wanted.connect(self._sound_wanted)
        self.timeline.add_clicked.connect(lambda: self._add_to_timeline(self.preview.item))
        self.layers = LayersPanel(self.commands, self._media, self.timeline.fill_add_menu)
        self.fusion = FusionPanel(self.commands, self._scene)
        self.graph = Graph(self.commands)
        self.bottom = Bottom(self.commands, self.timeline, self.layers, self.fusion, self.graph)
        self.layers.seek.connect(self._go_to)
        self.layers.files_dropped.connect(self._dropped_on_layers)
        self.graph.seek.connect(self._go_to)
        self.fusion.file_wanted.connect(self._box_file)
        self._boxes_wanted: dict[Path, tuple[str, str]] = {}  # files for boxes of a Fusion effect, when they are imported: the effect and the box
        self.commands.open_fusion.connect(lambda: self.bottom.show_page(Bottom.FUSION))
        self.commands.node_changed.connect(self.bottom.show_graph)
        self.editor.selection_changed.connect(self.bottom.refresh)
        canvas = self.timeline.canvas
        canvas.seek.connect(self._go_to)
        canvas.gap_clicked.connect(self._preview_gap)
        canvas.edge_moved.connect(self._show_edge)
        canvas.drag_ended.connect(self.preview.back)
        canvas.line_opened.connect(self._fix_text)
        canvas.opened.connect(self._open_settings)
        canvas.dropped.connect(self._dropped_on_timeline)
        canvas.dropped_over.connect(self._dropped_over)
        self._heard: set[str] = set()  # music whose beats were asked for
        self._sounds_wanted: dict[Path, bool] = {}  # files that go to the timeline when they are imported; True for music
        self._then: dict[Path, list[Callable[[MediaItem], None]]] = {}  # what happens to a file when it is imported
        self._over_wanted: dict[Path, tuple] = {}  # pictures and clips that go over the video when they are imported; the rest for `_show_over`
        self.commands.browse.connect(self._browse)
        self.commands.browse_group.connect(lambda group: self._browse("effect", group=group))
        self.commands.model_wanted.connect(lambda: self._show_model(None))
        self.browsers: dict[str, EffectBrowser] = {}  # of the effects and the transitions, made when they are first opened
        self._changing: tuple[str, ...] = ()  # what the browser is open for
        self.commands.effect_file_wanted.connect(self._effect_file)
        self.commands.file_wanted.connect(lambda ids: self._show_over(None, tuple(ids)))
        self.preview.screen_view.dropped.connect(self._dropped_on_preview)
        self.preview.shape_wanted.connect(self.commands.set_shape)
        self.handles = Handles(self.preview.screen_view, self.commands, lambda: self.preview.shows_edit)
        self.preview.mode_changed.connect(lambda _: self.handles.refresh())
        self.preview.edit_moved.connect(self._edit_moved)
        self.library.add_clicked.connect(self._add_to_timeline)
        self.library.over_clicked.connect(lambda item: self._show_over(mine) if (mine := self._ours(item)) else None)
        self.library.import_clicked.connect(lambda: self._import_here(""))
        self.library.import_into.connect(self._import_here)
        self.library.put_clicked.connect(self._put)
        self.library.keep_clicked.connect(self._keep)
        self.library.to_project_clicked.connect(self._to_project)
        self.library.changed.connect(self._shelf_changed)
        self.library.thumbs_wanted.connect(self.importer.make_thumbs)
        self.library.sure = lambda question: self._ok_to(question, "Delete", "Keep")
        self.commands.fetch = self._things
        self.commands.keep_wanted.connect(self._keep)
        self.commands.code_wanted.connect(lambda effect, another: self.another_coding(effect) if another else self.open_coding(None, effect))
        self.library.selected.connect(self._select)
        self.library.clicked.connect(lambda item: self.preview.show_mode(False) if item else None)
        self.library.locate_clicked.connect(self.locate_media)
        self.library.show_clicked.connect(lambda item: show_in_folder(item.path))
        self.library.coding_clicked.connect(lambda item: self.open_coding(mine) if (mine := self._ours(item)) else None)
        self.library.shorts_clicked.connect(lambda item: self.extras.open_shorts(item))
        self.library.documentary_clicked.connect(lambda item: self.open_documentary(mine) if (mine := self._ours(item)) else None)
        self.library.analyze_clicked.connect(self.analyze)
        self.library.remove_clicked.connect(self.remove_media)
        self.preview.locate_clicked.connect(self.locate_media)

        self.side.analysis.analyze_clicked.connect(self._analyze_shown)
        self.side.analysis.cancel_clicked.connect(lambda: self.analyzer.cancel(self.preview.item.id))
        self.side.analysis.jump.connect(self.preview.seek_file)
        self.preview.moved.connect(self.side.analysis.follow)
        self.preview.mode_changed.connect(lambda _: self._show_analysis())
        self.preview.before_clicked.connect(self._show_before)
        self.preview.other_closed.connect(self._left_other)
        self.review = ReviewBar(self.commands)
        self.preview.under.addWidget(self.review)
        self.review.play_part.connect(self._play_part)
        self.review.fix_wanted.connect(self._fix_reviewed)
        self.side.subtitles.transcript.analyze_clicked.connect(self._analyze_edit)
        edits = self.side.edits
        edits.problems.locate.connect(lambda media_id: self.locate_media(self._media()[media_id]))
        edits.problems.fix_text.connect(lambda: self._fix_text(()))
        edits.problems.checked.connect(lambda problems: self.exports.show_problems(problems, sum(l.type == "overlay" and l.enabled and l.settings.stand_in for l in self.project.plan.layers)))
        edits.versions.preview.connect(self._preview_version)
        edits.versions.restore.connect(self._restore_version)

        self.downloads = DownloadsWindow(settings, self)
        self.downloads.file_ready.connect(lambda file: self.import_media([file]))
        self.downloads.queue.changed.connect(self._show_downloads)
        self.downloads.queue.failed.connect(self._download_failed)

        self.auto = AutoEdit(settings, self.analyzer, lambda: self.choices.model, lambda: self.choices.card, self.assistant, self, lambda: self.project.media)
        self.auto.settings_clicked.connect(self.open_ai_settings)
        self.auto.genre_clicked.connect(self._choose_genre)
        self.coding: CodingWindow | None = None  # made when it is first opened
        self.documentary: DocumentaryWindow | None = None
        self._coding_wanted = ""  # the id of a coding edit that waits for what is known about its song
        self.gallery: GenreGallery | None = None  # the one that was opened last
        self._galleries: dict[QWidget, GenreGallery] = {}  # one for this window, and one for Auto Edit
        self._regenred.connect(self._genre_ready)
        self.auto.finished_edit.connect(self._auto_edited)
        self.auto.review_clicked.connect(self.review_edits)
        self.auto.export_clicked.connect(self.export)
        self.auto.dictionary_clicked.connect(self.open_dictionary)
        self.auto.try_again_clicked.connect(self._auto_edit_again)
        self.exports = ExportWindow(settings, self)
        self.exports.look_clicked.connect(self._show_problems)
        self.extras = Extras(self)

        self.overlay = Overlay(self)
        self.live = LiveView(settings, self.editor, self.overlay, self._place_of, self._agents_home, canvas.light, self._go_to, lambda: self.preview.playing, self)
        self.activity = ActivityPanel(self.live)
        self.activity.closed.connect(self._show_library)
        self.activity.entry_clicked.connect(self._open_entry)
        self.activity.replay_clicked.connect(self.replay)
        self.activity.review_clicked.connect(self.review_edits)
        self.activity.again_clicked.connect(self._auto_edit_again)
        self.library.notice.shown.connect(self._show_library)
        self.side.chat.asking.connect(self.live.finish)
        self.side.chat.thinking.connect(self._think)
        edits.problems.checked.connect(self.live.look_at)
        canvas.seek.connect(lambda _: self._stop_following())
        self.live.moved.connect(self._agents_moved)
        self._ran: Recording | None = None  # the last run, for the replay

        self._build_menus()
        self._build_layout()
        self.setAcceptDrops(True)
        self.setMinimumSize(960, 600)

    # Building the window

    def _action(self, menu: QMenu, text: str, keys, slot) -> QAction:
        action = QAction(text, self, triggered=lambda *_: slot())
        if keys is not None:
            action.setShortcut(QKeySequence(keys))
        menu.addAction(action)
        return action

    def _build_menus(self) -> None:
        self._menus = QMenuBar()
        file = self._menus.addMenu("&File")
        self._action(file, "&New project", QKeySequence.StandardKey.New, self.new_project)
        self._action(file, "&Open project…", QKeySequence.StandardKey.Open, self.choose_project)
        self._recent = file.addMenu("Open &recent")
        self._recent.aboutToShow.connect(self._fill_recent)
        file.addSeparator()
        self._action(file, "&Save", QKeySequence.StandardKey.Save, self.save)
        self._action(file, "Save &as…", "Ctrl+Shift+S", self.save_as)
        file.addSeparator()
        self._action(file, "&Import media…", "Ctrl+I", self.choose_media)
        self._action(file, "&Download videos…", "Ctrl+D", self.open_downloads)
        file.addSeparator()
        self._action(file, "&Export video…", "Ctrl+Shift+E", self.export)
        file.addSeparator()
        self._action(file, "E&xit", None, self.close)

        edit = self._menus.addMenu("&Edit")
        self._undo = self._action(edit, "&Undo", QKeySequence.StandardKey.Undo, self.editor.undo)
        self._redo = self._action(edit, "&Redo", None, self.editor.redo)
        self._redo.setShortcuts([QKeySequence("Ctrl+Y"), QKeySequence("Ctrl+Shift+Z")])
        edit.addSeparator()
        self._action(edit, "Cu&t", QKeySequence.StandardKey.Cut, self.commands.cut)
        self._action(edit, "&Copy", QKeySequence.StandardKey.Copy, self.commands.copy)
        self._action(edit, "&Paste", QKeySequence.StandardKey.Paste, self.commands.paste)
        self._action(edit, "&Keep in the resources", "Ctrl+Shift+K", self._keep)
        self._action(edit, "Select &all", QKeySequence.StandardKey.SelectAll, self.commands.select_all)

        line = self._menus.addMenu("Ti&meline")
        self._action(line, "&Split at the playhead", Qt.Key.Key_S, self.commands.split)
        self._action(line, "&Duplicate", "Ctrl+Shift+D", self.commands.duplicate)
        self._action(line, "De&lete", QKeySequence.StandardKey.Delete, self._delete)
        self._action(line, "&Restore the removed part", None, self.commands.restore)
        self._action(line, "Add a s&ubtitle", None, self.commands.add_line)
        self._action(line, "Add a &zoom", Qt.Key.Key_Z, self.commands.add_zoom)
        self._action(line, "Add &music…", None, lambda: self._sound_wanted(True, None))
        self._action(line, "Add a sound &effect…", None, lambda: self._sound_wanted(False, None))
        self._action(line, "&Clean up the sound", None, self.commands.clean_sound)
        self._action(line, "Add a &picture or clip…", None, lambda: self._show_over(None))
        self._action(line, "Add a title or &motion graphic…", None, lambda: self._browse("effect", group="title"))
        self._action(line, "Add a 3&D model…", None, lambda: self._show_model(None))
        self._action(line, "Add an e&ffect…", Qt.Key.Key_F, lambda: self._browse("effect"))
        fused = line.addMenu("Add a Fusio&n effect")
        fused.aboutToShow.connect(lambda: fill_fusion(fused, self.commands))
        self._action(line, "Zoom and turn by &hand (X, Y, Z)", None, lambda: self.commands.add_effect("transform"))
        fill_transitions(line.addMenu("Add a &transition"), self.commands)
        self._action(line, "C&olors of the whole video", None, self.commands.color)
        self._action(line, "&Black bars, 2.39:1", None, self.commands.bars)
        shapes = line.addMenu("S&hape of the video")
        for to, name in SHAPES:
            self._action(shapes, name, None, lambda to=to: self.commands.set_shape(to))
        line.addSeparator()
        for number, (name, text) in enumerate(((Bottom.TIMELINE, "Show the timeline"), (Bottom.LAYERS, "Show the layers"), (Bottom.FUSION, "Show Fusion")), 1):
            self._action(line, text, f"Ctrl+{number}", lambda n=name: self.bottom.show_page(n))
        self._action(line, "Show or close the graph", "Ctrl+4", self.bottom.graph_button.click)
        self._action(line, "Go to the mark before", "Alt+Left", lambda: self.commands.step_mark(self.editor.selected, -1, "", self.commands.node))
        self._action(line, "Go to the next mark", "Alt+Right", lambda: self.commands.step_mark(self.editor.selected, 1, "", self.commands.node))
        line.addSeparator()
        closer = self._action(line, "Zoom &in", None, lambda: self.timeline.canvas.zoom_by(1.5))
        closer.setShortcuts([QKeySequence("+"), QKeySequence("="), QKeySequence("Ctrl++"), QKeySequence("Ctrl+=")])
        out = self._action(line, "Zoom &out", None, lambda: self.timeline.canvas.zoom_by(1 / 1.5))
        out.setShortcuts([QKeySequence("-"), QKeySequence("Ctrl+-")])
        self._action(line, "&Fit everything", "Shift+Z", self.timeline.canvas.fit)

        play = self._menus.addMenu("&Playback")
        self._action(play, "&Play or pause", Qt.Key.Key_Space, self.preview.toggle)
        self._action(play, "P&revious frame", Qt.Key.Key_Left, lambda: self.preview.step(-1))
        self._action(play, "&Next frame", Qt.Key.Key_Right, lambda: self.preview.step(1))
        self._action(play, "Go to &start", Qt.Key.Key_Home, self.preview.go_to_start)
        self._action(play, "Go to &end", Qt.Key.Key_End, self.preview.go_to_end)
        play.addSeparator()
        self._action(play, "Play &backward", Qt.Key.Key_J, self.preview.backward)
        self._action(play, "Pa&use", Qt.Key.Key_K, self.preview.pause)
        self._action(play, "Play, then &faster", Qt.Key.Key_L, self.preview.faster)
        play.addSeparator()
        self._action(play, "&Mute", Qt.Key.Key_M, self.preview.toggle_mute)
        self._action(play, "Show the &original", Qt.Key.Key_B, lambda: self._show_before(not self.preview.before.isChecked()))

        agents = self._menus.addMenu("A&gents")
        agents.aboutToShow.connect(lambda: self._fill_agents(agents))

        tools = self._menus.addMenu("&Tools")
        self._action(tools, "Auto &Edit…", "Ctrl+E", self.open_auto_edit)
        self._action(tools, "&Genre…", "Ctrl+G", self.open_genres)
        self._action(tools, "&Documentary…", "Ctrl+M", self.open_documentary)
        self._action(tools, "C&oding edit of a song…", "Ctrl+L", self.open_coding)
        self._action(tools, "&Review edits", "Ctrl+R", self.review_edits)
        self._action(tools, "&Check for problems", "Ctrl+K", self.check_edit)
        self._action(tools, "&Analyze", "Ctrl+T", self.analyze_selected)
        self._action(tools, "&Names and words…", None, self.open_dictionary)
        self._action(tools, "Ask the A&I", "Ctrl+J", self.open_chat)
        self._action(tools, "AI &settings…", None, self.open_ai_settings)
        self._action(tools, "&PC check…", None, self.open_pc_check)

        self.extras.fill(self._menus.addMenu("E&xtras"))

        help_menu = self._menus.addMenu("&Help")
        self._action(help_menu, "Open &log folder", None, lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(log_dir()))))

    def _build_layout(self) -> None:
        header = QFrame()
        header.setObjectName("header")
        mark = QLabel()
        mark.setPixmap(logo().pixmap(QSize(24, 24)))
        self._name = label(name="projectName")
        self._status = label(name="muted")
        open_button = Button(icon_name="open", tip="Open a project (Ctrl+O)")
        open_button.clicked.connect(self.choose_project)
        save_button = Button(icon_name="save", tip="Save the project (Ctrl+S)")
        save_button.clicked.connect(self.save)
        import_button = Button("Import", "add", tip="Add videos, music or pictures (Ctrl+I)")
        import_button.clicked.connect(self.choose_media)

        row = QHBoxLayout(header)
        row.setContentsMargins(12, 8, 12, 8)
        row.setSpacing(8)
        row.addWidget(mark)
        self._brand = label(APP_NAME, "brand")
        row.addWidget(self._brand)
        row.addSpacing(8)
        row.addWidget(self._menus)
        row.addStretch()
        row.addWidget(self._name)
        row.addWidget(self._status)
        row.addStretch()
        self._download_button = Button("Download", "download", tip="Download from YouTube or TikTok (Ctrl+D)")
        self._download_button.clicked.connect(self.open_downloads)
        self._auto_button = Button("Auto Edit", "magic", primary=True, tip="Cut and add subtitles by itself (Ctrl+E)")
        self._auto_button.clicked.connect(self.open_auto_edit)
        self._export_button = Button("Export", "export", tip="Make the finished video (Ctrl+Shift+E)")
        self._export_button.clicked.connect(self.export)
        for button in (open_button, save_button, self._download_button, import_button, self._auto_button, self._export_button):
            row.addWidget(button)

        self._columns = QSplitter(Qt.Orientation.Horizontal)
        self._left = QStackedWidget()
        self._left.addWidget(self.library)
        self._left.addWidget(self.activity)
        self._left.setMinimumWidth(230)
        self.side.setMinimumWidth(310)
        for panel in (self._left, self.preview, self.side):
            self._columns.addWidget(panel)
        self._columns.setStretchFactor(1, 1)
        self._columns.setSizes([290, 670, 340])
        self._rows = QSplitter(Qt.Orientation.Vertical)
        self._rows.addWidget(self._columns)
        self._rows.addWidget(self.bottom)
        self._rows.setStretchFactor(0, 1)
        self._rows.setSizes([470, 260])
        for splitter in (self._columns, self._rows):
            splitter.setHandleWidth(8)
            splitter.setChildrenCollapsible(False)

        middle = QWidget()
        layout = QVBoxLayout(middle)
        layout.setContentsMargins(8, 8, 8, 8)
        layout.addWidget(self._rows)
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(0)
        column.addWidget(header)
        column.addWidget(middle, 1)
        self.setCentralWidget(page)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        for part, least in ((self._brand, 1180), (self._status, 1180), (self._name, 1080)):  # a small window needs the room for the menus
            part.setVisible(self.width() >= least)
        self.overlay.setGeometry(self.rect())

    def _restore_view(self) -> None:
        self.resize(1280, 800)
        for name, restore in self._view_parts(restoring=True):
            if saved := self.settings.get(name):
                restore(base64.b64decode(saved))
        self.preview.set_volume(*self.settings.get("volume", [80, False]))

    def _view_parts(self, restoring: bool):
        parts = (("window", self, "Geometry"), ("columns", self._columns, "State"), ("timeline", self._rows, "State"), ("graph", self.bottom.sides, "State"))
        return [(name, getattr(widget, ("restore" if restoring else "save") + what)) for name, widget, what in parts]

    # The project file

    def new_project(self) -> None:
        if self._ok_to_leave():
            self.autosave.clear()
            self._use(Project())

    def choose_project(self) -> None:
        if not self._ok_to_leave():
            return
        path, _ = QFileDialog.getOpenFileName(self, "Open project", str(self._projects_folder()), PROJECT_FILTER)
        if path:
            self._open(Path(path))

    def open_path(self, path: Path) -> None:
        if self._ok_to_leave():
            self._open(path)

    def _open(self, path: Path) -> None:
        try:
            project = open_project(path)
        except ProjectError as e:
            self.settings.drop_recent(path)
            self._tell("Could not open the project", str(e))
            return
        self.autosave.clear()
        self.settings.add_recent(project.path)
        self._use(project)

    def _use(self, project: Project) -> None:
        self.live.forget()
        self._ran, self.activity.result, self.activity.can_go_again = None, "", False
        self._show_library()
        self.importer.start_over()
        self.analyzer.start_over()
        self.copies.start_over()
        self.preview.back(leave=True)
        self.review.stop()
        self.side.edits.problems.start_over()
        self._relinking.clear()
        self._sounds_wanted.clear()
        self._boxes_wanted.clear()
        self._then.clear()
        self._into.clear()
        self._for_own.clear()
        self.bottom.show_page(Bottom.TIMELINE)
        self._heard.clear()
        self.library.notice.hide()
        self.library.search.clear()
        self.project = project
        rows = [Row(item.path, item, missing=not item.path.is_file()) for item in project.media]
        self.library.use(shelf_of(project.extra.get(KEY)))
        self.library.model.reset(rows)
        self._select(None)
        self.importer.make_thumbs([row.item for row in rows if not row.missing])
        if lost := [row for row in rows if row.missing]:
            files = "1 file was" if len(lost) == 1 else f"{len(lost)} files were"
            self.library.notice.show_text(f"{files} not found. Select it and choose Locate file.")
        elif rows:
            self.library.select(rows[0].item.id)
        self.editor.use(project)
        self.timeline.canvas.fit()
        if project.plan.video:
            self.preview.show_mode(True)
        self.library.view.setFocus()
        self._show_project_name()

    def save(self) -> bool:
        return self._save_to(self.project.path) if self.project.path else self.save_as()

    def save_as(self) -> bool:
        start = self.project.path or self._projects_folder() / f"My project{PROJECT_SUFFIX}"
        path, _ = QFileDialog.getSaveFileName(self, "Save project", str(start), PROJECT_FILTER)
        if not path:
            return False
        if not path.lower().endswith(PROJECT_SUFFIX):
            path += PROJECT_SUFFIX
        return self._save_to(Path(path))

    def _save_to(self, path: Path) -> bool:
        try:
            save_project(self.project, path)
        except ProjectError as e:
            self._tell("Could not save the project", str(e))
            return False
        self.autosave.clear()
        self.settings.add_recent(self.project.path)
        self._show_project_name()
        return True

    def _projects_folder(self) -> Path:
        if recent := self.settings.recent():
            if recent[0].parent.is_dir():
                return recent[0].parent
        videos = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.MoviesLocation)
        folder = Path(videos) / APP_NAME / "Projects"
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            return Path.home()
        return folder

    def _fill_recent(self) -> None:
        self._recent.clear()
        for path in self.settings.recent():
            action = self._recent.addAction(path.stem.replace("&", "&&"))
            action.setToolTip(str(path))
            action.triggered.connect(lambda _=False, p=path: self.open_path(p))
        if self._recent.isEmpty():
            self._recent.addAction("No recent projects").setEnabled(False)

    def offer_recovery(self) -> bool:
        """After a crash: ask about the work that was not saved. True when it was brought back."""
        for lost in find_lost():
            box = QMessageBox(QMessageBox.Icon.NoIcon, APP_NAME, f"Bring back your unsaved work on {lost.name}?", parent=self)
            box.setInformativeText(f"ForgeCut stopped unexpectedly. It kept a copy from {lost.when:%B %d, %H:%M}.")
            yes = box.addButton("Bring it back", QMessageBox.ButtonRole.AcceptRole)
            no = box.addButton("Throw it away", QMessageBox.ButtonRole.DestructiveRole)
            box.setEscapeButton(box.addButton("Ask me later", QMessageBox.ButtonRole.RejectRole))
            box.setDefaultButton(yes)
            box.exec()
            if box.clickedButton() is yes:
                try:
                    project = self.autosave.take_over(lost)
                except (ProjectError, OSError) as e:
                    self._tell("Could not bring it back", str(e))
                    continue
                self._use(project)
                self._show_project_name()
                return True
            if box.clickedButton() is no:
                lost.file.unlink(missing_ok=True)
        return False

    def _ok_to_leave(self) -> bool:
        """Ask about unsaved changes. False means: stay in this project."""
        self.live.finish()
        if not self.project.dirty:
            return True
        self.preview.player.pause()
        box = QMessageBox(QMessageBox.Icon.NoIcon, APP_NAME, f"Save changes to {self.project.name}?", parent=self)
        box.setInformativeText("Your changes will be lost if you don't save them.")
        save = box.addButton("Save", QMessageBox.ButtonRole.AcceptRole)
        discard = box.addButton("Don't save", QMessageBox.ButtonRole.DestructiveRole)
        box.setEscapeButton(box.addButton("Cancel", QMessageBox.ButtonRole.RejectRole))
        box.setDefaultButton(save)
        box.exec()
        if box.clickedButton() is save:
            return self.save()
        return box.clickedButton() is discard

    def _show_project_name(self) -> None:
        self._name.setText(self.fontMetrics().elidedText(self.project.name, Qt.TextElideMode.ElideMiddle, 260))
        self._status.setText("Not saved yet" if not self.project.path else "Unsaved changes" if self.project.dirty else "Saved")
        self.setWindowTitle(f"{self.project.name}{'*' if self.project.dirty else ''} - {APP_NAME}")

    # Media

    def choose_media(self) -> None:
        if paths := self._choose_paths():
            self.import_media(paths)

    def _import_here(self, folder: str) -> None:
        """To the place of the resources that is shown."""
        own = self.library.place == Library.OWN
        if paths := self._choose_paths():
            self._add_always(paths, folder) if own else self.import_media(paths, folder)

    def _choose_paths(self) -> list[Path]:
        kinds = [f"Videos, sounds, pictures and 3D models ({_patterns(MEDIA_TYPES)})", *(f"{name}s ({_patterns(TYPES[kind])})" for kind, name in KIND_NAMES.items())]
        videos = QStandardPaths.writableLocation(QStandardPaths.StandardLocation.MoviesLocation)
        start = self.settings.get("media_folder", videos)
        paths, _ = QFileDialog.getOpenFileNames(self, "Import media", start, ";;".join(kinds))
        if paths:
            self.settings.set("media_folder", str(Path(paths[0]).parent))
        return [Path(p) for p in paths]

    def _add_always(self, paths: list[Path], folder: str = "") -> None:
        """Files that are there in every project."""
        files = [path.absolute() for path in media_in(paths)]
        self._failures = []
        self._for_own |= {path: ("", folder) for path in files}
        self.importer.add(files)

    def import_media(self, paths: list[Path], folder: str = "") -> None:
        """Into a `folder` of the resources. What is in a folder of Windows comes into one with the same name."""
        self.library.notice.hide()
        for path in paths:
            if path.is_dir() and (inside := media_in([path])):
                self._into |= dict.fromkeys((p.absolute() for p in inside), folder or self.library.shelf.folder_named(path.name).id)
            elif folder:
                self._into[path.absolute()] = folder
        self._failures = []
        have = {str(row.path).lower(): row for row in self.library.model.rows}
        fresh = []
        for path in media_in(paths):
            path = path.absolute()
            if str(path).lower() not in have:
                row = have[str(path).lower()] = Row(path)
                self.library.model.append(row)
                fresh.append(path)
            elif (into := self._into.pop(path, "")) and (known := have[str(path).lower()]).item:
                self.library.into([known.item.id], into)
        if fresh:
            self.importer.add(fresh)
        elif paths:
            self.library.notice.show_text("Nothing new to add. Those files are already here, or the folder has no media in it.")

    def _waiting_row(self, path: Path) -> Row | None:
        return next((r for r in self.library.model.rows if r.item is None and r.path == path), None)

    def _probed(self, batch: int, path: Path, item: MediaItem) -> None:
        if batch != self.importer.batch:
            return
        if path in self._relinking:
            self._relinked(self._relinking.pop(path), item)
            return
        if path in self._for_own:
            self._always_here(item, *self._for_own.pop(path))
        row = self._waiting_row(path)
        if row is None:
            return
        row.item = item
        self.project.add_media(item)
        added = {r.item.id: n for n, r in enumerate(self.library.model.rows) if r.item}
        self.project.media.sort(key=lambda m: added.get(m.id, len(added)))  # as the user added them, not as they were read
        self.library.model.changed(row)
        self.library.into([item.id], self._into.pop(path, ""))
        self._show_project_name()
        if path in self._sounds_wanted:
            self._sound_wanted(self._sounds_wanted.pop(path), item)
        then = self._then.pop(path, [])
        used = path in self._over_wanted or path in self._boxes_wanted or bool(then)
        for use in then:
            use(item)
        if path in self._over_wanted:
            self._show_over(item, *self._over_wanted.pop(path))
        if path in self._boxes_wanted:
            self._fill_box(item, *self._boxes_wanted.pop(path))
        current = self.library.current()
        if current is None and not used and self.library.place == Library.PROJECT:  # otherwise that would leave the edit
            self.library.select(item.id)
        elif current is row:
            self.library.refresh_current()

    def _import_failed(self, batch: int, path: Path, message: str) -> None:
        if batch != self.importer.batch:
            return
        if path in self._relinking:
            del self._relinking[path]
            self._tell("Could not use that file", message)
            return
        self._sounds_wanted.pop(path, None)
        self._over_wanted.pop(path, None)
        self._boxes_wanted.pop(path, None)
        self._then.pop(path, None)
        self._into.pop(path, None)
        self._for_own.pop(path, None)
        if row := self._waiting_row(path):
            self.library.model.remove(row)
        self._failures.append(f"{path.name}: {message}")
        more = [f"…and {len(self._failures) - 3} more."] if len(self._failures) > 3 else []
        self.library.notice.show_text("\n".join(["Could not add:", *self._failures[:3], *more]))

    def _thumb_ready(self, batch: int, media_id: str, picture: Path | None) -> None:
        row = self.library.find(media_id)
        if batch != self.importer.batch or not row or not picture:
            return
        row.thumb = QPixmap(str(picture))
        self.library.changed_row(row)
        if self.preview.item and self.preview.item.id == media_id:
            self.preview.set_picture(row.thumb)

    def _select(self, item: MediaItem | None) -> None:
        row = self.library.find(item.id) if item else None
        if row and row.missing != (not item.path.is_file()):  # it came back, or was deleted meanwhile
            row.missing = not row.missing
            self.library.changed_row(row)
        self.preview.show_item(item, row.thumb if row else None, missing=bool(row and row.missing))
        self.side.inspector.show_item(item)
        if item and item.plays and not (row and row.missing) and item.id in self._media():
            self.analyzer.look(item)
        self._show_analysis()

    def remove_media(self, item: MediaItem) -> None:
        self.live.finish()
        if item.id in used_by_clips(self.project.plan):
            self._tell("This file is used in your edit", "Take it off the timeline first.")
            return
        if kept := next((t.name for t in self.library.shelf.things if t.piece and item.id in t.piece.media_ids), None):
            self._tell("This file is used in something you kept", f'Delete "{kept}" in the resources first.')
            return
        if named := next((v.name for v in self.project.versions if not v.auto and item.id in used_by_clips(v.plan)), None):
            self._tell("This file is used in a saved version", f'Delete the version "{named}" first, in the Edits tab.')
            return
        self.project.plan = drop_media(self.project.plan, item.id)  # only removed parts are left of it
        self.project.remove_media(item.id)
        self.editor.forget(item.id)
        self.analyzer.forget(item.id)
        self.copies.forget(item.id)
        self.library.shelf.give([item.id], folder="", color="", star=False)
        self.library.changed.emit()
        self.library.model.remove(self.library.model.find(item.id))
        self._edit_changed()

    # The resources

    def _shelf_changed(self) -> None:
        self.editor.remember(KEY, self.library.shelf.dump())
        self._show_project_name()

    def _ours(self, item: MediaItem) -> MediaItem | None:
        """The same file in this project. One that is always here is added to it."""
        media = self._media()
        if item.id in media:
            return item
        if known := next((i for i in media.values() if str(i.path).lower() == str(item.path).lower()), None):
            return known
        if not item.path.is_file():
            self.library.notice.show_text(f"{item.path.name} was not found. Select it and choose Locate file.")
            return None
        mine = item.model_copy(update={"id": new_id()})
        self._add_files([mine])
        if there := self.library.find(item.id):
            self.library.model.find(mine.id).thumb = there.thumb
        self._show_project_name()
        return mine

    def _things(self, ids: Iterable[str]) -> list[MediaItem | Thing]:
        """Files and kept pieces that are dragged from the resources. The files are in the project then."""
        found = [self._media().get(i) or self.library.of(i) for i in ids]
        return [there for one in found if one and (there := self._ours(one) if isinstance(one, MediaItem) else one)]

    def _always_here(self, item: MediaItem, replaces: str, folder: str) -> None:
        if not replaces:
            self.library.add_own(item, folder=folder)
        elif (now := self.library.own.file(replaces)) and now.kind != item.kind:
            self._tell("Could not use that file", f"It has to be a {KIND_NAMES[now.kind].lower()}.")
        elif now:
            self.library.replace_own(replaces, item)

    def _piece_of(self, thing: Thing) -> Piece | None:
        """With the files of this project."""
        new = {}
        for item in thing.files:
            if (mine := self._ours(item)) is None:
                return None
            new[item.id] = mine.id
        piece = thing.piece.with_files(new) if new else thing.piece
        if piece.media_ids - self._media().keys():
            self.library.notice.show_text("A file that belongs to it is not in this project any more.")
            return None
        return piece

    def _put(self, thing: Thing, at: float | None = None, to: int | None = None) -> None:
        """A kept piece goes into the edit."""
        if thing.piece is None or (piece := self._piece_of(thing)) is None:
            return
        if gone := self._missing_files(piece.media_ids):
            self._say(f"{gone[0]} was not found. Select it and choose Locate file.")
        elif self.commands.put(piece, at, to):
            self.preview.show_mode(True)

    def _keep(self) -> None:
        """What is selected on the timeline goes to the resources of the project."""
        if made := self.commands.keep():
            piece, name = made
            self._show_library()
            self.library.add_thing(Thing(kind="piece", name=name, piece=piece, picture=self._picture_of(piece)), own=False)
            self._say(f"Kept in the resources: {name}")

    def _picture_of(self, piece: Piece) -> str:
        """How it looks at the playhead when it is seen there, or else a picture of its first file or its effect."""
        at, shown = self.preview.edit_position, None
        there = [s for e in self.commands.edits(self.editor.selected) if (s := (span(e, self.commands.order) if e.type not in ("clip", "cut") else (c.at, c.until) if (c := self.commands.order.clip(e.id)) else None))]
        if self.preview.shows_edit and any(a <= at < b for a, b in there):
            shown = self.preview.screen_view.picture()
        elif not piece.clips and piece.layers[0].layer.type == "effect":
            shown = as_image(still(piece.layers[0].layer.settings))
        elif row := next((r for m in piece.media_ids if (r := self.library.model.find(m)) and r.thumb), None):
            shown = row.thumb.toImage()
        return as_jpeg(shown) if shown is not None and not shown.isNull() else ""

    def _to_project(self, one: MediaItem | Thing) -> None:
        if isinstance(one, MediaItem):
            if self._ours(one) is None:
                return
        else:
            piece = self._piece_of(one) if one.piece else None
            if one.piece and piece is None:
                return
            self.library.shelf.things.append(one.model_copy(update={"id": new_id(), "files": (), "piece": piece}))
            self._shelf_changed()
        self.library.notice.show_text("It is in this project now.")

    def locate_media(self, item: MediaItem) -> None:
        path, _ = QFileDialog.getOpenFileName(self, f"Locate {item.path.name}", str(item.path.parent), f"{KIND_NAMES[item.kind]} ({_patterns(TYPES[item.kind])})")
        if path and item.id not in self._media():  # one that is always here
            self._for_own[Path(path).absolute()] = item.id, ""
            self.importer.add([Path(path).absolute()])
        elif path:
            self.relink(item, Path(path).absolute())

    def relink(self, item: MediaItem, path: Path) -> None:
        self._relinking[path] = item.id
        self.importer.add([path])

    def _relinked(self, media_id: str, found: MediaItem) -> None:
        row = self.library.model.find(media_id)
        if not row:
            return
        if found.kind != row.item.kind:
            self._tell("Could not use that file", f"The project needs a {KIND_NAMES[row.item.kind].lower()} here.")
            return
        item = found.model_copy(update={"id": media_id})
        self.project.replace_media(item)
        self.analyzer.forget(media_id)
        self.copies.forget(media_id)
        row.item, row.path, row.missing, row.thumb = item, item.path, False, None
        self.library.model.changed(row)
        self.library.notice.hide()
        self.importer.make_thumbs([item])
        self.library.select(media_id)
        self.library.refresh_current()
        self._edit_changed()

    # The edit

    def _media(self) -> dict[str, MediaItem]:
        return {item.id: item for item in self.project.media}

    def _edit_changed(self) -> None:
        """The plan is not what it was: by Auto Edit, by hand, or by undo."""
        media, used = self._media(), self.project.plan.media_ids()
        cleanup = cleanup_of(self.project.plan)
        spoken = {e.media_id for e in self.project.plan.video} if cleanup and (cleanup.settings.noise or cleanup.settings.even) else set()  # not the music
        heard = {e.media_id for e in self.project.plan.video} | {m for l in self.project.plan.layers for m in sounds_of(l)}
        self.copies.need([media[m] for m in used if m in media], int(self.choices.preview), spoken, used - heard)
        for media_id in heard & media.keys():
            self.analyzer.look(media[media_id])
        for action, name, what in ((self._undo, "&Undo", self.editor.undo_label), (self._redo, "&Redo", self.editor.redo_label)):
            action.setText(f"{name} {what}".strip())
            action.setEnabled(bool(what))
        self._export_button.setEnabled(bool(self.project.plan.video))
        if self._glowing is not None and self._glowing != self.project.plan:
            self._glow((), None)
        self.timeline.show_plan(self.project.plan)
        self.side.subtitles.show_plan(self.project.plan, format_of(self.project.plan, media.get))
        self.side.inspector.refresh()
        self.bottom.refresh()
        self.side.edits.refresh()
        self.review.show_stop()
        self._show_edit()
        self._show_project_name()

    def _show_edit(self) -> None:
        plan = self.project.plan
        self.timeline.canvas.waves = self.copies.waves
        self.timeline.canvas.viewport().update()
        extra = self._extra(plan)
        if plan.video:
            self.loudness.want(plan, self.copies.sounds, extra)
        self.preview.set_edit(self._scene(plan, extra=extra, level=self.loudness.level) if plan.video else None, self.copies.sounds)
        self.handles.refresh()

    def _scene(self, plan: EditPlan, **more) -> Scene:
        return Scene(plan, self._media(), self.copies.files, cuts=self._scene_cuts, **more)

    def _scene_cuts(self, media_id: str) -> tuple[float, ...]:
        """Where the scene changes in a file, so a transition doesn't show a bit of another scene."""
        found = self.analyzer.result(media_id)
        return found.cuts or () if found else ()

    def _extra(self, plan: EditPlan) -> dict[str, Extra]:
        """What the mixer can use: the sound without noise, and when someone speaks."""
        return {m: Extra(*self.copies.cleaned.get(m, (None, None)), self._speech(m)) for m in plan.media_ids()}

    def _speech(self, media_id: str) -> tuple[tuple[float, float], ...]:
        found = self.analyzer.result(media_id)
        if media_id not in self._speech_cache or self._speech_cache[media_id][0] is not found:
            self._speech_cache[media_id] = found, speech_of(found)
        return self._speech_cache[media_id][1]

    def _edit_moved(self, seconds: float) -> None:
        self.timeline.canvas.set_playhead(seconds, self.preview.playing)
        self.handles.set_playhead(seconds, self.preview.playing)
        self.side.subtitles.follow(seconds)
        self.side.inspector.show_moment()
        self.bottom.set_playhead(self.preview.playing)

    def _open_settings(self) -> None:
        """A double click on the timeline."""
        self.side.tabs.setCurrentWidget(self.side.inspector)
        if self.commands.fusion:
            self.bottom.show_page(Bottom.FUSION)

    def _go_to(self, seconds: float) -> None:
        """Show this moment of the edit."""
        self.preview.show_edit_at(seconds)
        self.timeline.canvas.show_moment(self.preview.edit_position)

    def _say(self, text: str) -> None:
        """Beside the timeline when there is one, because that is where the user looks."""
        if self.project.plan.video:
            self.bottom.say(text)
        else:
            self.library.notice.show_text(text)

    def _add_to_timeline(self, item: MediaItem | None) -> None:
        if item is None or (item := self._ours(item)) is None:
            self._say("Import a video first, and select it.")
        elif gone := self._missing_files([item.id]):
            self._say(f"{gone[0]} was not found. Select it and choose Locate file.")
        elif item.kind == "audio" and self.project.plan.video:
            self._sound_wanted(None, item)
        elif item.kind == "image":
            self._show_over(item)
        elif item.kind == "model":
            self._show_model(item)
        else:
            self.commands.add([item])
            self.preview.show_mode(True)

    def _dropped_on_timeline(self, ids: list[str], to: int, at: float) -> None:
        """From the resources. A sound goes under the video that is there."""
        there = self._things(ids)
        for thing in (t for t in there if isinstance(t, Thing)):
            self._put(thing, at, to)
        items = [i for i in there if isinstance(i, MediaItem)]
        sounds = [i for i in items if i.kind == "audio"] if self.project.plan.video else []
        pictures = [i for i in items if i.kind == "image"]
        models = [i for i in items if i.kind == "model"]
        if rest := [i for i in items if i not in sounds and i not in pictures and i not in models]:
            self.commands.add(rest, to)
        for item in sounds:
            self._sound_wanted(None, item, at)
        for item in pictures:
            self._show_over(item, (), at)
        for item in models:
            self._show_model(item, at)

    def _dropped_over(self, ids: list[str], at: float, onto: str) -> None:
        """Pictures and clips from the resources, on an overlay or beside it."""
        for number, item in enumerate(self._things(ids)):
            if isinstance(item, Thing):
                self._put(item, at)
            elif item.kind == "model":
                self._show_model(item, at)
            elif item.flat:
                self._show_over(item, (onto,) if onto and not number else (), at)

    def _dropped_on_preview(self, ids: list[str], where: tuple[float, float] | None) -> None:
        item = next(iter(self._things(ids[:1])), None)
        if item is None:
            return
        if isinstance(item, Thing):
            self._put(item)
        elif not self.preview.shows_edit:
            self.library.select(item.id)
        elif item.kind == "audio":
            self._sound_wanted(None, item)
        elif item.kind == "model":
            self._show_model(item, None, where)
        else:
            onto = self.commands.under(*where) if where else None
            self._show_over(item, (onto,) if onto else (), None, None if onto else where)

    def _show_over(self, item: MediaItem | None, onto: tuple[str, ...] = (), at: float | None = None, spot: tuple[float, float] | None = None) -> None:
        """A picture or a clip over the video, or in the place of the overlays `onto`. Without `item`, the user chooses a file."""
        if not self.project.plan.video:
            self._say("Put a video on the timeline first. A picture is shown over it.")
        elif item is None:
            start = self.settings.get("pictures_folder", "") or QStandardPaths.writableLocation(QStandardPaths.StandardLocation.PicturesLocation)
            path, _ = QFileDialog.getOpenFileName(self, "Choose a picture or clip", start, f"Pictures and clips ({_patterns(IMAGE_TYPES + VIDEO_TYPES)})")
            if path:
                self._use_over(Path(path).absolute(), onto, at, spot)
        elif gone := self._missing_files([item.id]):
            self._say(f"{gone[0]} was not found. Select it and choose Locate file.")
        elif onto and self.commands.edits(onto[:1])[0].type == "effect":
            self.commands.fill_shape(onto[0], item)  # dropped on a shape: it is seen inside
        elif self.commands.replace_overlays(onto, item) if onto else self.commands.add_overlay(item, at, spot):
            self.preview.show_mode(True)

    def _use_over(self, path: Path, *how) -> None:
        """A file that may not be in the project yet."""
        known = next((i for i in self.project.media if str(i.path).lower() == str(path).lower()), None)
        if known:
            self._show_over(known, *how)
        else:
            self._over_wanted[path] = how
            self.import_media([path])

    def _dropped_on_layers(self, ids: list[str]) -> None:
        """What comes from the resources goes to the playhead."""
        for item in self._things(ids):
            if isinstance(item, Thing):
                self._put(item)
                continue
            {"audio": lambda i: self._sound_wanted(None, i), "model": self._show_model}.get(item.kind, self._show_over)(item)

    def _show_model(self, item: MediaItem | None, at: float | None = None, spot: tuple[float, float] | None = None) -> None:
        """A 3D model over the video. Without `item`, the user chooses a file."""
        if not self.project.plan.video:
            self._say("Put a video on the timeline first. A 3D model is shown over it.")
        elif item is None:
            self._choose_file("Choose a 3D model", "models_folder", MODEL_TYPES, lambda chosen: self._show_model(chosen, at, spot))
        elif gone := self._missing_files([item.id]):
            self._say(f"{gone[0]} was not found. Select it and choose Locate file.")
        elif self.commands.add_model(item, at, spot):
            self.preview.show_mode(True)

    def _effect_file(self, model: bool) -> None:
        """The user chooses the file that the selected effect shows."""
        ids, node = sorted(self.editor.selected), self.commands.node

        def use(item: MediaItem) -> None:
            if self.commands.edits(ids):
                if self.editor.selected != set(ids):
                    self.editor.select(ids)
                if node:
                    self.commands.pick_node(node)
                if self.commands.set_effect_file(item):
                    self.preview.show_mode(True)

        title = "Choose a 3D model" if model else "Choose a picture or clip for the effect"
        self._choose_file(title, "models_folder" if model else "pictures_folder", MODEL_TYPES if model else IMAGE_TYPES + VIDEO_TYPES, use)

    def _choose_file(self, title: str, folder: str, types: tuple[str, ...], then: Callable[[MediaItem], None]) -> None:
        start = self.settings.get(folder, "") or QStandardPaths.writableLocation(QStandardPaths.StandardLocation.PicturesLocation)
        path, _ = QFileDialog.getOpenFileName(self, title, start, f"{'3D models' if types == MODEL_TYPES else 'Pictures and clips'} ({_patterns(types)})")
        if path:
            self._with_file(Path(path).absolute(), then)

    def _with_file(self, path: Path, then: Callable[[MediaItem], None]) -> None:
        """Right away, or as soon as the file is in the project."""
        known = next((i for i in self.project.media if str(i.path).lower() == str(path).lower()), None)
        if known:
            then(known)
        else:
            self._then.setdefault(path, []).append(then)
            self.import_media([path])

    def _box_file(self, sound: bool) -> None:
        """The user chooses a file for the selected box of a Fusion effect."""
        now, node = self.commands.fusion, self.commands.node
        if now is None or not node:
            return
        place = QStandardPaths.StandardLocation.MusicLocation if sound else QStandardPaths.StandardLocation.PicturesLocation
        start = self.settings.get("sounds_folder" if sound else "pictures_folder", "") or QStandardPaths.writableLocation(place)
        types = f"Audio ({_patterns(AUDIO_TYPES)})" if sound else f"Pictures and clips ({_patterns(IMAGE_TYPES + VIDEO_TYPES)})"
        path, _ = QFileDialog.getOpenFileName(self, "Choose a sound for the box" if sound else "Choose a picture or clip for the box", start, types)
        if path:
            path = Path(path).absolute()
            known = next((i for i in self.project.media if str(i.path).lower() == str(path).lower()), None)
            if known:
                self._fill_box(known, now.id, node)
            else:
                self._boxes_wanted[path] = now.id, node
                self.import_media([path])

    def _fill_box(self, item: MediaItem, layer_id: str, node: str) -> None:
        if gone := self._missing_files([item.id]):
            self._say(f"{gone[0]} was not found. Select it and choose Locate file.")
        elif self.commands.edits([layer_id]):
            if self.editor.selected != {layer_id}:
                self.editor.select([layer_id])
            self.commands.pick_node(node)
            self.commands.set_box_file(item)
            self.preview.show_mode(True)

    def _sound_wanted(self, music: bool | None, item: MediaItem | None, at: float | None = None) -> None:
        """Music or a sound effect for the timeline. Without `item`, the user chooses a file."""
        if item is not None:
            if gone := self._missing_files([item.id]):
                self._say(f"{gone[0]} was not found. Select it and choose Locate file.")
            elif self.commands.add_sound(item, music, at):
                self.preview.show_mode(True)
                self._learn_beats()
            return
        start = self.settings.get("music_folder" if music else "sounds_folder", QStandardPaths.writableLocation(QStandardPaths.StandardLocation.MusicLocation))
        path, _ = QFileDialog.getOpenFileName(self, "Choose music" if music else "Choose a sound effect", start, f"Audio ({_patterns(AUDIO_TYPES)})")
        if path:
            path = Path(path).absolute()
            known = next((i for i in self.project.media if str(i.path).lower() == str(path).lower()), None)
            if known:
                self._sound_wanted(music, known)
            else:
                self._sounds_wanted[path] = music
                self.import_media([path])

    def _learn_beats(self) -> None:
        """The beats of the music on the timeline, for the marks and for snapping."""
        media = self._media()
        for layer in self.project.plan.layers:
            item = media.get(layer.settings.media_id) if layer.type == "music" else None
            if item and (found := self.analyzer.result(item.id)) and found.beats is None and item.id not in self._heard and item.path.is_file():
                self._heard.add(item.id)  # once, also when it fails
                self.analyzer.listen_to_music(item)

    def _beats(self, media_id: str) -> tuple[float, ...]:
        found = self.analyzer.result(media_id)
        return (found.beats or ()) if found else ()

    def _delete(self) -> None:
        """What is selected in the part of the window that has the keyboard."""
        edits, transcript = self.side.edits.edits, self.side.subtitles.transcript
        if self.library.view.hasFocus():
            self.library.remove_current()
        elif transcript.text.hasFocus():
            transcript.remove()
        elif edits.list.hasFocus():
            self.commands.remove(edits._chosen())
        elif self.fusion.canvas.hasFocus() and self.commands.fusion:
            self.fusion.canvas.delete()
        elif self.graph.curves.hasFocus() and self.graph.curves.chosen is not None:
            self.graph.curves.drop()
        else:
            self.commands.delete()

    def _snap_points(self, media_id: str) -> list[float]:
        found = self.analyzer.result(media_id)
        if not found:
            return []
        words = found.transcript.words if found.transcript else ()
        return [*(t for word in words for t in (word.start, word.end)), *(found.cuts or ()), *(found.beats or ())]

    def _preview_gap(self, gap: Gap) -> None:
        """Play what was removed. The edit itself stays as it is."""
        plan = self.project.plan
        parts = tuple(cut.model_copy(update={"enabled": cut.type == "clip"}) for cut in gap.cuts)
        layers = tuple(layer for layer in plan.layers if layer.clip_id in gap.ids)
        scene = self._scene(EditPlan(format=format_of(plan, self._media().get), video=parts, layers=layers))
        self.preview.show_aside(scene, f"Removed part, {gap.length:.1f} seconds", play=True)

    def _show_edge(self, media_id: str, seconds: float) -> None:
        """While an edge is dragged: the picture that is there now."""
        item = self._media().get(media_id)
        if item:
            whole = EditPlan(format=format_of(self.project.plan, self._media().get), video=(Clip(media_id=media_id, start=0, end=item.duration),))
            self.preview.show_aside(self._scene(whole), "Edge of the clip", seconds)

    def _fix_text(self, _ids) -> None:
        self.side.tabs.setCurrentWidget(self.side.subtitles)
        self.side.subtitles.fix_text()

    def _missing_files(self, media_ids) -> list[str]:
        media = self._media()
        return [media[m].path.name for m in media_ids if m in media and not media[m].path.is_file()]

    def open_auto_edit(self) -> None:
        """For the file on screen when it isn't in the edit yet, or else for the whole edit."""
        self.live.finish()
        plan, media, item = self.project.plan, self._media(), self.preview.item
        fresh = item is not None and item.plays and item.id not in {e.media_id for e in plan.video}
        if fresh and not (plan.video and self.preview.editing):
            alone = EditPlan(video=(Clip(media_id=item.id, start=0, end=item.duration, made_by=MadeBy.AUTO),))
            target = Target(alone, {item.id: item}, base=plan if plan.video else None)
        elif plan.video:
            own, _ = apart(plan)  # the brand is not something the user would lose
            if any(e.media_id not in media for e in own.video):
                self.library.notice.show_text("A file of this edit is not in the project any more. Import it again, or take its clips off the timeline.")
                return
            target = Target(plan, {e.media_id: media[e.media_id] for e in own.video}, any(e.locked for e in (*own.video, *own.layers)))
        else:
            self.library.notice.show_text("Import a video first, then press Auto Edit.")
            return
        self._start_auto(target)

    def _start_auto(self, target: Target) -> None:
        if gone := self._missing_files(target.media):
            self.library.notice.show_text(f"{gone[0]} was not found. Select it and choose Locate file.")
            return
        for item in target.media.values():
            self.analyzer.look(item)
        self.preview.pause()
        self.auto.show_for(target)

    # Effects and transitions

    def _browse(self, what: str, ids=(), group: str = "") -> None:
        do, plan = self.commands, self.project.plan
        ids = tuple(e.id for e in do.edits(ids) if e.type == what)
        if not do.open("fx" if what == "effect" else "transitions"):
            return
        if not plan.video:
            self._say("Put a video on the timeline first.")
            return
        self.live.finish()
        self.preview.pause()
        cuts = lambda m: (found.cuts or ()) if (found := self.analyzer.result(m)) else ()  # noqa: E731
        now, layer_id, long = None, "", None
        if ids:
            layer = next(l for l in plan.layers if l.id == ids[0])
            now, layer_id, long = layer.settings.model_dump(), layer.id, layer.end - layer.start
        elif what == "transition":
            plan, layer_id, _ = do.with_transition()
        if what not in self.browsers:
            self.browsers[what] = EffectBrowser(self.settings, what, self)
            self.browsers[what].picked.connect(self._use_effect)
        self._changing = ids
        self.browsers[what].open_for(Place(plan, self._media(), self.preview.edit_position, layer_id, dict(self.copies.files), cuts), now, long if what == "transition" else None, group)

    def _use_effect(self, picked: Picked) -> None:
        do, kind, ids = self.commands, picked.settings["kind"], [e.id for e in self.commands.edits(self._changing)]
        if picked.what == "effect":
            do.change_effect(ids, kind, picked.settings) if ids else do.add_effect(kind, picked.settings, picked.whole)
        else:
            do.change_transition(ids, kind, picked.settings, picked.long) if ids else do.add_transition(kind, picked.settings, picked.long)

    # The genre

    def _open_gallery(self, video: Video | None, use: GenreUse | None, parent: QWidget, chosen) -> None:
        if parent not in self._galleries:
            self._galleries[parent] = GenreGallery(self.settings, self.analyzer, lambda: self.choices.model, lambda: self.choices.card, parent)
            self._galleries[parent].chosen.connect(chosen)
        self.gallery = self._galleries[parent]
        self.gallery.open_for(video, use)

    def _choose_genre(self) -> None:
        """For the Auto Edit window."""
        self._open_gallery(self.auto.video(dict(self.copies.files)), self.auto.genre_now.use, self.auto, self.auto.set_genre)

    # The coding edit: the words of a song, typed as code

    def open_coding(self, item: MediaItem | None = None, effect_id: str = "") -> None:
        """For a song. Without one: the coding edit that is there, or the song that is selected or in the edit."""
        self.live.finish()
        self.preview.pause()
        plan, media = self.project.plan, self._media()
        coded = [l for l in plan.layers if l.type == "effect" and l.settings.code and l.settings.code.media_id in media]
        if item is None:
            chosen = [l for l in coded if l.id == effect_id] or [l for l in coded if l.id in self.editor.selected] or coded[:1]
            effect_id = chosen[0].id if chosen else ""
            shown, music = self.preview.item, [l.settings.media_id for l in plan.layers if l.type == "music"]
            songs = [i for i in (shown, *(media.get(m) for m in music), *self.project.media) if i and i.kind == "audio" and i.id in media]
            item = media[chosen[0].settings.code.media_id] if chosen else songs[0] if songs else None
        if not self.commands.open("fx"):
            return
        if self.coding is None:
            self.coding = CodingWindow(self.settings, self.analyzer, lambda: self.choices.model, lambda: self.choices.card, lambda: self.project.media, self)
            self.coding.used.connect(self._use_coding)
            self.coding.file_wanted.connect(self._song_for_coding)
            self.coding.path_given.connect(self._path_for_coding)
        self.coding.open_for(item, Base(plan, media, dict(self.copies.files), dict(self.copies.sounds), effect_id, self.preview.edit.volume))

    def _song_for_coding(self) -> None:
        start = self.settings.get("music_folder", QStandardPaths.writableLocation(QStandardPaths.StandardLocation.MusicLocation))
        path, _ = QFileDialog.getOpenFileName(self.coding, "Choose a song", start, f"Songs and videos ({_patterns(AUDIO_TYPES + VIDEO_TYPES)})")
        if path:
            self._path_for_coding(Path(path).absolute())

    def _path_for_coding(self, path: Path) -> None:
        self._with_file(path, lambda item: self.coding.take_song(item) if self.coding.isVisible() else None)

    def _use_coding(self, wanted: WantedCode) -> None:
        plan, song = self.project.plan, wanted.settings.code.media_id
        if song not in self._media():  # it was removed meanwhile
            return
        if wanted.effect_id and any(l.id == wanted.effect_id for l in plan.layers):
            new, effect = make.changed(plan, wanted.effect_id, wanted.settings), wanted.effect_id
        else:
            if plan.video and wanted.place == "instead":
                self.editor.keep_version("Before the coding edit", auto=True)
            new, effect = make.put(plan, wanted.settings, wanted.place, wanted.shape)
        self._write_code(new, effect, "coding edit")

    def _write_code(self, new: EditPlan, effect: str, label: str) -> None:
        """The agents put the song on the timeline and type the code, line by line."""
        self.activity.result, self.activity.can_go_again = "Your coding edit is on the timeline. Change it in the Inspector, or open Coding edit again.", False
        self._carry_out(self.project.plan, new, label, lambda _run: self._code_written(effect), Agent.SUBTITLE)

    def _code_written(self, effect: str) -> None:
        self.preview.show_mode(True)
        self.editor.select([l.id for l in self.project.plan.layers if l.id == effect])
        there = next((s for l in self.project.plan.layers if l.id == effect and (s := span(l, Arrangement(self.project.plan)))), None)
        self.preview.edit.seek(there[0] if there else 0.0)

    def another_coding(self, effect_id: str) -> None:
        """The same song as another coding edit, without the window."""
        layer = next((l for l in self.project.plan.layers if l.id == effect_id and l.type == "effect" and l.settings.code), None)
        item = self._media().get(layer.settings.code.media_id) if layer else None
        if item is None or not self.commands.open("fx"):
            return
        found = self.analyzer.result(item.id)
        if found is None:  # still being read
            self._coding_wanted = effect_id
            self.analyzer.look(item)
        elif found.sung is None:
            self.open_coding(None, effect_id)
        else:
            old, before = layer.settings, last_designs(self.settings)
            wishes = Wishes(old.code.begin, old.code.end, title=old.code.title, maker=old.code.maker, font=old.font)
            made = make.made(make.sung_in(item.id, item.duration, found), wishes, random.randrange(10_000_000), before)
            keep_designs(self.settings, make.remembered(before, made))
            made = made.model_copy(update={"x": old.x, "opacity": old.opacity, "blend": old.blend} | ({"shape": old.shape} if old.x < 1 else {}))
            self._write_code(make.changed(self.project.plan, effect_id, made), effect_id, "another coding edit")

    # The documentary: maps, charts and pages for what is said

    def open_documentary(self, item: MediaItem | None = None) -> None:
        """From a text, a video or a sound. Without an item, it is as it was left."""
        self.live.finish()
        self.preview.pause()
        if not self.commands.open("fx"):
            return
        if self.documentary is None:
            self.documentary = DocumentaryWindow(self.settings, self.analyzer, lambda: self.choices.model, lambda: self.choices.card, lambda: self.project.media, self)
            self.documentary.used.connect(self._use_documentary)
            self.documentary.file_wanted.connect(self._file_for_documentary)
            self.documentary.path_given.connect(self._path_for_documentary)
        self.documentary.open_for(Base(self.project.plan, self._media(), dict(self.copies.files), dict(self.copies.sounds), "", self.preview.edit.volume), item)

    def _file_for_documentary(self, types: tuple[str, ...]) -> None:
        picture = IMAGE_TYPES[0] in types
        place = QStandardPaths.StandardLocation.PicturesLocation if picture else QStandardPaths.StandardLocation.MoviesLocation
        start = (self.settings.get("pictures_folder", "") if picture else "") or QStandardPaths.writableLocation(place)
        path, _ = QFileDialog.getOpenFileName(self.documentary, "Choose a picture or clip" if picture else "Choose a video or a sound", start, f"{'Pictures and clips' if picture else 'Videos and sounds'} ({_patterns(types)})")
        if path:
            self._path_for_documentary(Path(path).absolute(), picture)

    def _path_for_documentary(self, path: Path, picture: bool = False) -> None:
        window = self.documentary
        self._with_file(path, lambda item: (window.take_picture if picture else window.take)(item) if window.isVisible() else None)

    def _use_documentary(self, wanted: WantedDocumentary) -> None:
        self._add_files(list(wanted.files))
        for item in wanted.files:
            if item.plays:
                self.analyzer.look(item)
        if self.project.plan.video and wanted.place != "end":
            self.editor.keep_version("Before the documentary", auto=True)
        self.activity.result, self.activity.can_go_again = "Your documentary is on the timeline. Every part of it is a layer that you can change.", False
        self._carry_out(self.project.plan, wanted.plan, "documentary", lambda _run: self._documentary_done(wanted.start), Agent.EFFECTS)

    def _documentary_done(self, start: float) -> None:
        self.preview.show_mode(True)
        self.preview.edit.seek(min(start, Arrangement(self.project.plan).length))

    def open_genres(self) -> None:
        """Another genre for the edit that is there. Without an edit, it is for Auto Edit."""
        plan = self.project.plan
        if not plan.video:
            self.open_auto_edit()
            if self.auto.isVisible():
                self._choose_genre()
            return
        self.live.finish()
        self.preview.pause()
        if gone := self._missing_files({e.media_id for e in plan.video}):
            self.library.notice.show_text(f"{gone[0]} was not found. Select it and choose Locate file.")
            return
        media = self._media()
        video = Video(self.project.plan, {m: media[m] for m in plan.media_ids() if m in media}, edited=True, files=dict(self.copies.files), pictures=over_items(self.project.media, plan))
        self._open_gallery(video, plan.genre, self, self.change_genre)

    def change_genre(self, chosen: Chosen) -> None:
        """Only what Auto Edit made and nobody locked changes. The work is done in the background."""
        plan, media = self.project.plan, self._media()
        if not plan.video or chosen.use == plan.genre:
            return
        self._say(f"Changing the genre to {chosen.genre.name}…")
        found = {m: self.analyzer.result(m) for m in plan.media_ids()}
        used = {m: media[m] for m in plan.media_ids() if m in media}
        own = own_of(over_items(self.project.media, plan), self.auto.pictures_folder)
        threading.Thread(target=self._regenre, args=(plan, used, found, chosen, dict(self.settings.get("dictionary", {})), own), daemon=True, name="genre").start()

    def _regenre(self, plan: EditPlan, media: dict, found: dict, chosen: Chosen, dictionary: dict[str, str], own: tuple[Own, ...]) -> None:
        try:
            self._regenred.emit(plan, with_genre(plan, media, found, chosen.genre, chosen.use, fits, dictionary, own), chosen)
        except Exception:
            log.exception("The genre could not be changed")
            self._regenred.emit(plan, None, chosen)

    def _genre_ready(self, before: EditPlan, after: EditPlan | None, chosen: Chosen) -> None:
        if after is None:
            self._say("The genre could not be changed. The log has details (Help > Open log folder).")
        elif not any(plays(e) for e in after.video):
            self._say("Nothing would be left of this video in that genre.")
        elif self.project.plan != before:  # something was changed meanwhile
            self.change_genre(chosen)
        else:
            self.editor.keep_version("Before the new genre", auto=True)
            name = chosen.use.name if chosen.use else CLEAN.name
            self.activity.result, self.activity.can_go_again = f"The genre is now {name}.", False
            self._carry_out(before, after, "Change the genre", self._auto_done)

    def _add_files(self, items: list[MediaItem]) -> None:
        """Music, sound effects, pictures and clips that Auto Edit or the AI chose."""
        have = self._media()
        for item in (fresh := [i for i in items if i.id not in have]):
            self.project.add_media(item)
            self.library.model.append(Row(item.path, item))
        self.importer.make_thumbs(fresh)

    def _auto_edited(self, plan: EditPlan, files: list[MediaItem]) -> None:
        self._add_files(files)
        if self.project.plan.video:
            self.editor.keep_version("Before Auto Edit", auto=True)
        self.activity.result, self.activity.can_go_again = self.auto.told, True
        if self.live.on and self.live.speed != INSTANT:
            self.auto.hide()  # the agents are in the main window
        self._carry_out(self.project.plan, plan, "Auto Edit", self._auto_done)

    def _auto_done(self, run: Run) -> None:
        self.preview.show_mode(True)
        self.preview.go_to_start()
        self._check_after(run)

    def _auto_edit_again(self) -> None:
        """Other settings for the same video, so take the last result back first."""
        self.live.finish()
        if self.editor.undo_label == "Auto Edit":
            self.editor.undo()
        self._start_auto(self.auto.edited)

    # The AI

    def open_ai_settings(self) -> None:
        AISettings(self.assistant, self.auto if self.auto.isVisible() else self).open()

    def open_chat(self) -> None:
        self.side.tabs.setCurrentWidget(self.side.chat)
        self.side.chat.input.setFocus()

    def _names(self) -> dict[str, str]:
        return {item.id: item.path.stem for item in self.project.media}

    def _glow(self, ids, plan: EditPlan | None) -> None:
        self._glowing = plan
        self.timeline.canvas.mark(ids)

    def _ai_edited(self, before: EditPlan, after: EditPlan, files: list[MediaItem]) -> None:
        """The answer of the AI, as one step that can be undone."""
        self._add_files(files)
        now = self.project.plan
        self.editor.keep_version("Before AI edit", auto=True)
        self.activity.result, self.activity.can_go_again = "", False
        self._carry_out(before, after, "AI edit", lambda run: self._ai_done(now, run))

    def _ai_done(self, before: EditPlan, run: Run) -> None:
        after = self.project.plan
        done, notes = changes(before, after, self._names()), []
        left = sum(entry.skipped for entry in run.log)
        if left:
            notes.append(f"{'1 edit was' if left == 1 else f'{left} edits were'} left out, because you changed that part yourself.")
        if run.stopped:
            notes.append("You stopped the agents. What was finished stays." if done else "You took this back.")
        self._glow({i for change in done for i in change.ids}, after)
        self.preview.show_mode(True)
        if done:
            self._go_to(done[0].at)
        self.side.chat.show_changes(done, after if done else None, tuple(notes))
        self._check_after(run)

    def _undo_ai(self, result: EditPlan) -> None:
        if self.project.plan == result:
            self.editor.undo()

    # The agents

    def _carry_out(self, before: EditPlan, after: EditPlan, label: str, done, follow: Agent = Agent.CUTTER) -> None:
        if self.live.on:
            self._left.setCurrentWidget(self.activity)
        self.preview.pause()
        self.preview.show_mode(True)
        self.bottom.show_page(Bottom.TIMELINE)  # where the agents work
        self.timeline.canvas.expect(after)
        self.live.carry_out(before, after, label, done, follow)
        media = {m: item for m, item in self._media().items() if m in before.media_ids() | after.media_ids()}
        self._ran = Recording(label, before, after, self.live.run.steps, media)

    def _agents_moved(self) -> None:
        """The first step of a new edit: now there is something to show."""
        if self.live.busy and self.live.follow and not self.preview.editing:
            self.preview.show_mode(True)

    def _check_after(self, run: Run) -> None:
        """The Checker looks at the finished edit."""
        if self.live.on and not run.stopped and self.project.plan.video:
            self.live.start_check()
            self.side.edits.problems.check()

    def _think(self, text: str) -> None:
        self.live.think(text)
        if text and self.live.on and not self.live.moving:
            self._left.setCurrentWidget(self.activity)

    def _show_library(self) -> None:
        self._left.setCurrentWidget(self.library)

    def _stop_following(self) -> None:
        """The user looks somewhere else now."""
        if self.live.busy:
            self.live.follow = None
            self.activity.refresh()

    def _spot_on(self, widget: QWidget, box: QRectF | None = None) -> QRectF:
        """A part of a widget, in the pixels of this window."""
        return (box or QRectF(widget.rect())).translated(QPointF(widget.mapTo(self, widget.rect().topLeft())))

    def _place_of(self, step: Step, spot: Spot) -> QRectF:
        """Where a step happens in this window."""
        canvas = self.timeline.canvas
        if in_picture(step):
            return self._spot_on(self.preview.screen_view)
        if is_look(step):
            panel = self.side.subtitles
            return self._spot_on(panel.look if panel.look.isVisible() else self.timeline.heads.heads["subtitles"])
        if not canvas.isVisible():  # the timeline is still empty
            middle = self._spot_on(self.timeline).center()
            return QRectF(middle.x() - 90, middle.y() - 30, 180, 60)
        return self._spot_on(canvas.viewport(), canvas.place(spot.track, spot.start, spot.end))

    def _agents_home(self) -> QPointF:
        """Where the cursors come from: the chat when that is open, or else the Auto Edit button."""
        chat = self.side.chat
        if chat.isVisible():
            return self._spot_on(chat).center() + QPointF(-120, -60)  # above its buttons
        return self._spot_on(self._auto_button).center()

    def _open_entry(self, entry: Entry) -> None:
        """A line of the log: go to that edit. It is found by its content, because other edits may have changed it."""
        if entry.step is None or not self.project.plan.video:
            return
        ids = [i for i in entry.step.ids(self.project.plan) if i in {e.id for e in (*self.project.plan.video, *self.project.plan.layers)}]
        if ids:
            self.live.follow = None
            self.commands.jump(ids)
        elif entry.at is not None:
            self._go_to(min(entry.at, Arrangement(self.project.plan).length))

    def _fill_agents(self, menu: QMenu) -> None:
        menu.clear()
        live = self.live
        fill_options(menu, live)
        menu.addSeparator()
        for text, ready, do in (
            ("Resume" if live.paused else "Pause", live.moving, lambda: live.pause(not live.paused)),
            ("Stop", live.busy, live.stop),
            ("Skip animation", live.moving, live.skip),
        ):
            menu.addAction(text, do).setEnabled(ready)
        menu.addSeparator()
        menu.addAction("Show what they did", lambda: self._left.setCurrentWidget(self.activity))
        menu.addAction("Replay the last run…", self.replay).setEnabled(self._ran is not None and bool(self._ran.steps))

    def replay(self) -> None:
        """Watch the last run again, or save it as a video."""
        if self._ran is None or not self._ran.steps:
            return
        self.live.finish()
        self.preview.pause()
        recording = replace(self._ran, files=dict(self.copies.files), waves=dict(self.copies.waves), cuts={m: self._scene_cuts(m) for m in self._ran.media})
        folder = Path(self.settings.get("export_folder") or self._projects_folder())
        ReplayWindow(recording, folder, self, self.live.speed).open()

    # Looking at the edit: review, problems, versions, before and after

    def review_edits(self) -> None:
        """Every cut and effect, one by one. When there are none, just watch it."""
        if not self.project.plan.video:
            self._say("There is nothing to review yet. Select a video and press Auto Edit first.")
        elif not self.review.start():
            self._say("There are no cuts or effects to review, so here is the whole edit.")
            self.preview.show_mode(True)
            self.preview.go_to_start()
            self.preview.toggle()

    def _play_part(self, start: float, end: float) -> None:
        self.preview.play_part(start, end)
        self.timeline.canvas.show_moment((start + end) / 2)

    def _fix_reviewed(self) -> None:
        self.preview.pause()
        self.side.tabs.setCurrentWidget(self.side.inspector)

    def check_edit(self) -> None:
        if self.project.plan.video:
            self._show_problems()
            self.side.edits.problems.check()
        else:
            self._say("There is nothing to check yet. Select a video and press Auto Edit first.")

    def _show_problems(self) -> None:
        self.side.tabs.setCurrentWidget(self.side.edits)
        self.side.edits.show_view(self.side.edits.problems)

    def _check_facts(self) -> tuple:
        """What the check for problems needs, as it is now."""
        media, used = self._media(), self.project.plan.media_ids()
        found = {m: self.analyzer.result(m) for m in used}
        return media, found, {m for m in used if m not in media or not media[m].path.is_file()}, dict(self.copies.sounds), self._extra(self.project.plan)

    def _words_of(self, media_id: str) -> list:
        """The spoken words of a file, corrected with the user's dictionary."""
        found, fixes = self.analyzer.result(media_id), self.settings.get("dictionary", {})
        if not found or not found.transcript:
            return []
        known = self._word_cache.get(media_id)
        if not known or known[0] is not found or known[1] != fixes:
            known = self._word_cache[media_id] = found, dict(fixes), tidy_words(found, fixes)
        return known[2]

    def _analyze_edit(self) -> None:
        """The first file of the edit that has no transcript yet."""
        media = self._media()
        for media_id in dict.fromkeys(e.media_id for e in self.project.plan.video):
            found = self.analyzer.result(media_id)
            if media_id in media and media[media_id].has_audio and not (found and found.transcript):
                self.analyze(media[media_id])
                return
        self._say("No spoken words were found in these files.")

    def _show_before(self, on: bool) -> None:
        """The original at the same moment, or the edit again."""
        plan, order = self.project.plan, Arrangement(self.project.plan)
        if not on or not plan.video:
            self.preview.back(leave=True)
            return
        self._original = original(plan, self._media())
        clip, at = order.clip_at(self.preview.edit_position), 0.0
        if clip:
            at = Arrangement(self._original).find(clip.edit.media_id, clip.to_source(self.preview.edit_position)) or 0.0
        self._other = "before"
        self.preview.show_other(self._scene(self._original), "Before: the original, without your edits", at)
        self.preview.before.setChecked(True)

    _other = ""

    def _left_other(self, there: float) -> None:
        """Back in the edit, at the moment the user was looking at in the original."""
        if self._other == "before" and (clip := Arrangement(self._original).clip_at(there)):
            at = Arrangement(self.project.plan).nearest(clip.edit.media_id, clip.to_source(there))
            if at is not None:
                self.preview.edit.seek(at)
        self._other = ""

    def _preview_version(self, version: Version) -> None:
        if not version.plan.video:
            self._say("This version is empty.")
            return
        self.preview.show_other(self._scene(version.plan, extra=self._extra(version.plan)), f"Version: {version.name}", 0, lambda: self._restore_version(version))
        self.copies.need([m for m in self._media().values() if m.id in version.plan.media_ids()], int(self.choices.preview))

    def _restore_version(self, version: Version) -> None:
        self.preview.back(leave=True)
        self.editor.keep_version("Before going back", auto=True)
        self.editor.apply(version.plan, "restore version")
        self._say(f'This is "{version.name}" again. Undo (Ctrl+Z) takes that back.')

    def open_dictionary(self) -> None:
        DictionaryWindow(self.settings, self.auto if self.auto.isVisible() else self).exec()

    def export(self) -> None:
        self.live.finish()
        plan = self.project.plan
        if not Arrangement(plan).clips:
            self._say("Everything is removed, so there is nothing to export." if plan.video else "There is nothing to export yet. Select a video and press Auto Edit first.")
            return
        if gone := self._missing_files(plan.media_ids()):
            self.library.notice.show_text(f"{gone[0]} was not found. Select it and choose Locate file.")
            return
        self.preview.pause()
        media = self._media()
        first = media[next((e for e in plan.video if not is_brand(e)), plan.video[0]).media_id].path.stem
        found = self.commands._all_found()
        self.exports.show_for(plan, media, self.project.path.stem if self.project.path else f"{first} edited", self._chosen_part(plan), lambda now: shaped(now, "reel", media, found, fits))
        if not self.exports.exporter.busy:
            self.exports.checking()
            self.side.edits.problems.check()

    def _chosen_part(self, plan: EditPlan) -> tuple[float, float] | None:
        """From the first to the last clip that is selected on the timeline, in the finished video."""
        clips = [c for c in Arrangement(plan).clips if c.id in self.editor.selected]
        if not clips or len(clips) == len(Arrangement(plan).clips):
            return None
        return clips[0].at, clips[-1].until

    # Analysis

    def analyze_selected(self) -> None:
        if self.preview.item and self.preview.item.plays:
            self.analyze(self.preview.item)
        else:
            self.library.notice.show_text("Select a video or sound file first, then analyze it.")

    def analyze(self, item: MediaItem) -> None:
        """Find what isn't known yet about this file, in the language that was used last."""
        if (item := self._ours(item)) is None:
            return
        self.library.select(item.id)
        self.side.tabs.setCurrentWidget(self.side.analysis)
        found = self.analyzer.result(item.id)
        self._start_analysis(item, found.transcript.asked if found and found.transcript else self.settings.get("speech_language", "auto"))

    def _analyze_shown(self, language: str) -> None:
        self.settings.set("speech_language", language)
        self._start_analysis(self.preview.item, language)

    def _start_analysis(self, item: MediaItem, language: str) -> None:
        if item.path.is_file():
            self.analyzer.analyze(item, self.choices.model.id, language, self.choices.card)
        else:
            self._select(item)  # shows that the file is gone

    def _show_analysis(self) -> None:
        item = self.preview.item
        row = self.library.model.find(item.id) if item else None
        found = self.analyzer.result(item.id) if item else None
        missing = bool(row and row.missing)
        if missing and found is None:
            found = Analysis()
        work = self.analyzer.work(item.id) if item else None
        self.side.analysis.show_file(item, missing, found, work, self.choices.model, self.settings.get("speech_language", "auto"))
        silences = found.sound.silences if found and found.sound else ()
        self.preview.set_file_marks(list(found.cuts or ()) if found else [], [(s.start, s.end) for s in silences])

    def _analysis_changed(self, media_id: str) -> None:
        row = self.library.model.find(media_id)
        if not row:
            return
        if self._coding_wanted and self.analyzer.result(media_id) is not None:
            wanted, self._coding_wanted = self._coding_wanted, ""
            self.another_coding(wanted)
        work = self.analyzer.work(media_id)
        note = "" if not work else f"Analyzing… {work.done:.0%}" if work.step else "Waiting to analyze"
        if note != row.note:
            row.note = note
            self.library.model.changed(row)
        if self.preview.item and self.preview.item.id == media_id:
            self._show_analysis()
        if not work and any(e.media_id == media_id for e in self.project.plan.video):
            self.side.subtitles.transcript.refresh()
            self._show_edit()  # the music makes room for the words
        elif not work and media_id in self.project.plan.media_ids():
            self.timeline.canvas.show_beats()
            self._learn_beats()

    def _analysis_failed(self, media_id: str, message: str) -> None:
        row = self.library.model.find(media_id)
        if self.preview.item and self.preview.item.id == media_id:
            self._show_analysis()
            self.side.analysis.notice.show_text(message)
        elif row:
            self.library.notice.show_text(f"Could not finish analyzing {row.path.name}. {message}")

    def open_pc_check(self) -> None:
        self.settings.set("pc_checked", True)
        if self.pc_check is None:
            self.pc_check = PCCheck(self.choices, self)
            self.pc_check.changed.connect(self._show_analysis)
            self.pc_check.changed.connect(self._edit_changed)
        self.pc_check.open()

    def first_run_check(self) -> None:
        if not self.settings.get("pc_checked"):
            self.open_pc_check()

    # Drag and drop

    def _dropped(self, event) -> list[Path]:
        return [Path(url.toLocalFile()) for url in event.mimeData().urls() if url.isLocalFile()]

    def dragEnterEvent(self, event):
        if self._dropped(event):
            event.acceptProposedAction()
            self._show_dropping(True)

    def dragLeaveEvent(self, event):
        self._show_dropping(False)

    def dropEvent(self, event):
        self._show_dropping(False)
        paths = self._dropped(event)
        event.acceptProposedAction()
        projects = [p for p in paths if p.suffix.lower() == PROJECT_SUFFIX]
        if projects:
            self.open_path(projects[0])
        elif not self._dropped_picture(paths, event.position()):
            folder = self._folder_under(event.position().toPoint())
            if folder is not None and self.library.place == Library.OWN:
                self._add_always(paths, folder)
            else:
                self.import_media(paths, folder or "")

    def _folder_under(self, at: QPoint) -> str | None:
        """The folder of the resources there, or "" beside the folders. None somewhere else in the window."""
        if not self.library.isVisible() or not self.library.rect().contains(self.library.mapFrom(self, at)):
            return None
        view = self.library.view.viewport()
        return self.library.view.folder_at(view.mapFrom(self, at)) if self.library.view.isVisible() and view.rect().contains(view.mapFrom(self, at)) else ""

    def _dropped_picture(self, paths: list[Path], spot: QPointF) -> bool:
        """A file from Windows on the edit in the preview: a picture is shown there, and on an overlay or a shape also a clip takes its place."""
        screen = self.preview.screen_view
        if len(paths) != 1 or not self.preview.shows_edit or not screen.isVisible() or paths[0].suffix.lower() not in IMAGE_TYPES + VIDEO_TYPES + MODEL_TYPES:
            return False
        where = screen.share(QPointF(screen.mapFrom(self, spot.toPoint())))
        if where and paths[0].suffix.lower() in MODEL_TYPES:
            self._with_file(paths[0].absolute(), lambda item: self._show_model(item, None, where))
            return True
        onto = self.commands.under(*where) if where else None
        if where is None or not onto and paths[0].suffix.lower() not in IMAGE_TYPES:
            return False
        self._use_over(paths[0].absolute(), (onto,) if onto else (), None, None if onto else where)
        return True

    def _show_dropping(self, on: bool) -> None:
        self.library.setProperty("dropping", on)
        self.library.style().unpolish(self.library)
        self.library.style().polish(self.library)

    # Downloads

    def open_downloads(self) -> None:
        self.downloads.show()
        self.downloads.raise_()
        self.downloads.activateWindow()

    def _show_downloads(self) -> None:
        active = len(self.downloads.queue.active)
        self._download_button.setText(f"Download ({active})" if active else "Download")

    def _download_failed(self, item: Download) -> None:
        if not self.downloads.isVisible():
            name = item.info.title if item.info else item.url
            self.library.notice.show_text(f"Could not download {name}. Open Download to see why.")

    def _ok_to_stop_downloads(self) -> bool:
        active = len(self.downloads.queue.active)
        what = "A video is" if active == 1 else f"{active} videos are"
        return not active or self._ok_to_stop(f"{what} still downloading. Stop and close?", "Keep downloading")

    def _ok_to_stop_export(self) -> bool:
        return not self.exports.exporter.busy or self._ok_to_stop("Your video is still being exported. Stop and close?", "Keep exporting")

    def _ok_to_stop_making(self) -> bool:
        left = sum(not t.over for t in self.extras.maker.tasks)
        return not self.extras.maker.busy or self._ok_to_stop(f"ForgeCut is still making {left} {'video' if left == 1 else 'videos'}. Stop and close?", "Keep going")

    def _ok_to_stop(self, question: str, no: str) -> bool:
        return self._ok_to(question, "Stop and close", no)

    def _ok_to(self, question: str, yes: str, no: str) -> bool:
        box = QMessageBox(QMessageBox.Icon.NoIcon, APP_NAME, question, parent=self)
        stop = box.addButton(yes, QMessageBox.ButtonRole.DestructiveRole)
        stay = box.addButton(no, QMessageBox.ButtonRole.RejectRole)
        box.setDefaultButton(stay)
        box.setEscapeButton(stay)
        box.exec()
        return box.clickedButton() is stop

    # Messages and closing

    def _tell(self, title: str, text: str) -> None:
        box = QMessageBox(QMessageBox.Icon.NoIcon, APP_NAME, title, QMessageBox.StandardButton.Ok, self)
        box.setInformativeText(text)
        box.exec()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key.Key_Escape and (self.review.active or self.preview.browsing):
            self.review.stop() if self.review.active else self.preview.back(leave=True)
        else:
            super().keyPressEvent(event)

    def closeEvent(self, event):
        if not self._ok_to_stop_downloads() or not self._ok_to_stop_export() or not self._ok_to_stop_making() or not self._ok_to_leave():
            event.ignore()
            return
        for gallery in (*self._galleries.values(), *self.browsers.values()):
            if gallery.isVisible():
                gallery.reject()
        self.library.finish()
        self.autosave.close()
        self.exports.exporter.cancel()
        self.extras.close()
        for name, save in self._view_parts(restoring=False):
            self.settings.set(name, base64.b64encode(save().data()).decode())
        self.downloads.close()
        self.downloads.queue.close()
        self.analyzer.close()
        self.preview.set_edit(None, {})
        self.preview.edit.close()
        self.preview.show_item(None)
        self.fusion.small.close()
        for window in (self.coding, self.documentary):
            if window:
                window.reject()
                window.close_player()
        self.copies.close()
        self.loudness.close()
        self.importer.close()
        event.accept()
