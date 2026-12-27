"""Shapes in the window: their menu, and what the mouse does with one on the preview. It can be moved, made larger by
its corners and sides, and turned. Its points can be changed, and new shapes are drawn with the pen or freely."""

import math
from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap, QPolygonF
from PySide6.QtWidgets import QMenu

from ..fx.shapes import READY, SHAPE_BOX, Knot, back_from, bent_at, from_drawing, halved, large_knots, outline, path_of, settings_of, spot_of, with_points
from ..plan.schema import Effect, EffectSettings
from . import theme
from .commands import Commands
from .icons import icon

REACH = 11  # pixels around a handle
ARM = 28  # pixels from the shape to the handle that turns it
LEAST = 0.01  # short sides
MIDDLE = 0.012  # it snaps to the middle of the picture this close to it
SPOTS = {"nw": (-1, -1), "n": (0, -1), "ne": (1, -1), "e": (1, 0), "se": (1, 1), "s": (0, 1), "sw": (-1, 1), "w": (-1, 0)}
SNAP = 15  # degrees, with Shift
CURSORS = (Qt.CursorShape.SizeHorCursor, Qt.CursorShape.SizeFDiagCursor, Qt.CursorShape.SizeVerCursor, Qt.CursorShape.SizeBDiagCursor)
DRAWS = {"pen": "Click for points, drag for bends. Enter ends it, Esc stops", "free": "Hold the mouse button and draw. Esc stops"}


# The menu


