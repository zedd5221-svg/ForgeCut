"""Auto Edit and Export in the real window, with a stand-in for the slow analysis."""

import pytest
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from forgecut.media.probe import probe
from forgecut.plan.schema import Clip, EditPlan
from forgecut.ui import export as export_module
from forgecut.ui.dictionary import read_rules
from forgecut.ui.main_window import MainWindow
from forgecut.ui.widgets import clock

from .test_analysis import fake  # noqa: F401
from .test_window import add, pause, wait, window  # noqa: F401


@pytest.fixture
def ready(window, fake, clips, tmp_path):  # noqa: F811
    """One file in the window, and exports go to a test folder."""
    add(window, clips / "normal's [1].mp4")
    window.settings.set("export_folder", str(tmp_path / "out & more"))
    window.settings.set("auto_edit", {"effects": False})  # they have their own tests
    window.auto._load()
    window.item = window.project.media[0]
    return window


def auto(window, **choices):
    window.open_auto_edit()
    dialog = window.auto
    for name, value in choices.items():
        getattr(dialog, name).setChecked(value)
    dialog.start.click()
    wait(lambda: dialog.pages.currentIndex() != dialog.WORKING)
    return dialog


def test_auto_edit_from_one_click_to_a_finished_edit(ready):
    dialog = auto(ready)
    assert dialog.pages.currentIndex() == dialog.DONE and dialog.notice.isHidden()
    plan = ready.project.plan
    kinds = [edit.type for edit in plan.video]
    assert "cut" in kinds and "clip" in kinds and any(l.type == "caption" for l in plan.layers)
    assert ready.preview.editing and ready.preview.edit.length < ready.item.duration
    before, after = clock(ready.item.duration)[:-1], clock(ready.preview.edit.length)[:-1]
    assert before in dialog._result.text() and after in dialog._result.text() and "cut" in dialog._details.text()
    assert ready.project.dirty and ready._undo.isEnabled() and "Auto Edit" in ready._undo.text()
    ready.editor.undo()
    assert not ready.project.plan.video and not ready.preview.editing
    ready.editor.redo()
    assert ready.project.plan == plan


def test_every_step_has_its_own_switch(ready):
    auto(ready, cut=False)
    plan = ready.project.plan
    assert [e.type for e in plan.video] == ["clip"] and plan.layers
    ready.editor.undo()
    auto(ready, cut=True, subtitles=False)
    assert any(e.type == "cut" for e in ready.project.plan.video) and not ready.project.plan.layers
    ready.editor.undo()
    ready.open_auto_edit()
    ready.auto.cut.setChecked(False)
    assert not ready.auto.start.isEnabled()  # nothing to do


def test_other_settings_replace_the_last_result(ready):
    dialog = auto(ready)
    first = ready.project.plan
    dialog.try_again_clicked.emit()
    assert dialog.pages.currentIndex() == dialog.OPTIONS and not ready.project.plan.video
    auto(ready, subtitles=False)
    assert not ready.project.plan.layers and first.layers
    ready.editor.undo()
    assert not ready.project.plan.video  # one step, not two


def test_running_again_keeps_manual_edits_unless_told_otherwise(ready):
    auto(ready)
    plan = ready.project.plan
    mine = plan.video[0].model_copy(update={"locked": True, "reason": "mine"})
    ready.editor.apply(plan.model_copy(update={"video": (mine, *plan.video[1:])}), "test")
    ready.open_auto_edit()
    assert ready.auto._again.isVisibleTo(ready.auto) and ready.auto.keep.isChecked()
    ready.auto.start.click()
    wait(lambda: ready.auto.pages.currentIndex() == ready.auto.DONE)
    assert mine in ready.project.plan.video
    auto(ready, over=True)
    assert mine not in ready.project.plan.video and not any(e.locked for e in ready.project.plan.video)


def test_a_second_file_goes_after_the_edit(ready, clips):
    auto(ready)
    first = ready.project.plan
    add(ready, clips / "phone.mp4")
    phone = next(m for m in ready.project.media if m.path.name == "phone.mp4")
    ready.library.select(phone.id)
    assert not ready.preview.editing
    auto(ready)
    plan = ready.project.plan
    assert plan.video[: len(first.video)] == first.video and plan.video[-1].media_id == phone.id
    ready.editor.undo()
    assert ready.preview.editing
    spot = ready.library.view.visualRect(ready.library.view.currentIndex()).center()
    QTest.mouseClick(ready.library.view.viewport(), Qt.MouseButton.LeftButton, pos=spot)  # it is selected already
    assert not ready.preview.editing and ready.preview.item == phone
    auto(ready, over=True)
    assert plan.media_ids() == {phone.id, ready.item.id} and ready.project.plan.media_ids() == {phone.id}


