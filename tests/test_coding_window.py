"""The window for a coding edit, with a program that only plays the analysis."""

import sys

import pytest
from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDropEvent
from PySide6.QtWidgets import QFileDialog

from forgecut.analysis import analyzer as analyzer_module
from forgecut.analysis.models import SpeechModel
from forgecut.coding.themes import THEMES, three
from forgecut.coding.typed import typed
from forgecut.core.ffmpeg import run_tool
from forgecut.core.paths import app_dir
from forgecut.plan.schema import Clip, EditPlan, Format
from forgecut.plan.timing import Arrangement, span
from forgecut.ui.coding import last_designs

from .test_analysis import FAKE
from .test_look import frames_in, make, shown
from .test_window import pause, wait, window  # noqa: F401


@pytest.fixture
def listens(monkeypatch, tmp_path):
    """Says what the program must do, and tells what it was asked."""
    note, mode = tmp_path / "note.txt", {"now": "fine"}

    def command(job):
        asked.append(job)
        return [sys.executable, "-X", "utf8", "-u", FAKE, mode["now"], str(note), job.model_dump_json()]

    asked = []
    monkeypatch.setenv("PYTHONPATH", str(app_dir()))
    monkeypatch.setattr(SpeechModel, "ready", True)
    monkeypatch.setattr(analyzer_module, "worker_command", command)
    mode["asked"] = asked
    return mode


@pytest.fixture
def coding(window, clips, listens):  # noqa: F811
    """The window with a song that was listened to."""
    window.import_media([clips / "song.mp3"])
    wait(lambda: window.project.media)
    window.open_coding()
    wait(lambda: window.coding.now is not None)
    yield window.coding
    window.coding.reject()


def code_of(window):  # noqa: F811
    return [l for l in window.project.plan.layers if l.type == "effect" and l.settings.code]


def pick(box, key):
    box.setCurrentIndex(box.findData(key))
    box.activated.emit(box.currentIndex())


def test_a_song_becomes_a_video(window, coding, listens):  # noqa: F811
    assert [(j.song, j.lyrics) for j in listens["asked"]] == [(True, "")]
    assert coding.words.toPlainText() == "never let go\nstay with me" and coding.title.text() == "song"
    assert [w.text for l in coding.now.code.lines for w in l.words][:6] == ["never", "let", "go", "stay", "with", "me"]
    assert coding.lines.rows.rows and coding.places.currentData() == "new"
    wait(lambda: coding.item.id in coding._sounds and not coding.stage._image.isNull())
    coding.use.click()
    plan = window.project.plan
    assert not coding.isVisible() and len(plan.video) == 1 and (plan.format.width, plan.format.height) == (1080, 1920)
    assert window.preview.editing and window.editor.selected == {code_of(window)[0].id}
    page = window.side.inspector
    assert window.editor.undo_label == "coding edit" and page is not None
    window.editor.undo()
    assert not window.project.plan.video and not window.project.plan.layers


def test_another_song_can_be_chosen(window, coding, clips, monkeypatch):  # noqa: F811
    asked = []
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: asked.append(a) or (str(clips / "normal's [1].mp4"), ""))
    coding.file_wanted.emit()
    wait(lambda: coding.item is not None and coding.item.path.name == "normal's [1].mp4")
    assert "*.mp3" in asked[0][3] and "*.mp4" in asked[0][3]


def test_another_one_is_different_and_the_old_one_is_kept(coding):
    first = coding.now
    for _ in range(3):
        coding.more.click()
    assert len(coding.versions) == 4 and coding.at == 3 and coding._count.text() == "Version 4 of 4"
    looks = [(v.code.language, v.skin, v.way, v.shape) for v in coding.versions]
    assert all(a != b for one, two in zip(looks, looks[1:]) for a, b in zip(one, two))
    assert len(last_designs(coding._settings)) == 4
    for _ in range(3):
        coding.before.click()
    assert coding.now == first and not coding.before.isEnabled() and coding.after.isEnabled()


