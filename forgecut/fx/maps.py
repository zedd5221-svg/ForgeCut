"""A map of the world that the camera flies over. The user writes places in lines; `world/atlas.py` knows where they are."""

import math
import re
from dataclasses import dataclass
from functools import lru_cache

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QPainterPath, QPen, QPolygonF

from ..world import atlas, view
from ..world.atlas import Place
from .kinds import effect
from .letters import rows_in
from .moves import both, clamp, out, spring
from .tools import bgr, corners_dark, unit
from .writing import PLAIN, Pose, Text, _rows, clear, drawn_until, ink_on, lay, pen, wrapped

CAPS = "Bahnschrift SemiBold Condensed"
MAPS = {"night": "Night", "blue": "Blue sea", "light": "Light", "paper": "Old paper", "dark": "Dark"}
CAMERAS = {"in": "Flies in", "out": "Flies out", "drift": "Drifts slowly", "along": "Follows the route"}


@dataclass(frozen=True)
class Stop:
    """What one line of the text asks for."""

    place: Place
    to: Place | None = None  # the end of a route
    ring: bool = False
    note: str = ""


@lru_cache(maxsize=64)
def stops(text: str) -> tuple[Stop, ...]:
    """ "Cebu", "Manila > Cebu", "* Cebu" with a ring, "Cebu: a few words"."""
    found = []
    for row in rows_in(text)[:10]:
        ring = row.startswith("*")
        row, _, note = row.lstrip("* ").partition(":")
        ends = [e for e in re.split(r"\s*(?:->|>|→)\s*", row) if e.strip()]
        known = [p for e in ends if (p := atlas.find(e))]
        if len(known) > 1:
            found += [Stop(a, b, ring, note.strip() if n == 0 else "") for n, (a, b) in enumerate(zip(known, known[1:]))]
        elif known:
            found.append(Stop(known[0], None, ring, note.strip()))
    return tuple(found)


def _near(lon: float, to: float) -> float:
    """The same longitude on the side of the world that is closer."""
    return lon - 360 * round((lon - to) / 360)


@lru_cache(maxsize=64)
def _goal(text: str, wide: int, tall: int) -> view.Camera:
    """Where everything that is named can be seen."""
    boxes = []
    for stop in stops(text):
        for place in (stop.place, stop.to):
            if place:
                a, b, c, d = place.box
                if stop.to and place.is_area:  # a route goes to the middle of a country
                    a, b, c, d = place.lon - 1.5, place.lat - 1.5, place.lon + 1.5, place.lat + 1.5
                move = _near(place.lon, boxes[0][0]) - place.lon if boxes else 0.0
                boxes.append((a + move, b, c + move, d))
    if not boxes:
        return view.inside(view.Camera(100.0, 12.0, 240.0), wide, tall)
    box = min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)
    return view.inside(view.fit(box, wide, tall, 1.42 if len(boxes) == 1 else 1.55, 5.0), wide, tall)


def _end(s, wide: int, tall: int) -> view.Camera:
    goal = _goal(s.text, wide, tall)
    return view.Camera(goal.lon + s.move_x * goal.across * 0.5, goal.high - s.move_y * goal.across * 0.5, goal.across / s.zoom)


def _camera(s, n, wide: int, tall: int) -> tuple[view.Camera, float]:
    """Where it looks now, and how far the flight is."""
    goal = _end(s, wide, tall)
    flight = max(0.4, min(3.4, n.length * 0.6))
    t = clamp((n.at + 1 / 60) / flight)
    t = t * t * t * (t * (6 * t - 15) + 10)
    far = view.Camera(goal.lon, goal.high * 0.85, min(330.0, max(goal.across * 5.5, 46.0)))
    ways = [stop for stop in stops(s.text) if stop.to]
    if s.way == "in":
        now = view.between(far, goal, t)
    elif s.way == "out":
        now = view.between(goal, far, t)
    elif s.way == "along" and ways:
        a, b = ways[0].place, ways[-1].to
        x, y = _near(b.lon, a.lon), float(atlas.up(b.lat))
        start = float(atlas.up(a.lat))
        across = max(6.0, 0.95 * max(abs(x - a.lon), abs(y - start) * wide / tall)) / s.zoom
        t = _route_share(n)
        now = view.Camera(a.lon + (x - a.lon) * t, start + (y - start) * t, across)
        t = 1.0
    else:
        now, t = view.Camera(goal.lon + goal.across * 0.03 * (n.share - 0.5), goal.high, goal.across), 1.0
    across = now.across * 0.988**n.at if s.way != "out" else now.across * 1.006**n.at  # it never stands still
    return view.inside(view.Camera(now.lon, now.high, across), wide, tall), t


