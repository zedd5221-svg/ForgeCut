"""The timeline: the clips, what was removed between them, the effects, the subtitles, and every sound.

`Canvas` paints everything itself, only the part that is on screen, so an edit with
thousands of cuts stays quick. It never changes the plan; it asks `Commands` for that.
"""

from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from itertools import islice, takewhile

import numpy as np
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QAction, QBrush, QColor, QKeyEvent, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QAbstractScrollArea, QHBoxLayout, QMenu, QSlider, QStackedWidget, QToolTip, QVBoxLayout, QWidget

from ..captions.edits import SHORTEST_LINE
from ..captions.shown import Shown, shown_captions
from ..plan.edits import SHORTEST, Gap, gaps, limits
from ..fx import GROUPS, KINDS as EFFECTS
from ..fx.kinds import DRAWN
from ..fx.passing import GROUPS as PASSING_GROUPS, KINDS as PASSINGS
from ..plan.describe import GRAPHICS, KINDS_ONE, LOOKS, layer_text
from ..plan.cameras import MOVES as CAMERA_MOVES, NULLS
from ..plan.effects import place
from ..plan.schema import TRACK_OF, WITH_FILE, EditPlan, LayerEdit
from ..plan.timing import Arrangement, Placed, span
from ..project.model import MediaItem
from ..render.sound import PEAKS
from . import theme
from .commands import HEARD, LONG_SOUND, TRACK_NAMES, Commands
from .fields import diamond
from .fusion import fill_ready
from .icons import icon
from .shapes import fill_shapes
from .widgets import MEDIA_TYPE, Button, Empty, OneLine, Panel, clock, dragged, dragged_kinds

LEFT = 14  # pixels before the first clip
RULER = 24
SPACE = 5
EDGE = 7  # pixels where an edge can be held
NEAR = 8  # pixels where something snaps
MARK = 9  # width of a removed part
MOST_ZOOM = 600.0  # pixels for a second
BAND = 6  # height of the framing under the zooms, and of the black bars under the colors
BANDS = ("reframe", "bars")
LANED = ("fx", "overlays", "room")  # what plays at the same time is put under each other
LANES = 4
HELD = ("zoom", "transition", "effect", "graphic", "overlay", "color", "bars", "null", "camera", "music", "sound")  # these have edges to drag
ALWAYS = ("video", "subtitles", "voice")  # the other rows are only there when something is on them


@dataclass(frozen=True)
class Bar:
    """An effect or a sound, with its place in the finished video."""

    layer: LayerEdit
    start: float
    end: float

    @property
    def row(self) -> str:
        return TRACK_OF[self.layer.type]


def lanes_for(bars: list[Bar]) -> tuple[dict[str, int], dict[str, int]]:
    """The lane of every bar in a row where they can lie over each other, and how many lanes each of these rows has."""
    lane: dict[str, int] = {}
    free: dict[str, list[float]] = {}  # for each lane, when it is free again
    for bar in bars:
        if bar.row in LANED:
            ends = free.setdefault(bar.row, [])
            place = next((n for n, end in enumerate(ends) if end <= bar.start + 0.01), len(ends))
            if place == LANES:
                place = min(range(LANES), key=lambda n: ends[n])
            ends[place : place + 1] = [max(bar.end, ends[place]) if place < len(ends) else bar.end]
            lane[bar.layer.id] = place
    return lane, {row: len(ends) for row, ends in free.items()}


def rows_for(plan: EditPlan) -> set[str]:
    return {*ALWAYS, *(TRACK_OF[l.type] for l in plan.layers if l.type != "caption" and l.enabled)}


@dataclass
class Hit:
    """What is under the mouse."""

    kind: str  # "clip", "gap", "line", "layer", "ruler" or "empty"
    ids: tuple[str, ...] = ()
    side: str = ""  # "start" or "end" when it is an edge
    row: str = ""


@dataclass
class Drag:
    hit: Hit
    x: float  # where it began, in pixels of the whole timeline
    kind: str = ""  # empty until the mouse really moved
    start: float = 0.0  # the new edges, for a clip in the source and for a line in the finished video
    end: float = 0.0
    to: int = 0
    amount: float = 0.0
    text: str = ""
    was: frozenset = field(default_factory=frozenset)


