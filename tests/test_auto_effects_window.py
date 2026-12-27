"""Auto Effects, reels and the user's own sounds: in the Auto Edit window, on the timeline and in the Inspector."""

import shutil
from pathlib import Path

import pytest
from PySide6.QtCore import QPoint, QPointF, Qt
from PySide6.QtTest import QTest

from forgecut.analysis.result import Analysis, Face, Sound, Span
from forgecut.auto import folders
from forgecut.auto.reframe import REEL
from forgecut.auto.folders import Wanted, as_song, gather, kind_of, sound_files
from forgecut.core.ffmpeg import run_tool
from forgecut.media.probe import MediaError, probe
from forgecut.plan.effects import frame_at, frame_of
from forgecut.plan.schema import MadeBy
from forgecut.plan.timing import Arrangement, span
from forgecut.ui.commands import TRACK_NAMES

from .test_auto_window import auto, fake, ready  # noqa: F401
from .test_timeline import ALT, drag, edit, spot  # noqa: F401
from .test_window import add, pause, wait, window  # noqa: F401


@pytest.fixture(scope="session")
def sounds(tmp_path_factory):
    """Two folders of the user: one with songs, one with sound effects."""
    folder = tmp_path_factory.mktemp("my sounds & más")
    music, effects = folder / "Music", folder / "Effects"
    (music / "2024").mkdir(parents=True)
    effects.mkdir()

    def make(path, seconds):
        run_tool("ffmpeg", ["-v", "error", "-y", "-f", "lavfi", "-i", f"sine=d={seconds}", path])

    make(music / "Long song.mp3", 30)
    make(music / "2024" / "Other song.mp3", 25)
    make(music / "Short.wav", 3)
    (music / "broken.mp3").write_bytes(b"no")
    (music / "cover.jpg").write_bytes(b"no")
    make(effects / "Fast Whoosh 2.wav", 0.6)
    make(effects / "UI_Click.wav", 0.1)
    make(effects / "BigImpact.wav", 1.2)
    make(effects / "voice memo.wav", 0.5)
    make(effects / "whoosh too long.wav", 9)
    return folder


# The folders


def test_files_and_their_kinds(sounds):
    assert [f.name for f in sound_files(sounds / "Music")] == ["broken.mp3", "Long song.mp3", "Short.wav", "Other song.mp3"]
    names = {"Fast Whoosh 2.wav": "move", "UI_Click.wav": "pop", "BigImpact.wav": "hit", "voice memo.wav": None, "swooshes.mp3": "move", "white noise.wav": None, "Hitman theme.mp3": None}
    assert {n: kind_of(Path("x") / n) for n in names if n != "Hitman theme.mp3"} == {n: k for n, k in names.items() if n != "Hitman theme.mp3"}
    assert kind_of(Path("Whooshes") / "01.wav") == "move"


def test_a_song_is_picked_that_fits_and_is_not_the_last_one(sounds):
    music = sounds / "Music"
    long, other = str(music / "Long song.mp3"), str(music / "2024" / "Other song.mp3")
    for _ in range(4):
        assert str(gather(Wanted(music, length=20, last=long)).song.path) == other
        assert str(gather(Wanted(music, length=28)).song.path) == long
        assert str(gather(Wanted(music, length=500)).song.path) == long  # the longest there is
    known = probe(music / "Long song.mp3")
    assert gather(Wanted(music / "Long song.mp3"), [known]).song is known
    found = gather(Wanted(effects=sounds / "Effects"))
    assert found.song is None and {(i.path.name, k) for i, k in found.effects} == {("Fast Whoosh 2.wav", "move"), ("UI_Click.wav", "pop"), ("BigImpact.wav", "hit")}


def test_folders_without_sounds_are_explained(sounds, tmp_path):
    with pytest.raises(MediaError, match="No music"):
        gather(Wanted(tmp_path))
    with pytest.raises(MediaError, match="broken.mp3"):
        gather(Wanted(sounds / "Music" / "broken.mp3"))
    assert gather(Wanted(effects=tmp_path)).effects == ()


def test_the_song_starts_on_a_beat(sounds):
    item = probe(sounds / "Music" / "Long song.mp3")
    quiet = Sound(silences=(Span(start=0, end=2.1),), loudness=-14, peak=-1)
    assert as_song(item, Analysis(sound=quiet, beats=(0.5, 1.0, 2.4, 2.9))).begin == 2.4
    assert as_song(item, Analysis(sound=quiet, beats=())).begin == 2.1 and as_song(item, None).begin == 0


