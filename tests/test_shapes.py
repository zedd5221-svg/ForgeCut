"""Shapes: their outlines, points, drawings and how they come, and the AI that draws them."""

import math

import cv2
import numpy as np
import pytest

from forgecut.fx import KINDS, shapes, store
from forgecut.fx.shapes import OPEN, READY, SHAPES, Knot, from_drawing, halved, large_knots, outline, piece, turned_into, with_points
from forgecut.live.steps import Layers, find_steps, same_edit
from forgecut.media.probe import probe
from forgecut.plan.curves import settled
from forgecut.plan.effects import effect_at
from forgecut.plan.schema import Agent, Clip, EffectSettings, EditPlan, MadeBy, Track, Tracks

from .test_ai import apply, base, of, view
from .test_edits import WIDE
from .test_fx import defaults, on_picture, struck
from .test_look import shown
from .test_render import frames_in, make

pytestmark = pytest.mark.usefixtures("app")
PLAIN = {"way": "none", "fade_in": 0, "fade_out": 0}
GRAY = np.full((240, 320, 3), 90, np.uint8)


def new(**changes):
    return EffectSettings(**defaults("shape") | {"border": 0.0} | changes)


def drawn(at=1.0, left=1.0, **changes):
    return on_picture(GRAY, struck("shape", at, left, **{"border": 0.0} | PLAIN | changes), None, None)


def there(picture):
    """Where the shape is seen."""
    return np.abs(picture.astype(int) - GRAY).sum(axis=2) > 60


def filled(shape, **changes):
    return area(outline(new(shape=shape, **changes), shape, 200, 200))


def area(line):
    picture = np.zeros((300, 300), np.uint8)
    cv2.fillPoly(picture, [np.int32(np.round(line.points + 150))], 255)
    return picture > 0


@pytest.mark.parametrize("shape", list(SHAPES))
def test_every_shape_fills_its_box(shape):
    line = outline(new(shape=shape), shape, 200, 100)
    low, high = line.points.min(axis=0), line.points.max(axis=0)
    assert np.isfinite(line.points).all() and line.closed == (shape not in OPEN)
    if shape not in ("line", "arc", "star", "polygon"):  # a star with five points is a little smaller than its box
        assert low == pytest.approx((-100, -50), abs=0.6) and high == pytest.approx((100, 50), abs=0.6)
    assert (low > (-100.6, -50.6)).all() and (high < (100.6, 50.6)).all()


def test_corners_get_round_and_never_leave_the_shape():
    sharp, some, all_round = (filled("rect", corner=c) for c in (0, 0.4, 1))
    assert sharp.sum() > some.sum() > all_round.sum() and not (some & ~sharp).any()
    assert np.logical_xor(all_round, filled("circle")).mean() < 0.01  # a square with corners that are all round


def test_one_shape_turns_into_another():
    a, b = (outline(new(), shape, 200, 200) for shape in ("circle", "star"))
    steps = [area(turned_into(a, b, share)) for share in np.linspace(0, 1, 21)]
    assert np.logical_xor(steps[0], area(a)).mean() < 0.002 and np.logical_xor(steps[-1], area(b)).mean() < 0.002
    assert min(s.sum() for s in steps) > 0.95 * area(b).sum()  # it never falls together on the way
    assert max(np.logical_xor(x, y).sum() for x, y in zip(steps, steps[1:])) < 0.1 * area(a).sum()  # and it never jumps


def test_a_part_of_the_line():
    line = outline(new(shape="circle"), "circle", 200, 200)
    whole = np.linalg.norm(np.diff(line.way, axis=0), axis=1).sum()
    for begin, until, shift in ((0, 0.5, 0), (0.2, 0.3, 0), (0.9, 0.2, 0.4), (0, 0.5, 0.75), (0.5, 0.5, 0), (0, 0.6, -3.3)):
        part = piece(line, begin, until, shift)
        assert np.linalg.norm(np.diff(part.way, axis=0), axis=1).sum() == pytest.approx(whole * abs(until - begin), rel=0.01, abs=0.01) and not part.closed
    assert piece(line, 0, 1, 0.3) is line


