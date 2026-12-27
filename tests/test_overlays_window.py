"""Pictures and clips over the video in the real window: by hand, dropped, dragged, replaced, and made by Auto Edit."""

import pytest
from PySide6.QtCore import QMimeData, QPoint, QPointF, Qt, QUrl
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QFileDialog, QMenu

from forgecut.graphics.overlays import corners, ratio_of
from forgecut.plan.effects import overlay_at
from forgecut.plan.schema import GenreUse, MadeBy, Track
from forgecut.plan.timing import Arrangement, span
from forgecut.project.editor import TOGETHER
from forgecut.ui.genres import chosen_of
from forgecut.ui.timeline import fill_overlays
from forgecut.ui.widgets import MEDIA_TYPE

from .test_analysis import fake  # noqa: F401
from .test_auto_window import ready  # noqa: F401
from .test_editor_window import press_row
from .test_genres_window import auto_now, dialog  # noqa: F401
from .test_overlays import pictures  # noqa: F401
from .test_timeline import drop, edit  # noqa: F401
from .test_window import add, pause, wait, window  # noqa: F401

LEFT = Qt.MouseButton.LeftButton


def overs(window):  # noqa: F811
    return [l for l in window.project.plan.layers if l.type == "overlay"]


def place_of(window, layer):  # noqa: F811
    return span(layer, Arrangement(window.project.plan))


def named(window, start):  # noqa: F811
    return next(m for m in window.project.media if m.path.name.startswith(start))


@pytest.fixture
def shop(edit, pictures):  # noqa: F811
    """The timeline, and three pictures in the library."""
    add(edit, pictures / "Coffee_cup (2).jpg", pictures / "beach.png", pictures / "car.png")
    edit.preview.show_mode(True)
    edit.preview.show_edit_at(0.2)
    return edit


def asks_for(monkeypatch, path):
    """The file dialog of Windows, which can't be used in a test."""
    asked = []
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *a, **k: asked.append(a) or (str(path) if path else "", ""))
    return asked


def test_a_picture_in_the_library(shop, clips):  # noqa: F811
    photo = named(shop, "Coffee")
    library = shop.library
    library.select(photo.id)
    assert photo.kind == "image" and shop.side.inspector.currentIndex() == shop.side.inspector.FACTS and not shop.preview.shows_edit
    shop.preview.grab()
    library.over_clicked.emit(photo)
    made = overs(shop)[0]
    assert made.settings.media_id == photo.id and made.settings.shows == "Coffee" and made.locked and made.made_by == MadeBy.MANUAL
    assert shop.preview.editing and shop.editor.selected == {made.id} and "overlays" in shop.timeline.canvas.rows
    shop.open_auto_edit()
    assert photo.id not in shop.auto._target.media  # a picture alone is nothing to edit


def test_a_stand_in_and_every_field_of_it(shop):
    shop.commands.add_overlay()
    layer, page = overs(shop)[0], shop.side.inspector.over
    assert shop.side.inspector.currentIndex() == shop.side.inspector.OVERLAY and layer.settings.stand_in and "stand-in" in page.file.toolTip().lower() + page.file.text().lower()
    assert page.replace.isVisibleTo(page) and not page.back.isVisibleTo(page) and not page.label.isVisibleTo(page) and not page.fields["source_start"].isVisibleTo(page)
    page.word.setFocus()
    page.word.selectAll()
    QTest.keyClicks(page.word, "my red car")
    QTest.keyClick(page.word, Qt.Key.Key_Return)
    now = overs(shop)[0].settings
    assert now.shows == "my red car" and now.icon and shop.editor.undo_label == "word of the overlay"
    for look in ("card", "paper", "full", "sticker"):
        page.look.setCurrentIndex(page.look.findData(look))
        page.look.activated.emit(0)
        assert overs(shop)[0].settings.look == look and page.fields["size"].isVisibleTo(page) == (look != "full")
    page.enter.setCurrentIndex(page.enter.findData("fade"))
    page.enter.activated.emit(0)
    page.color.picked.emit("#FF8800")
    page.fields["x"].box.setValue(30)
    page.fields["size"].box.setValue(60)
    page.fields["turn"].box.setValue(-12)
    now = overs(shop)[0].settings
    assert (now.enter, now.color, now.x, now.size, now.turn) == ("fade", "#FF8800", 0.3, 0.6, -12)
    page.start.setValue(0.4)
    page.end.setValue(1.1)
    assert place_of(shop, overs(shop)[0]) == (pytest.approx(0.4, abs=0.02), pytest.approx(1.1, abs=0.02))
    shop.preview.show_edit_at(1.2)
    shop.commands.add_overlay()
    assert page.same.isVisibleTo(page)
    shop.editor.select([overs(shop)[0].id])
    page.same.click()
    assert {(l.settings.enter, l.settings.size, l.settings.color) for l in overs(shop)} == {("fade", 0.6, "#FF8800")}


