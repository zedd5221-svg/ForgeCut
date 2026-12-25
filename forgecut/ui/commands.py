"""What the user can do to the edit. The menus, the timeline and the subtitle list all use these,
so a locked track is respected everywhere and everything can be undone."""

import math
from collections.abc import Callable, Iterable

from PySide6.QtCore import QObject, Signal

from ..captions import edits as lines
from ..captions.layout import fits
from ..captions.look import look_for, look_of
from ..captions.shown import Shown, shown_captions
from ..plan import edits
from ..plan.schema import EditPlan, Format
from ..plan.timing import Arrangement, format_of
from ..project.editor import Editor
from ..project.model import MediaItem

TRACK_NAMES = {"video": "Video", "subtitles": "Subtitles", "voice": "Voice"}


class Commands(QObject):
    said = Signal(str)  # why something didn't happen
    go_to = Signal(float)  # a moment of the edit to show

    def __init__(self, editor: Editor, media: Callable[[], dict[str, MediaItem]], position: Callable[[], float], parent: QObject | None = None):
        super().__init__(parent)
        self.editor, self._media, self._position = editor, media, position
        self._clipboard: list[edits.Copied] = []

    @property
    def plan(self) -> EditPlan:
        return self.editor.plan

    @property
    def shape(self) -> Format:
        return format_of(self.plan, self._media().get)

    def open(self, track: str) -> bool:
        """Whether this track may be changed."""
        if getattr(self.plan.tracks, track).locked:
            self.said.emit(f"The {TRACK_NAMES[track]} track is locked. Click its lock on the timeline to change it.")
            return False
        return True

    @property
    def playhead(self) -> float:
        return self._position()

    # What is selected

    def selected_clips(self) -> list[str]:
        return [clip.id for clip in Arrangement(self.plan).clips if clip.id in self.editor.selected]

    def selected_cuts(self) -> list[str]:
        return [e.id for e in self.plan.video if e.id in self.editor.selected and e.type == "cut" and e.enabled]

    def selected_lines(self) -> list[Shown]:
        return [line for line in shown_captions(Arrangement(self.plan), all_tracks=True) if self.editor.selected & set(line.ids)]

    def select_all(self) -> None:
        self.editor.select(clip.id for clip in Arrangement(self.plan).clips)

    # Clips

    def split(self) -> None:
        """The selected subtitle, or else the clip, where the playhead is."""
        at, chosen = self._position(), self.selected_lines()
        if chosen and not self.selected_clips():
            self.split_line(chosen[0].ids, at)
            return
        clip = Arrangement(self.plan).clip_at(at)
        if clip is None or not self.open("video"):
            return
        plan = edits.split(self.plan, clip.id, clip.to_source(at))
        if plan == self.plan:
            self.said.emit("Move the playhead to where you want to split. There is a cut here already.")
            return
        self.editor.apply(plan, "split")
        self.editor.select([Arrangement(plan).clip_at(at).id])

    def delete(self) -> None:
        clips, chosen = self.selected_clips(), self.selected_lines()
        if not clips and not chosen:
            self.said.emit("This part is removed already." if self.selected_cuts() else "Click a clip or a subtitle on the timeline first, then delete it.")
            return
        if (clips and not self.open("video")) or (chosen and not self.open("subtitles")):
            return
        what = f"delete {len(clips)} clips" if len(clips) > 1 else "delete clip" if clips else "delete subtitle"
        self.editor.apply(edits.delete(self.plan, [*clips, *(i for line in chosen for i in line.ids)]), what)

    def trim(self, clip_id: str, start: float, end: float) -> None:
        if self.open("video"):
            edit = next(e for e in self.plan.video if e.id == clip_id)
            self.editor.apply(edits.trim(self.plan, clip_id, start, end, self._media()[edit.media_id].duration), "trim")

    def move(self, ids: Iterable[str], to: int) -> None:
        if self.open("video"):
            self.editor.apply(edits.move(self.plan, ids, to), "move")

    def restore(self, ids: Iterable[str] | None = None) -> None:
        """Removed parts play again. Without `ids`, the selected ones."""
        ids = self.selected_cuts() if ids is None else list(ids)
        if not ids:
            self.said.emit("Click a removed part on the timeline first. They are the striped marks between clips.")
        elif self.open("video"):
            self.editor.apply(edits.restore(self.plan, ids), "restore")
            self.editor.select(ids)

    def give_back(self, ids: Iterable[str], seconds: float, from_start: bool) -> None:
        if self.open("video"):
            self.editor.apply(edits.give_back(self.plan, ids, seconds, from_start), "restore a part")

    def duplicate(self) -> None:
        if (clips := self._clips_to_use()) and self.open("video"):
            plan, new = edits.duplicate(self.plan, clips)
            self.editor.apply(plan, "duplicate")
            self._show_new(new)

    def copy(self) -> None:
        if clips := self._clips_to_use():
            self._clipboard = edits.copied(self.plan, clips)

    def cut(self) -> None:
        if (clips := self._clips_to_use()) and self.open("video"):
            self._clipboard = edits.copied(self.plan, clips)
            self.editor.apply(edits.delete(self.plan, clips), "cut")

    def paste(self) -> None:
        """At the start or end of the clip under the playhead, whichever is closer."""
        media = self._media()
        copies = [c for c in self._clipboard if c.clip.media_id in media]
        if not copies:
            self.said.emit("There is nothing to paste yet. Select a clip and press Ctrl+C first.")
        elif self.open("video"):
            plan, new = edits.paste(self.plan, copies, self.place_at(self._position()))
            self.editor.apply(plan, "paste")
            self._show_new(new)

    def add(self, items: list[MediaItem], to: int | None = None) -> None:
        """Whole files, at the end or before the clip with this number."""
        if not items or not self.open("video"):
            return
        plan, new = self.plan, []
        for number, item in enumerate(items):
            plan, clip_id = edits.add_media(plan, item.id, item.duration, None if to is None else to + number)
            new.append(clip_id)
        self.editor.apply(plan, "add to timeline")
        self._show_new(new)

    def place_at(self, out: float) -> int:
        """The number of the junction between clips that is closest."""
        order = Arrangement(self.plan)
        edges = [clip.at for clip in order.clips] + [order.length]
        return min(range(len(edges)), key=lambda n: abs(edges[n] - out))

    def _clips_to_use(self) -> list[str]:
        clips = self.selected_clips()
        if not clips:
            self.said.emit("Click a clip on the timeline first.")
        return clips

    def _show_new(self, ids: list[str]) -> None:
        self.editor.select(ids)
        self.go_to.emit(Arrangement(self.plan).clip(ids[0]).at)

    def set_track(self, name: str, **changes) -> None:
        track = getattr(self.plan.tracks, name).model_copy(update=changes)
        what = next(iter(changes))
        verb = {"hidden": ("mute" if name == "voice" else "hide", "unmute" if name == "voice" else "show"), "locked": ("lock", "unlock")}[what]
        self.editor.apply(self.plan.changed(tracks=self.plan.tracks.model_copy(update={name: track})), f"{verb[not changes[what]]} {TRACK_NAMES[name]}")

    # Subtitles. `ids` are the captions a line is made of.

    def show_line(self, line: Shown) -> None:
        """Its first frame."""
        fps = self.shape.fps
        self.go_to.emit(math.ceil(line.start * fps - 1e-4) / fps)

    def type_text(self, base: EditPlan, ids: Iterable[str], text: str) -> None:
        """While the user types: `base` is the plan from before."""
        if self.open("subtitles"):
            self.editor.apply(lines.set_text(base, ids, text), "subtitle text", f"text {next(iter(ids), '')}")

    def set_times(self, ids: Iterable[str], start: float, end: float) -> None:
        ids = list(ids)
        if self.open("subtitles"):
            self.editor.apply(lines.set_times(self.plan, ids, start, end), "subtitle timing", f"times {ids[0]}")

    def split_line(self, ids: Iterable[str], at: float | None = None) -> None:
        """At the word that is spoken at this moment, or in the middle."""
        line = lines.find_line(self.plan, ids)
        if line is None or not self.open("subtitles"):
            return
        if len(line.words) < 2:
            self.said.emit("A subtitle of one word can't be split.")
            return
        word = len(line.words) // 2
        if at is not None and line.start < at < line.end:
            word = min(range(1, len(line.words)), key=lambda n: abs(line.words[n].start - at))
        plan = lines.split_line(self.plan, line.ids, word)
        self.editor.apply(plan, "split subtitle")

    def merge_line(self, ids: Iterable[str]) -> None:
        if self.open("subtitles"):
            plan = lines.merge_lines(self.plan, ids, self.shape, fits)
            if plan is None:
                self.said.emit("These two can't be one subtitle: too long together, or too far apart.")
            else:
                self.editor.apply(plan, "merge subtitles")

    def add_line(self) -> None:
        if not self.open("subtitles"):
            return
        shown = shown_captions(Arrangement(self.plan), all_tracks=True)
        at = self._position()
        shape = self.shape
        look = look_of(min(shown, key=lambda l: abs(l.start - at)).settings) if shown else look_for("highlight", shape.height > shape.width)
        made = lines.add_line(self.plan, at, "New subtitle", look)
        if made is None:
            self.said.emit("There is no room for a subtitle here. Move the playhead to a moment without one.")
            return
        plan, new = made
        self.editor.apply(plan, "add subtitle")
        self.editor.select([new])
        self.show_line(lines.find_line(plan, [new]))

    def replace_text(self, find: str, new: str, exact: bool = False) -> int:
        if not self.open("subtitles"):
            return 0
        plan, count = lines.replace_text(self.plan, find, new, exact)
        self.editor.apply(plan, "find and replace")
        return count

    def restyle(self, changes: dict, kind: str, ids: Iterable[str] | None = None) -> None:
        if self.open("subtitles"):
            self.editor.apply(lines.restyle(self.plan, changes, self.shape, fits, None if ids is None else set(ids)), "subtitle look", kind)
