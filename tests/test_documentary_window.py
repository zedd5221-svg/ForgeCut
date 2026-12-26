"""The window for a documentary. The text is read without a voice, and the analysis is only played."""

import sys

import pytest
from PySide6.QtCore import QMimeData, QUrl
from PySide6.QtGui import QAction

from forgecut.analysis import analyzer as analyzer_module, result
from forgecut.analysis.models import SpeechModel
from forgecut.core.ffmpeg import run_tool
from forgecut.core.paths import app_dir, narration_dir
from forgecut.documentary import REASON
from forgecut.documentary.director import KINDS, main_text
from forgecut.documentary.make import is_ours
from forgecut.plan.schema import Clip, EditPlan, Format
from forgecut.plan.timing import Arrangement
from forgecut.ui import documentary as documentary_module

from .test_analysis import FAKE
from .test_window import pause, wait, window  # noqa: F401

TEXT = """The sea

In 1521, Ferdinand Magellan reached the Philippines. From 1565 on, large ships sailed from Manila to Acapulco.
About 12% of the people live in Metro Manila. The sea still decides how people live."""


@pytest.fixture(autouse=True)
def no_windows_voices(monkeypatch):
    monkeypatch.setattr(documentary_module, "windows_voices", lambda: ["Microsoft Zira Desktop"])


@pytest.fixture
def opened(window):  # noqa: F811
    window.open_documentary()
    yield window.documentary
    window.documentary.reject()


@pytest.fixture
def made(opened):
    """A documentary of a text."""
    pick(opened.voice, "silent")
    opened.text.setPlainText(TEXT)
    opened.read.click()
    wait(lambda: opened.now is not None, 30)
    opened.player.pause()
    return opened


@pytest.fixture
def listens(monkeypatch, tmp_path):
    note, mode = tmp_path / "note.txt", {"now": "fine"}
    monkeypatch.setenv("PYTHONPATH", str(app_dir()))
    monkeypatch.setattr(SpeechModel, "ready", True)
    monkeypatch.setattr(analyzer_module, "worker_command", lambda job: [sys.executable, "-X", "utf8", "-u", FAKE, mode["now"], str(note), job.model_dump_json()])
    return mode


def pick(box, key):
    box.setCurrentIndex(box.findData(key))
    box.activated.emit(box.currentIndex())


def choose(made, kind, number=1):
    made.list.setCurrentIndex(made.list.rows.index(number))
    pick(made.kind, kind)
    return made.now.scenes[number]


def test_a_text_becomes_layers_on_the_timeline(window, made):  # noqa: F811
    first = made.now.scenes
    assert first[0].kind == "chapter" and first[2].kind == "route" and made.design.tall  # the others are up to chance
    assert made.list.rows.rows[0][1] == "Title: The sea" and not made.read.isEnabled() and not made.places.isVisible()
    wait(lambda: made._tune_key() in made._tunes and not made.stage._image.isNull(), 30)
    made.use.click()
    plan, order = window.project.plan, Arrangement(window.project.plan)
    assert not made.isVisible() and len(plan.video) == 1 and (plan.format.width, plan.format.height) == (1080, 1920)
    kinds = {l.settings.kind for l in plan.layers if l.type == "effect"}
    assert {"doc_chapter", "doc_map"} <= kinds and {"caption", "sound", "music"} <= {l.type for l in plan.layers}
    assert all(l.locked and l.reason.startswith(REASON) for l in plan.layers if is_ours(l))
    files = window._media()
    assert plan.media_ids() <= set(files) and all(files[m].path.parent == narration_dir() for m in plan.media_ids())
    assert next(l for l in plan.layers if l.type == "music").end == pytest.approx(order.length)
    assert window.preview.editing and window.editor.undo_label == "documentary"
    one = next(l for l in plan.layers if l.type == "effect" and l.settings.kind == "doc_map")
    window.editor.select({one.id})
    pause(0.1)
    assert window.side.inspector.isVisible()
    window.editor.undo()
    assert not window.project.plan.video and not window.project.plan.layers


