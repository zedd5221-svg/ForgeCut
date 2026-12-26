"""Crop, size, turn, place, zoom and reframe: right on paper, and the same in the preview and the export."""

import numpy as np
import pytest
from PySide6.QtGui import QImage

from forgecut.core.ffmpeg import run_tool
from forgecut.media.probe import probe
from forgecut.plan.schema import ClipSettings, Crop, EditPlan, Format, FramePoint, Reframe, ReframeSettings, Zoom, ZoomSettings
from forgecut.playback.pictures import Pictures, Scene
from forgecut.project.model import MediaItem
from forgecut.plan.layers import path_at
from forgecut.render.geometry import Shot, crop_box, zoom_level
from forgecut.render.picture import groups, parts_of
from forgecut.render.stretch import Stretcher

from .test_render import RATE, clip, make

WIDE = Format(width=1920, height=1080, fps=30)
TALL = Format(width=1080, height=1920, fps=30)


def item(width=1920, height=1080, **more):
    return MediaItem(id="m", path="x.mp4", kind="video", duration=20, size=1, modified=1, width=width, height=height, fps=30, **more)


def corners(shot, moment=0.0):
    """Where the corners of the picture end up: left, top, right, bottom."""
    wide, high = shot.work_size()
    m = shot.matrix(moment, wide, high)
    a, b = m @ [0, 0, 1], m @ [wide, high, 1]
    return [round(float(v)) for v in (a[0], a[1], b[0], b[1])]


def test_a_picture_goes_where_it_should():
    assert Shot.of(item(), ClipSettings(), WIDE).plain and corners(Shot.of(item(), ClipSettings(), WIDE)) == [0, 0, 1920, 1080]
    assert corners(Shot.of(item(), ClipSettings(scale=0.5), WIDE)) == [480, 270, 1440, 810]
    assert corners(Shot.of(item(), ClipSettings(scale=0.5, x=0.25, y=-0.25), WIDE)) == [960, 0, 1920, 540]
    assert corners(Shot.of(item(1080, 1920), ClipSettings(), WIDE)) == [656, 0, 1264, 1080]
    assert corners(Shot.of(item(), ClipSettings(crop=Crop(left=0.25, right=0.25)), WIDE)) == [480, 0, 1440, 1080]
    turned = Shot.of(item(), ClipSettings(rotation=90), WIDE)
    assert corners(turned) == [1500, -420, 420, 1500]


def test_reading_large_only_when_it_is_needed():
    big = item(3840, 2160)
    zoom = Zoom(clip_id="c", start=0, end=2, settings=ZoomSettings(strength=1.5))
    assert Shot.of(big, ClipSettings(scale=1.0, rotation=1), WIDE).work_size() == (1920, 1080)
    assert Shot.of(big, ClipSettings(), WIDE, [zoom]).work_size() == (2880, 1620)
    assert Shot.of(big, ClipSettings(scale=3), WIDE).work_size() == (3840, 2160)
    assert Shot.of(item(), ClipSettings(scale=3), WIDE).work_size() == (1920, 1080)
    assert Shot.of(big, ClipSettings(scale=0.1), WIDE).work_size() == (192, 108)


def test_the_box_is_always_whole_pairs_inside_the_picture():
    for width, height in ((1920, 1080), (719, 405), (64, 64)):
        for left, right in ((0, 0), (0.13, 0.4), (0.98, 0.01), (0, 0.99)):
            x, y, wide, high = crop_box(item(width, height), Crop(left=left, right=right, top=right, bottom=left))
            assert not (x % 2 or y % 2 or wide % 2 or high % 2) and wide >= 2 and high >= 2 and x + wide <= width and y + high <= height


def test_a_zoom_never_shows_the_edge_and_keeps_its_focus():
    zoom = Zoom(clip_id="c", start=1, end=3, settings=ZoomSettings(strength=2, focus_x=0.25, focus_y=0.75))
    shot = Shot.of(item(), ClipSettings(), WIDE, [zoom])
    assert corners(shot, 0.5) == corners(shot, 3) == [0, 0, 1920, 1080]
    assert corners(shot, 2) == [-480, -810, 3360, 1350]
    for moment in np.linspace(0.9, 3.1, 50):
        left, top, right, bottom = corners(shot, moment)
        assert left <= 0 and top <= 0 and right >= 1920 and bottom >= 1080
        focus = shot.matrix(moment, 1920, 1080) @ [480, 810, 1]
        assert focus[0] == pytest.approx(480) and focus[1] == pytest.approx(810)


def test_punch_is_quick_and_push_is_slow():
    punch = Zoom(clip_id="c", start=1, end=3, settings=ZoomSettings(strength=1.5))
    push = Zoom(clip_id="c", start=1, end=3, settings=ZoomSettings(strength=1.5, style="push"))
    assert zoom_level(punch, 1.3) == 1.5 and 1 < zoom_level(push, 1.3) < 1.05
    assert zoom_level(push, 2.99) > 1.49 and zoom_level(push, 3) == 1
    levels = [zoom_level(push, t) for t in np.linspace(1, 2.999, 40)]
    assert levels == sorted(levels)


