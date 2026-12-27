"""Shapes in the real window: the menu, the handles, their points, the pen, and what is seen inside."""

import math

import pytest
from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtGui import QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QComboBox, QMenu

from forgecut.fx.shapes import READY, SHAPES
from forgecut.ui.knobs import Knobs
from forgecut.ui.widgets import Button

from .test_analysis import fake  # noqa: F401
from .test_overlays_window import on_picture
from .test_room_window import of, pressed, texts
from .test_timeline import edit  # noqa: F401
from .test_window import add, pause, wait, window  # noqa: F401

LEFT, NONE, SHIFT, ALT = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier, Qt.KeyboardModifier.ShiftModifier, Qt.KeyboardModifier.AltModifier


@pytest.fixture
def desk(edit):  # noqa: F811
    edit._go_to(0.3)
    wait(lambda: not edit.preview.screen_view.video_rect().isNull())
    return edit


def shape(desk):
    return of(desk, "effect")[-1].settings


def added(desk, ready="rect", **changes):
    assert desk.commands.add_shape(ready)
    layer = of(desk, "effect")[-1]
    if changes:
        desk.commands.set_layers([layer.id], changes, "test")
    return layer.id


def spots(desk):
    return desk.handles.shapes.spots(desk.handles.target())


def points(desk):
    return desk.handles.shapes.points(desk.handles.target())


def drag(desk, a, b, keys=NONE):
    hand = desk.handles
    QTest.mousePress(hand, LEFT, keys, a.toPoint())
    for part in (0.3, 0.7, 1):
        spot = QPointF(a.toPoint()) + QPointF(b - a) * part
        QApplication.sendEvent(hand, QMouseEvent(QEvent.Type.MouseMove, spot, hand.mapToGlobal(spot), Qt.MouseButton.NoButton, LEFT, keys))
    QTest.mouseRelease(hand, LEFT, keys, b.toPoint())


def close(a, b, by=2.0):
    return math.hypot(a.x() - b.x(), a.y() - b.y()) < by


def test_the_menu_has_them_all(desk):
    menu = QMenu()
    desk.timeline.fill_add_menu(menu)
    names = texts(next(a for a in menu.actions() if a.text() == "Shape").menu())
    assert set(names) >= {r.name for r in READY if not r.moves} | {"Draw with the pen…", "Draw freely…", "Ready to use", "See them all…"}
    pressed(menu, "Shape", "Heart")
    assert shape(desk).shape == "heart" and desk.handles.isVisible() and len(desk.editor.selected) == 1
    menu = QMenu()
    desk.timeline.fill_add_menu(menu)
    pressed(menu, "Shape", "Ready to use", next(r.name for r in READY if r.id == "morph"))
    assert shape(desk).becomes == "star" and [c.name for c in shape(desk).curves] == ["morph", "angle"]
    colors = []
    for name in ("Rectangle", "Star"):
        menu = QMenu()
        desk.timeline.fill_add_menu(menu)
        pressed(menu, "Shape", name)
        colors.append(shape(desk).color)
    assert colors[0] != colors[1]  # two of them can be told apart
    desk.handles.grab()


def test_its_corners_and_sides(desk):
    added(desk, wide=0.5, high=0.3)
    stays = spots(desk)["nw"]
    drag(desk, spots(desk)["se"], spots(desk)["se"] + QPointF(30, 20))
    assert shape(desk).wide > 0.5 and shape(desk).high > 0.3 and close(spots(desk)["nw"], stays)
    was = shape(desk)
    drag(desk, spots(desk)["w"], spots(desk)["w"] - QPointF(25, 9))
    assert shape(desk).wide > was.wide and shape(desk).high == was.high
    was, middle = shape(desk), desk.handles.shapes.edges(desk.handles.target()).boundingRect().center()
    drag(desk, spots(desk)["ne"], spots(desk)["ne"] + QPointF(20, -30), SHIFT | ALT)
    now = shape(desk)
    assert now.wide / now.high == pytest.approx(was.wide / was.high, rel=0.01) and close(desk.handles.shapes.edges(desk.handles.target()).boundingRect().center(), middle)
    desk.editor.undo()
    assert shape(desk).wide != now.wide


