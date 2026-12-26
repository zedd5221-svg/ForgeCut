"""Auto-reframe: which part of the picture is shown when the video has another shape, such as a reel.

It follows the main face the way someone behind a camera would: it stays still as long as the face stays
about in the middle, moves gently when it doesn't, and jumps only where the scene changes.
"""

import numpy as np

from ..analysis.result import FACE_STEP, Analysis, Face
from ..captions.edits import restyle
from ..captions.look import look_for
from ..plan.effects import bars_of, set_bars, with_shape
from ..plan.layers import path_between
from ..plan.schema import ClipSettings, Crop, EditPlan, Format, FramePoint
from ..plan.timing import format_of
from ..project.model import MediaItem
from ..render.geometry import crop_box

REEL = Format(width=1080, height=1920, fps=30)
WIDTHS = (1280, 1920, 2560, 3840)  # of a 16:9 video
BARS = 2.39
SAME_SHAPE = 0.02  # a smaller difference needs no framing
STILL = 0.22  # of the frame: a face that moves less than this doesn't move the frame
FREE = 0.09  # of the frame: how far a face may go before the frame follows
SOFT = 0.5  # seconds; the frame starts and stops gently
FACE_AT = 0.42  # of the height of the frame
SIMPLE = 0.001  # of the picture; points that make less difference are left out
JUMP = 0.001  # seconds

Path = tuple[FramePoint, ...]


def window_of(item: MediaItem, crop: Crop, shape: Format) -> tuple[float, float]:
    """The size of the frame, as shares of the (cropped) picture that fills it."""
    _, _, wide, high = crop_box(item, crop)
    ratio = (shape.width / shape.height) / (wide / high)
    return min(1.0, ratio), min(1.0, 1 / ratio)


