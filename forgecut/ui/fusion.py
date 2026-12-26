"""The Fusion panel: the user builds an effect from boxes with lines between them.

The canvas paints everything itself. `fusion/editing.py` makes the changes, and `Commands` puts them in the plan.
Every box shows a small picture of what comes out of it at the playhead, made in a thread by `Small`.
"""

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass

import cv2
import numpy as np
from PySide6.QtCore import QObject, QPointF, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QImage, QKeyEvent, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLineEdit, QListWidget, QListWidgetItem, QMenu, QStackedWidget, QToolTip, QVBoxLayout, QWidget

from ..fusion.draw import pieces, wanted
from ..fusion.editing import HIGH, UNDER, WIDE, doubled, joined, moved, parted, tidy
from ..fusion.kinds import BOXES, PORT_NAMES, title
from ..fusion.ready import ready, settings_of
from ..fx.draw import Struck
from ..fx.kinds import GROUPS, KINDS
from ..fx.store import own, save_own
from ..graphics.overlays import Overlays
from ..plan.curves import settled
from ..plan.schema import PORTS, Comp, EditPlan, Effect, Link, Node
from ..plan.stack import order_of
from ..plan.timing import Arrangement, span
from ..playback.pictures import Pictures, Scene, _pixels
from ..project.model import MediaItem
from ..render.person import Scissors
from . import theme
from .commands import Commands
from .effects import SaveOwn
from .fields import diamond
from .icons import icon
from .widgets import MEDIA_TYPE, Button, OneLine, Panel, dragged, label

log = logging.getLogger(__name__)
PORT = 5.0  # pixels, half of a port
GRAB = 13.0  # how close to a port the mouse has to be
FILM = 38.0  # the small picture in a box
SMALL = 200  # pixels, the long side in which the small pictures are made
CLOSEST, FARTHEST = 2.0, 0.25
FIND = (Qt.Key.Key_Return, Qt.Key.Key_Enter)
KEYS = (*FIND, Qt.Key.Key_Delete, Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down)


class Finder(QFrame):
    """A small window with a search, to add a box."""

    picked = Signal(str, object)  # its kind, and settings of the user's own or None
    closed = Signal()

    def __init__(self, parent: QWidget):
        super().__init__(parent, Qt.WindowType.Popup)
        self.setObjectName("panel")
        self.setFixedSize(300, 340)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search, such as glow, text or mask")
        self.search.setAccessibleName("Search a box")
        self.search.textChanged.connect(self._filter)
        self.list = QListWidget()
        self.list.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.list.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.list.setIconSize(QSize(18, 18))
        self.list.itemClicked.connect(self._use)
        column = QVBoxLayout(self)
        column.setContentsMargins(8, 8, 8, 8)
        column.setSpacing(6)
        column.addWidget(self.search)
        column.addWidget(self.list, 1)

    def open_at(self, spot, only_picture: bool = False) -> None:
        """`only_picture`: nothing that is just heard."""
        self.list.clear()
        for kind, box in BOXES.items():
            if kind not in ("video", "result") and not (only_picture and kind == "sound"):
                self._add(box.name, box.about, box.icon, theme.TRACKS[box.track][0], kind, None, f"{box.name} {box.about}")
        for preset in own("effect"):
            self._add(preset.name, "My own effect", "star_full", theme.ACCENT, "own", preset.settings, preset.name)
        for known in sorted(KINDS.values(), key=lambda k: (list(GROUPS).index(k.group), k.name)):
            self._add(known.name, f"{GROUPS[known.group]}: {known.about}", "fx", theme.TRACKS["fx"][0], f"effect:{known.id}", None, f"{known.name} {known.about} {known.words} {GROUPS[known.group]}")
        self.search.clear()
        self._filter("")
        self.move(spot)
        self.show()
        self.search.setFocus()

    def _add(self, name: str, about: str, picture: str, color: str, kind: str, settings: dict | None, words: str) -> None:
        item = QListWidgetItem(icon(picture, color), name)
        item.setToolTip(about)
        item.setData(Qt.ItemDataRole.UserRole, (kind, settings, words.lower()))
        self.list.addItem(item)

    def _filter(self, text: str) -> None:
        words, first = text.lower().split(), None
        items = [self.list.item(n) for n in range(self.list.count())]
        for item in items:
            there = all(w in item.data(Qt.ItemDataRole.UserRole)[2] for w in words)
            item.setHidden(not there)
            if there and (first is None or words and item.text().lower().startswith(words[0]) and not first.text().lower().startswith(words[0])):
                first = item
        self.list.setCurrentItem(first)
        if first:
            self.list.scrollToItem(first)

    def keyPressEvent(self, event):
        step = {Qt.Key.Key_Down: 1, Qt.Key.Key_Up: -1}.get(event.key())
        if step:
            seen = [n for n in range(self.list.count()) if not self.list.item(n).isHidden()]
            if seen:
                now = seen.index(self.list.currentRow()) if self.list.currentRow() in seen else 0
                self.list.setCurrentRow(seen[max(0, min(len(seen) - 1, now + step))])
        elif event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if self.list.currentItem() and not self.list.currentItem().isHidden():
                self._use(self.list.currentItem())
        else:
            super().keyPressEvent(event)

    def _use(self, item: QListWidgetItem) -> None:
        kind, settings, _ = item.data(Qt.ItemDataRole.UserRole)
        self.hide()
        self.picked.emit(f"effect:{settings['kind']}" if kind == "own" else kind, settings)

    def hideEvent(self, event):
        super().hideEvent(event)
        self.closed.emit()


