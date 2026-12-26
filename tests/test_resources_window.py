"""The resource panel in the real window: folders, kept pieces, notes, and what is there in every project."""

import shutil

import pytest
from PySide6.QtCore import QMimeData, QPoint, QRect, Qt, QUrl
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog, QLineEdit

from forgecut.fx import defaults
from forgecut.plan.timing import Arrangement, span
from forgecut.project.model import Project
from forgecut.project.resources import KEY, Tag, load_own, shelf_of
from forgecut.project.store import open_project, save_project
from forgecut.ui.library import Head, Library, dragged_data, star_box

from . import fake_models
from .test_analysis import fake  # noqa: F401
from .test_auto_window import auto, ready  # noqa: F401
from .test_overlays import pictures  # noqa: F401
from .test_timeline import drop, edit, order, spot  # noqa: F401
from .test_window import add, pause, wait, window  # noqa: F401

LEFT = Qt.MouseButton.LeftButton


def seen(window) -> list[str]:  # noqa: F811
    """The lines, with folders in brackets."""
    return [f"[{line.name}]" if isinstance(line, Head) else line.name for line in window.library.lines.lines]


def line(window, name):  # noqa: F811
    return next(l for l in window.library.lines.lines if l.name == name)


def item(window, start):  # noqa: F811
    return next(m for m in window.project.media if m.path.name.startswith(start))


def actions(menu) -> dict:
    found = {}
    for action in menu.actions():
        found |= actions(action.menu()) if action.menu() else {action.text().split("\t")[0]: action}
    return found


def click(window, name, double=False):  # noqa: F811
    library = window.library
    at = library.view.visualRect(library.lines.place(line(window, name))).center()
    QTest.mouseClick(library.view.viewport(), LEFT, pos=at)
    if double:
        QTest.mouseDClick(library.view.viewport(), LEFT, pos=at)
        QTest.mouseRelease(library.view.viewport(), LEFT, pos=at)


@pytest.fixture
def shelf(edit, clips):  # noqa: F811
    """The timeline with three clips, and two more files."""
    add(edit, clips / "song.mp3", clips / "silent.mp4")
    edit.library.rebuild()
    pause(0.05)
    return edit


def test_folders(shelf, tmp_path):
    library, normal = shelf.library, item(shelf, "normal")
    assert seen(shelf) == ["normal's [1].mp4", "song.mp3", "silent.mp4"] and library._count.text() == "3"
    shelf.project.dirty = False
    folder = library.new_folder([normal.id], "Beach day")
    assert seen(shelf) == ["[Beach day]", "normal's [1].mp4", "song.mp3", "silent.mp4"] and shelf.project.dirty and line(shelf, "Beach day").count == 1
    box = library.view.indexWidget(library.lines.index(0))  # its name can be typed at once
    assert isinstance(box, QLineEdit) and box.text() == "Beach day"
    box.setText("  Sea   side ")
    library.model.dataChanged.emit(library.model.index(0), library.model.index(0))  # a picture of a file comes while the user types
    QTest.keyClick(box, Qt.Key.Key_Return)
    wait(lambda: seen(shelf)[0] == "[Sea side]")
    click(shelf, "Sea side")
    assert seen(shelf) == ["[Sea side]", "song.mp3", "silent.mp4"] and library.lines.lines[0].count == 1
    library.view.into_folder.emit([item(shelf, "song").id], folder.id)  # it opens when something comes into it
    assert seen(shelf) == ["[Sea side]", "normal's [1].mp4", "song.mp3", "silent.mp4"]
    view = library.view
    inside, loose = (view.visualRect(library.lines.place(line(shelf, n))).center() for n in ("song.mp3", "silent.mp4"))
    assert view.folder_at(inside) == view.folder_at(view.visualRect(library.lines.index(0)).center()) == folder.id and view.folder_at(loose) == view.folder_at(QPoint(5, 5000)) == ""
    save_project(shelf.project, tmp_path / "a.forgecut")
    shelf.open_path(tmp_path / "a.forgecut")
    assert seen(shelf) == ["[Sea side]", "normal's [1].mp4", "song.mp3", "silent.mp4"] and shelf_of(open_project(tmp_path / "a.forgecut").extra[KEY]).folders[0].name == "Sea side"
    library.view.setCurrentIndex(library.lines.index(0))
    library.remove_current()
    assert seen(shelf) == ["normal's [1].mp4", "song.mp3", "silent.mp4"] and len(shelf.project.media) == 3


