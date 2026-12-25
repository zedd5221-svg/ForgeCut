"""What the user can do to the edit. The menus, the timeline and the subtitle list all use these,
so a locked track is respected everywhere and everything can be undone."""

import math
from collections.abc import Callable, Iterable

from PySide6.QtCore import QObject, Signal

from ..analysis.result import FACE_STEP, Analysis
from ..auto.effects import focus
from ..auto.reframe import paths_for, shaped
from ..captions import edits as lines
from ..captions.layout import fits
from ..captions.look import look_for, look_of
from ..captions.shown import Shown, shown_captions
from ..plan import edits, effects
from ..plan.describe import when
from ..plan.schema import Crop, EditPlan, Format, FramePoint
from ..plan.timing import Arrangement, format_of, plays
from ..project.editor import Editor
from ..project.model import MediaItem

TRACK_NAMES = {"video": "Video", "effects": "Effects", "subtitles": "Subtitles", "voice": "Voice", "music": "Music", "sounds": "Sounds"}
HEARD = ("voice", "music", "sounds")
LONG_SOUND = 10  # seconds; a longer sound file is music
TRACK_OF = {
    "clip": "video", "cut": "video", "caption": "subtitles", "zoom": "effects", "reframe": "effects", "transition": "effects",
    "color": "effects", "music": "music", "sound": "sounds", "cleanup": "voice",
}  # fmt: skip


NO_FACES = "Faces are not known yet, so the middle is used. Select the file and press Analyze (Ctrl+T), then try again."
EFFECT_NAMES = {"zoom": "zoom", "reframe": "framing", "music": "music", "sound": "sound effect", "cleanup": "sound cleanup", "transition": "transition", "color": "color"}


