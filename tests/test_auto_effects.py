"""Faces, the frame that follows them, automatic zooms, music, cuts on the beat, and reels."""

from pathlib import Path

import cv2
import numpy as np
import pytest

from forgecut.analysis.faces import Finder, find_faces, steady
from forgecut.analysis.result import FACE_STEP, Analysis, Face, Line, Sound, Span, Transcript, Word
from forgecut.auto.beat import beats_in, on_the_beat
from forgecut.auto.best import hook
from forgecut.auto.edit import Options, auto_edit, report
from forgecut.auto.effects import CALM, HOOK, Effect, Song, add_music, add_sounds, add_zooms, important
from forgecut.auto.reframe import REEL, follow, paths_for, window_of
from forgecut.check.problems import over_faces
from forgecut.core.ffmpeg import run_tool
from forgecut.media.probe import probe
from forgecut.plan.effects import set_path, zoom_at
from forgecut.plan.layers import path_at
from forgecut.plan.schema import Clip, Crop, Cut, CutSettings, EditPlan, Format, FramePoint, MadeBy, Track, Tracks
from forgecut.plan.timing import Arrangement, span
from forgecut.project.model import MediaItem
from forgecut.render.geometry import Shot

PHOTO = Path(__file__).with_name("face.jpg")  # from a NASA portrait, public domain
WIDE = MediaItem(id="v", path="v.mp4", size=1, modified=0, kind="video", duration=60, width=1920, height=1080, fps=30, audio_codec="aac", sample_rate=44100)
SHAPE = Format(width=1920, height=1080, fps=30)


def photo():
    return cv2.cvtColor(cv2.imread(str(PHOTO)), cv2.COLOR_BGR2RGB)


def face(x, y=0.4, size=0.1, sure=0.9):
    """`x` and `y` are its middle."""
    return Face(x=x - size / 2, y=y - size, w=size, h=size * 2, sure=sure)


def said(text, start=0.0, pace=0.4, pause=0.5):
    """Sentences with a pause between them, as the speech model gives them."""
    lines, at = [], start
    for sentence in text.split("|"):
        words = []
        for word in sentence.split():
            words.append(Word(text=" " + word, start=round(at, 3), end=round(at + pace * 0.9, 3), sure=0.9))
            at += pace
        lines.append(Line(words=tuple(words)))
        at += pause
    return Transcript(language="en", asked="auto", model="base", lines=tuple(lines))


# Finding faces


def test_a_real_face_is_found_large_and_small():
    small = cv2.resize(photo(), (90, 90), interpolation=cv2.INTER_AREA)
    wide = np.full((360, 640, 3), 90, np.uint8)
    wide[200:290, 500:590] = small
    finder = Finder()
    for _ in range(2):  # the second time it looks where it was
        ((left, top, right, bottom, sure),) = finder.look(wide)
        assert abs((left + right) / 2 - 545) < 8 and abs((top + bottom) / 2 - 238) < 12 and 25 < right - left < 50 and sure > 0.6
    ((left, top, right, bottom, _),) = Finder().look(photo())
    assert abs((left + right) / 2 - 128) < 15 and 80 < bottom - top < 120
    assert Finder().look(np.full((360, 640, 3), 90, np.uint8)) == []


def test_a_face_is_followed_through_a_video(tmp_path):
    file = tmp_path / "face é.mp4"
    graph = "color=gray:s=640x360:r=30:d=3[b];[1:v]scale=160:160[f];[b][f]overlay=x='40+t*140':y=100:shortest=1"
    run_tool("ffmpeg", ["-v", "error", "-f", "lavfi", "-i", "color=gray:s=16x16:d=3", "-loop", "1", "-i", PHOTO, "-filter_complex", graph, "-t", "3", "-pix_fmt", "yuv420p", file])
    found = find_faces(probe(file), lambda _: None)
    assert len(found) == 15 and all(len(faces) == 1 for faces in found)
    middles = [f.x + f.w / 2 for (f,) in found]
    wanted = [(40 + 80 + n * FACE_STEP * 140) / 640 for n in range(15)]
    assert np.abs(np.array(middles) - wanted).max() < 0.03


def test_blips_go_and_gaps_are_filled():
    box = (10.0, 10.0, 20.0, 20.0, 0.9)
    assert steady([[box], [], [box], [box]]) == [[box]] * 4
    assert steady([[], [], [], [box], [], [], []]) == [[]] * 7
    assert steady([[box]]) == [[box]]


# The frame


