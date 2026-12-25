"""The Inspector, the edit list, the transcript, the review, the problems and the versions in the real window."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtGui import QTextCursor
from PySide6.QtTest import QTest

from forgecut.analysis.result import Analysis, Line, Span, Transcript
from forgecut.analysis.result import Word as Said
from forgecut.plan.schema import ClipSettings, MadeBy
from forgecut.plan.timing import Arrangement
from forgecut.ui.rows import icon_box

from .test_analysis import fake  # noqa: F401
from .test_timeline import LEFT, NONE, click, edit, spot  # noqa: F401
from .test_window import pause, wait, window  # noqa: F401


def show(window, view):  # noqa: F811
    """Open a tab of the right side."""
    window.side.tabs.setCurrentWidget(window.side.edits if view in window.side.edits.views.children() else view)
    if view in window.side.edits.views.children():
        window.side.edits.show_view(view)
    pause()
    return view


def press_row(rows, number, button=None, twice=False):
    box = rows.visualRect(rows.rows.index(number))
    count = len(rows.rows.look(number).icons)
    at = icon_box(box, count, button).center() if button is not None else box.topLeft() + type(box.topLeft())(30, 12)
    (QTest.mouseDClick if twice else QTest.mouseClick)(rows.viewport(), LEFT, NONE, at)


def clip(window, id):  # noqa: F811
    return Arrangement(window.project.plan).clip(id)


# The Inspector


def test_the_inspector_follows_the_selection(edit):
    inspector = edit.side.inspector
    assert inspector.currentIndex() == inspector.FACTS
    click(edit, spot(edit, 0.25))
    assert inspector.currentIndex() == inspector.CLIP and inspector.clip.title.text() == "normal's [1]"
    click(edit, spot(edit, 0.25, "subtitles"))
    assert inspector.currentIndex() == inspector.CAPTION and inspector.caption.line.text.toPlainText() == "hello my frend"
    edit.editor.select(["gone"])
    assert inspector.currentIndex() == inspector.CUT and "Silence" in inspector.cut.about.text()
    edit.editor.select(["a", "gone"])
    assert inspector.currentIndex() == inspector.MIXED and "2 things" in inspector.mixed.title.text()
    edit.editor.select([])
    assert inspector.currentIndex() == inspector.FACTS


def test_settings_of_a_clip_and_their_reset(edit):
    page = edit.side.inspector.clip
    edit.editor.select(["a"])
    speed = page.fields["speed"]
    assert not speed.reset.isEnabled()
    speed.box.setValue(2)
    assert clip(edit, "a").settings.speed == 2 and clip(edit, "a").length == pytest.approx(0.25) and edit.preview.edit.length == pytest.approx(1.25, abs=0.04)
    assert clip(edit, "a").edit.made_by == MadeBy.MANUAL and speed.reset.isEnabled()
    page.fields["volume"].slide.setValue(250)
    assert clip(edit, "a").settings.volume == pytest.approx(0.5, abs=0.01)
    speed.reset.click()
    assert clip(edit, "a").settings.speed == 1 and clip(edit, "a").settings.volume == pytest.approx(0.5, abs=0.01)
    page.fields["left"].box.setValue(30)
    page.fields["right"].box.setValue(90)  # more than what is left
    crop = clip(edit, "a").settings.crop
    assert crop.left == 0.3 and crop.left + crop.right <= 0.951
    page.reset.click()
    assert clip(edit, "a").settings == ClipSettings() and not page.reset.isEnabled()


def test_dragging_a_slider_is_one_step(edit):
    before = edit.project.plan
    edit.editor.select(["a", "b"])
    slide = edit.side.inspector.clip.fields["scale"].slide
    for value in range(600, 700, 5):
        slide.setValue(value)
    assert clip(edit, "a").settings.scale == clip(edit, "b").settings.scale > 1.2 and clip(edit, "c").settings.scale == 1
    edit.editor.undo()
    assert edit.project.plan == before


def test_the_picture_changes_with_the_settings(edit):
    edit.editor.select(["a"])
    edit.preview.show_edit_at(0.1)
    wait(lambda: edit.preview.screen_view._image is not None)
    pause(0.3)
    before = edit.preview.screen_view._image
    edit.side.inspector.clip.fields["scale"].box.setValue(40)
    wait(lambda: edit.preview.screen_view._image != before)
    image = edit.preview.screen_view._image
    assert image.pixelColor(3, 3).lightness() < 8 < image.pixelColor(image.width() // 2, image.height() // 2).lightness()


def test_trim_by_numbers(edit):
    page = edit.side.inspector.clip
    edit.editor.select(["a"])
    page.end.setValue(0.3)
    assert clip(edit, "a").edit.end == pytest.approx(0.3) and page.end.value() == pytest.approx(0.3)
    assert "0.3 s" in page.about.text()


def test_the_time_of_every_word(edit):
    edit.editor.select([edit.project.plan.layers[0].id])
    page = edit.side.inspector.caption
    pause()
    rows = [r for r in page.words._rows if not r[0].isHidden()]
    assert [r[0].text() for r in rows] == ["hello", "my", "frend"]
    rows[1][1].setValue(0.25)
    word = edit.project.plan.layers[0].settings.words[1]
    assert word.start == pytest.approx(0.25) and edit.project.plan.layers[0].locked
    rows[1][2].setValue(5)  # not over the next word
    assert edit.project.plan.layers[0].settings.words[1].end <= edit.project.plan.layers[0].settings.words[2].start + 1e-6


def test_a_look_for_one_subtitle_and_then_for_all(edit):
    first, last = (l.id for l in edit.project.plan.layers)
    edit.editor.select([first])
    page = edit.side.inspector.caption
    page.look.changed.emit({"y": 0.3}, "place")
    sizes = {l.id: l.settings.y for l in edit.project.plan.layers}
    assert sizes[first] == 0.3 != sizes[last]
    page.for_all.click()
    assert {l.settings.y for l in edit.project.plan.layers} == {0.3}


def test_a_locked_track_is_not_changed(edit):
    edit.commands.set_track("video", locked=True)
    edit.editor.select(["a"])
    before = edit.project.plan
    edit.side.inspector.clip.fields["speed"].box.setValue(2)
    assert edit.project.plan == before


# The edit list


def rows_of(panel):
    return [(r.kind, r.text) for r in panel.list.rows.rows]


def test_the_list_shows_filters_and_searches(edit):
    panel = show(edit, edit.side.edits.edits)
    assert rows_of(panel) == [("caption", "hello my frend"), ("cut", "Removed part, 0.5 s"), ("caption", "good bye frend")]
    panel.kind.setCurrentIndex(panel.kind.findData("cut"))
    assert rows_of(panel) == [("cut", "Removed part, 0.5 s")]
    panel.kind.setCurrentIndex(0)
    panel.search.setText("GOOD")
    assert rows_of(panel) == [("caption", "good bye frend")] and panel.count.text() == "1 of 3"
    panel.search.setText("nothing like this")
    assert panel.count.text() == "Nothing matches"
    panel.search.clear()
    panel.maker.setCurrentIndex(panel.maker.findData(MadeBy.MANUAL))
    assert rows_of(panel) == []
    edit.commands.set_clips(["b"], {"speed": 1.5}, "speed")
    assert rows_of(panel) == [("clip", "Speed 1.5x")]


def test_a_click_on_a_row_goes_there(edit):
    panel = show(edit, edit.side.edits.edits)
    press_row(panel.list, 2)
    assert edit.editor.selected == {edit.project.plan.layers[1].id} and edit.preview.edit_position == pytest.approx(1.1, abs=0.04)
    click(edit, spot(edit, 0.25, "subtitles"))
    assert panel.list.chosen() == [0]
    press_row(panel.list, 1, twice=True)
    assert edit.side.tabs.currentWidget() is edit.side.inspector


def test_the_buttons_of_a_row(edit):
    panel = show(edit, edit.side.edits.edits)
    press_row(panel.list, 1, button=0)  # the cut is off: its part plays again
    assert Arrangement(edit.project.plan).length == pytest.approx(2.0) and not panel.list.rows.rows[1].on
    press_row(panel.list, 1, button=0)
    assert Arrangement(edit.project.plan).length == pytest.approx(1.5)
    assert panel.list.rows.rows[1].locked  # changed by hand
    press_row(panel.list, 1, button=1)
    assert not next(e for e in edit.project.plan.video if e.id == "gone").locked
    press_row(panel.list, 1, button=2)
    assert all(e.type == "clip" for e in edit.project.plan.video) and Arrangement(edit.project.plan).length == pytest.approx(2.0)
    press_row(panel.list, 0, button=2)
    assert len(edit.project.plan.layers) == 1


def test_all_of_one_type_and_several_at_once(edit):
    panel = show(edit, edit.side.edits.edits)
    panel.kind.setCurrentIndex(panel.kind.findData("caption"))
    panel.all_off.click()
    assert not any(l.enabled for l in edit.project.plan.layers) and panel.all_off.text() == "Turn all on"
    panel.all_off.click()
    assert all(l.enabled for l in edit.project.plan.layers)
    panel.list.setFocus()
    panel.list.selectAll()
    assert panel.many.isVisible() and len(edit.editor.selected) == 2
    edit._delete()
    assert not edit.project.plan.layers


def test_a_clip_that_is_turned_off_can_be_seen_and_come_back(edit):
    edit.commands.turn(["b"], False)
    assert Arrangement(edit.project.plan).length == pytest.approx(1.0)
    edit.editor.select(["b"])
    assert edit.side.inspector.currentIndex() == edit.side.inspector.CUT
    edit.side.inspector.cut.back.click()
    assert Arrangement(edit.project.plan).length == pytest.approx(1.5)


# The transcript


@pytest.fixture
def spoken(edit):
    media = edit.project.media[0]
    words = tuple(Said(text=f" {w}", start=n * 0.25 + 0.02, end=n * 0.25 + 0.2, sure=1) for n, w in enumerate("zero one two three four five six seven".split()))
    found = Analysis(cuts=(), motion=(1.0,) * 40, black=(), beats=(), transcript=Transcript(language="en", asked="auto", model="base", lines=(Line(words=words),)))
    edit.analyzer._results[media.id] = found
    edit.side.tabs.setCurrentWidget(edit.side.subtitles)
    edit.side.subtitles.segments.button(1).click()
    view = edit.side.subtitles.transcript
    view.refresh()
    pause()
    return view


def choose(view, first, last):
    cursor = view.text.textCursor()
    cursor.setPosition(view._starts[first])
    cursor.setPosition(view._starts[last] + len(view.words[last].text), QTextCursor.MoveMode.KeepAnchor)
    view.text.setTextCursor(cursor)


def test_delete_words_in_the_text(edit, spoken):
    assert spoken.text.toPlainText().split() == "zero one two three four five six seven".split()
    assert [w.on for w in spoken.words] == [True, True, False, False, True, True, True, True]
    choose(spoken, 4, 5)
    assert spoken.chosen() == [4, 5] and spoken.remove_button.isEnabled() and not spoken.back_button.isEnabled()
    spoken.text.setFocus()
    QTest.keyClick(spoken.text, Qt.Key.Key_Delete)
    assert Arrangement(edit.project.plan).length == pytest.approx(1.0, abs=0.06)
    assert [w.on for w in spoken.words] == [True, True, False, False, False, False, True, True]
    assert spoken.chosen() == [4, 5] and spoken.back_button.isEnabled()
    spoken.back_button.click()
    assert Arrangement(edit.project.plan).length == pytest.approx(1.5, abs=0.06)
    edit.editor.undo()
    edit.editor.undo()
    assert Arrangement(edit.project.plan).length == pytest.approx(1.5)


def test_a_click_on_a_word_shows_its_moment(edit, spoken):
    spoken.text.clicked.emit(spoken._starts[6] + 1)
    assert edit.preview.edit_position == pytest.approx(1.02, abs=0.04)
    spoken.follow(1.05)
    assert spoken._now == 6
    spoken.text.clicked.emit(spoken._starts[2] + 1)
    assert edit.editor.selected == {"gone"}


# Review


def test_review_keep_fix_and_remove(edit):
    edit.commands.set_clips(["c"], {"speed": 1.0}, "x")
    edit.review_edits()
    bar = edit.review
    assert bar.isVisible() and bar.stops == [("gone",)] and edit.preview.playing and edit.editor.selected == {"gone"}
    assert bar._title.text().startswith("1 of 1") and "Silence" in bar._why.text()
    bar.fix.click()
    assert not edit.preview.playing and edit.side.tabs.currentWidget() is edit.side.inspector
    bar.keep.click()
    assert not bar.active and not bar.isVisible() and next(e for e in edit.project.plan.video if e.id == "gone").locked
    edit.review_edits()  # everything was kept: look at them once more
    assert bar.stops == [("gone",)]
    bar.remove.click()
    assert all(e.type == "clip" for e in edit.project.plan.video) and not bar.active


def test_the_review_plays_only_around_the_edit(edit):
    edit.preview.play_part(0.2, 0.5)
    wait(lambda: not edit.preview.playing, 5)
    assert 0.45 <= edit.preview.edit_position < 0.8
    edit.preview.toggle()  # and then normally again
    pause(0.3)
    assert edit.preview.playing
    edit.preview.toggle()


# Problems


def test_problems_are_found_fixed_and_ignored(edit):
    media = edit.project.media[0]
    edit.analyzer._results[media.id] = Analysis(cuts=(), motion=(1.0,) * 40, beats=(), black=(Span(start=0, end=0.2), Span(start=1.8, end=2.0)))
    edit.check_edit()
    panel = edit.side.edits.problems
    wait(lambda: panel.all)
    assert [p.kind for p in panel.problems] == ["black", "black"] and edit.side.edits.segments.button(1).text() == "Problems 2"
    press_row(panel.list, 1)
    assert edit.editor.selected == {"c"} and edit.preview.edit_position == pytest.approx(1.3, abs=0.04)
    panel.ignore.click()
    assert len(panel.problems) == 1 and edit.project.extra["ignored"]
    panel._forget_ignored()
    assert len(panel.problems) == 2 and panel.fix_all.isHidden()
    press_row(panel.list, 0)
    assert panel.fix_all.isVisible()
    panel.fix_all.click()
    wait(lambda: panel.currentIndex() == panel.FINE)
    assert Arrangement(edit.project.plan).length == pytest.approx(1.1, abs=0.02)


def test_the_check_looks_again_after_a_change(edit):
    edit.check_edit()
    panel, seen = edit.side.edits.problems, []
    panel.checked.connect(seen.append)
    wait(lambda: len(seen) == 1)
    edit.commands.set_clips(["a"], {"volume": 0.5}, "volume")
    wait(lambda: len(seen) == 2)


# Versions, before and after


def test_save_preview_and_restore_a_version(edit):
    panel = show(edit, edit.side.edits.versions)
    panel.name.setText("Good one")
    panel.save.click()
    first = edit.project.plan
    edit.commands.set_clips(["a", "b", "c"], {"speed": 2.0}, "speed")
    assert [v.name for v in edit.project.versions] == ["Good one"] and edit.project.versions[0].plan == first
    press_row(panel.list, 0)
    panel.show_button.click()
    assert edit.preview.browsing and edit.preview.edit.length == pytest.approx(1.5, abs=0.04) and edit.preview._banner.isVisible()
    edit.preview._banner_back.click()
    assert not edit.preview.browsing and edit.preview.edit.length == pytest.approx(0.75, abs=0.04)
    panel.restore_button.click()
    assert edit.project.plan == first and [v.name for v in edit.project.versions] == ["Before going back", "Good one"]
    edit.editor.undo()
    assert Arrangement(edit.project.plan).length == pytest.approx(0.75)


def test_before_and_after_stay_at_the_same_moment(edit):
    edit.preview.show_edit_at(1.1)  # 1.6 s in the file
    edit.preview.before.click()
    preview = edit.preview
    assert preview.browsing and preview.edit.length == pytest.approx(edit.project.media[0].duration, abs=0.05)
    assert preview.edit.position == pytest.approx(1.6, abs=0.04) and preview.before.isChecked()
    preview.edit.seek(0.2)
    preview.before.click()
    assert not preview.browsing and preview.edit.position == pytest.approx(0.2, abs=0.04) and not preview.before.isChecked()
    preview.before.click()
    edit.commands.set_clips(["a"], {"speed": 2.0}, "speed")  # an edit shows the edit
    assert not preview.browsing and not preview.before.isChecked()


def test_a_file_of_a_saved_version_is_not_removed(edit):
    edit.editor.keep_version("Mine")
    edit.commands.select_all()
    edit.commands.delete()
    edit.editor.apply(edit.project.plan.changed(video=(), layers=()), "clear")
    edit.remove_media(edit.project.media[0])
    assert "Mine" in edit.told[0][1] and edit.project.media
