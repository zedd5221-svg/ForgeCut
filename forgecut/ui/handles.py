"""What can be dragged on the preview: the point of a zoom or an effect, the part of the picture in the frame, the overlays,
the shapes (see `shapes.py`), and the place of a box of a Fusion effect. With marks, a drag changes the one at the playhead."""

import math
from collections.abc import Callable

from PySide6.QtCore import QEvent, QPointF, QRectF, Qt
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
from ..render.room import eye
from . import theme
from .commands import Commands
from .preview import Screen
from .shapes import ShapeHand

HOLD = 26  # pixels around the point
CORNER = 16
POINTS = {"zoom": ("focus_x", "focus_y"), "effect": ("x", "y"), "box": ("x", "y"), "null": ("x", "y")}
WHEELS = {"shape": "size of the shape", "box": "size of the box", "effect": "zoom", "null": "size of the null"}
MOVED = {"transform": ("move_x", "move_y"), "shape": ("move_x", "move_y")}  # effects whose place is counted from the middle of the picture
BOXES = ("merge", "mask", "text")
ENDS, BACK = (Qt.Key.Key_Return, Qt.Key.Key_Enter), (Qt.Key.Key_Backspace, Qt.Key.Key_Delete)
MIDDLE = 0.015  # an overlay snaps to the middle of the picture this close to it