def test_the_green_screen_of_a_picture(shop):
    page, photo = shop.side.inspector.over, named(shop, "beach")
    shop.commands.add_overlay()
    page.replace.isVisibleTo(page) and shop.commands.replace_overlays([overs(shop)[0].id], photo)
    assert page.ground.isVisibleTo(page) and not page.key_color.isVisibleTo(page)
    page.key.click()
    now = overs(shop)[0].settings
    assert now.key and page.key_color.isVisibleTo(page) and page.fields["key_amount"].isVisibleTo(page) and shop.editor.undo_label == "take out the background"
    page.key_color.picked.emit("#112233")
    page.fields["key_amount"].changed.emit(0.8)
    assert (overs(shop)[0].settings.key_color, overs(shop)[0].settings.key_amount) == ("#112233", 0.8)
    page.key.click()
    assert not overs(shop)[0].settings.key
    shop.commands.stand_in([overs(shop)[0].id])
    assert not page.ground.isVisibleTo(page)


def test_choose_a_file_for_a_stand_in(shop, pictures, monkeypatch):  # noqa: F811
    """The same thing is said twice: one file is enough for both."""
    plan = shop.project.plan
    for at, shows in ((0.1, "Pizza"), (0.6, "Beach"), (1.0, "pizza")):
        plan, _ = overlay_at(plan, at, 0.3, {"shows": shows}, made_by=MadeBy.AUTO, locked=False)
    shop.editor.apply(plan, "test")
    first, beach, second = overs(shop)
    shop.editor.select([first.id])
    asked = asks_for(monkeypatch, None)
    page = shop.side.inspector.over
    page.replace.click()
    assert len(asked) == 1 and "*.png" in asked[0][3] and "*.mp4" in asked[0][3] and overs(shop) == [first, beach, second]  # nothing was chosen
    asks_for(monkeypatch, pictures / "pizza.png.jpg")
    page.replace.click()
    wait(lambda: not overs(shop)[0].settings.stand_in)
    pizza, now = named(shop, "pizza"), {l.id: l for l in overs(shop)}
    assert now[first.id].settings.media_id == now[second.id].settings.media_id == pizza.id and now[beach.id] == beach
    assert now[first.id].locked and (now[first.id].start, now[first.id].settings.x) == (first.start, first.settings.x) and shop.editor.undo_label == "replace overlay"
    assert page.back.isVisibleTo(page) and page.file.toolTip() == "pizza.png.jpg"
    assert page.label.isVisibleTo(page) and not page.label.isChecked()  # a stand-in always has its word below it
    page.label.click()
    assert {l.id: l for l in overs(shop)}[first.id].settings.label
    page.back.click()
    assert {l.id: l for l in overs(shop)}[first.id].settings.stand_in
    for _ in range(3):
        shop.editor.undo()
    assert overs(shop) == [first, beach, second]  # both of them in one step
    asks_for(monkeypatch, pictures / "church.jpg")  # a broken file
    page.replace.click()
    wait(lambda: not shop._over_wanted)
    assert overs(shop) == [first, beach, second]


def test_a_song_is_no_picture(shop, clips, monkeypatch):  # noqa: F811
    add(shop, clips / "song.mp3")
    shop.commands.add_overlay()
    before = overs(shop)
    assert not shop.commands.replace_overlays([before[0].id], named(shop, "song")) and overs(shop) == before
    assert not shop.commands.add_overlay(named(shop, "song"))


