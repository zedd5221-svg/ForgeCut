"""Transitions, colors and black bars by hand: on the timeline, in the Inspector and in the Edit List."""

import pytest
from PySide6.QtCore import QPoint
from PySide6.QtWidgets import QMenu

from forgecut.core.paths import looks_dir
from forgecut.plan.effects import bars_of, color_of, transition_of
from forgecut.plan.schema import WHOLE, MadeBy
from forgecut.plan.timing import Arrangement, span

from .test_timeline import drag, edit, spot  # noqa: F401
from .test_window import pause, wait, window  # noqa: F401


def there(window, layer):  # noqa: F811
    return span(layer, Arrangement(window.project.plan))


def only(window, kind):  # noqa: F811
    found = [l for l in window.project.plan.layers if l.type == kind]
    assert len(found) == 1
    return found[0]


def cube(path, change=lambda r, g, b: (g, r, b), size=2):
    rows = [change(r / (size - 1), g / (size - 1), b / (size - 1)) for b in range(size) for g in range(size) for r in range(size)]
    path.write_text(f"LUT_3D_SIZE {size}\n" + "\n".join("%f %f %f" % row for row in rows))
    return path


def test_a_transition_by_hand(edit):  # noqa: F811
    edit.preview.show_edit_at(0.6)
    edit.commands.add_transition("slide")
    layer = only(edit, "transition")
    assert layer.clip_id == "b" and layer.locked and layer.made_by == MadeBy.MANUAL and edit.editor.selected == {layer.id}
    assert there(edit, layer) == pytest.approx((0.25, 0.75), abs=0.01)  # as long as its clips allow
    inspector = edit.side.inspector
    page = inspector.transition
    assert inspector.currentIndex() == inspector.TRANSITION and page.kind.currentData() == "slide" and "Between" in page.about.text()
    page.kind.setCurrentIndex(page.kind.findData("whip"))
    page.kind.activated.emit(0)
    page.length.box.setValue(0.2)
    layer = only(edit, "transition")
    assert layer.settings.kind == "whip" and there(edit, layer) == pytest.approx((0.4, 0.6), abs=0.01)
    page.length.reset.click()
    assert there(edit, only(edit, "transition"))[1] > 0.7
    page.length.box.setValue(0.2)

    # On the timeline: an edge changes both sides, and the whole goes to another cut
    drag(edit, spot(edit, 0.6, "transitions", -1), spot(edit, 0.7, "transitions", -1))
    assert there(edit, only(edit, "transition")) == pytest.approx((0.3, 0.7), abs=0.03)
    drag(edit, spot(edit, 0.5, "transitions"), spot(edit, 1.02, "transitions"))
    moved = only(edit, "transition")
    assert moved.clip_id == "c" and there(edit, moved) == pytest.approx((0.8, 1.2), abs=0.03)

    edit.preview.show_edit_at(0.0)
    edit.commands.add_transition("fade_black")
    edit.preview.show_edit_at(1.49)
    edit.commands.add_transition("fade_black")
    plan = edit.project.plan
    assert transition_of(plan, "a") and transition_of(plan, "c", "end") and transition_of(plan, "c")
    rows = [r.text for r in edit.side.edits.edits.rows] or None
    edit.side.tabs.setCurrentWidget(edit.side.edits)
    rows = [r.text for r in edit.side.edits.edits.rows if r.kind == "transition"]
    assert rows[0].startswith("Fade from black") and rows[1].startswith("Whip pan") and rows[2].startswith("Fade to black")
    edit.editor.select([transition_of(plan, "c").id])
    edit.commands.delete()
    assert not transition_of(edit.project.plan, "c") and len([l for l in edit.project.plan.layers if l.type == "transition"]) == 2


def test_all_transitions_the_same(edit):  # noqa: F811
    for at, kind in ((0.5, "slide"), (1.0, "whip"), (0.0, "fade_black")):
        edit.preview.show_edit_at(at)
        edit.commands.add_transition(kind)
    page = edit.side.inspector.transition
    assert not page.same.isVisibleTo(page)  # the start of the video is not a cut
    edit.editor.select([transition_of(edit.project.plan, "b").id])
    page.length.box.setValue(0.3)
    page.same.click()
    plan = edit.project.plan
    assert transition_of(plan, "c").settings.kind == "slide" and there(edit, transition_of(plan, "c")) == pytest.approx((0.85, 1.15), abs=0.01)
    assert transition_of(plan, "a").settings.kind == "fade_black"


