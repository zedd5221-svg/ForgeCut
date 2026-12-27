"""The queue: many videos, or many moments of one, each analyzed, edited, saved and exported, one after another.

When one of them goes wrong, the others still get done. It lives in the window's thread. The work happens in threads
and in the programs of the analysis and the export.
"""

import logging
import shutil
import threading
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import count
from pathlib import Path

from PySide6.QtCore import QObject, Signal

from ..analysis.analyzer import Analyzer
from ..auto.edit import auto_edit, playing_clips
from ..auto.folders import Found, Wanted, as_song, gather
from ..auto.overlays import own_of
from ..captions.layout import fits
from ..media.probe import MediaError, probe
from ..plan.schema import Clip, EditPlan
from ..plan.timing import Arrangement, format_of
from ..project.model import MediaItem, Project
from ..project.store import ProjectError, save_project
from ..render.exporter import Exporter, megabits
from ..render.job import free_name, make_job, safe_name
from ..render.presets import Preset, file_factor, preset_of, shape_for
from .brand import Brand, Kit, open_kit
from .style import Style, options_of

log = logging.getLogger(__name__)
WAITING, OPENING, ANALYZING, MUSIC, EDITING, EXPORTING, DONE, FAILED, STOPPED = "waiting", "opening", "analyzing", "music", "editing", "exporting", "done", "failed", "stopped"
MB = 1024**2
_numbers = count(1)


@dataclass(frozen=True)
class Recipe:
    """What happens to every one of them."""

    style: Style
    folder: Path
    preset: Preset = field(default_factory=lambda: preset_of("same"))
    video: bool = True  # make the finished video
    project: bool = True  # save a project, to change it later
    subtitles: str = "burned"
    language: str = "auto"
    model: str = ""
    card: bool = True  # for the speech model
    export_card: bool = True
    music: Path | None = None  # folders
    sounds: Path | None = None
    pictures: Path | None = None
    brand: Brand | None = None
    dictionary: dict[str, str] = field(default_factory=dict)
    last_song: str = ""


@dataclass
class Task:
    """One video to make. `part` is from which second to which of the file; None is all of it."""

    name: str
    path: Path
    item: MediaItem | None = None
    part: tuple[float, float] | None = None
    id: int = field(default_factory=lambda: next(_numbers))
    stage: str = WAITING
    step: str = ""  # of the analysis
    done: float = 0.0  # 0 to 1, of this stage
    left: float = -1  # seconds
    error: str = ""
    out: Path | None = None
    project: Path | None = None
    length: float = 0.0  # of the finished video

    @property
    def over(self) -> bool:
        return self.stage in (DONE, FAILED, STOPPED)


