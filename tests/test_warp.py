"""Curves, time remap, frame generation and motion blur: the numbers, the preview, the export and the sound."""

import math

import cv2
import numpy as np
import pytest

from forgecut.core.ffmpeg import run_tool
from forgecut.media.probe import probe
from forgecut.plan import curves
from forgecut.plan.edits import split
from forgecut.plan.schema import Clip, ClipSettings, Curve, EditPlan, Format, Mark
from forgecut.plan.timing import Arrangement, frames_of, mark_out, mark_time, source_time
from forgecut.playback.pictures import Pictures, Scene
from forgecut.render.look import Flows, Look, yuv_planes
from forgecut.render.motion import Between, small, since, smeared
from forgecut.render.picture import parts_of
from forgecut.render.sound import RATE, Mixer
from forgecut.render.stretch import Stretcher
from forgecut.render.worker import _clip_frames

SHAPE = Format(width=320, height=180, fps=30)


def speeds(*marks: tuple[float, float], **more) -> ClipSettings:
    return ClipSettings(curves=(Curve(name="speed", marks=tuple(Mark(at=a, value=v) for a, v in marks)),), **more)


@pytest.fixture(scope="module")
def ball(tmp_path_factory):
    """A white ball that goes 4 pixels to the right in every picture, over a pattern."""
    file = tmp_path_factory.mktemp("warp") / "ball.mp4"
    ground = np.random.default_rng(3).integers(60, 120, (18, 32), np.uint8)
    ground = cv2.resize(ground, (320, 180), interpolation=cv2.INTER_CUBIC)
    pictures = []
    for n in range(60):
        p = ground.copy()
        cv2.circle(p, (round((30 + 4 * n) * 16), 90 * 16), 20 * 16, 255, -1, cv2.LINE_AA, 4)
        pictures.append(p)
    raw = file.with_suffix(".raw")
    raw.write_bytes(np.stack(pictures).tobytes())
    run_tool("ffmpeg", ["-v", "error", "-y", "-f", "rawvideo", "-pix_fmt", "gray", "-s", "320x180", "-r", "30", "-i", raw,
                          "-c:v", "libx264", "-qp", "8", "-pix_fmt", "yuv420p", "-colorspace", "bt709", "-color_range", "tv", file])  # fmt: skip
    return probe(file)


def where(picture: np.ndarray) -> float:
    """The middle of the ball."""
    light = picture[..., :3].mean(axis=2) if picture.ndim == 3 else picture.astype(float)
    bright = np.clip(light - 170, 0, None)
    return float((bright.sum(axis=0) * np.arange(light.shape[1])).sum() / bright.sum())


def shown(plan: EditPlan, item, numbers=None) -> list[np.ndarray]:
    scene, pictures = Scene(plan, {item.id: item}), Pictures()
    try:
        out = []
        for n in numbers if numbers is not None else range(scene.frames):
            image = pictures.make(scene, n, 320, 180)
            out.append(np.frombuffer(image.constBits(), np.uint8).reshape(180, 320, 4).copy())
        return out
    finally:
        pictures.close()


def exported(plan: EditPlan, item, folder) -> list[np.ndarray]:
    """The light of every picture of the export."""
    frames = _clip_frames(parts_of(Arrangement(plan), {item.id: item}, SHAPE), SHAPE, folder)
    return [yuv_planes(np.frombuffer(f, np.uint8), 320, 180)[0].copy() for f in frames]


def plan_of(item, settings: ClipSettings, start=0.0, end=2.0) -> EditPlan:
    return EditPlan(format=SHAPE, video=(Clip(id="a", start=start, end=end, media_id=item.id, settings=settings),))


# The numbers


def test_a_clip_is_as_long_as_its_speeds_say():
    straight = Curve(name="speed", marks=(Mark(at=1, value=1, bend=curves.STRAIGHT), Mark(at=3, value=2, bend=curves.STRAIGHT)))
    clip = Arrangement(EditPlan(video=(Clip(id="a", start=0, end=4, media_id="m", settings=ClipSettings(curves=(straight,))),))).clips[0]
    assert clip.length == pytest.approx(1 + 2 * math.log(2) + 0.5, abs=1e-4)
    assert clip.speed_at(0.2) == 1 and clip.speed_at(2) == pytest.approx(1.5) and clip.speed_at(3.9) == 2
    for source in np.linspace(0, 4, 50):
        assert clip.to_source(clip.to_out(source)) == pytest.approx(source, abs=1e-9)
    many = np.linspace(0, clip.length, 40)
    assert np.allclose(clip.to_source(many), [clip.to_source(float(t)) for t in many])


def test_the_same_speed_everywhere_is_a_normal_speed():
    a = Arrangement(EditPlan(video=(Clip(id="a", start=1, end=5, media_id="m", settings=speeds((1, 2), (4, 2))),))).clips[0]
    b = Arrangement(EditPlan(video=(Clip(id="a", start=1, end=5, media_id="m", settings=ClipSettings(speed=2)),))).clips[0]
    assert a.length == pytest.approx(b.length) and a.to_source(1.3) == pytest.approx(b.to_source(1.3))


