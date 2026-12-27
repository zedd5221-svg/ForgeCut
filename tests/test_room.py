"""Nulls and the camera: what follows what, where it is seen, and the same in the preview and in the export."""

import numpy as np
import pytest

from forgecut.fx import KINDS as EFFECTS
from forgecut.live.steps import find_steps, same_edit
from forgecut.media.probe import probe
from forgecut.plan import cameras, effects
from forgecut.plan.edits import copied, paste, split, trim
from forgecut.plan.pieces import put, take
from forgecut.plan.schema import Camera, Clip, Curve, EditPlan, Effect, Follow, Format, Mark, Null, Overlay, Track, Tracks
from forgecut.plan.timing import Arrangement, span
from forgecut.render.room import Room, in_pixels, warped

from .test_look import shown
from .test_render import frames_in, make, numbered  # noqa: F401

pytestmark = pytest.mark.usefixtures("app")
WIDE = Format(width=640, height=360, fps=30)
CLIP = Clip(id="clip", media_id="m", start=2, end=8)


def way(name, *points):
    return Curve(name=name, marks=tuple(Mark(at=a, value=v) for a, v in points))


def over(name="over", **more):
    settings = {"x": 0.3, "y": 0.4, "size": 0.3, "turn": 0} | more.pop("settings", {})
    return Overlay(id=name, clip_id="clip", start=2, end=8, settings=settings, **more)


def null(name="null", **settings):
    return Null(id=name, clip_id="clip", start=2, end=8, settings=settings, **({"follows": settings.pop("follows")} if "follows" in settings else {}))


def camera(**settings):
    return Camera(id="camera", clip_id="clip", start=2, end=8, settings={"trail": 0} | settings)


def plan_of(*layers, clip=CLIP, **more):
    return EditPlan(video=(clip,), layers=layers, **more)


def room(*layers, **more):
    return Room(Arrangement(plan_of(*layers, **more)), WIDE)


def spot(where, layer, moment, x=None, y=None):
    seen = where.layer(layer, moment)
    x, y = layer.settings.x if x is None else x, layer.settings.y if y is None else y
    return seen.spot(x, y, WIDE) if seen else (x, y)


def near(*there):
    return pytest.approx(there, abs=1e-4)


# What follows what


def test_nothing_changes_without_a_null_and_a_camera():
    a = over()
    there = room(a, null())
    assert there.empty and there.layer(a, 1) is None and there.video(1) is None and there.point(a, 1, 0.2, 0.3) == (0.2, 0.3)
    calm = room(a, camera(behind=0))
    assert not calm.empty and calm.layer(a, 1) is None and calm.video(1) is None  # a camera that stands at its usual place
    far = room(a, camera())
    assert far.video(1) is None  # the video is farther away, and keeps its size


def test_a_layer_moves_grows_and_turns_around_its_null():
    tie = Follow(id="null", x=0.5, y=0.5)
    a = over(follows=tie)
    assert spot(room(a, null()), a, 1) == near(0.3, 0.4)
    assert spot(room(a, null(x=0.6, y=0.4)), a, 1) == near(0.4, 0.3)
    assert spot(room(a, null(size=2)), a, 1) == near(0.1, 0.3)
    x, y = spot(room(a, null(turn=90)), a, 1)  # to the right becomes down
    assert (x, y) == near(0.5 + 0.1 * 9 / 16, 0.5 - 0.2 * 16 / 9)
    assert room(a, null(size=2)).layer(a, 1).grown(0.3, 0.4, WIDE) == pytest.approx(2, abs=1e-3)
    moved = null(curves=(way("x", (0, 0.5), (2, 0.9)),))
    assert spot(room(a, moved), a, 0)[0] < spot(room(a, moved), a, 1)[0] < spot(room(a, moved), a, 2)[0] == pytest.approx(0.7)