def test_turned_it_is_still_dragged_by_the_corner(desk):
    added(desk, wide=0.5, high=0.3, angle=40)
    stays, to = spots(desk)["sw"], spots(desk)["ne"] + QPointF(22, 14)
    drag(desk, spots(desk)["ne"], to)
    assert close(spots(desk)["sw"], stays) and close(spots(desk)["ne"], to, 3)
    top = spots(desk)["turn"]
    middle = desk.handles.shapes.edges(desk.handles.target()).boundingRect().center()
    around = middle + QPointF(-(top - middle).y(), (top - middle).x())  # a quarter to the right
    drag(desk, top, around)
    assert shape(desk).angle == pytest.approx(130, abs=3)


def test_move_it_and_select_what_is_under_the_mouse(desk):
    first = added(desk, wide=0.3, high=0.3)
    box = lambda: desk.handles.shapes.edges(desk.handles.target()).boundingRect().center()  # noqa: E731
    drag(desk, box(), QPointF(on_picture(desk, 0.25, 0.3)))
    assert (shape(desk).move_x, shape(desk).move_y) == (pytest.approx(-0.25, abs=0.01), pytest.approx(-0.2, abs=0.01))
    second = added(desk, "circle", wide=0.3, high=0.3, move_x=0.25)
    assert desk.commands.under(0.25, 0.3) == first and desk.commands.under(0.75, 0.5) == second and desk.commands.under(0.5, 0.95) is None
    QTest.mouseClick(desk.handles, LEFT, NONE, on_picture(desk, 0.25, 0.3))
    assert desk.editor.selected == {first}
    QTest.mouseClick(desk.handles, LEFT, NONE, on_picture(desk, 0.5, 0.95))
    assert not desk.editor.selected and not desk.handles.isVisible()


def test_a_line_has_two_ends(desk):
    added(desk, "line_arrow", wide=0.5)
    assert set(spots(desk)) == {"e", "w"}
    stays, to = spots(desk)["w"], spots(desk)["e"] + QPointF(-20, 55)
    drag(desk, spots(desk)["e"], to)
    assert close(spots(desk)["w"], stays) and close(spots(desk)["e"], to, 3) and shape(desk).angle > 10


def test_change_its_points(desk):
    one = added(desk, "star")
    button = next(b for b in desk.findChildren(Button) if b.isVisible() and b.text() == "Change its points")
    button.click()
    assert desk.commands.drawing == "points" and button.text() == "The points are done" and shape(desk).shape == "own" and len(points(desk)) == 10
    others = {n: p for n, p in points(desk).items() if n != "p0"}
    drag(desk, points(desk)["p0"], points(desk)["p0"] + QPointF(-30, -12))
    assert all(close(points(desk)[n], p) for n, p in others.items()) and not close(points(desk)["p0"], others["p1"], 5)
    a, b = points(desk)["p2"], points(desk)["p3"]
    QTest.mouseClick(desk.handles, LEFT, NONE, ((a + b) / 2).toPoint())
    assert len(shape(desk).path) == 11
    QTest.mouseDClick(desk.handles, LEFT, NONE, points(desk)["p3"].toPoint())
    assert any((k.in_x, k.out_x) != (0, 0) for k in shape(desk).path)
    desk.handles.grab()
    button.click()
    assert desk.commands.drawing == "" and button.text() == "Change its points" and desk.editor.selected == {one}