def test_cancel_stops_the_analysis(ready, fake):  # noqa: F811
    fake.mode = "slow"
    ready.open_auto_edit()
    ready.auto.start.click()
    wait(lambda: ready.analyzer.work(ready.item.id) and ready.analyzer.work(ready.item.id).step)
    ready.auto.cancel()
    pause(0.3)
    assert ready.auto.pages.currentIndex() == ready.auto.OPTIONS and not ready.analyzer.queue and not ready.project.plan.video


def test_a_failed_analysis_is_explained(ready, fake):  # noqa: F811
    fake.mode = "error"
    dialog = auto(ready)
    assert dialog.pages.currentIndex() == dialog.OPTIONS and dialog.notice.text() and not ready.project.plan.video


def test_nothing_selected_or_a_missing_file(window, ready):  # noqa: F811
    window.new_project() if not window.project.dirty else None
    ready.project.dirty = False
    item = ready.item
    ready.new_project()
    ready.open_auto_edit()
    assert "Import a video first" in ready.library.notice.text() and not ready.auto.isVisible()
    ready.export()
    assert "nothing to export" in ready.library.notice.text()
    assert item.path.is_file()


def test_a_clip_of_a_file_that_is_gone(ready):  # noqa: F811
    """A project that was damaged: Auto Edit says so, and nothing else happens."""
    plan = EditPlan(video=(Clip(media_id="gone", start=0, end=2), Clip(media_id=ready.item.id, start=0, end=2)))
    ready.editor.apply(plan, "test")
    ready.open_auto_edit()
    assert "not in the project any more" in ready.library.notice.text() and not ready.auto.isVisible() and ready.project.plan == plan


# The preview of the edit


def test_the_preview_switches_between_file_and_edit(ready):
    auto(ready)
    assert ready.preview._title.text() == "Your edit" and ready.preview.seek_bar.maximum() == round(ready.preview.edit.length * 1000)
    wait(lambda: ready.preview.screen_view._image is not None)
    ready.preview.show_mode(False)
    assert ready.preview._title.text() == ready.item.path.name and ready.preview.seek_bar.maximum() == round(ready.item.duration * 1000)
    assert ready.preview.seek_bar.toolTip()  # what the analysis found
    ready.preview.show_mode(True)
    ready.preview.step(1)
    ready.preview.step(1)
    assert ready.preview.edit.frame == 2
    ready.preview.toggle()
    wait(lambda: ready.preview.edit.frame > 8)
    ready.library.select(ready.item.id)
    ready._select(ready.item)
    assert not ready.preview.editing and not ready.preview.edit.playing


def test_a_word_of_the_transcript_jumps_inside_the_edit(ready):
    auto(ready)
    order = ready.preview.edit.scene.order
    clip = order.clips[-1]
    ready.preview.seek_file(clip.edit.start + 0.1)
    assert ready.preview.editing and ready.preview.edit.position == pytest.approx(clip.at + 0.1, abs=0.04)
    gone = next(e for e in ready.project.plan.video if e.type == "cut")
    ready.preview.seek_file((gone.start + gone.end) / 2)  # that part was removed, so show the file
    assert not ready.preview.editing


def test_the_look_of_the_subtitles(ready):
    auto(ready)
    look = ready.side.subtitles.look
    assert ready.side.subtitles.currentIndex() == 1
    look.size_bar.setValue(80)
    look.up_down.setValue(30)
    look.colors["color"].picked.emit("#00FF00")
    settings = [l.settings for l in ready.project.plan.layers if l.type == "caption"]
    assert all((s.size, s.y, s.color) == (0.08, 0.3, "#00FF00") for s in settings)
    look.style_box.setCurrentIndex(look.style_box.findData("cinematic"))
    assert all(l.settings.style == "cinematic" and l.settings.color == "#F4EFE4" for l in ready.project.plan.layers)
    assert not look.colors["highlight"].isEnabled()
    for _ in range(4):
        ready.editor.undo()
    assert look.size_bar.value() != 80 and look.style_box.currentData() == "highlight"


