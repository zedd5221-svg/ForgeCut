"""The timeline, the subtitle list and the recovery in the real window, used with the real mouse and keys."""

import warnings

import pytest
import shiboken6
from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt
from PySide6.QtGui import QDragEnterEvent, QDragMoveEvent, QDropEvent, QMouseEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from forgecut.plan.schema import Caption, CaptionSettings, Clip, Cut, EditPlan, MadeBy, Word
from forgecut.project.autosave import find_lost
from forgecut.project.store import open_project
from forgecut.ui.main_window import MainWindow
from forgecut.ui.widgets import MEDIA_TYPE

from .test_auto_window import auto, ready  # noqa: F401
from .test_analysis import fake  # noqa: F401
from .test_window import add, pause, wait, window  # noqa: F401

LEFT, NONE = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
CTRL, SHIFT, ALT = Qt.KeyboardModifier.ControlModifier, Qt.KeyboardModifier.ShiftModifier, Qt.KeyboardModifier.AltModifier


def caption(clip, start, end, text):
    words = text.split()
    step = (end - start) / len(words)
    said = tuple(Word(text=w, start=start + n * step, end=start + (n + 1) * step) for n, w in enumerate(words))
    return Caption(start=start, end=end, clip_id=clip, made_by=MadeBy.AUTO, settings=CaptionSettings(words=said))


@pytest.fixture
def edit(window, clips):  # noqa: F811
    """Three clips of 0.5 s with a removed part between the first two, and a subtitle on the first and the last."""
    window.resize(1300, 850)
    add(window, clips / "normal's [1].mp4")
    media = window.project.media[0].id
    video = (
        Clip(id="a", media_id=media, start=0, end=0.5),
        Cut(id="gone", media_id=media, start=0.5, end=1.0, reason="Silence", made_by=MadeBy.AUTO),
        Clip(id="b", media_id=media, start=1.0, end=1.5),
        Clip(id="c", media_id=media, start=1.5, end=2.0),
    )
    layers = (caption("a", 0.1, 0.4, "hello my frend"), caption("c", 1.6, 1.9, "good bye frend"))
    window.editor.apply(EditPlan(video=video, layers=layers), "test")
    window.preview.show_mode(True)
    wait(lambda: window.copies.waves)
    pause(0.1)
    return window


def spot(window, seconds, row="video", shift=0):  # noqa: F811
    canvas = window.timeline.canvas
    return QPoint(round(canvas._x(seconds)) + shift, round(canvas.rows[row].center().y()))


def click(window, at, keys=NONE):  # noqa: F811
    QTest.mouseClick(window.timeline.canvas.viewport(), LEFT, keys, at)


def drag(window, a, b, keys=NONE, drop=True):  # noqa: F811
    view = window.timeline.canvas.viewport()
    QTest.mousePress(view, LEFT, keys, a)
    for part in (0.3, 0.7, 1):
        move(view, a + (b - a) * part, keys)
    if drop:
        QTest.mouseRelease(view, LEFT, keys, b)


def move(view, at, keys=NONE):
    event = QMouseEvent(QMouseEvent.Type.MouseMove, QPointF(at), view.mapToGlobal(QPointF(at)), Qt.MouseButton.NoButton, LEFT, keys)
    QApplication.sendEvent(view, event)


