"""What can be dragged on the preview: the point of a zoom or an effect, the part of the picture in the frame, the overlays,
and the place of a box of a Fusion effect. With marks, a drag changes the one at the playhead."""

import math
from collections.abc import Callable

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen, QPolygonF
from PySide6.QtWidgets import QWidget

from ..fx import KINDS as EFFECTS
from ..graphics.overlays import corners, ratio_of
from ..plan.effects import frame_at, frame_of
from ..plan.curves import settled
from ..plan.marks import edit_now
from ..plan.schema import EditPlan
from ..plan.timing import Arrangement, Placed, span
from ..render.geometry import Shot
from . import theme
from .commands import Commands
from .preview import Screen

HOLD = 26  # pixels around the point
CORNER = 16
POINTS = {"zoom": ("focus_x", "focus_y"), "effect": ("x", "y"), "box": ("x", "y")}
MOVED = {"transform": ("move_x", "move_y")}  # effects that move the picture itself: from its middle
BOXES = ("merge", "mask", "text")
MIDDLE = 0.015  # an overlay snaps to the middle of the picture this close to it


class Handles(QWidget):
    """Lies over the screen. It is only there while something can be dragged, so it never blocks a click."""

    def __init__(self, screen: Screen, commands: Commands, showing: Callable[[], bool]):
        """`showing` is whether the edit is on the screen, and not a file or another version."""
        super().__init__(screen)
        self._screen, self._do, self._showing = screen, commands, showing
        self._base: EditPlan | None = None  # from before the drag
        self._from = QPointF()
        self._was = (0.5, 0.5)
        self._size = 0.0  # of the overlay whose corner is dragged, and 0 when it is moved
        self.at = 0.0  # the playhead
        self.setMouseTracking(True)
        self.setAccessibleName("Drag the zoom or the picture")
        screen.resized.connect(self.refresh)
        screen.pressed.connect(self._pick)
        commands.editor.selection_changed.connect(self.refresh)
        commands.node_changed.connect(self.refresh)
        self.hide()

    def refresh(self) -> None:
        self.setGeometry(self._screen.rect())
        self.setVisible(self._showing() and self.target() is not None)
        self.update()

    def set_playhead(self, seconds: float, playing: bool) -> None:
        self.at = seconds
        if playing and self.isVisible():
            self.hide()
        elif not playing and self._base is None:
            self.refresh()

    def target(self) -> tuple[str, object, Placed] | None:
        """The zoom or the overlay that is selected, or else the framing of the selected clip. Only when it is on the screen now."""
        do, order = self._do, Arrangement(self._do.plan)
        chosen = do.edits(do.editor.selected)
        if len(chosen) != 1 or not order.clips:
            return None
        edit, now = chosen[0], order.clip_at(self.at)
        if edit.type != "reframe":
            edit = edit_now(do.plan, edit, self.at, order)
        if edit.type == "overlay":
            there = span(edit, order)
            seen = there and there[0] <= self.at < there[1] and edit.enabled and edit.settings.look != "full" and not do.plan.tracks.overlays.hidden
            return ("overlay", edit, now) if seen and not do.plan.tracks.overlays.locked else None
        if edit.type == "effect":
            knobs, there = EFFECTS[edit.settings.kind].knobs if edit.settings.kind in EFFECTS else {}, span(edit, order)
            seen = there and there[0] - 0.05 <= self.at <= there[1] + 0.05 and edit.enabled and not do.plan.tracks.fx.hidden
            if not seen or do.plan.tracks.fx.locked:
                return None
            if edit.settings.comp:
                return self._box_now(edit, self.at - there[0], now)
            return ("effect", edit, now) if edit.settings.kind in MOVED or "x" in knobs and "y" in knobs else None
        if do.plan.tracks.effects.locked:
            return None
        if edit.type == "zoom" and edit.enabled and (there := span(edit, order)) and there[0] - 0.05 <= self.at <= there[1] + 0.05:
            return "zoom", edit, now
        if edit.type in ("clip", "reframe") and now.id == (edit.id if edit.type == "clip" else edit.clip_id):
            frame = frame_of(do.plan, now.id)
            return ("frame", frame, now) if frame and frame.enabled else None
        return None

    def _box_now(self, edit, at: float, clip: Placed) -> tuple[str, object, Placed] | None:
        """The selected box of a Fusion effect, when it has a place."""
        node = edit.settings.comp.node(self._do.node) if self._do.node else None
        if node is None or not node.on:
            return None
        s = node.settings
        knobs = EFFECTS[s.kind].knobs if node.kind == "effect" and s.kind in EFFECTS else {}
        if node.kind in BOXES and (node.kind != "mask" or s.shape not in ("person", "light")) or node.kind == "effect" and (s.kind in MOVED or "x" in knobs and "y" in knobs):
            return "box", node.model_copy(update={"settings": settled(s, max(0.0, at))}), clip
        return None

    @staticmethod
    def _names(target) -> tuple[tuple[str, str], float]:
        """The settings with its place, and where their zero is."""
        kind, edit, _ = target
        if kind == "zoom":
            return POINTS["zoom"], 0.0
        if kind == "box" and edit.kind != "effect":
            return ("x", "y"), 0.5
        return (MOVED[edit.settings.kind], 0.5) if edit.settings.kind in MOVED else (POINTS["effect"], 0.0)

    def _spot(self, target) -> tuple[float, float]:
        names, zero = self._names(target)
        return tuple(getattr(target[1].settings, name) + zero for name in names)

    def _put(self, target, changes: dict, what: str) -> None:
        self._do.set_boxes([target[1].id], changes, what) if target[0] == "box" else self._do.set_layers([target[1].id], changes, what)

    def _picture(self) -> QRectF:
        return QRectF(self._screen.video_rect())

    def _point(self) -> QPointF | None:
        """Of the zoom or the effect, on this widget."""
        target, box = self.target(), self._picture()
        if target is None or target[0] not in POINTS or box.isEmpty():
            return None
        x, y = self._spot(target)
        return QPointF(box.left() + x * box.width(), box.top() + y * box.height())

    def _edges(self, target) -> QPolygonF:
        """Around an overlay, on this widget."""
        s, box = target[1].settings, self._picture()
        return QPolygonF([QPointF(box.left() + x * box.width(), box.top() + y * box.height()) for x, y in corners(s, ratio_of(s, self._do.media().get(s.media_id)), self._do.shape)])

    def _near_corner(self, target, spot: QPointF) -> bool:
        return any(math.dist((spot.x(), spot.y()), (p.x(), p.y())) <= CORNER for p in self._edges(target))

    def _pick(self, where: tuple[float, float]) -> None:
        """A click on the picture selects the overlay there."""
        if self._showing() and (over := self._do.overlay_under(*where)):
            self._do.editor.select([over])

    # Dragging

    def mousePressEvent(self, event):
        target = self.target()
        if event.button() != Qt.MouseButton.LeftButton or target is None:
            return
        if target[0] == "overlay":
            self._size = target[1].settings.size if self._near_corner(target, event.position()) else 0.0
            if not self._size and not self._edges(target).containsPoint(event.position(), Qt.FillRule.WindingFill):
                where = self._screen.share(event.position())
                over = self._do.overlay_under(*where) if where else None
                self._do.editor.select([over] if over else [])
                if over is None or (target := self.target()) is None:
                    return
        self._base, self._from = self._do.plan, event.position()
        if target[0] == "overlay":
            self._was = (target[1].settings.x, target[1].settings.y)
        elif target[0] in POINTS:
            self._was = self._spot(target)
            if not self._names(target)[1] and (point := self._point()) and (event.position() - point).manhattanLength() > HOLD:
                self._from = point  # a click anywhere brings the point there
                self._move(event.position())
        else:
            self._was = frame_at(self._do.plan, target[2].id, target[2].to_source(self.at))
        self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        target = self.target() if self._base is None else None
        if self._base is not None:
            self._move(event.position())
        elif target and target[0] == "overlay":
            inside = self._edges(target).containsPoint(event.position(), Qt.FillRule.WindingFill)
            self.setCursor(Qt.CursorShape.SizeFDiagCursor if self._near_corner(target, event.position()) else Qt.CursorShape.OpenHandCursor if inside else Qt.CursorShape.ArrowCursor)
        else:
            self.setCursor(Qt.CursorShape.OpenHandCursor)

    def wheelEvent(self, event):
        """Closer or farther, for what has a size."""
        target = self.target()
        if target and target[0] in POINTS and (name := self._sized(target)):
            now = getattr(target[1].settings, name)
            self._put(target, {name: round(min(20.0, max(0.05, now * 1.0008 ** event.angleDelta().y())), 3)}, "size of the box" if target[0] == "box" else "zoom")
            event.accept()
        else:
            super().wheelEvent(event)

    @staticmethod
    def _sized(target) -> str:
        kind = target[1].kind if target[0] == "box" and target[1].kind != "effect" else getattr(target[1].settings, "kind", "")
        return "zoom" if kind in ("merge", "transform") else ""

    def mouseDoubleClickEvent(self, event):
        target = self.target()
        if target and target[0] == "overlay" and self._edges(target).containsPoint(event.position(), Qt.FillRule.WindingFill):
            self._base = None
            self._do.file_wanted.emit([target[1].id])

    def mouseReleaseEvent(self, _event):
        self._base = None
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.refresh()

    def _move(self, to: QPointF) -> None:
        target, box = self.target(), self._picture()
        if target is None or box.isEmpty():
            return
        shift = to - self._from
        kind, layer, clip = target
        if kind == "overlay":
            if self._size:
                middle = (box.left() + self._was[0] * box.width(), box.top() + self._was[1] * box.height())
                share = math.dist((to.x(), to.y()), middle) / max(4.0, math.dist((self._from.x(), self._from.y()), middle))
                self._do.set_layers([layer.id], {"size": round(min(2.0, max(0.08, self._size * share)), 3)}, "size of the overlay")
            else:
                x, y = (min(1.0, max(0.0, was + by / size)) for was, by, size in zip(self._was, (shift.x(), shift.y()), (box.width(), box.height())))
                x, y = (0.5 if abs(v - 0.5) < MIDDLE else round(v, 4) for v in (x, y))
                self._do.set_layers([layer.id], {"x": x, "y": y}, "place of the overlay")
        elif kind in POINTS:
            names, zero = self._names(target)
            low, high = (-1.0, 2.0) if zero else (0.0, 1.0)
            x, y = (min(high, max(low, was + by / size)) for was, by, size in zip(self._was, (shift.x(), shift.y()), (box.width(), box.height())))
            if zero:
                x, y = (0.5 if abs(v - 0.5) < MIDDLE else v for v in (x, y))
            self._put(target, dict(zip(names, (round(x - zero, 3), round(y - zero, 3)))), "zoom focus" if kind == "zoom" else "place of the box" if kind == "box" else "place of the effect")
        else:
            item, shape = self._do.media()[clip.edit.media_id], self._do.shape
            wide, high = Shot.of(item, clip.settings, shape, [layer]).size
            # The picture goes along with the mouse, so the frame goes the other way.
            x, y = self._was[0] - shift.x() / box.width() * shape.width / wide, self._was[1] - shift.y() / box.height() * shape.height / high
            half_x, half_y = shape.width / wide / 2, shape.height / high / 2
            x, y = (min(max(v, h), 1 - h) if h < 0.5 else 0.5 for v, h in ((x, half_x), (y, half_y)))
            self._do.move_frame(self._base, clip.id, clip.to_source(self.at), round(x, 4), round(y, 4))
        self.update()

    def paintEvent(self, _event):
        target, box = self.target(), self._picture()
        if target is None or box.isEmpty():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color, dark = QColor(theme.TRACKS["fx" if target[0] in ("effect", "box") else "effects"][0]), QColor(0, 0, 0, 170)
        if target[0] in POINTS:
            point = self._point()
            for pen in (QPen(dark, 5), QPen(color, 2)):
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawEllipse(point, 15, 15)
                for x, y in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    painter.drawLine(point + QPointF(x * 10, y * 10), point + QPointF(x * 21, y * 21))
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(color)
            painter.drawEllipse(point, 3, 3)
            text = "Drag to move it. The mouse wheel changes its size" if self._sized(target) else "Drag to where it zooms" if target[0] == "zoom" else "Drag to where it is" if target[0] == "box" else "Drag to where the effect is"
        elif target[0] == "overlay":
            edges = self._edges(target)
            if self._base is not None and not self._size:  # it is exactly in the middle
                painter.setPen(QPen(QColor(theme.ACCENT), 1, Qt.PenStyle.DashLine))
                if target[1].settings.x == 0.5:
                    painter.drawLine(QPointF(box.center().x(), box.top()), QPointF(box.center().x(), box.bottom()))
                if target[1].settings.y == 0.5:
                    painter.drawLine(QPointF(box.left(), box.center().y()), QPointF(box.right(), box.center().y()))
            for pen in (QPen(dark, 4), QPen(QColor(theme.ACCENT), 2)):
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawPolygon(edges)
            painter.setBrush(QColor(theme.TEXT))
            for corner in edges:
                painter.drawEllipse(corner, 5, 5)
            text = "Drag to move it. Double-click to choose " + ("your own picture" if target[1].settings.stand_in else "another file")
        else:
            painter.setPen(QPen(color, 2))
            painter.drawRect(box.adjusted(1, 1, -1, -1))
            soft = QColor(color)
            soft.setAlpha(90)
            painter.setPen(QPen(soft, 1))
            for part in (1 / 3, 2 / 3):
                painter.drawLine(QPointF(box.left() + box.width() * part, box.top()), QPointF(box.left() + box.width() * part, box.bottom()))
                painter.drawLine(QPointF(box.left(), box.top() + box.height() * part), QPointF(box.right(), box.top() + box.height() * part))
            text = "Drag the picture to move it"
        if self._base is None:
            font = painter.font()
            font.setPixelSize(theme.SMALL)
            painter.setFont(font)
            wide = painter.fontMetrics().horizontalAdvance(text) + 16
            bubble = QRectF(min(max(2.0, box.center().x() - wide / 2), max(2.0, self.width() - wide - 2.0)), box.top() + 8, wide, 22)
            painter.setPen(Qt.PenStyle.NoPen)
            painter.setBrush(dark)
            painter.drawRoundedRect(bubble, 5, 5)
            painter.setPen(QColor(theme.TEXT))
            painter.drawText(bubble, Qt.AlignmentFlag.AlignCenter, text)