def test_the_pen(desk):
    desk.commands.draw("pen")
    assert desk.handles.isVisible() and desk.handles.draws_new
    for x, y in ((0.2, 0.2), (0.6, 0.25), (0.5, 0.7), (0.3, 0.6)):
        QTest.mouseClick(desk.handles, LEFT, NONE, on_picture(desk, x, y))
    QTest.keyClick(desk.handles, Qt.Key.Key_Backspace)
    desk.handles.grab()
    QTest.mouseClick(desk.handles, LEFT, NONE, on_picture(desk, 0.2, 0.2))  # on the first point: closed
    s = shape(desk)
    assert desk.commands.drawing == "" and s.shape == "own" and len(s.path) == 3 and s.closed and s.skin == "color"
    assert (s.move_x, s.move_y) == (pytest.approx(-0.1, abs=0.01), pytest.approx(-0.05, abs=0.01))
    desk.commands.draw("pen")
    drag(desk, QPointF(on_picture(desk, 0.2, 0.8)), QPointF(on_picture(desk, 0.3, 0.6)))
    drag(desk, QPointF(on_picture(desk, 0.8, 0.8)), QPointF(on_picture(desk, 0.9, 0.9)))
    QTest.keyClick(desk.handles, Qt.Key.Key_Return)
    s = shape(desk)
    assert len(s.path) == 2 and not s.closed and s.skin == "none" and s.border > 0 and any(k.out_y for k in s.path)
    desk.commands.draw("pen")
    QTest.mouseClick(desk.handles, LEFT, NONE, on_picture(desk, 0.1, 0.1))
    last = on_picture(desk, 0.4, 0.3)
    QTest.mouseClick(desk.handles, LEFT, NONE, last)
    QTest.mouseDClick(desk.handles, LEFT, NONE, last)  # ends the line there
    assert desk.commands.drawing == "" and len(shape(desk).path) in (2, 3) and not shape(desk).closed
    many = len(of(desk, "effect"))
    desk.commands.draw("pen")
    QTest.mouseClick(desk.handles, LEFT, NONE, on_picture(desk, 0.5, 0.5))
    QTest.keyClick(desk.handles, Qt.Key.Key_Escape)
    assert desk.commands.drawing == "" and len(of(desk, "effect")) == many


def test_drawing_freely(desk):
    desk.commands.draw("free")
    hand, way = desk.handles, [QPointF(on_picture(desk, 0.5 + 0.2 * math.cos(a / 9), 0.5 + 0.25 * math.sin(a / 9))) for a in range(57)]
    QTest.mousePress(hand, LEFT, NONE, way[0].toPoint())
    for spot in way:
        QApplication.sendEvent(hand, QMouseEvent(QEvent.Type.MouseMove, spot, hand.mapToGlobal(spot), Qt.MouseButton.NoButton, LEFT, NONE))
    hand.grab()
    QTest.mouseRelease(hand, LEFT, NONE, way[-1].toPoint())
    s = shape(desk)
    assert s.shape == "own" and s.closed and 5 < len(s.path) < 30 and desk.commands.drawing == ""
    assert (s.move_x, s.move_y) == (pytest.approx(0, abs=0.02), pytest.approx(0, abs=0.02))


def test_the_inspector_has_headings_and_turns_it_into_another(desk):
    one = added(desk)
    knobs = next(k for k in desk.findChildren(Knobs) if k.isVisible() and k.settings.get("kind") == "shape")
    shown = [h.text() for h in knobs._heads.values() if h.isVisibleTo(knobs)]
    assert shown[:2] == ["Shape", "Fill"] and "Comes and goes" in shown and knobs.settings["shape"] == "rect"
    box = knobs._choice_lines["becomes"].findChild(QComboBox)
    box.setCurrentIndex(box.findData("heart"))
    box.activated.emit(box.currentIndex())
    s = shape(desk)
    assert s.becomes == "heart" and [c.name for c in s.curves] == ["morph"] and [m.value for m in s.curves[0].marks] == [0, 1]
    desk.commands.turn_into([one], "")
    assert not shape(desk).curves and shape(desk).becomes == ""
    desk.commands.set_layers([one], {"shadow": 0.8, "wide": 0.77, "color": "#112233"}, "test")
    knobs._to_normal()
    assert shape(desk).shadow == 0 and shape(desk).wide == 0.77 and shape(desk).shape == "rect"  # its form stays


def test_a_clip_is_seen_inside_it(desk):
    one, item = added(desk, wide=0.5, high=0.5), desk.project.media[0]
    desk._dropped_on_preview([item.id], (0.5, 0.5))
    assert (shape(desk).skin, shape(desk).media_id) == ("file", item.id) and len(of(desk, "effect")) == 1 and not of(desk, "overlay")
    assert item.id in of(desk, "effect")[0].settings.files() and desk.editor.selected == {one}
    pause(0.2)


def test_all_of_them_can_be_drawn_in_the_preview(desk):
    for name in SHAPES:
        added(desk, next(r.id for r in READY if r.changes.get("shape", "rect") == name), high=0.4)
        assert set(spots(desk)) == ({"e", "w"} if name == "line" else {"nw", "n", "ne", "e", "se", "s", "sw", "w", "turn"}), name
        desk.handles.grab()
        desk.commands.delete()
    assert not of(desk, "effect")
