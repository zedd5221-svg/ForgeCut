"""The Layers panel, the graph and Fusion in the real window, used with the real mouse and keys."""

import pytest
from PySide6.QtCore import QPointF, Qt
from PySide6.QtGui import QImage, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QFileDialog, QMenu

from forgecut.fusion import editing
from forgecut.fusion.ready import ready as ready_ones, settings_of
from forgecut.fx import store
from forgecut.plan.effects import place
from forgecut.plan.schema import Mark
from forgecut.plan.timing import Arrangement, span
from forgecut.ui.bottom import Bottom
from forgecut.ui.timeline import fill_fusion

from .test_analysis import fake  # noqa: F401
from .test_timeline import edit  # noqa: F401
from .test_window import add, pause, wait, window  # noqa: F401

LEFT, NONE = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
CTRL, SHIFT = Qt.KeyboardModifier.ControlModifier, Qt.KeyboardModifier.ShiftModifier


def drag(widget, a, b, keys=NONE):
    QTest.mousePress(widget, LEFT, keys, a.toPoint())
    for part in (0.3, 0.7, 1):
        at = a + (b - a) * part
        QApplication.sendEvent(widget, QMouseEvent(QMouseEvent.Type.MouseMove, at, widget.mapToGlobal(at), Qt.MouseButton.NoButton, LEFT, keys))
    QTest.mouseRelease(widget, LEFT, keys, b.toPoint())


def click(widget, at, keys=NONE):
    QTest.mouseClick(widget, LEFT, keys, at.toPoint())


def layer(window, kind="effect", number=0):  # noqa: F811
    return [l for l in window.project.plan.layers if l.type == kind][number]


def names(window):  # noqa: F811
    return [r.name for r in window.layers.stack.rows if r.layer]


def there(window, one):  # noqa: F811
    return span(one, Arrangement(window.project.plan))


@pytest.fixture
def stacked(edit):  # noqa: F811
    """Three effects at the same time on the first clip, in the Layers panel."""
    edit._go_to(0.1)
    for kind in ("glow", "vhs", "transform"):
        edit.commands.add_effect(kind)
    edit.bottom.show_page(Bottom.LAYERS)
    pause(0.05)
    return edit


# The Layers panel


def test_an_effect_that_is_added_lies_on_the_selected_one(stacked):
    a, b, c = (there(stacked, l) for l in stacked.project.plan.layers if l.type == "effect")
    assert a == pytest.approx(b, abs=1e-3) and a == pytest.approx(c, abs=1e-3)
    assert names(stacked) == ["Transform", "VHS tape", "Glow"]
    assert [r.kind for r in stacked.layers.stack.rows] == ["title", "subtitles", "layer", "layer", "layer", "video", "title", "voice"]


def test_rows_are_dragged_up_and_down(stacked):
    stack = stacked.layers.stack
    at = lambda name: QPointF(150, stack.box(next(n for n, r in enumerate(stack.rows) if r.name == name)).center().y())  # noqa: E731
    drag(stack, at("Glow"), at("Transform") - QPointF(0, 14))
    assert names(stacked) == ["Glow", "Transform", "VHS tape"] and stacked.editor.undo_label == "order of the layers"
    drag(stack, at("Glow"), QPointF(150, stack.height()))  # not below the video
    assert names(stacked) == ["Transform", "VHS tape", "Glow"]
    drag(stack, at("Glow"), at("Glow") + QPointF(0, 3))  # that is a click
    assert names(stacked) == ["Transform", "VHS tape", "Glow"] and stacked.editor.selected == {layer(stacked).id}
    QTest.keyClick(stack, Qt.Key.Key_Up, CTRL)
    assert names(stacked) == ["Transform", "Glow", "VHS tape"]
    stack.to_end(True)
    assert names(stacked) == ["Glow", "Transform", "VHS tape"]
    stacked.layers.down.click()
    assert names(stacked) == ["Transform", "Glow", "VHS tape"]
    stacked.editor.undo()
    assert names(stacked) == ["Glow", "Transform", "VHS tape"]
    playhead = stacked.commands.playhead
    QTest.keyClick(stack, Qt.Key.Key_Down)
    assert stacked.editor.selected == {layer(stacked, number=2).id} and stacked.commands.playhead == playhead


