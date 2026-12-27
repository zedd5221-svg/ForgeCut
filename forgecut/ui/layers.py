"""The Layers panel: everything that lies over the video and everything that is heard, as one stack.

The top row is in front. Rows can be dragged up and down, and mixed with the picture below them. `plan/stack.py`
has the rules, and `Commands.restack` moves a layer.
"""

from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QKeyEvent, QPainter, QPen
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QMenu, QScrollArea, QStackedWidget, QToolTip, QVBoxLayout, QWidget

from ..fx.blend import NAMES as BLENDS
from ..plan.curves import settled
from ..plan.describe import layer_text
from ..plan.marks import Target, time_at
from ..plan.schema import TRACK_OF, EditPlan, LayerEdit
from ..plan.stack import can_move, order_of
from ..plan.timing import span
from ..project.model import MediaItem
from . import theme
from .commands import Commands
from .fields import diamond
from .icons import icon
from .timeline import fill_camera, fill_follow
from .widgets import MEDIA_TYPE, Button, OneLine, Panel, dragged, label

ROW, HEAD = 30, 24  # pixels
ICONS = {"subtitles": "words", "voice": "sound", "effect": "fx", "overlay": "picture", "graphic": "graphic", "color": "color", "bars": "bars", "music": "music", "sound": "sound", "cleanup": "sliders", "null": "null", "camera": "camera"}
SOLID = {"effect": "opacity", "overlay": "opacity", "color": "intensity", "music": "volume", "sound": "volume"}  # what the slider of a row changes
MOST = {"volume": 2.0}  # the right end of that slider
SLIDER, BLEND = 74, 86  # pixels wide


@dataclass(frozen=True)
class Row:
    kind: str  # "title", "layer", or "video", "voice" and "subtitles", which always stay in their place
    name: str
    track: str = ""
    layer: LayerEdit | None = None
    start: float = 0.0
    end: float = 0.0

    @property
    def high(self) -> int:
        return HEAD if self.kind == "title" else ROW


def rows_of(commands: Commands, now: float | None = None) -> list[Row]:
    """From the front to the back. With `now`, only what is there then."""
    plan, order = commands.plan, commands.order
    names = {i: m.path.name for i, m in commands.media().items()}
    there = [(l, at) for l in plan.layers if (at := span(l, order)) and (now is None or at[0] - 1e-6 <= now < at[1])]
    stack = sorted([(order_of(l, *at), l, at) for l, at in there if can_move(l)], key=lambda one: one[0], reverse=True)
    lines = sum(1 for l, _ in there if l.type == "caption")
    nulls, rows = dict(commands.nulls()), []
    looks = sorted([(l.type, at[0], l, at) for l, at in there if l.type in ("null", "camera")], key=lambda one: one[:2])
    if looks:
        rows = [Row("title", "Camera and nulls. They move what is below")]
        rows += [Row("layer", _tied(layer_text(l, names), l, nulls), TRACK_OF[l.type], l, *at) for _, _, l, at in looks]
    rows.append(Row("title", "Picture. The top one is in front"))
    if lines:
        rows.append(Row("subtitles", "Subtitles" if now is None else "Subtitle", "subtitles", None, 0.0, order.length))
    rows += [Row("layer", f"Colors: {layer_text(l, names).lower()}" if l.type == "color" else _tied(layer_text(l, names), l, nulls), TRACK_OF[l.type], l, *at) for _, l, at in stack]
    rows.append(Row("video", "The video", "video", None, 0.0, order.length))
    heard = sorted([(("music", "sound", "cleanup").index(l.type), at[0], l, at) for l, at in there if l.type in ("music", "sound", "cleanup")], key=lambda one: one[:2])
    rows.append(Row("title", "Sound. Everything is heard together"))
    rows += [Row("layer", layer_text(l, names), TRACK_OF[l.type], l, *at) for _, _, l, at in heard]
    return [*rows, Row("voice", "The sound of the clips", "voice", None, 0.0, order.length)]


def _tied(name: str, layer: LayerEdit, nulls: dict[str, str]) -> str:
    return f"{name}  ↳ {nulls[layer.follows.id]}" if layer.follows and layer.follows.id in nulls else name