def test_choices_stay_and_chance_does_the_rest(coding):
    pick(coding.boxes["language"], "rust")
    assert coding.now.code.language == "rust" and len(coding.versions) == 2
    pick(coding.boxes["skin"], "neon")
    pick(coding.boxes["skin"], "own")
    assert coding.now.skin == "own" and not coding._own_colors.isHidden() and len(coding.versions) == 2
    begun = coding.now.color, coding.now.color2, coding.now.color3
    assert begun == three(THEMES["neon"]) and [b.color for b in coding.colors.values()] == list(begun)  # those of the look before
    coding.colors["color2"].set_color("#12AB34")
    coding.colors["color2"].picked.emit("#12AB34")
    pick(coding.boxes["skin"], "ocean")
    pick(coding.boxes["skin"], "own")
    assert (coding.now.color, coding.now.color2, coding.now.color3) == (begun[0], "#12AB34", begun[2])
    coding.fields["size"].box.setValue(80)
    assert coding.now.size == 0.8
    for _ in range(3):
        coding.more.click()
        assert (coding.now.code.language, coding.now.skin, coding.now.size, coding.now.color2) == ("rust", "own", 0.8, "#12AB34")
    assert coding.boxes["way"].itemText(0).startswith("Surprise me (")
    coding.chance.click()
    assert coding.now.skin != "own" and coding.now.code.language != "rust" and coding.boxes["language"].currentData() == ""


def test_the_right_words(window, coding, listens, monkeypatch):  # noqa: F811
    long = []
    look = coding.now.skin, coding.now.code.language
    assert not coding.fit.isEnabled()
    coding.words.setPlainText("always hold on\nnear to me")
    assert coding.fit.isEnabled()
    coding.fit.click()
    assert not coding._busy.isHidden() and not coding.fit.isEnabled()
    wait(lambda: len(coding.versions) == 2)
    assert listens["asked"][-1].lyrics == "always hold on\nnear to me"
    assert [w.text for l in coding.now.code.lines for w in l.words][:6] == ["always", "hold", "on", "near", "to", "me"]
    assert (coding.now.skin, coding.now.code.language) == look and not coding.fit.isEnabled()
    coding.words.setPlainText("la " * 9000)  # someone pasted a whole page
    monkeypatch.setattr(window.analyzer, "hear_song", lambda *a: long.append(a[-1]))
    coding.fit.click()
    assert len(long) == 1 and len(long[0]) <= 8000 and coding.words.toPlainText() == long[0]
    coding.words.setPlainText("")  # only the beat
    coding.fit.click()
    assert "always" not in [w.text for l in coding.now.code.lines for w in l.words] and len(listens["asked"]) == 2


def test_a_line_is_changed_by_hand(coding):
    row = next(n for n, l in enumerate(coding.now.code.lines) if [w.text for w in l.words][-1:] == ["me"])
    coding.lines.setCurrentIndex(coding.lines.rows.index(row))
    assert not coding.line.isHidden()
    old = coding.now.code.lines[row]
    coding.code.setText("stay.with(me, \"please\")")
    coding.code.editingFinished.emit()
    assert coding.now.code.lines[row].code == "stay.with(me, \"please\")" and coding.now.code.lines[row].words == old.words
    pick(coding.extra, "error")
    assert coding.now.code.lines[row].extra == "error" and coding.now.code.lines[row].note and not coding.note.isHidden()
    coding.note.setText("no way")
    coding.note.editingFinished.emit()
    coding.other.click()
    assert coding.now.code.lines[row].code != "stay.with(me, \"please\")" and coding.now.code.lines[row].note == "no way"
    before = coding.now.code.lines[row].words[0].start
    coding.starts.setValue(coding.starts.value() + 0.1)
    assert coding.now.code.lines[row].words[0].start == pytest.approx(before + 0.1)
    many = len(coding.now.code.lines)
    coding.add.click()
    assert len(coding.now.code.lines) == many + 1 and coding.lines.currentIndex().row() == row + 1 and "your line" in coding.code.text()
    coding.remove.click()
    assert len(coding.now.code.lines) == many
    coding.title.setText("Mine")
    coding.title.editingFinished.emit()  # what was changed by hand stays
    assert coding.now.code.title == "Mine" and coding.now.code.lines[row].note == "no way" and len(coding.versions) == 1