def test_what_a_row_can_do(stacked):
    stack = stacked.layers.stack
    number = next(n for n, r in enumerate(stack.rows) if r.name == "VHS tape")
    now = lambda: next(l for l in stacked.project.plan.layers if l.type == "effect" and l.settings.kind == "vhs")  # noqa: E731
    click(stack, stack.part(number, "eye").center())
    assert not now().enabled
    click(stack, stack.part(number, "eye").center())
    click(stack, stack.part(number, "lock").center())
    assert now().enabled and not now().locked  # it was made by hand, so it was locked
    solid = stack.part(number, "solid")
    drag(stack, QPointF(solid.right() - 5, solid.center().y()), QPointF(solid.center().x(), solid.center().y()))
    assert now().settings.opacity == pytest.approx(0.5, abs=0.03) and stacked.editor.selected == {now().id}
    stacked.editor.undo()
    assert now().settings.opacity == 1  # one drag is one step
    menu = stack.menu_for([now().id])
    texts = [a.text() for a in menu.actions()]
    assert "Combine in Fusion" in texts and "Delete" in texts and "All the way to the front" in texts
    next(a for a in next(a for a in menu.actions() if a.text() == "Blend mode").menu().actions() if a.text().startswith("Screen")).trigger()
    assert now().settings.blend == "screen"
    time = stack.part(number, "time")
    click(stack, QPointF(time.left() + time.width() * 0.8, time.center().y()))
    assert stacked.commands.playhead == pytest.approx(0.8 * stacked.commands.order.length, abs=0.05)
    stacked.editor.apply(place(stacked.project.plan, layer(stacked).id, 0.6, 0.9), "later")
    stacked.layers.views.button(1).click()
    stacked._go_to(0.2)
    pause(0.05)
    assert names(stacked) == ["Transform", "VHS tape"]
    stacked._go_to(0.7)
    pause(0.1)
    assert names(stacked) == ["Transform", "VHS tape", "Glow"]
    stacked.layers.views.button(0).click()
    click(stack, stack.part(number, "name").center())
    stacked.layers.trash.click()
    assert names(stacked) == ["Transform", "Glow"]


def test_a_locked_track_keeps_its_layers(stacked):
    before = names(stacked)
    stacked.commands.set_track("fx", locked=True)
    stack = stacked.layers.stack
    drag(stack, QPointF(150, stack.box(4).center().y()), QPointF(150, stack.box(2).top()))
    assert names(stacked) == before and "locked" in stacked.layers.facts.text()


# The graph


def test_the_graph_comes_with_the_second_mark(edit):  # noqa: F811
    edit._go_to(0.05)
    edit.commands.add_effect("glow")
    glow, page = layer(edit).id, edit.side.inspector.effect
    edit._go_to(0.1)
    field = page.moving["strength"]
    field.mark.click()
    assert field.mark.state == "here" and not edit.graph.isVisible()
    edit._go_to(0.3)
    pause(0.05)
    assert field.mark.state == "some"
    field.box.setValue(20)  # with a mark somewhere, another value makes the second one
    curve, = layer(edit).settings.curves
    assert curve.name == "strength" and [m.value for m in curve.marks][1] == pytest.approx(0.2) and edit.graph.isVisible() and edit.bottom.graph_button.isChecked()
    assert edit.graph.title.text() == "Strength" and edit.graph.curves.curve == curve
    edit.graph.closed.emit()
    assert not edit.graph.isVisible()
    page.moving["size"].mark.click()
    assert edit.graph.isVisible()  # another mark brings it back
    edit.editor.select([])
    assert not edit.graph.isVisible()
    edit.bottom.graph_button.click()
    assert edit.graph.isVisible() and edit.graph.pages.currentIndex() == 0
    edit.editor.select([glow])
    assert edit.graph.isVisible() and edit.graph.pages.currentIndex() == 1