class Maker(QObject):
    changed = Signal(object)  # Task
    finished = Signal()  # every one of them is done, or could not be done

    _opened = Signal(int, object, str)  # number of the try, MediaItem, problem
    _found = Signal(int, object, str)  # Found
    _edited = Signal(int, object, object, float, str)  # ExportJob or None, path of the project, length, problem

    def __init__(self, analyzer: Analyzer, ready: Callable, parent: QObject | None = None):
        """`ready` tells whether everything is known about a file: item, analysis, language."""
        super().__init__(parent)
        self._analyzer, self._ready = analyzer, ready
        self.tasks: list[Task] = []
        self.recipe: Recipe | None = None
        self.now: Task | None = None
        self._try = 0
        self._asked: set[str] = set()
        self._files: Found | None = None
        self._last_song = ""
        self.exporter = Exporter(self)
        self.exporter.progress.connect(self._exporting)
        self.exporter.finished.connect(lambda out: self._end(DONE))
        self.exporter.failed.connect(lambda message: self._end(FAILED, message))
        self._opened.connect(self._is_open)
        self._found.connect(self._files_found)
        self._edited.connect(self._is_edited)
        analyzer.changed.connect(self._analysis_changed)
        analyzer.failed.connect(self._analysis_failed)

    @property
    def busy(self) -> bool:
        return self.now is not None

    def start(self, tasks: list[Task], recipe: Recipe) -> None:
        if self.busy:
            return
        self.tasks, self.recipe, self._last_song = list(tasks), recipe, recipe.last_song
        self._next()

    def stop(self) -> None:
        """What is finished stays. The one that is being made is thrown away."""
        self._try += 1
        task, self.now = self.now, None
        self.exporter.cancel()
        for media_id in self._asked:
            self._analyzer.cancel(media_id)
        for one in self.tasks:
            if not one.over:
                one.stage, one.done = STOPPED, 0.0
                self.changed.emit(one)
        if task:
            self.finished.emit()

    def close(self) -> None:
        self._try += 1
        self.now = None
        self.exporter.cancel()

    # One after another

    def _next(self) -> None:
        self._try += 1
        self._asked, self._files = set(), None
        self.now = next((t for t in self.tasks if not t.over), None)
        if self.now is None:
            self.finished.emit()
            return
        self._show(OPENING)
        if self.now.item is not None:
            self._go_on()
        else:
            threading.Thread(target=self._open, args=(self._try, self.now.path), daemon=True, name="open").start()

    def _show(self, stage: str, done: float = 0.0, step: str = "", left: float = -1) -> None:
        task = self.now
        task.stage, task.done, task.step, task.left = stage, done, step, left
        self.changed.emit(task)

    def _end(self, stage: str, error: str = "") -> None:
        if self.now is None:
            return
        self.now.error = error
        self._show(stage, 1.0 if stage == DONE else 0.0)
        if error:
            log.warning("%s could not be made: %s", self.now.name, error)
        self._next()

    def _open(self, this: int, path: Path) -> None:
        try:
            item = probe(path)
            self._opened.emit(this, item, "" if item.kind == "video" else "This is not a video.")
        except MediaError as e:
            self._opened.emit(this, None, str(e))
        except Exception:
            log.exception("Could not open a file")
            self._opened.emit(this, None, "This file could not be opened. The log has details.")

    def _is_open(self, this: int, item: MediaItem | None, problem: str) -> None:
        if this != self._try or self.now is None:
            return
        if problem:
            self._end(FAILED, problem)
            return
        self.now.item = item
        self._go_on()

    # Analysis and music

    def _go_on(self) -> None:
        item, recipe = self.now.item, self.recipe
        self._analyzer.look(item)
        found = self._analyzer.result(item.id)
        if found is None:
            return  # what is known already is being read; `changed` comes then
        if self._analyzer.work(item.id):
            return
        if not self._ready(item, found, recipe.language):
            if item.id in self._asked:
                self._end(FAILED, "This video could not be analyzed.")
                return
            self._asked.add(item.id)
            self._show(ANALYZING)
            self._analyzer.analyze(item, recipe.model, recipe.language, recipe.card)
            return
        if self._files is None:
            self._find_files()
            return
        song = self._files.song
        if song:
            self._analyzer.look(song)
            known = self._analyzer.result(song.id)
            if known is None:
                return
            if self._analyzer.work(song.id):
                return
            if (known.beats is None or known.sound is None) and song.id not in self._asked:
                self._asked.add(song.id)
                self._show(MUSIC)
                self._analyzer.listen_to_music(song)
                return
        self._show(EDITING)
        task = self.now
        args = (self._try, item, task.part, task.name, found, self._files, self._analyzer.result(song.id) if song else None, recipe)
        threading.Thread(target=self._edit, args=args, daemon=True, name="making").start()

    def _find_files(self) -> None:
        recipe, item, part = self.recipe, self.now.item, self.now.part
        style = recipe.style
        length = part[1] - part[0] if part else item.duration
        wanted = Wanted(
            recipe.music if style.music else None, recipe.sounds if style.sounds and style.zooms else None, min(length, style.length or length), self._last_song,
            style.genre.music.moods, recipe.pictures if style.overlays and style.genre.overlays.style != "none" else None, frozenset(),
        )  # fmt: skip
        if wanted.song is None and wanted.effects is None and wanted.pictures is None:
            self._files = Found()
            self._go_on()
            return
        self._show(MUSIC)
        threading.Thread(target=self._gather, args=(self._try, wanted, self._analyzer.result(item.id)), daemon=True, name="files").start()

    def _gather(self, this: int, wanted: Wanted, found) -> None:
        from dataclasses import replace

        from ..auto.overlays import said_names

        try:
            if wanted.pictures:
                wanted = replace(wanted, said=said_names([found]))
            self._found.emit(this, gather(wanted, (), lambda: this != self._try), "")
        except MediaError as e:
            self._found.emit(this, None, str(e))
        except Exception:
            log.exception("Could not look in the folders")
            self._found.emit(this, None, "Your folders could not be read. The log has details.")

    def _files_found(self, this: int, found: Found | None, problem: str) -> None:
        if this != self._try or self.now is None:
            return
        if problem:  # without music it is still a video
            log.warning("No files for %s: %s", self.now.name, problem)
        self._files = found or Found()
        if self._files.song:
            self._last_song = str(self._files.song.path)
        self._go_on()

    @property
    def last_song(self) -> str:
        return self._last_song

    def _analysis_changed(self, media_id: str) -> None:
        if self.now is None or self.now.item is None or self.now.stage not in (OPENING, ANALYZING, MUSIC):
            return
        song = self._files.song if self._files else None
        if media_id != self.now.item.id and not (song and media_id == song.id):
            return
        work = self._analyzer.work(media_id)
        if not work:
            self._go_on()
        elif work.step and self.now.stage == ANALYZING:
            place = work.steps.index(work.step) if work.step in work.steps else 0
            self._show(ANALYZING, (place + work.done) / max(1, len(work.steps)), work.step)

    def _analysis_failed(self, media_id: str, message: str) -> None:
        if self.now and self.now.item and media_id == self.now.item.id and self.now.stage == ANALYZING:
            self._end(FAILED, message)

    # The edit

    def _edit(self, this: int, item: MediaItem, part, name: str, found, files: Found, beats, recipe: Recipe) -> None:
        try:
            plan, media = edit_of(item, part, found, files, beats, recipe)
            if not playing_clips(plan):
                self._edited.emit(this, None, None, 0.0, "Nothing would be left of this video with this template.")
                return
            if this != self._try:
                return
            recipe.folder.mkdir(parents=True, exist_ok=True)
            length, saved, job = Arrangement(plan).length, None, None
            title = free_name(recipe.folder, safe_name(name) or "Video", (".mp4", ".forgecut"))
            if recipe.project:
                saved = recipe.folder / f"{title}.forgecut"
                save_project(Project(list(media.values()), plan), saved)
            if recipe.video:
                own = format_of(plan, media.get)
                shape = shape_for(recipe.preset, own)
                needed = megabits(shape.width, shape.height, shape.fps) * file_factor(recipe.preset.quality) * 1e6 / 8 * length * 2 + 100 * MB
                if shutil.disk_usage(recipe.folder).free < needed:
                    self._edited.emit(this, None, saved, length, f"There is too little space on {recipe.folder.drive or recipe.folder}. Free some space, or choose another folder.")
                    return
                job = make_job(plan, media, shape, recipe.folder / f"{title}.mp4", recipe.subtitles, recipe.export_card, recipe.preset.quality)
            self._edited.emit(this, job, saved, length, "")
        except ProjectError as e:
            self._edited.emit(this, None, None, 0.0, str(e))
        except OSError:
            log.exception("Could not write")
            self._edited.emit(this, None, None, 0.0, "Could not write to the folder. Check that it still exists and has free space.")
        except Exception:
            log.exception("Could not make %s", name)
            self._edited.emit(this, None, None, 0.0, "Something went wrong with this one. The log has details (Help > Open log folder).")

    def _is_edited(self, this: int, job, saved: Path | None, length: float, problem: str) -> None:
        if this != self._try or self.now is None:
            if job:
                shutil.rmtree(job.folder, ignore_errors=True)
            return
        self.now.project, self.now.length = saved, length
        if problem:
            self._end(FAILED, problem)
        elif job is None:
            self._end(DONE)
        else:
            self.now.out = job.out
            self._show(EXPORTING)
            self.exporter.start(job)

    def _exporting(self, stage: str, done: float, left: float) -> None:
        if self.now and self.now.stage == EXPORTING:
            self._show(EXPORTING, done * 0.05 if stage == "sound" else 0.05 + 0.95 * done, left=left)