def drop(widget, at, data):
    """What Qt sends when a file is dragged over a widget and let go."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", DeprecationWarning)  # Qt has no other way to make one by hand
        enter = QDragEnterEvent(at, Qt.DropAction.CopyAction, data, LEFT, NONE)
        over = QDragMoveEvent(at, Qt.DropAction.CopyAction, data, LEFT, NONE)
    QApplication.sendEvent(widget, enter)
    assert enter.isAccepted()
    QApplication.sendEvent(widget, over)
    QApplication.sendEvent(widget, QDropEvent(QPointF(at), Qt.DropAction.CopyAction, data, LEFT, NONE))


def key(window, which, keys=NONE):  # noqa: F811
    window.activateWindow()
    window.timeline.canvas.setFocus()
    QTest.keyClick(window.timeline.canvas, which, keys)


def order(window):  # noqa: F811
    return [e.id for e in window.project.plan.video if e.type == "clip"]


def lines(window):  # noqa: F811
    return [(round(l.start, 2), l.text) for l in window.timeline.canvas.lines]


# Clips


def test_an_empty_timeline_takes_files(window, clips):  # noqa: F811
    add(window, clips / "normal's [1].mp4")
    assert window.timeline.pages.currentIndex() == 0
    window.timeline.add_button.click()
    assert len(order(window)) == 1 and window.timeline.pages.currentIndex() == 1 and window.preview.editing
    window.editor.undo()
    assert window.timeline.pages.currentIndex() == 0

    data = QMimeData()
    data.setData(MEDIA_TYPE, window.project.media[0].id.encode())
    drop(window.timeline, QPoint(50, 50), data)
    assert len(order(window)) == 1


def test_the_library_gives_files_to_the_timeline(edit):
    model = edit.library.model
    data = model.mimeData([model.index(0)])
    assert bytes(data.data(MEDIA_TYPE)).decode() == edit.project.media[0].id
    canvas = edit.timeline.canvas
    drop(canvas.viewport(), spot(edit, 0.55), data)
    assert len(order(edit)) == 4 and order(edit)[0] == "a" and order(edit)[2:] == ["b", "c"] and canvas._drop is None


def test_a_click_selects_and_moves_the_playhead(edit):
    click(edit, spot(edit, 0.75))
    assert edit.editor.selected == {"b"} and abs(edit.preview.edit_position - 0.75) < 0.04
    click(edit, spot(edit, 1.3), CTRL)
    assert edit.editor.selected == {"b", "c"}
    click(edit, spot(edit, 1.3), CTRL)
    assert edit.editor.selected == {"b"}
    click(edit, spot(edit, 0.2))
    click(edit, spot(edit, 1.3), SHIFT)
    assert edit.editor.selected == {"a", "b", "c"} and "3 clips" in edit.timeline.facts.text()
    key(edit, Qt.Key.Key_Escape)
    assert not edit.editor.selected
    key(edit, Qt.Key.Key_A, CTRL)
    assert edit.editor.selected == {"a", "b", "c"}


def test_split_delete_and_undo_with_the_keyboard(edit):
    before = edit.project.plan
    click(edit, spot(edit, 0.75))
    key(edit, Qt.Key.Key_S)
    assert len(order(edit)) == 4 and len(edit.editor.selected) == 1
    key(edit, Qt.Key.Key_Delete)
    assert len(order(edit)) == 3 and abs(edit.preview.edit.length - 1.25) < 0.05
    key(edit, Qt.Key.Key_Z, CTRL)
    key(edit, Qt.Key.Key_Z, CTRL)
    assert edit.project.plan == before
    key(edit, Qt.Key.Key_Y, CTRL)
    assert len(order(edit)) == 4


def test_delete_in_the_library_is_about_the_file(edit, monkeypatch):
    told = []
    monkeypatch.setattr(edit, "_tell", lambda *text: told.append(text))
    edit.editor.select(["b"])
    edit.activateWindow()
    edit.library.select(edit.project.media[0].id)
    edit.library.view.setFocus()
    pause(0.05)
    QTest.keyClick(edit.library.view, Qt.Key.Key_Delete)
    assert order(edit) == ["a", "b", "c"]
    assert "used in your edit" in told[0][0] and edit.project.media


def test_drag_to_another_place_takes_the_subtitle_along(edit):
    assert lines(edit) == [(0.1, "hello my frend"), (1.1, "good bye frend")]
    drag(edit, spot(edit, 1.25), spot(edit, 0.05))
    assert order(edit) == ["c", "a", "b"] and lines(edit) == [(0.1, "good bye frend"), (0.6, "hello my frend")]
    edit.editor.undo()
    drag(edit, spot(edit, 0.25), spot(edit, 1.48))
    assert order(edit) == ["b", "c", "a"]
    edit.editor.undo()
    plan = edit.project.plan
    drag(edit, spot(edit, 0.75), spot(edit, 0.6))  # back where it was
    assert edit.project.plan == plan


def test_several_clips_move_together(edit):
    edit.editor.select(["b", "c"])
    drag(edit, spot(edit, 1.25), spot(edit, 0.02))
    assert order(edit) == ["b", "c", "a"] and edit.editor.selected == {"b", "c"}


def test_drag_an_edge_to_trim_and_see_the_picture(edit):
    canvas = edit.timeline.canvas
    at, preview = spot(edit, 1.5, shift=-3), edit.preview
    assert canvas.hit(QPointF(at)).side == "end"
    drag(edit, at, at - QPoint(round(0.2 * canvas.zoom), 0), ALT, drop=False)
    assert preview._aside is not None and "Edge" in preview._title.text() and edit.project.plan.video[-1].id == "c"
    QTest.mouseRelease(canvas.viewport(), LEFT, ALT, at - QPoint(round(0.2 * canvas.zoom), 0))
    clip = next(e for e in edit.project.plan.video if e.id == "c")
    assert clip.end == pytest.approx(1.8, abs=0.02) and preview._aside is None and preview._title.text() == "Your edit"
    assert edit.project.plan.video[-1].type == "cut"  # what was trimmed off can come back
    edit.editor.undo()
    drag(edit, at, at - QPoint(80, 0), drop=False)
    canvas.setFocus()
    QTest.keyClick(canvas, Qt.Key.Key_Escape)
    QTest.mouseRelease(canvas.viewport(), LEFT, NONE, at)
    assert next(e for e in edit.project.plan.video if e.id == "c").end == 2.0 and preview._aside is None


def test_edges_snap_to_words_unless_alt_is_held(edit):
    from types import SimpleNamespace as Found

    words = (Word(text="x", start=1.6, end=1.8),)
    edit.analyzer.result = lambda _: Found(transcript=Found(words=words), cuts=(), beats=())
    canvas = edit.timeline.canvas
    end = spot(edit, 1.5, shift=-3)
    near = spot(edit, 1.3, shift=1)  # 4 pixels beside the word after the hand's own 3
    drag(edit, end, near)
    assert next(e for e in edit.project.plan.video if e.id == "c").end == 1.8
    edit.editor.undo()
    drag(edit, end, near, ALT)
    assert next(e for e in edit.project.plan.video if e.id == "c").end != 1.8
    edit.editor.undo()
    edit.timeline.snap.click()
    assert not canvas.snapping
    drag(edit, end, near)
    assert next(e for e in edit.project.plan.video if e.id == "c").end != 1.8


def test_copy_paste_and_duplicate(edit):
    edit.commands.paste()
    assert "nothing to paste" in edit.timeline.facts.text() and edit.timeline.facts.objectName() == "alert"
    click(edit, spot(edit, 0.25))
    assert edit.timeline.facts.objectName() == "muted"
    key(edit, Qt.Key.Key_C, CTRL)
    click(edit, spot(edit, 1.4))
    key(edit, Qt.Key.Key_V, CTRL)
    assert len(order(edit)) == 4 and order(edit)[:3] == ["a", "b", "c"] and [t for _, t in lines(edit)].count("hello my frend") == 2
    key(edit, Qt.Key.Key_D, CTRL | SHIFT)
    assert len(order(edit)) == 5
    key(edit, Qt.Key.Key_X, CTRL)
    assert len(order(edit)) == 4


# Removed parts


def test_click_a_removed_part_to_preview_it_and_restore_it(edit):
    canvas = edit.timeline.canvas
    edit.commands.go_to.emit(1.2)
    before = edit.project.plan
    mark = QPoint(round(canvas._gap_x(canvas.gaps[0])), spot(edit, 0).y())
    click(edit, mark)
    preview = edit.preview
    assert edit.editor.selected == {"gone"} and "Removed part" in preview._title.text() and preview.edit.playing
    assert edit.project.plan == before and abs(preview.edit.length - 0.5) < 0.04 and abs(preview.edit_position - 1.2) < 0.04
    wait(lambda: preview._aside is None)  # it plays to its end, and then the edit is back
    assert preview._title.text() == "Your edit" and not preview.edit.playing and abs(preview.edit_position - 1.2) < 0.04
    edit.timeline.buttons["restore"].click()
    assert not canvas.gaps and abs(preview.edit.length - 2) < 0.04
    edit.editor.undo()
    QTest.mouseDClick(canvas.viewport(), LEFT, NONE, mark)
    assert not canvas.gaps


def test_drag_a_removed_part_to_bring_back_a_bit(edit):
    canvas = edit.timeline.canvas
    mark = QPoint(round(canvas._gap_x(canvas.gaps[0])), spot(edit, 0).y())
    drag(edit, mark, mark + QPoint(round(0.2 * canvas.zoom), 0))
    assert canvas.order.clip("a").edit.end == pytest.approx(0.7, abs=0.01) and canvas.gaps[0].length == pytest.approx(0.3, abs=0.01)
    edit.editor.undo()
    drag(edit, mark, mark - QPoint(round(0.2 * canvas.zoom), 0))
    assert canvas.order.clip("b").edit.start == pytest.approx(0.8, abs=0.01)


def test_everything_deleted_can_still_come_back(edit):
    key(edit, Qt.Key.Key_A, CTRL)
    key(edit, Qt.Key.Key_Delete)
    canvas = edit.timeline.canvas
    assert not order(edit) and edit.timeline.pages.currentIndex() == 1 and canvas.gaps
    edit.export()
    assert not edit.exports.isVisible() and "nothing to export" in edit.timeline.facts.text()
    mark = QPoint(round(canvas._gap_x(canvas.gaps[0])) + 1, spot(edit, 0).y())
    click(edit, mark)
    assert edit.preview.edit.playing and "Removed part" in edit.preview._title.text()
    edit.timeline.buttons["restore"].click()
    assert abs(edit.preview.edit.length - 2) < 0.04 and edit.preview._aside is None


def test_a_saved_edit_opens_on_the_timeline(edit, tmp_path):
    edit.project.path = tmp_path / "one.forgecut"
    assert edit.save()
    saved = lines(edit)
    edit.new_project()
    assert edit.timeline.pages.currentIndex() == 0 and not edit.timeline.canvas.order.clips
    edit.open_path(tmp_path / "one.forgecut")
    assert lines(edit) == saved and order(edit) == ["a", "b", "c"] and edit.preview.editing
    wait(lambda: edit.timeline.canvas.waves)


# Tracks


def test_a_locked_track_does_not_change(edit):
    heads = edit.timeline.heads.heads
    heads["video"].lock_button.click()
    before = edit.project.plan
    assert before.tracks.video.locked
    edit.editor.select(["b"])
    for what in (edit.commands.delete, edit.commands.split, edit.commands.duplicate, lambda: edit.commands.restore(["gone"])):
        edit.commands.go_to.emit(0.75)
        what()
        assert edit.project.plan == before and "locked" in edit.timeline.facts.text()
    drag(edit, spot(edit, 1.25), spot(edit, 0.05))
    drag(edit, spot(edit, 1.5, shift=-3), spot(edit, 1.2))
    assert edit.project.plan == before
    heads["video"].lock_button.click()
    edit.editor.select(["b"])
    edit.commands.delete()
    assert order(edit) == ["a", "c"]
    heads["subtitles"].lock_button.click()
    edit.editor.select(edit.timeline.canvas.lines[0].ids)
    assert not edit.side.subtitles.lines.text.isEnabled()
    edit.commands.delete()
    assert len(lines(edit)) == 2


def test_hiding_a_track_shows_in_the_preview(edit):
    heads, preview = edit.timeline.heads.heads, edit.preview
    heads["video"].hide_button.click()
    pause(0.3)
    assert edit.project.plan.tracks.video.hidden and preview.edit.scene.plan.tracks.video.hidden
    assert "Show" in heads["video"].hide_button.toolTip()
    heads["voice"].hide_button.click()
    assert "Unmute" in heads["voice"].hide_button.toolTip() and "mute Voice" in edit.editor.undo_label
    edit.editor.undo()
    edit.editor.undo()
    assert not edit.project.plan.tracks.video.hidden and "Hide" in heads["video"].hide_button.toolTip()


# Zoom and the playhead


def test_zoom_keeps_the_place_and_fit_shows_everything(edit):
    canvas, media = edit.timeline.canvas, edit.project.media[0].id
    edit.editor.apply(EditPlan(video=tuple(Clip(media_id=media, start=0, end=2) for _ in range(20))), "long")
    canvas.fit()
    assert canvas.zoom_share == 0 and canvas._x(canvas.order.length) <= canvas.viewport().width()
    x = canvas._x(0.75)
    canvas.zoom_by(1.2, x)
    assert abs(canvas._x(0.75) - x) < 1.5 and edit.timeline.zoom_bar.value() > 0
    key(edit, Qt.Key.Key_Minus)
    key(edit, Qt.Key.Key_Minus)
    assert canvas.zoom_share == 0
    key(edit, Qt.Key.Key_Plus)
    assert canvas.zoom_share > 0
    key(edit, Qt.Key.Key_Z, SHIFT)
    assert canvas.zoom_share == 0


def test_the_view_follows_the_playhead(edit):
    canvas = edit.timeline.canvas
    media = edit.project.media[0].id
    edit.editor.apply(EditPlan(video=tuple(Clip(media_id=media, start=0, end=2) for _ in range(40))), "long")
    canvas.fit()
    canvas.set_zoom(300)
    edit.commands.go_to.emit(50.0)
    assert 0 <= canvas._x(50) <= canvas.viewport().width()
    canvas.set_playhead(70.0, follow=True)
    assert 0 <= canvas._x(70) <= canvas.viewport().width() / 2
    canvas.set_playhead(10.0, follow=False)
    assert canvas._x(10) < 0


def test_shuttle_keys(edit):
    preview = edit.preview
    key(edit, Qt.Key.Key_L)
    assert preview.playing and preview.edit.speed == 1
    key(edit, Qt.Key.Key_L)
    assert preview.edit.speed == 2
    key(edit, Qt.Key.Key_K)
    assert not preview.playing
    edit.commands.go_to.emit(1.0)
    key(edit, Qt.Key.Key_J)
    assert preview.playing and preview.edit.speed == -1
    key(edit, Qt.Key.Key_K)
    at = preview.edit.frame
    key(edit, Qt.Key.Key_Right)
    assert preview.edit.frame == at + 1


def test_a_long_edit_paints_quickly(edit):
    import time

    media, video, layers = edit.project.media[0].id, [], []
    for number in range(1500):
        clip = Clip(id=f"k{number}", media_id=media, start=0.0, end=0.9)
        video += [clip, Cut(media_id=media, start=0.9, end=1.4, made_by=MadeBy.AUTO)]
        layers.append(caption(clip.id, 0.1, 0.8, "one two three"))
    start = time.perf_counter()
    edit.editor.apply(EditPlan(video=tuple(video), layers=tuple(layers)), "long")
    changed = time.perf_counter() - start
    canvas, times = edit.timeline.canvas, []
    for zoom in (0, 50, 400):
        canvas.set_zoom(zoom)
        start = time.perf_counter()
        canvas.grab()
        times.append(time.perf_counter() - start)
    start = time.perf_counter()
    for x in range(100, 900, 8):
        canvas.hit(QPointF(x, canvas.rows["video"].center().y()))
    hits = (time.perf_counter() - start) / 100
    canvas.fit()
    pause(0.05)
    start = time.perf_counter()
    for at in range(40):
        canvas.set_playhead(10 + at, follow=True)
        canvas.viewport().repaint(round(canvas._x(canvas.playhead)) - 8, 0, 17, canvas.viewport().height())
    playing = (time.perf_counter() - start) / 40
    print(f"change {changed:.3f}, paint {[round(t, 3) for t in times]}, hit {hits:.5f}, playing {playing:.4f}")
    assert changed < 1.5 and max(times) < 0.8 and times[1] < 0.15 and hits < 0.005 and playing < 0.02


# Subtitles


def subtitles(window):  # noqa: F811
    window.side.tabs.setCurrentWidget(window.side.subtitles)
    return window.side.subtitles.lines


def test_the_list_and_the_timeline_select_the_same_line(edit):
    panel = subtitles(edit)
    assert [text for _, text in panel.list.rows.rows] == ["hello my frend", "good bye frend"]
    click(edit, spot(edit, 1.25, "subtitles"))
    assert panel.number == 1 and panel.text.toPlainText() == "good bye frend" and panel.list.currentIndex().row() == 1
    assert edit.preview.edit.scene.caption_at(edit.preview.edit.frame)  # it is on screen now
    index = panel.list.rows.index(0)
    QTest.mouseClick(panel.list.viewport(), LEFT, NONE, panel.list.visualRect(index).center())
    assert panel.number == 0 and edit.editor.selected == set(edit.timeline.canvas.lines[0].ids)
    assert edit.preview.edit.scene.caption_at(edit.preview.edit.frame)


def test_fixing_the_text_is_one_step(edit):
    panel, before = subtitles(edit), edit.project.plan
    at = spot(edit, 0.25, "subtitles")
    QTest.mouseDClick(edit.timeline.canvas.viewport(), LEFT, NONE, at)
    assert panel.text.textCursor().selectedText() == "hello my frend"
    QTest.keyClicks(panel.text, "hello there friend s")
    assert lines(edit)[0][1] == "hello there friend s" and panel.text.toPlainText() == "hello there friend s"
    assert edit.project.plan.layers[0].locked and edit.project.plan.layers[0].start == before.layers[0].start
    QTest.keyClick(panel.text, Qt.Key.Key_Return)
    assert panel.number == 1 and lines(edit)[0][1] == "hello there friend s"
    edit.editor.undo()
    assert edit.project.plan == before


def test_change_the_times(edit):
    panel = subtitles(edit)
    edit.editor.select(edit.timeline.canvas.lines[0].ids)
    panel.start.lineEdit().selectAll()
    QTest.keyClicks(panel.start, "0:00.20")
    QTest.keyClick(panel.start, Qt.Key.Key_Return)
    assert edit.timeline.canvas.lines[0].start == pytest.approx(0.2, abs=0.006)
    panel.end.setValue(5)  # more than its clip has
    assert panel.end.value() < 1.51
    edit.editor.undo()
    canvas = edit.timeline.canvas
    at = QPoint(round(canvas._x(canvas.lines[1].end)) - 3, spot(edit, 0, "subtitles").y())
    drag(edit, at, at + QPoint(round(0.05 * canvas.zoom), 0), ALT)
    assert canvas.lines[1].end == pytest.approx(1.45, abs=0.01)
    edit.editor.select(canvas.lines[0].ids)
    panel.start.setValue(0.5)  # a start after its end takes the whole subtitle there
    first = canvas.lines[0]  # and it stays on screen
    assert first.start == pytest.approx(0.5, abs=0.01) and first.end - first.start == pytest.approx(0.3, abs=0.01)


def test_split_merge_add_and_delete_lines(edit):
    panel = subtitles(edit)
    canvas = edit.timeline.canvas
    edit.editor.select(canvas.lines[0].ids)
    panel.buttons["Split"].click()
    assert [text for _, text in lines(edit)] == ["hello", "my frend", "good bye frend"]
    edit.editor.select(canvas.lines[0].ids)
    panel.buttons["Merge"].click()
    assert [text for _, text in lines(edit)] == ["hello my frend", "good bye frend"]
    edit.editor.select(canvas.lines[1].ids)
    panel.buttons["Merge"].click()
    assert "can't be one" in edit.timeline.facts.text()
    edit.commands.go_to.emit(0.6)
    panel.buttons["Add"].click()
    assert [text for _, text in lines(edit)][1] == "New subtitle" and panel.text.toPlainText() == "New subtitle"
    panel.buttons["Delete"].click()
    assert len(lines(edit)) == 2 and not panel.text.isEnabled() and not panel.text.toPlainText()


def test_find_and_replace(edit):
    panel = subtitles(edit)
    assert not panel._replace_button.isEnabled()
    panel.find.setText("frend")
    panel.replace.setText("friend")
    panel._replace_button.click()
    assert [text for _, text in lines(edit)] == ["hello my friend", "good bye friend"] and "2 replaced" in panel._count.text()
    panel._replace_button.click()
    assert panel._count.text() == "Not found"


def test_letters_in_a_text_box_are_not_shortcuts(edit):
    panel = subtitles(edit)
    edit.editor.select(edit.timeline.canvas.lines[0].ids)
    edit.activateWindow()
    panel.text.setFocus()
    panel.text.selectAll()
    clips = order(edit)
    QTest.keyClicks(panel.text, "s jkl -+ ")
    QTest.keyClick(panel.text, Qt.Key.Key_Delete)
    assert order(edit) == clips and not edit.preview.playing and panel.text.toPlainText() == "s jkl -+ "


def test_the_look_of_one_line_or_all(edit):
    panel = edit.side.subtitles
    edit.editor.select(edit.timeline.canvas.lines[0].ids)
    panel.scope.button(1).click()
    panel.look.changed.emit({"style": "bold_reel"}, "style")
    a, b = edit.project.plan.layers
    assert a.settings.style == "bold_reel" != b.settings.style
    panel.scope.button(0).click()
    panel.look.changed.emit({"style": "highlight"}, "style")
    assert {l.settings.style for l in edit.project.plan.layers} == {"highlight"}


# With Auto Edit, the files and a crash


def test_auto_edit_leaves_manual_work_alone(ready):  # noqa: F811
    auto(ready)
    gap = ready.timeline.canvas.gaps[0]
    ready.commands.restore(gap.ids)
    kept = [e for e in ready.project.plan.video if e.id in gap.ids]
    auto(ready)
    assert all(edit in ready.project.plan.video for edit in kept)


def test_a_file_that_only_removed_parts_use_can_go(edit, clips, monkeypatch):
    add(edit, clips / "silent.mp4")
    silent = next(m for m in edit.project.media if m.path.name == "silent.mp4")
    edit.commands.add([silent])
    new = order(edit)[-1]
    edit.editor.select([new])
    edit.commands.delete()
    assert silent.id in edit.project.plan.media_ids()
    edit.remove_media(silent)
    assert silent.id not in edit.project.plan.media_ids() and all(m.id != silent.id for m in edit.project.media)
    while edit.editor.undo_label:
        edit.editor.undo()  # nothing brings the file back
        assert silent.id not in edit.project.plan.media_ids()


def test_work_comes_back_after_a_crash(edit, monkeypatch):
    from forgecut.project import autosave

    edit.autosave.save().join()
    plan = edit.project.plan
    assert not find_lost()  # this ForgeCut is still running
    monkeypatch.setattr(autosave, "_alive", lambda session: False)
    assert len(find_lost()) == 1

    from PySide6.QtCore import QTimer

    def answer(text):
        def press():
            box = QApplication.activeModalWidget()
            next(b for b in box.buttons() if b.text() == text).click()

        QTimer.singleShot(50, press)

    other = MainWindow(edit.settings)
    try:
        answer("Ask me later")
        assert not other.offer_recovery() and len(find_lost()) == 1
        answer("Bring it back")
        assert other.offer_recovery() and other.project.plan == plan and other.project.dirty and other.project.path is None
        assert other.autosave.file.is_file()  # until it is saved
        other.project.dirty = False
    finally:
        other.close()
        shiboken6.delete(other)
    assert not find_lost()


def test_saving_removes_the_copy(edit, tmp_path):
    edit.autosave.save().join()
    assert edit.autosave.file.is_file()
    edit.project.path = tmp_path / "mine.forgecut"
    assert edit.save()
    assert not edit.autosave.file.exists() and open_project(tmp_path / "mine.forgecut").plan == edit.project.plan