def test_marks_are_dragged_bent_and_taken_away(edit):  # noqa: F811
    edit._go_to(0.05)
    edit.commands.add_effect("glow")
    edit.commands.set_marks(edit.commands.target, "strength", (Mark(at=0.05, value=0.2), Mark(at=0.25, value=0.8)), "two marks")
    pause(0.1)
    curves = edit.graph.curves
    marks = lambda: layer(edit).settings.curves[0].marks  # noqa: E731
    a = curves.place_of(0)
    drag(curves, a, a + QPointF(12, -15))
    assert marks()[0].at > 0.06 and marks()[0].value > 0.22 and curves.chosen == 0
    edit.editor.undo()
    assert marks()[0] == Mark(at=0.05, value=0.2)
    curves.pick(0)
    handle = curves.handles(0)["out"]
    before = marks()[0].bend
    drag(curves, handle, handle + QPointF(15, -12))
    assert marks()[0].bend != before
    QTest.keyClick(curves, Qt.Key.Key_Up)
    assert marks()[0].value > 0.2
    next(a for a in curves.menu().actions() if a.isEnabled() and a.text()).trigger()
    middle = (curves.place_of(0) + curves.place_of(1)) / 2
    QTest.mouseDClick(curves, LEFT, NONE, QPointF(middle.x(), curves._y(0.6)).toPoint())
    assert len(marks()) == 3
    curves.setFocus()
    curves.pick(1)
    edit._delete()
    assert len(marks()) == 2 and layer(edit)
    edit._go_to(0.1)
    edit.graph.after.click()
    wait(lambda: edit.commands.playhead == pytest.approx(0.25, abs=0.02))
    edit.graph.put.click()
    assert len(marks()) == 1


def test_a_speed_ramp_changes_the_length_and_shows_in_the_graph(edit):  # noqa: F811
    edit.editor.select(["a"])
    page, before = edit.side.inspector.clip, edit.commands.order.length
    page.ramps.menu().actions()[0].trigger()
    clip = edit.project.plan.video[0]
    assert clip.settings.curves[0].name == "speed" and len(clip.settings.curves[0].marks) > 2 and edit.commands.order.length != pytest.approx(before)
    assert edit.graph.isVisible() and edit.graph.title.text() == "Speed"
    page.between.setCurrentIndex(page.between.findData("make"))
    page.between.activated.emit(page.between.currentIndex())
    page.fields["motion_blur"].box.setValue(40)
    settings = edit.project.plan.video[0].settings
    assert settings.between == "make" and settings.motion_blur == pytest.approx(0.4)
    edit._go_to(0.1)
    wait(lambda: edit.preview.screen_view.video_rect().width() > 0)
    page.ramps.menu().actions()[-1].trigger()
    assert not edit.project.plan.video[0].settings.curves


# Fusion


@pytest.fixture
def fused(edit):  # noqa: F811
    edit._go_to(0.1)
    edit.commands.add_fusion(settings_of(next(r for r in ready_ones() if r.id == "neon_title")))
    wait(lambda: edit.bottom.page == Bottom.FUSION and edit.fusion.canvas.isVisible())
    pause(0.1)
    return edit


def comp(window):  # noqa: F811
    return window.commands.fusion.settings.comp


def middle(window, node_id):  # noqa: F811
    canvas = window.fusion.canvas
    return canvas._on_screen(canvas._box(comp(window).node(node_id))).center()


def test_the_boxes_get_small_pictures_and_their_own_page(fused):
    canvas = fused.fusion.canvas
    wait(lambda: {"video", "words", "both", "result"} <= set(canvas.films))
    assert all(isinstance(p, QImage) and not p.isNull() for p in canvas.films.values())
    click(canvas, middle(fused, "words"))
    page = fused.side.inspector
    assert fused.commands.node == "words" and page.currentIndex() == page.BOX
    page.box.text.setPlainText("Hello ñ")
    assert comp(fused).node("words").settings.text == "Hello ñ"
    click(canvas, middle(fused, "both"))
    assert fused.graph.isVisible() and fused.graph.moves  # it has marks
    page.box.back.click()
    assert fused.commands.node == "" and page.currentIndex() == page.EFFECT