def test_a_folder_of_windows_becomes_a_folder(window, clips, tmp_path):  # noqa: F811
    trip = tmp_path / "Trip to the sea"
    trip.mkdir()
    for name in ("song.mp3", "silent.mp4"):
        shutil.copy(clips / name, trip / name)
    add(window, trip)
    wait(lambda: len(seen(window)) == 3)
    assert seen(window) == ["[Trip to the sea]", "silent.mp4", "song.mp3"]
    folder = window.library.shelf.folders[0].id
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(str(clips / "normal's [1].mp4"))])
    view = window.library.view.viewport()
    drop(window, view.mapTo(window, window.library.view.visualRect(window.library.lines.index(1)).center()), data)
    wait(lambda: len(window.project.media) == 3 and window.library.shelf.tag(item(window, "normal").id).folder == folder)
    window.import_media([clips / "silent.mp4"], folder)
    add(window, clips / "phone.mp4")
    assert seen(window)[-1] == "phone.mp4" and len(window.library.shelf.folders) == 1
    window.import_media([clips / "phone.mp4"], folder)  # it is here already, so it only moves
    assert window.library.shelf.tag(item(window, "phone").id).folder == folder


def test_labels_stars_search_and_order(shelf):
    library, song, silent = shelf.library, item(shelf, "song"), item(shelf, "silent")
    row = library.model.find(song.id)
    box = star_box(library.view.visualRect(library.lines.place(row))).center().toPoint()
    now = library.current()
    QTest.mouseClick(library.view.viewport(), LEFT, pos=box)
    assert library.shelf.tag(song.id).star and library.current() is now
    actions(library.menu_for(library.model.find(silent.id)))["Blue"].trigger()
    assert library.shelf.tag(silent.id) == Tag(color="blue")
    library._fill_filters()
    wanted = actions(library.filters)
    for name, there in (("Only with a star", ["song.mp3"]), ("Show everything", ["normal's [1].mp4", "song.mp3", "silent.mp4"]), ("Blue", ["silent.mp4"]), ("Blue", []), ("Sounds", ["song.mp3"])):
        if name == "Blue" and not there:
            library._narrow(color="", kind="")
            continue
        library._fill_filters()
        actions(library.filters)[name].trigger()
        assert seen(shelf) == there, name
        if name == "Only with a star":
            library._narrow(starred=False)
    assert set(wanted) >= {"Videos", "Pictures", "3D models", "Kept pieces", "Notes", "By name", "Longest first"}
    library._narrow(kind="")
    actions_now = lambda: (library._fill_filters(), actions(library.filters))[1]  # noqa: E731
    actions_now()["By name"].trigger()
    assert seen(shelf) == ["normal's [1].mp4", "silent.mp4", "song.mp3"] and shelf.settings.get("resources_sort") == "name"
    library.search.setText("SON")
    assert seen(shelf) == ["song.mp3"]
    library.search.clear()
    library.large_button.click()
    pause(0.05)
    first, second = (library.view.visualRect(library.lines.index(n)) for n in (0, 1))
    assert first.top() == second.top() and first.right() < second.left() + 2 and shelf.settings.get("resources_view") == "large"
    library.grab()


def test_what_is_selected_stays_selected(shelf):
    library, song = shelf.library, item(shelf, "song")
    library.select(song.id)
    shown = []
    library.selected.connect(shown.append)
    library.new_folder([], "A")
    library.select(song.id)
    shown.clear()
    library._give([song.id], folder=library.shelf.folders[0].id)
    library._give([song.id], color="red")
    assert library.current().item == song and not shown and shelf.preview.item == song
    library.search.setText("silent")  # it is hidden, but the preview goes on
    assert not shown and shelf.preview.item == song
    library.search.clear()
    library.select(item(shelf, "silent").id)
    shelf.remove_media(item(shelf, "silent"))
    assert shown[-1] is not None and library.current().item == shown[-1]  # the one beside it


