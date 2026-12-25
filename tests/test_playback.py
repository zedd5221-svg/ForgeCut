"""The preview of the edit: it must show and play exactly what the export makes."""

import numpy as np
import pytest
from PySide6.QtGui import QImage

from forgecut.core.ffmpeg import run_tool
from forgecut.media.probe import probe
from forgecut.plan.schema import Caption, CaptionSettings, ClipSettings, EditPlan, Format, Word
from forgecut.playback.pictures import Pictures, Reader, Scene
from forgecut.playback.player import EditPlayer
from forgecut.render.copies import Copies, copy_file, copy_size, make_copy, tidy_up
from forgecut.render.sound import open_sound, unpack
from forgecut.render.worker import export
from forgecut.ui.export import make_job

from .test_render import clip, frames_in, make, numbered, read_code, wanted  # noqa: F401
from .test_window import pause, wait


def grey(image: QImage):
    image = image.convertToFormat(QImage.Format.Format_Grayscale8)
    return np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())[:, : image.width()].copy()


def number(image):
    """Black and white in the window are 0 and 255, in the file 16 and 235."""
    return read_code(grey(image).astype(float) * 219 / 255 + 16)


@pytest.fixture
def pictures():
    made = Pictures()
    yield made
    made.close()


def messy(item):
    """Cuts at odd places, other speeds, and a clip from earlier."""
    spans = [(0.5, 1.21), (3.017, 3.4), (3.45, 3.5), (8, 9.99), (2, 2.5)]
    return EditPlan(video=(*(clip(item, a, b) for a, b in spans), clip(item, 5, 7, settings=ClipSettings(speed=2)), clip(item, 1, 1.5, settings=ClipSettings(speed=0.5))))


@pytest.mark.parametrize("source", ["original", "copy"])
def test_the_preview_shows_the_same_frames_as_the_export(app, numbered, tmp_path, pictures, source):  # noqa: F811
    item = probe(numbered)
    plan = messy(item)
    files = {item.id: make_copy(item, 540, lambda _: None, lambda: False)} if source == "copy" else {}
    scene = Scene(plan, {item.id: item}, files)
    exported = [read_code(f) for f in frames_in(make(plan, [item], tmp_path / "job"))]
    assert scene.frames == len(exported)
    assert [number(pictures.make(scene, n, 64, 64)) for n in range(scene.frames)] == exported == wanted(plan, 30)
    jumps = np.random.default_rng(1).integers(0, scene.frames, 25)
    assert [number(pictures.make(scene, int(n), 64, 64)) for n in jumps] == [exported[n] for n in jumps]


def test_the_preview_looks_like_the_export(app, clips, tmp_path, pictures):
    """Colors, black edges and subtitles, for a wide, a sideways and a phone video."""
    for name in ("normal's [1].mp4", "phone.mp4"):
        item = probe(clips / name)
        said = CaptionSettings(words=(Word(text="Hello", start=0.1, end=0.5), Word(text="there", start=0.5, end=1)), font="Arial", size=0.12, y=0.8, style="highlight")
        one = clip(item, 0, 1)
        plan = EditPlan(video=(one,), layers=(Caption(clip_id=one.id, start=0.1, end=1, settings=said),))
        shape = Format(width=320, height=320, fps=30)
        job = make_job(plan, {item.id: item}, shape, tmp_path / f"{item.id}.mp4", "burned", False)
        export(job, lambda *a, **k: None)
        raw = run_tool("ffmpeg", ["-v", "error", "-i", job.out, "-vf", "scale=out_color_matrix=bt709:in_color_matrix=bt709,format=rgb24", "-f", "rawvideo", "-"])
        frames = np.frombuffer(raw, np.uint8).reshape(-1, 320, 320, 3).astype(int)
        scene = Scene(plan.model_copy(update={"format": shape}), {item.id: item})
        for n in (0, 5, 20):
            image = pictures.make(scene, n, 320, 320).convertToFormat(QImage.Format.Format_RGB888)
            mine = np.frombuffer(image.constBits(), np.uint8).reshape(320, image.bytesPerLine())[:, :960].reshape(320, 320, 3).astype(int)
            soft = [f.reshape(40, 8, 40, 8, 3).mean((1, 3)) for f in (mine, frames[n])]  # small differences at edges don't matter
            assert np.abs(soft[0] - soft[1]).mean() < 6 and np.percentile(np.abs(soft[0] - soft[1]), 97) < 30, (name, n)


def test_damaged_and_missing_files_are_black_not_a_crash(app, clips, pictures):
    item = probe(clips / "silent.mp4")
    for path in (clips / "broken.mp4", clips / "gone.mp4"):
        broken = item.model_copy(update={"path": path})
        scene = Scene(EditPlan(video=(clip(broken, 0, 1),)), {broken.id: broken})
        assert grey(pictures.make(scene, 3, 64, 36)).max() == 0


def test_a_video_that_starts_late_is_read_from_its_own_start(tmp_path, clips):
    late = tmp_path / "late.ts"
    run_tool("ffmpeg", ["-v", "error", "-i", clips / "silent.mp4", "-c", "copy", "-output_ts_offset", "5", late])
    reader = Reader(late)
    first, later = reader.before(0.01), reader.before(1.01)
    assert (later.time - first.time) == pytest.approx(1, abs=0.05)
    reader.close()