def test_a_face_that_sits_still_gets_a_frame_that_stands_still():
    faces = tuple((face(0.3 + 0.004 * (n % 3)),) for n in range(300))
    paths = paths_for(EditPlan(video=(Clip(id="a", media_id="v", start=5, end=20), Cut(id="b", media_id="v", start=20, end=22))), {"v": WIDE}, {"v": Analysis(faces=faces)}, REEL)
    assert [len(p) for p in paths.values()] == [1, 1] and paths["a"][0].x == pytest.approx(0.304, abs=0.01) and paths["a"][0].y == 0.5


def test_the_frame_follows_gently_and_jumps_with_the_scene():
    def where(second):
        return 0.25 if second < 4 else 0.25 + (second - 4) * 0.1 if second < 9 else 0.75

    faces = [(face(where(n * FACE_STEP)),) for n in range(100)] + [(face(0.3),) for _ in range(200)]
    faces[30] = faces[31] = ()  # looked away
    item = WIDE.model_copy(update={"duration": 60.0})
    window = window_of(item, Crop(), REEL)
    path = follow(item, Analysis(faces=tuple(faces), cuts=(20.0,)), Crop(), window)
    assert window == (pytest.approx(0.3164, abs=0.001), 1)
    for second in np.arange(0, 19.9, 0.1):  # the face is always well inside
        assert abs(path_at(path, second)[0] - where(second)) < window[0] * 0.3
    steps = np.diff([path_at(path, t)[0] for t in np.arange(0, 19.9, 1 / 30)]) * 30
    assert np.abs(steps).max() < 0.13 and np.abs(np.diff(steps)).max() < 0.02  # as fast as the face, without jerks
    assert path_at(path, 19.97)[0] > 0.7 and path_at(path, 19.99)[0] == pytest.approx(0.3, abs=0.01)  # the first picture of a scene shows early
    assert len(path) < 60 and [p.time for p in path] == sorted(p.time for p in path)


def test_who_is_in_the_frame():
    window = window_of(WIDE, Crop(), REEL)

    def middle(*faces, **more):
        return follow(WIDE, Analysis(faces=(faces,) * 300, **more), Crop(), window)[0].x

    assert middle(face(0.2, size=0.12), face(0.8, size=0.06)) == pytest.approx(0.2, abs=0.01)  # the larger one
    assert middle(face(0.45), face(0.6)) == pytest.approx(0.525, abs=0.01)  # both fit
    assert middle(face(0.02)) == pytest.approx(window[0] / 2, abs=0.001)  # not past the edge
    assert middle() == 0.5 and follow(WIDE, Analysis(), Crop(), window)[0].x == 0.5
    cropped = follow(WIDE, Analysis(faces=((face(0.75),),) * 300), Crop(left=0.5), window_of(WIDE, Crop(left=0.5), REEL))
    assert cropped[0].x == pytest.approx(0.5, abs=0.01)
    tall = WIDE.model_copy(update={"width": 1080, "height": 1920})
    low = follow(tall, Analysis(faces=((face(0.5, 0.7),),) * 300), Crop(), window_of(tall, Crop(), SHAPE))
    assert low[0].x == 0.5 and 0.7 < low[0].y < 0.75  # the face is a little above the middle
    assert paths_for(EditPlan(video=(Clip(media_id="v", start=0, end=5),)), {"v": tall}, {}, REEL) == {}


# Zooms and sounds

TALK = said("hi guys welcome to my video|today I will show you a secret that saves 300 dollars|you never have to pay for this again!|"
            "it is really easy and everybody can do it at home|that is the best thing about it|so follow me for more")  # fmt: skip


def talking(**more):
    return Analysis(sound=Sound(silences=(), loudness=-20, peak=-3), cuts=(), motion=(1.0,) * 240, transcript=TALK, **more)


def whole(end=30.0):
    return EditPlan(video=(Clip(id="a", media_id="v", start=0, end=end),))


def times(plan, kind="zoom"):
    order = Arrangement(plan)
    return sorted((round(s[0], 2), round(s[1], 2)) for l in plan.layers if l.type == kind and (s := span(l, order)))