class Stack(QWidget):
    """The painted rows."""

    seek = Signal(float)

    def __init__(self, commands: Commands):
        super().__init__()
        self._do = commands
        self.rows: list[Row] = []
        self._length, self._now = 1.0, 0.0
        self._over: tuple[int, str] | None = None
        self._drag: tuple[int, float, float] | None = None  # the row, where it was taken, where the mouse is
        self._slide: tuple[str, str] | None = None  # the layer and the setting of a slider that is held
        self._first = 0  # where a selection with Shift starts
        self.setMouseTracking(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setAccessibleName("Stack of all layers")
        self.setMinimumWidth(420)

    def show_rows(self, rows: list[Row], length: float, now: float) -> None:
        if self._drag is None:
            self.rows = rows
        self._length, self._now = max(0.1, length), now
        self.setFixedHeight(sum(r.high for r in self.rows) + 8)
        self.update()

    def set_now(self, now: float) -> None:
        self._now = now
        self.update()

    # Places

    def box(self, number: int) -> QRectF:
        top = sum(r.high for r in self.rows[:number])
        return QRectF(0, top, self.width(), self.rows[number].high)

    def part(self, number: int, name: str) -> QRectF:
        """eye, lock, icon, name, time, blend, solid"""
        box, row = self.box(number), self.rows[number]
        right = box.right() - 6 - SLIDER
        time = max(90.0, (box.width() - 300) * 0.5)
        lefts = {"eye": (4, 24), "lock": (28, 24), "icon": (56, 20)}
        if name in lefts:
            left, wide = lefts[name]
            return QRectF(left, box.top(), wide, box.height())
        if name == "solid":
            return QRectF(right, box.top(), SLIDER, box.height())
        blend = QRectF(right - BLEND - 8, box.top(), BLEND, box.height())
        if name == "blend":
            return blend
        where = QRectF(blend.left() - time - 10, box.top(), time, box.height())
        return where if name == "time" else QRectF(80, box.top(), max(10.0, where.left() - 88), box.height())

    def _at(self, spot: QPointF) -> tuple[int, str] | None:
        for number, row in enumerate(self.rows):
            if self.box(number).contains(spot):
                if row.kind == "title":
                    return None
                parts = ("eye", "lock", "blend", "solid", "time") if row.kind == "layer" else ("time",)
                return number, next((p for p in parts if self.part(number, p).contains(spot) and self._has(row, p)), "row")
        return None

    @staticmethod
    def _has(row: Row, part: str) -> bool:
        return part not in ("blend", "solid") or row.layer.type in (("effect", "overlay") if part == "blend" else SOLID)

    # The mouse

    def mousePressEvent(self, event):
        found = self._at(event.position())
        self.setFocus()
        if found is None:
            return
        number, part = found
        row = self.rows[number]
        if row.kind == "subtitles":
            self._do.editor.select([])
        if row.kind != "layer":
            if part == "time":
                self._seek(number, event.position().x())
            return
        layer = row.layer
        if event.button() == Qt.MouseButton.RightButton:
            if layer.id not in self._do.editor.selected:
                self._pick(number)
        elif event.button() != Qt.MouseButton.LeftButton:
            return
        elif part == "eye":
            self._do.turn([layer.id], not layer.enabled)
        elif part == "lock":
            self._do.lock([layer.id], not layer.locked)
        elif part == "blend":
            self._pick(number)
            self._blend_menu([layer.id], layer.settings.blend).exec(self.mapToGlobal(self.part(number, "blend").bottomLeft().toPoint()))
        elif part == "solid":
            self._pick(number)
            self._slide = layer.id, SOLID[layer.type]
            self._slid(number, event.position().x())
        elif event.modifiers() & Qt.KeyboardModifier.ControlModifier:
            self._do.editor.select(self._do.editor.selected ^ {layer.id})
        elif event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            low, high = sorted((min(self._first, len(self.rows) - 1), number))
            self._do.editor.select([r.layer.id for r in self.rows[low : high + 1] if r.layer])
        else:
            if part == "time":
                self._seek(number, event.position().x())
            if self._do.editor.selected != {layer.id}:
                self._pick(number)
            if can_move(layer) and part != "time":
                self._drag = number, event.position().y(), event.position().y()

    def _pick(self, number: int) -> None:
        self._first = number
        self._do.editor.select([self.rows[number].layer.id])

    def _seek(self, number: int, x: float) -> None:
        box = self.part(number, "time")
        self.seek.emit(min(1.0, max(0.0, (x - box.left()) / box.width())) * self._length)

    def _slid(self, number: int, x: float) -> None:
        box, name = self.part(number, "solid").adjusted(4, 0, -4, 0), self._slide[1]
        value = round(min(1.0, max(0.0, (x - box.left()) / box.width())) * MOST.get(name, 1.0), 2)
        if name == "volume" and abs(value - 1) < 0.05:
            value = 1.0
        least = 0.05 if self.rows[number].layer.type == "overlay" else 0.0
        self._do.set_layers([self._slide[0]], {name: max(least, value)}, "volume" if name == "volume" else "how solid")

    def mouseMoveEvent(self, event):
        spot = event.position()
        if self._slide:
            number = next((n for n, r in enumerate(self.rows) if r.layer and r.layer.id == self._slide[0]), None)
            if number is not None:
                self._slid(number, spot.x())
            return
        if self._drag:
            self._drag = *self._drag[:2], spot.y()
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
            self.update()
            return
        over = self._at(spot)
        if over != self._over:
            self._over = over
            can = over and self.rows[over[0]].kind == "layer"
            self.setCursor(Qt.CursorShape.PointingHandCursor if can else Qt.CursorShape.ArrowCursor)
            self.update()

    def mouseReleaseEvent(self, _event):
        self._slide = None
        if self._drag:
            number, start, end = self._drag
            to = self._gap(end) if abs(end - start) > 6 else None
            self._drag = None
            self.setCursor(Qt.CursorShape.ArrowCursor)
            if to is not None and to not in (number, number + 1):
                self.move_to(number, to)
            self.update()

    def leaveEvent(self, _event):
        self._over = None
        self.update()

    def _gap(self, y: float) -> int:
        """Before which row the dragged one would go. Only between those that can move."""
        can = [n for n, r in enumerate(self.rows) if r.layer and can_move(r.layer)]
        gaps = [(abs(self.box(n).top() - y), n) for n in can] + [(abs(self.box(can[-1]).bottom() - y), can[-1] + 1)]
        return min(gaps)[1]

    def move_to(self, number: int, to: int) -> None:
        """This row before the row `to`. Rows that are not shown now keep their place."""
        order = self._do.order
        layer = self.rows[number].layer
        there = [(order_of(l, *at), l.id) for l in self._do.plan.layers if can_move(l) and (at := span(l, order))]
        lowest_first = [i for _, i in sorted(there, key=lambda one: one[0])]
        lowest_first.remove(layer.id)
        above = self.rows[to - 1].layer if to and self.rows[to - 1].layer else None
        below = self.rows[to].layer if to < len(self.rows) else None
        if below is not None and can_move(below) and below.id != layer.id:
            lowest_first.insert(lowest_first.index(below.id) + 1, layer.id)
        elif above is not None and above.id != layer.id:
            lowest_first.insert(lowest_first.index(above.id), layer.id)
        else:
            return
        self._do.restack(layer.id, lowest_first)

    def step(self, way: int) -> None:
        """The selected layer one place up (-1) or down (1)."""
        numbers = [n for n, r in enumerate(self.rows) if r.layer and r.layer.id in self._do.editor.selected]
        if len(numbers) != 1 or not can_move(self.rows[numbers[0]].layer):
            return
        number = numbers[0]
        there = number + way
        if 0 <= there < len(self.rows) and self.rows[there].layer and can_move(self.rows[there].layer):
            self.move_to(number, there if way < 0 else there + 1)

    def to_end(self, front: bool) -> None:
        numbers = [n for n, r in enumerate(self.rows) if r.layer and r.layer.id in self._do.editor.selected]
        can = [n for n, r in enumerate(self.rows) if r.layer and can_move(r.layer)]
        if len(numbers) == 1 and numbers[0] in can:
            to = can[0] if front else can[-1] + 1
            if to not in (numbers[0], numbers[0] + 1):
                self.move_to(numbers[0], to)

    def event(self, event):
        if event.type() == event.Type.ShortcutOverride and event.key() in (Qt.Key.Key_Up, Qt.Key.Key_Down):
            event.accept()  # or it would move the playhead
            return True
        if event.type() == event.Type.ToolTip:
            found = self._at(QPointF(event.pos()))
            QToolTip.showText(event.globalPos(), self._tip(*found), self) if found else QToolTip.hideText()
            return True
        return super().event(event)

    def _tip(self, number: int, part: str) -> str:
        row = self.rows[number]
        if row.kind != "layer":
            return {"subtitles": "The subtitles are always in front", "video": "The clips of the timeline. Everything else lies on them"}.get(row.kind, "Set its volume in the Inspector of a clip")
        return {
            "eye": "Turn it off" if row.layer.enabled else "Turn it on", "lock": "Unlock it" if row.layer.locked else "Lock it: the AI and Auto Edit never change it",
            "blend": "How it lies on the picture below", "solid": "Volume" if SOLID.get(row.layer.type) == "volume" else "How solid it is", "time": "When it is there. Click to go there",
        }.get(part, f"{row.name}. {'Drag it up or down to change what is in front' if can_move(row.layer) else ''}")  # fmt: skip

    def keyPressEvent(self, event: QKeyEvent):
        way = {Qt.Key.Key_Up: -1, Qt.Key.Key_Down: 1}.get(event.key())
        if way and event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.AltModifier):
            self.step(way)
        elif way:
            layers = [n for n, r in enumerate(self.rows) if r.layer]
            now = [n for n in layers if self.rows[n].layer.id in self._do.editor.selected]
            if layers:
                to = layers[0] if not now else layers[max(0, min(len(layers) - 1, layers.index(now[0] if way < 0 else now[-1]) + way))]
                self._pick(to)
        else:
            super().keyPressEvent(event)

    def contextMenuEvent(self, event):
        ids = [r.layer.id for r in self.rows if r.layer and r.layer.id in self._do.editor.selected]
        if ids:
            self.menu_for(ids).exec(event.globalPos())

    def menu_for(self, ids: list[str]) -> QMenu:
        menu, layers = QMenu(self), self._do.edits(ids)
        first = layers[0]
        menu.addAction(icon("eye_off" if first.enabled else "eye", theme.MUTED), "Turn off" if first.enabled else "Turn on", lambda: self._do.turn(ids, not first.enabled))
        menu.addAction(icon("unlock" if first.locked else "lock", theme.MUTED), "Unlock" if first.locked else "Lock", lambda: self._do.lock(ids, not first.locked))
        if len(ids) == 1 and can_move(first):
            menu.addSeparator()
            for text, what in (("All the way to the front", lambda: self.to_end(True)), ("One up (Ctrl+Up)", lambda: self.step(-1)), ("One down (Ctrl+Down)", lambda: self.step(1)), ("All the way to the back", lambda: self.to_end(False))):
                menu.addAction(text, what)
        mixes = [l for l in layers if l.type in ("effect", "overlay")]
        if mixes:
            menu.addSeparator()
            more = self._blend_menu([l.id for l in mixes], mixes[0].settings.blend)
            more.setTitle("Blend mode")
            menu.addMenu(more)
        if tied := self._do.can_follow(ids):
            menu.addSeparator()
            fill_follow(menu.addMenu(icon("link", theme.MUTED), "Follow"), self._do, tied)
        if any(l.type == "effect" for l in layers):
            if len(layers) == 1 and first.settings.comp:
                menu.addAction(icon("fusion", theme.MUTED), "Open its boxes", self._do.open_fusion.emit)
            else:
                menu.addAction(icon("fusion", theme.MUTED), "Combine in Fusion", lambda: self._do.combine(ids))
        menu.addSeparator()
        menu.addAction(icon("trash", theme.MUTED), "Delete", self._do.delete)
        return menu

    def _blend_menu(self, ids: list[str], now: str) -> QMenu:
        menu = QMenu(self)
        for blend, name in BLENDS.items():
            action = menu.addAction(name, lambda b=blend: self._do.set_layers(ids, {"blend": b}, "blend mode"))
            action.setCheckable(True)
            action.setChecked(blend == now)
        return menu

    # Painting

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        font = self.font()
        font.setPixelSize(theme.SMALL)
        painter.setFont(font)
        for number, row in enumerate(self.rows):
            box = self.box(number)
            if box.intersects(QRectF(event.rect())):
                self._paint_title(painter, row, box) if row.kind == "title" else self._paint_row(painter, number, row, box)
        if self._drag and abs(self._drag[2] - self._drag[1]) > 6:
            number, _, y = self._drag
            to = self._gap(y)
            line = self.box(to).top() if to < len(self.rows) else self.box(to - 1).bottom()
            painter.setPen(QPen(QColor(theme.ACCENT), 2))
            painter.drawLine(QPointF(4, line), QPointF(self.width() - 4, line))
            painter.setOpacity(0.75)
            painter.translate(0, y - self._drag[1])
            self._paint_row(painter, number, self.rows[number], self.box(number))

    def _paint_title(self, painter: QPainter, row: Row, box: QRectF) -> None:
        painter.setPen(QColor(theme.MUTED))
        painter.drawText(box.adjusted(8, 0, 0, 0), Qt.AlignmentFlag.AlignVCenter, row.name)

    def _paint_row(self, painter: QPainter, number: int, row: Row, box: QRectF) -> None:
        bright, dark = theme.TRACKS[row.track]
        layer, over = row.layer, self._over[1] if self._over and self._over[0] == number else ""
        chosen, off = layer is not None and layer.id in self._do.editor.selected, layer is not None and not layer.enabled
        painter.setPen(QPen(QColor(theme.ACCENT), 1) if chosen else Qt.PenStyle.NoPen)
        painter.setBrush(QColor(theme.ACCENT_SOFT if chosen else theme.HOVER if over else theme.RAISED if layer else theme.PANEL))
        painter.drawRoundedRect(box.adjusted(2.5, 1.5, -2.5, -1.5), 5, 5)
        if layer:
            self._sign(painter, "eye_off" if off else "eye", self.part(number, "eye"), theme.TEXT if over == "eye" or off else theme.MUTED)
            if layer.locked or over in ("lock", "row"):
                self._sign(painter, "lock" if layer.locked else "unlock", self.part(number, "lock"), theme.TEXT if over == "lock" else theme.MUTED)
        kind = "fusion" if layer and layer.type == "effect" and layer.settings.comp else "shape" if layer and layer.type == "effect" and layer.settings.kind == "shape" else ICONS.get(layer.type if layer else row.kind, "film")
        self._sign(painter, kind, self.part(number, "icon"), bright)
        name = self.part(number, "name")
        painter.setPen(QColor(theme.DISABLED if off else theme.TEXT))
        painter.drawText(name, Qt.AlignmentFlag.AlignVCenter, painter.fontMetrics().elidedText(row.name, Qt.TextElideMode.ElideRight, int(name.width())))
        self._paint_time(painter, number, row, QColor(bright), QColor(dark), off)
        if layer and self._has(row, "blend"):
            self._paint_blend(painter, self.part(number, "blend"), layer.settings.blend, over == "blend", off)
        if layer and self._has(row, "solid"):
            self._paint_solid(painter, self.part(number, "solid"), layer, QColor(bright), off)

    def _sign(self, painter: QPainter, name: str, box: QRectF, color: str) -> None:
        picture = icon(name, color).pixmap(QSize(16, 16), self.devicePixelRatioF())
        painter.drawPixmap(QPointF(box.center().x() - 8, box.center().y() - 8), picture)

    def _paint_time(self, painter: QPainter, number: int, row: Row, bright: QColor, dark: QColor, off: bool) -> None:
        box = self.part(number, "time")
        track = QRectF(box.left(), box.center().y() - 5, box.width(), 10)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(theme.STAGE))
        painter.drawRoundedRect(track, 3, 3)
        a, b = (track.left() + min(1.0, max(0.0, t / self._length)) * track.width() for t in (row.start, row.end))
        painter.setBrush(dark if off else bright)
        painter.drawRoundedRect(QRectF(a, track.top() + 1.5, max(3.0, b - a), 7), 2.5, 2.5)
        if row.layer and any(len(c.marks) > 1 for c in getattr(row.layer.settings, "curves", ())):
            diamond(painter, min(track.right() - 5, max(a, 0) + 7), track.center().y(), 3.4, QColor(theme.STAGE), QColor(theme.TEXT))
        x = track.left() + min(1.0, max(0.0, self._now / self._length)) * track.width()
        painter.setPen(QPen(QColor(theme.TEXT), 1.2))
        painter.drawLine(QPointF(x, box.top() + 5), QPointF(x, box.bottom() - 5))

    def _paint_blend(self, painter: QPainter, box: QRectF, blend: str, hot: bool, off: bool) -> None:
        inside = box.adjusted(0, 5, 0, -5)
        painter.setPen(QColor(theme.BORDER_STRONG if hot else theme.BORDER))
        painter.setBrush(QColor(theme.PANEL))
        painter.drawRoundedRect(inside, 4, 4)
        painter.setPen(QColor(theme.DISABLED if off else theme.MUTED if blend == "normal" else theme.TEXT))
        painter.drawText(inside.adjusted(7, 0, -16, 0), Qt.AlignmentFlag.AlignVCenter, painter.fontMetrics().elidedText(BLENDS[blend], Qt.TextElideMode.ElideRight, int(inside.width() - 22)))
        x, y = inside.right() - 10, inside.center().y()
        painter.setPen(QPen(QColor(theme.MUTED), 1.4))
        painter.drawPolyline([QPointF(x - 3, y - 1.5), QPointF(x, y + 1.5), QPointF(x + 3, y - 1.5)])

    def _paint_solid(self, painter: QPainter, box: QRectF, layer: LayerEdit, bright: QColor, off: bool) -> None:
        name, plan = SOLID[layer.type], self._do.plan
        settings = layer.settings
        if getattr(settings, "curves", ()):
            at = time_at(plan, Target(layer.id), self._now, self._do.order)
            settings = settled(settings, at) if at is not None else settings
        value = float(getattr(settings, name))
        inside = box.adjusted(0, 6, 0, -6)
        painter.setPen(QColor(theme.BORDER))
        painter.setBrush(QColor(theme.STAGE))
        painter.drawRoundedRect(inside, 4, 4)
        color = QColor(bright)
        color.setAlpha(60 if off else 110)
        share = min(1.0, value / MOST.get(name, 1.0))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(color)
        painter.drawRoundedRect(QRectF(inside.left() + 1, inside.top() + 1, max(2.0, (inside.width() - 2) * share), inside.height() - 2), 3, 3)
        painter.setPen(QColor(theme.DISABLED if off else theme.TEXT))
        painter.drawText(inside, Qt.AlignmentFlag.AlignCenter, f"{value:.0%}".replace("%", " %"))