def test_marks_stay_on_their_moment_when_a_clip_is_split_trimmed_or_moved():
    plan = EditPlan(video=(Clip(id="a", start=0, end=6, media_id="m", settings=speeds((1, 1), (3, 0.3), (5, 2))), Clip(id="b", start=0, end=2, media_id="n")))
    before = Arrangement(plan)
    parts = split(plan, "a", 3.0)
    after = Arrangement(parts)
    assert after.length == pytest.approx(before.length)
    for source in (0.5, 1.5, 2.5, 3.5, 5.5):
        assert after.find("m", source) == pytest.approx(before.find("m", source), abs=1e-9)
    first = parts.video[0]
    assert mark_out(first, after, 2.0) == pytest.approx(after.find("m", 2.0))
    assert mark_time(first, after, after.find("m", 0.7)) == pytest.approx(0.7)


def test_putting_moving_and_dropping_marks():
    s = curves.put_mark(ClipSettings(), "scale", 1.0, 1.0)
    s = curves.put_mark(s, "scale", 2.0, 3.0)
    assert curves.value_of(s, "scale", 0) == 1 and curves.value_of(s, "scale", 9) == 3 and 1 < curves.value_of(s, "scale", 1.5) < 3
    s = curves.put_mark(s, "scale", 1.004, 0.5)  # the same place: no new one
    assert [m.value for m in curves.curve_of(s, "scale").marks] == [0.5, 3]
    assert curves.settled(s, 5).scale == 3 and not curves.settled(s, 5).curves
    s = curves.drop_mark(curves.drop_mark(s, "scale", 0), "scale", 0)
    assert s.scale == 3 and not s.curves
    assert curves.with_marks(s, "scale", (Mark(at=0, value=999),)).curves[0].marks[0].value <= curves.limits(ClipSettings, "scale")[1]


def test_a_ready_made_bend_can_go_too_far_but_never_out_of_its_limits():
    curve = Curve(name="opacity", marks=(Mark(at=0, value=0, bend=curves.BENDS["over"][1]), Mark(at=1, value=1)))
    assert curves.values_at(curve, np.linspace(0, 1, 60)).max() > 1.02
    from forgecut.plan.schema import EffectSettings

    s = EffectSettings(curves=(curve,))
    assert max(curves.value_of(s, "opacity", t) for t in np.linspace(0, 1, 60)) == 1


# The pictures


@pytest.mark.parametrize("between", ["none", "mix", "make"])
def test_the_preview_shows_a_remapped_clip_like_the_export(ball, tmp_path, between):
    plan = plan_of(ball, speeds((0.2, 1.5), (0.8, 0.25), (1.2, 0.25), (1.7, 2), between=between), 0.1, 1.9)
    export, preview = exported(plan, ball, tmp_path), shown(plan, ball)
    assert len(export) == len(preview) == frames_of(Arrangement(plan), 30)[-1]
    light = [cv2.cvtColor(p, cv2.COLOR_BGRA2GRAY).astype(float) for p in preview]
    apart = [np.abs(np.clip((e.astype(float) - 16) * 255 / 219, 0, 255) - p).mean() for e, p in zip(export, light)]
    assert max(apart) < 3, apart
    assert max(abs(where(e) - where(p)) for e, p in zip(export, preview)) < 0.8