def test_keep_a_title_and_use_it_again(shelf):
    library = shelf.library
    shelf.preview.show_mode(True)
    shelf.commands.add_effect("title_pop", {"text": "Hello\nsea"}, at=0.2)
    shelf.project.dirty = False
    shelf.commands.keep_wanted.emit()
    thing = library.shelf.things[0]
    assert thing.name == "Hello" and thing.picture and library.current().thing is thing and "Bouncing letters" in library.current().details() and shelf.project.dirty
    shelf.preview.show_edit_at(0.8)
    count = len(shelf.project.plan.layers)
    click(shelf, "Hello", double=True)
    made = [l for l in shelf.project.plan.layers if l.type == "effect"]
    assert len(shelf.project.plan.layers) == count + 1 and made[1].settings == made[0].settings and span(made[1], Arrangement(shelf.project.plan))[0] == pytest.approx(0.8, abs=0.04)
    assert shelf.editor.selected == {made[1].id}
    shelf.editor.undo()
    assert len(shelf.project.plan.layers) == count
    canvas = shelf.timeline.canvas
    drop(canvas.viewport(), spot(shelf, 1.2), dragged_data([library.current()]))
    assert span(shelf.project.plan.layers[-1], Arrangement(shelf.project.plan))[0] == pytest.approx(1.2, abs=0.04)
    library.lines.setData(library.view.currentIndex(), "My title")
    wait(lambda: "My title" in seen(shelf))
    assert library.shelf.things[0].name == "My title"


def test_keep_a_part_of_a_clip(shelf):
    library = shelf.library
    shelf.editor.select(["a", "b"])
    shelf._keep()
    thing = library.shelf.things[0]
    assert len(thing.piece.clips) == 2 and thing.name.endswith("and 1 more") and library._row_of_thing(thing).details().startswith("2 clips")
    before = order(shelf)
    drop(shelf.timeline.canvas.viewport(), spot(shelf, 0.52), dragged_data([library._row_of_thing(thing)]))
    now = order(shelf)
    assert len(now) == len(before) + 2 and now[0] == "a" and now[3:] == ["b", "c"]
    said = []
    shelf.commands.said.connect(said.append)
    shelf.editor.select([])
    shelf._keep()
    assert len(library.shelf.things) == 1 and "Select a clip" in said[0]
    shelf.remove_media(item(shelf, "normal"))
    assert "used in" in shelf.told[-1][0]


def test_notes(shelf):
    library = shelf.library
    library.new_note()
    assert library.note_box.isVisibleTo(library) and library.current().kind == "note"
    library.note_box.setPlainText("\nIdeas\nStart with the waves")
    assert seen(shelf)[-1] == "Ideas" and shelf_of(shelf.project.extra[KEY]).things[0].text.endswith("waves")
    shown = []
    library.selected.connect(shown.append)
    library.select(item(shelf, "song").id)
    assert not library.note_box.isVisibleTo(library) and shown == [item(shelf, "song")]
    library.search.setText("waves")
    assert seen(shelf) == ["Ideas"]
    asked = []
    library.sure = lambda question: asked.append(question) or len(asked) > 1
    library.view.setCurrentIndex(library.lines.index(0))
    library.remove_current()
    assert len(library.shelf.things) == 1 and "Ideas" in asked[0]
    library.remove_current()
    assert not library.shelf.things and len(shelf.project.media) == 3


