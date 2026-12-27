"""What the user can do to the edit. The menus, the timeline and the subtitle list all use these,
so a locked track is respected everywhere and everything can be undone."""

import math
from collections.abc import Callable, Iterable
from pathlib import Path

from PySide6.QtCore import QObject, QPointF, Qt, Signal
from PySide6.QtGui import QImage, QPolygonF

from ..analysis.result import FACE_STEP, Analysis
from ..auto.effects import focus
from ..auto.graphics import one_more
from ..auto.overlays import drawing_of, one_more as one_overlay, own_of, said_at, same_thing
from ..auto.reframe import BARS, paths_for, shaped
from ..captions import edits as lines
from ..captions.layout import fits
from ..captions.look import look_for, look_of
from ..captions.shown import Shown, shown_captions
from ..fusion import editing as boxes
from ..fx import KINDS as EFFECTS
from ..fx.kinds import DRAWN, LONG
from ..fx.passing import KINDS as PASSINGS
from ..fx.keying import ground_of
from ..fx.shapes import READY as SHAPES, another_color, as_path, called, corners_of, drawn_new, settings_of
from ..media.thumbs import thumb_file
from ..plan import cameras, curves, edits, effects, marks, pieces, stack
from ..plan.describe import ZOOMS, when
from ..plan.marks import Target
from ..plan.schema import TRACK_OF, Comp, Crop, EditPlan, Effect, EffectSettings, Follow, Format, FramePoint, Link, Mark, Moving
from ..graphics.overlays import corners, ratio_of
from ..graphics.paper import pixels
from ..plan.timing import Arrangement, format_of, overlays_of, passage_of, plays, span
from ..project.editor import Editor
from ..project.model import MediaItem
from ..render.colors import LookError, import_cube
from ..render.room import Room, Seen, draws

TRACK_NAMES = {
    "video": "Video", "effects": "Zooms", "fx": "Effects", "transitions": "Transitions", "graphics": "Graphics", "overlays": "Overlays", "look": "Look", "room": "Camera", "subtitles": "Subtitles", "voice": "Voice", "music": "Music", "sounds": "Sounds",
}  # fmt: skip
SHAPE_DONE = {"original": "original shape", "reel": "make it a reel", "cinema": "make it 16:9", "wide": "make it 2.39:1"}
MODEL = "model_3d"  # the effect that shows a 3D file
HEARD = ("voice", "music", "sounds")
LONG_SOUND = 10  # seconds; a longer sound file is music

NO_FACES = "Faces are not known yet, so the middle is used. Select the file and press Analyze (Ctrl+T), then try again."
EFFECT_NAMES = {"zoom": "zoom", "reframe": "framing", "music": "music", "sound": "sound effect", "cleanup": "sound cleanup", "transition": "transition", "effect": "effect", "graphic": "graphic", "overlay": "overlay", "color": "colors", "bars": "letterbox", "null": "null", "camera": "camera"}


def _ground(item: MediaItem) -> str:
    """The color behind everything in this file, from its small picture."""
    picture = QImage(str(thumb_file(item)))
    return "#00B140" if picture.isNull() else ground_of(pixels(picture.convertToFormat(QImage.Format.Format_ARGB32_Premultiplied)))