@lru_cache(maxsize=64)
def shape_icon(ready_id: str) -> QIcon:
    """The shape itself, as a line."""
    s = EffectSettings.model_validate(settings_of(next(r for r in READY if r.id == ready_id)))
    by, result = 17 / max(s.wide, s.high), QIcon()
    for size in (20, 25, 30, 40):
        picture = QPixmap(size, size)
        picture.fill(Qt.GlobalColor.transparent)
        painter = QPainter(picture)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.scale(size / 24, size / 24)
        painter.translate(12, 12)
        painter.setPen(QPen(QColor(theme.MUTED), 1.7, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        line = outline(s, s.shape, s.wide * by, max(s.high * by, 6 if s.shape == "wave" else 0))
        painter.drawPath(path_of(line.points, line.closed))
        if s.tip == "arrow":
            painter.drawPolyline(QPolygonF([QPointF(4.5, -4), QPointF(8.5, 0), QPointF(4.5, 4)]))
        painter.end()
        result.addPixmap(picture)
    return result


def fill_shapes(menu: QMenu, commands: Commands) -> None:
    menu.setToolTipsVisible(True)
    menu.addAction("See them all…", lambda: commands.browse_group.emit("shape"))
    menu.addSeparator()
    menu.addAction(icon("pen", theme.MUTED), "Draw with the pen…", lambda: commands.draw("pen")).setToolTip("Point by point on the preview, with corners and bends")
    menu.addAction(icon("free", theme.MUTED), "Draw freely…", lambda: commands.draw("free")).setToolTip("With the mouse button down on the preview")
    menu.addSeparator()
    for one in (r for r in READY if not r.moves):
        menu.addAction(shape_icon(one.id), one.name, lambda i=one.id: commands.add_shape(i)).setToolTip(one.about)
    menu.addSeparator()
    more = menu.addMenu(icon("motion", theme.MUTED), "Ready to use")
    more.setToolTipsVisible(True)
    for one in (r for r in READY if r.moves):
        more.addAction(one.name, lambda i=one.id: commands.add_shape(i)).setToolTip(one.about)


# On the preview

MOST = 300  # points of one shape


class ShapeHand:
    """Places on a shape are in short sides of the video from its middle, before it is turned, like `large_knots`."""

    def __init__(self, handles):
        self._over, self._do = handles, handles.commands
        self.chosen: int | None = None  # the point whose handles are shown
        self.drawing: list[Knot] = []  # the points of the new shape
        self._trail: list[tuple[float, float]] = []  # what is drawn freely
        self._mouse = QPointF()
        self._down = False
        self._hold: tuple | None = None  # what is dragged, and everything from before the drag

    # From the shape to the screen, and back

    def on_screen(self, target, x: float, y: float) -> QPointF:
        box = self._over.picture()
        a, b = self._over.to_screen(target, *spot_of(target[1].settings, self._do.shape, x, y))
        return QPointF(box.left() + a * box.width(), box.top() + b * box.height())

    def _under(self, s: EffectSettings, seen, spot: QPointF) -> tuple[float, float]:
        """The place of the shape under the mouse."""
        box, shape = self._over.picture(), self._do.shape
        a, b = (spot.x() - box.left()) / box.width(), (spot.y() - box.top()) / box.height()
        if seen:
            a, b = seen.back(a, b, shape) or (a, b)
        return back_from(s, shape, a, b)

    # Its handles

    @staticmethod
    def _is_line(s: EffectSettings) -> bool:
        return s.shape == "line" and not s.becomes

    def edges(self, target) -> QPolygonF:
        s = target[1].settings
        a, b = s.wide * s.zoom / 2, (0 if self._is_line(s) else s.high) * s.zoom / 2
        return QPolygonF([self.on_screen(target, x * a, y * b) for x, y in ((-1, -1), (1, -1), (1, 1), (-1, 1))])

    def spots(self, target) -> dict[str, QPointF]:
        """Every handle on the screen."""
        s = target[1].settings
        a, b = s.wide * s.zoom / 2, s.high * s.zoom / 2
        if self._is_line(s):
            return {"w": self.on_screen(target, -a, 0), "e": self.on_screen(target, a, 0)}
        there = {name: self.on_screen(target, x * a, y * b) for name, (x, y) in SPOTS.items()}
        for name, (one, other) in {"n": ("nw", "ne"), "s": ("sw", "se"), "e": ("ne", "se"), "w": ("nw", "sw")}.items():
            if _far(there[one], there[other]) < 3.2 * REACH:  # there is no room for it
                del there[name]
        top, above = self.on_screen(target, 0, -b), self.on_screen(target, 0, -b - 0.1)
        long = max(1e-3, _far(top, above))
        there["turn"] = top + (above - top) / long * ARM
        return there

    def hit(self, target, spot: QPointF) -> str:
        """What is under the mouse: a handle, "move" for the shape itself, or nothing."""
        near = sorted((_far(p, spot), name) for name, p in self.spots(target).items())
        if near and near[0][0] <= REACH:
            return near[0][1]
        edges = self.edges(target)
        inside = edges.containsPoint(spot, Qt.FillRule.WindingFill) or min(_beside(spot, edges[k], edges[(k + 1) % 4])[0] for k in range(4)) <= REACH * 0.7
        return "move" if inside else ""

    # Its points

    def points(self, target) -> dict[str, QPointF]:
        """The points on the screen, and the two handles of the one that is chosen."""
        knots, closed = large_knots(target[1].settings)
        there = {f"p{k}": self.on_screen(target, one.x, one.y) for k, one in enumerate(knots)}
        if self.chosen is not None and self.chosen < len(knots):
            one = knots[self.chosen]
            if (one.in_x or one.in_y) and (closed or self.chosen):
                there["in"] = self.on_screen(target, one.x + one.in_x, one.y + one.in_y)
            if (one.out_x or one.out_y) and (closed or self.chosen < len(knots) - 1):
                there["out"] = self.on_screen(target, one.x + one.out_x, one.y + one.out_y)
        return there

    def _near_point(self, target, spot: QPointF) -> str:
        near = sorted((_far(p, spot), name) for name, p in self.points(target).items())
        return near[0][1] if near and near[0][0] <= REACH else ""

    def _on_line(self, target, spot: QPointF) -> tuple[int, float] | None:
        """Between which two points the mouse is, and where."""
        knots, closed = large_knots(target[1].settings)
        best = None
        for k in range(len(knots) if closed else len(knots) - 1):
            a, b = knots[k], knots[(k + 1) % len(knots)]
            way = [self.on_screen(target, *_bend(a, b, t / 24)) for t in range(25)]
            for n in range(24):
                far, share = _beside(spot, way[n], way[n + 1])
                if best is None or far < best[0]:
                    best = far, k, (n + share) / 24
        return best[1:] if best and best[0] <= REACH else None

    def _set_points(self, target, knots: list[Knot], closed: bool, what: str = "points of the shape") -> None:
        s = target[1].settings
        moving = {c.name for e in self._do.edits([target[1].id]) for c in e.settings.curves}
        self._do.set_layers([target[1].id], with_points(s, self._do.shape, knots, closed, not moving & SHAPE_BOX), what)

    def _point_menu(self, target, k: int, where) -> None:
        knots, closed = large_knots(target[1].settings)
        menu, bent = QMenu(self._over), any(knots[k][2:6])
        menu.addAction("Make it a corner" if bent else "Make it a bend", lambda: self._bend_point(target, k))
        if len(knots) > (3 if closed else 2):
            menu.addAction(icon("trash", theme.MUTED), "Delete this point", lambda: self._drop_point(target, k))
        menu.addSeparator()
        menu.addAction("Open the line here" if closed else "Close the line", lambda: self._set_points(target, [*knots[k:], *knots[:k]] if closed else knots, not closed, "ends of the shape"))
        menu.exec(where)

    def _bend_point(self, target, k: int) -> None:
        knots, closed = large_knots(target[1].settings)
        at = knots[k]
        self._set_points(target, [*knots[:k], Knot(at.x, at.y) if any(at[2:6]) else bent_at(knots, k, closed), *knots[k + 1 :]], closed, "corner of the shape")

    def _drop_point(self, target, k: int) -> None:
        knots, closed = large_knots(target[1].settings)
        self.chosen = None
        self._set_points(target, [*knots[:k], *knots[k + 1 :]], closed, "delete a point")

    # The mouse

    def press(self, target, spot: QPointF, right: bool = False, where=None) -> bool:
        """Whether something was there."""
        s, seen = target[1].settings, self._over.way(target)
        if self._do.drawing == "points" and s.shape == "own":
            name = self._near_point(target, spot)
            if right:
                if name[:1] == "p":
                    self.chosen = int(name[1:])
                    self._over.update()
                    self._point_menu(target, self.chosen, where)
                return True
            knots, closed = large_knots(s)
            if not name and len(knots) < MOST and (there := self._on_line(target, spot)):
                k, share = there
                a, new, b = halved(knots[k], knots[(k + 1) % len(knots)], min(0.97, max(0.03, share)))
                knots[k], knots[(k + 1) % len(knots)] = a, b
                knots.insert(k + 1, new)
                self._set_points(target, knots, closed, "add a point")
                name, self.chosen = f"p{k + 1}", k + 1
                target = self._over.target() or target
                s = target[1].settings
                knots, closed = large_knots(s)
            elif name[:1] == "p":
                self.chosen = int(name[1:])
            elif not name:
                self.chosen = None
                if self.hit(target, spot) != "move":
                    return False
                name = "move"
            self._hold = name, s, seen, spot, (knots, closed)
            return True
        if right:
            return True
        name = self.hit(target, spot)
        if not name:
            return False
        self._hold = name, s, seen, spot, None
        self._turned = 0.0
        self._was_at = self._way_of(target, spot)
        return True

    def _way_of(self, target, spot: QPointF) -> float:
        """The direction from the middle of the shape to the mouse, in degrees of the layer."""
        s = target[1].settings
        x, y = self._under(s.model_copy(update={"angle": 0.0}), self._over.way(target), spot)
        return math.degrees(math.atan2(y, x))

    def move(self, target, to: QPointF, shift: bool, alt: bool) -> None:
        if self._hold is None:
            return
        name, s, seen, start, points = self._hold
        (x0, y0), (x, y) = self._under(s, seen, start), self._under(s, seen, to)
        ids, shape = [target[1].id], self._do.shape
        if name == "move":
            a, b = spot_of(s, shape, x0, y0), spot_of(s, shape, x, y)
            place = [min(3.0, max(-3.0, was + there - here)) for was, here, there in zip((s.move_x, s.move_y), a, b)]
            if shift:  # only to the side, or only up and down
                k = 0 if abs(b[0] - a[0]) * shape.width < abs(b[1] - a[1]) * shape.height else 1
                place[k] = (s.move_x, s.move_y)[k]
            place = [0.0 if abs(v) < MIDDLE else round(v, 4) for v in place]
            self._do.set_layers(ids, dict(zip(("move_x", "move_y"), place)), "place of the shape")
        elif points:
            self._move_point(target, name, points, x - x0, y - y0, alt)
        elif name == "turn":
            now = self._way_of(target, to)
            self._turned += (now - self._was_at + 180) % 360 - 180
            self._was_at = now
            angle = s.angle + self._turned
            near = round(angle / 90) * 90
            angle = round(angle / SNAP) * SNAP if shift else near if abs(angle - near) < 2.5 else round(angle, 1)
            self._do.set_layers(ids, {"angle": float(min(3600, max(-3600, angle)))}, "turn of the shape")
        elif self._is_line(s):
            self._move_end(ids, s, name, x, y, shift)
        else:
            self._resize(ids, s, *SPOTS[name], x - x0, y - y0, shift, alt)

    def _resize(self, ids: list[str], s: EffectSettings, right: int, down: int, x: float, y: float, same: bool, both: bool) -> None:
        """The other side stays where it is; with `both` the middle does."""
        old, by = (s.wide * s.zoom, s.high * s.zoom), 2 if both else 1
        new = [max(LEAST, was + by * way * far) if way else was for was, way, far in zip(old, (right, down), (x, y))]
        if same and min(old) > 0:
            grown = max(now / was for now, was, way in zip(new, old, (right, down)) if way)
            new = [max(LEAST, was * grown) for was in old]
        changes = {}
        if right or same:
            changes["wide"] = round(min(6.0, new[0] / s.zoom), 4)
        if down or same:
            changes["high"] = round(min(6.0, new[1] / s.zoom), 4)
        if not both:
            a, b = spot_of(s, self._do.shape, right * (new[0] - old[0]) / 2, down * (new[1] - old[1]) / 2)
            changes |= {"move_x": round(min(3.0, max(-3.0, a - 0.5)), 4), "move_y": round(min(3.0, max(-3.0, b - 0.5)), 4)}
        self._do.set_layers(ids, changes, "size of the shape")

    def _move_end(self, ids: list[str], s: EffectSettings, name: str, x: float, y: float, straight: bool) -> None:
        """One end of a line; the other one stays."""
        way, half = 1 if name == "e" else -1, s.wide * s.zoom / 2
        across, down = way * x + half, way * y
        angle, long = math.degrees(math.atan2(down, across)), max(LEAST, math.hypot(across, down))
        if straight:
            angle = round((s.angle + angle) / SNAP) * SNAP - s.angle
        turn = math.radians(angle)
        a, b = spot_of(s, self._do.shape, way * (-half + math.cos(turn) * long / 2), way * math.sin(turn) * long / 2)
        place = {"move_x": round(min(3.0, max(-3.0, a - 0.5)), 4), "move_y": round(min(3.0, max(-3.0, b - 0.5)), 4)}
        self._do.set_layers(ids, place | {"wide": round(min(6.0, long / s.zoom), 4), "angle": round(min(3600.0, max(-3600.0, s.angle + angle)), 2)}, "ends of the line")

    def _move_point(self, target, name: str, points: tuple, x: float, y: float, alone: bool) -> None:
        knots, closed = list(points[0]), points[1]
        k = int(name[1:]) if name[:1] == "p" else self.chosen
        at = knots[k]
        if name[:1] == "p":
            knots[k] = at._replace(x=at.x + x, y=at.y + y)
        else:
            mine, other = (at[2:4], at[4:6]) if name == "in" else (at[4:6], at[2:4])
            new, far = (mine[0] + x, mine[1] + y), math.hypot(*other)
            long = math.hypot(*new)
            straight = math.hypot(*mine) * far > 0 and abs(mine[0] * other[1] - mine[1] * other[0]) < 0.03 * math.hypot(*mine) * far and mine[0] * other[0] + mine[1] * other[1] < 0
            if straight and not alone and long > 1e-6:  # the other one stays in line with it
                other = (-new[0] / long * far, -new[1] / long * far)
            knots[k] = Knot(at.x, at.y, *new, *other) if name == "in" else Knot(at.x, at.y, *other, *new)
        base = (target[0], target[1].model_copy(update={"settings": self._hold[1]}), target[2])  # counted from before the drag
        self._set_points(base, knots, closed)

    def release(self) -> None:
        self._hold = None

    def double(self, target, spot: QPointF) -> bool:
        name = self._near_point(target, spot) if self._do.drawing == "points" else ""
        if name[:1] == "p":
            self._hold = None
            self._bend_point(target, int(name[1:]))
        return bool(name)

    def cursor(self, target, spot: QPointF) -> Qt.CursorShape:
        if self._do.drawing == "points":
            if self._near_point(target, spot):
                return Qt.CursorShape.PointingHandCursor
            return Qt.CursorShape.CrossCursor if self._on_line(target, spot) else Qt.CursorShape.OpenHandCursor if self.hit(target, spot) == "move" else Qt.CursorShape.ArrowCursor
        name = self.hit(target, spot)
        if name in SPOTS:
            if self._is_line(target[1].settings):
                return Qt.CursorShape.PointingHandCursor
            edges = self.edges(target)
            middle, there = (edges[0] + edges[2]) / 2, self.spots(target)[name]
            return CURSORS[round(math.degrees(math.atan2(there.y() - middle.y(), there.x() - middle.x())) / 45) % 4]
        return {"turn": Qt.CursorShape.PointingHandCursor, "move": Qt.CursorShape.OpenHandCursor}.get(name, Qt.CursorShape.ArrowCursor)

    # A new shape

    def new_target(self):
        """A shape as large as the picture that isn't in the edit yet. The camera sees it like every new one."""
        return "new", Effect(start=0, end=1, settings=EffectSettings(kind="shape", wide=1, high=1)), None

    def begin(self) -> None:
        self.drawing, self._trail, self._down, self.chosen, self._hold = [], [], False, None, None

    def draw_press(self, spot: QPointF) -> None:
        target = self.new_target()
        self._mouse, self._down = spot, True
        here = self._under(target[1].settings, self._over.way(target), spot)
        if self._do.drawing == "free":
            self._trail = [here]
        elif len(self.drawing) > 2 and _far(self.on_screen(target, *self.drawing[0][:2]), spot) <= REACH:
            self._down = False
            self.finish(True)
        elif len(self.drawing) < MOST:
            self.drawing.append(Knot(*here))

    def draw_move(self, spot: QPointF) -> None:
        self._mouse = spot
        if not self._down:
            return
        target = self.new_target()
        x, y = self._under(target[1].settings, self._over.way(target), spot)
        if self._do.drawing == "free":
            if math.dist(self._trail[-1], (x, y)) > 0.002 and len(self._trail) < 20000:
                self._trail.append((x, y))
        elif self.drawing:
            at = self.drawing[-1]
            a, b = x - at.x, y - at.y
            self.drawing[-1] = Knot(at.x, at.y, -a, -b, a, b) if _far(self.on_screen(target, at.x, at.y), spot) > 5 else Knot(at.x, at.y)

    def draw_release(self) -> None:
        self._down = False
        if self._do.drawing == "free" and self._trail:
            knots, closed = from_drawing(self._trail)
            long = sum(math.dist(a, b) for a, b in zip(self._trail, self._trail[1:]))
            self._trail = []
            if len(knots) > 1 and long > 0.02:  # and not just a click
                self.drawing = knots
                self.finish(closed)

    def draw_double(self) -> None:
        """A double-click ends the line there. Its first click made the last point."""
        if self._do.drawing == "pen" and len(self.drawing) > 1:
            self.finish(False)

    def back(self) -> None:
        """Take the last point away."""
        self.drawing = self.drawing[:-1]

    def finish(self, closed: bool) -> None:
        knots, self.drawing = self.drawing, []
        if len(knots) > (2 if closed else 1):
            self._do.add_drawing(with_points(self.new_target()[1].settings, self._do.shape, knots, closed))
        else:
            self._do.draw("")

    # Painting

    def paint(self, painter: QPainter, target, color: QColor, dragged: bool) -> str:
        """And what can be done, in words."""
        dark = QColor(0, 0, 0, 170)
        if self._do.drawing == "points" and target[1].settings.shape == "own":
            knots, closed = large_knots(target[1].settings)
            self._line(painter, target, knots, closed, color, dark)
            there = self.points(target)
            for name in ("in", "out"):
                if name in there:
                    painter.setPen(QPen(color, 1.2))
                    painter.drawLine(there[f"p{self.chosen}"], there[name])
                    _dot(painter, there[name], 4.2, color, dark)
            for name, spot in there.items():
                if name[:1] == "p":
                    _square(painter, spot, 4.4, QColor(theme.TEXT) if name != f"p{self.chosen}" else color, dark)
            return "Drag the points. Click the line to add one. Right-click a point for more"
        edges, s = self.edges(target), target[1].settings
        if dragged:  # it is exactly in the middle
            box = self._over.picture()
            painter.setPen(QPen(QColor(theme.ACCENT), 1, Qt.PenStyle.DashLine))
            if s.move_x == 0:
                painter.drawLine(QPointF(box.center().x(), box.top()), QPointF(box.center().x(), box.bottom()))
            if s.move_y == 0:
                painter.drawLine(QPointF(box.left(), box.center().y()), QPointF(box.right(), box.center().y()))
        there, line = self.spots(target), self._is_line(s)
        for pen in (QPen(dark, 3.4), QPen(color, 1.5)):
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawLine(there["w"], there["e"]) if line else painter.drawPolygon(edges)
            if "turn" in there:
                painter.drawLine((edges[0] + edges[1]) / 2, there["turn"])
        for name, spot in there.items():
            _dot(painter, spot, 5.2, color if name == "turn" else QColor(theme.TEXT), dark) if name == "turn" or line else _square(painter, spot, 4.4, QColor(theme.TEXT), dark)
        return "Drag it, or one of its ends. Shift: straight" if line else "Drag it, its corners or its sides. The round handle turns it"

    def _line(self, painter: QPainter, target, knots: list[Knot], closed: bool, color: QColor, dark: QColor) -> None:
        if len(knots) < 2:
            return
        path = QPainterPath(self.on_screen(target, knots[0].x, knots[0].y))
        for a, b in zip(knots, [*knots[1:], knots[0]] if closed else knots[1:]):
            path.cubicTo(self.on_screen(target, a.x + a.out_x, a.y + a.out_y), self.on_screen(target, b.x + b.in_x, b.y + b.in_y), self.on_screen(target, b.x, b.y))
        for pen in (QPen(dark, 3.6), QPen(color, 1.8)):
            painter.setPen(pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawPath(path)

    def paint_new(self, painter: QPainter, color: QColor) -> str:
        target, dark = self.new_target(), QColor(0, 0, 0, 170)
        box = self._over.picture()
        painter.setPen(QPen(color, 1.5, Qt.PenStyle.DashLine))
        painter.setBrush(Qt.BrushStyle.NoBrush)
        painter.drawRect(box.adjusted(1, 1, -1, -1))
        if self._do.drawing == "free":
            way = QPolygonF([self.on_screen(target, *p) for p in self._trail])
            for pen in (QPen(dark, 5), QPen(color, 2.6)):
                painter.setPen(pen)
                painter.drawPolyline(way)
            return DRAWS["free"]
        self._line(painter, target, self.drawing, False, color, dark)
        if self.drawing:
            last = self.drawing[-1]
            at = self.on_screen(target, last.x, last.y)
            painter.setPen(QPen(color, 1.2, Qt.PenStyle.DashLine))
            if self._down and (last.out_x or last.out_y):
                ends = [self.on_screen(target, last.x + a, last.y + b) for a, b in ((last.in_x, last.in_y), (last.out_x, last.out_y))]
                painter.drawLine(*ends)
                for end in ends:
                    _dot(painter, end, 4.2, color, dark)
            elif not self._down:
                painter.drawLine(at, self._mouse)
            for k, one in enumerate(self.drawing):
                _square(painter, self.on_screen(target, one.x, one.y), 5.4 if not k and len(self.drawing) > 2 else 4.4, color if not k else QColor(theme.TEXT), dark)
        return DRAWS["pen"]


def _far(a: QPointF, b: QPointF) -> float:
    return math.hypot(a.x() - b.x(), a.y() - b.y())


def _beside(spot: QPointF, a: QPointF, b: QPointF) -> tuple[float, float]:
    """How far a place is from a line, and where on it, from 0 to 1."""
    way = b - a
    long = way.x() ** 2 + way.y() ** 2
    share = min(1.0, max(0.0, QPointF.dotProduct(spot - a, way) / long)) if long > 1e-9 else 0.0
    return _far(spot, a + way * share), share


def _bend(a: Knot, b: Knot, t: float) -> tuple[float, float]:
    """A place on the line between two points."""
    u = 1 - t
    p = ((a.x, a.y), (a.x + a.out_x, a.y + a.out_y), (b.x + b.in_x, b.y + b.in_y), (b.x, b.y))
    if max(map(abs, (a.out_x, a.out_y, b.in_x, b.in_y))) < 1e-6:
        return a.x * u + b.x * t, a.y * u + b.y * t
    return tuple(u**3 * p[0][k] + 3 * u * u * t * p[1][k] + 3 * u * t * t * p[2][k] + t**3 * p[3][k] for k in (0, 1))


def _dot(painter: QPainter, spot: QPointF, half: float, color: QColor, dark: QColor) -> None:
    painter.setPen(QPen(dark, 1.4))
    painter.setBrush(color)
    painter.drawEllipse(spot, half, half)


def _square(painter: QPainter, spot: QPointF, half: float, color: QColor, dark: QColor) -> None:
    painter.setPen(QPen(dark, 1.4))
    painter.setBrush(color)
    painter.drawRect(QRectF(spot.x() - half, spot.y() - half, 2 * half, 2 * half))