def test_always_here(shelf, clips, pictures, tmp_path, monkeypatch):  # noqa: F811
    library = shelf.library
    logo = tmp_path / "logo.png"
    shutil.copy(pictures / "beach.png", logo)
    add(shelf, logo)
    shelf.preview.show_mode(True)
    shelf.commands.add_overlay(item(shelf, "logo"), at=0.1)
    shelf._keep()
    kept = library.current()
    library.keep_always([library.model.find(item(shelf, "logo").id), kept])
    library.keep_always([library.model.find(item(shelf, "logo").id)])
    library.finish()
    assert [f.path.name for f in load_own().files] == ["logo.png"] and [f.path.name for f in load_own().things[0].files] == ["logo.png"]

    shelf._use(Project())
    add(shelf, clips / "normal's [1].mp4")
    video = shelf.project.media[0]
    shelf._add_to_timeline(video)
    library.show_place(Library.OWN)
    assert seen(shelf) == ["logo.png", kept.name] and shelf.preview.shows_edit
    wait(lambda: library.rows()[0].thumb)
    drop(shelf.timeline.canvas.viewport(), spot(shelf, 0.6), dragged_data([library.rows()[0]]))
    layer = shelf.project.plan.layers[-1]
    assert layer.type == "overlay" and item(shelf, "logo").id == layer.settings.media_id != load_own().files[0].id and len(shelf.project.media) == 2
    shelf._put(library.own.things[0], 1.2)
    assert len(shelf.project.media) == 2 and {l.settings.media_id for l in shelf.project.plan.layers} == {layer.settings.media_id}
    shelf._to_project(library.own.things[0])
    assert library.shelf.things[0].piece.media_ids == {layer.settings.media_id} and not library.shelf.things[0].files

    shelf._use(Project())
    logo.rename(tmp_path / "other name.png")
    library.show_place(Library.OWN)
    assert library.rows()[0].missing and shelf._things([library.rows()[0].id]) == [] and "not found" in library.notice.text()
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(tmp_path / "other name.png"), ""))
    shelf.locate_media(library.rows()[0].item)
    wait(lambda: not library.rows()[0].missing)
    assert not shelf.project.media and library.own.files[0].path.name == "other name.png"
    monkeypatch.setattr(QFileDialog, "getOpenFileNames", lambda *a, **k: ([str(clips / "song.mp3")], ""))
    library.import_clicked.emit()
    wait(lambda: len(library.own.files) == 2)
    assert not shelf.project.media and seen(shelf)[:2] == ["other name.png", "song.mp3"]
    library.view.setCurrentIndex(library.lines.index(1))
    library.remove_current()
    assert len(library.own.files) == 1 and (clips / "song.mp3").is_file()


def test_a_click_on_what_is_always_here(shelf, pictures):  # noqa: F811
    library = shelf.library
    library.add_own(item(shelf, "song"), folder="")
    library.show_place(Library.OWN)
    library.view.setCurrentIndex(library.lines.index(0))
    assert shelf.preview.item.path.name == "song.mp3" and len(shelf.project.media) == 3 and not shelf.analyzer.work(shelf.preview.item.id)
    menu = actions(library.menu_for(library.lines.lines[0]))
    assert {"Add to the timeline", "Analyze", "Add to this project", "Take away from here"} <= set(menu)
    menu["Add to the timeline"].trigger()
    assert [l.type for l in shelf.project.plan.layers if l.type in ("sound", "music")] and len(shelf.project.media) == 3  # the same file is here already


def test_the_menus(shelf):
    library = shelf.library
    asked = []
    library.keep_clicked.disconnect()
    library.keep_clicked.connect(lambda: asked.append("keep"))
    library._fill_more()
    assert list(actions(library.more)) == ["Import files…", "New folder", "New note", "Keep what is selected on the timeline"]
    actions(library.more)["Keep what is selected on the timeline"].trigger()
    assert asked == ["keep"] and set(actions(library.menu_for(None))) == set(actions(library.more))
    folder = library.new_folder([], "One")
    menu = actions(library.menu_for(library.lines.lines[0]))
    menu["Red"].trigger()
    assert library.shelf.folder(folder.id).color == "red"
    library.view.selectAll()
    both = actions(library.menu_for(line(shelf, "song.mp3")))
    assert "Add them to the timeline" in both and "Analyze" not in both
    both["One"].trigger()
    assert library.lines.lines[0].count == 3
    library.view.selectAll()
    actions(library.menu_for(line(shelf, "song.mp3")))["Out of their folders"].trigger()
    assert library.lines.lines[0].count == 0
    clip = shelf.timeline.canvas.menu_for(shelf.timeline.canvas.hit(spot(shelf, 0.2).toPointF()))
    assert "Keep in the resources" in actions(clip)


# 3D models


