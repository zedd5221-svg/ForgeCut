"""The real window, without showing it on screen."""

import shutil
import time

import pytest
import shiboken6
from PySide6.QtCore import QMimeData, QPointF, Qt, QUrl
from PySide6.QtGui import QDropEvent
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from forgecut.core.paths import settings_file
from forgecut.core.settings import Settings
from forgecut.project.store import open_project
from forgecut.ui.main_window import MainWindow
from forgecut.ui.widgets import clock


@pytest.fixture
def window(app):
    settings = Settings(settings_file())
    settings.set("live", False)  # edits are there at once. The live view has its own tests
    window = MainWindow(settings)
    window.told = []
    window._tell = lambda title, text: window.told.append((title, text))  # a real message box waits for a click
    window.show()
    yield window
    QTest.mouseRelease(window, Qt.MouseButton.LeftButton)  # QTest.mouseDClick keeps it down, and then the agents of the next test wait for the user
    window.live.forget()
    window.project.dirty = False
    window.close()
    shiboken6.delete(window)  # its signals keep it alive otherwise, and every window makes the next one slower


def pause(seconds=0.02):
    """Not QTest.qWait: that one keeps Python's background threads from running."""
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        QApplication.processEvents()
        time.sleep(0.005)


def wait(ready, seconds=15):
    end = time.monotonic() + seconds
    while not ready():
        assert time.monotonic() < end, "took too long"
        pause()


def add(window, *files):
    window.import_media(list(files))
    wait(lambda: all(row.item for row in window.library.model.rows))


def moved(old, new):
    try:
        old.rename(new)
        return True
    except PermissionError:
        return False


def names(window):
    return sorted(row.path.name for row in window.library.model.rows)


def test_import_shows_the_file_its_facts_and_its_first_frame(window, clips):
    add(window, clips / "normal's [1].mp4")
    assert window.project.dirty and len(window.project.media) == 1
    assert window.preview.item == window.project.media[0]
    wait(lambda: not window.preview.screen_view.video_rect().isNull())
    assert window.side.inspector.currentIndex() == 1


def test_bad_files_are_reported_and_good_ones_still_added(window, clips):
    window.import_media([clips / "broken.mp4", clips / "notes.txt", clips / "silent.mp4"])
    wait(lambda: len(window._failures) == 2 and window.project.media)
    assert names(window) == ["silent.mp4"]
    assert "broken.mp4" in window.library.notice.text() and "notes.txt" in window.library.notice.text()


def test_the_same_file_is_added_once(window, clips):
    add(window, clips / "silent.mp4")
    window.import_media([clips / "silent.mp4", clips / "SILENT.MP4"])
    assert len(window.library.model.rows) == 1 and "Nothing new" in window.library.notice.text()


def test_drop_on_the_window_imports(window, clips):
    data = QMimeData()
    data.setUrls([QUrl.fromLocalFile(str(clips / "song.mp3")), QUrl.fromLocalFile(str(clips / "phone.mp4"))])
    buttons, keys = Qt.MouseButton.LeftButton, Qt.KeyboardModifier.NoModifier
    window.dropEvent(QDropEvent(QPointF(5, 5), Qt.DropAction.CopyAction, data, buttons, keys))
    wait(lambda: len(window.project.media) == 2)


def test_the_count_and_the_empty_page_follow_the_library(window, clips):
    window.import_media([clips / "song.mp3", clips / "broken.mp4"])
    wait(lambda: window._failures and window.project.media)
    assert window.library._count.text() == "1" and window.library._pages.currentIndex() == 1
    window.remove_media(window.project.media[0])
    assert window.library._count.text() == "" and window.library._pages.currentIndex() == 0


def test_a_sound_file_shows_its_waveform_not_the_last_video(window, clips):
    add(window, clips / "silent.mp4", clips / "song.mp3")
    wait(lambda: all(row.thumb for row in window.library.model.rows))
    video, song = (next(m for m in window.project.media if m.kind == kind) for kind in ("video", "audio"))
    window.library.select(video.id)
    window.preview.toggle()
    pause(0.3)
    window.library.select(song.id)
    pause(0.3)
    assert window.preview.screen_view._image is None and window.preview.screen_view._pixmap is not None