def _route_share(n) -> float:
    begin = min(1.6, 0.3 * n.length)
    return both(clamp((n.at - begin) / max(0.5, min(2.6, 0.45 * n.length))))


def _put(text: str, family: str, tall: float, x: float, y: float, align: str, apart: float = 0.0) -> Text | None:
    rows = _rows(text, family or PLAIN, apart)
    if not rows or not any(r.signs for r in rows):
        return None
    left = x - max(r.wide for r in rows) * tall * {"left": 0.0, "center": 0.5, "right": 1.0}[align]
    return Text(rows, family or PLAIN, max(3.0, tall), tall * 1.12, left, y, align)


def _free(box: QRectF, taken: list[QRectF], page: QRectF) -> bool:
    return page.contains(box) and not any(box.intersects(other) for other in taken)


@effect("doc_map", "Map", "story", "The camera flies over a map to the places that you name", long=6.0, fades=(0.35, 0.0), text=("Philippines", "Cebu / Manila > Cebu / * ring / : note"), skin=("night", "Kind of map", MAPS), way=("in", "Camera", CAMERAS), font=(CAPS, "Font"), color=("#E8B93C", "Marked land"), color2=("#FFFFFF", "Names"), color3=("#FF4B3A", "Route and ring"), zoom=(1.0, "Zoom"), move_x=(0.0, "Left, right"), move_y=(0.0, "Up, down"), size=(0.45, "Size of the names"), amount=(0.45, "Names around it"), strength=(0.35, "Dark corners"), words="documentary country city world earth travel route flight province place location geography atlas")
def doc_map(p, s, n):
    (high, wide), side = p.shape[:2], unit(p)
    camera, flown = _camera(s, n, wide, high)
    look = view.LOOKS.get(s.skin, view.LOOKS["night"])
    marks, named = stops(s.text), s.way == "out" or flown
    grow = both(clamp((n.at - 0.15) / 0.8)) if s.way in ("out", "drift", "along") else both(clamp((flown - 0.35) / 0.5))
    areas = [("countries" if stop.place.lands else "provinces", stop.place.lands or stop.place.parts, bgr(s.color), 0.92 * grow) for stop in marks if stop.place.is_area and not stop.to]
    areas += [("countries" if place.lands else "provinces", place.lands or place.parts, bgr(s.color), 0.55 * grow) for stop in marks if stop.to for place in (stop.place, stop.to) if place.is_area]
    p = view.draw(camera, wide, high, look, areas)
    if s.strength:
        p = corners_dark(p, 0.75 * s.strength)

    goal = _end(s, wide, high)
    tall = side * (0.03 + 0.095 * s.size)
    dark_ink = ink_on(s.color2) == "#FFFFFF"  # dark letters stand on a light map
    show = both(clamp((n.at - 0.4) / 0.6)) if s.way in ("out", "drift", "along") else both(clamp((named - 0.62) / 0.3))

    def at(place: Place) -> QPointF:
        x, y = camera.on(_near(place.lon, camera.lon), float(atlas.up(place.lat)), wide, high)
        return QPointF(float(x), float(y))

    page, taken, planned = QRectF(0, 0, wide, high).adjusted(0.02 * side, 0.02 * side, -0.02 * side, -0.02 * side), [], []
    labels, seen, small = [], set(), []

    def label(place: Place, note: str, center: bool, ring: bool = False) -> None:
        """Beside its dot, or over its land. Never on another one, if there is another place for it.
        That is decided for the end of the flight, so a name doesn't jump while the camera moves."""
        if place.name in seen:
            return
        seen.add(place.name)
        spot = at(place)
        big = tall * (1.0 if center else 0.72)
        name = _put(place.name.upper(), s.font, big, spot.x(), spot.y(), "center", 0.07)
        if name is None:
            return
        if name.wide > 0.86 * wide:
            name = _put(wrapped(place.name.upper(), s.font, big * 1.1, 0.8 * wide), s.font, big, spot.x(), spot.y(), "center", 0.07)
        far = side * 0.075 if ring else 0.55 * big
        ways = [(-name.wide / 2, 0.0)] if center else []
        ways += [(far, 0.0), (-far - name.wide, 0.0), *((left, up * big) for up in (-1.15, 1.15, -2.4, 2.4) for left in (-name.wide / 2, far, -far - name.wide))]
        ends = QPointF(*map(float, goal.on(_near(place.lon, goal.lon), float(atlas.up(place.lat)), wide, high)))
        boxes = [QRectF(ends.x() + x, ends.y() + y - 0.6 * big, name.wide, 1.2 * big) for x, y in ways]
        best, moved = next((k for k, box in enumerate(boxes) if _free(box, planned, page)), None), 0.0
        if best is None:  # there is only place beside where it belongs
            boxes = [box.translated(min(max(box.left(), page.left()), page.right() - name.wide) - box.left(), 0) for box in boxes]
            best = next((k for k, box in enumerate(boxes) if _free(box, planned, page)), 0)
            moved = boxes[best].left() - ends.x() - ways[best][0]
        planned.append(boxes[best])
        left, middle = spot.x() + ways[best][0] + moved, spot.y() + ways[best][1]
        if page.contains(spot):
            left = min(max(left, page.left()), page.right() - name.wide)
        name.left, name.first = left, middle - (len(name.rows) - 1) / 2 * name.step
        taken.append(QRectF(left, middle - 0.6 * big, name.wide, 1.2 * big))
        more = _put(note, PLAIN, 0.5 * big, left + 0.25 * big, middle + 1.12 * big, "left") if note else None
        labels.append((name, more, None if center and not best else spot, big, middle if abs(ways[best][1]) > 2 * big else None))

    routes = [stop for stop in marks if stop.to]
    for stop in routes:
        for place in (stop.place, stop.to):
            label(place, stop.note if place is stop.place else "", False, stop.ring and place is stop.to)
    for stop in marks:
        if not stop.to:
            label(stop.place, stop.note, not stop.ring and (stop.place.is_area or stop.place.kind == "point" and stop.place.box[2] - stop.place.box[0] > 6), stop.ring)
    if s.amount > 0.02 and marks and camera.across < 200:
        some = sorted(atlas.names()["countries"], key=lambda c: -c["people"])
        mine = {stop.place.name for stop in marks} | {stop.to.name for stop in marks if stop.to}
        for land in some:
            if len(small) >= 12 * s.amount or land["people"] < 200_000:  # the rest is smaller still
                break
            x, y = goal.on(_near(land["at"][0], goal.lon), float(atlas.up(land["at"][1])), wide, high)
            if not (0.06 * wide < x < 0.94 * wide and 0.06 * high < y < 0.94 * high) or land["name"] in mine or any(land["code"] == stop.place.land and stop.place.lands for stop in marks):
                continue
            here = camera.on(_near(land["at"][0], camera.lon), float(atlas.up(land["at"][1])), wide, high)
            name = _put((land["also"][0] if len(land["name"]) > 16 and land["also"] and len(min(land["also"], key=len)) < 16 else land["name"]).upper(), s.font, 0.34 * tall, float(here[0]), float(here[1]), "center", 0.2)
            if name and _free(name.box.adjusted(-0.2 * tall, -0.1 * tall, 0.2 * tall, 0.1 * tall), taken, page):
                taken.append(name.box)
                small.append(name)

    drawn, ringed = _route_share(n), spring(clamp((n.at - min(1.9, 0.42 * n.length)) / 0.9))

    def paint(q):
        q.setPen(Qt.PenStyle.NoPen)
        for name in small:
            name.write(q, s.color2, None, lambda _: Pose(there=0.55 * show))
        for k, stop in enumerate(routes):
            a, b = at(stop.place), at(stop.to)
            t = clamp(drawn * len(routes) - k)
            _route(q, a, b, t, s.color3, side)
        for stop in marks:
            if stop.ring:
                spot, far = at(stop.to or stop.place), side * 0.055
                q.setBrush(Qt.BrushStyle.NoBrush)
                q.setPen(pen(clear(s.color3, clamp(ringed * 2)), side * 0.0065))
                q.drawEllipse(spot, far * ringed, far * ringed)
                again = (n.at * 0.55) % 1
                q.setPen(pen(clear(s.color3, 0.5 * (1 - again) * clamp(ringed)), side * 0.004))
                q.drawEllipse(spot, far * (1 + 0.8 * again), far * (1 + 0.8 * again))
                q.setPen(Qt.PenStyle.NoPen)
        for k, (name, more, spot, big, middle) in enumerate(labels):
            t = out(clamp(show * 1.5 - 0.12 * k)) if show < 1 else 1.0
            if middle is not None:  # the name is far from its place
                q.setPen(pen(clear(s.color2, 0.8 * t), max(1.0, 0.05 * big)))
                q.drawLine(spot, QPointF(min(max(spot.x(), name.left + 0.3 * big), name.left + name.wide - 0.3 * big), middle + (0.62 if spot.y() > middle else -0.62) * big))
                q.setPen(Qt.PenStyle.NoPen)
            if spot is not None:
                q.setBrush(QColor(s.color3))
                q.drawEllipse(spot, 0.2 * big * t, 0.2 * big * t)
                q.setBrush(QColor("#FFFFFF"))
                q.drawEllipse(spot, 0.095 * big * t, 0.095 * big * t)
            name.write(q, s.color2, None, lambda _, t=t: Pose(there=t, y=0.25 * (1 - t)))
            if more:
                box = more.box_of(0, 0.42)
                q.setOpacity(t)
                q.fillRect(QRectF(box.left(), box.top(), box.width() * t, box.height() + (len(more.rows) - 1) * more.step), QColor("#14161C" if not dark_ink else "#FFFFFF"))
                more.write(q, "#FFFFFF" if not dark_ink else "#14161C", None, lambda _, t=t: Pose(there=clamp(2 * t - 1)))
                q.setOpacity(1)

    return lay(p, paint, None, 0.0 if dark_ink else 0.75)


