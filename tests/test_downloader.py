import json
import sys
from pathlib import Path

import pytest
import shiboken6
from PySide6.QtCore import Qt
from PySide6.QtTest import QTest

from forgecut.core.paths import settings_file, temp_dir
from forgecut.core.settings import Settings
from forgecut.downloader import ytdlp
from forgecut.downloader.links import LinkError, clean_link, read_links
from forgecut.downloader.queue import DownloadQueue, State, free_name
from forgecut.downloader.ytdlp import DownloadError, Progress, explain, read_info
from forgecut.ui.main_window import MainWindow

from .test_window import pause, wait, window  # noqa: F401

FAKE = str(Path(__file__).with_name("fake_ytdlp.py"))
YOUTUBE = "https://www.youtube.com/watch?v=aqz-KE-bpKQ"


# Links


@pytest.mark.parametrize("link", [
    "https://www.youtube.com/watch?v=aqz-KE-bpKQ&list=PL123&index=4", "youtu.be/aqz-KE-bpKQ?si=abc", "https://m.youtube.com/watch?app=x&v=aqz-KE-bpKQ",
    "https://youtube.com/shorts/aqz-KE-bpKQ?feature=share", "HTTPS://WWW.YOUTUBE.COM/live/aqz-KE-bpKQ", "https://www.youtube-nocookie.com/embed/aqz-KE-bpKQ",
])
def test_every_kind_of_youtube_link_becomes_the_same_one(link):
    assert clean_link(link) == YOUTUBE


@pytest.mark.parametrize("link, clean", [
    ("https://www.tiktok.com/@ana.b/video/7106594312292453675?lang=en", "https://www.tiktok.com/@ana.b/video/7106594312292453675"),
    ("https://vt.tiktok.com/ZSabc12/", "https://vt.tiktok.com/ZSabc12/"),
    ("vm.tiktok.com/ZSabc12", "https://vm.tiktok.com/ZSabc12/"),
    ("https://www.tiktok.com/t/ZSabc12/", "https://www.tiktok.com/t/ZSabc12/"),
])
def test_tiktok_links(link, clean):
    assert clean_link(link) == clean


@pytest.mark.parametrize("link, message", [
    ("https://www.youtube.com/playlist?list=PL1", "one video"),
    ("https://www.youtube.com/@blender", "one video"),
    ("https://www.tiktok.com/@tiktok", "one video"),
    ("https://www.tiktok.com/@a/photo/71", "photos"),
    ("https://youtube.com.evil.com/watch?v=aqz-KE-bpKQ", "Only YouTube and TikTok"),
    ("https://notyoutube.com/watch?v=aqz-KE-bpKQ", "Only YouTube and TikTok"),
])
def test_other_links_are_refused(link, message):
    with pytest.raises(LinkError, match=message):
        clean_link(link)


def test_links_are_found_inside_shared_text_and_counted_once():
    links, problems = read_links(f"Look! https://vt.tiktok.com/ZSa1/ #fyp\n\n{YOUTUBE}\nyoutu.be/aqz-KE-bpKQ\n--exec calc")
    assert links == ["https://vt.tiktok.com/ZSa1/", YOUTUBE]
    assert problems == ["Not a link: --exec calc"]


# yt-dlp's commands, output and errors


def test_commands_are_lists_and_the_link_can_never_be_an_option():
    for command in (ytdlp.info_command(YOUTUBE), ytdlp.download_command(YOUTUBE, "720"), ytdlp.download_command(YOUTUBE, "audio")):
        assert command[-2:] == ["--", YOUTUBE] and "--ignore-config" in command
        assert not any("cookies" in part for part in command)


def test_quality_changes_the_command():
    commands = {q: " ".join(ytdlp.download_command(YOUTUBE, q)) for q in ("best", "1080", "720", "audio")}
    assert "res:1080," in commands["1080"] and "res:720," in commands["720"] and "res," in commands["best"]
    assert "--extract-audio" in commands["audio"]


def info(**changes):
    formats = [{"width": 1920, "height": 1080, "vcodec": "h264", "acodec": "none"}, {"vcodec": "none", "acodec": "aac"}]
    return json.dumps({"id": "abc", "title": "T", "duration": 5, "extractor_key": "Youtube", "formats": formats} | changes)


def test_choices_only_offer_what_the_video_has():
    def names(*size, sound="aac"):
        return [n for n, _ in read_info(info(formats=[{"width": size[0], "height": size[1], "vcodec": "h264", "acodec": sound}])).choices()]

    assert names(3840, 2160) == ["best", "1080", "720", "audio"]
    assert names(1080, 1920) == ["best", "720", "audio"]
    assert names(640, 360) == ["best", "audio"]
    assert names(1080, 1920, sound="none") == ["best", "720"]