def test_the_dictionary_is_used(ready, monkeypatch):
    assert read_rules("Forge  cut = ForgeCut\n\nnothing\n = x\na =\nmark=Marc Angelo") == {"forge cut": "ForgeCut", "mark": "Marc Angelo"}
    auto(ready)
    word = next(l for l in ready.project.plan.layers if l.type == "caption").settings.words[0].text
    ready.settings.set("dictionary", {word.strip(",.").lower(): "ForgeCut"})
    ready.editor.undo()
    auto(ready)
    assert next(l for l in ready.project.plan.layers if l.type == "caption").settings.words[0].text.startswith("ForgeCut")


# Export


def export(window):
    """Open the export window, and wait until the edit was checked for problems."""
    window.export()
    wait(lambda: window.exports._problems is not None)


def test_the_export_waits_for_the_check_and_shows_what_it_found(ready):
    auto(ready)
    ready.export()
    dialog = ready.exports
    assert dialog._problems is None
    dialog.start.click()  # too early: nothing is exported before the check is done
    assert dialog.pages.currentIndex() == dialog.OPTIONS and not dialog.start.isEnabled() and not dialog.exporter.busy
    wait(lambda: dialog._problems is not None)
    if dialog._problems:
        assert "found" in dialog._found_text.text() and dialog.start.isEnabled() and dialog.start.text() == "Export anyway" and not dialog.exporter.busy
        dialog.look.click()
        assert ready.side.tabs.currentWidget() is ready.side.edits and ready.side.edits.views.currentWidget() is ready.side.edits.problems
        assert not dialog.isVisible()
    else:
        assert dialog.exporter.busy
        dialog.cancel()


def test_export_makes_a_video_with_a_free_name(ready):
    auto(ready)
    for number in (1, 2):
        export(ready)
        dialog = ready.exports
        dialog.subtitles.setCurrentIndex(dialog.subtitles.findData("both"))
        dialog.card.setChecked(False)
        dialog.start.click()
        assert dialog.pages.currentIndex() == dialog.WORKING, dialog.notice.text()
        wait(lambda: dialog.pages.currentIndex() != dialog.WORKING, 40)
        assert dialog.pages.currentIndex() == dialog.DONE, dialog.notice.text()
    folder = dialog._folder
    names = sorted(f.name for f in folder.iterdir())
    assert names == ["normal's [1] edited 2.mp4", "normal's [1] edited 2.srt", "normal's [1] edited.mp4", "normal's [1] edited.srt"]
    made = probe(folder / names[0])
    assert made.duration == pytest.approx(ready.preview.edit.length, abs=0.1) and (made.width, made.height) == (320, 180)
    assert "-->" in (folder / names[1]).read_text(encoding="utf-8-sig")
    assert ready.item.path.stat().st_size == ready.item.size


def test_a_cancelled_export_leaves_nothing_behind(ready):
    auto(ready)
    export(ready)
    ready.exports.start.click()
    wait(lambda: ready.exports._bar.value() > 0 or not ready.exports.exporter.busy)
    ready.exports.cancel()
    assert not ready.exports.exporter.busy and ready.exports.pages.currentIndex() == ready.exports.OPTIONS
    assert list(ready.exports._folder.iterdir()) == []
    from forgecut.core.paths import temp_dir

    assert not list(temp_dir().glob("export-*"))


def test_export_problems_are_explained(ready, monkeypatch):
    auto(ready)
    export(ready)
    dialog = ready.exports
    monkeypatch.setattr(export_module.shutil, "disk_usage", lambda _: type("D", (), {"free": 5 * 1024**2})())
    dialog.start.click()
    assert dialog.pages.currentIndex() == dialog.OPTIONS and "too little space" in dialog.notice.text()
    monkeypatch.undo()
    dialog.name.setText('a:b*c?"')
    assert dialog.start.isEnabled()
    dialog.name.setText(" ?. ")
    assert not dialog.start.isEnabled()


def test_closing_during_an_export_asks_first(ready, monkeypatch):
    auto(ready)
    export(ready)
    ready.exports.start.click()
    asked = []
    monkeypatch.setattr(MainWindow, "_ok_to_stop", lambda self, question, no: asked.append(question) or False)
    ready.close()
    assert asked and ready.isVisible() and ready.exports.exporter.busy
    monkeypatch.undo()
    ready.exports.cancel()