class Commands(QObject):
    said = Signal(str)  # why something didn't happen
    go_to = Signal(float)  # a moment of the edit to show

    def __init__(self, editor: Editor, media: Callable[[], dict[str, MediaItem]], position: Callable[[], float],
                 found: Callable[[str], Analysis | None] = lambda _: None, parent: QObject | None = None):  # fmt: skip
        super().__init__(parent)
        self.editor, self._media, self._position, self.found = editor, media, position, found
        self._clipboard: list[edits.Copied] = []

    @property
    def plan(self) -> EditPlan:
        return self.editor.plan

    def media(self) -> dict[str, MediaItem]:
        return self._media()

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
        """Everything selected that doesn't play: removed parts, and clips that were turned off."""
        return [e.id for e in self.plan.video if e.id in self.editor.selected and not plays(e)]

    def selected_lines(self) -> list[Shown]:
        return [line for line in shown_captions(Arrangement(self.plan), all_tracks=True) if self.editor.selected & set(line.ids)]

    def selected_layers(self) -> list[str]:
        """Effects, music and sounds; not the subtitles."""
        return [l.id for l in self.plan.layers if l.id in self.editor.selected and l.type != "caption"]

    def edits(self, ids: Iterable[str]) -> list:
        ids = set(ids)
        return [e for e in (*self.plan.video, *self.plan.layers) if e.id in ids]

    def open_all(self, ids: Iterable[str]) -> bool:
        """Whether every track these edits are on may be changed."""
        return all(self.open(track) for track in {TRACK_OF[e.type] for e in self.edits(ids)})

    def jump(self, ids: Iterable[str]) -> None:
        """Select these edits, and show the first one."""
        ids = list(ids)
        self.editor.select(ids)
        if ids and (at := when(self.plan, ids[0])) is not None:
            fps = self.shape.fps
            self.go_to.emit(math.ceil(at * fps - 1e-4) / fps)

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
        clips, chosen, layers = self.selected_clips(), self.selected_lines(), self.selected_layers()
        if not clips and not chosen and not layers:
            self.said.emit("This part is removed already." if self.selected_cuts() else "Click something on the timeline first, then delete it.")
            return
        ids = [*clips, *layers, *(i for line in chosen for i in line.ids)]
        if self.open_all(ids):
            kinds = {e.type for e in self.edits(layers)}
            layer = f"delete {EFFECT_NAMES[next(iter(kinds))]}" if len(kinds) == 1 else "delete effects"
            what = f"delete {len(clips)} clips" if len(clips) > 1 else "delete clip" if clips else "delete subtitle" if chosen else layer
            self.editor.apply(edits.delete(self.plan, ids), what)

    def remove(self, ids: Iterable[str]) -> None:
        """As if these edits were never made. A removed part comes back."""
        ids = list(ids)
        if self.open_all(ids):
            self.editor.apply(edits.take_away(self.plan, ids), "remove edit" if len(ids) == 1 else f"remove {len(ids)} edits")

    def turn(self, ids: Iterable[str], on: bool) -> None:
        ids = list(ids)
        if ids and self.open_all(ids):
            self.editor.apply(edits.turn(self.plan, ids, on), f"turn {'on' if on else 'off'}" + (f" {len(ids)} edits" if len(ids) > 1 else ""))

    def lock(self, ids: Iterable[str], locked: bool) -> None:
        self.editor.apply(edits.lock(self.plan, ids, locked), "lock" if locked else "unlock")

    def set_clips(self, ids: Iterable[str], changes: dict, kind: str) -> None:
        """Speed, volume, place and so on. `kind` keeps a slider that is dragged one step."""
        ids = list(ids)
        if not ids or not self.open("video"):
            return
        plan = self.plan
        for clip in self.edits(ids):  # every clip has its own crop
            mine = dict(changes)
            if sides := {name: value for name, value in changes.items() if name in Crop.model_fields}:
                old = clip.settings.crop if clip.type == "clip" else Crop()
                crop = old.model_dump() | sides
                for name, other in (("left", "right"), ("right", "left"), ("top", "bottom"), ("bottom", "top")):
                    if name in sides:
                        crop[name] = min(crop[name], 0.95 - crop[other])
                mine = {k: v for k, v in changes.items() if k not in sides} | {"crop": crop}
            plan = edits.set_clips(plan, [clip.id], mine)
        self.editor.apply(plan, kind, f"clip {kind} {ids[0]}")

    def remove_words(self, parts: list[tuple[str, float, float]]) -> None:
        if parts and self.open("video"):
            self.editor.apply(edits.remove_parts(self.plan, parts, "Removed in the transcript"), "remove words")

    def bring_back(self, parts: list[tuple[str, float, float]]) -> None:
        if parts and self.open("video"):
            self.editor.apply(edits.bring_back(self.plan, parts), "bring back words")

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
        verb = {"hidden": ("mute", "unmute") if name in HEARD else ("hide", "show"), "locked": ("lock", "unlock")}[what]
        self.editor.apply(self.plan.changed(tracks=self.plan.tracks.model_copy(update={name: track})), f"{verb[not changes[what]]} {TRACK_NAMES[name]}")

    # Zooms, framing, music, sound effects and the sound cleanup

    def _add_layer(self, made: tuple[EditPlan, str] | None, what: str, problem: str = "") -> bool:
        if made is None:
            self.said.emit(problem)
            return False
        self.editor.apply(made[0], what)
        self.editor.select([made[1]])
        return True

    def add_zoom(self) -> None:
        """At the playhead, on the face."""
        if self.open("effects") and self.plan.video:
            clip = Arrangement(self.plan).clip_at(at := self._position())
            x, y = focus(self.plan, clip, clip.to_source(at), self._media(), self._all_found(), self.shape) if clip else (0.5, 0.45)
            self._add_layer(effects.zoom_at(self.plan, at, settings={"focus_x": x, "focus_y": y}), "add zoom", "There is a zoom here already. Move the playhead to another moment.")

    def add_sound(self, item: MediaItem, music: bool | None = None, at: float | None = None) -> bool:
        """A sound file as music under the video, or as a sound effect at the playhead. Without `music`, its length decides."""
        music = item.duration >= LONG_SOUND if music is None else music
        if not self.plan.video or not self.open("music" if music else "sounds"):
            return False
        at = self._position() if at is None else at
        if music:
            there = any(l.type == "music" for l in self.plan.layers)
            return self._add_layer(effects.music_at(self.plan, item.id, at if there or at > 1 and at < Arrangement(self.plan).length - 1 else 0.0, item.duration), "add music")
        return self._add_layer(effects.sound_at(self.plan, item.id, at, item.duration), "add sound effect")

    def clean_sound(self) -> None:
        """Less noise, an even voice and a normal loudness. When it is there already, just show it."""
        now = next((l for l in self.plan.layers if l.type == "cleanup"), None)
        if now is not None:
            self.editor.select([now.id])
        elif self.plan.video and self.open("voice"):
            self._add_layer(effects.set_cleanup(self.plan, {}), "clean up the sound")

    def set_layers(self, ids: Iterable[str], changes: dict, kind: str) -> None:
        """Strength, volume and so on. `kind` keeps a slider that is dragged one step."""
        ids = list(ids)
        if ids and self.open_all(ids):
            self.editor.apply(effects.set_layers(self.plan, ids, changes), kind, f"layer {kind} {ids[0]}")

    def place_layer(self, layer_id: str, start: float, end: float) -> None:
        """In seconds of the finished video."""
        layer = next((l for l in self.plan.layers if l.id == layer_id), None)
        if layer and self.open_all([layer_id]):
            item = self._media().get(layer.settings.media_id) if layer.type in ("music", "sound") else None
            name = EFFECT_NAMES[layer.type]
            self.editor.apply(effects.place(self.plan, layer_id, start, end, item.duration if item else None), f"move {name}", f"place {layer_id}")

    def focus_on_face(self, ids: Iterable[str]) -> None:
        """Every zoom on the face that is there then."""
        ids, order, plan, missed = list(ids), Arrangement(self.plan), self.plan, 0
        if not self.open("effects"):
            return
        for zoom in self.edits(ids):
            clip = order.clip(zoom.clip_id)
            known = self.found(clip.edit.media_id) if clip else None
            if not known or not known.faces or not any(known.faces[int(zoom.start / FACE_STEP) : int(zoom.end / FACE_STEP) + 1]):
                missed += 1
                continue
            x, y = focus(plan, clip, (zoom.start + zoom.end) / 2, self._media(), self._all_found(), self.shape)
            plan = effects.set_layers(plan, [zoom.id], {"focus_x": x, "focus_y": y})
        self.editor.apply(plan, "zoom on the face")
        if missed:
            self.said.emit("No face was found there. Drag the point on the preview instead." if self._knows_faces() else NO_FACES)

    def _all_found(self) -> dict[str, Analysis]:
        return {m: found for m in {e.media_id for e in self.plan.video} if (found := self.found(m))}

    def _knows_faces(self) -> bool:
        return all(f.faces is not None for f in self._all_found().values()) and bool(self._all_found())

    # The shape of the video

    def set_reel(self, reel: bool) -> None:
        """9:16, or the shape of the first video."""
        if not self.plan.video or not self.open("effects"):
            return
        plan = shaped(self.plan, reel, self._media(), self._all_found(), fits)
        self.editor.apply(plan, "make it a reel" if reel else "original shape")
        if reel and any(l.type == "reframe" for l in plan.layers) and not self._knows_faces():
            self.said.emit(NO_FACES)

    def follow_face(self, clip_ids: Iterable[str]) -> None:
        if self.open("effects"):
            ids, plan = set(clip_ids), self.plan
            paths = paths_for(plan, self._media(), self._all_found(), self.shape)
            for clip_id in ids & paths.keys():
                plan = effects.set_path(plan, clip_id, paths[clip_id])
            self.editor.apply(plan, "follow the face")
            if not self._knows_faces():
                self.said.emit(NO_FACES)

    def hold_frame(self, clip_id: str, moment: float) -> None:
        """The frame stays where it is at this moment of the source."""
        if self.open("effects"):
            x, y = effects.frame_at(self.plan, clip_id, moment)
            self.editor.apply(effects.set_path(self.plan, clip_id, (FramePoint(time=moment, x=x, y=y),)), "keep the frame still")

    def move_frame(self, base: EditPlan, clip_id: str, moment: float, x: float, y: float) -> None:
        """While the picture is dragged: `base` is the plan from before."""
        if self.open("effects"):
            self.editor.apply(effects.move_frame(base, clip_id, moment, x, y), "move the frame", f"frame {clip_id}")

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

    def set_word(self, ids: Iterable[str], number: int, start: float, end: float) -> None:
        """When one word of a subtitle is spoken."""
        ids = list(ids)
        if self.open("subtitles"):
            self.editor.apply(lines.set_word(self.plan, ids, number, start, end), "word timing", f"word {ids[0]} {number}")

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