@pytest.mark.parametrize("changes, message", [
    ({"_type": "playlist"}, "more than one"), ({"live_status": "is_live"}, "live"), ({"formats": []}, "copy-protected"),
    ({"formats": [{"has_drm": True}]}, "copy-protected"),
])
def test_videos_that_cannot_be_downloaded(changes, message):
    with pytest.raises(DownloadError, match=message):
        read_info(info(**changes))


def test_progress_adds_up_picture_and_sound():
    progress = Progress()
    assert not progress.read("WARNING: something") and progress.fraction is None
    for line in ('FC|size|1000|["v", "a"]', "FC|part|v|400|800|2048.5"):
        assert progress.read(line)
    assert (progress.fraction, progress.speed, progress.space_needed) == (0.4, 2048.5, 2000)
    progress.read("FC|part|v|800|800|NA")
    progress.read("FC|part|a|100|200|1")
    assert progress.fraction == 0.9 and not progress.finishing
    progress.read("FC|finishing")
    assert progress.finishing


def test_progress_without_a_known_size_makes_nothing_up():
    progress = Progress()
    for line in ('FC|size|NA|["v", "a"]', "FC|part|v|400|NA|5"):
        progress.read(line)
    assert progress.fraction is None
    progress.read("FC|part|v|400|800|5")
    assert progress.fraction is None  # the sound's size is still unknown


@pytest.mark.parametrize("error, reason", [
    ("ERROR: [youtube] x: Private video. Sign in if you've been granted access", "private"),
    ("ERROR: [youtube] x: Sign in to confirm your age.", "age limit"),
    ("ERROR: [youtube] x: Sign in to confirm you’re not a bot.", "not a bot"),
    ("ERROR: [youtube] x: This video is unavailable", "not available"),
    ("ERROR: Unable to download API page: [Errno 11001] getaddrinfo failed", "Check your internet"),
    ("ERROR: [TikTok] 1: Your IP address is blocked from accessing this post", "refuses"),
    ("ERROR: [Errno 28] No space left on device", "drive is full"),
    ("ERROR: [youtube] abdrm: Something in the current page is different", "Update yt-dlp"),
    ("WARNING: private\nTraceback", "Update yt-dlp"),
])
def test_errors_get_a_plain_reason(error, reason):
    assert reason in explain(error)


def test_free_name_never_points_to_an_existing_file(tmp_path):
    for expected in ("a.mp4", "a (2).mp4", "a (3).mp4"):
        name = free_name(tmp_path / "a.mp4")
        assert name.name == expected
        name.touch()


# The queue, with a stand-in for yt-dlp


@pytest.fixture
def fake(monkeypatch, tmp_path):
    note = tmp_path / "note"
    python = str(Path(sys.executable).with_name("python.exe"))
    monkeypatch.setattr(ytdlp, "info_command", lambda url: [python, "-X", "utf8", FAKE, "info", url])
    monkeypatch.setattr(ytdlp, "download_command", lambda url, quality: [python, "-X", "utf8", FAKE, "get", url, str(note)])
    return note


@pytest.fixture
def queue(app, fake):  # noqa: F811
    queue = DownloadQueue()
    yield queue
    queue.close()


def ready(queue, *urls):
    queue.look_up(list(urls))
    wait(lambda: all(d.state is not State.LOOKING for d in queue.items))
    return queue.items


def files(folder):
    return sorted(p.name for p in folder.rglob("*")) if folder.exists() else []


def test_look_up_then_download(queue, tmp_path):
    item = ready(queue, "a")[0]
    assert (item.state, item.info.title, item.info.lines) == (State.READY, "Beach ñ trip", 1080)
    out = tmp_path / "Mga video & 100% ñ" / "new"
    queue.start(item, out)
    wait(lambda: item.state is State.DONE)
    assert files(out) == ["Beach ñ trip.mp4"] and item.file == out / "Beach ñ trip.mp4"


def test_same_name_twice_keeps_both(queue, tmp_path):
    for item in ready(queue, "a", "b", "a"):
        queue.start(item, tmp_path / "out")
    wait(lambda: all(d.state is State.DONE for d in queue.items))
    assert files(tmp_path / "out") == ["Beach ñ trip (2).mp4", "Beach ñ trip.mp4"]


def test_two_at_a_time(queue, tmp_path):
    for item in ready(queue, "slow1", "slow2", "slow3"):
        queue.start(item, tmp_path / "out")
    assert [d.state for d in queue.items] == [State.DOWNLOADING, State.DOWNLOADING, State.WAITING]
    queue.cancel(queue.items[0])
    assert [d.state for d in queue.items] == [State.READY, State.DOWNLOADING, State.DOWNLOADING]


def test_cancel_stops_helpers_and_cleans_up(queue, fake, tmp_path):
    item = ready(queue, "slow")[0]
    queue.start(item, tmp_path / "out")
    wait(fake.exists)
    wait(lambda: "helper.part" in files(tmp_path / "out"))
    assert item.progress.fraction == 0.5
    queue.cancel(item)
    wait(lambda: files(tmp_path / "out") == [])  # Windows can't delete a file its owner still has open
    assert item.state is State.READY


