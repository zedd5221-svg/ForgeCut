"""Paper graphics in the real window: by hand, in the Inspector, on the timeline, and as a genre in Auto Edit."""

import pytest
from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest

from forgecut.auto import graphics
from forgecut.captions.look import look_for, look_of
from forgecut.plan.edits import turn
from forgecut.plan.schema import GenreUse, MadeBy
from forgecut.plan.timing import Arrangement, span
from forgecut.ui.genres import chosen_of

from .test_analysis import fake  # noqa: F401
from .test_auto_window import ready  # noqa: F401
from .test_genres_window import auto_now, dialog  # noqa: F401
from .test_timeline import ALT, drag, edit  # noqa: F401
from .test_window import pause, wait, window  # noqa: F401


def papers(window):  # noqa: F811
    return [l for l in window.project.plan.layers if l.type == "graphic"]


def place_of(window, layer):  # noqa: F811
    return span(layer, Arrangement(window.project.plan))


def test_a_graphic_by_hand(edit):  # noqa: F811
    canvas, inspector = edit.timeline.canvas, edit.side.inspector
    page = inspector.graphic
    assert "graphics" not in canvas.rows
    edit.preview.show_edit_at(0.2)
    edit.commands.add_graphic("list")
    layer = papers(edit)[0]
    assert layer.locked and layer.made_by == MadeBy.MANUAL and edit.editor.selected == {layer.id} and "graphics" in canvas.rows
    assert inspector.currentIndex() == inspector.GRAPHIC and [r.text.text() for r in page.rows if r.isVisibleTo(page)] == ["First", "Second", "Third"]
    assert not page.place.isVisibleTo(page) and not page.subtitles.isChecked() and not page.same.isVisibleTo(page)
    box = page.rows[1].text
    box.setFocus()
    box.selectAll()
    QTest.keyClick(box, Qt.Key.Key_Delete)
    assert box.text() == "" and papers(edit)[0].settings.texts[1].text == "Second"  # while something else is written
    QTest.keyClicks(box, "Two words ")
    assert box.text() == "Two words " and papers(edit)[0].settings.texts[1].text == "Two words"
    page.rows[2].remove.click()
    assert [t.text for t in papers(edit)[0].settings.texts] == ["First", "Two words"] and not page.rows[2].isVisibleTo(page)
    page.more.click()
    assert [t.text for t in papers(edit)[0].settings.texts] == ["First", "Two words", "Number 3"]
    start = place_of(edit, layer)[0]
    page.rows[0].at.setValue(start + 0.25)
    assert papers(edit)[0].settings.texts[0].at == pytest.approx(0.25, abs=0.01) and papers(edit)[0].settings.texts[1].text == "Two words"
    before = papers(edit)[0].settings.seed
    page.other.click()
    assert papers(edit)[0].settings.seed == before + 1
    page.subtitles.click()
    assert papers(edit)[0].settings.subtitles
    page.kind.setCurrentIndex(page.kind.findData("behind"))
    page.kind.activated.emit(0)
    now = papers(edit)[0].settings
    assert now.kind == "behind" and len(now.texts) == 3 and sum(r.isVisibleTo(page) for r in page.rows) == 1 and page.place.isVisibleTo(page) and not page.more.isVisibleTo(page)
    page.fields["lower"].box.setValue(12)
    page.colors["color"].picked.emit("#FF8800")
    assert papers(edit)[0].settings.lower == 0.12 and papers(edit)[0].settings.color == "#FF8800"
    QTest.keyClick(edit, Qt.Key.Key_Delete)
    assert not papers(edit) and "graphics" not in canvas.rows and edit.editor.undo_label == "delete graphic"


def test_drag_it_on_the_timeline(edit):  # noqa: F811
    canvas = edit.timeline.canvas
    edit.preview.show_edit_at(0)
    edit.commands.add_graphic("frame")
    edit.commands.place_layer(papers(edit)[0].id, 0.1, 0.7)
    layer = papers(edit)[0]
    middle = canvas._bar_box(canvas._bar(layer.id)).center().toPoint()
    drag(edit, middle, middle + QPoint(round(0.5 * canvas.zoom), 0), ALT)  # into the next clip
    now = papers(edit)[0]
    assert place_of(edit, now) == (pytest.approx(0.6, abs=0.03), pytest.approx(1.2, abs=0.03)) and now.clip_id == "b"
    edge = canvas._bar_box(canvas._bar(layer.id))
    right = QPoint(round(edge.right()) - 2, middle.y())
    drag(edit, right, right - QPoint(round(0.3 * canvas.zoom), 0), ALT)
    assert place_of(edit, papers(edit)[0]) == (pytest.approx(0.6, abs=0.03), pytest.approx(0.9, abs=0.04))
    edit.commands.set_track("graphics", locked=True)
    edit.commands.add_graphic()
    assert len(papers(edit)) == 1 and "Graphics track is locked" in edit.timeline.facts.text()