@pytest.mark.parametrize("shape", ["star", "heart", "bubble", "cloud", "wave"])
def test_its_points_can_be_moved_and_nothing_else_changes(shape):
    s = new(shape=shape, wide=0.7, high=0.4, angle=30, move_x=0.1, move_y=-0.05, zoom=1.3, corner=0.0)
    before = shapes.spot_of(s, WIDE, *large_knots(s)[0][1][:2])
    own = s.model_copy(update=shapes.as_path(s))
    own = EffectSettings.model_validate(own.model_dump())
    assert shapes.spot_of(own, WIDE, *large_knots(own)[0][1][:2]) == pytest.approx(before, abs=1e-4)
    knots, closed = large_knots(own)
    knots[0] = knots[0]._replace(x=knots[0].x - 0.3, y=knots[0].y - 0.2)
    places = [shapes.spot_of(own, WIDE, k.x, k.y) for k in knots]
    moved = EffectSettings.model_validate(own.model_dump() | with_points(own, WIDE, knots, closed))
    assert moved.wide > own.wide or moved.high > own.high  # the box grows with it
    for was, k in zip(places, large_knots(moved)[0], strict=True):
        assert shapes.spot_of(moved, WIDE, k.x, k.y) == pytest.approx(was, abs=2e-4)
    stays = EffectSettings.model_validate(own.model_dump() | with_points(own, WIDE, knots, closed, fit=False))
    assert (stays.wide, stays.high, stays.move_x) == (own.wide, own.high, own.move_x)
    for was, k in zip(places, large_knots(stays)[0], strict=True):
        assert shapes.spot_of(stays, WIDE, k.x, k.y) == pytest.approx(was, abs=2e-4)


def test_one_more_point_leaves_the_line_as_it_is():
    s = new(shape="circle")
    knots, closed = large_knots(s)
    a, middle, b = halved(knots[0], knots[1], 0.3)
    more = s.model_copy(update={"shape": "own"} | with_points(s, WIDE, [a, middle, b, *knots[2:]], closed))
    more = EffectSettings.model_validate(more.model_dump())
    assert len(more.path) == len(knots) + 1
    assert np.logical_xor(area(outline(more, "own", 200, 200)), filled("circle")).mean() < 0.002


def test_a_drawing_by_hand_becomes_a_few_points():
    ring = [(0.3 * math.cos(a), 0.3 * math.sin(a)) for a in np.linspace(0, 2 * math.pi, 120)]
    knots, closed = from_drawing(ring)
    assert closed and 5 < len(knots) < 25 and any(k.out_x for k in knots)
    line = np.float64([(x / 100, 0.1 * math.sin(x / 8)) for x in range(80)])
    knots, closed = from_drawing(line)
    assert not closed and 4 < len(knots) < 30
    corner = from_drawing([(x / 50, 0) for x in range(30)] + [(0.58, y / 50) for y in range(1, 30)])[0]
    assert len(corner) == 3 and corner[1] == pytest.approx(Knot(0.58, 0), abs=0.02)  # a sharp corner stays one
    short, closed = from_drawing([(0, 0), (0.1, 0)])
    assert not closed and [k.x for k in short] == pytest.approx([0, 0.1])


def test_marks_on_all_that_moves():
    curves = [{"name": name, "marks": [{"at": 0, "value": a}, {"at": 1, "value": b}]} for name, a, b in (("wide", 0.2, 0.8), ("corner", 0, 1), ("morph", 0, 1), ("until", 0, 1), ("angle", 0, 720))]
    s = new(becomes="star", curves=curves)
    first, last = settled(s, 0), settled(s, 1.0)
    assert (first.wide, first.corner, first.morph, first.until, first.angle) == (0.2, 0, 0, 0, 0) and (last.wide, last.corner, last.morph, last.until, last.angle) == (0.8, 1, 1, 1, 720)


@pytest.mark.parametrize("way", [w for w in shapes.WAYS if w != "none"])
def test_every_way_of_coming(way):
    """It isn't there at first, then more and more, all of it in the middle, and it leaves in the same way."""
    seen = [there(drawn(at, 2 - at, way=way, fade_in=0.6, fade_out=0.6)).sum() for at in (0.0, 0.2, 1.0, 1.995)]
    whole = there(drawn()).sum()
    assert seen[0] < 0.05 * whole and seen[2] == pytest.approx(whole, rel=0.02) and seen[3] < 0.1 * whole
    assert not np.array_equal(drawn(0.2, 1.8, way=way, fade_in=0.6), drawn(1.0, 1.0, way=way, fade_in=0.6))


def test_what_it_is_filled_with():
    plain = drawn(color="#FF0000")
    assert tuple(plain[120, 160]) == (0, 0, 255)
    two = drawn(skin="two", color="#FF0000", color2="#0000FF")
    assert two[70, 160, 2] > 180 and two[170, 160, 0] > 180
    ring = drawn(skin="none", border=0.03, color3="#00FF00", shape="circle")
    assert (ring[120, 160] == 90).all() and there(ring).sum() > 300
    assert (drawn(skin="none", border=0.0) == GRAY).all()


