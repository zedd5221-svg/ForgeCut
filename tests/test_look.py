"""Colors, transitions, letterbox, vignette and grain: the same in the preview and in the export."""

import numpy as np
import pytest

from forgecut.analysis.result import Analysis, file_key, save
from forgecut.media.probe import probe
from forgecut.playback.pictures import Pictures, Scene
from forgecut.plan.schema import WHOLE, Bars, Clip, ClipSettings, Color, ColorSettings, EditPlan, Format, Track, Tracks, Transition, Zoom
from forgecut.plan.timing import Arrangement, passage_of, source_time, span
from forgecut.render.colors import Grader, LookError, graded, import_cube, imported, parse_cube, table
from forgecut.render.look import Look, free_box

from .test_render import SIDE, SMALL, code, frames_in, make, numbered  # noqa: F401


def transition(clip, kind="crossfade", long=0.4, at="start"):
    start = clip.start if at == "start" else clip.end
    return Transition(clip_id=clip.id, start=start, end=start + long, settings={"kind": kind, "at": at})


def shown(plan, item, frames, shape=None, cuts=(), width=None, height=None):
    """What the preview shows, as pictures of brightness."""
    scene, pictures = Scene(plan.changed(format=shape or plan.format), {i.id: i for i in item}, cuts=lambda m: cuts), Pictures()
    try:
        images = [pictures.make(scene, n, width or scene.shape.width, height or scene.shape.height) for n in frames]
        return np.stack([np.frombuffer(i.constBits(), np.uint8).reshape(i.height(), i.width(), 4).copy() for i in images])
    finally:
        pictures.close()


# Transitions


def two_clips(item, kind, long=0.4, **more):
    a, b = Clip(media_id=item.id, start=1, end=2), Clip(media_id=item.id, start=5, end=6, **more)
    return EditPlan(video=(a, b), layers=(transition(b, kind, long),))


def test_a_transition_never_changes_the_length_and_lies_around_the_cut(numbered):
    item = probe(numbered)
    plan = two_clips(item, "crossfade")
    order = Arrangement(plan)
    assert order.length == 2 and span(plan.layers[0], order) == pytest.approx((0.8, 1.2))
    long = plan.changed(layers=(plan.layers[0].model_copy(update={"end": 5 + 9}),))
    there = passage_of(long.layers[0], Arrangement(long))
    assert (there.start, there.cut, there.end) == pytest.approx((0.5, 1, 1.5))  # at most half of each clip
    first = plan.changed(layers=(transition(plan.video[0]), transition(plan.video[1], at="end")))
    assert [span(l, order) for l in first.layers] == [pytest.approx((0, 0.4)), pytest.approx((1.6, 2))]


def test_the_export_mixes_exactly_the_right_frames(numbered, tmp_path):
    item = probe(numbered)
    seen = frames_in(make(two_clips(item, "crossfade"), [item], tmp_path / "x"))
    assert len(seen) == 60
    for frame, picture in enumerate(seen):
        old, new = 30 + frame, 150 + frame - 30
        share = min(1, max(0, (frame + 0.5 - 24) / 12))
        wanted = code(old) * (1 - share) + code(new) * share
        assert abs(picture.astype(float) - wanted).mean() < 1.5, frame


def test_a_picture_stands_still_where_the_scene_changes(numbered, tmp_path):
    """Nothing is seen of the scene after the old clip, or of the one before the new clip."""
    item = probe(numbered)
    save(file_key(item.path), Analysis(cuts=(2.1, 4.9)))
    plan = two_clips(item, "crossfade")
    seen = frames_in(make(plan, [item], tmp_path / "x"))
    preview = shown(plan, [item], range(60), SMALL, (2.1, 4.9))
    for frame in range(24, 36):
        share = (frame + 0.5 - 24) / 12
        wanted = code(min(62, 30 + frame)) * (1 - share) + code(max(147, 120 + frame)) * share
        assert abs(seen[frame].astype(float) - wanted).mean() < 1.5, frame
        assert abs(preview[frame][..., 1] - (wanted - 16) * 255 / 219).mean() < 2, frame