class Canvas(QAbstractScrollArea):
    seek = Signal(float)
    gap_clicked = Signal(object)  # Gap
    edge_moved = Signal(str, float)  # media id, moment of the source at the edge that is dragged
    drag_ended = Signal()
    line_opened = Signal(object)  # ids, to fix its text
    opened = Signal()  # show what is selected in the Inspector
    dropped = Signal(object, int, float)  # media ids, before the clip with this number, and the moment under the mouse
    dropped_over = Signal(object, float, str)  # media ids to show over the video, the moment, and the overlay under the mouse or ""
    placed = Signal()  # the rows are somewhere else

    def __init__(self, commands: Commands, media: Callable[[], dict[str, MediaItem]], points: Callable[[str], list[float]], beats: Callable[[str], Sequence[float]] = lambda _: ()):
        """`points` gives the moments of a file that edges snap to: words and scene changes. `beats` are of the music."""
        super().__init__()
        self._do, self._media, self._points, self._beats_of = commands, media, points, beats
        self.bars: list[Bar] = []
        self._lane: dict[str, int] = {}
        self._lanes: dict[str, int] = {}
        self.beats: list[float] = []  # of the music, in seconds of the finished video
        self.expected: set[str] = set()  # rows that are there before anything is on them
        self.plan = EditPlan()
        self.order = Arrangement(self.plan)
        self.gaps: list[Gap] = []
        self._gap_before: dict[int, Gap] = {}  # by the number of the clip after it
        self.lines: list[Shown] = []
        self.waves: dict[str, np.ndarray] = {}
        self.playhead = 0.0
        self.zoom = 50.0  # pixels for a second
        self.snapping = True
        self._fitted = True
        self._drag: Drag | None = None
        self._snapped: float | None = None  # where the snap line is, in seconds of the finished video
        self._hover = Hit("empty")
        self._drop: int | None = None
        self._drop_over: tuple[float, str] | None = None  # a picture that is dragged here: the moment, and the overlay it would replace
        self.glow: dict[str, str] = {}  # ids of edits, with a color
        self.rows: dict[str, QRectF] = {}
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOn)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Timeline")
        self.setFrameShape(QAbstractScrollArea.Shape.NoFrame)
        self.viewport().setMouseTracking(True)
        self.setAcceptDrops(True)
        self._roll = QTimer(self, interval=30)  # scrolls while something is dragged past the edge
        self._roll.timeout.connect(self._roll_on)

    # What is shown

    def set_plan(self, plan: EditPlan) -> None:
        self.plan, self.order = plan, Arrangement(plan)
        self.gaps = gaps(plan)
        self._gap_before = {gap.index: gap for gap in self.gaps}
        self.lines = shown_captions(self.order, all_tracks=True)
        self.bars = sorted((Bar(l, *there) for l in plan.layers if l.type != "caption" and l.enabled and (there := span(l, self.order))), key=lambda b: b.start)
        self._banded = {b.row for b in self.bars if b.layer.type in BANDS}
        before = self._lanes
        self._lane, self._lanes = lanes_for(self.bars)
        self.show_beats()
        self._drag = self._snapped = None
        if self._names() != list(self.rows) or self._lanes != before:
            self._place_rows()
        if self._fitted:
            self.fit()
        self._set_range()
        self.viewport().update()

    def show_beats(self) -> None:
        """Again when the analysis of the music is ready."""
        self.beats = []
        for bar in self.bars:
            if bar.layer.type == "music":
                shift = bar.start - bar.layer.settings.source_start
                self.beats += [b + shift for b in self._beats_of(bar.layer.settings.media_id) if bar.start <= b + shift <= bar.end]
        self.viewport().update()

    @property
    def more_lanes(self) -> int:
        return sum(self._lanes.values()) - len(self._lanes)

    def _names(self) -> list[str]:
        shown = rows_for(self.plan) | self.expected
        return [name for name in TRACK_NAMES if name in shown]

    def expect(self, plan: EditPlan) -> None:
        """This is what the edit will be, so its rows can be there already."""
        self.expected = rows_for(plan)
        if self._names() != list(self.rows):
            self._place_rows()

    def set_playhead(self, seconds: float, follow: bool) -> None:
        old, self.playhead = self.playhead, seconds
        x = self._x(seconds)
        if follow and not self._drag and not 0 <= x <= self.viewport().width() - 10:
            self.horizontalScrollBar().setValue(round(x + self._scrolled - self.viewport().width() * 0.1))
        for at in (old, seconds):
            self.viewport().update(round(self._x(at)) - 8, 0, 17, self.viewport().height())

    def show_moment(self, seconds: float) -> None:
        x = self._x(seconds)
        if not 20 <= x <= self.viewport().width() - 20:
            self.horizontalScrollBar().setValue(round(x + self._scrolled - self.viewport().width() * 0.3))

    def mark(self, ids: Iterable[str], color: str = theme.AI) -> None:
        """These edits glow until something else changes."""
        self.glow = dict.fromkeys(ids, color)
        self.viewport().update()

    def light(self, glow: dict[str, str]) -> None:
        """What the agents changed a moment ago, each with the color of its agent."""
        self.glow = glow
        self.viewport().update()

    def place(self, track: str, start: float, end: float) -> QRectF:
        """Where this is on the canvas. What is out of view is put at the edge."""
        row, width = self.rows.get(track) or self.rows["video"], self.viewport().width()
        a, b = (min(max(4.0, self._x(at)), width - 4.0) for at in (start, end))
        if b - a < 8:
            a, b = (a + b) / 2 - 4, (a + b) / 2 + 4
        return QRectF(a, row.top() + 1, b - a, row.height() - 2)

    def _glow_of(self, ids: Iterable[str]) -> str | None:
        return next((self.glow[i] for i in ids if i in self.glow), None) if self.glow else None

    def _paint_glow(self, painter: QPainter, box: QRectF, color: str) -> None:
        soft = QColor(color)
        soft.setAlpha(46)
        painter.setBrush(soft)
        painter.setPen(QPen(QColor(color), 2))
        painter.drawRoundedRect(box.adjusted(1, 1, -1, -1), 4, 4)

    @property
    def _scrolled(self) -> int:
        return self.horizontalScrollBar().value()

    def _x(self, seconds: float) -> float:
        return LEFT + seconds * self.zoom - self._scrolled

    def _time(self, x: float) -> float:
        return min(max(0.0, (x + self._scrolled - LEFT) / self.zoom), self.order.length)

    def _set_range(self) -> None:
        width = self.viewport().width()
        bar = self.horizontalScrollBar()
        bar.setPageStep(width)
        bar.setSingleStep(40)
        bar.setRange(0, max(0, round(LEFT * 2 + self.order.length * self.zoom - width)))

    # Zoom

    def _smallest(self) -> float:
        return max(0.01, (self.viewport().width() - 2 * LEFT) / max(0.5, self.order.length))

    def fit(self) -> None:
        self.zoom = min(MOST_ZOOM, self._smallest())
        self._fitted = True
        self._set_range()
        self.viewport().update()
        self.placed.emit()

    def set_zoom(self, zoom: float, x: float | None = None) -> None:
        """The moment at `x` stays where it is: the mouse, or else the playhead."""
        if x is None:
            x = self._x(self.playhead)
            x = x if 0 <= x <= self.viewport().width() else self.viewport().width() / 2
        at = (x + self._scrolled - LEFT) / self.zoom
        smallest = min(MOST_ZOOM, self._smallest())
        self.zoom = min(max(zoom, smallest), MOST_ZOOM)
        self._fitted = self.zoom <= smallest * 1.0001
        self._set_range()
        self.horizontalScrollBar().setValue(round(LEFT + at * self.zoom - x))
        self.viewport().update()
        self.placed.emit()

    def zoom_by(self, factor: float, x: float | None = None) -> None:
        self.set_zoom(self.zoom * factor, x)

    @property
    def zoom_share(self) -> float:
        """0 when everything fits, 1 at the closest."""
        low = min(MOST_ZOOM, self._smallest())
        return 0.0 if low >= MOST_ZOOM else float(np.log(self.zoom / low) / np.log(MOST_ZOOM / low))

    def set_zoom_share(self, share: float) -> None:
        low = min(MOST_ZOOM, self._smallest())
        self.set_zoom(low * (MOST_ZOOM / low) ** share)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._place_rows()

    def _place_rows(self) -> None:
        """The picture and the voice get the most room, and the other rows share the rest."""
        width, height, names = self.viewport().width(), self.viewport().height(), self._names()
        room = height - RULER - (len(names) + 1) * SPACE
        share = {name: 1.8 if name in ("video", "voice") else 1.3 if name == "music" else 1 + 0.55 * (self._lanes.get(name, 1) - 1) for name in names}
        small = min(34.0, max(15.0, room / sum(share.values())))
        rest = room - small * sum(s for name, s in share.items() if name not in ("video", "voice"))
        self.rows, top = {}, RULER + SPACE
        for name in names:
            tall = max(24.0, rest / 2) if name in ("video", "voice") else small * share[name]
            self.rows[name] = QRectF(0, top, width, tall)
            top += tall + SPACE
        if self._fitted:
            self.fit()
        self._set_range()
        self.placed.emit()

    def scrollContentsBy(self, _dx, _dy):
        self.viewport().update()

    # Painting

    def paintEvent(self, event):
        """While it plays, only a narrow part around the playhead is painted."""
        painter = QPainter(self.viewport())
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        width = self.viewport().width()
        area = event.rect()
        low, high = area.left() - MARK, area.right() + MARK
        self._paint_ruler(painter, width)
        for row in self.rows.values():
            painter.fillRect(row, QColor(theme.STAGE))
        first = max(0, self.order.index_at(self._time(low)))
        shown = list(takewhile(lambda clip: self._x(clip.at) < high, islice(self.order.clips, first, None)))
        chosen = self._do.editor.selected
        for clip in shown:
            self._paint_clip(painter, clip, clip.id in chosen, low, high)
            if color := self._glow_of((clip.id,)):
                self._paint_glow(painter, self._clip_box(clip, "video"), color)
        for line in takewhile(lambda line: self._x(line.start) < high, self.lines):
            if self._x(line.end) > low:
                self._paint_line(painter, line, bool(chosen & set(line.ids)))
                if color := self._glow_of(line.ids):
                    self._paint_glow(painter, self._line_box(line.start, line.end), color)
        for gap in self._gaps_near(first, first + len(shown)):
            self._paint_gap(painter, gap, bool(chosen & set(gap.ids)))
            if color := self._glow_of(gap.ids):
                self._paint_glow(painter, self._gap_box(gap, "video"), color)
        for bar in self.bars:
            if self._x(bar.start) < high and self._x(bar.end) > low:
                self._paint_bar(painter, bar, bar.layer.id in chosen, low, high)
                if color := self._glow_of((bar.layer.id,)):
                    self._paint_glow(painter, self._bar_box(bar), color)
        for name, row in self.rows.items():
            if getattr(self.plan.tracks, name).hidden:
                painter.fillRect(row, QColor(11, 11, 11, 165))
        if self._drag and self._drag.kind:
            self._paint_drag(painter)
        if self._drop is not None:
            self._paint_place(painter, self._drop)
        if self._drop_over:
            at, onto = self._drop_over
            box = self._bar_box(self._bar(onto)) if onto else QRectF(self._x(at) - 1.5, RULER, 3, self.viewport().height() - RULER)
            painter.setPen(QPen(QColor(theme.ACCENT), 2) if onto else Qt.PenStyle.NoPen)
            painter.setBrush(Qt.BrushStyle.NoBrush if onto else QColor(theme.ACCENT))
            painter.drawRoundedRect(box, 4 if onto else 0, 4 if onto else 0)
        if self._snapped is not None:
            painter.setPen(QPen(QColor(theme.TEXT), 1, Qt.PenStyle.DashLine))
            x = round(self._x(self._snapped)) + 0.5
            painter.drawLine(QPointF(x, RULER), QPointF(x, self.viewport().height()))
        self._paint_playhead(painter)

    def _paint_ruler(self, painter: QPainter, width: int) -> None:
        steps = (0.1, 0.2, 0.5, 1, 2, 5, 10, 15, 30, 60, 120, 300, 600, 1800, 3600)
        step = next((s for s in steps if s * self.zoom >= 74), 3600)
        font = painter.font()
        font.setPixelSize(theme.SMALL - 1)
        painter.setFont(font)
        number = int(max(0, -self._x(0) / self.zoom) / step)
        while (x := self._x(number * step)) < width:
            painter.setPen(QColor(theme.BORDER_STRONG))
            painter.drawLine(QPointF(x, RULER - 7), QPointF(x, RULER - 1))
            for part in range(1, 5):
                small = x + part * step * self.zoom / 5
                painter.drawLine(QPointF(small, RULER - 4), QPointF(small, RULER - 1))
            painter.setPen(QColor(theme.MUTED))
            at = number * step
            painter.drawText(QPointF(x + 4, RULER - 9), clock(at)[:-3] if step >= 1 else clock(at)[:-1])
            number += 1

    def _paint_box(self, painter: QPainter, box: QRectF, track: str, chosen: bool, hovered: bool, text: str, pad: float | None = None) -> None:
        bright, dark = (QColor(c) for c in theme.TRACKS[track])
        painter.setPen(QPen(QColor(theme.ACCENT), 2) if chosen else QPen(bright, 1) if hovered else QPen(bright.darker(170), 1))
        painter.setBrush(dark.lighter(135) if chosen else dark.lighter(118) if hovered else dark)
        inside = box.adjusted(1, 1, -1, -1) if chosen else box.adjusted(0.5, 0.5, -0.5, -0.5)
        painter.drawRoundedRect(inside, 4, 4)
        self._paint_name(painter, inside, text, pad or (MARK if track == "video" else 6))

    def _paint_name(self, painter: QPainter, inside: QRectF, text: str, pad: float, over: bool = False) -> None:
        """`over` a waveform it needs something dark behind it."""
        room = inside.adjusted(pad, 0, -6, 0)
        room.setLeft(max(room.left(), 6))  # the name stays in view when the start is not
        if text and room.width() > 18:
            font = painter.font()
            font.setPixelSize(min(theme.SMALL, max(9, int(inside.height()) - 3)))
            painter.setFont(font)
            text = painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, int(room.width()))
            if over:
                wide = painter.fontMetrics().horizontalAdvance(text)
                painter.fillRect(QRectF(room.left() - 3, room.center().y() - 8, wide + 6, 16).intersected(inside), QColor(11, 11, 11, 150))
            painter.setPen(QColor(theme.TEXT))
            painter.drawText(room, Qt.AlignmentFlag.AlignVCenter, text)

    def _clip_box(self, clip: Placed, row: str) -> QRectF:
        a, b, place = self._x(clip.at), self._x(clip.until), self.rows[row]
        return QRectF(a + 0.5, place.top(), max(1.5, b - a - 1), place.height())

    def _paint_clip(self, painter: QPainter, clip: Placed, chosen: bool, low: int, high: int) -> None:
        item = self._media().get(clip.edit.media_id)
        hovered = self._hover.kind == "clip" and clip.id in self._hover.ids
        name = item.path.stem if item else "Missing file"
        speed = "  speed changes" if any(c.name == "speed" for c in clip.settings.curves) else ""
        self._paint_box(painter, self._clip_box(clip, "video"), "video", chosen, hovered, f"{name}  {clip.length:.1f} s{speed}")
        if clip.edit.type == "clip" and clip.settings.curves:
            self._paint_marks(painter, self._clip_box(clip, "video"), clip.edit, clip.to_out, low, high)
        box = self._clip_box(clip, "voice")
        self._paint_box(painter, box, "voice", chosen, hovered, "" if item and item.has_audio else "No sound")
        if item and item.id in self.waves:
            self._paint_wave(painter, box, self.waves[item.id], lambda passed: clip.to_source(clip.at + passed), "voice", low, high)

    def _bar_box(self, bar: Bar) -> QRectF:
        row = self.rows[bar.row]
        if bar.layer.type == "cleanup":  # a mark that stays in view
            left = max(4.0, self._x(0) + 4)
            return QRectF(left, row.bottom() - 18, min(104.0, max(20.0, self._x(self.order.length) - left - 4)), 15)
        a, b = self._x(bar.start), self._x(bar.end)
        if bar.layer.type in BANDS:
            return QRectF(a + 0.5, row.bottom() - BAND, max(2.0, b - a - 1), BAND)
        if (lanes := self._lanes.get(bar.row, 1)) > 1:
            tall = row.height() / lanes
            return QRectF(a + 0.5, row.top() + self._lane.get(bar.layer.id, 0) * tall, max(3.0, b - a - 1), tall - 1)
        under = BAND + 1 if bar.row in self._banded else 0
        return QRectF(a + 0.5, row.top(), max(3.0, b - a - 1), row.height() - under)

    def _paint_bar(self, painter: QPainter, bar: Bar, chosen: bool, low: int, high: int) -> None:
        layer, box = bar.layer, self._bar_box(bar)
        hovered = self._hover.kind == "layer" and layer.id in self._hover.ids
        if layer.type in BANDS:
            color = QColor(theme.ACCENT if chosen else theme.TRACKS[bar.row][0])
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color if chosen or hovered else color.darker(160))
            painter.drawRoundedRect(box, 2.5, 2.5)
            return
        if layer.type == "cleanup":
            self._paint_box(painter, box, "voice", chosen, hovered, "Cleaned up", MARK)
            return
        heard = layer.type in ("music", "sound")
        item = self._media().get(layer.settings.media_id) if layer.type in WITH_FILE else None
        self._paint_box(painter, box, bar.row, chosen, hovered, "")
        if layer.type == "overlay" and item is None and not chosen:  # a stand-in, or its file is gone
            painter.setPen(QPen(QColor(theme.TRACKS[bar.row][0]), 1, Qt.PenStyle.DashLine))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(box.adjusted(0.5, 0.5, -0.5, -0.5), 4, 4)
        if heard and item and item.id in self.waves:
            self._paint_wave(painter, box, self.waves[item.id], lambda passed: layer.settings.source_start + passed, bar.row, low, high)
        if layer.type == "music":
            painter.setPen(QPen(QColor(theme.TEXT), 1))
            step = max(1, round(5 * len(self.beats) / max(1.0, self.order.length * self.zoom)))  # not closer than this many pixels
            for beat in self.beats[::step]:
                if bar.start <= beat < bar.end and low <= (x := self._x(beat)) <= high:
                    painter.drawLine(QPointF(x, box.bottom() - 5), QPointF(x, box.bottom() - 1))
        text = self.text_of(layer, {item.id: item.path.stem} if item else {})
        self._paint_name(painter, box.adjusted(1, 0, -1, 0), text, 6, over=heard and item is not None)
        self._paint_marks(painter, box, layer, lambda at: bar.start + at, low, high)

    def _paint_marks(self, painter: QPainter, box: QRectF, edit, out: Callable[[float], float], low: int, high: int) -> None:
        """The marks of all its settings, at the lower edge."""
        settings = (edit.settings, *(n.settings for n in edit.settings.comp.nodes)) if getattr(edit.settings, "comp", None) else (edit.settings,)
        times = sorted({m.at for s in settings for c in getattr(s, "curves", ()) for m in c.marks if len(c.marks) > 1 or c.name == self._do.setting})
        last = -100.0
        for at in times:
            if low <= (x := self._x(out(at))) <= high and x - last >= 5 and box.left() - 1 <= x <= box.right() + 1:
                last = x
                diamond(painter, min(max(x, box.left() + 4), box.right() - 4), box.bottom() - 5, 3.4, QColor(theme.STAGE), QColor(theme.TEXT))

    def text_of(self, layer: LayerEdit, names: dict[str, str]) -> str:
        return layer_text(layer, names, bool(self.order.clips) and layer.clip_id == self.order.clips[0].id)

    def _paint_wave(self, painter: QPainter, box: QRectF, wave: np.ndarray, moments: Callable[[np.ndarray], np.ndarray], track: str, low: int, high: int) -> None:
        """`moments` turns seconds after the left of the box into those of the file."""
        left, right = box.left(), min(box.right(), high)
        left += max(0, int((low - left) / 2)) * 2  # the lines are always in the same places
        count = int((right - left) / 2)
        if count < 1 or not len(wave):
            return
        places = (moments((left - box.left() + np.arange(count + 1) * 2) / self.zoom) * PEAKS).astype(int).clip(0, len(wave) - 1)
        if places[-1] - places[0] > count:  # more than one value for each line: show the loudest
            loud = np.maximum.reduceat(wave[: places[-1] + 1], places[:-1])
        else:
            loud = wave[places[:-1]]
        high = (loud / 255.0) ** 0.6 * max(3.0, box.height() / 2 - 4)
        middle, shape = box.center().y(), QPainterPath()
        for number in range(count):
            shape.addRect(left + number * 2 + 0.5, middle - high[number], 1.2, max(1.0, 2 * high[number]))
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.fillPath(shape, QColor(theme.TRACKS[track][0]).darker(100 if track == "voice" else 135))
        painter.restore()

    def _line_box(self, start: float, end: float) -> QRectF:
        a, b, row = self._x(start), self._x(end), self.rows["subtitles"]
        return QRectF(a + 0.5, row.top(), max(2, b - a - 1), row.height())

    def _paint_line(self, painter: QPainter, line: Shown, chosen: bool) -> None:
        hovered = self._hover.kind == "line" and self._hover.ids == line.ids
        self._paint_box(painter, self._line_box(line.start, line.end), "subtitles", chosen, hovered, line.text)

    def _gap_x(self, gap: Gap) -> float:
        clips = self.order.clips
        return self._x(clips[gap.index].at if gap.index < len(clips) else self.order.length)

    def _gap_box(self, gap: Gap, row: str) -> QRectF:
        """Thin, because a removed part takes no time. Thinner when the clips beside it are small."""
        clips = self.order.clips
        beside = [clips[n].length * self.zoom for n in (gap.index - 1, gap.index) if 0 <= n < len(clips)]
        wide = min(MARK, max(3.0, min(beside, default=MARK) * 0.5))
        x, place = self._gap_x(gap), self.rows[row]
        return QRectF(x - wide / 2, place.top(), wide, place.height())

    def _gaps_near(self, first: int, last: int) -> list[Gap]:
        return [self._gap_before[n] for n in range(first, last + 2) if n in self._gap_before]

    def _paint_gap(self, painter: QPainter, gap: Gap, chosen: bool) -> None:
        hovered = self._hover.kind == "gap" and self._hover.ids == gap.ids
        color = QColor(theme.ACCENT if chosen else theme.TEXT if hovered else theme.MUTED)
        for row in ("video", "voice"):
            box = self._gap_box(gap, row)
            painter.fillRect(box, QColor(theme.WINDOW))
            painter.fillRect(box, QBrush(color, Qt.BrushStyle.BDiagPattern))
            painter.setPen(QPen(color, 1.5 if chosen else 1))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRoundedRect(box.adjusted(0.5, 0.5, -0.5, -0.5), 2, 2)

    def _paint_playhead(self, painter: QPainter) -> None:
        if not self.order.clips:
            return
        x = round(self._x(self.playhead)) + 0.5
        painter.setPen(QPen(QColor(theme.ACCENT), 1.6))
        painter.drawLine(QPointF(x, RULER - 6), QPointF(x, self.viewport().height()))
        painter.setBrush(QColor(theme.ACCENT))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawPolygon(QPolygonF([QPointF(x - 6, RULER - 15), QPointF(x + 6, RULER - 15), QPointF(x + 6, RULER - 8), QPointF(x, RULER - 2), QPointF(x - 6, RULER - 8)]))

    def _paint_place(self, painter: QPainter, number: int) -> None:
        clips = self.order.clips
        x = self._x(clips[number].at if number < len(clips) else self.order.length)
        painter.fillRect(QRectF(x - 1.5, RULER, 3, self.viewport().height() - RULER), QColor(theme.ACCENT))

    def _paint_drag(self, painter: QPainter) -> None:
        drag = self._drag
        accent = QColor(theme.ACCENT)
        soft = QColor(theme.ACCENT)
        soft.setAlpha(70)
        where: QRectF | None = None
        if drag.kind == "trim":
            clip = self.order.clip(drag.hit.ids[0])
            where = self._clip_box(clip, "video")
            where.setLeft(self._x(clip.to_out(drag.start)))
            where.setRight(self._x(clip.to_out(drag.end)))
        elif drag.kind == "line":
            where = self._line_box(drag.start, drag.end)
        elif drag.kind == "layer":
            where = self._bar_box(Bar(self._bar(drag.hit.ids[0]).layer, drag.start, drag.end))
        elif drag.kind == "move":
            self._paint_place(painter, drag.to)
            where = QRectF(self._mouse.x() - 40, self.rows["video"].top(), 80, self.rows["video"].height())
        elif drag.kind == "gap":
            box, x = self.rows["video"], self._gap_x(next(g for g in self.gaps if g.ids == drag.hit.ids))
            where = QRectF(min(x, x + drag.amount * self.zoom), box.top(), max(2, abs(drag.amount) * self.zoom), box.height())
        if where is None:
            return
        painter.setPen(QPen(accent, 2))
        painter.setBrush(soft)
        painter.drawRoundedRect(where, 4, 4)
        if drag.text:
            font = painter.font()
            font.setPixelSize(theme.SMALL)
            painter.setFont(font)
            wide = painter.fontMetrics().horizontalAdvance(drag.text) + 16
            x = min(max(4.0, where.center().x() - wide / 2), self.viewport().width() - wide - 4.0)
            bubble = QRectF(x, where.bottom() + 3 if where.top() < 40 else where.top() - 25, wide, 22)
            painter.setPen(QPen(accent, 1))
            painter.setBrush(QColor(theme.RAISED))
            painter.drawRoundedRect(bubble, 4, 4)
            painter.setPen(QColor(theme.TEXT))
            painter.drawText(bubble, Qt.AlignmentFlag.AlignCenter, drag.text)

    # Under the mouse

    def hit(self, spot: QPointF) -> Hit:
        if spot.y() < RULER:
            return Hit("ruler")
        row = next((name for name, box in self.rows.items() if box.top() <= spot.y() <= box.bottom()), "")
        for bar in reversed(self.bars):
            box = self._bar_box(bar) if bar.row == row else QRectF()
            if box.left() - 1 <= spot.x() <= box.right() + 1 and box.top() - 1 <= spot.y() <= box.bottom() + 1:
                return Hit("layer", (bar.layer.id,), self._side(box, spot.x()) if bar.layer.type in HELD else "", row)
        if row in ("video", "voice"):
            number = max(0, self.order.index_at(self._time(spot.x())))
            for gap in self._gaps_near(max(0, number - 1), number + 1):
                box = self._gap_box(gap, row)
                if box.left() - 1 <= spot.x() <= box.right() + 1:
                    return Hit("gap", gap.ids, row=row)
            for place in range(number, min(number + 2, len(self.order.clips))):
                clip = self.order.clips[place]
                box = self._clip_box(clip, row)
                if box.left() <= spot.x() <= box.right():
                    beside = [self._gap_box(gap, row).width() / 2 for gap in self._gaps_near(place, place - 1)]
                    return Hit("clip", (clip.id,), self._side(box, spot.x(), max(beside, default=0)), row)
        if row == "subtitles":
            for line in reversed(self.lines):
                box = self._line_box(line.start, line.end)
                if box.left() <= spot.x() <= box.right():
                    return Hit("line", line.ids, self._side(box, spot.x()), row)
        return Hit("empty", row=row)

    def _bar(self, layer_id: str) -> Bar:
        return next(b for b in self.bars if b.layer.id == layer_id)

    def _side(self, box: QRectF, x: float, extra: float = 0) -> str:
        edge = min(EDGE + extra, box.width() / 4)
        return "start" if x - box.left() < edge else "end" if box.right() - x < edge else ""

    def _locked(self, hit: Hit) -> bool:
        track = {"clip": "video", "gap": "video", "line": "subtitles", "layer": hit.row}.get(hit.kind)
        return bool(track) and getattr(self.plan.tracks, track).locked

    def _show_hover(self, spot: QPointF) -> None:
        hit = self.hit(spot)
        if hit != self._hover:
            self._hover = hit
            shape = Qt.CursorShape.ArrowCursor
            if not self._locked(hit):
                if hit.side:
                    shape = Qt.CursorShape.SizeHorCursor
                elif hit.kind == "gap":
                    shape = Qt.CursorShape.PointingHandCursor
            self.viewport().setCursor(shape)
            QToolTip.hideText()
            self.viewport().update()

    def gap_with(self, ids: tuple[str, ...]) -> Gap | None:
        return next((g for g in self.gaps if g.ids == ids), None)

    def _tip(self, hit: Hit) -> str:
        if hit.kind == "gap" and (gap := self.gap_with(hit.ids)):
            why = list(dict.fromkeys(cut.reason or "Removed" for cut in gap.cuts))
            more = f"\n…and {len(why) - 4} more" if len(why) > 4 else ""
            return "\n".join(why[:4]) + more + f"\n{gap.length:.1f} s. Click to preview, double-click to restore."
        if hit.kind == "line" and (line := next((l for l in self.lines if l.ids == hit.ids), None)):
            return line.text
        if hit.kind == "layer":
            layer = self._bar(hit.ids[0]).layer
            names = {m: item.path.name for m, item in self._media().items()}
            more = "\nDouble-click to put your own picture or clip here." if layer.type == "overlay" and layer.settings.stand_in else ""
            return KINDS_ONE[layer.type] + ": " + self.text_of(layer, names) + (f"\n{layer.reason}" if layer.reason else "") + more
        return ""

    # The mouse

    def viewportEvent(self, event):
        if event.type() == event.Type.ToolTip:
            text = self._tip(self.hit(QPointF(event.pos())))
            QToolTip.showText(event.globalPos(), text, self.viewport()) if text else QToolTip.hideText()
            return True
        if event.type() == event.Type.Leave and not self._drag:
            self._hover = Hit("empty")
            self.viewport().update()
        return super().viewportEvent(event)

    def mousePressEvent(self, event):
        if event.button() != Qt.MouseButton.LeftButton or not self.plan.video:
            return
        hit, chosen = self.hit(event.position()), self._do.editor.selected
        self._mouse = event.position()
        more = bool(event.modifiers() & Qt.KeyboardModifier.ControlModifier)
        self._drag = Drag(hit, event.position().x() + self._scrolled, was=chosen)
        if hit.kind in ("ruler", "empty"):
            if hit.kind == "empty" and not more:
                self._do.editor.select(())
            self._drag.kind = "seek"
            self._seek_to(event)
        elif more:
            self._do.editor.select(chosen - set(hit.ids) if set(hit.ids) <= chosen else chosen | set(hit.ids))
        elif event.modifiers() & Qt.KeyboardModifier.ShiftModifier and hit.kind == "clip":
            self._do.editor.select(chosen | self._between(hit.ids[0]))
        elif not set(hit.ids) <= chosen or hit.side:
            self._do.editor.select(hit.ids)

    def _between(self, clip_id: str) -> set[str]:
        """From the selected clips up to this one."""
        ids = [clip.id for clip in self.order.clips]
        near = [ids.index(i) for i in self._do.selected_clips()]
        last = ids.index(clip_id)
        low, high = min([last, *near]), max([last, *near])
        return set(ids[low : high + 1])

    def mouseMoveEvent(self, event):
        self._mouse = event.position()
        if not self._drag:
            self._show_hover(event.position())
            return
        if not self._drag.kind:
            if abs(event.position().x() + self._scrolled - self._drag.x) < 5:
                return
            self._begin_drag()
        self._alt = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
        self._follow_drag()
        outside = not 24 <= event.position().x() <= self.viewport().width() - 24
        self._roll.start() if outside and self._drag and self._drag.kind != "off" else self._roll.stop()

    _mouse = QPointF()
    _alt = False

    def _begin_drag(self) -> None:
        drag, hit = self._drag, self._drag.hit
        track = {"line": "subtitles", "layer": hit.row}.get(hit.kind, "video")
        if not self._do.open(track):
            drag.kind = "off"
            return
        if hit.kind == "clip":
            clip = self.order.clip(hit.ids[0]).edit
            drag.start, drag.end = clip.start, clip.end
            drag.kind = "trim" if hit.side else "move"
        elif hit.kind == "line":
            line = next(l for l in self.lines if l.ids == hit.ids)
            drag.start, drag.end = line.start, line.end
            drag.kind = "line"
        elif hit.kind == "layer":
            bar = self._bar(hit.ids[0])
            drag.start, drag.end = bar.start, bar.end
            drag.kind = "layer" if bar.layer.type in HELD else "off"
        else:
            drag.kind = "gap"

    def _follow_drag(self) -> None:
        drag = self._drag
        moved = (self._mouse.x() + self._scrolled - drag.x) / self.zoom
        self._snapped = None
        if drag.kind == "seek":
            at = self._time(self._mouse.x())
            self.seek.emit(self._snap(at, self._junctions()))
        elif drag.kind == "move":
            moving = set(self._do.selected_clips())
            drag.to = self._do.place_at(self._time(self._mouse.x()))
            drag.text = f"{len(moving)} clips" if len(moving) > 1 else ""
        elif drag.kind == "trim":
            self._follow_trim(moved)
        elif drag.kind == "line":
            self._follow_line(moved)
        elif drag.kind == "layer":
            self._follow_bar(moved)
        elif drag.kind == "gap":
            gap = self.gap_with(drag.hit.ids)
            drag.amount = min(max(moved, -gap.length), gap.length)
            drag.text = f"Bring back {abs(drag.amount):.1f} of {gap.length:.1f} s"
            cut = gap.cuts[0] if drag.amount > 0 else gap.cuts[-1]
            self.edge_moved.emit(cut.media_id, _inside_cuts(gap, drag.amount))
        self.viewport().update()

    def _follow_trim(self, moved: float) -> None:
        drag, clip = self._drag, self.order.clip(self._drag.hit.ids[0])
        edit, speed = clip.edit, clip.settings.speed
        low, high = limits(self.plan, clip.id, self._media()[edit.media_id].duration)
        at = (edit.start if drag.hit.side == "start" else edit.end) + moved * speed
        points = self._points(edit.media_id) + [cut.start for g in self.gaps for cut in g.cuts] + [cut.end for g in self.gaps for cut in g.cuts]
        if clip.at < self.playhead < clip.until:
            points.append(clip.to_source(self.playhead))
        if self.beats:  # the end of a clip on the beat, as it will be after the drag
            sign = -1 if drag.hit.side == "start" else 1
            fixed = edit.end if sign < 0 else edit.start
            points += [fixed + sign * (b - clip.at) * speed for b in self.beats if b > clip.at]
        near = min(points, key=lambda p: abs(p - at), default=None)
        if near is not None and self.snapping and not self._alt and abs(near - at) / speed * self.zoom < NEAR:
            at = near
            self._snapped = clip.to_out(at)
        if drag.hit.side == "start":
            drag.start = min(max(at, low), edit.end - SHORTEST)
        else:
            drag.end = max(min(at, high), edit.start + SHORTEST)
        length = (drag.end - drag.start) / speed
        drag.text = f"{length:.2f} s ({length - clip.length:+.2f})"
        frame = 1 / (self._media()[edit.media_id].fps or 30)
        self.edge_moved.emit(edit.media_id, drag.start if drag.hit.side == "start" else max(drag.start, drag.end - frame))

    def _follow_line(self, moved: float) -> None:
        drag = self._drag
        line = next(l for l in self.lines if l.ids == drag.hit.ids)
        others = [t for l in self.lines if l.ids != line.ids for t in (l.start, l.end)]
        clip = self.order.clip_at(line.start)
        words = [t for t in map(clip.to_out, self._points(clip.edit.media_id)) if clip.at <= t <= clip.until]
        points = [*self._junctions(), *others, *words, self.playhead]
        if drag.hit.side == "start":
            drag.start = min(self._snap(line.start + moved, points), line.end - SHORTEST_LINE)
        elif drag.hit.side == "end":
            drag.end = max(self._snap(line.end + moved, points), line.start + SHORTEST_LINE)
        else:
            shift = self._snap(line.start + moved, points) - line.start
            if self._snapped is None:
                shift = self._snap(line.end + moved, points) - line.end
            drag.start, drag.end = line.start + shift, line.end + shift
        drag.text = f"{clock(max(0, drag.start))} to {clock(max(0, drag.end))}"

    def _follow_bar(self, moved: float) -> None:
        drag, bar = self._drag, self._bar(self._drag.hit.ids[0])
        others = [t for b in self.bars if b is not bar and b.row == bar.row for t in (b.start, b.end)]
        clip = self.order.clip_at(bar.start)
        words = [t for t in map(clip.to_out, self._points(clip.edit.media_id)) if clip.at <= t <= clip.until] if clip else []
        beats = self.beats
        if bar.layer.type == "music":  # its own beats move with it
            beats = [] if not drag.hit.side else beats
        points = [0.0, *self._junctions(), *others, *words, *beats, self.playhead]
        least = 0.2
        if drag.hit.side == "start":
            drag.start = min(max(0.0, self._snap(bar.start + moved, points)), bar.end - least)
        elif drag.hit.side == "end":
            drag.end = max(self._snap(bar.end + moved, points), bar.start + least)
        else:
            shift = self._snap(bar.start + moved, points) - bar.start
            if self._snapped is None:
                shift = self._snap(bar.end + moved, points) - bar.end
            shift = max(shift, -bar.start)
            drag.start, drag.end = bar.start + shift, bar.end + shift
        if bar.layer.type not in ("music", "sound"):  # it stays inside one clip or at a cut, so show where it will really be
            moved_plan = place(self.plan, bar.layer.id, drag.start, drag.end)
            drag.start, drag.end = span(next(l for l in moved_plan.layers if l.id == bar.layer.id), self.order)
        drag.text = f"{clock(max(0, drag.start))}, {drag.end - drag.start:.1f} s"

    def _junctions(self) -> list[float]:
        return [clip.at for clip in self.order.clips] + [self.order.length]

    def _snap(self, at: float, points: list[float]) -> float:
        near = min(points, key=lambda p: abs(p - at), default=None)
        if near is None or not self.snapping or self._alt or abs(near - at) * self.zoom >= NEAR:
            return at
        self._snapped = near
        return near

    def _seek_to(self, event) -> None:
        self._alt = bool(event.modifiers() & Qt.KeyboardModifier.AltModifier)
        self._snapped = None
        self.seek.emit(self._snap(self._time(event.position().x()), self._junctions()))
        self._snapped = None

    def _roll_on(self) -> None:
        if not self._drag or self._drag.kind in ("", "off"):
            self._roll.stop()
            return
        bar = self.horizontalScrollBar()
        bar.setValue(bar.value() + (-18 if self._mouse.x() < 24 else 18))
        self._follow_drag()

    def mouseReleaseEvent(self, event):
        drag, self._drag, self._snapped = self._drag, None, None
        self._roll.stop()
        if drag is None or event.button() != Qt.MouseButton.LeftButton:
            return
        hit = drag.hit
        if not drag.kind:
            self._clicked(event, hit)
        elif drag.kind != "seek":
            self.drag_ended.emit()
            if drag.kind == "trim":
                self._do.trim(hit.ids[0], drag.start, drag.end)
            elif drag.kind == "line":
                self._do.set_times(hit.ids, drag.start, drag.end)
            elif drag.kind == "layer":
                self._do.place_layer(hit.ids[0], drag.start, drag.end)
            elif drag.kind == "gap":
                self._do.give_back(hit.ids, abs(drag.amount), drag.amount > 0)
            elif drag.kind == "move":
                moving = set(self._do.selected_clips())
                self._do.move(moving, sum(clip.id not in moving for clip in self.order.clips[: drag.to]))
        self.viewport().update()

    def _clicked(self, event, hit: Hit) -> None:
        if event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier):
            return
        self._do.editor.select(hit.ids)
        if hit.kind == "gap":
            self.gap_clicked.emit(self.gap_with(hit.ids))
        elif hit.kind == "line":
            self._do.show_line(next(l for l in self.lines if l.ids == hit.ids))
        elif hit.kind == "clip":
            self._seek_to(event)
        elif hit.kind == "layer":
            bar = self._bar(hit.ids[0])
            if bar.layer.type in ("zoom", "transition", "effect", "graphic", "overlay") and not bar.start <= self.playhead < bar.end:  # show what it does
                self.seek.emit(bar.start + (bar.end - bar.start) * (0.75 if bar.layer.type == "graphic" else 0.5))

    def mouseDoubleClickEvent(self, event):
        hit = self.hit(event.position())
        if hit.kind == "gap":
            self._do.restore(hit.ids)
        elif hit.kind == "line":
            self._do.editor.select(hit.ids)
            self.line_opened.emit(hit.ids)
        elif hit.kind in ("clip", "layer"):
            self._do.editor.select(hit.ids)
            self.opened.emit()
            if hit.kind == "layer" and (layer := self._bar(hit.ids[0]).layer).type == "overlay" and layer.settings.stand_in:
                self._do.file_wanted.emit(hit.ids)

    def cancel_drag(self) -> bool:
        if not self._drag or self._drag.kind in ("", "seek"):
            return False
        self._drag = self._snapped = None
        self._roll.stop()
        self.drag_ended.emit()
        self.viewport().update()
        return True

    def keyPressEvent(self, event: QKeyEvent):
        if event.key() == Qt.Key.Key_Escape:
            if not self.cancel_drag():
                self._do.editor.select(())
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self._do.selected_cuts():
            self._do.restore()
        else:
            event.ignore()  # the window has the shortcuts

    def wheelEvent(self, event):
        turned = event.angleDelta().y() or event.angleDelta().x()
        if event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self.zoom_by(1.0015**turned, event.position().x())
        else:
            bar = self.horizontalScrollBar()
            bar.setValue(bar.value() - turned)
        event.accept()

    def contextMenuEvent(self, event):
        hit = self.hit(QPointF(event.pos()))
        if hit.ids and not set(hit.ids) <= self._do.editor.selected:
            self._do.editor.select(hit.ids)
        self.menu_for(hit).exec(event.globalPos())

    def menu_for(self, hit: Hit) -> QMenu:
        menu, do = QMenu(self), self._do
        if hit.kind == "gap":
            menu.addAction("Preview this part", lambda: self.gap_clicked.emit(self.gap_with(hit.ids)))
            menu.addAction("Restore", lambda: do.restore(hit.ids))
        elif hit.kind == "line":
            menu.addAction("Fix the text", lambda: self.line_opened.emit(hit.ids))
            menu.addAction("Split", lambda: do.split_line(hit.ids, self.playhead))
            menu.addAction("Merge with the next one", lambda: do.merge_line(hit.ids))
            menu.addAction("Delete", do.delete)
            self._common_actions(menu, hit)
        elif hit.kind == "layer":
            layer = self._bar(hit.ids[0]).layer
            if layer.type == "zoom":
                menu.addAction("Zoom on the face", lambda: do.focus_on_face(hit.ids))
            elif layer.type == "reframe":
                menu.addAction("Follow the face", lambda: do.follow_face([layer.clip_id]))
                menu.addAction("Keep still", lambda: do.hold_frame(layer.clip_id, self._moment_of(layer)))
            elif layer.type in ("effect", "transition"):
                menu.addAction(f"Change the {layer.type}…", lambda: do.browse.emit(layer.type, hit.ids))
                if layer.type == "effect":
                    whole, all_ids = layer.clip_id is None, [i for i in do.selected_layers()] or list(hit.ids)
                    if layer.settings.comp:
                        menu.addAction("Open its boxes in Fusion", lambda: (do.editor.select(hit.ids), do.open_fusion.emit()))
                    else:
                        menu.addAction("Combine in Fusion", lambda: do.combine(all_ids))
                    menu.addAction("Only for a moment" if whole else "Over the whole video", lambda: do.spread_effect(hit.ids, not whole))
            elif layer.type in ("null", "camera"):
                whole = layer.clip_id is None
                menu.addAction("Only for a moment" if whole else "Over the whole video", lambda: do.spread_effect(hit.ids, not whole))
            elif layer.type == "overlay":
                menu.addAction("Choose a picture or clip…" if layer.settings.stand_in else "Choose another file…", lambda: do.file_wanted.emit(hit.ids))
                if not layer.settings.stand_in:
                    menu.addAction("Use the stand-in again", lambda: do.stand_in(hit.ids))
            if followers := do.can_follow(do.editor.selected or hit.ids):
                fill_follow(menu.addMenu(icon("link", theme.MUTED), "Follow"), do, followers)
            menu.addAction("Delete\tDel", do.delete)
            self._common_actions(menu, hit)
        else:
            menu.addAction("Split at the playhead\tS", do.split)
            if hit.kind == "clip":
                for name, what in (("Cut\tCtrl+X", do.cut), ("Copy\tCtrl+C", do.copy), ("Duplicate\tCtrl+Shift+D", do.duplicate), ("Delete\tDel", do.delete)):
                    menu.addAction(name, what)
                self._common_actions(menu, hit)
                menu.addSeparator()
            menu.addAction("Paste\tCtrl+V", do.paste)
            menu.addAction("Add subtitle here", do.add_line)
            menu.addAction("Add zoom here", do.add_zoom)
            fill_effects(menu.addMenu("Add effect"), do)
            fill_transitions(menu.addMenu("Add transition"), do)
            fill_graphics(menu.addMenu("Add graphic"), do)
            fill_overlays(menu.addMenu("Add picture or clip"), do)
            if hit.kind == "clip":
                menu.addAction("Colors of this clip", lambda: (do.color(clip_ids=do.selected_clips()), self.opened.emit()))
        return menu

    def _moment_of(self, layer: LayerEdit) -> float:
        """The moment of its source at the playhead, or else its start."""
        clip = self.order.clip(layer.clip_id)
        return clip.to_source(self.playhead) if clip and clip.at <= self.playhead < clip.until else layer.start

    def _common_actions(self, menu: QMenu, hit: Hit) -> None:
        do = self._do
        ids = [i for i in do.editor.selected if do.edits([i])] or list(hit.ids)
        locked = all(e.locked for e in do.edits(ids))
        menu.addSeparator()
        menu.addAction("Keep in the resources", do.keep_wanted.emit)
        menu.addAction("Settings", self.opened.emit)
        menu.addAction("Turn off", lambda: do.turn(ids, False))
        menu.addAction("Unlock" if locked else "Lock", lambda: do.lock(ids, not locked))

    # Files dragged from the library

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(MEDIA_TYPE):
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        if event.mimeData().hasFormat(MEDIA_TYPE):
            self._drop_over = self._over(event)
            self._drop = None if self._drop_over else self._do.place_at(self._time(event.position().x()))
            self.viewport().update()
            event.acceptProposedAction()

    def _over(self, event) -> tuple[float, str] | None:
        """A picture, a 3D model and kept titles always go over the video, and a clip does when it is dropped between the other ones there."""
        kinds, hit = dragged_kinds(event, self._media()), self.hit(event.position())
        if not self.plan.video or "audio" in kinds or "clips" in kinds or not (kinds and kinds <= {"image", "model", "layers"} or hit.row == "overlays"):
            return None
        return max(0.0, self._time(event.position().x())), hit.ids[0] if hit.kind == "layer" and hit.row == "overlays" else ""

    def dragLeaveEvent(self, _event):
        self._drop = self._drop_over = None
        self.viewport().update()

    def dropEvent(self, event):
        to, over, self._drop, self._drop_over = self._drop, self._over(event), None, None
        if over:
            self.dropped_over.emit(dragged(event), *over)
        else:
            self.dropped.emit(dragged(event), len(self.order.clips) if to is None else to, self._time(event.position().x()))
        event.acceptProposedAction()
        self.viewport().update()