def player_for(item, plan, sound=True):
    player = EditPlayer()
    player.set_volume(0)
    player.set_size(64, 64)
    seen = []
    player.picture.connect(lambda image: seen.append(number(image)))
    player.set_scene(Scene(plan, {item.id: item}), {item.id: open_sound(unpack(item))} if sound else {})
    return player, seen


def test_playing_shows_the_frames_in_order_and_stops_at_the_end(app, numbered):  # noqa: F811
    item = probe(numbered)
    plan = EditPlan(video=(clip(item, 1, 1.5), clip(item, 4, 4.5), clip(item, 2, 2.5)))
    player, seen = player_for(item, plan)
    ended = []
    player.ended.connect(lambda: ended.append(True))
    wait(lambda: seen)
    player.play()
    wait(lambda: ended)
    pause(0.2)
    order = wanted(plan, 30)
    places = [order.index(n) for n in seen]
    assert not player.playing and player.frame == 44 and places[-1] == 44
    assert len(set(places)) > 30 and places == sorted(places)  # a busy PC may skip some, but never mixes them up
    player.play()  # after the end, it starts over
    wait(lambda: 0 < player.frame < 20)
    player.close()


def test_every_way_of_moving(app, numbered):  # noqa: F811
    item = probe(numbered)
    player, seen = player_for(item, EditPlan(video=(clip(item, 0, 5), clip(item, 6, 8))))
    for move, frame, shown in (
        (lambda: player.seek(2.0), 60, 60), (lambda: player.step(1), 61, 61), (lambda: player.step(-3), 58, 58),
        (lambda: player.seek(5.0), 150, 180), (lambda: player.go_to(9999), 209, 239), (lambda: player.step(5), 209, 239), (lambda: player.seek(0), 0, 0),
    ):  # fmt: skip
        seen.clear()
        move()
        wait(lambda: seen)
        pause(0.05)
        assert (player.frame, seen[-1]) == (frame, shown)
    player.seek(3)
    player.play(-1)
    wait(lambda: player.frame < 80)
    assert player.playing
    player.pause()
    player.close()


def test_a_new_plan_keeps_the_place_and_keeps_playing(app, numbered):  # noqa: F811
    item = probe(numbered)
    player, seen = player_for(item, EditPlan(video=(clip(item, 0, 10),)))
    player.seek(4)
    player.play()
    wait(lambda: player.frame > 125)
    player.set_scene(Scene(EditPlan(video=(clip(item, 2, 12),)), {item.id: item}), {})
    assert player.playing and player.frame >= 125
    wait(lambda: seen and seen[-1] > 185)
    player.set_scene(Scene(EditPlan(video=(clip(item, 0, 1),)), {item.id: item}), {})  # shorter than where it was
    wait(lambda: not player.playing)
    assert player.frame == 29
    player.set_scene(None, {})
    assert player.position == 0 and not player.playing
    player.play()
    player.close()


# The preview copies


def test_copies_are_made_once_and_sit_upright(clips, app):
    phone = probe(clips / "phone.mp4")
    assert copy_size(phone, 90) == (90, 160)
    file = make_copy(phone, 90, lambda _: None, lambda: False)
    made = probe(file)
    assert (made.width, made.height, made.rotation) == (90, 160, 0) and made.fps == pytest.approx(phone.fps, abs=0.1)
    stamp = file.stat().st_size
    assert make_copy(phone, 90, lambda _: None, lambda: False) == file and file.stat().st_size == stamp
    assert phone.path.stat().st_size == phone.size  # the original is only read


def test_a_stopped_copy_leaves_nothing_behind(clips, app):
    item = probe(clips / "silent.mp4")
    assert make_copy(item, 90, lambda _: None, lambda: True) is None
    assert not copy_file(item, 90).exists() and not list(copy_file(item, 90).parent.glob("*.part"))


def test_the_oldest_copies_go_first(clips, app, monkeypatch):
    import os

    files = []
    for age, name in enumerate(("silent.mp4", "variable.mp4", "phone.mp4")):
        files.append(make_copy(probe(clips / name), 90, lambda _: None, lambda: False))
        os.utime(files[-1], (1000 + age, 1000 + age))
    monkeypatch.setattr("forgecut.render.copies.MOST_SPACE", sum(f.stat().st_size for f in files) - 1)
    tidy_up(set())
    assert [f.exists() for f in files] == [False, True, True]


def test_the_window_gets_sound_and_copies_in_the_background(clips, app):
    copies = Copies()
    good, silent = probe(clips / "normal's [1].mp4"), probe(clips / "silent.mp4")
    gone = silent.model_copy(update={"id": "gone", "path": clips / "gone.mp4"})
    broken = silent.model_copy(update={"id": "broken", "path": clips / "broken.mp4"})
    copies.need([good, silent, gone, broken], 90)
    wait(lambda: set(copies.files) == {good.id, silent.id} and good.id in copies.sounds)
    pause(0.3)
    copies.need([good, broken], 90)  # what failed isn't tried for ever
    assert not copies._jobs and set(copies.sounds) == {good.id}
    copies.start_over()
    assert not copies.files and not copies.sounds
    copies.close()