def test_search_filters_the_library(window, clips):
    add(window, clips / "song.mp3", clips / "silent.mp4")
    window.library.search.setText("SONG")
    assert window.library.view.model().rowCount() == 1
    window.library.search.setText("zzz")
    assert window.library._pages.currentIndex() == 2


def test_save_close_and_open_again(window, clips, tmp_path):
    add(window, clips / "silent.mp4", clips / "song.mp3")
    file = tmp_path / "trip.forgecut"
    assert window._save_to(file) and window._status.text() == "Saved"
    window.new_project()
    assert names(window) == [] and window.preview.item is None
    window.open_path(file)
    assert names(window) == ["silent.mp4", "song.mp3"] and not window.project.dirty
    assert window.settings.recent() == [file]


def test_a_late_import_does_not_land_in_the_next_project(window, clips):
    window.import_media([clips / "silent.mp4"])
    window.new_project()
    window.importer._pool.waitForDone(10000)
    pause(0.1)
    assert window.project.media == [] and names(window) == []


def test_missing_file_can_be_located(window, clips, tmp_path):
    shutil.copy(clips / "silent.mp4", tmp_path / "a.mp4")
    add(window, tmp_path / "a.mp4")
    window._save_to(tmp_path / "p.forgecut")
    window.new_project()
    wait(lambda: moved(tmp_path / "a.mp4", tmp_path / "b.mp4"))  # the player needs a moment to let go of it
    window.open_path(tmp_path / "p.forgecut")
    row = window.library.model.rows[0]
    assert row.missing and "not found" in window.library.notice.text()
    old_id = row.item.id
    window.relink(row.item, tmp_path / "b.mp4")
    wait(lambda: not row.missing)
    assert (row.item.id, row.item.path, window.project.dirty) == (old_id, tmp_path / "b.mp4", True)
    window._save_to(tmp_path / "p.forgecut")
    assert open_project(tmp_path / "p.forgecut").media[0].path == tmp_path / "b.mp4"


def test_removing_media_moves_the_preview_on(window, clips):
    add(window, clips / "silent.mp4")
    window.remove_media(window.project.media[0])
    assert window.preview.item is None and window.project.media == []


@pytest.mark.parametrize("seconds, text", [(0, "0:00.00"), (0.29, "0:00.29"), (75.5, "1:15.50"), (3723.456, "1:02:03.45")])
def test_clock(seconds, text):
    assert clock(seconds) == text


def current_frame(window):
    return round(window.preview._frame_start / 1e6 * window.preview.item.fps)


def press(window, key, times=1):
    for _ in range(times):
        QTest.keyClick(window, key)


@pytest.fixture
def playing_window(window, clips):
    window.activateWindow()
    add(window, clips / "normal's [1].mp4")
    wait(lambda: not window.preview.screen_view.video_rect().isNull())
    return window


def test_arrow_keys_move_one_frame(playing_window):
    window = playing_window
    for key, times, frame in ((Qt.Key.Key_Right, 3, 3), (Qt.Key.Key_Left, 1, 2), (Qt.Key.Key_Right, 10, 12), (Qt.Key.Key_Left, 20, 0)):
        press(window, key, times)
        wait(lambda: current_frame(window) == frame)


def test_home_end_and_seeking_land_on_the_right_frame(playing_window):
    window = playing_window
    window.preview.seek(1000)
    wait(lambda: current_frame(window) == 30)
    press(window, Qt.Key.Key_End)
    wait(lambda: current_frame(window) == 59)
    press(window, Qt.Key.Key_Home)
    wait(lambda: current_frame(window) == 0)


def test_space_plays_and_pauses_but_types_in_the_search_box(playing_window):
    window = playing_window
    press(window, Qt.Key.Key_Space)
    assert window.preview.playing
    press(window, Qt.Key.Key_Space)
    assert not window.preview.playing
    window.library.search.setFocus()
    QTest.keyClicks(window.library.search, "a b")
    assert window.library.search.text() == "a b" and not window.preview.playing


def test_playing_to_the_end_keeps_the_last_picture_and_can_start_over(playing_window):
    window = playing_window
    preview = window.preview
    preview.seek(1700)
    preview.toggle()
    wait(lambda: preview._ended)
    assert preview.seek_bar.value() == preview.seek_bar.maximum() and not preview.screen_view.video_rect().isNull()
    preview.toggle()
    wait(lambda: preview.playing and current_frame(window) in range(1, 30))
