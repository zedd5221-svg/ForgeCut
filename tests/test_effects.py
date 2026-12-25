"""Zooms, framing, music, sound effects: where they are, and how they follow the clips."""

import random

import pytest

from forgecut.plan.edits import bring_back, delete, duplicate, gaps, move, remove_parts, restore, split, trim
from forgecut.plan.effects import (
    cleanup_of, frame_at, frame_of, move_frame, music_at, place, set_cleanup, set_layers, set_path, sound_at, with_shape, zoom_at,
)
from forgecut.plan.layers import path_at, path_between
from forgecut.plan.schema import Clip, ClipSettings, EditPlan, Format, FramePoint, Zoom
from forgecut.plan.timing import Arrangement, plays, span
from forgecut.render.picture import layers_by_clip

REEL = Format(width=1080, height=1920, fps=30)


def way(*points):
    return tuple(FramePoint(time=t, x=x, y=0.5) for t, x in points)


@pytest.fixture
def plan():
    return EditPlan(video=(Clip(id="a", media_id="m", start=0, end=10), Clip(id="b", media_id="n", start=2, end=8, settings=ClipSettings(speed=2))))


def where(plan, layer_id):
    return span(next(l for l in plan.layers if l.id == layer_id), Arrangement(plan))


def test_where_layers_are_in_the_finished_video(plan):
    plan, zoom = zoom_at(plan, 10.5, 1)
    plan, sound = sound_at(plan, "s", 11, 3)
    plan, music = music_at(plan, "t", 1, 200)
    assert where(plan, zoom) == pytest.approx((10.5, 11.5)) and where(plan, music) == (1, 13)  # music stops with the video
    assert where(plan, sound) == pytest.approx((11, 13))  # a sound keeps its own speed, and goes on until the end
    assert next(l for l in plan.layers if l.id == zoom).end == 5  # in the file, which plays twice as fast
    plan = trim(plan, "b", 2, 3.5, 60)
    assert where(plan, zoom) is None and where(plan, sound) is None and where(plan, music) == (1, 10.75)
    plan = restore(plan, [e.id for e in plan.video if not plays(e)])
    assert where(plan, zoom) == pytest.approx((10.5, 11.5)) and where(plan, sound) == pytest.approx((11, 13))


def test_a_zoom_goes_on_over_a_split(plan):
    plan, zoom = zoom_at(plan, 3, 2)
    two = split(plan, "a", 4)
    assert where(two, zoom) == pytest.approx((3, 5))
    owned = layers_by_clip(Arrangement(two))
    assert all([l.id for l in owned[clip.id]] == [zoom] for clip in Arrangement(two).clips[:2]) and not owned["b"]


def test_moving_and_stretching(plan):
    plan, zoom = zoom_at(plan, 3, 2)
    assert where(place(plan, zoom, 5, 7), zoom) == pytest.approx((5, 7))
    assert where(place(plan, zoom, 9.5, 11.5), zoom) == pytest.approx((10.5 - 0.5, 12)) or where(place(plan, zoom, 9.5, 11.5), zoom)[0] >= 8  # stays in one clip
    assert where(place(plan, zoom, 3, 30), zoom) == pytest.approx((3, 10))
    assert where(place(plan, zoom, 4.95, 5), zoom)[1] - where(place(plan, zoom, 4.95, 5), zoom)[0] >= 0.19
    plan, music = music_at(plan, "t", 0, 100)
    later = place(plan, music, 2, 13, 100)
    assert where(later, music) == (2, 13) and later.layers[-1].settings.source_start == 2  # like the edge of a clip
    moved = place(later, music, 0, 11, 100)
    assert where(moved, music) == (0, 13) and moved.layers[-1].settings.source_start == 2  # as a whole
    assert where(place(moved, music, 0, 5, 100), music) == (0, 5)
    plan, sound = sound_at(plan, "s", 1, 0.5)
    there = place(plan, sound, 12, 12.5)
    assert there.layers[-1].clip_id == "b" and where(there, sound) == pytest.approx((12, 12.5))


def test_zooms_do_not_overlap(plan):
    plan, first = zoom_at(plan, 3, 2)
    assert zoom_at(plan, 3.5, 2) is None
    plan, second = zoom_at(plan, 2, 2)
    assert where(plan, second) == pytest.approx((2, 3)) and where(plan, first)[0] == pytest.approx(3)
    end, last = zoom_at(plan, 9.9, 1.6)
    assert where(end, last) == pytest.approx((8.4, 10))


def test_settings_only_where_they_exist(plan):
    plan, zoom = zoom_at(plan, 3, 2, made_by="auto", locked=False)
    plan, music = music_at(plan, "t", 0, 100)
    new = set_layers(plan, [zoom, music], {"strength": 1.5, "volume": 0.1})
    assert new.layers[0].settings.strength == 1.5 and new.layers[1].settings.volume == 0.1
    assert new.layers[0].made_by == "manual" and new.layers[0].locked
    assert set_layers(plan, [zoom], {"strength": 1.2}).layers == plan.layers
    with pytest.raises(ValueError):
        set_layers(plan, [zoom], {"strength": 9})


def test_there_is_one_cleanup(plan):
    assert cleanup_of(plan) is None
    one, first = set_cleanup(plan, {"noise": 0.3})
    two, second = set_cleanup(one, {"loudness": None})
    assert first == second and cleanup_of(two).settings.noise == 0.3 and cleanup_of(two).settings.loudness is None
    assert where(two, first) == (0, 13)