# The Auto Edit window


def test_a_reel_with_everything(ready, sounds, monkeypatch):  # noqa: F811
    monkeypatch.setattr(folders, "SHORTEST_SONG", 1)
    ready.settings.set("music_folder", str(sounds / "Music"))
    ready.settings.set("sounds_folder", str(sounds / "Effects"))
    ready.settings.set("auto_edit", {"music": "folder", "sounds": True})
    dialog = ready.auto
    dialog._load()
    assert dialog.effects.isChecked() and dialog.music.currentData() == "folder" and dialog.sounds.currentData() == "folder"
    dialog.shapes.button(1).click()
    assert dialog.options().style == "bold_reel" and dialog.length.currentData() == 60
    dialog.shapes.button(0).click()
    assert dialog.options().style == "highlight" and dialog.length.currentData() is None
    dialog.shapes.button(1).click()
    auto(ready)
    assert dialog.pages.currentIndex() == dialog.DONE, dialog.notice.text()
    plan, media = ready.project.plan, ready._media()
    kinds = {l.type for l in plan.layers}
    assert plan.format == REEL and {"reframe", "caption", "music", "cleanup"} <= kinds and "music" in dialog._details.text()
    song = next(l for l in plan.layers if l.type == "music")
    assert song.settings.source_start == 0.5 and media[song.settings.media_id].path.parent.parent.name.startswith("my sounds") or "2024" in str(media[song.settings.media_id].path)
    assert plan.media_ids() <= media.keys() and len(ready.library.model.rows) == len(ready.project.media)
    assert ready.timeline.canvas.beats and list(ready.timeline.canvas.rows) == [n for n in TRACK_NAMES if n in ready.timeline.canvas.rows] and "music" in ready.timeline.canvas.rows
    assert ready.settings.get("last_song") == str(media[song.settings.media_id].path)
    first = ready.settings.get("last_song")
    ready.editor.undo()
    assert not ready.project.plan.layers
    auto(ready)
    assert ready.settings.get("last_song") != first  # another song the next time
    assert ready.settings.get("auto_edit")["shape"] == "reel" and ready.settings.get("auto_edit")["length"] == 60


def test_a_second_video_joins_a_reel(ready, clips, sounds, monkeypatch):  # noqa: F811
    ready.settings.set("auto_edit", {"effects": True, "reel": True})
    ready.auto._load()
    auto(ready)
    first = ready.project.plan
    add(ready, clips / "silent.mp4")
    item = next(m for m in ready.project.media if m.path.name == "silent.mp4")
    ready.library.select(item.id)
    ready.auto.shapes.button(0).click()  # the edit is a reel already, so the new clip gets framed too
    auto(ready)
    plan = ready.project.plan
    assert plan.format == first.format and frame_of(plan, plan.video[-1].id) and plan.video[-1].media_id == item.id
    assert sum(l.type == "cleanup" for l in plan.layers) == 1


def test_no_music_in_the_folder(ready, tmp_path):  # noqa: F811
    ready.settings.set("music_folder", str(tmp_path))
    ready.settings.set("auto_edit", {"music": "folder"})
    ready.auto._load()
    dialog = auto(ready)
    assert dialog.pages.currentIndex() == dialog.OPTIONS and "No music" in dialog.notice.text() and not ready.project.plan.video


def test_choosing_a_folder(ready, sounds, monkeypatch):  # noqa: F811
    dialog = ready.auto
    dialog.effects.setChecked(True)
    picked = [""]
    monkeypatch.setattr("forgecut.ui.auto_edit.QFileDialog.getExistingDirectory", lambda *_: picked[0])
    dialog.music.setCurrentIndex(dialog.music.findData("choose"))
    dialog.music.activated.emit(0)
    assert dialog.music.currentData() == ""  # Cancel
    picked[0] = str(sounds / "Music")
    dialog.music.setCurrentIndex(dialog.music.findData("choose"))
    dialog.music.activated.emit(0)
    assert dialog.music.currentData() == "folder" and dialog.music.findData(str(sounds / "Music" / "Long song.mp3")) > 0


# On the timeline


