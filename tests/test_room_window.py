"""Nulls and the camera in the real window: the menus, the Inspector, the Layers panel and the mouse on the preview."""

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtGui import QWheelEvent
from PySide6.QtWidgets import QApplication, QMenu

from forgecut.fx import KINDS as EFFECTS
from forgecut.plan.cameras import MOVES, NULLS
from forgecut.plan.schema import Track
from forgecut.plan.timing import Arrangement, span
from forgecut.ui.bottom import Bottom
from forgecut.ui.inspector import Inspector

from .test_analysis import fake  # noqa: F401
from .test_overlays_window import drag, on_picture
from .test_timeline import edit  # noqa: F401
from .test_window import add, pause, wait, window  # noqa: F401

TITLE = next(k for k, v in EFFECTS.items() if v.group == "title")


def of(window, kind):  # noqa: F811
    return [l for l in window.project.plan.layers if l.type == kind]


def there(window, layer):  # noqa: F811
    return span(layer, Arrangement(window.project.plan))


def texts(menu):
    return [a.text() for a in menu.actions() if not a.isSeparator()]


def pressed(menu, *names):
    """Goes down the menus with these names, and presses the last one."""
    for name in names[:-1]:
        menu = next(a for a in menu.actions() if a.text() == name).menu()
        menu.aboutToShow.emit()
    next(a for a in menu.actions() if a.text() == names[-1]).trigger()


@pytest.fixture
def room(edit):  # noqa: F811
    """A picture and a title at the same time."""
    edit._go_to(0.2)
    edit.commands.add_overlay()
    over = of(edit, "overlay")[0].id
    edit.commands.set_layers([over], {"x": 0.3, "y": 0.4, "size": 0.3, "turn": 0, "enter": "none"}, "test")
    edit.editor.select([])
    edit.commands.add_effect(TITLE)
    edit._go_to(0.4)
    wait(lambda: not edit.preview.screen_view.video_rect().isNull())
    return edit


def test_a_null_for_what_is_selected(room):
    over, title = of(room, "overlay")[0], of(room, "effect")[0]
    room.editor.select([over.id, title.id])
    menu = QMenu()
    room.timeline.fill_add_menu(menu)
    assert "Null for the 2 selected layers" in texts(menu) and "Camera" in texts(menu)
    pressed(menu, "Null for the 2 selected layers", NULLS["spins"].name)
    null = of(room, "null")[0]
    assert room.editor.selected == {null.id} and room.editor.undo_label == "add null"
    assert {l.follows.id for l in (*of(room, "overlay"), *of(room, "effect"))} == {null.id}
    assert there(room, null) == pytest.approx((min(there(room, over)[0], there(room, title)[0]), max(there(room, over)[1], there(room, title)[1])))
    assert null.settings.x == pytest.approx((0.3 + title.settings.x) / 2, abs=0.001)
    page = room.side.inspector
    assert page.currentIndex() == Inspector.NULL and page.null.who.text() == "2 layers"
    page.null.show_them.click()
    assert room.editor.selected == {over.id, title.id}
    room.editor.undo()
    assert not of(room, "null") and of(room, "overlay") == [over]  # one step


def test_follow_a_null_and_let_it_go(room):
    over = of(room, "overlay")[0]
    room.editor.select([])
    room.commands.add_null()
    null = of(room, "null")[0]
    assert not of(room, "overlay")[0].follows
    room.commands.set_layers([null.id], {"name": "Middle"}, "name of the null")
    room.editor.select([over.id])
    box = room.side.inspector.over.room.follows
    assert [box.itemText(n) for n in range(box.count())] == ["Follows nobody", "Follows Middle", "Follow a new null"] and box.currentIndex() == 0
    box.setCurrentIndex(1)
    box.activated.emit(1)
    assert of(room, "overlay")[0].follows.id == null.id
    room.commands.set_layers([null.id], {"x": 0.7, "size": 2.0}, "test")
    room.editor.select([null.id])
    room.commands.delete()  # what followed it stays where it is
    free = of(room, "overlay")[0]
    assert free.follows is None and not of(room, "null")
    assert (free.settings.x, free.settings.size) == (pytest.approx(0.7 - 0.4, abs=0.01), pytest.approx(0.6, abs=0.01))
    room.editor.undo()
    room.commands.follow([over.id], None)
    assert of(room, "overlay")[0].settings.size == pytest.approx(0.6, abs=0.01)
    room.editor.select([null.id])
    room.commands.follow([null.id], null.id)
    assert of(room, "null")[0].follows is None  # never itself


def test_the_moves_of_the_camera(room):
    menu = QMenu()
    room.timeline.fill_add_menu(menu)
    pressed(menu, "Camera", MOVES["orbit"].name)
    camera = of(room, "camera")[0]
    page = room.side.inspector.camera
    assert room.side.inspector.currentIndex() == Inspector.CAMERA and page.moves.choice.currentData() == "orbit"
    before = max(m.value for m in camera.settings.curves[0].marks)
    page.moves.more.click()
    assert max(m.value for m in of(room, "camera")[0].settings.curves[0].marks) == pytest.approx(before * 1.25)
    page.lens.setCurrentIndex(0)
    page.lens.activated.emit(0)
    page.moves.choice.setCurrentIndex(page.moves.choice.findData("push_in"))
    page.moves.choice.activated.emit(0)
    now = of(room, "camera")[0].settings
    assert now.move == "push_in" and now.lens == 18 and [c.name for c in now.curves] == ["z"]
    page.fields["blur"].changed.emit(0.5)
    page.focus_video.click()
    now = of(room, "camera")[0].settings
    assert (now.blur, now.focus) == (0.5, now.behind)
    page.whole.click()
    assert of(room, "camera")[0].clip_id is None and not page.times.isVisible()
    page.whole.click()
    assert of(room, "camera")[0].clip_id
    page.fields["turn"].marked.emit()
    assert "turn" in [c.name for c in of(room, "camera")[0].settings.curves]
    page.way.setCurrentIndex(1)
    page.way.activated.emit(1)
    page.edge.setCurrentIndex(2)
    page.edge.activated.emit(2)
    now = of(room, "camera")[0].settings
    assert (now.way, now.edge) == ("head", "black")