def fill_overlays(menu: QMenu, commands: Commands) -> None:
    """The newest pictures of the project, a file from the PC, or a stand-in."""
    for item in [i for i in commands.media().values() if i.kind == "image"][:-13:-1]:
        menu.addAction(item.path.name.replace("&", "&&"), lambda i=item: commands.add_overlay(i))
    if menu.actions():
        menu.addSeparator()
    menu.addAction("Choose a file…", lambda: commands.file_wanted.emit(()))
    menu.addAction("Stand-in for what is said here", commands.add_overlay)


def fill_camera(menu: QMenu, commands: Commands) -> None:
    """The ready-made moves. Each can be changed afterwards."""
    menu.setToolTipsVisible(True)
    for move in CAMERA_MOVES.values():
        menu.addAction("Camera that stands still" if move.id == "free" else move.name, lambda m=move.id: commands.add_camera(m)).setToolTip(move.about)
        if move.id == "free":
            menu.addSeparator()
    menu.addSeparator()
    whole = menu.addMenu("Over the whole video")
    for name in ("free", "push_in", "orbit", "handheld"):
        whole.addAction(CAMERA_MOVES[name].name, lambda m=name: commands.add_camera(m, True))


def fill_nulls(menu: QMenu, commands: Commands) -> None:
    """When layers are selected, they follow the new null."""
    menu.setToolTipsVisible(True)
    for kind in NULLS.values():
        menu.addAction(kind.name, lambda k=kind.id: commands.add_null(k)).setToolTip(kind.about)