@pytest.mark.parametrize("kind", ["crossfade", "fade_black", "fade_white", "slide", "whip"])
def test_the_preview_shows_what_is_exported(kind, clips, tmp_path):
    item = probe(clips / "normal's [1].mp4")
    a, b = Clip(media_id=item.id, start=0, end=0.6), Clip(media_id=item.id, start=1.2, end=1.9, settings=ClipSettings(speed=1.5, crop={"left": 0.3}))
    layers = (
        transition(b, kind, 0.3), transition(a, kind, 0.2), transition(b, kind, 0.2, "end"),
        Zoom(clip_id=b.id, start=1.2, end=1.9, settings={"strength": 1.4, "style": "push"}),
        Color(clip_id=b.id, start=1.2, end=1.9, settings={"look": "teal_orange", "saturation": 0.3}),
        Color(start=0, end=WHOLE, settings={"look": "warm_film", "vignette": 0.6, "contrast": 0.2}), Bars(start=0.2, end=WHOLE),
    )  # fmt: skip
    plan = EditPlan(video=(a, b), layers=layers)
    shape = Format(width=320, height=180, fps=30)
    out = make(plan, [item], tmp_path / "x", shape)
    seen, count = frames_in(out, 320, 180), Look(Arrangement(plan), shape, lambda _: item).firsts[-1]
    preview = shown(plan, [item], range(count), shape)
    assert len(seen) == count
    light = 16 + (preview[..., 2] * 0.2126 + preview[..., 1] * 0.7152 + preview[..., 0] * 0.0722) * 219 / 255
    off = abs(seen.astype(float) - light).mean(axis=(1, 2))
    assert off.max() < 5, off.round(1)
    assert off.mean() < 3
    if kind != "fade_white":
        assert seen[0].mean() < 18 and seen[-1].mean() < 18  # from black, and to black
    assert seen[10, 0].mean() < 18 and seen[10, 90].mean() > 30  # the bars


def test_a_small_file_fills_a_large_preview(numbered):
    item = probe(numbered)
    plan = EditPlan(video=(Clip(media_id=item.id, start=0, end=1),))
    picture = shown(plan, [item], (292 % 30,), Format(width=640, height=360, fps=30))[0][..., 1]
    assert (picture[5:355, 145:495] > 5).all() and not picture[:, :135].any()


def test_hidden_tracks_show_nothing_of_it(numbered, tmp_path):
    item = probe(numbered)
    plan = two_clips(item, "fade_black")
    plan = plan.changed(layers=(*plan.layers, Color(start=0, end=WHOLE, settings={"look": "black_white"}), Bars(start=0, end=WHOLE)))
    look = lambda p: Look(Arrangement(p), SMALL, lambda _: item)
    assert not look(plan).quiet(0, 60)
    assert look(plan.changed(tracks=Tracks(transitions=Track(hidden=True), look=Track(hidden=True)))).quiet(0, 60)
    off = plan.changed(layers=tuple(l.model_copy(update={"enabled": False}) for l in plan.layers))
    assert look(off).quiet(0, 60)
    assert look(plan).bars(3) == 2.39 and look(plan).passing(29).kind == "fade_black" and look(plan).passing(5) is None


def test_every_transition_gets_its_frames_also_in_tiny_clips():
    """No frame may belong to two transitions, and the cut is always inside."""
    dice = np.random.default_rng(3)
    for _ in range(200):
        edges = np.cumsum(dice.uniform(0.02, 1.5, 9))
        video = [Clip(media_id="m", start=a, end=b) for a, b in zip(edges, edges[1:])]
        layers = [transition(c, str(dice.choice(["crossfade", "slide"])), dice.uniform(0.05, 1.5)) for c in video if dice.random() < 0.7] + [transition(video[-1], at="end")]
        fps = float(dice.choice([24, 29.97, 30, 60]))
        look = Look(Arrangement(EditPlan(video=video, layers=layers)), Format(width=64, height=64, fps=fps), lambda _: None)
        for one, two in zip(look.passings, look.passings[1:]):
            assert one.end <= two.first
        for one in look.passings:
            assert one.first <= one.cut <= one.end and one.first < one.end
            shares = [one.share(n) for n in range(one.first, one.end)]
            assert shares == sorted(shares) and 0 <= shares[0] and shares[-1] <= 1
            for n in range(one.first, one.end):
                there = look.other(n)
                assert (there is not None) == one.needs_both
                assert there is None or there.clip != look.number(n)


# Colors


def test_black_stays_black_and_no_setting_changes_nothing():
    steps = np.linspace(0, 1, 9)
    grid = np.stack(np.meshgrid(steps, steps, steps, indexing="ij"), axis=-1).reshape(-1, 3)
    assert np.allclose(graded(grid, ColorSettings()), grid)
    for look in ("teal_orange", "warm_film", "moody", "black_white"):
        out = graded(grid, ColorSettings(look=look, brightness=0.4, contrast=-0.5, temperature=0.6, saturation=0.4))
        assert out[0].max() < 1e-6 and 0 <= out.min() and out.max() <= 1
        half = graded(grid, ColorSettings(look=look, intensity=0.5))
        full = graded(grid, ColorSettings(look=look))
        assert np.allclose(half, (grid + full) / 2)
        greys = full[[n * 91 for n in range(9)]] @ [0.2126, 0.7152, 0.0722]
        assert (np.diff(greys) > 0).all()  # never lighter where it was darker