def test_the_list_has_the_time_of_every_line(coding):
    for key in ("cpp", "python", "css", "json"):
        pick(coding.boxes["language"], key)
        rows, lines = coding.lines.rows.rows, typed(coding.now.code).rows
        assert len(rows) == len(lines) and [t for t, _ in rows] == sorted(t for t, _ in rows)
        for (at, _), line in zip(rows, lines):
            coding.lines.follow(at)
            assert line.line.words or not len(line.times) or at + coding.now.code.begin == pytest.approx(line.times[0], abs=0.05)


def test_a_part_of_the_song(coding):
    coding.begin.setValue(0.5)
    wait(lambda: len(coding.versions) == 2)
    assert coding.part.currentData() == "own" and coding.now.code.begin == 0.5
    assert min(w.start for l in coding.now.code.lines for w in l.words) >= 0.48
    pick(coding.part, "whole")
    assert (coding.now.code.begin, coding.now.code.end) == (0.0, pytest.approx(coding.item.duration, abs=0.01))


def test_over_and_after_the_video_of_the_user(window, clips, listens):  # noqa: F811
    window.import_media([clips / "normal's [1].mp4", clips / "song.mp3"])
    wait(lambda: len(window.project.media) == 2)
    film, tune = sorted(window.project.media, key=lambda m: m.kind == "audio")
    window.editor.apply(EditPlan(video=(Clip(media_id=film.id, start=0, end=film.duration),)), "clip")
    window.open_coding(tune)
    do = window.coding
    wait(lambda: do.now is not None)
    assert [do.places.itemData(n) for n in range(do.places.count())] == ["end", "over", "instead"]
    pick(do.places, "over")
    assert do.player.scene.plan.layers[0].type == "music" and do.shape.width == film.width
    do.use.click()
    plan = window.project.plan
    assert [l.type for l in plan.layers] == ["music", "effect"] and len(plan.video) == 1 and code_of(window)[0].settings.x < 1
    window.editor.undo()
    window.open_coding(tune)
    wait(lambda: do.now is not None)
    pick(do.places, "end")
    do.use.click()
    assert len(window.project.plan.video) == 2 and span(code_of(window)[0], Arrangement(window.project.plan))[0] == pytest.approx(film.duration, abs=0.01)
    window.editor.undo()
    window.open_coding(tune)
    wait(lambda: do.now is not None)
    pick(do.places, "instead")
    do.use.click()
    assert len(window.project.plan.video) == 1 and window.project.versions[-1].name == "Before the coding edit"


def test_one_that_is_there_is_changed(window, coding):  # noqa: F811
    coding.use.click()
    layer = code_of(window)[0]
    window.open_coding()  # the one in the edit
    assert coding.versions == [layer.settings] and coding.places.isHidden() and coding._shape_card.isHidden()
    coding.more.click()
    coding.use.click()
    assert [l.id for l in code_of(window)] == [layer.id] and code_of(window)[0].settings != layer.settings and len(window.project.plan.video) == 1
    now = code_of(window)[0].settings
    window.commands.code_wanted.emit(layer.id, True)  # the button in the Inspector
    new = code_of(window)[0].settings
    assert (new.skin, new.code.language) != (now.skin, now.code.language) and (new.code.begin, new.code.end) == (now.code.begin, now.code.end)
    assert window.editor.undo_label == "another coding edit"
    window.commands.code_wanted.emit(layer.id, False)
    assert coding.isVisible()