def test_a_scene_can_be_changed(made):
    scene = choose(made, "number")
    assert scene.kind == "number" and made.list.rows.rows[1][1].startswith("Large number: ")
    made.words.setPlainText("1521\nthe year it began")
    wait(lambda: made.now.scenes[1].text)
    assert main_text(made.now.scenes[1], made.design) == "1521\nthe year it began" and "the year it began" in made.list.rows.rows[1][1]
    seed, other = made.now.scenes[1].seed, made.now.scenes[1].other
    made.other.click()
    made.page.click()
    assert made.now.scenes[1].seed != seed and made.now.scenes[1].other != other and made.now.scenes[1].text
    # it stays when something about the whole is changed
    made.title.setText("My film")
    made.title.editingFinished.emit()
    assert made.now.scenes[1].text.startswith("1521") and made.now.wishes.title == "My film"
    shape = [s.kind for s in made.now.scenes]
    made.captions.click()
    wait(lambda: not made._arranging)
    assert made.now.scenes[1].text.startswith("1521") and [s.kind for s in made.now.scenes] == shape and not any(l.type == "caption" for l in made.plan().layers)


def test_every_kind_can_be_shown(made):
    for kind in KINDS:
        if kind != "speaker":
            assert choose(made, kind).kind == kind and made.words.toPlainText().strip()
    assert made.kind.findData("speaker") < 0  # there is nobody to see


def test_another_one_is_kept_beside_the_first(made):
    first = made.now
    for _ in range(3):
        made.more.click()
    assert len(made.versions) == 4 and made.at == 3 and made._count.text() == "Version 4 of 4"
    assert len({v.wishes.seed for v in made.versions}) == 4
    pick(made.look, "old")
    assert made.now.wishes.look == "old" and made.design.look == "old"
    for _ in range(3):
        made.before.click()
    assert made.now == first and made.look.currentData() == "" and made.after.isEnabled()


def test_music_and_sounds_are_a_choice(window, made):  # noqa: F811
    pick(made.music, "")
    made.effects.click()
    assert not made.tune.isEnabled() and not [l for l in made.plan().layers if l.type in ("music", "sound")]
    pick(made.shapes, "16:9")
    wait(lambda: not made._arranging)
    made.use.click()
    assert window.project.plan.format.width == 1920 and len(window.project.media) == 1
    window.open_documentary()  # what was made is still there
    assert made.now is not None and made.music.currentData() == "" and made.places.isVisible() and made.places.currentData() == "over"


def test_own_picture_in_a_scene(window, made, clips, tmp_path):  # noqa: F811
    picture = tmp_path / "harbor.png"
    run_tool("ffmpeg", ["-v", "error", "-f", "lavfi", "-i", "testsrc2=s=64x64", "-frames:v", "1", picture])
    choose(made, "photo")
    pick(made.look, "paper")
    made._picture_for = 1
    window._path_for_documentary(picture, True)
    wait(lambda: made.now.scenes[1].picture)
    assert "harbor" in made.picture.text() and made.no_picture.isVisible()
    made.use.click()
    item = next(i for i in window.project.media if i.path == picture)
    assert any(l.type == "effect" and l.settings.media_id == item.id for l in window.project.plan.layers)


def test_a_video_is_listened_to(window, opened, clips, listens):  # noqa: F811
    window.import_media([clips / "normal's [1].mp4"])
    wait(lambda: window.project.media)
    item = window.project.media[0]
    opened.take(item)
    assert opened.source.currentData() == "file" and not opened.from_text and opened.listen.isVisible() and opened.now is None
    opened.listen.click()
    wait(lambda: opened.now is not None, 30)
    opened.player.pause()
    assert opened.ground.speaker and opened._cover_line.isVisible() and not opened.listen.isVisible() and opened.kind.findData("speaker") >= 0 or opened._row() < 0
    choose(opened, "words", 0)
    pick(opened.cover, "all")
    opened.use.click()
    plan = window.project.plan
    assert {c.media_id for c in plan.video} == {item.id} and any(is_ours(l) for l in plan.layers)