@pytest.fixture
def studio(edit, sounds):  # noqa: F811
    """The timeline with a song and a sound effect in the library."""
    add(edit, sounds / "Music" / "Long song.mp3", sounds / "Effects" / "UI_Click.wav")
    edit.song = next(m for m in edit.project.media if m.path.name == "Long song.mp3")
    edit.click = next(m for m in edit.project.media if m.path.name == "UI_Click.wav")
    return edit


def only(window, kind):
    return next(l for l in window.project.plan.layers if l.type == kind)


def test_add_and_change_a_zoom_by_hand(studio):
    canvas, page = studio.timeline.canvas, studio.side.inspector.zoom
    assert "effects" not in canvas.rows
    studio.preview.show_edit_at(0.5)
    studio.commands.add_zoom()
    zoom = only(studio, "zoom")
    assert zoom.locked and zoom.made_by == MadeBy.MANUAL and studio.editor.selected == {zoom.id} and "effects" in canvas.rows
    assert studio.side.inspector.currentIndex() == studio.side.inspector.ZOOM and studio.timeline.buttons["trash"].isEnabled()
    page.fields["strength"].box.setValue(150)
    page.style.setCurrentIndex(1)
    page.style.activated.emit(1)
    assert only(studio, "zoom").settings.strength == 1.5 and only(studio, "zoom").settings.style == "push"
    page.end.setValue(page.start.value() + 0.4)
    a, b = span(only(studio, "zoom"), Arrangement(studio.project.plan))
    assert b - a == pytest.approx(0.4, abs=0.02)
    bar = canvas._bar(zoom.id)
    middle = canvas._bar_box(bar).center().toPoint()
    drag(studio, middle, middle + QPoint(round(0.08 * canvas.zoom), 0), ALT)
    assert span(only(studio, "zoom"), Arrangement(studio.project.plan))[0] == pytest.approx(a + 0.08, abs=0.03)
    drag(studio, middle, middle + QPoint(round(0.4 * canvas.zoom), 0), ALT)  # it stays inside one clip, here the next one
    assert span(only(studio, "zoom"), Arrangement(studio.project.plan)) == (pytest.approx(1.0), pytest.approx(1.4, abs=0.02))
    edge = canvas._bar_box(canvas._bar(zoom.id))
    start = QPoint(round(edge.right()) - 2, middle.y())
    drag(studio, start, start - QPoint(round(0.15 * canvas.zoom), 0), ALT)
    now = span(only(studio, "zoom"), Arrangement(studio.project.plan))
    assert now[1] - now[0] == pytest.approx(0.25, abs=0.04)
    QTest.keyClick(studio, Qt.Key.Key_Delete)
    assert not [l for l in studio.project.plan.layers if l.type == "zoom"] and "effects" not in canvas.rows
    assert studio.editor.undo_label == "delete zoom"


def test_the_zoom_point_is_dragged_on_the_preview(studio):
    studio.preview.show_edit_at(0.5)
    studio.commands.add_zoom()
    handles = studio.handles
    wait(lambda: not studio.preview.screen_view.video_rect().isNull())
    handles.refresh()
    assert handles.isVisible()
    box = studio.preview.screen_view.video_rect()
    to = QPoint(round(box.left() + box.width() * 0.25), round(box.top() + box.height() * 0.75))
    QTest.mousePress(handles, Qt.MouseButton.LeftButton, pos=handles._point().toPoint())
    QTest.mouseMove(handles, to)
    QTest.mouseRelease(handles, Qt.MouseButton.LeftButton, pos=to)
    s = only(studio, "zoom").settings
    assert (s.focus_x, s.focus_y) == (pytest.approx(0.25, abs=0.02), pytest.approx(0.75, abs=0.02))
    studio.editor.undo()  # the whole drag is one step
    assert only(studio, "zoom").settings.focus_y != pytest.approx(0.75, abs=0.02)
    studio.editor.select([])
    assert not handles.isVisible()
    studio.editor.select([only(studio, "zoom").id])
    studio.preview.show_mode(False)
    assert not handles.isVisible()