def test_a_locked_track_stays_as_it_is(shop):
    shop.commands.add_overlay()
    made = overs(shop)[0]
    plan = shop.project.plan
    shop.editor.apply(plan.changed(tracks=plan.tracks.model_copy(update={"overlays": Track(locked=True)})), "lock")
    assert not shop.commands.add_overlay() and not shop.commands.replace_overlays([made.id], named(shop, "beach")) and overs(shop) == [made]
    assert shop.handles.target() is None


def test_the_menu(shop, monkeypatch):
    menu = QMenu()
    fill_overlays(menu, shop.commands)
    texts = [a.text() for a in menu.actions() if a.text()]
    newest = [i.path.name for i in reversed(shop.project.media) if i.kind == "image"]  # the files are read at the same time, so in any order
    assert len(newest) == 3 and texts[:3] == newest and texts[3:] == ["Choose a file…", "Stand-in for what is said here"]
    asked = asks_for(monkeypatch, None)
    by_name = {a.text(): a for a in menu.actions()}
    by_name["beach.png"].trigger()
    assert overs(shop)[0].settings.media_id == named(shop, "beach").id
    by_name["Choose a file…"].trigger()
    assert len(asked) == 1 and len(overs(shop)) == 1
    by_name["Stand-in for what is said here"].trigger()
    assert len(overs(shop)) == 2 and overs(shop)[1].settings.stand_in


# Dropped


def from_library(*items):
    data = QMimeData()
    data.setData(MEDIA_TYPE, " ".join(i.id for i in items).encode())
    return data


def test_drop_a_picture_on_the_timeline(shop):
    canvas = shop.timeline.canvas
    beach, coffee, clip = named(shop, "beach"), named(shop, "Coffee"), named(shop, "normal")
    drop(canvas.viewport(), QPoint(round(canvas._x(0.7)), round(canvas.rows["video"].center().y())), from_library(beach))
    assert len(overs(shop)) == 1 and place_of(shop, overs(shop)[0])[0] == pytest.approx(0.7, abs=0.03) and len(Arrangement(shop.project.plan).clips) == 3
    made = overs(shop)[0]
    middle = canvas._bar_box(canvas._bar(made.id)).center().toPoint()
    drop(canvas.viewport(), middle, from_library(coffee))  # on the first one
    assert [l.settings.media_id for l in overs(shop)] == [coffee.id] and overs(shop)[0].id == made.id
    drop(canvas.viewport(), QPoint(round(canvas._x(0.1)), middle.y()), from_library(clip))  # beside it, so this clip goes over the video
    assert len(overs(shop)) == 2 and len(Arrangement(shop.project.plan).clips) == 3
    drop(canvas.viewport(), QPoint(round(canvas._x(0.1)), round(canvas.rows["video"].center().y())), from_library(clip))
    assert len(overs(shop)) == 2 and len(Arrangement(shop.project.plan).clips) == 4  # here it is a part of the video


def test_drop_a_picture_on_the_preview(shop, pictures):  # noqa: F811
    screen = shop.preview.screen_view
    wait(lambda: not screen.video_rect().isNull())
    box = screen.video_rect()
    spot = QPoint(round(box.left() + box.width() * 0.3), round(box.top() + box.height() * 0.6))
    drop(screen, spot, from_library(named(shop, "beach")))
    made = overs(shop)[0]
    assert (made.settings.x, made.settings.y) == (pytest.approx(0.3, abs=0.01), pytest.approx(0.6, abs=0.01))
    drop(screen, spot, from_library(named(shop, "car")))
    assert [l.settings.media_id for l in overs(shop)] == [named(shop, "car").id]
    files = QMimeData()
    files.setUrls([QUrl.fromLocalFile(str(pictures / "pizza.png.jpg"))])  # from a folder of Windows, and not yet in the project
    drop(shop, screen.mapTo(shop, spot), files)
    wait(lambda: overs(shop)[0].settings.media_id == getattr(next((m for m in shop.project.media if m.path.name == "pizza.png.jpg"), None), "id", None))
    assert len(overs(shop)) == 1 and overs(shop)[0].id == made.id


