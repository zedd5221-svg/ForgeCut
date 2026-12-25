"""What can be dragged on the preview: the point a zoom goes to, and the part of the picture in the frame."""

from collections.abc import Callable

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QWidget

from ..plan.effects import frame_at, frame_of
from ..plan.schema import EditPlan
from ..plan.timing import Arrangement, Placed, span
from ..render.geometry import Shot
from . import theme
from .commands import Commands
from .preview import Screen

HOLD = 26  # pixels around the point


class Handles(QWidget):
    """Lies over the screen. It is only there while something can be dragged, so it never blocks a click."""

    def __init__(self, screen: Screen, commands: Commands, showing: Callable[[], bool]):
        """`showing` is whether the edit is on the screen, and not a file or another version."""
        super().__init__(screen)
        self._screen, self._do, self._showing = screen, commands, showing
        self._base: EditPlan | None = None  # from before the drag
        self._from = QPointF()
        self._was = (0.5, 0.5)
        self.at = 0.0  # the playhead
        self.setMouseTracking(True)
        self.setAccessibleName("Drag the zoom or the picture")
        screen.resized.connect(self.refresh)
        commands.editor.selection_changed.connect(self.refresh)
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
        """The zoom that is selected, or else the framing of the selected clip. Only when it is on the screen now."""
        do, order = self._do, Arrangement(self._do.plan)
        if do.plan.tracks.effects.locked or not order.clips:
            return None
        chosen, now = do.edits(do.editor.selected), order.clip_at(self.at)
        if len(chosen) != 1:
            return None
        edit = chosen[0]
        if edit.type == "zoom" and edit.enabled and (there := span(edit, order)) and there[0] - 0.05 <= self.at <= there[1] + 0.05:
            return "zoom", edit, now
        if edit.type in ("clip", "reframe") and now.id == (edit.id if edit.type == "clip" else edit.clip_id):
            frame = frame_of(do.plan, now.id)
            return ("frame", frame, now) if frame and frame.enabled else None
        return None

    def _picture(self) -> QRectF:
        return QRectF(self._screen.video_rect())

    def _point(self) -> QPointF | None:
        """Of the zoom, on this widget."""
        target, box = self.target(), self._picture()
        if target is None or target[0] != "zoom" or box.isEmpty():
            return None
        s = target[1].settings
        return QPointF(box.left() + s.focus_x * box.width(), box.top() + s.focus_y * box.height())

    # Dragging

    def mousePressEvent(self, event):
        target = self.target()
        if event.button() != Qt.MouseButton.LeftButton or target is None:
            return
        self._base, self._from = self._do.plan, event.position()
        if target[0] == "zoom":
            self._was = (target[1].settings.focus_x, target[1].settings.focus_y)
            if (point := self._point()) and (event.position() - point).manhattanLength() > HOLD:
                self._from = point  # a click anywhere brings the point there
                self._move(event.position())
        else:
            self._was = frame_at(self._do.plan, target[2].id, target[2].to_source(self.at))
        self.setCursor(Qt.CursorShape.ClosedHandCursor)

    def mouseMoveEvent(self, event):
        if self._base is not None:
            self._move(event.position())
        else:
            self.setCursor(Qt.CursorShape.OpenHandCursor)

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
        if kind == "zoom":
            x, y = (min(1.0, max(0.0, was + by / size)) for was, by, size in zip(self._was, (shift.x(), shift.y()), (box.width(), box.height())))
            self._do.set_layers([layer.id], {"focus_x": round(x, 3), "focus_y": round(y, 3)}, "zoom focus")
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
        color, dark = QColor(theme.TRACKS["effects"][0]), QColor(0, 0, 0, 170)
        if target[0] == "zoom":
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
            text = "Drag to where it zooms"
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