def _route(q, a: QPointF, b: QPointF, share: float, color: str, side: float) -> None:
    """A dashed line in a bow, with an arrow at its head."""
    x, y = b.x() - a.x(), b.y() - a.y()
    long = math.hypot(x, y)
    if long < 2 or share <= 0:
        return
    lift = 0.2 if x >= 0 else -0.2  # always a bow to the top
    path = QPainterPath(a)
    path.quadTo(QPointF((a.x() + b.x()) / 2 + y * lift, (a.y() + b.y()) / 2 - x * lift), b)
    thick = side * 0.0075
    line = QPen(QColor(color), thick, Qt.PenStyle.CustomDashLine, Qt.PenCapStyle.FlatCap)
    line.setDashPattern([2.6, 1.5])
    head = share * max(0.0, 1 - side * 0.022 / long)
    q.strokePath(drawn_until(path, head), line)
    tip, turn = path.pointAtPercent(head), math.radians(-path.angleAtPercent(min(1.0, max(0.001, head))))
    far = side * 0.022
    q.setBrush(QColor(color))
    q.drawPolygon(QPolygonF([QPointF(tip.x() + far * math.cos(turn + d) * m, tip.y() + far * math.sin(turn + d) * m) for d, m in ((0, 1.0), (2.45, 0.8), (-2.45, 0.8))]))