def edit_of(item: MediaItem, part: tuple[float, float] | None, found, files: Found, beats, recipe: Recipe) -> tuple[EditPlan, dict[str, MediaItem]]:
    """The edit of one video with a style template, and the files in it."""
    media = {i.id: i for i in (item, *files.items)}
    kit: Kit | None = open_kit(recipe.brand) if recipe.brand and recipe.style.brand else None
    start, end = part or (0.0, item.duration)
    plan = EditPlan(video=(Clip(media_id=item.id, start=max(0.0, start), end=min(item.duration, end)),))
    changes = {"shape": "reel"} if recipe.preset.tall else {}
    options = options_of(recipe.style, as_song(files.song, beats) if files.song else None, files.as_effects(), own_of(files.pictures, recipe.pictures), kit, **changes)
    plan = auto_edit(plan, {item.id: item} | {i.id: i for i in files.pictures}, {item.id: found}, options, fits, recipe.dictionary)
    # Nobody looks at these before they are exported, so there are no drawings that wait for a picture of the user.
    plan = plan.changed(layers=tuple(l for l in plan.layers if not (l.type == "overlay" and l.settings.stand_in)))
    media |= {i.id: i for i in kit.items} if kit else {}
    used = plan.media_ids()
    return plan, {m: i for m, i in media.items() if m in used or m == item.id}