def test_nothing_jumps_when_a_layer_begins_to_follow():
    a, above = over(), null("above", x=0.2, y=0.7, turn=30, size=1.4, tilt_y=20, curves=(way("turn", (0, 0), (6, 200)),))
    mine = null(x=0.7, y=0.2, turn=-15, size=0.7, tilt_x=25, depth=0.3, wiggle=0.6).model_copy(update={"follows": Follow(id="above")})
    for moment in (0.5, 2.2, 5.5):
        there = room(a, mine, above)
        tied = a.model_copy(update={"follows": there.tie("null", moment)})
        with_it = room(tied, mine, above)
        for x, y in ((0.3, 0.4), (0.9, 0.1)):
            assert spot(with_it, tied, moment, x, y) == near(x, y)
        assert spot(with_it, tied, moment + 0.4) != near(0.3, 0.4)


def test_a_layer_stays_where_it_is_when_it_is_let_go():
    tie = Follow(id="null")
    turned = null(x=0.6, y=0.3, turn=25, size=1.5, depth=0.4, tilt_y=15)
    a = over(follows=tie, settings={"turn": 10})
    before = room(a, turned)
    free = a.model_copy(update={"follows": None, "settings": a.settings.model_copy(update=before.let_go(a, 1))})
    after = room(free, turned)
    assert free.settings.size == pytest.approx(0.45) and free.settings.turn == pytest.approx(35, abs=0.1)
    assert spot(after, free, 1) == pytest.approx(spot(before, a, 1), abs=1e-3)
    moving = over(follows=tie, settings={"curves": (way("x", (0, 0.1), (1, 0.5)),)})
    assert room(moving, turned).let_go(moving, 1) == {}  # it goes back to its own way


def test_nulls_in_a_circle_or_gone_never_break_anything():
    one, two = null("one").model_copy(update={"follows": Follow(id="two")}), null("two", x=0.7).model_copy(update={"follows": Follow(id="one")})
    a = over(follows=Follow(id="one"))
    assert all(np.isfinite(spot(room(a, one, two), a, 1)))
    plan = plan_of(a, one.model_copy(update={"follows": None}), two)
    assert effects.would_circle(plan, "one", "two") and effects.follow(plan, ["one"], Follow(id="two")) == plan
    for gone in (room(a), room(a, one.model_copy(update={"enabled": False})), room(a, null("one", x=0.9), tracks=Tracks(room=Track(hidden=True)))):
        assert gone.layer(a, 1) is None and gone.empty


# The camera


def test_what_is_near_moves_more_than_what_is_far():
    close, flat, far = over("a", settings={"depth": -0.8}), over("b"), over("c", settings={"depth": 2})
    there = room(close, flat, far, camera(x=0.7))
    moved = [0.3 - spot(there, layer, 1)[0] - (0.3 - spot(room(layer), layer, 1)[0]) for layer in (close, flat, far)]
    assert moved[0] > moved[1] == pytest.approx(0.2, abs=1e-4) and moved[1] > moved[2] > 0
    video = 0.5 - there.video(1).spot(0.5, 0.5, WIDE)[0]
    assert 0 < video < moved[1]
    on_screen = over("d", flat=True)
    assert room(on_screen, camera(x=0.7, turn=40)).layer(on_screen, 1) is None


def test_forward_the_lens_and_the_focus():
    a = over(settings={"x": 0.6, "y": 0.5})
    walked, zoomed = room(a, camera(z=0.8)), room(a, camera(zoom=1.5))
    assert walked.layer(a, 1).grown(0.6, 0.5, WIDE) > walked.video(1).grown(0.5, 0.5, WIDE) > 1
    assert zoomed.layer(a, 1).grown(0.6, 0.5, WIDE) == pytest.approx(zoomed.video(1).grown(0.5, 0.5, WIDE), abs=1e-3) == pytest.approx(1.5, abs=1e-3)
    front, back = room(a, camera(blur=0.7, focus=0)), room(a, camera(blur=0.7, focus=1))
    assert front.layer(a, 1) is None and front.video(1).soft > 0.005
    assert back.layer(a, 1).soft > 0.005 and back.video(1) is None
    walk = room(a, camera(z=12))
    assert walk.video(1).grown(0.5, 0.5, WIDE) < 30  # never through the video


def test_a_camera_that_follows_a_null_goes_along_with_it():
    a, moved = over(), null(curves=(way("x", (0, 0.5), (4, 0.9)),))
    looks = camera(behind=0).model_copy(update={"follows": Follow(id="null")})
    there = room(a, moved, looks)
    assert spot(there, a, 0) == near(0.3, 0.4) and spot(there, a, 4) == near(-0.1, 0.4)