@dataclass(frozen=True)
class Wish:
    """What the small pictures should show."""

    plan: EditPlan
    layer_id: str
    out: float


class Small(QObject):
    """Makes the small pictures, always for the last wish."""

    got = Signal(str, object)  # the effect, and by box a QImage

    def __init__(self, scene: Callable[[EditPlan], Scene], parent: QObject):
        super().__init__(parent)
        self._scene, self._wish, self._busy, self._closed = scene, None, False, False
        self._thread: threading.Thread | None = None
        self._lock = threading.Lock()
        self._tools: tuple | None = None

    def ask(self, wish: Wish) -> None:
        scene = self._scene(_below(wish.plan, wish.layer_id))  # made here, because the project belongs to the window
        with self._lock:
            if self._closed:
                return
            self._wish = wish, scene
            if self._busy:
                return
            self._busy = True
        self._thread = threading.Thread(target=self._work, daemon=True, name="fusion")
        self._thread.start()

    def close(self) -> None:
        """The app must not end while pictures are read."""
        with self._lock:
            self._wish, self._closed = None, True
        if self._thread:
            self._thread.join(5)

    def _work(self) -> None:
        pictures, scissors, overlays = Pictures(), Scissors(), None
        try:
            while True:
                with self._lock:
                    if self._wish is None:
                        self._busy = False
                        return
                    (wish, scene), self._wish = self._wish, None
                if overlays is None:
                    overlays = Overlays(scene.media.get, scene.files)
                overlays.media, overlays.files = scene.media.get, scene.files
                try:
                    if made := self._make(wish, scene, pictures, scissors, overlays):
                        self.got.emit(wish.layer_id, made)
                except RuntimeError:  # the window is closed
                    log.info("The small pictures of a Fusion effect came too late")
                    return
                except Exception:
                    log.exception("The small pictures of a Fusion effect could not be made")
        finally:
            pictures.close()
            if overlays:
                overlays.close()

    def _make(self, wish: Wish, scene: Scene, pictures: Pictures, scissors: Scissors, overlays: Overlays) -> dict[str, QImage]:
        layer = next((l for l in wish.plan.layers if l.id == wish.layer_id), None)
        there = span(layer, Arrangement(wish.plan)) if layer else None
        if there is None or not scene.frames:
            return {}
        fps, shape = scene.shape.fps, scene.shape
        out = min(max(wish.out, there[0]), there[1] - 0.5 / fps)
        frame, scale = max(0, min(scene.frames - 1, round(out * fps))), SMALL / max(shape.width, shape.height)
        wide, high = max(2, round(shape.width * scale)), max(2, round(shape.height * scale))
        image = pictures.make(scene, frame, wide, high)
        if image is None:
            return {}
        picture = cv2.cvtColor(_pixels(image), cv2.COLOR_BGRA2BGR)
        at = max(0.0, frame / fps - there[0])
        one = Struck(settled(layer.settings, at), at, there[1] - there[0] - at, id=layer.id, step=1 / fps)
        person = cv2.resize(scissors.cut([picture], frame), (wide, high), interpolation=cv2.INTER_LINEAR) if one.needs_person else None
        films = overlays.films(list(wanted(layer.settings, at, layer.id)), wide, high, fps)
        return {node: _image(p) for node, p in pieces(picture, layer.settings.comp, one, person, films).items()}


def _below(plan: EditPlan, layer_id: str) -> EditPlan:
    """Without this effect, what lies on it, and the subtitles."""
    order = Arrangement(plan)
    mine = next((l for l in plan.layers if l.id == layer_id), None)
    place = order_of(mine, *(span(mine, order) or (0.0, 0.0))) if mine else None
    stacked = {l.id: at for l in plan.layers if l.type in ("effect", "graphic", "overlay", "bars") and (at := span(l, order))}
    return plan.changed(layers=tuple(
        l for l in plan.layers if l.type != "caption" and l.id != layer_id and not (l.id in stacked and place and order_of(l, *stacked[l.id]) > place)
    ))  # fmt: skip


