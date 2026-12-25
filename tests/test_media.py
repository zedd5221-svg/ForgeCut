import pytest
from PySide6.QtGui import QImage

from forgecut.media.importer import media_in
from forgecut.media.probe import MediaError, probe
from forgecut.media.thumbs import make_thumb


def test_normal_video(clips):
    item = probe(clips / "normal's [1].mp4")
    assert (item.kind, item.width, item.height, item.fps, item.has_audio) == ("video", 320, 180, 30, True)
    assert item.duration == pytest.approx(2, abs=0.1)
    assert not item.variable_fps and not item.vertical


def test_video_without_sound(clips):
    assert not probe(clips / "silent.mp4").has_audio


def test_phone_video_is_vertical_after_rotation(clips):
    item = probe(clips / "phone.mp4")
    assert (item.width, item.height, item.vertical) == (180, 320, True)
    assert item.rotation in (90, 270)


def test_variable_frame_rate_is_noticed(clips):
    assert probe(clips / "variable.mp4").variable_fps


def test_recording_without_a_stored_length(clips):
    assert probe(clips / "no length.webm").duration == pytest.approx(2, abs=0.1)


@pytest.mark.parametrize("name", ["song.mp3", "cover art.mp3"])
def test_music_is_audio_even_with_cover_art(clips, name):
    item = probe(clips / name)
    assert (item.kind, item.has_audio, item.width) == ("audio", True, 0)


@pytest.mark.parametrize("name, message", [("broken.mp4", "damaged"), ("notes.txt", "can't use .txt"), ("gone.mp4", "no longer there")])
def test_bad_files_get_a_plain_message(clips, name, message):
    with pytest.raises(MediaError, match=message):
        probe(clips / name)


@pytest.mark.parametrize("name, upright", [("normal's [1].mp4", False), ("phone.mp4", True), ("song.mp3", False), ("cover art.mp3", False)])
def test_thumbnails(clips, name, upright):
    item = probe(clips / name)
    picture = make_thumb(item)
    image = QImage(str(picture))
    assert not image.isNull() and (image.height() > image.width()) == upright
    assert make_thumb(item) == picture


def test_importing_never_changes_the_original(clips):
    file = clips / "silent.mp4"
    before = (file.read_bytes(), file.stat().st_mtime_ns)
    make_thumb(probe(file))
    assert (file.read_bytes(), file.stat().st_mtime_ns) == before


def test_a_folder_stands_for_the_media_in_it(clips):
    names = [p.name for p in media_in([clips, clips / "notes.txt"])]
    assert "silent.mp4" in names and names.count("notes.txt") == 1