def format_for(to: str, plan: EditPlan, media: dict[str, MediaItem]) -> Format | None:
    """The size of the finished video: "reel" (9:16), "cinema" or "wide" (16:9, as sharp as the first video), or None for the shape it has by itself."""
    own = format_of(plan.changed(format=None), media.get)
    if to == "reel":
        return REEL.model_copy(update={"fps": own.fps})
    if to not in ("cinema", "wide"):
        return None
    if own.width * 9 == own.height * 16:
        return own
    width = next((w for w in WIDTHS if w >= max(own.width, own.height) - 2), WIDTHS[-1])
    return Format(width=width, height=width * 9 // 16, fps=own.fps)


def with_bars(plan: EditPlan, to: str, **maker) -> EditPlan:
    """Black bars go with the wide cinema shape only."""
    if plan.tracks.look.locked:
        return plan
    return set_bars(plan, BARS if to == "wide" else None, **maker)[0]


def shape_now(plan: EditPlan) -> str:
    """The name of the shape that `shaped` would make."""
    if plan.format is None:
        return "original"
    if plan.format.height * 9 == plan.format.width * 16:
        return "reel"
    bars = bars_of(plan)
    return "" if plan.format.width * 9 != plan.format.height * 16 else "wide" if bars and bars.enabled and abs(bars.settings.ratio - BARS) < 0.01 else "cinema"


def shaped(plan: EditPlan, to: str, media: dict[str, MediaItem], found: dict[str, Analysis], fits, **maker) -> EditPlan:
    """See `format_for`. The subtitles get the size and the place that go with it."""
    was = format_of(plan, media.get)
    shape = format_for(to, plan, media)
    plan = with_bars(plan, to, **maker)
    plan = with_shape(plan, shape, paths_for(plan, media, found, shape) if shape else {}, **maker)
    now = format_of(plan, media.get)
    if (now.height > now.width) == (was.height > was.width):
        return plan
    for style in {l.settings.style for l in plan.layers if l.type == "caption"}:
        old, new = (look_for(style, s.height > s.width) for s in (was, now))
        ids = {l.id for l in plan.layers if l.type == "caption" and l.settings.style == style and l.settings.size == old["size"]}
        if ids:
            plan = _same_makers(plan, restyle(plan, {"size": new["size"], "y": new["y"]}, now, fits, ids))
    return plan


def _same_makers(old: EditPlan, plan: EditPlan) -> EditPlan:
    """Subtitles that only got another size still belong to who made them, also when a line had to be divided."""
    known, places = {l.id: l for l in old.layers}, {}
    for layer in old.layers:
        places.setdefault(layer.clip_id, []).append(layer)

    def fixed(layer):
        if layer.type != "caption" or known.get(layer.id) == layer:
            return layer
        middle = (layer.start + layer.end) / 2
        was = known.get(layer.id) or next((l for l in places.get(layer.clip_id, ()) if l.type == "caption" and l.start <= middle <= l.end), None)
        return layer.model_copy(update={"made_by": was.made_by, "agent": was.agent, "locked": was.locked}) if was else layer

    return plan.changed(layers=tuple(map(fixed, plan.layers)))


def paths_for(plan: EditPlan, media: dict[str, MediaItem], found: dict[str, Analysis], shape: Format) -> dict[str, Path]:
    """For every clip and cut whose picture has another shape, by id."""
    paths, whole = {}, {}
    for edit in plan.video:
        item = media.get(edit.media_id)
        crop = ((edit.settings if edit.type == "clip" else edit.settings.clip) or ClipSettings()).crop
        if item is None or item.kind != "video" or not item.width or not item.height or min(window_of(item, crop, shape)) > 1 - SAME_SHAPE:
            continue
        key = edit.media_id, crop
        if key not in whole:
            whole[key] = follow(item, found.get(edit.media_id) or Analysis(), crop, window_of(item, crop, shape))
        paths[edit.id] = path_between(whole[key], edit.start, edit.end)
    return paths


def follow(item: MediaItem, found: Analysis, crop: Crop, window: tuple[float, float]) -> Path:
    """Where the middle of the frame is, for the whole file."""
    faces = [[_in_crop(face, crop) for face in now] for now in found.faces or ()]
    half = 0.5 / max(1.0, item.fps)  # the first picture of a scene is already shown this much before it
    edges = [0.0, *(c for c in found.cuts or () if FACE_STEP < c < item.duration - FACE_STEP), item.duration]
    path: list[FramePoint] = []
    for number, (start, end) in enumerate(zip(edges, edges[1:])):
        start = start - half if number else 0.0
        first = int(np.ceil(start / FACE_STEP - 1e-6))
        steps = faces[first : max(first + 1, int(np.ceil((end - half) / FACE_STEP - 1e-6)))]
        ways = [_way([_wanted(face, axis, window) if face else None for face in _main(steps, window)], window[axis]) for axis in (0, 1)]
        times = [max(start, (first + n) * FACE_STEP) for n in range(max(map(len, ways)))]
        points = _simple(times, *(way if len(way) > 1 else way * len(times) for way in ways)) if len(times) > 1 else [(start, ways[0][0], ways[1][0])]
        path += [FramePoint(time=start if n == 0 else t, x=x, y=y) for n, (t, x, y) in enumerate(points)]
        if number + 2 < len(edges):  # stay until the scene changes
            path.append(path[-1].model_copy(update={"time": max(path[-1].time, end - half - JUMP)}))
    return tuple(path)


def _in_crop(face: Face, crop: Crop) -> Face:
    if crop == Crop():
        return face
    wide, high = 1 - crop.left - crop.right, 1 - crop.top - crop.bottom
    return Face(x=(face.x - crop.left) / wide, y=(face.y - crop.top) / high, w=face.w / wide, h=face.h / high, sure=face.sure)


def _middle(face: Face) -> tuple[float, float]:
    return face.x + face.w / 2, face.y + face.h / 2


def _wanted(face: Face, axis: int, window: tuple[float, float]) -> float:
    return _middle(face)[axis] + (0.5 - FACE_AT) * window[1] * axis


def _main(steps: list[list[Face]], window: tuple[float, float]) -> list[Face | None]:
    """The most important face of a scene at every step. Two that are about as important are shown together when they fit."""
    tracks: list[dict[int, Face]] = []
    for n, now in enumerate(steps):
        free = list(tracks)
        for face in now:
            near = [t for t in free if n - max(t) <= 5 and _close(face, t[max(t)])]
            if near:
                best = min(near, key=lambda t: abs(_middle(t[max(t)])[0] - _middle(face)[0]))
                free.remove(best)
                best[n] = face
            else:
                tracks.append({n: face})
    tracks.sort(key=lambda t: -sum(f.w * f.h * f.sure for f in t.values()))
    weights = [sum(f.w * f.h * f.sure for f in t.values()) for t in tracks]
    chosen: list[Face | None] = []
    pair = len(tracks) > 1 and weights[1] > 0.5 * weights[0] and _together(tracks[0], tracks[1], window)
    for n in range(len(steps)):
        first = next((t[n] for t in tracks if n in t), None)
        if pair and n in tracks[0] and n in tracks[1]:
            first = _both(tracks[0][n], tracks[1][n])
        chosen.append(first)
    return chosen


def _close(a: Face, b: Face) -> bool:
    (ax, ay), (bx, by) = _middle(a), _middle(b)
    return abs(ax - bx) < max(a.w, b.w) and abs(ay - by) < max(a.h, b.h)


def _both(a: Face, b: Face) -> Face:
    left, top = min(a.x, b.x), min(a.y, b.y)
    return Face(x=left, y=top, w=max(a.x + a.w, b.x + b.w) - left, h=max(a.y + a.h, b.y + b.h) - top)


def _together(a: dict[int, Face], b: dict[int, Face], window: tuple[float, float]) -> bool:
    both = [_both(a[n], b[n]) for n in a if n in b]
    return bool(both) and all(f.w < window[0] * 0.92 and f.h < window[1] * 0.92 for f in both)


def _way(places: list[float | None], window: float) -> list[float]:
    """The middle of the frame at every step. One number when it stands still."""
    known = [n for n, p in enumerate(places) if p is not None]
    if window > 1 - SAME_SHAPE or not known:
        return [0.5]
    line = np.interp(np.arange(len(places)), known, [places[n] for n in known])
    low, high = np.percentile(line, 4), np.percentile(line, 96)
    if high - low <= STILL * window:
        return [_inside((low + high) / 2, window)]
    at, way = float(np.median(line[: round(1 / FACE_STEP)])), []
    for place in line:
        at = min(max(at, place - FREE * window), place + FREE * window)
        way.append(at)
    wide = round(SOFT / FACE_STEP * 3)
    bell = np.exp(-0.5 * (np.arange(-wide, wide + 1) * FACE_STEP / SOFT) ** 2)
    soft = np.convolve(np.pad(way, wide, "edge"), bell / bell.sum(), "valid")
    return [_inside(p, window) for p in soft.tolist()]


def _inside(middle: float, window: float) -> float:
    return round(float(min(max(middle, window / 2), 1 - window / 2)), 4)


def _simple(times: list[float], xs: list[float], ys: list[float]) -> list[tuple[float, float, float]]:
    """Without the points that lie on the line between the others."""
    keep, waiting = {0, len(times) - 1}, [(0, len(times) - 1)]
    while waiting:
        a, b = waiting.pop()
        if b - a < 2:
            continue
        part = (np.array(times[a : b + 1]) - times[a]) / (times[b] - times[a])
        off = np.maximum(*(np.abs(np.array(v[a : b + 1]) - (v[a] + (v[b] - v[a]) * part)) for v in (xs, ys)))
        worst = int(off.argmax())
        if off[worst] > SIMPLE:
            keep.add(a + worst)
            waiting += [(a, a + worst), (a + worst, b)]
    chosen = sorted(keep)
    if len(chosen) == 2 and xs[0] == xs[-1] and ys[0] == ys[-1]:
        chosen = [0]
    return [(times[n], xs[n], ys[n]) for n in chosen]