def test_framing(plan):
    tall = with_shape(plan, REEL, {"a": way((0, 0.2), (10, 0.8)), "b": way((0, 0.4))}, made_by="auto")
    assert tall.format == REEL and frame_at(tall, "a", 5) == pytest.approx((0.5, 0.5))
    mine = move_frame(tall, "a", 5, 0.9, 0.5)
    assert frame_at(mine, "a", 5) == (0.9, 0.5) and frame_at(mine, "a", 3) == pytest.approx((0.38, 0.5)) and frame_at(mine, "a", 9) == pytest.approx((0.74, 0.5))
    assert frame_of(mine, "a").locked and frame_of(mine, "a").made_by == "manual"
    still = move_frame(tall, "b", 5, 0.7, 2)
    assert frame_at(still, "b", 2) == frame_at(still, "b", 8) == (0.7, 1)
    again = with_shape(mine, REEL, {"a": way((0, 0.1)), "b": way((0, 0.1))}, made_by="auto")
    assert frame_at(again, "a", 5) == (0.9, 0.5) and frame_at(again, "b", 5) == (0.1, 0.5)  # by hand stays
    back = with_shape(again, None, {})
    assert back.format is None and not back.layers


def test_framing_is_divided_and_comes_together_again(plan):
    path = way((0, 0.2), (4, 0.6), (4.001, 0.1), (10, 0.9))
    tall = with_shape(plan, REEL, {"a": path})
    cut = remove_parts(tall, [("a", 3, 6)], "x")
    assert len([l for l in cut.layers if l.type == "reframe"]) == 3
    whole = bring_back(cut, [(e.id, e.start, e.end) for e in cut.video if e.type == "cut"])
    frames = [l for l in whole.layers if l.type == "reframe"]
    assert len(frames) == 1
    for moment in (0, 1.7, 3, 3.9, 4.01, 6, 8.2, 10):
        assert frame_at(whole, frames[0].clip_id, moment) == pytest.approx(path_at(path, moment), abs=1e-6)
    assert path_between(way((0, 0.3), (9, 0.3)), 2, 4) == way((2, 0.3))


def test_random_work_keeps_every_effect_at_its_moment(plan):
    """Whatever the user does with the clips: a zoom, sound or frame stays with its part of the file."""
    path = way((0, 0.1), (3, 0.9), (3.01, 0.4), (7, 0.2), (10, 0.7))
    for seed in range(60):
        dice = random.Random(seed)
        now = with_shape(plan, REEL, {"a": path, "b": way((0, 0.5))})
        for at in (0.5, 4, 7.5):
            now, _ = zoom_at(now, at, 1)
            now, _ = sound_at(now, "s", at, 0.4)
        moments = {(l.type, round(l.start, 6)) for l in now.layers if l.type in ("zoom", "sound")}
        for _ in range(25):
            clips = [c for c in Arrangement(now).clips]
            clip = dice.choice(clips)
            a, b = sorted(dice.uniform(clip.edit.start, clip.edit.end) for _ in range(2))
            what = dice.randrange(7)
            if what == 0:
                now = split(now, clip.id, a)
            elif what == 1 and b - a > 0.3:
                now = remove_parts(now, [(clip.id, a, b)], "x")
            elif what == 2:
                now = trim(now, clip.id, a, b, 10)
            elif what == 3 and len(clips) > 2:
                now = delete(now, [clip.id])
            elif what == 4:
                now = move(now, [clip.id], dice.randrange(len(clips)))
            elif what == 5 and gaps(now):
                now = restore(now, dice.choice(gaps(now)).ids)
            elif what == 6 and gaps(now):
                gap = dice.choice(gaps(now))
                cut = next(e for e in now.video if e.id == gap.ids[0])
                now = bring_back(now, [(cut.id, cut.start, (cut.start + cut.end) / 2)])
            owners = {e.id: e for e in now.video}
            assert {(l.type, round(l.start, 6)) for l in now.layers if l.type in ("zoom", "sound")} == moments
            for layer in now.layers:
                owner = owners[layer.clip_id]
                moment = layer.start if layer.type == "sound" else (layer.start + layer.end) / 2
                assert layer.type == "reframe" or owner.start - 0.06 <= moment <= owner.end + 0.06
            for edit in now.video:
                if edit.media_id == "m":
                    frames = [l for l in now.layers if l.type == "reframe" and l.clip_id == edit.id]
                    assert len(frames) == 1
                    for part in (0.02, 0.5, 0.98):
                        moment = edit.start + (edit.end - edit.start) * part
                        if frames[0].start <= moment <= frames[0].end:
                            assert path_at(frames[0].settings.path, moment) == pytest.approx(path_at(path, moment), abs=1e-5)


def test_a_copy_has_its_own_effects(plan):
    plan, zoom = zoom_at(with_shape(plan, REEL, {"a": way((0, 0.2))}), 3, 1)
    two, new = duplicate(plan, ["a"])
    mine = [l for l in two.layers if l.clip_id == new[0]]
    assert {l.type for l in mine} == {"zoom", "reframe"} and zoom not in [l.id for l in mine]
    assert isinstance(next(l for l in mine if l.type == "zoom"), Zoom)
    assert frame_at(set_path(two, new[0], way((0, 0.9))), "a", 1) == (0.2, 0.5)