def test_every_move_can_be_added_from_the_menu(room):
    for move in MOVES:
        assert room.commands.add_camera(move) and of(room, "camera")[-1].settings.move == move
    assert room.commands.add_camera("handheld", whole=True) and of(room, "camera")[-1].clip_id is None
    for kind in NULLS:
        room.editor.select([])
        assert room.commands.add_null(kind)
    named = [l.settings.name for l in of(room, "null")]
    assert len(set(named)) == len(named)
    room.timeline.canvas.grab()


def test_a_layer_that_stays_on_the_screen(room):
    over = of(room, "overlay")[0]
    room.commands.add_camera("free")
    room.commands.set_layers([of(room, "camera")[0].id], {"x": 0.8}, "test")
    room.editor.select([over.id])
    assert room.commands.seen(over).spot(0.3, 0.4, room.commands.shape)[0] == pytest.approx(0.0, abs=0.01)
    page = room.side.inspector.over.room
    page.flat.click()
    assert of(room, "overlay")[0].flat and room.commands.seen(of(room, "overlay")[0]) is None
    page.fields["depth"].changed.emit(2.0)
    assert of(room, "overlay")[0].settings.depth == 2 and room.commands.seen(of(room, "overlay")[0]).grown(0.5, 0.5, room.commands.shape) < 1


def test_the_layers_panel_shows_them(room):
    room.commands.add_camera("free")
    room.editor.select([of(room, "overlay")[0].id])
    room.bottom.show_page(Bottom.LAYERS)
    room.layers.null.click()
    pause(0.05)
    rows = room.layers.stack.rows
    assert rows[0].kind == "title" and [r.layer.type for r in rows[1:3]] == ["camera", "null"]
    assert any(r.name.endswith("↳ Null") for r in rows)
    room.layers.stack.grab()
    menu = room.layers.stack.menu_for([of(room, "overlay")[0].id])
    follow = next(a for a in menu.actions() if a.text() == "Follow").menu()
    assert texts(follow) == ["Nobody", "Null", "A new null"] and [a.isChecked() for a in follow.actions()[:2]] == [False, True]
    pressed(follow, "Nobody")
    assert of(room, "overlay")[0].follows is None
    assert set(texts(room.layers.camera_menu)) > {"Orbit", "Dolly zoom", "Over the whole video"}


def test_drag_a_null_and_the_camera_on_the_preview(room):
    over = of(room, "overlay")[0]
    room.editor.select([over.id])
    room.commands.add_null()
    room.handles.refresh()
    assert room.handles.isVisible()
    room.handles.grab()
    drag(room, on_picture(room, 0.3, 0.4), on_picture(room, 0.45, 0.6))
    null = of(room, "null")[0]
    assert (null.settings.x, null.settings.y) == (pytest.approx(0.45, abs=0.02), pytest.approx(0.6, abs=0.02))
    spot = QPointF(on_picture(room, 0.45, 0.6))
    turn = lambda: QApplication.sendEvent(room.handles, QWheelEvent(spot, room.handles.mapToGlobal(spot), QPoint(), QPoint(0, 240), Qt.MouseButton.NoButton, Qt.KeyboardModifier.NoModifier, Qt.ScrollPhase.NoScrollPhase, False))  # noqa: E731
    turn()
    assert of(room, "null")[0].settings.size > 1.1
    room.commands.add_camera("free")
    room.handles.refresh()
    room.handles.grab()
    drag(room, on_picture(room, 0.5, 0.5), on_picture(room, 0.3, 0.5))
    camera = of(room, "camera")[0].settings
    assert camera.x == pytest.approx(0.7, abs=0.02) and camera.y == pytest.approx(0.5, abs=0.02)
    turn()
    assert of(room, "camera")[0].settings.z == pytest.approx(0.2)


def test_an_overlay_is_dragged_where_the_camera_sees_it(room):
    over = of(room, "overlay")[0]
    room.commands.add_camera("free")
    room.commands.set_layers([of(room, "camera")[0].id], {"x": 0.35, "y": 0.45, "z": 0.7, "tilt_y": 20}, "test")
    room.editor.select([over.id])
    room.handles.refresh()
    shape = room.commands.shape
    a = room.commands.seen(over).spot(0.3, 0.4, shape)
    assert room.commands.overlay_under(*a) == over.id
    b = a[0] + 0.12, a[1] + 0.1
    drag(room, on_picture(room, *a), on_picture(room, *b))
    now = of(room, "overlay")[0]
    assert room.commands.seen(now).spot(now.settings.x, now.settings.y, shape) == pytest.approx(b, abs=0.02)


def test_a_locked_camera_track(room):
    plan = room.project.plan
    room.editor.apply(plan.changed(tracks=plan.tracks.model_copy(update={"room": Track(locked=True)})), "lock")
    assert not room.commands.add_camera() and not room.commands.add_null() and not of(room, "camera")