def test_lines_and_boxes_with_the_mouse(fused):
    canvas = fused.fusion.canvas
    at = comp(fused).node("shine")
    drag(canvas, middle(fused, "shine"), middle(fused, "shine") + QPointF(0, 40))
    assert comp(fused).node("shine").top > at.top and comp(fused).node("shine").left == pytest.approx(at.left, abs=10)
    port = lambda node, name: canvas.port_at(comp(fused).node(node), name)  # noqa: E731
    drag(canvas, port("words", "out"), port("both", "over"))
    assert editing.comes_from(comp(fused), "both", "over") == "words"
    drag(canvas, port("both", "over"), port("both", "over") + QPointF(-30, 70))  # taken off, and dropped where nothing is
    fused.fusion.finder.hide()
    assert editing.comes_from(comp(fused), "both", "over") is None
    fused.editor.undo()
    click(canvas, middle(fused, "shine"))
    canvas.setFocus()
    QTest.keyClick(canvas, Qt.Key.Key_Delete)
    assert comp(fused).node("shine") is None and fused.commands.fusion  # the box, and not the whole effect
    fused.editor.undo()
    count = len(comp(fused).nodes)
    click(canvas, middle(fused, "shine"))
    QTest.keyClick(canvas, Qt.Key.Key_D, CTRL | SHIFT)
    assert len(comp(fused).nodes) == count + 1


def test_the_search_adds_a_box(fused):
    canvas, finder = fused.fusion.canvas, fused.fusion.finder
    click(canvas, middle(fused, "words"))
    canvas.setFocus()
    fused.fusion.add.click()
    wait(finder.isVisible)
    finder.search.setText("old film")
    QTest.keyClick(finder, Qt.Key.Key_Return)
    new = next(n for n in comp(fused).nodes if n.kind == "effect" and n.settings.kind == "old_film")
    assert not finder.isVisible() and fused.commands.node == new.id and editing.comes_from(comp(fused), new.id) == "words"


def test_effects_are_combined_and_kept_as_an_own_one(stacked):
    stacked.commands.combine([l.id for l in stacked.project.plan.layers if l.type == "effect"])
    assert stacked.bottom.page == Bottom.FUSION and [n.settings.kind for n in comp(stacked).nodes if n.kind == "effect"] == ["glow", "vhs", "transform"]
    stacked.fusion._save("My stack")
    mine, = store.own("effect")
    assert mine.name == "My stack" and mine.group == "fusion" and "Saved" in stacked.fusion.facts.text()
    menu = QMenu()
    fill_fusion(menu, stacked.commands)
    assert menu.actions()[0].text().startswith("New") and menu.actions()[-1].text() == "My stack"
    menu.actions()[-1].trigger()
    assert len([l for l in stacked.project.plan.layers if l.type == "effect"]) == 2
    finder, before = stacked.fusion.finder, len(comp(stacked).nodes)  # and its boxes can come into another one
    stacked.fusion.add.click()
    wait(finder.isVisible)
    finder.search.setText("my stack")
    QTest.keyClick(finder, Qt.Key.Key_Return)
    assert len(comp(stacked).nodes) == before + 3 and stacked.editor.undo_label == "add a box"
    assert editing.comes_from(comp(stacked), "result") == stacked.commands.node


def test_a_file_for_a_box(fused, clips, monkeypatch):
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_: (str(clips / "silent.mp4"), ""))
    fused.commands.add_box("media")
    node = fused.commands.node
    fused.fusion.file_wanted.emit(False)
    wait(lambda: comp(fused).node(node).settings.media_id)
    assert fused.project.media[-1].path.name == "silent.mp4" and comp(fused).node(node).settings.media_id == fused.project.media[-1].id
    fused._box_file(False)  # the same file again: it is known
    assert len(fused.project.media) == 2