def nulls_title(commands: Commands) -> str:
    chosen = len(commands.can_follow(commands.editor.selected))
    return f"Null for the {f'{chosen} selected layers' if chosen > 1 else 'selected layer'}" if chosen else "Null"


def fill_follow(menu: QMenu, commands: Commands, ids: list[str]) -> None:
    """Which null these layers go along with."""
    now = {l.follows.id if l.follows else None for l in commands.edits(ids)}
    for null_id, name in ((None, "Nobody"), *commands.nulls(ids)):
        action = menu.addAction(name.replace("&", "&&"), lambda n=null_id: commands.follow(ids, n))
        action.setCheckable(True)
        action.setChecked(now == {null_id})
    menu.addSeparator()
    fill_nulls(menu.addMenu(icon("null", theme.MUTED), "A new null"), commands)


def fill_graphics(menu: QMenu, commands: Commands) -> None:
    for kind, name in GRAPHICS.items():
        menu.addAction(name, lambda k=kind: commands.add_graphic(k))


def fill_transitions(menu: QMenu, commands: Commands) -> None:
    menu.addAction("See them all…", lambda: commands.browse.emit("transition", ()))
    menu.addSeparator()
    for group, name in PASSING_GROUPS.items():
        more = menu.addMenu(name)
        for kind in (k for k in PASSINGS.values() if k.group == group):
            more.addAction(kind.name, lambda k=kind.id: commands.add_transition(k))


