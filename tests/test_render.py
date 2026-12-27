"""The export: the right frames, the right sound, for the right time."""

import json
import subprocess
import sys

import numpy as np
import pytest

from forgecut.core.ffmpeg import FFmpegError, find_tool, run_tool
from forgecut.media.probe import probe
from forgecut.plan.effects import music_at, set_cleanup
from forgecut.plan.schema import Caption, CaptionSettings, Clip, ClipSettings, Cut, EditPlan, Format, Track, Tracks, Word
from forgecut.plan.timing import Arrangement, format_of, frames_of, source_time, tidy_fps
from forgecut.render import encoder, worker
from forgecut.render.clean import clean, open_clean
from forgecut.render.loudness import Meter
from forgecut.render.picture import fitted, group_args, groups, parts_of
from forgecut.render.sound import RATE, Extra, Level, Mixer, open_sound, unpack
from forgecut.render.worker import ExportError, ExportJob, export

SIDE = 64
SMALL = Format(width=SIDE, height=SIDE, fps=30)


def code(number):
    """A picture that says its own number: four blocks, each one of eight greys."""
    picture = np.zeros((SIDE, SIDE), np.uint8)
    for place in range(4):
        y, x = divmod(place, 2)
        picture[y * 32 : y * 32 + 32, x * 32 : x * 32 + 32] = 30 + (number >> (3 * place) & 7) * 28
    return picture


def read_code(picture):
    return sum(round((float(picture[y * 32 + 8 : y * 32 + 24, x * 32 + 8 : x * 32 + 24].mean()) - 30) / 28) << (3 * place) for place, (y, x) in enumerate(((0, 0), (0, 1), (1, 0), (1, 1))))