def _image(picture: np.ndarray) -> QImage:
    """The middle of it, as a square."""
    high, wide = picture.shape[:2]
    side = min(high, wide)
    part = picture[(high - side) // 2 : (high - side) // 2 + side, (wide - side) // 2 : (wide - side) // 2 + side]
    part = np.ascontiguousarray(cv2.resize(part, (96, 96), interpolation=cv2.INTER_AREA))
    return QImage(part.tobytes(), 96, 96, 96 * 3, QImage.Format.Format_BGR888).copy()


@dataclass
class Grab:
    """What the mouse holds."""

    kind: str  # "view", "boxes", "line" or "area"
    start: QPointF  # in the window
    at: QPointF  # now, in the window
    source: str = ""  # of a line
    old: Link | None = None  # the line that was taken off
    moved: bool = False


class Canvas(QWidget):
    find = Signal(object, object, object)  # where on the screen, the place on the canvas or None, and a line or a box where it starts
    file_dropped = Signal(list, object)  # ids of files, and the place

    def __init__(self, commands: Commands):
        super().__init__()
        self._do = commands
        self.comp: Comp | None = None
        self.chosen: set[str] = set()
        self.line: Link | None = None  # the one that is selected
        self.films: dict[str, QImage] = {}
        self._layer = ""
        self._zoom, self._left, self._top = 1.0, 0.0, 0.0  # and what is at the upper left corner
        self._grab: Grab | None = None
        self._over: tuple | None = None
        self._fitted = False
        self.setMouseTracking(True)
        self.setAcceptDrops(True)
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setMinimumSize(220, 90)
        self.setAccessibleName("Boxes of the Fusion effect")

    # What is shown

    def show_comp(self, layer_id: str, comp: Comp) -> None:
        if layer_id != self._layer:
            self._layer, self.films, self.chosen, self.line, self._grab, self._fitted = layer_id, {}, set(), None, None, False
        self.comp = comp
        self.chosen &= {n.id for n in comp.nodes}
        if self.line not in comp.links:
            self.line = None
        if not self._fitted:
            self.fit()
        self.update()

    def choose(self, ids: set[str]) -> None:
        self.chosen, self.line = set(ids), None
        if len(ids) == 1:
            self._show_box(next(iter(ids)))
        self.update()

    def fit(self) -> None:
        """Everything is seen, but never larger than normal."""
        if self.comp is None or self.width() < 50:
            return
        left, top = min(n.left for n in self.comp.nodes), min(n.top for n in self.comp.nodes)
        wide, high = max(n.left for n in self.comp.nodes) + WIDE - left, max(n.top for n in self.comp.nodes) + HIGH - top
        self._zoom = max(FARTHEST, min(1.0, (self.width() - 60) / wide, (self.height() - 30) / high))
        self._left = left - (self.width() / self._zoom - wide) / 2
        self._top = top - (self.height() / self._zoom - high) / 2
        self._fitted = self.isVisible()
        self.update()

    def showEvent(self, event):
        super().showEvent(event)
        if not self._fitted:
            self.fit()

    def resizeEvent(self, event):
        super().resizeEvent(event)
        old = event.oldSize()
        if old.isValid() and old.width() > 50:  # the middle stays in the middle
            self._left += (old.width() - self.width()) / 2 / self._zoom
            self._top += (old.height() - self.height()) / 2 / self._zoom

    def _show_box(self, node_id: str) -> None:
        """It comes into view when it isn't."""
        box = self._on_screen(self._box(self.comp.node(node_id)))
        right = max(0.0, box.right() + 14 - self.width()) or min(0.0, box.left() - 14)
        down = max(0.0, box.bottom() + 14 - self.height()) or min(0.0, box.top() - 10)
        self._left += right / self._zoom
        self._top += down / self._zoom

    # Places

    def _screen(self, x: float, y: float) -> QPointF:
        return QPointF((x - self._left) * self._zoom, (y - self._top) * self._zoom)

    def _place(self, at: QPointF) -> tuple[float, float]:
        return at.x() / self._zoom + self._left, at.y() / self._zoom + self._top

    def _shift(self, node: Node) -> tuple[float, float]:
        """While boxes are dragged."""
        if self._grab and self._grab.kind == "boxes" and node.id in self.chosen:
            return (self._grab.at.x() - self._grab.start.x()) / self._zoom, (self._grab.at.y() - self._grab.start.y()) / self._zoom
        return 0.0, 0.0

    def _box(self, node: Node) -> QRectF:
        x, y = self._shift(node)
        return QRectF(node.left + x, node.top + y, WIDE, HIGH)

    def _on_screen(self, box: QRectF) -> QRectF:
        return QRectF(self._screen(box.left(), box.top()), QSize(1, 1)).adjusted(0, 0, box.width() * self._zoom - 1, box.height() * self._zoom - 1)

    def port_at(self, node: Node, port: str) -> QPointF:
        """Pictures go in on the left, masks and sounds from below, and everything comes out on the right."""
        box = self._box(node)
        if port == "out":
            spot = box.right(), box.center().y()
        elif port in ("mask", "sound"):
            spot = box.center().x(), box.bottom()
        elif "over" in PORTS[node.kind]:
            spot = box.left(), box.top() + HIGH * (0.3 if port == "in" else 0.72)
        else:
            spot = box.left(), box.center().y()
        return self._screen(*spot)

    def ports(self, node: Node) -> list[str]:
        return [*PORTS[node.kind], *(["out"] if node.kind != "result" else [])]

    def _way(self, a: QPointF, b: QPointF, up: bool) -> QPainterPath:
        """`up`: it goes into its box from below."""
        way = QPainterPath(a)
        far = max(26 * self._zoom, abs(b.x() - a.x()) * 0.45, abs(b.y() - a.y()) * 0.25 if b.x() < a.x() else 0)
        way.cubicTo(a + QPointF(far, 0), b + (QPointF(0, max(24 * self._zoom, abs(b.y() - a.y()) * 0.5)) if up else QPointF(-far, 0)), b)
        return way

    def way_of(self, line: Link) -> QPainterPath:
        source, target = self.comp.node(line.source), self.comp.node(line.target)
        return self._way(self.port_at(source, "out"), self.port_at(target, line.port), line.port in ("mask", "sound"))

    def _under(self, at: QPointF) -> tuple | None:
        """("port", box, port), ("box", box) or ("line", line)."""
        if self.comp is None:
            return None
        for node in reversed(self.comp.nodes):
            for port in self.ports(node):
                if (self.port_at(node, port) - at).manhattanLength() < GRAB:
                    return "port", node.id, port
        for node in reversed(self.comp.nodes):
            if self._on_screen(self._box(node)).contains(at):
                return "box", node.id
        near = QRectF(at.x() - 5, at.y() - 5, 10, 10)
        for line in reversed(self.comp.links):
            if self._touches(line, near):
                return "line", line
        return None

    def _touches(self, line: Link, near: QRectF) -> bool:
        way = self.way_of(line)
        return way.boundingRect().intersects(near) and any(near.contains(way.pointAtPercent(n / 60)) for n in range(61))

    # The mouse

    def mousePressEvent(self, event):
        at, found = event.position(), self._under(event.position())
        more = bool(event.modifiers() & (Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier))
        self.setFocus()
        if self.comp is None:
            return
        if event.button() == Qt.MouseButton.RightButton:
            if found and found[0] == "box" and found[1] not in self.chosen:
                self._select({found[1]})
            elif found and found[0] == "line":
                self.chosen, self.line = set(), found[1]
            self.update()
            return
        if event.button() == Qt.MouseButton.MiddleButton or found is None and event.button() == Qt.MouseButton.LeftButton and not more:
            if event.button() == Qt.MouseButton.LeftButton:
                self.line = None
            self._grab = Grab("view", at, at)
            self.setCursor(Qt.CursorShape.ClosedHandCursor)
        elif event.button() != Qt.MouseButton.LeftButton:
            return
        elif found is None:
            self._grab = Grab("area", at, at)
        elif found[0] == "port":
            self._take_port(found[1], found[2], at)
        elif found[0] == "line":
            self.chosen, self.line = set(), found[1]
            self._do.pick_node("")
        elif more:
            self._select(self.chosen ^ {found[1]})
        else:
            if found[1] not in self.chosen:
                self._select({found[1]})
            self._grab = Grab("boxes", at, at)
        self.update()

    def _take_port(self, node_id: str, port: str, at: QPointF) -> None:
        if port == "out":
            self._grab = Grab("line", at, at, node_id)
        elif old := next((l for l in reversed(self.comp.links) if (l.target, l.port) == (node_id, port)), None):
            self._grab = Grab("line", at, at, old.source, old)

    def _select(self, ids: set[str]) -> None:
        self.chosen, self.line = ids, None
        self._do.pick_node(next(iter(ids)) if len(ids) == 1 else "")

    def mouseMoveEvent(self, event):
        at, grab = event.position(), self._grab
        if grab is None:
            found = self._under(at)
            if found != self._over:
                self._over = found
                self.setCursor(Qt.CursorShape.CrossCursor if found and found[0] == "port" else Qt.CursorShape.PointingHandCursor if found else Qt.CursorShape.OpenHandCursor)
                self.update()
            return
        if not grab.moved and (at - grab.start).manhattanLength() < 4:
            return
        grab.moved = True
        if grab.kind == "view":
            self._left -= (at.x() - grab.at.x()) / self._zoom
            self._top -= (at.y() - grab.at.y()) / self._zoom
        grab.at = at
        if grab.kind == "line":
            self._over = self._under(at)
        elif grab.kind == "boxes" and len(self.chosen) == 1:
            self._over = ("line", line) if (line := self._line_below(next(iter(self.chosen)))) else None
        self.update()

    def _line_below(self, node_id: str) -> Link | None:
        """A loose box that is dropped on a line goes into it."""
        node = self.comp.node(node_id)
        if "in" not in PORTS[node.kind] or node.kind == "result" or any(node_id in (l.source, l.target) and l.port == "in" for l in self.comp.links):
            return None
        middle = self._on_screen(self._box(node)).adjusted(20, 6, -20, -6)
        return next((l for l in self.comp.links if l.port != "sound" and node_id not in (l.source, l.target) and self._touches(l, middle)), None)

    def mouseReleaseEvent(self, event):
        grab, self._grab = self._grab, None
        if grab is None or self.comp is None:
            return
        self.setCursor(Qt.CursorShape.ArrowCursor)
        if grab.kind == "view" and not grab.moved and event.button() == Qt.MouseButton.LeftButton:
            self._select(set())
        elif grab.kind == "area":
            area = QRectF(grab.start, grab.at).normalized()
            self._select({n.id for n in self.comp.nodes if self._on_screen(self._box(n)).intersects(area)})
        elif grab.kind == "boxes" and grab.moved:
            self._grab = grab  # for the place
            line = self._line_below(next(iter(self.chosen))) if len(self.chosen) == 1 else None
            right, down = self._shift(self.comp.node(next(iter(self.chosen))))
            self._grab = None
            comp = moved(self.comp, self.chosen, right, down)
            if line:
                node = next(iter(self.chosen))
                comp = joined(joined(comp, node, line.target, line.port) or comp, line.source, node) or comp
            self._do.set_comp(comp, "move a box", "" if line else "move")
        elif grab.kind == "line" and grab.moved:
            self._drop_line(grab, event)
        self._over = None
        self.update()

    def _drop_line(self, grab: Grab, event) -> None:
        found, source = self._under(grab.at), self.comp.node(grab.source)
        if found is None or found[0] == "line":
            if grab.old:
                self._do.set_comp(parted(self.comp, grab.old), "take a line away")
            elif source.kind != "sound":
                self.find.emit(event.globalPosition().toPoint(), self._place(grab.at), grab.source)
            return
        target = self.comp.node(found[1])
        port = found[2] if found[0] == "port" and found[2] != "out" else self._free_port(source, target)
        if port is None or target.id == source.id:
            return
        base = parted(self.comp, grab.old) if grab.old else self.comp
        comp = joined(base, source.id, target.id, port)
        if comp is None:
            self._do.said.emit("A sound only goes into the result, from below." if "sound" in (source.kind, port) else "That would make a circle: this box already gets its picture from there.")
        else:
            self._do.set_comp(comp, "connect boxes")

    def _free_port(self, source: Node, target: Node) -> str | None:
        """Where a line goes that is dropped on the box itself."""
        ports = PORTS[target.kind]
        if source.kind == "sound":
            return "sound" if "sound" in ports else None
        if source.kind == "mask" and "mask" in ports:
            return "mask"
        taken = {l.port for l in self.comp.links if l.target == target.id}
        usual = [p for p in ports if p in ("in", "over")]
        return next((p for p in usual if p not in taken), usual[-1] if usual else None)

    def mouseDoubleClickEvent(self, event):
        if self.comp is None or event.button() != Qt.MouseButton.LeftButton:
            return
        found = self._under(event.position())
        if found is None or found[0] == "line":
            self.find.emit(event.globalPosition().toPoint(), self._place(event.position()), found[1] if found else None)

    def wheelEvent(self, event):
        turn = event.angleDelta()
        if event.modifiers() & Qt.KeyboardModifier.ShiftModifier or abs(turn.x()) > abs(turn.y()):
            self._left -= (turn.x() or turn.y()) * 0.5 / self._zoom
        else:
            self.zoom_by(1.0015 ** turn.y(), event.position())
        event.accept()
        self.update()

    def zoom_by(self, much: float, at: QPointF | None = None) -> None:
        at = at or QPointF(self.width() / 2, self.height() / 2)
        x, y = self._place(at)
        self._zoom = min(CLOSEST, max(FARTHEST, self._zoom * much))
        self._left, self._top = x - at.x() / self._zoom, y - at.y() / self._zoom
        self.update()

    def leaveEvent(self, _event):
        if self._grab is None:
            self._over = None
            self.update()

    def event(self, event):
        if event.type() == event.Type.ShortcutOverride and self.comp and (event.key() in KEYS or event.key() == Qt.Key.Key_D and event.modifiers() == Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.ShiftModifier):
            event.accept()  # or they would belong to the timeline
            return True
        if event.type() == event.Type.ToolTip and self.comp:
            found = self._under(QPointF(event.pos()))
            text = ""
            if found and found[0] == "port":
                text = "What comes out. Drag it to another box" if found[2] == "out" else {"mask": "Mask: where this is seen", "sound": "Sounds"}.get(found[2], f"{PORT_NAMES[found[2]]}: what comes in")
            elif found and found[0] == "box":
                node = self.comp.node(found[1])
                text = title(node) if node.kind == "effect" else BOXES[node.kind].about
            QToolTip.showText(event.globalPos(), text, self) if text else QToolTip.hideText()
            return True
        return super().event(event)

    def keyPressEvent(self, event: QKeyEvent):
        key, control = event.key(), event.modifiers() & Qt.KeyboardModifier.ControlModifier
        if self.comp is None:
            super().keyPressEvent(event)
        elif key in (Qt.Key.Key_Delete, Qt.Key.Key_Backspace):
            self.delete()
        elif key == Qt.Key.Key_D and control and event.modifiers() & Qt.KeyboardModifier.ShiftModifier:
            self.double()
        elif key in (Qt.Key.Key_Left, Qt.Key.Key_Right, Qt.Key.Key_Up, Qt.Key.Key_Down) and not control:
            self._go({Qt.Key.Key_Left: (-1, 0), Qt.Key.Key_Right: (1, 0), Qt.Key.Key_Up: (0, -1), Qt.Key.Key_Down: (0, 1)}[key])
        elif key in FIND:
            self.find.emit(self.mapToGlobal(self.rect().center()), None, None)
        elif key == Qt.Key.Key_Escape and self.chosen:
            self._select(set())
            self.update()
        else:
            super().keyPressEvent(event)

    def _go(self, way: tuple[int, int]) -> None:
        """To the next box in this direction."""
        now = self.comp.node(next(iter(self.chosen))) if len(self.chosen) == 1 else None
        if now is None:
            self._select({"video" if self.comp.node("video") else self.comp.nodes[0].id})
            self.update()
            return
        steps = [(n, (n.left - now.left) * way[0] + (n.top - now.top) * way[1], abs((n.left - now.left) * way[1]) + abs((n.top - now.top) * way[0])) for n in self.comp.nodes if n is not now]
        ahead = [(along + 2.5 * beside, n.id) for n, along, beside in steps if along > 10]
        if ahead:
            self._select({min(ahead)[1]})
            self._show_box(min(ahead)[1])
            self.update()

    def delete(self) -> None:
        if self.line:
            line, self.line = self.line, None
            self._do.set_comp(parted(self.comp, line), "take a line away")
        elif self.chosen:
            self._do.remove_boxes(self.chosen)

    def double(self) -> None:
        comp, new = doubled(self.comp, self.chosen)
        if new:
            self._do.set_comp(comp, "copy of a box")
            self._select(set(new))

    def contextMenuEvent(self, event):
        if self.comp is None:
            return
        menu, at, found = QMenu(self), QPointF(event.pos()), self._under(QPointF(event.pos()))
        if self.line and found and found[0] == "line":
            menu.addAction(icon("add", theme.MUTED), "Put a box in here…", lambda: self.find.emit(event.globalPos(), self._place(at), self.line))
            menu.addAction(icon("trash", theme.MUTED), "Take this line away", self.delete)
        elif self.chosen and found and found[0] in ("box", "port"):
            nodes = [n for i in self.chosen if (n := self.comp.node(i)) and n.kind not in ("video", "result")]
            if nodes:
                on = not nodes[0].on
                menu.addAction(icon("eye" if on else "eye_off", theme.MUTED), "Turn on" if on else "Turn off", lambda: self._do.turn_boxes([n.id for n in nodes], on))
                menu.addAction(icon("copy", theme.MUTED), "Duplicate", self.double)
                menu.addAction(icon("trash", theme.MUTED), "Delete", self.delete)
                menu.addSeparator()
            menu.addAction(icon("add", theme.MUTED), "Add a box behind it…", lambda: self.find.emit(event.globalPos(), None, None))
        else:
            menu.addAction(icon("add", theme.MUTED), "Add a box here…", lambda: self.find.emit(event.globalPos(), self._place(at), None))
            menu.addAction(icon("magic", theme.MUTED), "Tidy up", self.tidy)
            menu.addAction(icon("fit", theme.MUTED), "Show everything", self.fit)
        menu.exec(event.globalPos())

    def tidy(self) -> None:
        if self.comp:
            self._fitted = False
            self._do.set_comp(tidy(self.comp), "tidy up the boxes")
            self.fit()

    def dragEnterEvent(self, event):
        if self.comp and event.mimeData().hasFormat(MEDIA_TYPE):
            event.acceptProposedAction()

    dragMoveEvent = dragEnterEvent

    def dropEvent(self, event):
        event.acceptProposedAction()
        self.file_dropped.emit(dragged(event), self._place(event.position()))

    # Painting

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform)
        painter.fillRect(self.rect(), QColor(theme.STAGE))
        if self.comp is None:
            return
        self._paint_dots(painter)
        for line in self.comp.links:
            hot = self._over == ("line", line)
            if not (self._grab and self._grab.old == line and self._grab.moved):
                self._paint_way(painter, self.way_of(line), line.port, line == self.line or hot)
        for node in self.comp.nodes:
            self._paint_box(painter, node)
        grab = self._grab
        if grab and grab.kind == "line" and grab.moved:
            self._paint_way(painter, self._way(self.port_at(self.comp.node(grab.source), "out"), grab.at, False), "in", True)
        elif grab and grab.kind == "area":
            painter.setPen(QPen(QColor(theme.ACCENT), 1))
            painter.setBrush(QColor(255, 138, 61, 30))
            painter.drawRect(QRectF(grab.start, grab.at).normalized())

    def _paint_dots(self, painter: QPainter) -> None:
        step = 24 * self._zoom
        if step < 9:
            return
        painter.setPen(QPen(QColor(theme.RAISED), 1.4))
        x0, y0 = -(self._left * self._zoom) % step, -(self._top * self._zoom) % step
        points = [QPointF(x0 + i * step, y0 + j * step) for i in range(int(self.width() / step) + 1) for j in range(int(self.height() / step) + 1)]
        painter.drawPoints(points)

    def _paint_way(self, painter: QPainter, way: QPainterPath, port: str, strong: bool) -> None:
        color = theme.ACCENT if strong else {"over": theme.TRACKS["overlays"][0], "mask": theme.TRACKS["graphics"][0], "sound": theme.TRACKS["sounds"][0]}.get(port, theme.MUTED)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.setPen(QPen(QColor(color), 2.6 if strong else 1.8, Qt.PenStyle.DashLine if port == "mask" else Qt.PenStyle.SolidLine))
        painter.drawPath(way)

    def _paint_box(self, painter: QPainter, node: Node) -> None:
        box, zoom = self._on_screen(self._box(node)), self._zoom
        if not box.intersects(QRectF(self.rect()).adjusted(-20, -20, 20, 20)):
            return
        what = BOXES.get(node.kind)
        bright, dark = theme.TRACKS[what.track if what else "fx"]
        chosen, hot = node.id in self.chosen, self._over and self._over[0] == "box" and self._over[1] == node.id
        round_, shape = 7 * zoom, QPainterPath()
        shape.addRoundedRect(box, round_, round_)
        painter.setOpacity(1.0 if node.on else 0.45)
        painter.setPen(QPen(QColor(theme.ACCENT if chosen else theme.BORDER_STRONG if hot else theme.BORDER), 2 if chosen else 1))
        painter.setBrush(QColor(theme.HOVER if hot or chosen else theme.RAISED))
        painter.drawPath(shape)
        painter.save()
        painter.setClipPath(shape)
        painter.fillRect(QRectF(box.left(), box.top(), 4 * zoom, box.height()), QColor(bright))
        painter.restore()
        film = QRectF(box.left() + 9 * zoom, box.center().y() - FILM * zoom / 2, FILM * zoom, FILM * zoom)
        picture = self.films.get(node.id)
        if picture is not None and node.kind != "sound":
            painter.drawImage(film, picture)
        else:
            painter.fillRect(film, QColor(dark))
            size = round(20 * zoom)
            sign = icon(what.icon if what else "fx", bright).pixmap(QSize(size, size), self.devicePixelRatioF())
            painter.drawPixmap(QPointF(film.center().x() - size / 2, film.center().y() - size / 2), sign)
        if zoom > 0.45:
            self._paint_words(painter, node, QRectF(film.right() + 7 * zoom, box.top() + 5 * zoom, box.right() - film.right() - 15 * zoom, box.height() - 10 * zoom))
        painter.setOpacity(1.0)
        for port in self.ports(node):
            self._paint_port(painter, node, port)

    def _paint_words(self, painter: QPainter, node: Node, room: QRectF) -> None:
        font = self.font()
        font.setPixelSize(max(8, round(theme.SMALL * self._zoom)))
        font.setStrikeOut(not node.on)
        painter.setFont(font)
        painter.setPen(QColor(theme.TEXT))
        metrics, words = painter.fontMetrics(), title(node)
        kind = "Effect" if node.kind == "effect" else BOXES[node.kind].name
        under = kind if kind != words else {"video": "Comes in", "result": "Is seen", "media": "No file yet" if not getattr(node.settings, "media_id", "") else "", "sound": "No file yet" if not getattr(node.settings, "media_id", "") else ""}.get(node.kind, "")
        moving = bool(node.settings.curves)
        high = metrics.height()
        top = room.center().y() - (high if under or moving else high / 2)
        painter.drawText(QRectF(room.left(), top, room.width(), high), Qt.AlignmentFlag.AlignVCenter, metrics.elidedText(words, Qt.TextElideMode.ElideRight, int(room.width())))
        if moving:
            diamond(painter, room.left() + 4 * self._zoom, top + high * 1.55, 3.6 * self._zoom, QColor(theme.ACCENT), QColor(theme.ACCENT))
        if under or moving:
            font.setStrikeOut(False)
            painter.setFont(font)
            painter.setPen(QColor(theme.WARNING if under == "No file yet" else theme.MUTED))
            left = room.left() + (13 * self._zoom if moving else 0)
            painter.drawText(QRectF(left, top + high, room.right() - left, high), Qt.AlignmentFlag.AlignVCenter, metrics.elidedText(under or "Moves", Qt.TextElideMode.ElideRight, int(room.right() - left)))

    def _paint_port(self, painter: QPainter, node: Node, port: str) -> None:
        spot, half = self.port_at(node, port), PORT * max(0.7, self._zoom)
        hot = self._over and self._over[0] == "port" and self._over[1:] == (node.id, port)
        color = QColor({"over": theme.TRACKS["overlays"][0], "mask": theme.TRACKS["graphics"][0], "sound": theme.TRACKS["sounds"][0]}.get(port, theme.TEXT))
        full = any((l.source == node.id) if port == "out" else (l.target, l.port) == (node.id, port) for l in self.comp.links)
        painter.setPen(QPen(QColor(theme.ACCENT) if hot else color, 1.6))
        painter.setBrush(color if full else QColor(theme.STAGE))
        half += 2 if hot else 0
        if port in ("mask", "sound"):
            painter.drawRoundedRect(QRectF(spot.x() - half, spot.y() - half, 2 * half, 2 * half), 2, 2)
        else:
            painter.drawEllipse(spot, half, half)