def test_the_same_look_for_all(edit):  # noqa: F811
    for at in (0, 0.8):
        edit.preview.show_edit_at(at)
        edit.commands.add_graphic("frame")
    page = edit.side.inspector.graphic
    edit.commands.set_layers([papers(edit)[1].id], {"paper": "#FFFFFF", "font": "Arial"}, "look")
    assert page.same.isVisibleTo(page) and page.font.currentText() == "Arial"
    page.same.click()
    assert {(l.settings.paper, l.settings.font) for l in papers(edit)} == {("#FFFFFF", "Arial")} and len({l.settings.seed for l in papers(edit)}) == 2


def test_it_is_in_the_edit_list(edit):  # noqa: F811
    edit.preview.show_edit_at(0.6)
    edit.commands.add_graphic("list")
    layer = papers(edit)[0]
    edit.commands.place_layer(layer.id, 0, 1.4)
    edit.side.tabs.setCurrentWidget(edit.side.edits)
    rows = edit.side.edits.edits
    rows.refresh()
    assert [r.text for r in rows.rows if r.kind == "graphic"] == ["“First, Second, Third”, page with a list"]
    edit.editor.apply(turn(edit.project.plan, [layer.id], False), "turn off")
    assert "graphics" not in edit.timeline.canvas.rows


def test_mark_an_important_word(edit):  # noqa: F811
    line = next(l for l in edit.project.plan.layers if l.type == "caption")
    page = edit.side.inspector.caption
    edit.editor.select([line.id])
    assert not page.words._rows[0][3].isVisibleTo(page)  # this style has no color for them
    edit.commands.restyle(look_for("small_words", False), "style")
    line = next(l for l in edit.project.plan.layers if l.type == "caption")
    edit.editor.select([line.id])
    star = page.words._rows[1][3]
    assert star.isVisibleTo(page) and page.look.colors["highlight"].isEnabled() and page.look.colors["highlight"].toolTip().startswith("Important words")
    star.click()
    now = next(l for l in edit.project.plan.layers if l.id in edit.editor.selected)
    assert [w.strong for w in now.settings.words][:2] == [False, True] and look_of(now.settings)["style"] == "small_words"
    page.words._rows[1][3].click()
    assert not any(w.strong for l in edit.project.plan.layers if l.type == "caption" for w in l.settings.words)


def test_the_genre_sets_up_a_reel_and_makes_the_paper(ready, dialog, monkeypatch):  # noqa: F811
    monkeypatch.setattr(graphics, "SHORTEST", 0.5)  # the video of the tests is only two seconds long
    monkeypatch.setattr(graphics, "person_in", lambda *_: (True, 0.3))
    assert not dialog.graphics.isEnabled() and "Choose a genre" in dialog.graphics.toolTip()
    dialog.set_genre(chosen_of(GenreUse(id="paper_collage", name="Paper Collage")))
    assert dialog.shape == "reel" and dialog.options().style == "small_words" and dialog.graphics.isEnabled() and dialog.options().graphics
    dialog.set_genre(chosen_of(GenreUse(id="vlog", name="Vlog")))
    assert dialog.shape == "same" and not dialog.graphics.isEnabled()
    dialog.shapes.button(1).click()  # by the user, so it stays
    dialog.set_genre(chosen_of(GenreUse(id="paper_collage", name="Paper Collage")))
    dialog.set_genre(chosen_of(GenreUse(id="vlog", name="Vlog")))
    assert dialog.shape == "reel"
    dialog.set_genre(chosen_of(GenreUse(id="paper_collage", name="Paper Collage")))
    dialog.cut.setChecked(False)
    auto_now(ready)
    plan = ready.project.plan
    assert plan.format.height > plan.format.width and papers(ready) and {l.settings.style for l in plan.layers if l.type == "caption"} == {"small_words"}
    assert "graphic" in dialog._details.text() and ready.settings.get("auto_edit")["graphics"] is True
    ready.auto.hide()
    pause(0.1)