def test_a_failed_download_can_be_tried_again(queue, tmp_path):
    item = ready(queue, "once")[0]
    queue.start(item, tmp_path / "out")
    wait(lambda: item.state is State.FAILED)
    assert "Check your internet" in item.message
    queue.start(item, tmp_path / "other")
    wait(lambda: item.state is State.DONE)
    assert files(tmp_path / "out") == [] and files(tmp_path / "other") == ["Beach ñ trip.mp4"]


def test_private_video_fails_with_a_reason(queue):
    item = ready(queue, "private")[0]
    assert item.state is State.FAILED and "private" in item.message


def test_too_big_for_the_drive_stops_before_downloading(queue, tmp_path):
    item = ready(queue, "huge")[0]
    queue.start(item, tmp_path / "out")
    wait(lambda: item.state is State.FAILED)
    assert "Not enough space" in item.message
    wait(lambda: files(tmp_path / "out") == [])


def test_a_folder_that_cannot_be_used(queue, tmp_path):
    (tmp_path / "file").touch()
    item = ready(queue, "a")[0]
    queue.start(item, tmp_path / "file" / "sub")
    assert item.state is State.FAILED and "Change the folder" in item.message


def test_downloads_wait_for_an_update(queue, tmp_path, monkeypatch):
    item = ready(queue, "a")[0]
    monkeypatch.setattr(ytdlp, "update_command", lambda: [str(Path(sys.executable).with_name("python.exe")), "-c", "import time; time.sleep(0.4)"])
    results = []
    queue.updated.connect(lambda worked, text: results.append((worked, text)))
    queue.update_ytdlp()
    queue.start(item, tmp_path / "out")
    assert item.state is State.WAITING
    wait(lambda: item.state is State.DONE)
    assert results[0][0] and "up to date" in results[0][1]


def test_a_queue_can_go_away_right_after_its_work(app, fake):  # noqa: F811
    """This used to crash Qt."""
    for _ in range(3):
        queue = DownloadQueue()
        for item in list(ready(queue, "a", "b")):
            queue.remove(item)
        del queue, item


def test_closing_stops_everything(queue, fake, tmp_path):
    queue.start(ready(queue, "slow")[0], tmp_path / "out")
    wait(lambda: "helper.part" in files(tmp_path / "out"))
    queue.close()
    wait(lambda: files(tmp_path / "out") == [])


# The Download window


def test_paste_choose_download_and_land_in_the_project(window, fake, clips, tmp_path):  # noqa: F811
    window.open_downloads()
    page = window.downloads
    page.set_folder(tmp_path / "out")
    wait(page.isActiveWindow)
    page.links.setPlainText(f"{YOUTUBE}\nnonsense")
    QTest.keyClick(page.links, Qt.Key.Key_Return, Qt.KeyboardModifier.ControlModifier)
    assert "nonsense" in page.notice.text() and page.links.toPlainText() == ""
    item = page.queue.items[0]
    wait(lambda: item.state is State.READY)
    card = page.cards[item]
    assert [card.quality.itemText(i) for i in range(card.quality.count())] == ["Best (1080p)", "720p", "Audio only"]
    card.quality.setCurrentIndex(1)
    page.download_all()
    assert window._download_button.text() == "Download (1)"
    added = []
    window.import_media = added.append
    wait(lambda: item.state is State.DONE)
    assert added == [[tmp_path / "out" / "Beach ñ trip.mp4"]] and window._download_button.text() == "Download"

    page.add_to_project.setChecked(False)
    page.queue.remove(item)
    assert not page.cards and page._pages.currentIndex() == 0


def test_folder_and_choices_are_remembered(window, tmp_path):  # noqa: F811
    assert window.downloads.folder().parts[-2:] == ("ForgeCut", "Downloads")
    window.downloads.set_folder(tmp_path)
    window.downloads.add_to_project.setChecked(False)
    again = MainWindow(Settings(settings_file()))
    assert again.downloads.folder() == tmp_path and not again.downloads.add_to_project.isChecked()
    again.close()
    shiboken6.delete(again)


def test_closing_asks_while_downloading(window, fake, tmp_path, monkeypatch):  # noqa: F811
    page = window.downloads
    page.set_folder(tmp_path / "out")
    page.queue.start(ready(page.queue, "slow")[0], page.folder())
    monkeypatch.setattr(window, "_ok_to_stop_downloads", lambda: False)
    assert not window.close() and page.queue.active
    monkeypatch.undo()
    page.queue.cancel(page.queue.items[0])
    pause(0.1)


def test_work_files_stay_out_of_the_c_drive_temp_folder():
    assert temp_dir().parts[-2:] == ("cache", "temp")