def test_zooms_are_on_important_words_and_not_too_many():
    found = {"v": talking(faces=((face(0.3, 0.35),),) * 300)}
    strong = {m.word.text.strip() for m in important(Arrangement(whole()), found) if m.score >= 0.8}
    assert {"300", "secret", "never", "best"} <= strong and not strong & {"the", "you", "it", "really"}
    calm, lively = (add_zooms(whole(), {"v": WIDE}, found, SHAPE, fast) for fast in (False, True))
    for plan, gap in ((calm, CALM), (lively, 2.5)):
        starts = [a for a, _ in times(plan)]
        assert len(starts) >= 2 and all(b - a >= gap - 0.2 for a, b in zip(starts, starts[1:]))
        assert all(0.3 < b - a < 2.8 for a, b in times(plan))
    zoom = calm.layers[0]
    assert (zoom.settings.focus_x, zoom.settings.focus_y) == (pytest.approx(0.3, abs=0.01), pytest.approx(0.35, abs=0.01))
    assert zoom.made_by == MadeBy.AUTO and not zoom.locked and "important word" in zoom.reason
    assert times(lively)[0][0] < HOOK  # something happens right away
    assert add_zooms(whole(), {"v": WIDE}, found, SHAPE, True) != lively and times(add_zooms(whole(), {"v": WIDE}, found, SHAPE, True)) == times(lively)


def test_a_zoom_leaves_room_for_one_made_by_hand():
    by_hand, _ = zoom_at(whole(), 4, 2)
    plan = add_zooms(by_hand, {"v": WIDE}, {"v": talking()}, SHAPE, False)
    assert (4, 6) in times(plan) and all(abs(a - 4) >= CALM - 0.2 for a, _ in times(plan) if a != 4)


def test_without_speech_the_zoom_is_slow():
    plan = add_zooms(whole(), {"v": WIDE}, {"v": Analysis(motion=(1.0,) * 200)}, SHAPE, False)
    assert [l.settings.style for l in plan.layers] == ["push"] and add_zooms(whole(1.5), {"v": WIDE}, {}, SHAPE, False).layers == ()


def test_sounds_go_with_zooms_and_music_with_the_whole_video():
    plan = add_zooms(whole(), {"v": WIDE}, {"v": talking()}, SHAPE, True)
    zooms = times(plan)
    plan = add_sounds(plan, (Effect("pop", 0.3, "pop"), Effect("hit", 5, "hit")))
    sounds = times(plan, "sound")
    assert sounds and {a for a, _ in sounds} <= {a for a, _ in zooms} and all(b[0] - a[0] >= CALM - 0.01 for a, b in zip(sounds, sounds[1:]))
    assert all(l.settings.volume < 0.5 for l in plan.layers if l.type == "sound") and add_sounds(whole(), (Effect("pop", 1),)) == whole()
    plan = add_music(whole(), Song("song", 12, begin=2, beats=(2, 4, 6, 8, 10)))
    music = [l for l in plan.layers if l.type == "music"]
    assert times(plan, "music") == [(0, 10), (9.5, 19.5), (19, 29), (28.5, 30)] and {l.settings.source_start for l in music} == {2}
    assert beats_in(Song("song", 12, begin=2, beats=(2, 4, 6)), 12) == [0, 2, 4, 9.5, 11.5]


# On the beat


def test_cuts_move_to_the_beat_but_never_into_a_word():
    words = Transcript(language="en", asked="auto", model="x", lines=(Line(words=(
        Word(text=" a", start=0.2, end=1.8, sure=1), Word(text=" b", start=4.2, end=5.9, sure=1), Word(text=" c", start=8.1, end=9, sure=1))),))  # fmt: skip
    known = {"v": Analysis(transcript=words)}

    def cut(a, b, **more):
        return Cut(media_id="v", start=a, end=b, made_by=MadeBy.AUTO, reason=f"Removed {b - a:.1f} s of silence", settings=CutSettings(kind="silence"), **more)

    video = (Clip(media_id="v", start=0, end=1.9), cut(1.9, 4.1), Clip(media_id="v", start=4.1, end=6), cut(6, 8), Clip(media_id="v", start=8, end=10))
    first, gap, second, *_ = on_the_beat(video, [2.1, 4.2], known)
    assert first.end == gap.start == pytest.approx(2.1) and gap.reason == "Removed 2.0 s of silence" and second.end == pytest.approx(6.2)
    assert on_the_beat(video, [1.7], known) == video  # it would cut into "a"
    assert on_the_beat(video, [2.5], known) == video  # too far
    held = (video[0], video[1].model_copy(update={"locked": True}), *video[2:4], video[4])
    assert on_the_beat(held, [2.1], known)[0] == held[0]
    assert on_the_beat(video, [2.4], {})[0].end == pytest.approx(2.4)  # without speech it may move more
    assert on_the_beat(video, [], known) == video