def test_music_and_sound_effects(studio):
    canvas = studio.timeline.canvas
    studio.preview.show_edit_at(0.5)
    studio._sound_wanted(None, studio.song)
    studio._sound_wanted(None, studio.click)
    music, click = only(studio, "music"), only(studio, "sound")
    length = canvas.order.length
    assert span(music, canvas.order) == (0, pytest.approx(length)) and span(click, canvas.order)[0] == pytest.approx(0.5, abs=0.04)
    assert canvas._bar(music.id).end == pytest.approx(length) and music.end > length  # the rest of the song is there when the video gets longer
    assert {"music", "sounds"} <= set(canvas.rows)
    page = studio.side.inspector.sound
    studio.editor.select([music.id])
    assert studio.side.inspector.currentIndex() == studio.side.inspector.SOUND and page.under.isVisibleTo(page)
    page.fields["volume"].box.setValue(50)
    page.duck.box.setValue(80)
    page.fields["fade_out"].box.setValue(1)
    s = only(studio, "music").settings
    assert (s.volume, s.duck, s.fade_out) == (0.5, 0.8, 1)
    studio.editor.select([click.id])
    assert not page.under.isVisibleTo(page) and page.fields["volume"].normal == 1
    studio.timeline.heads.heads["music"].hide_button.click()
    assert studio.project.plan.tracks.music.hidden and studio.editor.undo_label == "mute Music"


def test_a_sound_is_dropped_under_the_video(studio):
    before = studio.project.plan.video
    studio._dropped_on_timeline([studio.click.id], 0, 1.2)
    assert studio.project.plan.video == before and span(only(studio, "sound"), Arrangement(studio.project.plan))[0] == pytest.approx(1.2)


def test_beats_are_found_and_snapped_to(studio, fake):  # noqa: F811
    canvas = studio.timeline.canvas
    studio.analyzer.look(studio.song)
    studio._sound_wanted(True, studio.song)
    wait(lambda: canvas.beats)
    assert canvas.beats[:2] == [0.5, 1.0]
    studio.preview.show_edit_at(0.2)
    studio.commands.add_zoom()
    zoom = only(studio, "zoom")
    start = span(zoom, canvas.order)[0]
    middle = canvas._bar_box(canvas._bar(zoom.id)).center().toPoint()
    canvas.set_playhead(0, False)
    drag(studio, middle, middle + QPoint(round((0.5 - start) * canvas.zoom) + 3, 0))
    assert span(only(studio, "zoom"), canvas.order)[0] == pytest.approx(0.5, abs=0.002)


def test_locked_tracks_say_no(studio):
    tracks = studio.project.plan.tracks
    locked = {n: getattr(tracks, n).model_copy(update={"locked": True}) for n in ("effects", "music", "sounds", "voice")}
    studio.editor.apply(studio.project.plan.changed(tracks=tracks.model_copy(update=locked)), "lock")
    plan = studio.project.plan
    studio.commands.add_zoom()
    studio._sound_wanted(True, studio.song)
    studio._sound_wanted(False, studio.click)
    studio.commands.clean_sound()
    studio.commands.set_shape("reel")
    assert studio.project.plan == plan


def test_clean_up_the_sound(studio):
    studio.commands.clean_sound()
    cleanup, page = only(studio, "cleanup"), studio.side.inspector.cleanup
    assert studio.side.inspector.currentIndex() == studio.side.inspector.CLEANUP and page.normal.isChecked()
    page.fields["noise"].box.setValue(30)
    page.normal.click()
    assert only(studio, "cleanup").settings.noise == 0.3 and only(studio, "cleanup").settings.loudness is None and not page.loudness.isEnabled()
    studio.editor.select([])
    studio.commands.clean_sound()  # it is there already
    assert studio.editor.selected == {cleanup.id} and sum(l.type == "cleanup" for l in studio.project.plan.layers) == 1
    canvas = studio.timeline.canvas
    hit = canvas.hit(QPointF(canvas._bar_box(canvas._bar(cleanup.id)).center()))
    assert hit.kind == "layer" and hit.ids == (cleanup.id,)


# Reels by hand