@pytest.fixture(scope="session")
def numbered(tmp_path_factory):
    """A 12 second video at 30 fps with numbered frames, and sound whose loudness tells the time."""
    folder = tmp_path_factory.mktemp("numbered ñ & 100%")
    raw = b"".join(code(n).tobytes() + bytes([128]) * (SIDE * SIDE // 2) for n in range(360))
    (folder / "raw.yuv").write_bytes(raw)
    at = np.arange(RATE * 12) / RATE
    tone = (np.sin(at * 2 * np.pi * 440) * (np.floor(at) + 1) * 2000).astype(np.int16)
    (folder / "raw.pcm").write_bytes(np.repeat(tone, 2).tobytes())
    file = folder / "numbered [1].mov"
    run_tool("ffmpeg", ["-v", "error", "-f", "rawvideo", "-pix_fmt", "yuv420p", "-s", f"{SIDE}x{SIDE}", "-r", "30", "-i", folder / "raw.yuv",
                        "-f", "s16le", "-ar", RATE, "-ac", "2", "-i", folder / "raw.pcm", "-c:v", "libx264", "-qp", "4", "-g", "250", "-c:a", "pcm_s16le", file])  # fmt: skip
    (folder / "raw.yuv").unlink()
    return file


def frames_in(file, width=SIDE, height=SIDE):
    raw = run_tool("ffmpeg", ["-v", "error", "-i", file, "-f", "rawvideo", "-pix_fmt", "yuv420p", "-fps_mode", "passthrough", "-"])
    return np.frombuffer(raw, np.uint8).reshape(-1, height * 3 // 2, width)[:, :height]  # only the brightness


def sound_in(file):
    return np.frombuffer(run_tool("ffmpeg", ["-v", "error", "-i", file, "-ac", "1", "-ar", RATE, "-f", "s16le", "-"]), np.int16)


def make(plan, items, folder, shape=SMALL, said=None, **more):
    folder.mkdir(exist_ok=True)
    job = ExportJob(folder=folder, out=folder / "done video.mp4", plan=plan, media=items, shape=shape, card=False, **more)
    export(job, said if said else lambda *a, **k: None)
    return job.out


def clip(item, start, end, **more):
    return Clip(media_id=item.id, start=start, end=end, **more)


def wanted(plan, fps, source_fps=30):
    """What the preview shows in every frame, worked out by hand from the plan."""
    order = Arrangement(plan)
    firsts, numbers = frames_of(order, fps), []
    for placed, a, b in zip(order.clips, firsts, firsts[1:]):
        for frame in range(a, b):
            limit = source_time(placed, frame, fps) + placed.settings.speed * 0.5 / fps
            numbers.append(int(np.ceil(limit * source_fps - 1e-6)) - 1)
    return numbers


def test_every_exported_frame_is_the_right_one(numbered, tmp_path):
    item = probe(numbered)
    times = [(0, 1.0), (1.4, 2.013), (2.5, 2.9), (7.77, 9.1), (3.333, 4.4), (0.51, 0.93), (11.2, 12)]  # also out of order
    plan = EditPlan(video=tuple(clip(item, a, b) for a, b in times))
    seen = [read_code(p) for p in frames_in(make(plan, [item], tmp_path / "x"))]
    assert seen == [min(359, n) for n in wanted(plan, 30)]
    assert len(seen) == round(Arrangement(plan).length * 30)


def test_other_frame_rates_and_speeds_match_the_preview_too(numbered, tmp_path):
    item = probe(numbered)
    plan = EditPlan(video=(clip(item, 1, 2), clip(item, 2.5, 4.5, settings=ClipSettings(speed=2)), clip(item, 6, 6.5, settings=ClipSettings(speed=0.5))))
    seen = [read_code(p) for p in frames_in(make(plan, [item], tmp_path / "x", SMALL.model_copy(update={"fps": 25})))]
    assert seen == wanted(plan, 25) and len(seen) == 75


@pytest.mark.parametrize("ending", ["mov", "mkv"])  # the second one only counts in milliseconds
def test_a_tie_between_two_pictures_is_never_left_to_rounding(app, numbered, tmp_path, ending):
    """Half a frame after every frame, the next picture starts at that very moment. The preview and the export take the same one."""
    from .test_look import shown

    run_tool("ffmpeg", ["-v", "error", "-i", numbered, "-an", "-c:v", "libx264", "-qp", "4", "-g", "30", tmp_path / f"ties.{ending}"])
    item = probe(tmp_path / f"ties.{ending}")
    for fps, video in (
        (30, (clip(item, 0, 1.03), clip(item, 1.68, 3.29), clip(item, 6.05, 7.33))),  # it starts at 50.4 frames, and the clip at 30.9
        (15, (clip(item, 0, 1.4), clip(item, 5, 6))),  # like a 60 fps file in a 30 fps video
        (30, (clip(item, 1, 3, settings=ClipSettings(speed=2)), clip(item, 5, 6, settings=ClipSettings(speed=0.5)))),
    ):
        plan, shape = EditPlan(video=video), SMALL.model_copy(update={"fps": fps})
        made = [read_code(p) for p in frames_in(make(plan, [item], tmp_path / "x", shape))]
        assert made == [read_code(16 + p[..., 1] * 219.0 / 255) for p in shown(plan, [item], range(len(made)), shape)]
        firsts = frames_of(Arrangement(plan), fps)
        for placed, a, b in zip(Arrangement(plan).clips, firsts, firsts[1:]):
            by = placed.settings.speed * 30 / fps
            assert {y - x for x, y in zip(made[a:b], made[a + 1 : b])} <= ({by} if by >= 1 else {0, 1}), (fps, made)  # none is skipped or shown twice


def test_many_cuts_stay_in_sync(numbered, tmp_path):
    """Forty cuts, more than fit in one group, at times that are never exactly on a frame."""
    item = probe(numbered)
    video = []
    for n in range(40):
        video += [clip(item, n * 0.29 + 0.0071, n * 0.29 + 0.2013), Cut(media_id=item.id, start=n * 0.29 + 0.2013, end=(n + 1) * 0.29 + 0.0071)]
    plan = EditPlan(video=tuple(video))
    assert [len(g) for g in groups(parts_of(Arrangement(plan), {item.id: item}, SMALL))] == [16, 16, 8]
    out = make(plan, [item], tmp_path / "x")
    assert [read_code(p) for p in frames_in(out)] == wanted(plan, 30)
    assert probe(out).duration == pytest.approx(Arrangement(plan).length, abs=0.05)


def test_the_sound_is_cut_at_the_same_moments(numbered, tmp_path):
    item = probe(numbered)
    plan = EditPlan(video=(clip(item, 0, 1), clip(item, 5, 6), clip(item, 2, 3, settings=ClipSettings(volume=0.5)), clip(item, 8, 9, enabled=False)))
    sound = sound_in(make(plan, [item], tmp_path / "x"))
    loud = [np.abs(sound[round(at * RATE) : round((at + 0.6) * RATE)]).max() / 2000 for at in (0.2, 1.2, 2.2)]
    assert loud == pytest.approx([1, 6, 1.5], rel=0.1) and len(sound) / RATE == pytest.approx(3, abs=0.05)


def test_the_mixer_is_exact_and_smooth(numbered):
    item = probe(numbered)
    source = open_sound(unpack(item))
    assert source.shape == (12 * RATE, 2)
    order = Arrangement(EditPlan(video=(clip(item, 1, 2), clip(item, 2, 3), clip(item, 7, 8))))
    mixer = Mixer(order, {item.id: source})
    whole = mixer.read(0, mixer.length)
    parts = np.concatenate([mixer.read(at, 1000) for at in range(0, mixer.length, 1000)])
    assert mixer.length == 3 * RATE and np.array_equal(whole, parts)
    middle = slice(round(0.5 * RATE), round(1.9 * RATE))  # across the split at 1 s, where nothing was removed
    assert np.allclose(whole[middle] * 32768, source[RATE:][middle], atol=1)
    assert np.allclose(whole[round(2.5 * RATE)] * 32768, source[round(7.5 * RATE)], atol=1)
    assert np.abs(whole[2 * RATE - 3 : 2 * RATE + 3]).max() < 0.005  # quiet for a moment where something was removed
    assert not mixer.read(-500, 400).any() and not mixer.read(mixer.length, 100).any()


def test_a_video_whose_picture_ends_early_keeps_its_last_picture(numbered, tmp_path):
    run_tool("ffmpeg", ["-v", "error", "-t", "2", "-i", numbered, "-t", "4", "-i", numbered, "-map", "0:v", "-map", "1:a", "-c:v", "libx264", "-qp", "4", "-c:a", "aac", tmp_path / "short.mp4"])
    item = probe(tmp_path / "short.mp4")
    seen = [read_code(p) for p in frames_in(make(EditPlan(video=(clip(item, 0, 4),)), [item], tmp_path / "x"))]
    assert len(seen) == 120 and seen[:60] == list(range(60)) and set(seen[60:]) == {59}


@pytest.mark.parametrize("name", ["phone.mp4", "variable.mp4", "no length.webm", "silent.mp4", "normal's [1].mp4", "song.mp3"])
def test_every_kind_of_file_can_be_exported(clips, tmp_path, name):
    item = probe(clips / name)
    plan = EditPlan(video=(clip(item, 0, 0.5), clip(item, 1, 1.5)))
    shape = format_of(plan, lambda _: item)
    made = probe(make(plan, [item], tmp_path / "x", shape))
    assert (made.width, made.height) == ((item.width, item.height) if item.width else (1920, 1080))
    assert made.duration == pytest.approx(1, abs=0.05) and made.has_audio == item.has_audio and made.fps == shape.fps


def test_files_of_different_shapes_get_black_edges(clips, tmp_path):
    wide, tall = probe(clips / "silent.mp4"), probe(clips / "phone.mp4")
    plan = EditPlan(video=(clip(wide, 0, 0.5), clip(tall, 0, 0.5)))
    assert format_of(plan, {wide.id: wide, tall.id: tall}.get) == Format(width=320, height=180, fps=30)
    assert fitted(tall, Format(width=320, height=180, fps=30)) == (102, 180)
    pictures = frames_in(make(plan, [wide, tall], tmp_path / "x", Format(width=320, height=180, fps=30)), 320, 180)
    assert pictures[5][:, :60].mean() > 40 and pictures[20][:, :100].mean() < 20 and pictures[20][:, 120:200].mean() > 40


def test_subtitles_are_burned_in_and_written_beside_the_video(app, numbered, tmp_path):
    from forgecut.captions.ass import write_ass
    from forgecut.captions.shown import shown_captions, srt

    item = probe(numbered)
    words = (Word(text="Kumusta", start=1, end=1.3), Word(text="{\\b1}ñ", start=1.4, end=1.8))
    plan = EditPlan(video=(clip(item, 0.5, 2.5),))
    plan = plan.model_copy(update={"layers": (Caption(clip_id=plan.video[0].id, start=1, end=2, settings=CaptionSettings(words=words, size=0.2)),)})
    shape = Format(width=320, height=180, fps=30)
    out = make(plan, [item], tmp_path / "x", shape, ass=write_ass(shown_captions(Arrangement(plan)), 320, 180, 30), srt=srt(shown_captions(Arrangement(plan))))
    pictures = frames_in(out, 320, 180)
    white = [(p[100:, :60] > 200).sum() + (p[100:, 260:] > 200).sum() for p in pictures]  # left and right of the video there is only black
    shown = [n for n, count in enumerate(white) if count > 20]
    assert (shown[0], shown[-1]) == (15, 44)
    text = out.with_suffix(".srt").read_text(encoding="utf-8-sig")
    assert "00:00:00,500 --> 00:00:01,500" in text and "Kumusta {\\b1}ñ" in text


def test_hidden_tracks_are_gone_from_the_video_and_the_preview(app, numbered, tmp_path):
    from forgecut.playback.pictures import Pictures, Scene
    from forgecut.ui.export import make_job

    item = probe(numbered)
    words = (Word(text="MMMM", start=0.0, end=1.0),)
    first = clip(item, 0, 1)
    line = Caption(start=0.0, end=1.0, clip_id=first.id, settings=CaptionSettings(words=words, size=0.3, y=0.5, color="#FFFFFF"))
    plan = EditPlan(format=SMALL, video=(first,), layers=(line,))
    hidden = Track(hidden=True)

    def result(name, **tracks):  # frame 8 is dark, so only the subtitle is bright
        changed = plan.changed(tracks=Tracks(**tracks))
        job = make_job(changed, {item.id: item}, SMALL, tmp_path / f"{name}.mp4", "both", card=False)
        export(job, lambda *a, **k: None)
        out = job.out
        pictures = Pictures()
        shown = pictures.make(Scene(changed, {item.id: item}, {}), 8, SIDE, SIDE)
        pictures.close()
        light = np.frombuffer(bytes(shown.constBits()), np.uint8).reshape(SIDE, SIDE, 4)[:, :, :3].max()
        return frames_in(out)[8], np.abs(sound_in(out).astype(int)).max(), int(light), out.with_suffix(".srt").exists()

    everything, loud, light, written = result("all")
    assert everything.max() > 200 and loud > 1000 and light > 200 and written
    no_lines = result("lines", subtitles=hidden)
    assert read_code(no_lines[0]) == 8 and no_lines[1] > 1000 and no_lines[2] < 100 and not no_lines[3]
    no_picture = result("picture", video=hidden)
    assert no_picture[0].max() > 200 and np.median(no_picture[0]) < 20 and no_picture[1] > 1000  # the subtitle stays, on black
    nothing = result("nothing", video=hidden, subtitles=hidden, voice=hidden)
    assert nothing[0].max() < 20 and nothing[1] == 0 and nothing[2] == 0


def test_problems_are_explained(clips, numbered, tmp_path):
    item = probe(numbered)
    with pytest.raises(ExportError, match="nothing to export"):
        make(EditPlan(video=(Cut(media_id=item.id, start=0, end=2),)), [item], tmp_path / "x")
    gone = item.model_copy(update={"path": tmp_path / "gone.mp4"})
    with pytest.raises(ExportError, match="gone.mp4 was not found"):
        make(EditPlan(video=(clip(item, 0, 1),)), [gone], tmp_path / "x")
    broken = item.model_copy(update={"path": clips / "broken.mp4", "audio_codec": ""})
    with pytest.raises(FFmpegError):
        make(EditPlan(video=(clip(broken, 0, 1),)), [broken], tmp_path / "x")
    assert not list((tmp_path / "x").glob("*.part"))


def test_when_the_graphics_card_gives_up_the_processor_goes_on(numbered, tmp_path, monkeypatch):
    item = probe(numbered)
    bad = encoder.Encoder("no_such_encoder", "Broken card", ())
    monkeypatch.setattr(worker, "pick_encoder", lambda *_: bad)
    said = []
    out = make(EditPlan(video=(clip(item, 0, 3),)), [item], tmp_path / "x", said=lambda stage, done, **more: said.append(more.get("encoder")))
    assert len(frames_in(out)) == 90 and [s for s in said if s] == ["Broken card", "Processor"]


def test_an_encoder_that_does_not_work_is_skipped(monkeypatch):
    def broken(_name, args, **_):
        if "h264_amf" not in args:
            raise FFmpegError("driver too old")

    monkeypatch.setattr(encoder, "run_tool", broken)
    assert encoder.pick_encoder(SMALL).id == "h264_amf"
    assert encoder.pick_encoder(SMALL, card=False) is encoder.PROCESSOR


def test_the_worker_program_runs_from_a_job_file(numbered, tmp_path):
    item = probe(numbered)
    job = ExportJob(folder=tmp_path, out=tmp_path / "a & b.mp4", plan=EditPlan(video=(clip(item, 0, 1),)), media=[item], shape=SMALL, card=False)
    (tmp_path / "job.json").write_text(job.model_dump_json(), encoding="utf-8")
    done = subprocess.run([sys.executable, "-X", "utf8", "-m", "forgecut.render.worker", str(tmp_path / "job.json")], capture_output=True, text=True, encoding="utf-8")
    lines = [json.loads(line) for line in done.stdout.splitlines()]
    assert done.returncode == 0 and lines[-1]["stage"] == "done" and job.out.is_file()
    assert [line["done"] for line in lines if line["stage"] == "video"] == sorted(line["done"] for line in lines if line["stage"] == "video")


def test_commands_are_lists_with_the_path_untouched(numbered):
    item = probe(numbered)
    args = group_args(parts_of(Arrangement(EditPlan(video=(clip(item, 0, 1), clip(item, 1.5, 2), clip(item, 11, 12)))), {item.id: item}, SMALL), SMALL)
    assert args.count(item.path) == 2 and args.count("-i") == 2  # the clips that are close together share one
    assert find_tool("ffmpeg") and all(str(item.path) not in str(a) or a == item.path for a in args)


@pytest.mark.parametrize("fps, tidy", [(29.87, 30000 / 1001), (30, 30), (25, 25), (59.9, 60000 / 1001), (0, 30), (120, 60), (12, 24), (48, 48)])
def test_frame_rates_become_normal_ones(fps, tidy):
    assert tidy_fps(fps) == tidy


def test_music_and_cleanup_are_in_the_export_as_in_the_preview(numbered, tmp_path):
    item = probe(numbered)
    song = tmp_path / "song ü.wav"
    run_tool("ffmpeg", ["-v", "error", "-f", "lavfi", "-i", "sine=f=660:d=6", song])
    music = probe(song)
    plan = EditPlan(video=(clip(item, 0, 2), clip(item, 3, 5)))
    plan, _ = music_at(plan, music.id, 0, music.duration)
    plan, _ = set_cleanup(plan, {"loudness": -16})
    out = make(plan, [item, music], tmp_path)
    clean(item)
    sounds, extra, level = {i.id: open_sound(unpack(i)) for i in (item, music)}, {item.id: Extra(*open_clean(item))}, Level()
    mixer = Mixer(Arrangement(plan), sounds, extra=extra, level=level)
    level.db = mixer.wanted_level()
    mine, theirs = mixer.read(0, mixer.length), sound_in(out)
    theirs = np.asarray(theirs, np.float32).reshape(len(theirs), -1)
    scale = 32768 if np.abs(theirs).max() > 2 else 1
    count = min(len(mine), len(theirs))
    assert abs(len(mine) - len(theirs)) < 2500
    a, b = (np.sqrt((x[: count // 960 * 960, 0].reshape(-1, 960) ** 2).mean(axis=1)) for x in (mine, theirs / scale))
    assert np.abs(a - b).mean() < 0.01 and np.corrcoef(a, b)[0, 1] > 0.98
    meter = Meter()
    meter.feed(np.repeat(theirs[:, :1], 2, axis=1) / scale if theirs.shape[1] == 1 else theirs / scale)
    assert meter.loudness() == pytest.approx(-16, abs=0.7)


def test_a_part_of_the_video_is_the_same_as_in_the_whole(numbered, tmp_path):
    """Also when it begins in the middle of a clip, of a transition or of a slower part."""
    from forgecut.plan.effects import transition_at

    item = probe(numbered)
    plan = EditPlan(video=(clip(item, 1, 3), clip(item, 5, 6.5, settings=ClipSettings(speed=0.5)), clip(item, 8, 9), clip(item, 9.5, 11)))
    plan = transition_at(plan, plan.video[2].id, "crossfade", long=0.8)[0]
    whole = make(plan, [item], tmp_path / "whole")
    pictures, sound, total = frames_in(whole), sound_in(whole), frames_of(Arrangement(plan), 30)[-1]
    for number, (first, last) in enumerate(((0, 20), (31, 75), (145, 170), (152, total), (total - 1, total))):
        part = make(plan, [item], tmp_path / f"part {number}", first=first, last=last)
        now = frames_in(part)
        assert len(now) == last - first
        assert np.abs(now.astype(int) - pictures[first:last]).max(axis=(1, 2)).mean() < 14, (first, last)
        heard, wanted_sound = sound_in(part)[: (last - first) * 1600], sound[first * 1600 : last * 1600]
        size = min(len(heard), len(wanted_sound))
        assert size > (last - first) * 1600 * 0.9 and abs(np.abs(heard[:size].astype(int)).mean() - np.abs(wanted_sound[:size].astype(int)).mean()) < 400