def fill_fusion(menu: QMenu, commands: Commands) -> None:
    fill_ready(menu, commands)
    first = menu.actions()[0]
    new = QAction("New, with only the video and the result", menu)
    new.triggered.connect(lambda: commands.add_fusion())
    menu.insertAction(first, new)
    menu.insertSeparator(first)


def fill_effects(menu: QMenu, commands: Commands) -> None:
    menu.addAction("See them all…\tF", lambda: commands.browse.emit("effect", ()))
    menu.addSeparator()
    for group, name in GROUPS.items():
        if group not in DRAWN:
            _fill_group(menu.addMenu(name), commands, group)


def _fill_group(menu: QMenu, commands: Commands, group: str) -> None:
    for kind in (k for k in EFFECTS.values() if k.group == group):
        menu.addAction(kind.name, lambda k=kind.id: commands.add_effect(k, whole=EFFECTS[k].whole))


def fill_drawn(menu: QMenu, commands: Commands, group: str) -> None:
    """Titles, motion graphics, 3D or parts of a documentary: things that are drawn over the video."""
    menu.addAction("See them all…", lambda: commands.browse_group.emit(group))
    if group == "space":
        menu.addAction("Your own 3D model…", commands.model_wanted.emit)
    menu.addSeparator()
    _fill_group(menu, commands, group)