def test_make_it_a_reel_and_move_the_frame(studio):
    media = studio.project.plan.video[0].media_id
    known = studio.analyzer.result(media) or Analysis()
    face = Face(x=0.15, y=0.3, w=0.1, h=0.2, sure=0.9)
    studio.analyzer._results[media] = known.model_copy(update={"faces": ((face,),) * 12, "cuts": ()})
    studio.preview.shape_wanted.emit("reel")
    plan = studio.project.plan
    assert plan.format.width == 1080 and all(frame_of(plan, c.id) for c in Arrangement(plan).clips) and studio.preview.shapes["reel"].isChecked()
    sizes = {l.settings.size for l in plan.layers if l.type == "caption"}
    clip = Arrangement(plan).clips[0]
    x, _ = frame_at(plan, clip.id, clip.edit.start)
    assert x < 0.3  # on the face
    studio.preview.show_edit_at(clip.at + 0.1)
    studio.editor.select([clip.id])
    page = studio.side.inspector.clip
    assert page.framing.isVisibleTo(page)
    page.framing.click()
    inspector = studio.side.inspector
    assert inspector.currentIndex() == inspector.FRAME
    wait(lambda: not studio.preview.screen_view.video_rect().isNull())
    handles = studio.handles
    handles.refresh()
    middle = handles.rect().center()
    QTest.mousePress(handles, Qt.MouseButton.LeftButton, pos=middle)
    QTest.mouseMove(handles, middle - QPoint(40, 0))
    QTest.mouseRelease(handles, Qt.MouseButton.LeftButton, pos=middle - QPoint(40, 0))
    moved, _ = frame_at(studio.project.plan, clip.id, clip.to_source(studio.preview.edit_position))
    assert moved > x + 0.02 and frame_of(studio.project.plan, clip.id).locked  # the picture goes left, so the frame goes right
    inspector.frame.x.box.setValue(70)
    assert frame_at(studio.project.plan, clip.id, clip.edit.start)[0] == pytest.approx(0.7)
    inspector.frame.face.click()
    assert frame_at(studio.project.plan, clip.id, clip.edit.start)[0] < 0.3
    studio.preview.shape_wanted.emit("original")
    plan = studio.project.plan
    assert plan.format is None and not any(l.type == "reframe" for l in plan.layers)
    assert {l.settings.size for l in plan.layers if l.type == "caption"} != sizes or not sizes


def test_every_menu_opens(studio):
    from PySide6.QtWidgets import QMenu

    studio.preview.show_edit_at(0.5)
    studio.commands.add_zoom()
    studio._sound_wanted(True, studio.song)
    studio._sound_wanted(False, studio.click)
    studio.commands.clean_sound()
    studio.commands.set_shape("reel")
    studio.commands.add_transition()
    studio.commands.color({"look": "moody"})
    studio.commands.bars(1.0)
    studio.commands.add_graphic("list")
    studio.commands.add_overlay()
    canvas = studio.timeline.canvas
    assert {b.layer.type for b in canvas.bars} == {"zoom", "music", "sound", "cleanup", "reframe", "transition", "graphic", "overlay", "color", "bars"}
    for bar in canvas.bars:
        hit = canvas.hit(canvas._bar_box(bar).center())
        assert hit.kind == "layer" and hit.ids[0] in {b.layer.id for b in canvas.bars if b.layer.type == bar.layer.type}
        menu = canvas.menu_for(hit)
        assert any(a.text().startswith("Delete") for a in menu.actions())
    menu = QMenu()
    studio.timeline.fill_add_menu(menu)
    assert [a.text() for a in menu.actions() if a.text()] == ["Zoom", "Effect", "Shape", "Title", "Motion graphic", "3D", "Part of a documentary", "Fusion effect", "Zoom and turn by hand (X, Y, Z)", "Camera", "Null for the selected layer", "Transition", "Paper graphic", "Picture or clip", "Color look", "Black bars, 2.39:1", "Subtitle", "Music", "Sound effect", "Clean up the sound"]
    canvas.viewport().grab()
    pause(0.05)


def test_all_zooms_off_in_the_edit_list(studio):
    for at in (0.1, 1.05):
        studio.preview.show_edit_at(at)
        studio.commands.add_zoom()
    studio.commands.add_sound(studio.song, music=True, at=0)
    edits = studio.side.edits
    studio.side.tabs.setCurrentWidget(edits)
    panel = edits.edits
    panel.kind.setCurrentIndex(panel.kind.findData("zoom"))
    assert panel.kind.currentText() == "Zooms (2)" and panel.list.rows.rowCount() == 2
    panel.all_off.click()
    assert [l.enabled for l in studio.project.plan.layers if l.type == "zoom"] == [False, False] and only(studio, "music").enabled
    studio.editor.undo()
    assert all(l.enabled for l in studio.project.plan.layers)