class Handles(QWidget):
    """Lies over the screen. It is only there while something can be dragged, so it never blocks a click."""

    def __init__(self, screen: Screen, commands: Commands, showing: Callable[[], bool]):
        """`showing` is whether the edit is on the screen, and not a file or another version."""
        super().__init__(screen)
        self._screen, self._do, self._showing, self.commands = screen, commands, showing, commands
        self.shapes = ShapeHand(self)
        self._base: EditPlan | None = None  # from before the drag
        self._from = QPointF()
        self._was = (0.5, 0.5)
        self._seen = None  # how the layer was seen when the drag began, through its null and the camera
        self._size = 0.0  # of the overlay whose corner is dragged, and 0 when it is moved
        self.at = 0.0  # the playhead
        self.setMouseTracking(True)
        self.setAccessibleName("Drag the zoom or the picture")
        screen.resized.connect(self.refresh)
        screen.pressed.connect(self._pick)
        commands.editor.selection_changed.connect(self.refresh)
        commands.node_changed.connect(self.refresh)
        commands.drawing_changed.connect(self._draws)
        self.hide()

    def refresh(self) -> None:
        self.setGeometry(self._screen.rect())
        self.setVisible(self._showing() and (self.draws_new or self.target() is not None))
        self.update()

    @property
    def draws_new(self) -> bool:
        """The mouse makes a new shape now."""
        return self._do.drawing in ("pen", "free")

    def _draws(self) -> None:
        self.shapes.begin()
        self._base = None
        self.refresh()
        if self.draws_new:
            self.setFocus(Qt.FocusReason.OtherFocusReason)  # for Enter and Esc
            self.setCursor(Qt.CursorShape.CrossCursor)
        else:
            self.setCursor(Qt.CursorShape.ArrowCursor)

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
            if edit.settings.kind == "shape":
                return "shape", edit, now
            return ("effect", edit, now) if edit.settings.kind in MOVED or "x" in knobs and "y" in knobs else None
        if edit.type in ("null", "camera"):
            there = span(edit, order)
            seen = there and there[0] - 0.05 <= self.at <= there[1] + 0.05 and edit.enabled
            return (edit.type, edit, now) if seen and not do.plan.tracks.room.hidden and not do.plan.tracks.room.locked else None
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
        if kind == "null":
            return POINTS["null"], 0.0
        return (MOVED[edit.settings.kind], 0.5) if edit.settings.kind in MOVED else (POINTS["effect"], 0.0)

    def _spot(self, target) -> tuple[float, float]:
        names, zero = self._names(target)
        return tuple(getattr(target[1].settings, name) + zero for name in names)

    def _put(self, target, changes: dict, what: str) -> None:
        self._do.set_boxes([target[1].id], changes, what) if target[0] == "box" else self._do.set_layers([target[1].id], changes, what)

    def picture(self) -> QRectF:
        return QRectF(self._screen.video_rect())

    def _point(self) -> QPointF | None:
        """Of the zoom or the effect, on this widget."""
        target, box = self.target(), self.picture()
        if target is None or target[0] not in POINTS or box.isEmpty():
            return None
        x, y = self.to_screen(target, *self._spot(target))
        return QPointF(box.left() + x * box.width(), box.top() + y * box.height())

    def to_screen(self, target, x: float, y: float) -> tuple[float, float]:
        """Where a place of this layer is seen, through its null and the camera."""
        seen = self.way(target)
        return (seen and seen.spot(x, y, self._do.shape)) or (x, y)

    def way(self, target):
        return self._do.seen(target[1]) if target[0] in ("effect", "null", "overlay", "shape", "new") else None

    def _shift(self, target, to: QPointF) -> tuple[float, float]:
        """How far the mouse went since the drag began, on the layer itself, as shares of the video."""
        box = self.picture()
        a, b = (((p.x() - box.left()) / box.width(), (p.y() - box.top()) / box.height()) for p in (self._from, to))
        if self._seen:
            a, b = self._seen.back(*a, self._do.shape) or a, self._seen.back(*b, self._do.shape) or b
        return b[0] - a[0], b[1] - a[1]

    def _edges(self, target) -> QPolygonF:
        """Around an overlay, on this widget."""
        s, box = target[1].settings, self.picture()
        return QPolygonF([QPointF(box.left() + x * box.width(), box.top() + y * box.height()) for x, y in (self.to_screen(target, *c) for c in corners(s, ratio_of(s, self._do.media().get(s.media_id)), self._do.shape))])

    def _near_corner(self, target, spot: QPointF) -> bool:
        return any(math.dist((spot.x(), spot.y()), (p.x(), p.y())) <= CORNER for p in self._edges(target))

    def _pick(self, where: tuple[float, float]) -> None:
        """A click on the picture selects the overlay or the shape there."""
        if self._showing() and (over := self._do.under(*where)):
            self._do.editor.select([over])

    # Dragging

    def mousePressEvent(self, event):
        if self.draws_new:
            if event.button() == Qt.MouseButton.LeftButton:
                self.shapes.draw_press(event.position())
                self.update()
            return
        target = self.target()
        right = event.button() == Qt.MouseButton.RightButton
        if target and target[0] == "shape" and (right or event.button() == Qt.MouseButton.LeftButton):
            self._base = None if right else self._do.plan
            if self.shapes.press(target, event.position(), right, event.globalPosition().toPoint()) or right:
                return self.update()
            self._base = None
            return self._other(event)
        if event.button() != Qt.MouseButton.LeftButton or target is None:
            return
        if target[0] == "overlay":
            self._size = target[1].settings.size if self._near_corner(target, event.position()) else 0.0
            if not self._size and not self._edges(target).containsPoint(event.position(), Qt.FillRule.WindingFill):
                return self._other(event)
        self._base, self._from, self._seen = self._do.plan, event.position(), self.way(target)
        if target[0] == "overlay":
            self._was = (target[1].settings.x, target[1].settings.y)
        elif target[0] == "camera":
            self._was = (target[1].settings.x, target[1].settings.y)
        elif target[0] in POINTS:
            self._was = self._spot(target)
            if not self._names(target)[1] and (point := self._point()) and (event.position() - point).manhattanLength() > HOLD:
                self._from = point  # a click anywhere brings the point there
                self._move(event.position())
        else:
            self._was = frame_at(self._do.plan, target[2].id, target[2].to_source(self.at))
        self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def _other(self, event) -> None:
        """A click beside what is selected: select what is there, and it can be dragged at once."""
        where = self._screen.share(event.position())
        over = self._do.under(*where) if where else None
        self._do.editor.select([over] if over else [])
        if over and self.target() is not None:
            self.mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self.draws_new:
            self.shapes.draw_move(event.position())
            return self.update()
        target = self.target() if self._base is None else None
        if self._base is not None and (now := self.target()) and now[0] == "shape":
            keys = event.modifiers()
            self.shapes.move(now, event.position(), bool(keys & Qt.KeyboardModifier.ShiftModifier), bool(keys & Qt.KeyboardModifier.AltModifier))
            self.update()
        elif target and target[0] == "shape":
            self.setCursor(self.shapes.cursor(target, event.position()))
        elif self._base is not None:
            self._move(event.position())
        elif target and target[0] == "overlay":
            inside = self._edges(target).containsPoint(event.position(), Qt.FillRule.WindingFill)
            self.setCursor(Qt.CursorShape.SizeFDiagCursor if self._near_corner(target, event.position()) else Qt.CursorShape.OpenHandCursor if inside else Qt.CursorShape.ArrowCursor)
        else:
            self.setCursor(Qt.CursorShape.OpenHandCursor)

    def wheelEvent(self, event):
        """Closer or farther, for what has a size."""
        target = self.target()
        if target and target[0] == "camera":
            self._put(target, {"z": round(min(12.0, max(-10.0, target[1].settings.z + event.angleDelta().y() / 1200)), 3)}, "camera forward")
            event.accept()
        elif target and target[0] in (*POINTS, "shape") and (name := self._sized(target)):
            now = getattr(target[1].settings, name)
            self._put(target, {name: round(min(20.0, max(0.05, now * 1.0008 ** event.angleDelta().y())), 3)}, WHEELS.get(target[0], "zoom"))
            event.accept()
        else:
            super().wheelEvent(event)

    @staticmethod
    def _sized(target) -> str:
        if target[0] == "null":
            return "size"
        kind = target[1].kind if target[0] == "box" and target[1].kind != "effect" else getattr(target[1].settings, "kind", "")
        return "zoom" if kind in ("merge", "transform", "shape") else ""

    def mouseDoubleClickEvent(self, event):
        if self.draws_new:
            self.shapes.draw_double()
            return self.update()
        target = self.target()
        if target and target[0] == "shape":
            self.shapes.double(target, event.position()) or self.mousePressEvent(event)
            return self.update()
        if target and target[0] == "overlay" and self._edges(target).containsPoint(event.position(), Qt.FillRule.WindingFill):
            self._base = None
            self._do.file_wanted.emit([target[1].id])

    def mouseReleaseEvent(self, _event):
        if self.draws_new:
            self.shapes.draw_release()
            return self.update()
        self._base = None
        self.shapes.release()
        self.setCursor(Qt.CursorShape.OpenHandCursor)
        self.refresh()

    def event(self, event):
        if event.type() == QEvent.Type.ShortcutOverride and self.draws_new and event.key() in (*ENDS, *BACK, Qt.Key.Key_Escape):
            event.accept()  # these keys are for the new shape, and not for the timeline
            return True
        return super().event(event)

    def keyPressEvent(self, event):
        if not self.draws_new:
            return super().keyPressEvent(event)
        if event.key() == Qt.Key.Key_Escape:
            self._do.draw("")
        elif event.key() in ENDS:
            self.shapes.finish(False)
        elif event.key() in BACK:
            self.shapes.back()
        else:
            return super().keyPressEvent(event)
        self.update()

    def _move(self, to: QPointF) -> None:
        target, box = self.target(), self.picture()
        if target is None or box.isEmpty():
            return
        shift = to - self._from
        kind, layer, clip = target
        if kind == "overlay":
            if self._size:
                middle = self.to_screen(target, *self._was)
                middle = (box.left() + middle[0] * box.width(), box.top() + middle[1] * box.height())
                share = math.dist((to.x(), to.y()), middle) / max(4.0, math.dist((self._from.x(), self._from.y()), middle))
                self._do.set_layers([layer.id], {"size": round(min(2.0, max(0.08, self._size * share)), 3)}, "size of the overlay")
            else:
                x, y = (min(1.0, max(0.0, was + by)) for was, by in zip(self._was, self._shift(target, to)))
                x, y = (0.5 if abs(v - 0.5) < MIDDLE else round(v, 4) for v in (x, y))
                self._do.set_layers([layer.id], {"x": x, "y": y}, "place of the overlay")
        elif kind == "camera":  # the picture goes along with the mouse, so the camera goes the other way
            s = layer.settings
            slower = max(0.05, 1 - s.z / eye(s.lens)) / s.zoom
            x, y = (min(4.0, max(-3.0, was - by / size * slower)) for was, by, size in zip(self._was, (shift.x(), shift.y()), (box.width(), box.height())))
            self._do.set_layers([layer.id], {"x": round(x, 4), "y": round(y, 4)}, "place of the camera")
        elif kind in POINTS:
            names, zero = self._names(target)
            low, high = (-1.0, 2.0) if zero or kind == "null" else (0.0, 1.0)
            x, y = (min(high, max(low, was + by)) for was, by in zip(self._was, self._shift(target, to)))
            if zero or kind == "null":
                x, y = (0.5 if abs(v - 0.5) < MIDDLE else v for v in (x, y))
            self._put(target, dict(zip(names, (round(x - zero, 3), round(y - zero, 3)))), "zoom focus" if kind == "zoom" else "place of the box" if kind == "box" else "place of the null" if kind == "null" else "place of the effect")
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
        target, box = None if self.draws_new else self.target(), self.picture()
        if target is None and not self.draws_new or box.isEmpty():
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        color, dark = QColor(theme.TRACKS["fx" if target is None or target[0] in ("effect", "box", "shape") else "room" if target[0] in ("null", "camera") else "effects"][0]), QColor(0, 0, 0, 170)
        if target is None or target[0] == "shape":
            text = self.shapes.paint_new(painter, color) if target is None else self.shapes.paint(painter, target, color, self._base is not None)
        elif target[0] in POINTS:
            point = self._point()
            for pen in (QPen(dark, 5), QPen(color, 2)):
                painter.setPen(pen)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                painter.drawRect(QRectF(point.x() - 14, point.y() - 14, 28, 28)) if target[0] == "null" else painter.drawEllipse(point, 15, 15)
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
            text = "Drag to move the camera. The mouse wheel goes forward and back" if target[0] == "camera" else "Drag the picture to move it"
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