def _inside_cuts(gap: Gap, amount: float) -> float:
    """The moment of the source this far into what was removed, from its start or (when negative) from its end."""
    left = abs(amount)
    for cut in gap.cuts if amount > 0 else reversed(gap.cuts):
        if left <= cut.end - cut.start:
            return cut.start + left if amount > 0 else cut.end - left
        left -= cut.end - cut.start
    return gap.cuts[-1].end if amount > 0 else gap.cuts[0].start


class TrackHead(QWidget):
    """The name of a track, with its buttons."""

    def __init__(self, name: str, commands: Commands):
        super().__init__()
        self._name = name
        self.title = OneLine()
        self.hide_button = Button(icon_name="volume" if name in HEARD else "eye", tip="Hide")
        self.lock_button = Button(icon_name="unlock", tip="Lock")
        self.hide_button.clicked.connect(lambda: commands.set_track(name, hidden=not self._track.hidden))
        self.lock_button.clicked.connect(lambda: commands.set_track(name, locked=not self._track.locked))
        row = QHBoxLayout(self)
        row.setContentsMargins(8, 0, 2, 0)
        row.setSpacing(0)
        row.addWidget(self.title, 1)
        for button in (self.hide_button, self.lock_button):
            button.setIconSize(QSize(16, 16))
            button.setProperty("small", True)
            row.addWidget(button)
        self.title.setText(TRACK_NAMES[name])

    def show_track(self, plan: EditPlan) -> None:
        self._track = getattr(plan.tracks, self._name)
        name, sound = TRACK_NAMES[self._name].lower(), self._name in HEARD
        shown, gone = ("volume", "muted") if sound else ("eye", "eye_off")
        hide, back = ("Mute", "Unmute") if sound else ("Hide", "Show")
        for button, on, icons, tips in (
            (self.hide_button, self._track.hidden, (gone, shown), (f"{back} the {name} track", f"{hide} the {name} track, also in the finished video")),
            (self.lock_button, self._track.locked, ("lock", "unlock"), (f"Unlock the {name} track", f"Lock the {name} track, so nothing on it changes")),
        ):
            button.setIcon(icon(icons[not on], theme.ACCENT if on else theme.MUTED))
            button.setToolTip(tips[not on])
            button.setAccessibleName(tips[not on])

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(QRectF(0, 2, 3, self.height() - 4), QColor(theme.TRACKS[self._name][0]))