def test_the_settings_do_what_they_say():
    grey, skin = np.array([[0.5, 0.5, 0.5]]), np.array([[0.8, 0.6, 0.5]])
    assert graded(grey, ColorSettings(brightness=0.5)).mean() > 0.6 > 0.4 > graded(grey, ColorSettings(brightness=-0.5)).mean()
    red, _, blue = graded(grey, ColorSettings(temperature=0.5))[0]
    assert red > 0.5 > blue
    assert np.ptp(graded(skin, ColorSettings(saturation=-1))) < 1e-9
    assert np.ptp(graded(skin, ColorSettings(look="black_white"))) < 1e-9
    assert np.ptp(graded(skin, ColorSettings(saturation=0.5))) > np.ptp(skin)


def cube(folder, name="My look.cube", size=3, change=lambda rgb: rgb, head=""):
    steps = np.linspace(0, 1, size)
    rows = [change(np.array([r, g, b])) for b in steps for g in steps for r in steps]
    folder.mkdir(exist_ok=True)
    (folder / name).write_text(f'# made for a test\nTITLE "x"\nLUT_3D_SIZE {size}\n{head}' + "\n".join("%f %f %f" % tuple(r) for r in rows))
    return folder / name


def test_an_own_look_is_copied_and_used(tmp_path):
    file = cube(tmp_path / "it's [mine], 50%", change=lambda rgb: rgb[::-1])
    name = import_cube(file)
    assert name == "My look.cube" == import_cube(file) and imported() == [name]  # the same file isn't copied twice
    other = import_cube(cube(tmp_path / "2", change=lambda rgb: 1 - rgb))
    assert other == "My look 2.cube"
    swapped = graded(np.array([[0.9, 0.5, 0.1]]), ColorSettings(look="custom", lut=name))
    assert np.allclose(swapped, [[0.1, 0.5, 0.9]], atol=1e-6)
    picture = np.full((20, 30, 4), (10, 120, 240, 255), np.uint8)
    out = Grader().bgra(picture, (ColorSettings(look="custom", lut=name),))
    assert abs(out[5, 5, :3].astype(int) - [240, 120, 10]).max() <= 1
    assert np.allclose(table((ColorSettings(look="custom", lut="gone.cube"),)), table((ColorSettings(),)))  # a lost file changes nothing


@pytest.mark.parametrize("text", ["", "hello", "LUT_3D_SIZE 2\n0 0 0", "LUT_3D_SIZE x\n", "LUT_1D_SIZE 2\n0 0 0\n1 1 1", "LUT_3D_SIZE 2\n" + "0 0\n" * 8, "LUT_3D_SIZE 2\n" + "nan 0 0\n" * 8, "LUT_3D_SIZE 900\n0 0 0"])
def test_a_broken_look_is_refused(text, tmp_path):
    (tmp_path / "x.cube").write_text(text)
    with pytest.raises(LookError):
        parse_cube(tmp_path / "x.cube")
    assert not imported()


def test_the_name_of_a_look_can_never_leave_its_folder():
    for name in ("../x.cube", "a\\b.cube", "C:x.cube", "x.txt", "/etc.cube"):
        with pytest.raises(ValueError):
            ColorSettings(look="custom", lut=name)
    assert ColorSettings(look="custom", lut="Ok ñ [1].cube").lut


def test_the_colors_of_a_clip_reach_all_of_its_frames(numbered):
    item = probe(numbered)
    a, b = Clip(media_id=item.id, start=0, end=1.01), Clip(media_id=item.id, start=3, end=4)
    plan = EditPlan(video=(a, b), layers=(Color(clip_id=b.id, start=3, end=4, settings={"look": "moody"}),))
    look = Look(Arrangement(plan), SMALL, lambda _: item)
    colored = [bool(look.colors_of(look.number(n), source_time(look.order.clips[look.number(n)], n, 30))) for n in range(look.firsts[-1])]
    assert colored == [n >= look.firsts[1] for n in range(look.firsts[-1])]


def test_bars_have_the_size_that_was_asked_for():
    assert free_box(Format(width=1920, height=1080, fps=30), 2.39) == (0, 138, 1920, 942)
    assert free_box(Format(width=1080, height=1920, fps=30), 1) == (0, 420, 1080, 1500)
    assert free_box(Format(width=1920, height=1080, fps=30), 4 / 3) == (240, 0, 1680, 1080)


def test_grain_moves_and_leaves_black_alone(numbered):
    item = probe(numbered)
    plan = EditPlan(video=(Clip(media_id=item.id, start=9.735, end=10.5, settings={"speed": 0.25}),), layers=(Color(start=0, end=WHOLE, settings={"grain": 1}), Bars(start=0, end=WHOLE)))
    one, two = shown(plan, [item], (0, 1), Format(width=640, height=360, fps=30))  # the same picture of the file
    assert 1 < abs(one[60:300, 150:490, :3].astype(int) - two[60:300, 150:490, :3]).mean() < 25
    assert one[:20, :, :3].max() == 0