def test_nothing_goes_wrong_without_words_or_with_an_error(window, listens, tmp_path):  # noqa: F811
    listens["now"] = "error"
    run_tool("ffmpeg", ["-v", "error", "-f", "lavfi", "-i", "sine=d=8", tmp_path / "long.mp3"])
    window.import_media([tmp_path / "long.mp3"])
    wait(lambda: window.project.media)
    window.open_coding()
    do = window.coding
    wait(lambda: not do.notice.isHidden())
    assert "could not be downloaded" in do.notice.text() and do.now is None and not do.use.isEnabled() and do.listen.isEnabled()
    pause(0.6)
    assert len(listens["asked"]) == 1 and not window.analyzer.queue  # it doesn't try again and again
    listens["now"] = "silent"
    do.listen.click()
    wait(lambda: do.now is not None)
    assert "No words were heard" in do.notice.text() and [w for l in do.now.code.lines for w in l.words]


def test_closing_stops_the_listening(window, clips, listens):  # noqa: F811
    listens["now"] = "slow"
    window.import_media([clips / "song.mp3"])
    wait(lambda: window.project.media)
    window.open_coding()
    wait(lambda: window.analyzer.queue and window.analyzer.queue[0].step)
    window.coding.reject()
    assert not window.analyzer.queue


def test_without_a_song(window, clips, listens):  # noqa: F811
    window.open_coding()
    do = window.coding
    assert do.isVisible() and do.now is None and not do.use.isEnabled() and not do.more.isEnabled() and "Choose a song" in do.stage.text
    wanted = []
    do.file_wanted.connect(lambda: wanted.append(1))
    window._with_file(clips / "song.mp3", do.take_song)
    wait(lambda: do.now is not None)
    assert do.item.path.name == "song.mp3"


def test_the_model_is_not_downloaded_without_asking(window, clips, listens, monkeypatch):  # noqa: F811
    monkeypatch.setattr(SpeechModel, "ready", False)
    window.import_media([clips / "song.mp3"])
    wait(lambda: window.project.media)
    window.open_coding()
    pause(0.4)
    assert not listens["asked"] and "downloads the speech model" in window.coding.hint.text() and window.coding.listen.isEnabled()


def test_the_song_leaves_the_project(window, coding):  # noqa: F811
    coding.use.click()
    window.remove_media(window.project.media[0])
    assert window.told[-1][0] == "This file is used in your edit" and code_of(window)
    window.commands.select_all()
    window._delete()
    window.remove_media(window.project.media[0])
    assert not window.project.plan.layers and not window.project.plan.video


def test_the_export_is_what_the_preview_shows(window, coding, tmp_path):  # noqa: F811
    pick(coding.boxes["way"], "follow")
    coding.use.click()
    shape = Format(width=180, height=320, fps=30)
    plan, item = window.project.plan.changed(format=shape), window.project.media[0]
    seen = frames_in(make(plan, [item], tmp_path / "x", shape), 180, 320)
    preview = shown(plan, [item], range(len(seen)), shape)
    assert len(seen) == round(item.duration * 30) and preview.max() > 150
    light = 16 + (preview[..., 2] * 0.2126 + preview[..., 1] * 0.7152 + preview[..., 0] * 0.0722) * 219 / 255
    assert abs(seen.astype(float) - light).mean(axis=(1, 2)).max() < 3


def test_files_are_dropped_on_the_window(window, coding, clips, tmp_path):  # noqa: F811
    note = tmp_path / "my words.txt"
    note.write_text("one line\nand another", encoding="utf-8")

    def drop(path):
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(str(path))])
        coding.dropEvent(QDropEvent(QPointF(5, 5), Qt.DropAction.CopyAction, data, Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier))

    drop(note)
    assert coding.words.toPlainText() == "one line\nand another" and coding.pages.page == "words"
    first = coding.item
    drop(clips / "normal's [1].mp4")
    wait(lambda: coding.item is not first and coding.now is not None)
    assert coding.item.path.name == "normal's [1].mp4" and len(window.project.media) == 2
    note.with_suffix(".xyz").write_text("no")
    drop(note.with_suffix(".xyz"))
    assert not coding.notice.isHidden() and "Drop a song" in coding.notice.text() and coding.now is not None