# On the preview


@pytest.fixture
def held(shop):
    """An overlay in the middle that is selected and can be dragged."""
    shop.commands.add_overlay(named(shop, "beach"))
    made = overs(shop)[0]
    shop.commands.set_layers([made.id], {"x": 0.5, "y": 0.5, "size": 0.4, "turn": 0}, "test")
    wait(lambda: not shop.preview.screen_view.video_rect().isNull())
    shop.handles.refresh()
    assert shop.handles.isVisible()
    return shop


def on_picture(window, x, y):  # noqa: F811
    box = window.preview.screen_view.video_rect()
    return QPoint(round(box.left() + x * box.width()), round(box.top() + y * box.height()))


def drag(window, a, b, steps=(0.5, 1)):  # noqa: F811
    QTest.mousePress(window.handles, LEFT, pos=a)
    for part in steps:
        QTest.mouseMove(window.handles, a + (b - a) * part)
    QTest.mouseRelease(window.handles, LEFT, pos=b)


def test_move_it_with_the_mouse(held):
    held.handles.grab()
    drag(held, on_picture(held, 0.5, 0.5), on_picture(held, 0.3, 0.4))
    s = overs(held)[0].settings
    assert (s.x, s.y, s.size) == (pytest.approx(0.3, abs=0.02), pytest.approx(0.4, abs=0.02), 0.4)
    pause(TOGETHER + 0.1)
    drag(held, on_picture(held, 0.3, 0.4), on_picture(held, 0.493, 0.4))
    assert overs(held)[0].settings.x == 0.5  # it snaps to the middle
    held.editor.undo()
    assert overs(held)[0].settings == s
    held.editor.undo()
    assert (overs(held)[0].settings.x, overs(held)[0].settings.y) == (0.5, 0.5)  # every drag is one step


def test_make_it_larger_with_a_corner(held):
    s = overs(held)[0].settings
    x, y = corners(s, ratio_of(s, named(held, "beach")), held.commands.shape)[2]
    drag(held, on_picture(held, x, y), on_picture(held, 0.5 + (x - 0.5) * 1.5, 0.5 + (y - 0.5) * 1.5))
    now = overs(held)[0].settings
    assert now.size == pytest.approx(0.6, abs=0.03) and (now.x, now.y) == (0.5, 0.5)


def test_double_click_to_replace_it(held, monkeypatch, pictures):  # noqa: F811
    asked = asks_for(monkeypatch, pictures / "car.png")
    QTest.mouseDClick(held.handles, LEFT, pos=on_picture(held, 0.5, 0.5))
    assert len(asked) == 1 and overs(held)[0].settings.media_id == named(held, "car").id
    QTest.mouseRelease(held.handles, LEFT, pos=on_picture(held, 0.5, 0.5))
    before = overs(held)[0].settings
    QTest.mouseMove(held.handles, on_picture(held, 0.2, 0.2))
    assert overs(held)[0].settings == before  # nothing sticks to the mouse


def test_click_on_one_to_select_it(held):
    held.editor.select([])
    screen = held.preview.screen_view
    assert not held.handles.isVisible()
    QTest.mouseClick(screen, LEFT, pos=on_picture(held, 0.5, 0.5))
    assert held.editor.selected == {overs(held)[0].id}
    QTest.mouseClick(held.handles, LEFT, pos=on_picture(held, 0.02, 0.02))  # beside it
    assert not held.editor.selected


def test_a_stand_in_on_the_timeline(shop, monkeypatch, pictures):  # noqa: F811
    shop.commands.add_overlay()
    canvas, made = shop.timeline.canvas, overs(shop)[0]
    asked = asks_for(monkeypatch, pictures / "beach.png")
    middle = canvas._bar_box(canvas._bar(made.id)).center().toPoint()
    assert "Double-click" in canvas._tip(canvas.hit(QPointF(middle)))
    QTest.mouseDClick(canvas.viewport(), LEFT, pos=middle)
    assert len(asked) == 1 and overs(shop)[0].settings.media_id == named(shop, "beach").id
    menu = canvas.menu_for(canvas.hit(QPointF(middle)))
    assert any("file" in a.text().lower() or "picture" in a.text().lower() for a in menu.actions())
    canvas.viewport().grab()