def test_a_3d_model_in_the_window(shelf, tmp_path, monkeypatch):
    fake_models.gltf(tmp_path / "ship.glb")
    fake_models.obj(tmp_path / "box.obj")
    add(shelf, tmp_path / "ship.glb")
    ship, library = item(shelf, "ship"), shelf.library
    wait(lambda: library.model.find(ship.id).thumb)
    assert ship.kind == "model" and library.model.find(ship.id).details() == "3D model · GLB" and "Analyze" not in actions(library.menu_for(library.model.find(ship.id)))
    library.select(ship.id)
    assert shelf.preview.screen_view.picture().width() == 1280
    shelf.preview.show_mode(True)
    shelf.preview.show_edit_at(0.3)
    shelf._add_to_timeline(ship)
    made = shelf.project.plan.layers[-1]
    assert (made.settings.kind, made.settings.media_id) == ("model_3d", ship.id) and shelf.project.plan.media_ids() >= {ship.id}
    drop(shelf.timeline.canvas.viewport(), spot(shelf, 1.0), dragged_data([library.model.find(ship.id)]))
    assert len([l for l in shelf.project.plan.layers if l.type == "effect"]) == 2 and len(order(shelf)) == 3
    screen = shelf.preview.screen_view
    wait(lambda: not screen.video_rect().isNull())
    box: QRect = screen.video_rect()
    drop(screen, QPoint(round(box.left() + box.width() * 0.25), round(box.top() + box.height() * 0.75)), dragged_data([library.model.find(ship.id)]))
    made = shelf.project.plan.layers[-1]
    assert (made.settings.x, made.settings.y) == (pytest.approx(0.25, abs=0.01), pytest.approx(0.75, abs=0.01))
    knobs = shelf.side.inspector.effect.knobs
    assert knobs.file.isVisibleTo(knobs) and knobs.file.currentText() == "ship.glb"
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: (str(tmp_path / "box.obj"), ""))
    assert "choose another" in knobs.file.itemText(0).lower()
    knobs.file.setCurrentIndex(0)
    knobs.file.activated.emit(0)
    wait(lambda: any(m.path.name == "box.obj" for m in shelf.project.media))
    assert next(l for l in shelf.project.plan.layers if l.id == made.id).settings.media_id == item(shelf, "box").id
    assert not shelf.commands.set_effect_file(item(shelf, "normal"))  # a video is no 3D model
    shelf.remove_media(ship)
    assert "used in your edit" in shelf.told[-1][0]


def test_a_broken_3d_file(window, tmp_path):  # noqa: F811
    (tmp_path / "bad.glb").write_bytes(b"glTF" + b"\0" * 40)
    window.import_media([tmp_path / "bad.glb"])
    wait(lambda: "bad.glb" in window.library.notice.text())
    assert not window.project.media and not window.library.model.rows


def test_drops_on_the_other_panels(shelf, tmp_path):
    fake_models.gltf(tmp_path / "ship.glb")
    add(shelf, tmp_path / "ship.glb")
    library, layers_of = shelf.library, lambda kind: [l for l in shelf.project.plan.layers if l.type == kind]
    shelf.preview.show_mode(True)
    shelf.commands.add_effect("name_bar", {"text": "Ana"}, at=0.1)
    shelf._keep()
    kept = library.current()
    shelf.commands.delete()
    assert not layers_of("effect")
    shelf.preview.show_edit_at(0.4)
    shelf._dropped_on_layers([kept.id])
    assert [l.settings.text for l in layers_of("effect")] == ["Ana"]
    drop(shelf.preview.screen_view, shelf.preview.screen_view.rect().center(), dragged_data([kept]))
    assert len(layers_of("effect")) == 2
    library.add_own(item(shelf, "ship"))
    shelf.commands.add_fusion()
    comp = shelf.commands.fusion.settings.comp
    canvas = shelf.fusion.canvas
    media = len(shelf.project.media)
    canvas.file_dropped.emit([library.own.files[0].id, kept.id, item(shelf, "silent").id], canvas._place(canvas.rect().center().toPointF()))
    new = [n for n in shelf.commands.fusion.settings.comp.nodes if n.id not in {o.id for o in comp.nodes}]
    assert {n.settings.media_id for n in new} >= {item(shelf, "ship").id, item(shelf, "silent").id} and any(getattr(n.settings, "kind", "") == "model_3d" and n.settings.size == defaults("model_3d")["size"] for n in new)
    assert len(shelf.project.media) == media


def test_a_note_on_the_timeline_does_nothing(shelf):
    shelf.library.new_note()
    before = shelf.project.plan
    shelf._dropped_on_timeline([shelf.library.current().id], 0, 0.5)
    assert shelf.project.plan == before