def test_the_later_camera_looks_and_it_comes_and_goes_softly():
    whole = Camera(id="whole", start=0, end=36000, settings={"zoom": 2, "trail": 0})
    late = Camera(id="late", clip_id="clip", start=5, end=7, settings={"zoom": 4, "come": 0.5, "go": 0.5, "trail": 0})
    there = room(late, whole)
    assert [there.camera(t)[0].id for t in (1, 3.1, 4.9, 5.1)] == ["whole", "late", "late", "whole"]
    zooms = [there.camera(t)[1].zoom for t in (3.0, 3.25, 3.6, 4.75, 4.999)]
    assert zooms[0] == 1 < zooms[1] < zooms[2] == 4 > zooms[3] > zooms[4] == pytest.approx(1, abs=0.01)


@pytest.mark.parametrize("move", cameras.MOVES)
def test_every_move_of_the_camera_stays_in_front_of_the_video(move):
    a = over(settings={"depth": -0.5})
    for much in (0.4, 1, 2):
        settings = cameras.camera(move, 3, much)
        there = Room(Arrangement(plan_of(a, Camera(id="c", clip_id="clip", start=2, end=5, settings=settings))), WIDE)
        seen = [there.video(t) for t in np.linspace(0, 2.99, 31)]
        assert all(s is None or s.way[2, 2] > 0 and np.isfinite(s.way).all() and 0 <= s.soft < 0.1 for s in seen)
        assert (move == "free") == all(s is None for s in seen)
    softer = cameras.times(cameras.camera(move, 3), 0.5)
    assert all(abs(m.value - getattr(cameras.CameraSettings(), c.name)) <= 7 for c in softer.curves for m in c.marks if c.name in ("x", "y", "z", "zoom"))


@pytest.mark.parametrize("kind", cameras.NULLS)
def test_every_ready_made_null_moves_what_follows_it(kind):
    a = over(follows=Follow(id="n", x=0.5, y=0.5))
    settings = cameras.null(kind, 4)
    there = room(a, Null(id="n", clip_id="clip", start=2, end=6, settings=settings))
    places = {tuple(np.round(spot(there, a, t), 3)) for t in np.linspace(0, 3.9, 14)}
    assert len(places) > 4 if kind != "still" else len(places) == 1


# In the edit


def test_nulls_and_cameras_go_with_their_clip():
    a, b = over(follows=Follow(id="null")), null(x=0.7)
    plan = plan_of(a, b, camera(zoom=2))
    order = Arrangement(split(plan, "clip", 5))
    assert [span(l, order) for l in order.plan.layers] == [(0, 6)] * 3  # they are never cut in two
    late = trim(plan, "clip", 4, 8, 12)
    assert all(span(l, Arrangement(late)) is None or span(l, Arrangement(late))[0] >= 0 for l in late.layers)
    pasted, new = paste(plan, copied(plan, ["clip"]), 1)
    twice = [l for l in pasted.layers if l.clip_id == new[0]]
    ids = {l.type: l for l in twice}
    assert len(twice) == 3 and ids["overlay"].follows.id == ids["null"].id != "null"


def test_kept_pieces_keep_what_follows_what():
    a, b = over(follows=Follow(id="null", x=0.4)), null(x=0.7)
    plan = plan_of(a, b, camera(zoom=2))
    piece = take(plan, {"over", "null"})
    empty = plan_of()
    for where in (plan, empty):
        made, new = put(where, piece, 1.0, 0)
        mine = {l.type: l for l in made.layers if l.id in new}
        assert mine["overlay"].follows == Follow(id=mine["null"].id, x=0.4) and mine["null"].id != "null"
    alone, new = put(empty, take(plan, {"over"}), 1.0, 0)
    assert next(l for l in alone.layers if l.id in new).follows is None
    with_clip, new = put(empty, take(plan, {"clip"}), 0, 0)
    kinds = {l.type: l for l in with_clip.layers}
    assert kinds["overlay"].follows.id == kinds["null"].id