@pytest.mark.parametrize("what", ["morph", "window", "ants", "own"])
def test_the_export_looks_like_the_preview(what, clips, tmp_path):
    source, clip = probe(clips / "silent.mp4"), probe(clips / "normal's [1].mp4")
    settings = shapes.settings_of(next(r for r in READY if r.id == what)) | {"media_id": clip.id if what == "window" else "", "move_x": 0.1, "glow": 0.5 if what == "own" else 0}
    if what == "morph":
        settings |= {"curves": [{"name": "morph", "marks": [{"at": 0.2, "value": 0}, {"at": 0.8, "value": 1}]}]}
    plan, _ = effect_at(EditPlan(video=(Clip(id="a", media_id=source.id, start=0, end=1.4),)), 0.2, "shape", 1.0, settings)
    frames, media = [2, 14, 25, 40], [source, clip]
    made = frames_in(make(plan, media, tmp_path / "x", WIDE), WIDE.width, WIDE.height)
    preview, without = shown(plan, media, frames, WIDE), shown(plan.changed(layers=()), media, frames, WIDE)
    for number, (frame, picture) in enumerate(zip(frames, preview)):
        grey = 16 + (picture[..., 2] * 0.2126 + picture[..., 1] * 0.7152 + picture[..., 0] * 0.0722) * 219 / 255
        assert np.abs(cv2.blur(grey, (5, 5)) - cv2.blur(made[frame].astype(float), (5, 5))).mean() < 4.5, (what, frame)
        assert (np.abs(picture.astype(int) - without[number]).mean() > 0.3) == (frame in (14, 25)), (what, frame)


def test_a_shape_in_the_browser_and_saved_as_an_own_one():
    ids = [p.id for p in store.built_in("effect")]
    assert "shape" not in ids and all(f"{store.SHAPE}{r.id}" in ids for r in READY) and len(set(ids)) == len(ids)
    assert {r.changes.get("shape", "rect") for r in READY} == set(SHAPES)  # every shape can be found
    for ready in READY:
        settings = EffectSettings(**shapes.settings_of(ready))
        assert settings.kind == "shape" and 1 < len(ready.name) < 28 and 3 < len(ready.about) < 80
        assert shapes.closest(settings.shape) in {r.id for r in READY}
        if settings.skin != "file":
            changes = {name: value for name, value in shapes.settings_of(ready).items() if name != "kind"}
            assert max(there(on_picture(GRAY, struck("shape", at, 4 - at, **changes), None, None)).sum() for at in (0.3, 1.0, 2.5)) > 50, ready.id
    assert KINDS["shape"].parts and {n for _, names in KINDS["shape"].parts for n in names} >= set(KINDS["shape"].knobs)


# The agents


def draw(shape="circle", **more):
    return {
        "op": "draw", "shape": shape, "look": "line", "color": "#FF3030", "x": 0.7, "y": 0.4, "width": 0.3, "height": 0.2, "turn": 0, "way": "draw", "line": 3, "words": "best", "start": 0.0, "seconds": 0.5, "reason": "look here",
    } | more  # fmt: skip


def test_the_ai_draws_shapes():
    done = apply(base(), draw(), draw("arrow", look="both", line=0, start=0.1, color="#3030FF"))
    ring, arrow = sorted(of(done.plan, "effect"), key=lambda l: -l.start)
    assert not done.errors and (ring.made_by, ring.agent, ring.locked) == (MadeBy.AI, Agent.EFFECTS, False)
    s, t = ring.settings, arrow.settings
    assert (s.kind, s.shape, s.skin, s.color3, s.border > 0, s.wide, s.way) == ("shape", "circle", "none", "#FF3030", True, 0.3, "draw") and (s.move_x, s.move_y) == (pytest.approx(0.2), pytest.approx(-0.1))
    assert (t.shape, t.skin, t.color, t.border > 0) == ("arrow", "color", "#3030FF", True)
    assert "a drawn shape: circle, #FF3030, at 0.70, 0.40" in view(done.plan).text
    for wrong in (draw(x=2), draw(width=0), draw(color="red"), draw(seconds=90), draw(turn=700), draw(line=99)):
        assert apply(base(), wrong).errors, wrong
    with pytest.raises(ValueError):
        apply(base(), draw("own"))
    locked = apply(base(tracks=Tracks(fx=Track(locked=True))), draw())
    assert not of(locked.plan, "effect") and "Effects track is locked" in " ".join(locked.skipped)


def test_the_live_view_says_what_is_drawn():
    before = base()
    after, _ = effect_at(before, 0.2, "shape", 1.0, {"shape": "heart"}, agent=Agent.EFFECTS)
    steps = find_steps(before, after)
    assert [s.text for s in steps if isinstance(s, Layers)] == ["Drawing a shape: heart"] and steps[0].agent == Agent.EFFECTS
    plan = before
    for step in steps:
        plan = step.do(plan)
    assert same_edit(plan, after) and isinstance(plan, EditPlan)