class Heads(QWidget):
    """The names beside the tracks. They sit exactly where the canvas has its rows."""

    def __init__(self, commands: Commands):
        super().__init__()
        self.setFixedWidth(150)
        self.heads = {name: TrackHead(name, commands) for name in TRACK_NAMES}
        for head in self.heads.values():
            head.setParent(self)

    def place(self, rows: dict[str, QRectF]) -> None:
        for name, head in self.heads.items():
            head.setVisible(name in rows)
        for name, box in rows.items():
            self.heads[name].setGeometry(0, round(box.top()), self.width() - 6, round(box.height()))


class Timeline(Panel):
    add_clicked = Signal()
    sound_wanted = Signal(bool, object)  # music or a sound effect; the MediaItem, or None to choose a file

    def __init__(self, commands: Commands, media: Callable[[], dict[str, MediaItem]], points: Callable[[str], list[float]], beats: Callable[[str], Sequence[float]] = lambda _: ()):
        super().__init__()
        self._do, self._media = commands, media
        self.setMinimumHeight(190)
        self.setAcceptDrops(True)
        self.canvas = Canvas(commands, media, points, beats)
        self.heads = Heads(commands)
        self.canvas.placed.connect(self._placed)
        commands.editor.selection_changed.connect(self._show_selection)

        self.facts = OneLine("muted")
        self._quiet = QTimer(self, singleShot=True, interval=7000)
        self._quiet.timeout.connect(self._show_selection)
        self._tools = QWidget()
        row = QHBoxLayout(self._tools)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(2)
        self.buttons = {}
        for name, tip, what in (
            ("undo", "Undo (Ctrl+Z)", commands.editor.undo), ("redo", "Redo (Ctrl+Y)", commands.editor.redo), ("", "", None),
            ("split", "Split at the playhead (S)", commands.split), ("trash", "Delete (Del)", commands.delete),
            ("copy", "Duplicate (Ctrl+Shift+D)", commands.duplicate), ("restore", "Restore the removed part (Enter)", commands.restore), ("", "", None),
        ):  # fmt: skip
            if not name:
                row.addSpacing(10)
                continue
            button = self.buttons[name] = Button(icon_name=name, tip=tip)
            button.clicked.connect(lambda _=False, do=what: do())
            row.addWidget(button)
        self.add_menu = QMenu(self)
        self.add_menu.aboutToShow.connect(lambda: self.fill_add_menu(self.add_menu))
        self.add_more = Button("Add", tip="Add a zoom, an effect, a shape, a camera, a null, a transition, a picture, colors, music, a sound effect or a subtitle at the playhead")
        self.add_more.setMenu(self.add_menu)
        row.addWidget(self.add_more)
        row.addSpacing(8)
        row.addWidget(self.facts, 1)
        self.snap = Button(icon_name="magnet", tip="Snap to cuts, words, beats and the playhead. Hold Alt to turn it off for a moment.")
        self.snap.setCheckable(True)
        self.snap.setChecked(True)
        self.snap.toggled.connect(lambda on: setattr(self.canvas, "snapping", on))
        out, closer, fit = (Button(icon_name=n, tip=t) for n, t in (("minus", "Zoom out (-)"), ("add", "Zoom in (+)"), ("fit", "Fit everything (Shift+Z)")))
        out.clicked.connect(lambda: self.canvas.zoom_by(1 / 1.5))
        closer.clicked.connect(lambda: self.canvas.zoom_by(1.5))
        fit.clicked.connect(self.canvas.fit)
        self.zoom_bar = QSlider(Qt.Orientation.Horizontal, minimum=0, maximum=1000)
        self.zoom_bar.setFixedWidth(110)
        self.zoom_bar.setFocusPolicy(Qt.FocusPolicy.TabFocus)
        self.zoom_bar.setAccessibleName("Zoom of the timeline")
        self.zoom_bar.sliderMoved.connect(lambda value: self.canvas.set_zoom_share(value / 1000))
        for part in (self.snap, out, self.zoom_bar, closer, fit):
            row.addWidget(part)

        body = QWidget()
        side = QHBoxLayout(body)
        side.setContentsMargins(0, 0, 0, 0)
        side.setSpacing(0)
        side.addWidget(self.heads)
        side.addWidget(self.canvas, 1)
        filled = QWidget()
        column = QVBoxLayout(filled)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        column.addWidget(self._tools)
        column.addWidget(body, 1)
        self.add_button = Button("Add the selected file", "add")
        self.add_button.clicked.connect(self.add_clicked)
        self.pages = QStackedWidget()
        self.pages.addWidget(Empty("timeline", "Your edit is empty", "Press Auto Edit, or drag a file here to cut it yourself.", self.add_button))
        self.pages.addWidget(filled)
        self.body.setContentsMargins(10, 6, 10, 6)
        self.body.addWidget(self.pages)

    def fill_add_menu(self, menu: QMenu) -> None:
        do = self._do
        menu.clear()
        menu.addAction(icon("zoom", theme.MUTED), "Zoom", do.add_zoom)
        fill_effects(menu.addMenu(icon("fx", theme.MUTED), "Effect"), do)
        fill_shapes(menu.addMenu(icon("shape", theme.MUTED), "Shape"), do)
        for group, picture, name in (("title", "title", "Title"), ("graphic", "motion", "Motion graphic"), ("space", "cube", "3D"), ("story", "map", "Part of a documentary")):
            fill_drawn(menu.addMenu(icon(picture, theme.MUTED), name), do, group)
        fill_fusion(menu.addMenu(icon("fusion", theme.MUTED), "Fusion effect"), do)
        menu.addAction(icon("ramp", theme.MUTED), "Zoom and turn by hand (X, Y, Z)", lambda: do.add_effect("transform"))
        fill_camera(menu.addMenu(icon("camera", theme.MUTED), "Camera"), do)
        fill_nulls(menu.addMenu(icon("null", theme.MUTED), nulls_title(do)), do)
        fill_transitions(menu.addMenu(icon("transition", theme.MUTED), "Transition"), do)
        fill_graphics(menu.addMenu(icon("graphic", theme.MUTED), "Paper graphic"), do)
        fill_overlays(menu.addMenu(icon("picture", theme.MUTED), "Picture or clip"), do)
        looks = menu.addMenu(icon("color", theme.MUTED), "Color look")
        for look, name in LOOKS.items():
            if look not in ("none", "custom"):
                looks.addAction(name, lambda l=look: do.color({"look": l}))
        looks.addSeparator()
        looks.addAction("Set the colors…", do.color)
        menu.addAction(icon("bars", theme.MUTED), "Black bars, 2.39:1", do.bars)
        menu.addAction(icon("words", theme.MUTED), "Subtitle", do.add_line)
        files = [item for item in self._media().values() if item.kind == "audio"]
        for name, picture, music in (("Music", "music", True), ("Sound effect", "sound", False)):
            more = menu.addMenu(icon(picture, theme.MUTED), name)
            for item in sorted(files, key=lambda i: ((i.duration >= LONG_SOUND) != music, i.path.name.lower())):
                more.addAction(item.path.name.replace("&", "&&"), lambda m=music, i=item: self.sound_wanted.emit(m, i))
            if files:
                more.addSeparator()
            more.addAction("Choose a file…", lambda m=music: self.sound_wanted.emit(m, None))
        menu.addSeparator()
        menu.addAction(icon("sliders", theme.MUTED), "Clean up the sound", do.clean_sound)

    def show_plan(self, plan: EditPlan) -> None:
        self.pages.setCurrentIndex(1 if plan.video else 0)
        for head in self.heads.heads.values():
            head.show_track(plan)
        self.canvas.set_plan(plan)
        editor = self._do.editor
        for name, what in (("undo", editor.undo_label), ("redo", editor.redo_label)):
            self.buttons[name].setEnabled(bool(what))
            self.buttons[name].setToolTip(f"{name.title()} {what} (Ctrl+{'Z' if name == 'undo' else 'Y'})")
        self._show_selection()

    def say(self, text: str) -> None:
        """A short message, until something else happens."""
        self.facts.setText(text)
        self._set_facts("alert")
        self._quiet.start()

    def _set_facts(self, name: str) -> None:
        if self.facts.objectName() != name:
            self.facts.setObjectName(name)
            self.facts.style().polish(self.facts)

    def _placed(self) -> None:
        self.setMinimumHeight(190 + 28 * (len(self.canvas.rows) - len(ALWAYS)) + 13 * self.canvas.more_lanes)  # every row can be seen, also while the agents work
        self.heads.place(self.canvas.rows)
        if not self.zoom_bar.isSliderDown():
            self.zoom_bar.setValue(round(self.canvas.zoom_share * 1000))

    def _show_selection(self) -> None:
        do = self._do
        clips, cuts, chosen, layers = do.selected_clips(), do.selected_cuts(), do.selected_lines(), do.edits(do.selected_layers())
        self.buttons["copy"].setEnabled(bool(clips))
        self.buttons["restore"].setEnabled(bool(cuts))
        self.buttons["trash"].setEnabled(bool(clips or chosen or layers))
        order = self.canvas.order
        facts = []
        if clips:
            facts.append(f"{len(clips)} clips" if len(clips) > 1 else "1 clip")
            facts.append(f"{sum(order.clip(i).length for i in clips if order.clip(i)):.2f} s")
        elif cuts:
            by_id = {e.id: e for e in do.plan.video}
            why = [by_id[i].reason or "Removed" for i in cuts]
            facts = [why[0] if len(why) == 1 else f"{len(why)} removed parts", f"{sum(by_id[i].end - by_id[i].start for i in cuts):.2f} s"]
        elif chosen:
            facts = [f"“{chosen[0].text}”" if len(chosen) == 1 else f"{len(chosen)} subtitles"]
        elif layers:
            names = {m: item.path.stem for m, item in self._media().items()}
            facts = [KINDS_ONE[layers[0].type], self.canvas.text_of(layers[0], names)] if len(layers) == 1 else [f"{len(layers)} effects"]
        else:
            facts = [f"{len(order.clips)} clip{'s' * (len(order.clips) != 1)}", clock(order.length)]
        self._quiet.stop()
        self._set_facts("muted")
        self.facts.setText("  ·  ".join(facts))
        self.canvas.viewport().update()

    # A file dropped on the empty timeline

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(MEDIA_TYPE):
            event.acceptProposedAction()

    def dropEvent(self, event):
        self.canvas.dropEvent(event)