def test_over_the_whole_video_and_back():
    plan = plan_of(camera(curves=(way("z", (0, 0), (2, 1)),)))
    whole = effects.spread(plan, ["camera"], True, 1.0)
    assert whole.layers[0].clip_id is None and whole.layers[0].end > 1000
    back = effects.spread(whole, ["camera"], False, 1.0)
    assert span(back.layers[0], Arrangement(back)) == near(1, 6) and Room(Arrangement(back), WIDE).camera(2)[1].z == pytest.approx(1, abs=1e-3)


def test_the_agents_make_nulls_and_cameras():
    before = plan_of(over())
    after = plan_of(over(follows=Follow(id="null"), flat=True), null().model_copy(update={"settings": cameras.null("spins", 6, name="My null")}), Camera(id="c", clip_id="clip", start=3, end=5, settings=cameras.camera("orbit", 2)))
    steps, now = find_steps(before, after), before
    texts = [s.text for s in steps]
    assert any("“My null”" in t for t in texts) and any("orbit" in t for t in texts)
    for step in steps:
        now = step.do(now)
    assert same_edit(now, after) and not same_edit(before, after)
    assert not same_edit(after, plan_of(over(), *after.layers[1:]))


# Pictures


def test_a_picture_is_seen_where_the_way_says():
    p = np.zeros((90, 160, 3), np.uint8)
    p[40:50, 20:30] = 255
    a = over(follows=Follow(id="null"))
    seen = room(a, null(x=0.75)).layer(a, 1)
    out = warped(p, in_pixels(seen.way, 160, 90), (160, 90))
    ys, xs = np.nonzero(out[..., 0] > 128)
    assert (xs.min(), xs.max(), ys.min(), ys.max()) == pytest.approx((60, 69, 40, 49), abs=1)


@pytest.fixture(scope="module")
def filmed(numbered):  # noqa: F811
    return probe(numbered)


TITLE = next(k for k, v in EFFECTS.items() if v.group == "title")


def scene(item, *layers):
    clip = Clip(id="clip", media_id=item.id, start=2, end=3)
    title = Effect(id="title", clip_id="clip", start=2, end=3, settings={"kind": TITLE, "text": "Hello\nyou", "depth": -0.2}, follows=Follow(id="null"))
    return EditPlan(video=(clip,), layers=(over(settings={"shows": "Coffee"}, follows=Follow(id="null")), title, *layers))


@pytest.mark.parametrize(("name", "settings"), [
    ("still", {"zoom": 1.2, "x": 0.45, "tilt_y": 12, "blur": 0.4, "focus": 1}),
    ("moving", cameras.camera("roll_in", 1).model_dump()),
    ("shaking", {"shake": 0.8, "trail": 0.8, "behind": 2, "edge": "black"}),
])  # fmt: skip
def test_the_export_sees_what_the_preview_sees(filmed, tmp_path, name, settings):
    plan = scene(filmed, null(curves=(way("turn", (0, -20), (1, 30)), way("size", (0, 0.5), (1, 1.2)))), Camera(id="c", clip_id="clip", start=2, end=3, settings=settings))
    made = frames_in(make(plan, [filmed], tmp_path / "x", WIDE), 640, 360)
    frames = (0, 7, 15, 29)
    preview = shown(plan, [filmed], frames, WIDE)
    light = 16 + (0.114 * preview[..., 0] + 0.587 * preview[..., 1] + 0.299 * preview[..., 2]) * 219 / 255
    for n, frame in enumerate(frames):
        assert np.abs(made[frame].astype(float) - light[n]).mean() < 3.2, (name, frame)
    assert np.abs(light[1] - light[3]).mean() > 1


def test_a_null_and_a_camera_change_the_picture(filmed):
    bare = scene(filmed)
    first = shown(bare, [filmed], (15,), WIDE)[0]
    assert np.array_equal(first, shown(scene(filmed, null()), [filmed], (15,), WIDE)[0])  # everything rests
    for more in ((null(x=0.7),), (Camera(id="c", clip_id="clip", start=2, end=3, settings={"tilt_y": 25}),)):
        assert np.abs(first.astype(int) - shown(scene(filmed, *more), [filmed], (15,), WIDE)[0]).mean() > 1