# Checking and exporting


def test_stand_ins_in_the_problems(shop, monkeypatch, pictures):  # noqa: F811
    plan = shop.project.plan
    for at in (0.1, 1.0):
        plan, _ = overlay_at(plan, at, 0.3, {"shows": "Pizza"})
    shop.editor.apply(plan, "test")
    shop.check_edit()
    panel, counts = shop.side.edits.problems, []
    panel.count_changed.connect(counts.append)
    wait(lambda: any(p.kind == "stand_in" for p in panel.problems))
    one = panel.problems[-1]
    assert one.kind == "stand_in" and one.ids == tuple(l.id for l in overs(shop)) and one not in panel.mistakes and counts[-1] == len(panel.problems) - 1
    assert "2 overlays are still a drawing" in shop.exports._found_text.text()
    press_row(panel.list, len(panel.problems) - 1)
    assert shop.editor.selected == set(one.ids) and panel.fix.text() == one.fix and panel.fix_all.isHidden()
    asks_for(monkeypatch, pictures / "pizza.png.jpg")
    panel.fix.click()
    wait(lambda: not any(l.settings.stand_in for l in overs(shop)))
    wait(lambda: not any(p.kind == "stand_in" for p in panel.problems))
    assert "drawing" not in shop.exports._found_text.text()


# Auto Edit


def vlog(dialog):  # noqa: F811
    dialog.set_genre(chosen_of(GenreUse(id="vlog", name="Vlog")))
    dialog.cut.setChecked(False)


def test_auto_edit_makes_stand_ins_and_then_uses_your_folder(ready, dialog, fake, pictures, monkeypatch):  # noqa: F811
    fake.mode = "things"
    dialog.set_genre(chosen_of(GenreUse(id="horror", name="Horror")))
    assert not dialog.overlays.isEnabled() and not dialog.pictures.isEnabled() and "Horror has none" in dialog.overlays.toolTip()
    vlog(dialog)
    assert dialog.overlays.isEnabled() and dialog.overlays.isChecked() and dialog.pictures.isEnabled() and dialog.pictures.count() == 2
    auto_now(ready)
    made = overs(ready)
    assert made and all(l.settings.stand_in and l.settings.shows == "Coffee" for l in made) and "overlay" in dialog._details.text()
    assert dialog._stand_ins.isVisibleTo(dialog) and "Double-click" in dialog._stand_ins.text()
    monkeypatch.setattr(QFileDialog, "getExistingDirectory", lambda *a, **k: str(pictures))
    dialog.try_again_clicked.emit()
    vlog(dialog)
    dialog.pictures.setCurrentIndex(dialog.pictures.findData("choose"))
    dialog.pictures.activated.emit(0)
    assert dialog.pictures.currentData() == "folder" and pictures.name in dialog.pictures.currentText() and dialog.pictures_folder == pictures
    auto_now(ready)
    made, photo = overs(ready), named(ready, "Coffee")
    assert made and {l.settings.media_id for l in made} == {photo.id} and not dialog._stand_ins.isVisibleTo(dialog)
    assert [m.path.name for m in ready.project.media] == ["normal's [1].mp4", "Coffee_cup (2).jpg"]  # only what is used
    assert ready.settings.get("auto_edit")["pictures"] and ready.settings.get("pictures_folder") == str(pictures)


def test_without_overlays(ready, dialog, fake):  # noqa: F811
    fake.mode = "things"
    vlog(dialog)
    dialog.overlays.click()
    assert not dialog.pictures.isEnabled()
    auto_now(ready)
    assert not overs(ready) and not dialog._stand_ins.isVisibleTo(dialog) and not ready.settings.get("auto_edit")["overlays"]


def test_a_picture_of_the_project_is_used(ready, dialog, fake, pictures):  # noqa: F811
    fake.mode = "things"
    add(ready, pictures / "Coffee_cup (2).jpg")
    ready.open_auto_edit()
    vlog(dialog)
    auto_now(ready)
    assert overs(ready) and {l.settings.media_id for l in overs(ready)} == {named(ready, "Coffee").id}