def fill_ready(menu: QMenu, commands: Commands) -> None:
    """The Fusion effects to start from, and the user's own."""
    menu.clear()
    menu.setToolTipsVisible(True)
    for one in ready():
        menu.addAction(one.name, lambda r=one: commands.add_fusion(settings_of(r))).setToolTip(one.about)
    if mine := [p for p in own("effect") if p.settings.get("comp")]:
        menu.addSeparator()
        for preset in mine:
            menu.addAction(icon("star_full", theme.ACCENT), preset.name, lambda s=preset.settings: commands.add_fusion(s))


class FusionPanel(Panel):
    file_wanted = Signal(bool)

    def __init__(self, commands: Commands, scene: Callable[[EditPlan], Scene]):
        super().__init__()
        self._do = commands
        self.canvas = Canvas(commands)
        self.finder = Finder(self)
        self.finder.picked.connect(self._found)
        self._spot: tuple = (None, None)  # where the box goes that is searched
        self.canvas.find.connect(self._find)
        self.canvas.file_dropped.connect(self._dropped)
        self.small = Small(scene, self)
        self.small.got.connect(self._got)
        self._soon = QTimer(self, singleShot=True, interval=90)
        self._soon.timeout.connect(self._ask)
        self.add = Button("Add a box", "add", tip="Effects, pictures, text, masks and sounds (Enter). It goes behind the selected box")
        self.add.clicked.connect(lambda: self._find(self.add.mapToGlobal(self.add.rect().bottomLeft()), None, None))
        self._quick: list[Button] = []
        tools = QWidget()
        row = QHBoxLayout(tools)
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)
        row.addWidget(self.add)
        for kind in ("text", "mask", "media", "color", "sound"):
            button = Button(icon_name=BOXES[kind].icon, tip=f"{BOXES[kind].name}: {BOXES[kind].about[0].lower()}{BOXES[kind].about[1:]}")
            button.clicked.connect(lambda _=False, k=kind: self._add(k))
            self._quick.append(button)
            row.addWidget(button)
        self.facts = OneLine("muted")
        row.addSpacing(6)
        row.addWidget(self.facts, 1)
        self._quiet = QTimer(self, singleShot=True, interval=7000)
        self._quiet.timeout.connect(self.refresh)
        self.own = SaveOwn("effect")
        self.own.saved.connect(self._save)
        self.own.setFixedWidth(196)
        row.addWidget(self.own)
        for name, tip, what in (("magic", "Tidy up the boxes", self.canvas.tidy), ("minus", "Smaller", lambda: self.canvas.zoom_by(1 / 1.3)), ("add", "Larger", lambda: self.canvas.zoom_by(1.3)), ("fit", "Show everything", self.canvas.fit)):
            button = Button(icon_name=name, tip=tip)
            button.clicked.connect(lambda _=False, do=what: do())
            row.addWidget(button)
        filled = QWidget()
        column = QVBoxLayout(filled)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(4)
        column.addWidget(tools)
        column.addWidget(self.canvas, 1)
        self.pages = QStackedWidget()
        self.pages.addWidget(self._make_start())
        self.pages.addWidget(filled)
        self.body.setContentsMargins(10, 6, 10, 8)
        self.body.addWidget(self.pages)
        commands.node_changed.connect(self._node_changed)
        commands.box_file_wanted.connect(self.file_wanted)

    def _make_start(self) -> QWidget:
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(8, 4, 8, 4)
        column.setSpacing(8)
        column.addStretch()
        head = label("Build your own effect", "emptyTitle")
        self.why = label("", "emptyText", wrap=True)
        for part in (head, self.why):
            part.setAlignment(Qt.AlignmentFlag.AlignCenter)
            column.addWidget(part)
        self.new = Button("New Fusion effect", "fusion", primary=True, tip="At the playhead, with only the video and the result")
        self.new.clicked.connect(lambda: self._do.add_fusion())
        self.start = Button("Start from a ready one", "magic")
        self.start_menu = QMenu(self)
        self.start_menu.aboutToShow.connect(lambda: fill_ready(self.start_menu, self._do))
        self.start.setMenu(self.start_menu)
        self.combine = Button("Combine the selected effects", "merge", tip="One Fusion effect of them, that looks the same. Then change it here")
        self.combine.clicked.connect(lambda: self._do.combine(self._do.editor.selected))
        line = QHBoxLayout()
        line.setSpacing(8)
        line.addStretch()
        for button in (self.new, self.start, self.combine):
            line.addWidget(button)
        line.addStretch()
        column.addLayout(line)
        column.addStretch()
        return page


    # What is shown

    def refresh(self) -> None:
        """The plan or the selection changed."""
        now = self._do.fusion
        chosen = [e for e in self._do.edits(self._do.editor.selected) if e.type == "effect"]
        self.pages.setCurrentIndex(1 if now else 0)
        if now is None:
            self.combine.setVisible(bool(chosen))
            if self._quiet.isActive():
                return
            there = sum(1 for l in self._do.plan.layers if l.type == "effect" and l.settings.comp)
            self.why.setText(
                "Boxes with lines between them: the video comes in on the left, and what reaches the result is seen."
                + (" Click a Fusion effect on the timeline to open it." if there else "")
            )  # fmt: skip
            return
        self.canvas.show_comp(now.id, now.settings.comp)
        self.own.suggest(now.settings.text)
        self._show_facts(now)
        self.ask_soon()

    def say(self, text: str) -> None:
        """For some seconds."""
        (self.facts if self.pages.currentIndex() else self.why).setText(text)
        self._quiet.start()

    def _show_facts(self, now: Effect) -> None:
        comp = now.settings.comp
        if self._quiet.isActive():
            return
        loose = not any(l.port == "in" and comp.node(l.target).kind == "result" for l in comp.links)
        self.facts.setText("Nothing goes into the result, so the video stays as it is." if loose else now.settings.text)

    def _node_changed(self) -> None:
        node = self._do.node
        if self.canvas.comp and node and self.canvas.comp.node(node) and self.canvas.chosen != {node}:
            self.canvas.choose({node})
        elif not node and len(self.canvas.chosen) == 1:
            self.canvas.choose(set())

    # The small pictures

    def ask_soon(self) -> None:
        """New small pictures, a moment after the last change."""
        if self.isVisible() and self.pages.currentIndex() == 1:
            self._soon.start()

    def showEvent(self, event):
        super().showEvent(event)
        self.ask_soon()

    def _ask(self) -> None:
        if now := self._do.fusion:
            self.small.ask(Wish(self._do.plan, now.id, self._do.playhead))

    def _got(self, layer_id: str, films: dict[str, QImage]) -> None:
        if (now := self._do.fusion) and now.id == layer_id:
            self.canvas.films = films
            self.canvas.update()

    # Adding boxes

    def _find(self, spot, place, start) -> None:
        self._spot = place, start
        self.finder.open_at(spot, only_picture=isinstance(start, str))

    def _found(self, kind: str, settings: dict | None) -> None:
        place, start = self._spot
        if isinstance(start, str):  # a line was dropped here
            comp = self.canvas.comp
            new = self._do.add_box(kind, settings, (place[0], place[1] - HIGH / 2))
            now = self._do.fusion
            if new and now:
                port = "in" if "in" in PORTS[now.settings.comp.node(new).kind] else None
                if port and (joint := joined(now.settings.comp, start, new, port)) and comp is not None:
                    self._do.set_comp(joint, "connect boxes")
        elif isinstance(start, Link):
            self._add(kind, settings, None, start)
        else:
            self._add(kind, settings, (place[0] - WIDE / 2, place[1] - HIGH / 2) if place else None)

    def _add(self, kind: str, settings: dict | None = None, place: tuple[float, float] | None = None, line: Link | None = None) -> str:
        new = self._do.add_box(kind, settings, place, line)
        if new and kind in ("media", "sound") and not (settings or {}).get("media_id"):
            self.file_wanted.emit(kind == "sound")
        self.canvas.setFocus()
        return new

    def _dropped(self, ids: list[str], place: tuple[float, float]) -> None:
        for number, item in enumerate(i for i in self._do.fetch(ids) if isinstance(i, MediaItem)):
            if item.kind == "model":
                self._add("effect:model_3d", {"media_id": item.id}, (place[0] - WIDE / 2, place[1] - HIGH / 2 + number * (HIGH + UNDER)))
                continue
            self._add("sound" if item.kind == "audio" else "media", {"media_id": item.id}, None if item.kind == "audio" else (place[0] - WIDE / 2, place[1] - HIGH / 2 + number * (HIGH + UNDER)))

    def _save(self, name: str) -> None:
        if now := self._do.fusion:
            files = bool(now.settings.files())
            save_own("effect", name, now.settings.model_dump())
            self._do.said.emit(f"Saved. It is with the effects, under My own.{' Your files are not kept in it: choose them again when you use it.' if files else ''}")