def test_colors_by_hand(edit, tmp_path, monkeypatch):  # noqa: F811
    edit.commands.color()
    layer = only(edit, "color")
    assert layer.clip_id is None and layer.end == WHOLE and there(edit, layer) == pytest.approx((0, 1.5))
    inspector = edit.side.inspector
    page = inspector.color
    assert inspector.currentIndex() == inspector.COLOR and not page.fields["intensity"].isEnabled()
    before = edit.preview.edit_picture() if hasattr(edit.preview, "edit_picture") else None
    page.look.setCurrentIndex(next(n for n in range(page.look.count()) if page.look.itemData(n) == ("teal_orange", "")))
    page.look.activated.emit(0)
    for name, value in (("intensity", 60), ("brightness", 10), ("contrast", 20), ("saturation", -30), ("temperature", 40), ("vignette", 50), ("grain", 25)):
        page.fields[name].box.setValue(value)
    now = only(edit, "color").settings
    assert now.look == "teal_orange" and (now.intensity, now.brightness, now.contrast, now.saturation, now.temperature, now.vignette, now.grain) == (0.6, 0.1, 0.2, -0.3, 0.4, 0.5, 0.25)
    page.fields["contrast"].reset.click()
    assert only(edit, "color").settings.contrast == 0 and before is None

    # A look of the user
    file = cube(tmp_path / "My look.cube")
    monkeypatch.setattr("forgecut.ui.effect_pages.QFileDialog.getOpenFileName", lambda *_: (str(file), ""))
    page.look.setCurrentIndex(page.look.count() - 1)
    page.look.activated.emit(0)
    now = only(edit, "color").settings
    assert now.look == "custom" and now.lut == "My look.cube" and page.look.currentText() == "My look" and (looks_dir() / "My look.cube").is_file()
    (tmp_path / "bad.cube").write_text("nothing")
    page.use_file(str(tmp_path / "bad.cube"))
    assert only(edit, "color").settings == now and page.look.currentText() == "My look" and edit.timeline.facts.objectName() == "alert"

    # Another one for a single clip
    edit.editor.select(["b"])
    inspector.clip.colors.click()
    mine = color_of(edit.project.plan, "b")
    assert mine and edit.editor.selected == {mine.id} and "Only for this clip" in page.about.text() and there(edit, mine) == pytest.approx((0.5, 1.0))
    edit.commands.color({"look": "black_white"}, ["b"])
    assert color_of(edit.project.plan, "b").settings.look == "black_white" and color_of(edit.project.plan).settings.look == "custom"

    # The file of the look is gone
    (looks_dir() / "My look.cube").unlink()
    problems = edit.side.edits.problems
    edit.check_edit()
    wait(lambda: any(p.kind == "look" for p in problems.all))
    problems._fix(next(p for p in problems.all if p.kind == "look"))
    assert color_of(edit.project.plan).settings.look == "none"


def test_black_bars_and_the_shape(edit):  # noqa: F811
    edit.preview.shape_wanted.emit("wide")
    plan = edit.project.plan
    assert plan.format.width * 9 == plan.format.height * 16 and bars_of(plan).settings.ratio == 2.39 and edit.preview.shapes["wide"].isChecked()
    edit.commands.bars(1.85)
    inspector = edit.side.inspector
    assert inspector.currentIndex() == inspector.BARS and inspector.bars.ratios.currentText() == "1.85:1"
    inspector.bars.fields["ratio"].box.setValue(2.1)
    assert bars_of(edit.project.plan).settings.ratio == 2.1 and inspector.bars.ratios.currentText() == "My own"
    canvas = edit.timeline.canvas
    assert "look" in canvas.rows
    edit.preview.shape_wanted.emit("cinema")
    assert not bars_of(edit.project.plan) and edit.preview.shapes["cinema"].isChecked()
    edit.preview.shape_wanted.emit("original")
    assert edit.project.plan.format is None and edit.preview.shapes["original"].isChecked()


def test_menus_and_locked_tracks(edit):  # noqa: F811
    canvas = edit.timeline.canvas
    edit.preview.show_edit_at(0.5)
    menu = QMenu()
    edit.timeline.fill_add_menu(menu)
    named = {a.text(): a.menu() for a in menu.actions() if a.menu()}
    kinds = {a.text(): a for group in named["Transition"].actions() if group.menu() for a in group.menu().actions()}
    kinds["Fade through white"].trigger()
    next(a for a in named["Color look"].actions() if a.text() == "Warm film").trigger()
    next(a for a in menu.actions() if a.text().startswith("Black bars")).trigger()
    assert only(edit, "transition").settings.kind == "fade_white" and only(edit, "color").settings.look == "warm_film" and only(edit, "bars")
    assert list(canvas.rows)[:4] == ["video", "effects", "transitions", "look"] or list(canvas.rows)[:3] == ["video", "transitions", "look"]
    over = canvas.hit(spot(edit, 1.2, "look") - QPoint(0, 4))
    assert over.kind == "layer" and over.ids == (only(edit, "color").id,)
    canvas.viewport().grab()

    edit.commands.set_track("look", locked=True)
    edit.commands.set_track("transitions", locked=True)
    plan = edit.project.plan
    edit.commands.color({"look": "moody"})
    edit.commands.bars(1.0)
    edit.commands.add_transition("slide")
    edit.commands.set_shape("wide")
    edit.commands.set_length([only(edit, "transition").id], 0.1)
    assert edit.project.plan == plan and "locked" in edit.timeline.facts.text().lower()


def test_the_preview_shows_the_colors(edit):  # noqa: F811
    edit.preview.show_edit_at(0.2)
    seen = []
    edit.preview.edit.picture.connect(lambda *a: seen.append(a[0]))
    edit.commands.color({"look": "black_white"})
    wait(lambda: seen)
    pause(0.2)
    image = seen[-1].toImage() if hasattr(seen[-1], "toImage") else seen[-1]
    color = image.pixelColor(image.width() // 4, image.height() // 3)
    assert max(color.red(), color.green(), color.blue()) - min(color.red(), color.green(), color.blue()) < 8
