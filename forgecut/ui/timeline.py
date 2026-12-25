"""The timeline: the clips, what was removed between them, the subtitles and the voice.

`Canvas` paints everything itself, only the part that is on screen, so an edit with
thousands of cuts stays quick. It never changes the plan; it asks `Commands` for that.
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from itertools import islice, takewhile

import numpy as np
from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QBrush, QColor, QKeyEvent, QPainter, QPainterPath, QPen, QPolygonF
from PySide6.QtWidgets import QAbstractScrollArea, QHBoxLayout, QMenu, QSlider, QStackedWidget, QToolTip, QVBoxLayout, QWidget

from ..captions.edits import SHORTEST_LINE
from ..captions.shown import Shown, shown_captions
from ..plan.edits import SHORTEST, Gap, gaps, limits
from ..plan.schema import EditPlan
from ..plan.timing import Arrangement, Placed
from ..project.model import MediaItem
from ..render.sound import PEAKS
from . import theme
from .commands import TRACK_NAMES, Commands
from .icons import icon
from .widgets import MEDIA_TYPE, Button, Empty, OneLine, Panel, clock

LEFT = 14  # pixels before the first clip
RULER = 24
SPACE = 5
EDGE = 7  # pixels where an edge can be held
NEAR = 8  # pixels where something snaps
MARK = 9  # width of a removed part
MOST_ZOOM = 600.0  # pixels for a second


@dataclass
class Hit:
    """What is under the mouse."""

    kind: str  # "clip", "gap", "line", "ruler" or "empty"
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
    dropped = Signal(object, int)  # media ids, before the clip with this number
    placed = Signal()  # the rows are somewhere else

    def __init__(self, commands: Commands, media: Callable[[], dict[str, MediaItem]], points: Callable[[str], list[float]]):
        """`points` gives the moments of a file that edges snap to: words and scene changes."""
        super().__init__()
        self._do, self._media, self._points = commands, media, points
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
        self._drag = self._snapped = None
        if self._fitted:
            self.fit()
        self._set_range()
        self.viewport().update()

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
        width, height = self.viewport().width(), self.viewport().height()
        room = height - RULER - 4 * SPACE
        middle = min(34, max(22, room * 0.24))
        big = max(24, (room - middle) / 2)
        self.rows, top = {}, RULER + SPACE
        for name, tall in (("video", big), ("subtitles", middle), ("voice", big)):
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
        for name, row in self.rows.items():
            if getattr(self.plan.tracks, name).hidden:
                painter.fillRect(row, QColor(11, 11, 11, 165))
        if self._drag and self._drag.kind:
            self._paint_drag(painter)
        if self._drop is not None:
            self._paint_place(painter, self._drop)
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

    def _paint_box(self, painter: QPainter, box: QRectF, track: str, chosen: bool, hovered: bool, text: str) -> None:
        bright, dark = (QColor(c) for c in theme.TRACKS[track])
        painter.setPen(QPen(QColor(theme.ACCENT), 2) if chosen else QPen(bright, 1) if hovered else QPen(bright.darker(170), 1))
        painter.setBrush(dark.lighter(135) if chosen else dark.lighter(118) if hovered else dark)
        inside = box.adjusted(1, 1, -1, -1) if chosen else box.adjusted(0.5, 0.5, -0.5, -0.5)
        painter.drawRoundedRect(inside, 4, 4)
        room = inside.adjusted(MARK if track == "video" else 6, 0, -6, 0)
        room.setLeft(max(room.left(), 6))  # the name stays in view when the start is not
        if text and room.width() > 18:
            painter.setPen(QColor(theme.TEXT))
            font = painter.font()
            font.setPixelSize(theme.SMALL)
            painter.setFont(font)
            painter.drawText(room, Qt.AlignmentFlag.AlignVCenter, painter.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, int(room.width())))

    def _clip_box(self, clip: Placed, row: str) -> QRectF:
        a, b, place = self._x(clip.at), self._x(clip.until), self.rows[row]
        return QRectF(a + 0.5, place.top(), max(1.5, b - a - 1), place.height())

    def _paint_clip(self, painter: QPainter, clip: Placed, chosen: bool, low: int, high: int) -> None:
        item = self._media().get(clip.edit.media_id)
        hovered = self._hover.kind == "clip" and clip.id in self._hover.ids
        name = item.path.stem if item else "Missing file"
        self._paint_box(painter, self._clip_box(clip, "video"), "video", chosen, hovered, f"{name}  {clip.length:.1f} s")
        box = self._clip_box(clip, "voice")
        self._paint_box(painter, box, "voice", chosen, hovered, "" if item and item.has_audio else "No sound")
        if item and item.id in self.waves:
            self._paint_wave(painter, clip, box, self.waves[item.id], low, high)

    def _paint_wave(self, painter: QPainter, clip: Placed, box: QRectF, wave: np.ndarray, low: int, high: int) -> None:
        left, right = box.left(), min(box.right(), high)
        left += max(0, int((low - left) / 2)) * 2  # the lines are always in the same places
        count = int((right - left) / 2)
        if count < 1 or not len(wave):
            return
        begin = clip.to_source(clip.at + (left - box.left()) / self.zoom)
        places = ((begin + np.arange(count + 1) * 2 / self.zoom * clip.settings.speed) * PEAKS).astype(int).clip(0, len(wave) - 1)
        if places[-1] - places[0] > count:  # more than one value for each line: show the loudest
            loud = np.maximum.reduceat(wave[: places[-1] + 1], places[:-1])
        else:
            loud = wave[places[:-1]]
        high = (loud / 255.0) ** 0.6 * (box.height() / 2 - 4)
        middle, shape = box.center().y(), QPainterPath()
        for number in range(count):
            shape.addRect(left + number * 2 + 0.5, middle - high[number], 1.2, max(1.0, 2 * high[number]))
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, False)
        painter.fillPath(shape, QColor(theme.TRACKS["voice"][0]))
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

    def _side(self, box: QRectF, x: float, extra: float = 0) -> str:
        edge = min(EDGE + extra, box.width() / 4)
        return "start" if x - box.left() < edge else "end" if box.right() - x < edge else ""

    def _locked(self, hit: Hit) -> bool:
        track = {"clip": "video", "gap": "video", "line": "subtitles"}.get(hit.kind)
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
        track = "subtitles" if hit.kind == "line" else "video"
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

    def mouseDoubleClickEvent(self, event):
        hit = self.hit(event.position())
        if hit.kind == "gap":
            self._do.restore(hit.ids)
        elif hit.kind == "line":
            self._do.editor.select(hit.ids)
            self.line_opened.emit(hit.ids)
        elif hit.kind == "clip":
            self._do.editor.select(hit.ids)
            self.opened.emit()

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
        else:
            menu.addAction("Split at the playhead\tS", do.split)
            if hit.kind == "clip":
                for name, what in (("Cut\tCtrl+X", do.cut), ("Copy\tCtrl+C", do.copy), ("Duplicate\tCtrl+Shift+D", do.duplicate), ("Delete\tDel", do.delete)):
                    menu.addAction(name, what)
                self._common_actions(menu, hit)
                menu.addSeparator()
            menu.addAction("Paste\tCtrl+V", do.paste)
            menu.addAction("Add subtitle here", do.add_line)
        return menu

    def _common_actions(self, menu: QMenu, hit: Hit) -> None:
        do = self._do
        ids = [i for i in do.editor.selected if do.edits([i])] or list(hit.ids)
        locked = all(e.locked for e in do.edits(ids))
        menu.addSeparator()
        menu.addAction("Settings", self.opened.emit)
        menu.addAction("Turn off", lambda: do.turn(ids, False))
        menu.addAction("Unlock" if locked else "Lock", lambda: do.lock(ids, not locked))

    # Files dragged from the library

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(MEDIA_TYPE):
            event.acceptProposedAction()

    def dragMoveEvent(self, event):
        if event.mimeData().hasFormat(MEDIA_TYPE):
            self._drop = self._do.place_at(self._time(event.position().x()))
            self.viewport().update()
            event.acceptProposedAction()

    def dragLeaveEvent(self, _event):
        self._drop = None
        self.viewport().update()

    def dropEvent(self, event):
        to, self._drop = self._drop, None
        self.dropped.emit(bytes(event.mimeData().data(MEDIA_TYPE)).decode().split(), len(self.order.clips) if to is None else to)
        event.acceptProposedAction()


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
        self.hide_button = Button(icon_name="volume" if name == "voice" else "eye", tip="Hide")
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
        name, sound = TRACK_NAMES[self._name].lower(), self._name == "voice"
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
        for name, box in rows.items():
            self.heads[name].setGeometry(0, round(box.top()), self.width() - 6, round(box.height()))


class Timeline(Panel):
    add_clicked = Signal()

    def __init__(self, commands: Commands, media: Callable[[], dict[str, MediaItem]], points: Callable[[str], list[float]]):
        super().__init__()
        self._do = commands
        self.setMinimumHeight(190)
        self.setAcceptDrops(True)
        self.canvas = Canvas(commands, media, points)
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
        row.addWidget(self.facts, 1)
        self.snap = Button(icon_name="magnet", tip="Snap to cuts, words and the playhead. Hold Alt to turn it off for a moment.")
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
        self.heads.place(self.canvas.rows)
        if not self.zoom_bar.isSliderDown():
            self.zoom_bar.setValue(round(self.canvas.zoom_share * 1000))

    def _show_selection(self) -> None:
        do = self._do
        clips, cuts, chosen = do.selected_clips(), do.selected_cuts(), do.selected_lines()
        self.buttons["copy"].setEnabled(bool(clips))
        self.buttons["restore"].setEnabled(bool(cuts))
        self.buttons["trash"].setEnabled(bool(clips or chosen))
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