def test_a_box_is_dragged_on_the_preview(fused):
    fused.commands.pick_node("words")
    handles = fused.handles
    wait(handles.isVisible)
    kind, box, _ = handles.target()
    point = handles._point()
    assert kind == "box" and box.id == "words"
    drag(handles, point, point + QPointF(40, 30))
    moved = comp(fused).node("words").settings
    assert moved.x > 0.03 and moved.y > 0.03


def test_the_panel_without_an_effect(edit):  # noqa: F811
    edit.bottom.show_page(Bottom.FUSION)
    edit.editor.select([])
    assert edit.commands.fusion is None and edit.fusion.pages.currentIndex() == 0
    edit._go_to(0.1)
    edit.commands.add_fusion()
    assert [n.kind for n in comp(edit).nodes] == ["video", "result"] and edit.fusion.pages.currentIndex() == 1
    edit.editor.undo()
    assert edit.fusion.pages.currentIndex() == 0


def test_every_kind_of_layer_can_be_painted_and_selected(edit):  # noqa: F811
    """Also those that have no marks, in every panel."""
    do, media = edit.commands, edit.project.media[0].id
    edit.bottom.show_page(Bottom.LAYERS)
    edit._go_to(0.2)
    do.add_effect("glow")
    do.add_fusion(settings_of(ready_ones()[0]))
    do.add_overlay()
    do.add_zoom()
    do.add_graphic()
    do.color()
    do.bars()
    do.clean_sound()
    do.add_transition()
    do.add_sound(edit.project.media[0], music=True)
    do.add_sound(edit.project.media[0], music=False, at=0.4)
    kinds = {l.type for l in edit.project.plan.layers}
    assert kinds >= {"caption", "effect", "overlay", "zoom", "graphic", "color", "bars", "cleanup", "transition", "music", "sound"}, kinds
    assert media
    for page in (Bottom.TIMELINE, Bottom.LAYERS, Bottom.FUSION):
        edit.bottom.show_page(page)
        edit.bottom._wanted = True
        for one in (*edit.project.plan.video, *edit.project.plan.layers):
            edit.editor.select([one.id])
            assert not edit.bottom.grab().isNull() and not edit.side.inspector.grab().isNull()
            if page == Bottom.LAYERS and one.type in ("effect", "overlay", "color", "bars", "music", "sound", "cleanup"):
                assert edit.layers.stack.menu_for([one.id]).actions()
    assert all(r.name for r in edit.layers.stack.rows)


def test_every_ready_one_gets_its_small_pictures(edit, caplog):  # noqa: F811
    """Through the whole way of the window: also those that need the person."""
    edit.bottom.show_page(Bottom.FUSION)
    seen = {}
    edit.fusion.small.got.connect(seen.__setitem__)
    for one in ready_ones():
        edit._go_to(0.1)
        edit.editor.select([])
        assert edit.commands.add_effect("fusion", settings_of(one))
        now = [l for l in edit.project.plan.layers if l.type == "effect"][-1].id
        edit._go_to(0.4)
        wait(lambda: now in seen or "could not be made" in caplog.text)
        assert "could not be made" not in caplog.text, one.id
        assert "result" in seen[now], one.id


def test_closing_while_small_pictures_are_made(edit):  # noqa: F811
    """The thread ends before the window is gone, and asking later does nothing."""
    edit.bottom.show_page(Bottom.FUSION)
    edit._go_to(0.1)
    edit.commands.add_effect("fusion", settings_of(next(r for r in ready_ones() if r.id == "title_behind")))
    small = edit.fusion.small
    wait(lambda: small._thread is not None)
    small.close()
    assert not small._thread.is_alive()
    old = small._thread
    edit._go_to(0.5)
    pause(0.3)
    assert small._thread is old