# Everything together


def test_a_reel(app):  # noqa: F811
    faces = tuple((face(0.25, 0.4, 0.12),) for _ in range(300))
    found = {"v": talking(faces=faces, beats=())}
    beats = tuple(np.arange(0, 40, 0.5).tolist())
    options = Options(shape="reel", zooms=True, cleanup=True, music=Song("song", 40, beats=beats), effects=(Effect("pop", 0.4, "pop"),), style="bold_reel")
    plan = auto_edit(whole(24), {"v": WIDE}, found, options, lambda *_: True)
    assert plan.format == REEL and Arrangement(plan).clips[0].edit.start > 2.5  # without "hi guys welcome to my video"
    assert plan.video[0].type == "cut" and plan.video[0].reason == "Starts with something stronger"
    kinds = [l.type for l in plan.layers]
    assert {"reframe", "zoom", "caption", "sound", "music", "cleanup"} == set(kinds) and kinds.count("reframe") == len(plan.video) and kinds.count("cleanup") == 1
    assert times(plan)[0][0] < HOOK and all(l.made_by == MadeBy.AUTO and not l.locked and l.agent for l in plan.layers)
    clip = Arrangement(plan).clips[0]
    shot = Shot.of(WIDE, clip.settings, REEL, [l for l in plan.layers if l.clip_id == clip.id and l.type == "reframe"])
    assert abs(shot.seen(0.25, 0.4, clip.edit.start + 1)[0] / 1080 - 0.5) < 0.05  # the face is in the middle
    told = report(plan, {"v": WIDE})
    assert told.zooms and told.sounds and told.music
    again = auto_edit(plan, {"v": WIDE}, found, options, lambda *_: True)  # nothing piles up
    assert sorted(kinds) == sorted(l.type for l in again.layers) and Arrangement(again).length == pytest.approx(Arrangement(plan).length)


def test_auto_edit_keeps_what_was_made_by_hand(app):  # noqa: F811
    found = {"v": talking(faces=((face(0.25),),) * 300)}
    plan = auto_edit(whole(24), {"v": WIDE}, found, Options(shape="reel"), lambda *_: True)
    clip = Arrangement(plan).clips[-1]
    plan = set_path(plan, clip.id, (FramePoint(time=clip.edit.start, x=0.8, y=0.5),))
    plan, zoom = zoom_at(plan, clip.at + 0.2, 1)
    again = auto_edit(plan, {"v": WIDE}, found, Options(shape="reel", zooms=True), lambda *_: True)
    assert any(l.id == zoom for l in again.layers)
    assert any(l.type == "reframe" and l.locked and l.settings.path[0].x == 0.8 for l in again.layers)
    held = plan.changed(tracks=Tracks(effects=Track(locked=True), music=Track(locked=True), sounds=Track(locked=True), voice=Track(locked=True)))
    same = auto_edit(held, {"v": WIDE}, found, Options(zooms=True, cleanup=True, music=Song("s", 9), effects=(Effect("e", 1),), cut=False), lambda *_: True)
    assert [l for l in same.layers if l.type != "caption"] == [l for l in held.layers if l.type != "caption"]
    fresh = auto_edit(plan, {"v": WIDE}, found, Options(keep_manual=False), lambda *_: True)
    assert fresh.format is None and {l.type for l in fresh.layers} == {"caption"}


def test_subtitles_leave_faces_free(app):  # noqa: F811
    from forgecut.captions.layout import fits

    found = {"v": talking(faces=((face(0.5, 0.86, 0.1),),) * 300)}
    plan = auto_edit(whole(24), {"v": WIDE}, found, Options(style="simple", cut=False), fits)
    assert not over_faces(plan, {"v": WIDE}, found, SHAPE) and len({l.settings.y for l in plan.layers}) == 1 and not any(l.locked for l in plan.layers)
    free = auto_edit(whole(24), {"v": WIDE}, {"v": talking(faces=((face(0.5, 0.3),),) * 300)}, Options(style="simple", cut=False), fits)
    assert {l.settings.y for l in free.layers} == {0.89}


def test_only_a_weak_start_is_skipped():
    assert hook(talking(), 0, 30) == pytest.approx(2.75, abs=0.1)
    assert hook(Analysis(transcript=said("stop doing this|hello my friends|this is the secret of 2 things")), 0, 30) is None
    assert hook(Analysis(transcript=said("hello there|okay then|bye")), 0, 30) is None and hook(Analysis(), 0, 30) is None