def test_over_the_edit_that_is_there(window, opened, clips, listens):  # noqa: F811
    window.import_media([clips / "normal's [1].mp4"])
    wait(lambda: window.project.media)
    item = window.project.media[0]
    clip = Clip(media_id=item.id, start=0, end=item.duration)
    window.editor.apply(EditPlan(format=Format(width=320, height=180, fps=30), video=(clip,)), "test")
    opened.reject()
    window.open_documentary(item)
    assert opened.places.currentData() == "over"
    opened.listen.click()
    wait(lambda: opened.now is not None, 30)
    choose(opened, "words", 0)
    opened.use.click()
    plan = window.project.plan
    assert plan.video == (clip,) and plan.format.width == 320 and any(is_ours(l) for l in plan.layers)
    assert [v for v in window.project.versions if "documentary" in v.name]


def test_what_can_go_wrong_is_said(window, opened, clips, listens, monkeypatch, tmp_path):  # noqa: F811
    opened.text.setPlainText("https://example.com/watch?v=1")
    assert "Download" in opened.long.text() and not opened.read.isEnabled()
    opened.text.setPlainText("x " * 15000)
    assert "too long" in opened.long.text() and not opened.read.isEnabled()
    opened.text.setPlainText(" \n ")
    assert not opened.read.isEnabled()
    wait(lambda: opened.voice.findData("windows:Microsoft Zira Desktop") >= 0)
    opened.voice.addItem("Gone", "windows:Nobody at all")
    pick(opened.voice, "windows:Nobody at all")
    opened.text.setPlainText("It works like this.")
    opened.read.click()
    wait(lambda: opened.run is None, 30)
    assert opened.notice.isVisible() and opened.now is None and opened.read.isEnabled()
    listens["now"] = "error"
    window.import_media([clips / "song.mp3"])
    wait(lambda: window.project.media)
    opened.take(window.project.media[0])
    assert not opened.notice.isVisible()
    opened.listen.click()
    wait(lambda: opened.notice.isVisible(), 30)
    assert opened.listen.isVisible()


def test_no_shortcut_is_used_twice(window):  # noqa: F811
    keys = [a.shortcut().toString() for a in window.findChildren(QAction) if not a.shortcut().isEmpty()]
    assert "Ctrl+M" in keys and len(keys) == len(set(keys))


def test_reading_can_be_stopped(opened):
    pick(opened.voice, "silent")
    opened.text.setPlainText(TEXT)
    opened.read.click()
    assert opened.run is not None and opened.stop.isVisible() and not opened.read.isEnabled()
    opened.stop.click()
    pause(0.5)
    assert opened.run is None and opened.now is None and opened.read.isEnabled() and not opened._busy.isVisible()


def test_files_are_dropped_on_the_text(window, opened, clips, tmp_path):  # noqa: F811
    note = tmp_path / "my notes.txt"
    note.write_text("Rice is grown in Luzon.", encoding="utf-8")

    def drop(path):
        data = QMimeData()
        data.setUrls([QUrl.fromLocalFile(str(path))])
        opened.text.insertFromMimeData(data)

    drop(note)
    assert opened.text.toPlainText() == "Rice is grown in Luzon." and opened.from_text
    drop(clips / "song.mp3")
    wait(lambda: opened.item is not None)
    assert opened.source.currentData() == "file" and opened.file_name.text() == "song.mp3"
    drop(tmp_path / "x.exe")
    assert opened.notice.isVisible()


def test_the_choices_are_kept(window, opened):  # noqa: F811
    opened.text.setPlainText("My text")
    pick(opened.look, "night")
    pick(opened.voice, "silent")
    opened.effects.setChecked(False)
    opened.reject()
    kept = documentary_module.DocumentaryWindow(window.settings, window.analyzer, lambda: None, lambda: False, lambda: [], window)
    assert kept.text.toPlainText() == "My text" and kept.look.currentData() == "night" and kept.voice.currentData() == "silent" and not kept.effects.isChecked() and kept.captions.isChecked()
    kept.close_player()


def test_words_of_a_video_are_not_read_as_a_narration(window, opened, clips, listens):  # noqa: F811
    """Only a text has lines that are titles."""
    window.import_media([clips / "song.mp3"])
    wait(lambda: window.project.media)
    opened.take(window.project.media[0])
    opened.listen.click()
    wait(lambda: opened.now is not None, 30)
    assert not any(b.heading for b in opened.ground.beats) and result.load(result.file_key(window.project.media[0].path)).transcript.model != result.READ