class LayersPanel(Panel):
    files_dropped = Signal(list)
    seek = Signal(float)

    def __init__(self, commands: Commands, media: Callable[[], dict[str, MediaItem]], fill_add: Callable[[QMenu], None]):
        super().__init__()
        self._do = commands
        self.setAcceptDrops(True)
        self.stack = Stack(commands)
        self.stack.seek.connect(self.seek)
        tools = QWidget()
        row = QHBoxLayout(tools)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        self.add_menu = QMenu(self)
        self.add_menu.aboutToShow.connect(lambda: fill_add(self.add_menu))
        self.add = Button("Add", "add", tip="Another layer at the playhead: an effect, a shape, a Fusion effect, a picture, music or a sound")
        self.add.setMenu(self.add_menu)
        row.addWidget(self.add)
        self.up, self.down = Button(icon_name="up", tip="One up, more to the front (Ctrl+Up)"), Button(icon_name="down", tip="One down, more to the back (Ctrl+Down)")
        self.up.clicked.connect(lambda: self.stack.step(-1))
        self.down.clicked.connect(lambda: self.stack.step(1))
        self.null = Button(icon_name="null", tip="A null for the selected layers: they move, grow and turn together with it")
        self.null.clicked.connect(lambda: commands.add_null())
        self.camera = Button(icon_name="camera", tip="A camera at the playhead that looks at all layers")
        self.camera_menu = QMenu(self)
        fill_camera(self.camera_menu, commands)
        self.camera.setMenu(self.camera_menu)
        self.fuse = Button(icon_name="fusion", tip="Combine the selected effects into one Fusion effect")
        self.fuse.clicked.connect(lambda: commands.combine(commands.editor.selected))
        self.trash = Button(icon_name="trash", tip="Delete (Del)")
        self.trash.clicked.connect(commands.delete)
        for button in (self.up, self.down, self.null, self.camera, self.fuse, self.trash):
            row.addWidget(button)
        self.facts = OneLine("muted")
        row.addSpacing(6)
        row.addWidget(self.facts, 1)
        self._quiet = QTimer(self, singleShot=True, interval=7000)
        self._quiet.timeout.connect(self.refresh)
        self.views = QButtonGroup(self)
        for number, (text, tip) in enumerate((("All", "Every layer of the video"), ("At the playhead", "Only what is there at this moment"))):
            button = Button(text, tip=tip)
            button.setCheckable(True)
            button.setProperty("segment", True)
            self.views.addButton(button, number)
            row.addWidget(button)
        self.views.button(0).setChecked(True)
        self.views.idClicked.connect(lambda _: self.refresh())
        scroll = QScrollArea(widgetResizable=True)
        scroll.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        holder = QWidget()
        inside = QVBoxLayout(holder)
        inside.setContentsMargins(0, 0, 0, 0)
        inside.addWidget(self.stack)
        inside.addStretch()
        scroll.setWidget(holder)
        self._scroll = scroll
        filled = QWidget()
        column = QVBoxLayout(filled)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        column.addWidget(tools)
        column.addWidget(scroll, 1)
        none = QWidget()
        middle = QVBoxLayout(none)
        middle.addStretch()
        for text, name in (("No layers yet", "emptyTitle"), ("Put a video on the timeline first. Then everything that lies over it is here.", "emptyText")):
            part = label(text, name, wrap=True)
            part.setAlignment(Qt.AlignmentFlag.AlignCenter)
            middle.addWidget(part)
        middle.addStretch()
        self.pages = QStackedWidget()
        self.pages.addWidget(none)
        self.pages.addWidget(filled)
        self.body.setContentsMargins(10, 6, 10, 8)
        self.body.addWidget(self.pages)

    @property
    def _only_now(self) -> bool:
        return self.views.checkedId() == 1

    def refresh(self) -> None:
        """The plan or the selection changed."""
        if not self.isVisible():
            return
        do = self._do
        rows = rows_of(do, do.playhead if self._only_now else None) if do.plan.video else []
        self.pages.setCurrentIndex(1 if rows else 0)
        self.stack.show_rows(rows, do.order.length, do.playhead)
        layers = do.edits(do.editor.selected)
        moves = len(layers) == 1 and layers[0].type != "clip" and layers[0].type != "cut" and can_move(layers[0])
        self.up.setEnabled(moves)
        self.down.setEnabled(moves)
        self.fuse.setEnabled(any(l.type == "effect" for l in layers))
        self.trash.setEnabled(any(l.type not in ("clip", "cut") for l in layers))
        count = sum(1 for r in rows if r.layer)
        if not self._quiet.isActive():
            self.facts.setText("Drag a row up or down. The top one is in front." if count > 1 else "One layer" if count else "Nothing lies over the video here.")
        chosen = next((n for n, r in enumerate(rows) if r.layer and r.layer.id in do.editor.selected), None)
        if chosen is not None:
            box = self.stack.box(chosen)
            self._scroll.ensureVisible(0, int(box.center().y()), 0, ROW)

    def say(self, text: str) -> None:
        """For some seconds."""
        self.facts.setText(text)
        self._quiet.start()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()

    def set_playhead(self) -> None:
        if not self.isVisible():
            return
        if self._only_now:
            rows = rows_of(self._do, self._do.playhead)
            if [r.layer.id if r.layer else r.kind for r in rows] != [r.layer.id if r.layer else r.kind for r in self.stack.rows]:
                self.stack.show_rows(rows, self._do.order.length, self._do.playhead)
        self.stack.set_now(self._do.playhead)

    def dragEnterEvent(self, event):
        if event.mimeData().hasFormat(MEDIA_TYPE):
            event.acceptProposedAction()

    def dropEvent(self, event):
        event.acceptProposedAction()
        self.files_dropped.emit(dragged(event))