class Commands(QObject):
    said = Signal(str)  # why something didn't happen
    go_to = Signal(float)  # a moment of the edit to show
    browse = Signal(str, object)  # "effect" or "transition", and the ids of those to change. Without any, for a new one
    keep_wanted = Signal()  # what is selected goes to the resources
    browse_group = Signal(str)  # the effects of this group, to add one
    model_wanted = Signal()  # the user has to choose a 3D model for a new effect
    node_changed = Signal()  # another box of a Fusion effect is selected
    setting_changed = Signal()  # the graph should show another setting
    file_wanted = Signal(object)  # the user has to choose a picture or a clip for these overlays. Without any, for a new one
    box_file_wanted = Signal(bool)  # the user has to choose a file for the selected box of a Fusion effect; True for a sound
    effect_file_wanted = Signal(bool)  # the user has to choose the file of the selected effect; True for a 3D model
    code_wanted = Signal(str, bool)  # the id of a coding edit: open its window, or make another one right away
    open_fusion = Signal()  # show the boxes of the selected Fusion effect
    drawing_changed = Signal()  # a shape is drawn on the preview now, or its points are changed

    def __init__(self, editor: Editor, media: Callable[[], dict[str, MediaItem]], position: Callable[[], float],
                 found: Callable[[str], Analysis | None] = lambda _: None, parent: QObject | None = None):  # fmt: skip
        super().__init__(parent)
        self.editor, self._media, self._position, self.found = editor, media, position, found
        self._clipboard: list[edits.Copied] = []
        self._order: Arrangement | None = None
        self._room: Room | None = None
        self.node = ""  # the box of a Fusion effect that is selected
        self.setting = ""  # the one the graph shows
        self.drawing = ""  # "pen" or "free" for a new shape on the preview, "points" for those of the selected one
        self.fetch: Callable[[Iterable[str]], list] = lambda ids: [media()[i] for i in ids if i in media()]  # files and kept things by their ids. The window knows more of them
        editor.selection_changed.connect(lambda: self.pick_node(""))
        editor.selection_changed.connect(lambda: self.draw("") if self.drawing else None)

    @property
    def order(self) -> Arrangement:
        """Of the plan now. Made once for each plan, because the playhead asks for it with every picture."""
        if self._order is None or self._order.plan is not self.plan:
            self._order = Arrangement(self.plan)
        return self._order

    @property
    def room(self) -> Room:
        """Where the nulls and the camera are, for the plan now."""
        if self._room is None or self._room.order is not self.order or self._room.shape != self.shape:
            self._room = Room(self.order, self.shape)
        return self._room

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
            self.editor.apply(edits.delete(self._without_nulls(ids), ids), what)

    def remove(self, ids: Iterable[str]) -> None:
        """As if these edits were never made. A removed part comes back."""
        ids = list(ids)
        if self.open_all(ids):
            self.editor.apply(edits.take_away(self._without_nulls(ids), ids), "remove edit" if len(ids) == 1 else f"remove {len(ids)} edits")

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
        plan, stays = self.plan, self._source_now()
        for clip in self.edits(ids):  # every clip has its own crop
            mine = self._as_marks(Target(clip.id), changes)
            if sides := {name: value for name, value in changes.items() if name in Crop.model_fields}:
                old = clip.settings.crop if clip.type == "clip" else Crop()
                crop = old.model_dump() | sides
                for name, other in (("left", "right"), ("right", "left"), ("top", "bottom"), ("bottom", "top")):
                    if name in sides:
                        crop[name] = min(crop[name], 0.95 - crop[other])
                mine = {k: v for k, v in mine.items() if k not in sides} | {"crop": crop}
            plan = edits.set_clips(plan, [clip.id], mine)
        self.editor.apply(plan, kind, f"clip {kind} {ids[0]}")
        if "speed" in changes or "curves" in changes:
            self._stay(stays)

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

    def keep(self) -> tuple[pieces.Piece, str] | None:
        """What is selected, as a piece for the resources, and a name for it."""
        ids = self.editor.selected
        piece = pieces.take(self.plan, ids)
        if piece is None:
            self.said.emit("Select a clip on the timeline first, or a title, an effect, a picture, a zoom or a sound.")
            return None
        first = next((e for e in self.plan.video if e.id in ids), None) or next(l for l in self.plan.layers if l.id in ids and l.type in pieces.CAN_STAY)
        return piece, pieces.name_of(self.plan, ids, self._called(first))

    def _called(self, edit) -> str:
        """What the user would call it. This can be the name of a file."""
        s, media = edit.settings, self._media()
        if edit.type in ("clip", "cut"):
            return media[edit.media_id].path.stem if edit.media_id in media else "Clip"
        if edit.type == "effect":
            known, text = EFFECTS.get(s.kind), next((line for line in s.text.split("\n") if line.strip()), "")
            if known is None:
                return text or "Fusion effect"
            if s.code:
                return f"Coding edit: {s.code.title}" if s.code.title else known.name
            if s.kind == "shape":
                return called(s)
            return text if known.group in DRAWN and text and "text" in known.knobs else known.name
        if edit.type == "graphic":
            return s.texts[0].text if s.texts else "Paper"
        if edit.type == "overlay" and s.shows:
            return s.shows
        if edit.type == "zoom":
            return ZOOMS[s.style]
        return media[s.media_id].path.stem if s.media_id in media else EFFECT_NAMES[edit.type].capitalize()

    def put(self, piece: pieces.Piece, at: float | None = None, to: int | None = None) -> bool:
        """A kept piece: its clips before the clip with the number `to`, its layers at the moment `at`. Without them, at the playhead."""
        tracks = {"video"} if piece.clips else {TRACK_OF[one.layer.type] for one in piece.layers}
        if not piece.clips and not self.plan.video:
            self.said.emit("Put a video on the timeline first. This lies over it.")
            return False
        if not all(self.open(track) for track in tracks):
            return False
        at = self._position() if at is None else at
        plan, new = pieces.put(self.plan, piece, at, self.place_at(at) if to is None else to)
        if not new:
            self.said.emit("There is no room for it here. Move the playhead to another moment.")
            return False
        self.editor.apply(plan, "use what you kept")
        if piece.clips:
            self._show_new(new)
        else:
            self.editor.select(new)
            there = next(span(l, self.order) for l in self.plan.layers if l.id == new[0])
            if there and not there[0] <= self._position() < there[1]:
                self.go_to.emit(min((there[0] + there[1]) / 2, there[0] + 0.7))
        return True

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

    # Marks: settings that change over time

    def _as_marks(self, target: Target, changes: dict) -> dict:
        """A setting that has marks gets one at the playhead, instead of the same value everywhere."""
        out = self._position()
        settings = marks.settings_of(self.plan, target)
        if settings is None or not settings.curves:
            return dict(changes)
        at = marks.time_at(self.plan, target, out, self.order)
        return marks.changed(settings, dict(changes), at, marks.near_of(self.plan, target, out, self.shape.fps, self.order))

    def _source_now(self) -> tuple[str, float] | None:
        """What is on the screen: the clip, and the moment of its file."""
        clip = self.order.clip_at(self._position())
        return (clip.id, clip.to_source(self._position())) if clip else None

    def _stay(self, there: tuple[str, float] | None) -> None:
        """The same picture stays on the screen after a change of the speed."""
        clip = self.order.clip(there[0]) if there else None
        if clip:
            at = min(max(clip.to_out(there[1]), clip.at), clip.until - 0.5 / self.shape.fps)
            if abs(at - self._position()) > 1e-4:
                self.go_to.emit(at)

    def pick_node(self, node: str) -> None:
        if node != self.node:
            self.node = node
            self.node_changed.emit()

    def show_setting(self, name: str) -> None:
        """In the graph."""
        self.setting = name
        self.setting_changed.emit()

    @property
    def target(self) -> Target | None:
        """The one thing that is selected and has settings that can move."""
        chosen = self.editor.selected
        if len(chosen) != 1:
            return None
        whole = Target(next(iter(chosen)))
        one = Target(whole.edit, self.node) if self.node else whole
        found = marks.settings_of(self.plan, one)
        if found is None and self.node:
            one, found = whole, marks.settings_of(self.plan, whole)
        return one if found is not None and found.MOVES else None

    def _open_target(self, target: Target) -> bool:
        edit = marks.edit_of(self.plan, target)
        return edit is not None and self.open(TRACK_OF[edit.type])

    def set_marks(self, target: Target, name: str, new: Iterable[Mark], what: str = "move a mark") -> None:
        """All marks of one setting. Without any it stands still."""
        settings = marks.settings_of(self.plan, target)
        if settings is None or not self._open_target(target):
            return
        stays = self._source_now() if name == "speed" else None
        self.editor.apply(marks.with_settings(self.plan, target, curves.with_marks(settings, name, tuple(new))), what, f"marks {target.edit} {target.node} {name} {what}")
        self._stay(stays)

    def _targets(self, ids: Iterable[str], node: str = "") -> list[Target]:
        there = [Target(e.id, node) for e in self.edits(ids)]
        return [t for t in there if marks.settings_of(self.plan, t) is not None]

    def toggle_mark(self, ids: Iterable[str], name: str, node: str = "") -> None:
        """A mark at the playhead with the value of now, or away with the one that is there."""
        targets = self._targets(ids, node)
        if not targets or not self._open_target(targets[0]):
            return
        plan, out, order, stays, what = self.plan, self._position(), self.order, self._source_now(), "put a mark"
        for target in targets:
            settings, at = marks.settings_of(plan, target), marks.time_at(self.plan, target, out, order)
            if at is None:
                continue
            curve = curves.curve_of(settings, name)
            here = curves.near(curve, at, marks.near_of(self.plan, target, out, self.shape.fps, order))
            if here is not None:
                done, what = curves.drop_mark(settings, name, here), "take a mark away"
            else:
                done = curves.put_mark(settings, name, at, curves.value_of(settings, name, at))
            plan = marks.with_settings(plan, target, done)
        self.editor.apply(plan, what)
        self.show_setting(name)
        if name == "speed":
            self._stay(stays)

    def clear_marks(self, ids: Iterable[str], name: str, node: str = "") -> None:
        """The setting stands still again, as it is at the playhead."""
        targets = self._targets(ids, node)
        if targets and self._open_target(targets[0]):
            plan, stays = self.plan, self._source_now()
            for target in targets:
                at = marks.time_at(self.plan, target, self._position(), self.order)
                plan = marks.with_settings(plan, target, curves.stand_still(marks.settings_of(plan, target), name, at or 0.0))
            self.editor.apply(plan, "take all marks away")
            if name == "speed":
                self._stay(stays)

    def step_mark(self, ids: Iterable[str], way: int, name: str = "", node: str = "") -> None:
        """The playhead goes to the mark before or after it. Without a name, of any setting."""
        now, half = self._position(), 0.6 / self.shape.fps
        places = [
            at for target in self._targets(ids, node) for curve in marks.settings_of(self.plan, target).curves if not name or curve.name == name
            for mark in curve.marks if (at := marks.out_at(self.plan, target, mark.at, self.order)) is not None and -1e-6 <= at <= self.order.length + 1e-6
        ]  # fmt: skip
        there = [at for at in places if (at - now) * way > half]
        if there:
            self.go_to.emit(min(there, key=lambda at: abs(at - now)))

    def ramp(self, ids: Iterable[str], kind: str) -> None:
        """A ready-made way for the speed of these clips to change."""
        ids = list(ids)
        if ids and self.open("video"):
            plan, stays = self.plan, self._source_now()
            for clip in self.edits(ids):
                settings = marks.settings_of(plan, Target(clip.id))
                plan = marks.with_settings(plan, Target(clip.id), curves.with_marks(settings, "speed", marks.ramp(clip, kind)))
            self.editor.apply(plan, "speed ramp")
            self.show_setting("speed")
            self._stay(stays)

    # The stack: what lies on what

    def restack(self, layer_id: str, lowest_first: list[str]) -> None:
        """This layer gets the place that it has in the list."""
        if self.open_all([layer_id]):
            self.editor.apply(stack.restack(self.plan, layer_id, lowest_first), "order of the layers")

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
            plan, moving = self.plan, [l for l in self.edits(ids) if isinstance(l.settings, Moving) and l.settings.curves]
            for layer in moving:
                plan = effects.set_layers(plan, [layer.id], self._as_marks(Target(layer.id), changes))
            still = [i for i in ids if all(l.id != i for l in moving)]
            self.editor.apply(effects.set_layers(plan, still, changes) if still else plan, kind, f"layer {kind} {ids[0]}")

    def place_layer(self, layer_id: str, start: float, end: float) -> None:
        """In seconds of the finished video."""
        layer = next((l for l in self.plan.layers if l.id == layer_id), None)
        if layer and self.open_all([layer_id]):
            item = self._media().get(layer.settings.media_id) if layer.type in ("music", "sound") else None  # a clip over the video stays on its last picture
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

    # Effects, transitions, colors and black bars

    def add_effect(self, kind: str, settings: dict | None = None, whole: bool = False, at: float | None = None, seen_after: float | None = None) -> bool:
        """At the playhead or another moment, or over the whole video. When an effect is selected there, the new one lies on it, for the same time.
        `seen_after`: the playhead goes to this moment of it, and not to its middle."""
        length = Arrangement(self.plan).length
        if not length or not self.open("fx"):
            return False
        chosen, now = self.edits(self.editor.selected), self._position()
        under = chosen[0] if len(chosen) == 1 and chosen[0].type == "effect" and chosen[0].clip_id else None
        there = span(under, self.order) if under and not whole else None
        if at is None and there and there[0] <= now < there[1] and (made := effects.effect_at(self.plan, there[0] + 1e-6, kind, there[1] - there[0], settings)):
            plan, new = made
            layers = [(stack.order_of(l, *at), l.id) for l in plan.layers if stack.can_move(l) and l.id != new and (at := span(l, self.order))]
            lowest_first = [i for _, i in sorted(layers, key=lambda one: one[0])]
            lowest_first.insert(lowest_first.index(under.id) + 1, new)
            return self._add_layer((stack.restack(plan, new, lowest_first), new), "add effect")
        at, long = now if at is None else at, EFFECTS[kind].long if kind in EFFECTS else LONG
        at = min(at, max(0.0, length - min(long, length)))
        done = self._add_layer(effects.effect_at(self.plan, at, kind, None, settings, whole), "add effect")
        if done and not whole:
            self.go_to.emit(max(0.0, min(at + (long / 2 if seen_after is None else seen_after), length - 1 / self.shape.fps)))
        return done

    # Shapes

    def add_shape(self, ready_id: str) -> bool:
        """A ready-made one, at the playhead."""
        ready = next(r for r in SHAPES if r.id == ready_id)
        settings = another_color(settings_of(ready), self._many_shapes())
        return self.add_effect("shape", settings, seen_after=None if ready.moves else settings["fade_in"] + 0.1)

    def _many_shapes(self) -> int:
        return sum(l.type == "effect" and l.settings.kind == "shape" for l in self.plan.layers)

    def draw(self, how: str) -> None:
        """Begin to draw on the preview with "pen" or "free", or change the "points" of the selected shape. Empty: stop."""
        if how in ("pen", "free"):
            if not self.plan.video:
                self.said.emit("Put a video on the timeline first. A shape is drawn over it.")
                return
            if not self.open("fx"):
                return
            self.go_to.emit(self._position())  # so the edit is on the screen
        if how != self.drawing:
            self.drawing = how
            self.drawing_changed.emit()

    def add_drawing(self, changes: dict) -> bool:
        """What the user drew, see `with_points`."""
        self.draw("")
        settings = another_color(drawn_new(changes), self._many_shapes())
        return self.add_effect("shape", settings, seen_after=settings["fade_in"] + 0.1)

    def shape_points(self, shape_id: str) -> None:
        """Its points can be dragged on the preview, or not any more. Any shape becomes a drawing first, that looks the same."""
        layer = next(iter(self.edits([shape_id])), None)
        if self.drawing == "points" or layer is None:
            return self.draw("")
        if not self.open("fx"):
            return
        now = marks.edit_now(self.plan, layer, self._position(), self.order).settings
        if layer.settings.shape != "own" or not layer.settings.path:
            self.set_layers([shape_id], as_path(now), "points of the shape")
        self.go_to.emit(self._position())
        self.draw("points")

    def turn_into(self, ids: Iterable[str], shape: str) -> None:
        """These shapes become another one in the middle of their time, between two marks."""
        ids = list(ids)
        if not ids or not self.open_all(ids):
            return
        plan, moves = self.plan, False
        for layer in self.edits(ids):
            s, there = layer.settings, span(layer, self.order)
            if shape and there and not curves.curve_of(s, "morph"):
                long = min(there[1] - there[0], 20.0)
                s, moves = curves.with_marks(s, "morph", (Mark(at=round(0.35 * long, 3), value=0), Mark(at=round(0.35 * long + min(0.8, 0.3 * long), 3), value=1))), True
            elif not shape:
                s = curves.with_marks(s, "morph", ())
            plan = effects.set_layers(plan, [layer.id], s.model_dump() | {"becomes": shape})
        self.editor.apply(plan, "what the shape turns into")
        if moves:
            self.said.emit("It changes between two marks. You can move them in the graph, or play it now.")

    def fill_shape(self, shape_id: str, item: MediaItem) -> None:
        """This picture or clip is seen inside the shape."""
        self.set_layers([shape_id], {"skin": "file", "media_id": item.id}, "picture in the shape")

    # Fusion: effects made of boxes. The boxes that are changed are in `node` and `nodes`

    @property
    def fusion(self) -> Effect | None:
        """The one that is selected."""
        chosen = self.edits(self.editor.selected)
        return chosen[0] if len(chosen) == 1 and chosen[0].type == "effect" and chosen[0].settings.comp else None

    def add_fusion(self, settings: dict | None = None) -> bool:
        """An empty one, or one of `fusion/ready.py`."""
        done = self.add_effect("fusion", settings or EffectSettings(kind="fusion", text="My effect", comp=boxes.empty()).model_dump())
        if done:
            self.open_fusion.emit()
        elif not self.plan.video:
            self.said.emit("Put a video on the timeline first.")
        return done

    def combine(self, ids: Iterable[str]) -> None:
        """These effects as one Fusion effect."""
        ids = [e.id for e in self.edits(ids) if e.type == "effect"]
        if ids and self.open("fx") and self._add_layer(effects.combine(self.plan, ids), "combine into a Fusion effect", "These effects are turned off or can't be seen, so there is nothing to combine."):
            self.open_fusion.emit()

    def set_comp(self, comp: Comp, what: str, kind: str = "") -> None:
        """The boxes and lines of the selected one. `kind` joins changes that follow quickly."""
        now = self.fusion
        if now and self.open("fx"):
            self.editor.apply(marks.with_settings(self.plan, Target(now.id), now.settings.model_copy(update={"comp": comp})), what, f"fusion {now.id} {kind}" if kind else "")

    def set_boxes(self, ids: Iterable[str], changes: dict, what: str) -> None:
        """Settings of these boxes. One that has marks gets another one at the playhead."""
        now = self.fusion
        if not now or not self.open("fx"):
            return
        plan, ids = self.plan, [i for i in ids if now.settings.comp.node(i)]
        for node in ids:
            target = Target(now.id, node)
            settings = marks.settings_of(plan, target)
            new = {k: v for k, v in self._as_marks(target, changes).items() if k in type(settings).model_fields}
            plan = marks.with_settings(plan, target, type(settings).model_validate(settings.model_dump() | curves.replaced(settings, new)))
        if ids:
            self.editor.apply(plan, what, f"box {now.id} {ids[0]} {what}")

    def change_box(self, node_id: str, kind: str) -> None:
        """Another effect in the same box."""
        now = self.fusion
        node = now.settings.comp.node(node_id) if now else None
        if node and node.kind == "effect" and node.settings.kind != kind:
            new = boxes.made(f"effect:{kind}").settings.model_copy(update={"opacity": node.settings.opacity, "blend": node.settings.blend})
            self.set_comp(boxes.changed(now.settings.comp, [node_id], {"settings": new}), "another effect in the box")

    def turn_boxes(self, ids: Iterable[str], on: bool) -> None:
        if now := self.fusion:
            self.set_comp(boxes.changed(now.settings.comp, ids, {"on": on}), "turn on a box" if on else "turn off a box")

    def remove_boxes(self, ids: Iterable[str]) -> None:
        if now := self.fusion:
            comp = boxes.without(now.settings.comp, ids)
            if comp != now.settings.comp:
                self.pick_node("")
                self.set_comp(comp, "delete a box")

    def add_box(self, kind: str, settings: dict | None = None, place: tuple[float, float] | None = None, line: Link | None = None) -> str:
        """Behind the selected box. Its id, or nothing when that is not possible."""
        now = self.fusion
        if not now or not self.open("fx"):
            return ""
        if len(now.settings.comp.nodes) >= 78:  # one can need another one beside it
            self.said.emit("This effect has as many boxes as it can have.")
            return ""
        inner = EffectSettings.model_validate(settings).comp if kind == "effect:fusion" and settings else None
        if inner and len(now.settings.comp.nodes) + len(inner.nodes) > 78:
            self.said.emit("Together these two effects have more boxes than one can have.")
            return ""
        if kind == "effect:fusion":  # its boxes come into this one
            comp, new = boxes.woven(now.settings.comp, inner, self.node, place, line) if inner else (now.settings.comp, "")
            if not new:
                self.said.emit("There is nothing in this effect.")
                return ""
        else:
            comp, new = boxes.added(now.settings.comp, boxes.made(kind, settings), self.node, place, line)
        self.set_comp(comp, "add a box")
        self.pick_node(new)
        return new

    def set_box_file(self, item: MediaItem) -> None:
        """For the selected box."""
        now, sound = self.fusion, not item.flat
        node = now.settings.comp.node(self.node) if now and self.node else None
        if node is None or node.kind not in ("media", "sound"):
            return
        if (node.kind == "sound") != sound and not (node.kind == "sound" and item.has_audio):
            self.said.emit("Choose a sound file for this box." if node.kind == "sound" else "Choose a picture or a video clip for this box.")
            return
        self.set_boxes([node.id], {"media_id": item.id, "source_start": 0}, "file of the box")

    def set_effect_file(self, item: MediaItem) -> bool:
        """For the selected effects, or the effect in the selected box, that show a file of the user."""
        chosen = [e for e in self.edits(self.editor.selected) if e.type == "effect"]
        node = chosen[0].settings.comp.node(self.node) if self.node and chosen and chosen[0].settings.comp else None
        kind = node.settings.kind if node and node.kind == "effect" else chosen[0].settings.kind if chosen else ""
        if kind not in EFFECTS or "media_id" not in EFFECTS[kind].knobs:
            return False
        if (kind == MODEL) != (item.kind == "model") or not item.flat and item.kind != "model":
            self.said.emit("Choose a 3D model for this: GLB, OBJ, STL or PLY." if kind == MODEL else "Choose a picture or a video clip for this.")
            return False
        if node:
            self.set_boxes([node.id], {"media_id": item.id}, "file of the effect")
        else:
            self.set_layers([e.id for e in chosen if e.settings.kind == kind], {"media_id": item.id}, "file of the effect")
        return True

    def add_model(self, item: MediaItem, at: float | None = None, spot: tuple[float, float] | None = None) -> bool:
        """A 3D model in the video. It takes the place of the example when that is selected."""
        chosen = self.edits(self.editor.selected)
        if at is None and spot is None and len(chosen) == 1 and chosen[0].type == "effect" and chosen[0].settings.kind == MODEL and not chosen[0].settings.media_id:
            return self.set_effect_file(item)
        return self.add_effect(MODEL, {"media_id": item.id} | (dict(zip("xy", spot)) if spot else {}), at=at)

    def effect_on_clip(self, clip_id: str, kind: str) -> None:
        """As long as this clip."""
        clip = self.order.clip(clip_id)
        if clip and self.open("fx"):
            self._add_layer(effects.effect_at(self.plan, clip.at + 1e-4, kind, clip.length), f"add {EFFECTS[kind].name.lower()}")

    def change_effect(self, ids: Iterable[str], kind: str, settings: dict | None = None) -> None:
        """Another effect in the same place."""
        if self.open("fx"):
            self.editor.apply(effects.as_kind(self.plan, ids, kind, settings), "change effect")

    def spread_effect(self, ids: Iterable[str], whole: bool) -> None:
        """Over the whole video, or only at the playhead."""
        ids = list(ids)
        if ids and self.open_all(ids):
            name = EFFECT_NAMES[self.edits(ids)[0].type]
            self.editor.apply(effects.spread(self.plan, ids, whole, self._position()), f"{name} over the whole video" if whole else f"{name} for a moment")

    def change_transition(self, ids: Iterable[str], kind: str, settings: dict | None = None, long: float | None = None) -> None:
        if self.open("transitions"):
            plan = effects.as_passing(self.plan, ids := list(ids), kind, settings)
            self.editor.apply(effects.with_length(plan, ids, long) if long else plan, "kind of transition")

    def with_transition(self, kind: str = "crossfade", settings: dict | None = None, long: float | None = None) -> tuple[EditPlan, str, float] | None:
        """The plan with a new one, its id, and the moment of its cut: the one that is closest to the playhead, or that
        before the selected clip. The start and the end of the video count too."""
        order = Arrangement(self.plan)
        if not order.clips:
            return None
        chosen, place = self.selected_clips(), self.place_at(self._position())
        if len(chosen) == 1:  # into the clip that is selected
            place = next(n for n, clip in enumerate(order.clips) if clip.id == chosen[0])
        clip, at = (order.clips[place], "start") if place < len(order.clips) else (order.clips[-1], "end")
        plan, new = effects.transition_at(self.plan, clip.id, kind, at, settings=settings)
        return effects.with_length(plan, [new], long or PASSINGS[kind].long), new, clip.at if at == "start" else order.length

    def add_transition(self, kind: str = "crossfade", settings: dict | None = None, long: float | None = None) -> None:
        if not self.plan.video or not self.open("transitions") or not (made := self.with_transition(kind, settings, long)):
            return
        plan, new, there = made
        order = Arrangement(self.plan)
        self._add_layer((plan, new), "add transition")
        self.go_to.emit(max(0.0, min(there, order.length - 1 / self.shape.fps)))

    def add_graphic(self, kind: str = "behind") -> None:
        """Paper with a title or a list, at the playhead."""
        length = Arrangement(self.plan).length
        if not length or not self.open("graphics"):
            return
        at = min(self._position(), max(0.0, length - effects.PAGE))
        if self._add_layer(one_more(self.plan, self._media(), self._all_found(), self.shape, at, effects.PAGE, kind), "add graphic"):
            self.go_to.emit(max(0.0, min(at + effects.PAGE * 0.7, length - 1 / self.shape.fps)))  # where all of it is there

    # Nulls and the camera

    def can_follow(self, ids: Iterable[str]) -> list[str]:
        return [l.id for l in self.edits(ids) if l.type not in ("clip", "cut") and effects.can_follow(l)]

    def nulls(self, but: Iterable[str] = ()) -> list[tuple[str, str]]:
        """The ids and names of all nulls that these layers can follow."""
        but = list(but)
        return [(l.id, l.settings.name.strip() or "Null") for l in self.plan.layers if l.type == "null" and l.id not in but and not any(effects.would_circle(self.plan, i, l.id) for i in but)]

    def _new_name(self, name: str) -> str:
        there = {l.settings.name for l in self.plan.layers if l.type == "null"}
        return next(text for n in range(1, len(there) + 2) if (text := name if n == 1 else f"{name} {n}") not in there)

    def add_null(self, kind: str = "still") -> bool:
        """At the playhead. When layers are selected it stands in their middle, lasts as long as they do, and they follow it."""
        length = self.order.length
        if not length or not self.open("room"):
            return False
        ids, now = self.can_follow(self.editor.selected), self._position()
        if ids and not self.open_all(ids):
            return False
        times = [there for l in self.edits(ids) if (there := span(l, self.order))]
        ready, at, x, y = cameras.NULLS[kind], min(now, max(0.0, length - 0.5)), 0.5, 0.5
        long = min(ready.long, length - at)
        if times:
            at = max(0.0, min(a for a, _ in times))
            long = min(length, max(b for _, b in times)) - at
            x, y = self._middle_of(ids, now)
        settings = cameras.null(kind, long, name=self._new_name(ready.name)).model_dump()
        if kind != "swings":  # that one hangs from above the picture
            settings |= {"y": y}
        settings |= {"x": x}
        made = effects.null_at(self.plan, at, max(0.3, long), settings)
        if made and ids:
            tie = Follow(id=made[1], x=settings["x"], y=settings["y"])
            made = effects.follow(made[0], ids, tie), made[1]
        return self._add_layer(made, "add null")

    def _middle_of(self, ids: list[str], now: float) -> tuple[float, float]:
        """Of these layers, as shares of the video."""
        spots = []
        for layer in self.edits(ids):
            s = marks.edit_now(self.plan, layer, now, self.order).settings
            knobs = EFFECTS[s.kind].knobs if layer.type == "effect" and s.kind in EFFECTS else None
            if s.__class__ is EffectSettings and s.kind == "shape":
                spots.append((min(2.0, max(-1.0, 0.5 + s.move_x)), min(2.0, max(-1.0, 0.5 + s.move_y))))
            elif layer.type != "camera" and (knobs is None or "x" in knobs and "y" in knobs) and getattr(s, "look", "") != "full":
                spots.append((s.x, s.y))
        return tuple(round(sum(v) / len(v), 4) for v in zip(*spots)) if spots else (0.5, 0.5)

    def add_camera(self, move: str = "free", whole: bool = False) -> bool:
        """A ready-made move at the playhead, or over the whole video."""
        length = self.order.length
        if not length or not self.open("room"):
            return False
        ready = cameras.MOVES[move]
        at = 0.0 if whole else min(self._position(), max(0.0, length - min(ready.long, length)))
        long = length if whole else min(ready.long, length - at)
        return self._add_layer(effects.camera_at(self.plan, at, long, cameras.camera(move, long).model_dump(), whole), "add camera")

    def change_move(self, ids: Iterable[str], move: str) -> None:
        """Another ready-made move, or another way for a null to move, for the same time. The lens, the names and who follows stay."""
        if not self.open("room"):
            return
        plan = self.plan
        for layer in self.edits(ids):
            there = span(layer, self.order)
            long = there[1] - there[0] if there else 5.0
            if layer.type == "camera" and move in cameras.MOVES:
                plan = effects.set_layers(plan, [layer.id], cameras.camera(move, long).model_dump() | layer.settings.model_dump(include={"way", "lens", "edge", "seed"}))
            elif layer.type == "null" and move in cameras.NULLS:
                keep = layer.settings.model_dump(include={"name", "x", "y", "depth", "seed"})
                plan = effects.set_layers(plan, [layer.id], cameras.null(move, long).model_dump() | keep)
        self.editor.apply(plan, "move of the camera" if any(l.type == "camera" for l in self.edits(ids)) else "move of the null")

    def stronger(self, ids: Iterable[str], much: float) -> None:
        """The whole move of the camera or the null, softer below 1."""
        if self.open("room"):
            plan = self.plan
            for layer in self.edits(ids):
                plan = effects.set_layers(plan, [layer.id], cameras.times(layer.settings, much).model_dump())
            self.editor.apply(plan, "stronger move" if much > 1 else "softer move")

    def follow(self, ids: Iterable[str], null_id: str | None) -> None:
        """These layers follow this null from now on. None: nobody, and they stay where they are now."""
        ids = self.can_follow(ids)
        if not ids or not self.open_all(ids):
            return
        if null_id is None:
            self.editor.apply(effects.follow(self._let_go(self.plan, ids), ids, None), "follow nobody")
            return
        there = self.room.nulls.get(null_id)
        if there is None:
            self.said.emit("This null is turned off. Turn it on first.")
            return
        now = min(max(self._position(), there.start), there.end)
        tie = self.room.tie(null_id, now)
        if tie and tie.size < 0.25:  # it only just comes: what follows it would be huge later
            tie = self.room.tie(null_id, there.end)
        plan = self._let_go(self.plan, ids)
        self.editor.apply(effects.follow(plan, ids, tie), "follow a null")

    def _let_go(self, plan: EditPlan, ids: Iterable[str]) -> EditPlan:
        """What follows a null gets the place where it is seen now, so nothing jumps when they are parted."""
        for layer in self.edits(ids):
            if layer.follows and (new := self.room.let_go(layer, self._position())):
                plan = effects.set_layers(plan, [layer.id], new)
        return plan

    def _without_nulls(self, ids: Iterable[str]) -> EditPlan:
        """What followed these nulls, and is not one of them, stays where it is."""
        gone, plan = {e.id for e in self.edits(ids) if e.type == "null"}, self.plan
        alone = [l.id for l in plan.layers if l.follows and l.follows.id in gone and l.id not in set(ids)]
        return effects.follow(self._let_go(plan, alone), alone, None) if alone else plan

    def set_flat(self, ids: Iterable[str], flat: bool) -> None:
        ids = list(ids)
        if ids and self.open_all(ids):
            self.editor.apply(effects.set_flat(self.plan, ids, flat), "keep it on the screen" if flat else "let the camera move it")

    def seen(self, layer) -> Seen | None:
        """How this layer is seen at the playhead, through its null and the camera. `layer` has the settings of that moment."""
        at, room = self._position(), self.room
        if layer.type == "null":
            return room.null_plane(layer, at, layer.settings.depth)
        if layer.type == "overlay" or layer.type == "effect" and draws(layer.settings):
            return room.layer(layer, at, layer.settings)
        return room.place(layer, at, stack.level_of(layer) <= stack.GRAPHIC) if layer.type == "effect" else None

    # Overlays: the user's own pictures and clips, and stand-ins for them

    def add_overlay(self, item: MediaItem | None = None, at: float | None = None, spot: tuple[float, float] | None = None) -> bool:
        """A picture or a clip over the video, at the playhead. Without one it is a stand-in for what is said there."""
        length = Arrangement(self.plan).length
        if not length or not self.open("overlays") or item and not item.flat:
            return False
        at = min(self._position() if at is None else at, max(0.0, length - effects.SHORTEST))
        long = min(effects.SEEN, item.duration) if item and item.kind == "video" else effects.SEEN
        if item:  # never the name of the file: an AI can see this
            shows, icon = next(((name.capitalize(), icon) for name, icon in own_of([item])[0].things), ("", ""))
        else:
            shows, icon = said_at(self.plan, self._all_found(), at) or ("My picture", "")
        made = one_overlay(self.plan, self._media(), self._all_found(), self.shape, at, long, shows, icon, item)
        if made and spot:
            made = effects.set_layers(made[0], [made[1]], {"x": spot[0], "y": spot[1]}), made[1]
        if done := self._add_layer(made, "add overlay"):
            self.go_to.emit(max(0.0, min(at + min(0.5, long / 2), length - 1 / self.shape.fps)))
        return done

    def replace_overlays(self, ids: Iterable[str], item: MediaItem) -> bool:
        """This file in the place of these overlays, and of the other stand-ins for the same things."""
        ids = [e.id for e in self.edits(ids) if e.type == "overlay"]
        if not ids or not self.open("overlays"):
            return False
        if not item.flat:
            self.said.emit("Choose a picture or a video clip for this.")
            return False
        more = [i for i in dict.fromkeys(i for this in ids for i in same_thing(self.plan, this)) if i not in ids]
        self.editor.apply(effects.replace_overlays(self.plan, [*ids, *more], item.id), "replace overlay")
        self.editor.select(ids)
        if more:
            self.said.emit(f"Also in the place of {'another stand-in' if len(more) == 1 else f'{len(more)} other stand-ins'} for the same thing.")
        return True

    def take_out_ground(self, ids: Iterable[str], on: bool) -> None:
        """The green screen of an overlay. Its color is found at the edges of the file."""
        ids = [e.id for e in self.edits(ids) if e.type == "overlay" and e.settings.media_id]
        if not ids or not self.open_all(ids):
            return
        plan = self.plan
        for layer in self.edits(ids):
            changes = {"key": on}
            if on:
                item = self._media().get(layer.settings.media_id)
                changes |= {"key_color": _ground(item) if item else "#00B140"}
                if item and item.kind == "video" and layer.settings.look not in ("plain", "full"):
                    changes["look"] = "plain"  # a frame around it would be all that is left of the wall
            plan = effects.set_layers(plan, [layer.id], changes)
        self.editor.apply(plan, "take out the background" if on else "keep the background")

    def stand_in(self, ids: Iterable[str]) -> None:
        """Back to the drawing."""
        self.set_layers(ids, {"media_id": ""}, "stand-in")

    def name_overlay(self, ids: Iterable[str], text: str) -> None:
        """What it shows. A stand-in gets the drawing of that thing."""
        ids = list(ids)
        if text := " ".join(text.split())[:60]:
            self.set_layers(ids, {"shows": text, "icon": drawing_of(text)}, "word of the overlay")

    def under(self, x: float, y: float) -> str | None:
        """The overlay or the shape that is seen at this place of the picture now, as shares of the video. The one in front."""
        at, shape, found = self._position(), self.shape, []
        if over := self.overlay_under(x, y):
            layer = next(l for l in self.plan.layers if l.id == over)
            found.append((stack.order_of(layer, *span(layer, self.order)), over))
        if not self.plan.tracks.fx.hidden:
            for layer in self.plan.layers:
                there = span(layer, self.order) if layer.type == "effect" and layer.enabled and layer.settings.kind == "shape" else None
                if there and there[0] <= at < there[1]:
                    s = marks.edit_now(self.plan, layer, at, self.order).settings
                    s = s.model_copy(update={"high": max(s.high, 0.05 / s.zoom), "wide": max(s.wide, 0.05 / s.zoom)})  # a thin line can be hit too
                    if self._holds(layer, s, corners_of(s, shape), x, y):
                        found.append((stack.order_of(layer, *there), layer.id))
        return max(found)[1] if found else None

    def _holds(self, layer, settings, edges: list[tuple[float, float]], x: float, y: float) -> bool:
        """Whether this place is inside these corners, as the camera sees them."""
        at, shape = self._position(), self.shape
        if seen := self.room.layer(layer, at, settings):
            edges = [p for a, b in edges if (p := seen.spot(a, b, shape))]
        return QPolygonF([QPointF(a * shape.width, b * shape.height) for a, b in edges]).containsPoint(QPointF(x * shape.width, y * shape.height), Qt.FillRule.WindingFill)

    def overlay_under(self, x: float, y: float) -> str | None:
        """The one that is seen at this place of the picture now, as shares of the video."""
        at, shape, media = self._position(), self.shape, self._media()
        for over in sorted(overlays_of(self.order), key=lambda o: stack.order_of(o.layer, o.start, o.end), reverse=True):  # the one in front first
            if over.start <= at < over.end:
                s = marks.edit_now(self.plan, over.layer, at, self.order).settings
                if self._holds(over.layer, s, corners(s, ratio_of(s, media.get(s.media_id)), shape), x, y):
                    return over.layer.id
        return None

    def set_length(self, ids: Iterable[str], seconds: float) -> None:
        ids = list(ids)
        if ids and self.open("transitions"):
            self.editor.apply(effects.with_length(self.plan, ids, seconds), "transition length", f"length {ids[0]}")

    def same_transitions(self, layer_id: str) -> None:
        """All transitions between clips get the kind, the settings and the length of this one."""
        if self.open("transitions"):
            this = next(l for l in self.plan.layers if l.id == layer_id)
            order = Arrangement(self.plan)
            ids = [l.id for l in self.plan.layers if l.type == "transition" and (p := passage_of(l, order)) and p.before and p.after]
            plan = effects.set_layers(self.plan, ids, this.settings.model_dump(exclude={"at"}))
            self.editor.apply(effects.with_length(plan, ids, this.end - this.start), "same transitions")

    def color(self, changes: dict | None = None, clip_ids: Iterable[str] = ()) -> None:
        """The colors of these clips, or of the whole video. They are made when there are none, and then selected."""
        if not self.plan.video or not self.open("look"):
            return
        plan, ids = self.plan, []
        for clip_id in list(clip_ids) or [None]:
            if changes is None and (now := effects.color_of(plan, clip_id)):
                ids.append(now.id)
                continue
            plan, new = effects.set_color(plan, changes or {}, clip_id)
            ids.append(new)
        self.editor.apply(plan, "change the colors")
        self.editor.select(ids)

    def import_look(self, file: str) -> str:
        """A .cube file. It is copied, so the project doesn't need the original. Returns its name."""
        try:
            return import_cube(Path(file))
        except LookError as e:
            self.said.emit(str(e))
            return ""

    def bars(self, ratio: float | None = BARS) -> None:
        if self.plan.video and self.open("look"):
            plan, new = effects.set_bars(self.plan, ratio)
            self.editor.apply(plan, "black bars" if ratio else "no black bars")
            self.editor.select([new] if new else [])

    # The shape of the video

    def set_shape(self, to: str) -> None:
        """9:16, 16:9, 16:9 with black bars, or the shape of the first video. See `auto/reframe.py`."""
        if not self.plan.video or not self.open("effects") or not self.open("look"):
            return
        plan = shaped(self.plan, to, self._media(), self._all_found(), fits)
        self.editor.apply(plan, SHAPE_DONE[to])
        if to != "original" and any(l.type == "reframe" for l in plan.layers) and not self._knows_faces():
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

    def set_strong(self, ids: Iterable[str], number: int, strong: bool) -> None:
        """Whether a word is an important one, for the styles that color those."""
        if self.open("subtitles"):
            self.editor.apply(lines.set_strong(self.plan, list(ids), number, strong), "important word")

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
            plan = lines.restyle(self.plan, changes, self.shape, fits, None if ids is None else set(ids))
            self.editor.apply(plan if ids is None else lines.by_hand(plan, self.plan), "subtitle look", kind)