def test_generated_pictures_move_evenly_where_repeated_ones_jump(ball):
    path = lambda between: np.diff([where(p) for p in shown(plan_of(ball, ClipSettings(speed=0.25, between=between), 0.4, 1.4), ball)])  # noqa: E731
    jumps, even = path("none"), path("make")
    assert jumps.max() > 3 and np.sort(jumps)[len(jumps) // 2] == pytest.approx(0, abs=0.1)
    assert even.max() < 1.8 and np.median(even) == pytest.approx(1, abs=0.15)


def test_nothing_is_made_when_there_are_enough_pictures(ball):
    plain, made = (shown(plan_of(ball, ClipSettings(between=between)), ball) for between in ("none", "make"))
    assert all(np.array_equal(a, b) for a, b in zip(plain, made))


def test_nothing_goes_from_one_scene_to_the_next():
    a, b = (cv2.resize(np.random.default_rng(n).integers(0, 255, (9, 16), np.uint8), (320, 180), interpolation=cv2.INTER_CUBIC) for n in (1, 2))
    assert Between(small([a]), small([b])).cut and since(small([a]), small([b])) is None
    assert not Between(small([a]), small([np.roll(a, 6, 1)])).cut


def test_only_what_moves_is_blurred(ball):
    still, blurred = (shown(plan_of(ball, ClipSettings(motion_blur=much)), ball, [20, 21])[1] for much in (0, 1))
    change = np.abs(still.astype(int) - blurred)[..., :3].mean(axis=2)
    x = 30 + 4 * 21
    assert change[:, x - 32 : x + 32].mean() > 4 * change[:, x + 60 :].mean() and change[:, x + 60 :].mean() < 0.6


def test_motion_blur_is_the_same_when_a_frame_is_shown_alone(ball):
    plan = plan_of(ball, speeds((0.2, 1), (1, 0.4), motion_blur=0.8, between="make"))
    played, alone = shown(plan, ball, range(20)), shown(plan, ball, [19])
    assert np.abs(played[19].astype(int) - alone[0]).max() <= 1


def test_the_first_picture_of_a_clip_has_no_movement_from_the_one_before(ball):
    plan = EditPlan(format=SHAPE, video=tuple(Clip(id=i, start=s, end=s + 0.5, media_id=ball.id, settings=ClipSettings(motion_blur=1)) for i, s in (("a", 0), ("b", 1), ("c", 1.5))))
    look = Look(Arrangement(plan), SHAPE, {ball.id: ball}.get)
    assert look.before(0, 0) is None and look.before(5, 0) == 0 and look.before(15, 1) is None
    assert look.before(30, 2) == 1  # it was only split there
    flows, p = Flows(look), [np.zeros((180, 320), np.uint8)]
    assert flows.next(0, [(0, p)]) == [None, None] and flows.next(1, [(0, p)])[0] is not None and flows.next(15, [(1, p)])[0] is None


# The sound


def test_the_sound_of_a_remapped_clip_stays_with_the_picture():
    """A click every half second has to come when the picture of that moment comes."""
    sound = np.zeros((RATE * 6, 2), np.int16)
    clicks = np.arange(0.5, 6, 0.5)
    for c in clicks:
        at = round(c * RATE)
        sound[at : at + 1500] = (np.sin(np.arange(1500) * 0.35) * 20000).astype(np.int16)[:, None]
    plan = EditPlan(video=(Clip(id="a", start=0, end=6, media_id="m", settings=speeds((1, 1), (2.5, 0.5), (4, 0.5), (5, 2.2))),))
    order = Arrangement(plan)
    mixer = Mixer(order, {"m": sound})
    out = mixer.read(0, mixer.length)
    loud = np.abs(out).max(axis=1)
    assert mixer.length == pytest.approx(order.length * RATE, abs=RATE / 25)
    for c in clicks:
        at = order.clips[0].to_out(c)
        a, b = max(0, round((at - 0.05) * RATE)), round((at + 0.06) * RATE)
        assert loud[a:b].max() > 0.15 * loud.max(), f"no click at {c}"


def test_a_volume_with_marks_goes_up_and_down():
    sound = np.full((RATE * 4, 2), 8000, np.int16)
    s = ClipSettings(curves=(Curve(name="volume", marks=(Mark(at=1, value=0, bend=curves.STRAIGHT), Mark(at=3, value=1))),))
    mixer = Mixer(Arrangement(EditPlan(video=(Clip(id="a", start=0, end=4, media_id="m", settings=s),))), {"m": sound})
    out = np.abs(mixer.read(0, mixer.length)[:, 0])
    assert out[RATE // 2] == 0 and out[RATE * 2] == pytest.approx(out[int(RATE * 3.5)] / 2, rel=0.05)


def test_read_in_pieces_a_stretched_sound_is_the_same():
    tone = (np.sin(np.arange(RATE * 4) * 0.05) * 9000).astype(np.int16)
    place = lambda at: RATE * 0.5 + at * 0.8 + 4000 * np.sin(at / 40000)  # noqa: E731
    whole = Stretcher(np.stack([tone, tone], 1), place).read(0, 90_000)
    pieces = np.concatenate([Stretcher(np.stack([tone, tone], 1), place).read(a, a + 9000) for a in range(0, 90_000, 9000)])
    assert np.array_equal(whole, pieces)


def test_a_movement_blurs_along_its_way():
    p = np.zeros((180, 320), np.uint8)
    p[:, 150:170] = 255
    way = np.zeros((*small([p]).shape, 2), np.float32)
    way[..., 0] = 30
    out = smeared([p], way, 1.0)[0]
    assert out[90, 148] > 20 and smeared([p], way, 0)[0] is p and smeared([p], way * 0.001, 1.0)[0] is p


def test_moving_a_clip_takes_its_speeds_along(ball):
    plan = EditPlan(video=(Clip(id="a", start=0, end=2, media_id="m", settings=speeds((0.5, 1), (1.5, 0.5))), Clip(id="b", start=0, end=1, media_id="m")))
    assert Arrangement(plan).length == pytest.approx(Arrangement(EditPlan(video=plan.video[::-1])).length)
    assert source_time(Arrangement(plan).clips[0], 0, 30) == pytest.approx(0, abs=1e-3)