def test_reframe_fills_the_frame_and_follows():
    path = Reframe(clip_id="c", start=0, end=10, settings=ReframeSettings(path=(FramePoint(time=0, x=0.5, y=0.5), FramePoint(time=2, x=0.9, y=0.5), FramePoint(time=4, x=0, y=0.5))))
    points = path.settings.path
    assert path_at(points, -1) == (0.5, 0.5) and path_at(points, 1) == pytest.approx((0.7, 0.5)) and path_at(points, 9) == (0, 0.5)
    shot = Shot.of(item(), ClipSettings(), TALL, [path])
    for moment, left in ((0, -1167), (4, 0), (2, -2333)):
        a, top, b, bottom = corners(shot, moment)
        assert (top, bottom) == (0, 1920) and b - a == pytest.approx(3413, abs=2) and a == pytest.approx(left, abs=2)


def colors(image):
    """Red, green and blue of a QImage."""
    image = image.convertToFormat(QImage.Format.Format_RGB888)
    return np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())[:, : image.width() * 3].reshape(image.height(), image.width(), 3).astype(int)


def file_colors(file, width, height):
    raw = run_tool("ffmpeg", ["-v", "error", "-i", file, "-vf", "scale=out_color_matrix=bt709:in_color_matrix=bt709,format=rgb24", "-fps_mode", "passthrough", "-f", "rawvideo", "-"])
    return np.frombuffer(raw, np.uint8).reshape(-1, height, width, 3).astype(int)


@pytest.mark.parametrize("name", ["normal's [1].mp4", "phone.mp4"])
def test_the_preview_moves_the_picture_like_the_export(app, clips, tmp_path, name):
    """A mix of still and moving clips, so groups with pictures of different sizes are used too."""
    source = probe(clips / name)
    shape = Format(width=320, height=240, fps=30)
    one = clip(source, 0, 0.5, id="one")
    two = clip(source, 0.5, 1, id="two", settings=ClipSettings(scale=0.7, x=0.1, y=-0.05, rotation=20, crop=Crop(left=0.2, bottom=0.1)))
    three = clip(source, 1, 1.5, id="three")
    four = clip(source, 0.2, 0.7, id="four")
    five = clip(source, 0.1, 0.4, id="five", settings=ClipSettings(scale=2.5, x=-0.2))
    layers = (
        Zoom(clip_id="three", start=1, end=1.5, settings=ZoomSettings(strength=1.8, focus_x=0.3, focus_y=0.2)),
        Reframe(clip_id="four", start=0.2, end=0.7, settings=ReframeSettings(path=(FramePoint(time=0.2, x=0.2, y=0.3), FramePoint(time=0.7, x=0.8, y=0.6)))),
    )
    plan = EditPlan(video=(one, two, three, four, five), layers=layers, format=shape)
    parts = parts_of(Scene(plan, {source.id: source}).order, {source.id: source}, shape)
    assert [p.plain for p in parts] == [True, False, False, False, False] and len(groups(parts)) == 1
    exported = file_colors(make(plan, [source], tmp_path / "job", shape), 320, 240)
    pictures, scene = Pictures(), Scene(plan, {source.id: source})
    assert len(exported) == scene.frames == 69
    shown = [colors(pictures.make(scene, number, 320, 240)) for number in range(scene.frames)]
    pictures.close()
    off = [round(float(np.abs(a - b).mean()), 1) for a, b in zip(shown, exported)]
    assert max(off) < 7, off
    # Moved by one pixel it would clearly be worse, so the places are exact.
    for number in (20, 38, 50, 65):
        here = np.abs(shown[number] - exported[number])[8:-8, 8:-8].mean()
        beside = min(np.abs(np.roll(shown[number], by, axis) - exported[number])[8:-8, 8:-8].mean() for axis in (0, 1) for by in (-1, 1))
        assert here < beside, (number, here, beside)


@pytest.mark.parametrize("speed", [0.5, 1.5, 3])
def test_other_speeds_keep_the_pitch(speed):
    at = np.arange(RATE * 20) / RATE
    tone = (np.sin(2 * np.pi * 220 * at) * 9000).astype(np.int16)
    sound = Stretcher(np.stack([tone, tone], 1), lambda at: RATE + at * speed)
    heard = sound.read(0, RATE * 5)[:, 0]
    loud = np.abs(np.fft.rfft(heard * np.hanning(len(heard))))
    assert np.fft.rfftfreq(len(heard), 1 / RATE)[loud.argmax()] == pytest.approx(220, abs=1.5)
    assert np.sqrt((heard**2).mean()) == pytest.approx(9000 / np.sqrt(2), rel=0.03)
    pieces = np.concatenate([Stretcher(np.stack([tone, tone], 1), lambda at: RATE + at * speed).read(a, a + 2400) for a in range(190_000, 200_000, 2400)])  # over the seam of two blocks
    assert np.allclose(pieces[:, 0], heard[190_000 : 190_000 + len(pieces)], atol=1)
