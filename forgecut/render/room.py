"""The room in which the video and everything over it stand, and the camera that looks into it.

Every layer is a flat picture. Without a null and without a camera each of them is seen exactly as it is drawn. A null
moves, turns and resizes the layers that follow it, and the camera looks at all of them from somewhere else: what is
farther away moves less, and gets soft when it is not in focus. The preview, the export and the handles all ask here.

Places are in short sides of the video from its middle: x to the right, y down, and depth away from us. A way is a 3x3
matrix from the place where something is drawn to the place where it is seen.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass

import cv2
import numpy as np

from ..fx.tools import dragged, pace, smooth, wobble
from ..plan.curves import limits, settled
from ..plan.schema import Camera, CameraSettings, EffectSettings, Follow, Format, LayerEdit, Null, NullSettings
from ..plan.timing import Arrangement, span

Planes = list[np.ndarray]

LENS = 50.0  # millimeters: how everything is seen without a camera
NEAR = 0.05  # what is nearer to the camera than this is not seen
SOFTEST = 0.09  # of the short side
DEEPEST = 12  # nulls that follow each other
BORDERS = {"mirror": cv2.BORDER_REFLECT_101, "stretch": cv2.BORDER_REPLICATE, "black": cv2.BORDER_CONSTANT}
DARK = {1: (0,), 3: (16, 128, 128)}
CALM = CameraSettings()


@dataclass(frozen=True)
class Seen:
    """How the camera sees one layer now."""

    way: np.ndarray
    past: np.ndarray | None = None  # the way a moment ago, when the movement should be blurred
    soft: float = 0.0  # in short sides

    def spot(self, x: float, y: float, shape: Format) -> tuple[float, float] | None:
        """Where a place of the layer is seen. Both are shares of the video. None behind the camera."""
        return _spot(self.way, x, y, shape)

    def back(self, x: float, y: float, shape: Format) -> tuple[float, float] | None:
        """The other way: which place of the layer is seen here."""
        try:
            return _spot(np.linalg.inv(self.way), x, y, shape)
        except np.linalg.LinAlgError:
            return None

    def grown(self, x: float, y: float, shape: Format) -> float:
        """How many times larger it is seen, around this place."""
        unit = min(shape.width, shape.height)
        there = [self.spot(x + a / shape.width * unit * 0.01, y + b / shape.height * unit * 0.01, shape) for a, b in ((-1, -1), (1, -1), (1, 1), (-1, 1))]
        if any(p is None for p in there):
            return 1.0
        flat = [(p[0] * shape.width / unit, p[1] * shape.height / unit) for p in there]
        area = 0.5 * abs(sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(flat, (*flat[1:], flat[0]))))
        return math.sqrt(area) / 0.02


def _spot(way: np.ndarray, x: float, y: float, shape: Format) -> tuple[float, float] | None:
    unit = min(shape.width, shape.height)
    wide, high = shape.width / unit, shape.height / unit
    a, b, c = way @ ((x - 0.5) * wide, (y - 0.5) * high, 1.0)
    return (a / c / wide + 0.5, b / c / high + 0.5) if c > 1e-6 else None


# The room


def eye(lens: float) -> float:
    """How far the camera is from the usual place of the layers."""
    return lens * 1.6 / 36


def _to(x: float, y: float, depth: float) -> np.ndarray:
    m = np.eye(4)
    m[:3, 3] = x, y, depth
    return m


def _turned(turn: float, back: float, side: float) -> np.ndarray:
    """In degrees. First `turn`, then the top goes away (`back`), then the right side (`side`)."""
    m = np.eye(4)
    turn, back, side = (math.radians(a) for a in (turn, back, side))
    flat = np.array([[math.cos(turn), -math.sin(turn), 0], [math.sin(turn), math.cos(turn), 0], [0, 0, 1]])
    tilted = np.array([[1, 0, 0], [0, math.cos(back), math.sin(back)], [0, -math.sin(back), math.cos(back)]])
    aside = np.array([[math.cos(side), 0, -math.sin(side)], [0, 1, 0], [math.sin(side), 0, math.cos(side)]])
    m[:3, :3] = aside @ tilted @ flat
    return m


def _grown(size: float) -> np.ndarray:
    return np.diag([size, size, size, 1.0])


@dataclass(frozen=True)
class _Placed:
    layer: Null | Camera
    start: float
    end: float


class Room:
    """Everything of one plan. Quick when there is no null and no camera: then it never changes anything."""

    def __init__(self, order: Arrangement, shape: Format):
        self.order, self.shape = order, shape
        unit = min(shape.width, shape.height)
        self._wide, self._high, self._step = shape.width / unit, shape.height / unit, 1 / shape.fps
        self.nulls: dict[str, _Placed] = {}
        cameras = []
        plan = order.plan
        if not plan.tracks.room.hidden:
            for layer in plan.layers:
                if layer.type in ("null", "camera") and layer.enabled and (there := span(layer, order)):
                    if layer.type == "null":
                        self.nulls[layer.id] = _Placed(layer, *there)
                    else:
                        cameras.append(_Placed(layer, *there))
        self.cameras = sorted(cameras, key=lambda c: c.start)
        self._deep = {l.id for l in plan.layers if l.type in ("overlay", "effect") and _has_depth(l)}
        self._tied = {l.id for l in plan.layers if l.follows and l.follows.id in self.nulls}

    # What there is

    @property
    def empty(self) -> bool:
        return not (self.cameras or self._deep or self._tied)

    def camera(self, moment: float) -> tuple[Camera, CameraSettings] | None:
        """The one that looks now, and how it stands. Of two, the one that came later."""
        for there in reversed(self.cameras):
            if there.start <= moment < there.end:
                at, s = moment - there.start, there.layer.settings
                return there.layer, _coming(settled(s, at), at, there.end - moment)
        return None

    def watched(self, start: float, end: float) -> bool:
        """A camera looks at some moment between these two."""
        return any(c.start < end and start < c.end for c in self.cameras)

    # The ways

    def layer(self, layer: LayerEdit, moment: float, settings=None) -> Seen | None:
        """Of an overlay, or of what an effect draws. `settings` are those of this moment. None when it is seen as it is."""
        looks = None if layer.flat else self.camera(moment)
        if looks is None and layer.id not in self._tied and layer.id not in self._deep:
            return None
        s = settings if settings is not None else settled(layer.settings, self._since(layer, moment))
        return self._seen(lambda m: self.of(layer.follows, m) @ self._own(layer.type, s), moment, looks)

    def video(self, moment: float) -> Seen | None:
        """The picture of the video. Only a camera moves it."""
        looks = self.camera(moment)
        if looks is None:
            return None
        far = eye(looks[1].lens)
        own = _to(0, 0, looks[1].behind) @ _grown((far + looks[1].behind) / far)
        return self._seen(lambda _: own, moment, looks)

    def point(self, layer: LayerEdit, moment: float, x: float, y: float, inside: bool = False) -> tuple[float, float]:
        """Of an effect that changes the picture somewhere: it goes along with its null, and else with the video.
        `inside`: it changes the video before the camera sees it."""
        seen = self.place(layer, moment, inside)
        return (seen and seen.spot(x, y, self.shape)) or (x, y)

    def place(self, layer: LayerEdit, moment: float, inside: bool = False) -> Seen | None:
        looks = None if layer.flat or inside else self.camera(moment)
        if layer.id in self._tied:
            return self._seen(lambda m: self.of(layer.follows, m), moment, looks)
        return self.video(moment) if looks else None

    def follows(self, layer: LayerEdit) -> bool:
        return layer.id in self._tied

    def of(self, follow: Follow | None, moment: float) -> np.ndarray:
        """How far the null has moved, grown and turned since the layer began to follow it."""
        world = self.null(follow.id, moment) if follow else None
        if world is None:
            return np.eye(4)
        rest = self._stands(follow.x, follow.y, follow.depth, follow.turn, follow.tilt_x, follow.tilt_y, follow.size)
        return world @ np.linalg.inv(rest)

    def null(self, null_id: str, moment: float, deep: int = 0) -> np.ndarray | None:
        """Where a null is, with those that it follows itself. Before and after its time it is as it was at that edge."""
        there = self.nulls.get(null_id)
        if there is None or deep > DEEPEST:
            return None
        at = min(max(moment, there.start), there.end) - there.start
        s: NullSettings = settled(there.layer.settings, at)
        x, y, turn = s.x, s.y, s.turn
        if s.wiggle > 0:
            rate = pace(0.3, 9, s.wiggle_speed)
            a, b, c = (wobble(at, rate, s.seed, k) for k in range(3))
            x, y, turn = x + a * 0.12 * s.wiggle / self._wide, y + b * 0.12 * s.wiggle / self._high, turn + c * 9 * s.wiggle
        mine, above = self._stands(x, y, s.depth, turn, s.tilt_x, s.tilt_y, s.size), there.layer.follows
        if above and (world := self.null(above.id, moment, deep + 1)) is not None:
            rest = self._stands(above.x, above.y, above.depth, above.turn, above.tilt_x, above.tilt_y, above.size)
            return world @ np.linalg.inv(rest) @ mine
        return mine

    def tie(self, null_id: str, moment: float) -> Follow | None:
        """To follow this null from now on, without a jump now."""
        there, world = self.nulls.get(null_id), self.null(null_id, moment)
        if there is None or world is None:
            return None
        if not there.layer.follows and not there.layer.settings.wiggle:
            s = settled(there.layer.settings, min(max(moment, there.start), there.end) - there.start)
            return Follow(id=null_id, x=s.x, y=s.y, size=s.size, turn=s.turn, depth=s.depth, tilt_x=s.tilt_x, tilt_y=s.tilt_y)
        return Follow(id=null_id, **self._apart(world))

    def let_go(self, layer: LayerEdit, moment: float) -> dict:
        """The settings with which this layer stays where it is seen now when it doesn't follow its null any more.
        What has marks of its own keeps them, so it can only go back to its own way."""
        if layer.id not in self._tied or layer.type == "camera":
            return {}
        s = settled(layer.settings, self._since(layer, moment))
        moving, names = {c.name for c in layer.settings.curves}, ("x", "y", "size", "turn", "depth", "tilt_x", "tilt_y")
        if layer.type == "effect":
            names = ("x", "y", "depth") if draws(s) else ("x", "y")
        if moving & set(names):
            return {}
        mine = self._stands(s.x, s.y, s.depth, *((s.turn, s.tilt_x, s.tilt_y, s.size) if layer.type != "effect" else (0, 0, 0, 1)))
        there = self._apart(self.of(layer.follows, moment) @ mine)
        ends = {n: limits(type(s), n) for n in names}
        return {n: round(float(min(ends[n][1], max(ends[n][0], there[n]))), 4) for n in names}

    def _apart(self, world: np.ndarray) -> dict[str, float]:
        """The settings that `_stands` made this of."""
        x, y, depth = world[:3, 3]
        size = float(np.linalg.norm(world[:3, 0]))
        m = world[:3, :3] / size  # aside @ tilted @ flat
        back = math.degrees(math.asin(min(1.0, max(-1.0, m[1, 2]))))
        side, turn = math.degrees(math.atan2(-m[0, 2], m[2, 2])), math.degrees(math.atan2(m[1, 0], m[1, 1]))
        return {"x": x / self._wide + 0.5, "y": y / self._high + 0.5, "size": size, "turn": turn, "depth": depth, "tilt_x": back, "tilt_y": side}

    def null_plane(self, layer: Null, moment: float, depth: float) -> Seen | None:
        """How the places are seen where this null can be put, at the depth that it has now."""
        looks = None if layer.flat else self.camera(moment)
        return self._seen(lambda m: self.of(layer.follows, m) @ _to(0, 0, depth), moment, looks)

    def null_seen(self, null_id: str, moment: float) -> tuple[float, float] | None:
        """Where the middle of a null is on the screen, as shares of the video."""
        world = self.null(null_id, moment)
        if world is None:
            return None
        there = self.nulls[null_id].layer
        x, y, w = _flat(self._view(None if there.flat else self.camera(moment), moment)[0] @ world)[:, 2]
        return (x / w / self._wide + 0.5, y / w / self._high + 0.5) if w > NEAR else None

    # Inside

    def _since(self, layer: LayerEdit, moment: float) -> float:
        there = span(layer, self.order)
        return moment - there[0] if there else 0.0

    def _stands(self, x: float, y: float, depth: float, turn: float, back: float, side: float, size: float) -> np.ndarray:
        return _to((x - 0.5) * self._wide, (y - 0.5) * self._high, depth) @ _turned(turn, back, side) @ _grown(size)

    def _own(self, kind: str, s) -> np.ndarray:
        """Its own place in the depth. What an effect draws has its middle in the middle of the video."""
        if kind != "overlay":
            return _to(0, 0, s.depth)
        x, y = (s.x - 0.5) * self._wide, (s.y - 0.5) * self._high
        return _to(x, y, s.depth) @ _turned(0, s.tilt_x, s.tilt_y) @ _to(-x, -y, 0)

    def _view(self, looks: tuple[Camera, CameraSettings] | None, moment: float) -> tuple[np.ndarray, float]:
        """From the room to the screen, and how much closer the lens is."""
        if looks is None:
            far = eye(LENS)
            return np.diag([far, far, 1.0, 1.0]) @ _to(0, 0, far), 1.0
        camera, s = looks
        far, x, y, turn, back, side = eye(s.lens), (s.x - 0.5) * self._wide, (s.y - 0.5) * self._high, s.turn, -s.tilt_x, -s.tilt_y
        if s.shake > 0:
            rate = pace(0.4, 12, s.shake_speed)
            a, b, c, d = (wobble(moment, rate, s.seed, k) for k in range(4))
            x, y, turn, back = x + a * 0.05 * s.shake, y + b * 0.05 * s.shake, turn + c * 4 * s.shake, back + d * 1.5 * s.shake
        z = min(s.z, s.behind + far * 0.85)  # never through the video
        if s.way == "orbit":
            stands = _to(0, 0, far) @ _turned(0, back, side) @ _to(-x, -y, -z)
        else:
            stands = _turned(0, back, side) @ _to(-x, -y, far - z)
        if camera.follows and (null := self.null(camera.follows.id, moment)) is not None:
            stands = stands @ np.linalg.inv(self.of(camera.follows, moment)) if abs(np.linalg.det(null)) > 1e-9 else stands
        return np.diag([far * s.zoom, far * s.zoom, 1.0, 1.0]) @ _turned(turn, 0, 0) @ stands, s.zoom

    def _seen(self, world, moment: float, looks: tuple[Camera, CameraSettings] | None) -> Seen | None:
        room = self._view(looks, moment)[0] @ world(moment)
        way, soft, past = _flat(room), 0.0, None
        if looks is not None:
            s = looks[1]
            if s.blur > 0:
                z = min(s.z, s.behind + eye(s.lens) * 0.85)
                sharp, there = max(NEAR, s.focus - z + eye(s.lens)), max(NEAR, float(way[2, 2]))
                soft = min(SOFTEST, 0.12 * s.blur * s.zoom * abs(there - sharp) / there)
            if s.trail > 0:
                before = moment - self._step * s.trail
                then = self.camera(before)
                if then is not None and then[0].id == looks[0].id:
                    past = _flat(self._view(then, before)[0] @ world(before))
        if past is not None and np.allclose(past, way, atol=1e-5):
            past = None
        return None if past is None and soft < 1e-4 and np.allclose(way / way[2, 2], np.eye(3), atol=1e-6) else Seen(way, past, soft)


def _flat(room: np.ndarray) -> np.ndarray:
    """What becomes of a flat picture at depth 0."""
    return room[:3][:, (0, 1, 3)]


def _has_depth(layer: LayerEdit) -> bool:
    names = ("depth", "tilt_x", "tilt_y") if layer.type == "overlay" else ("depth",)
    return any(getattr(layer.settings, n) for n in names) or any(c.name in names for c in layer.settings.curves)


def _coming(s: CameraSettings, at: float, left: float) -> CameraSettings:
    """On the way to its place, or back from it."""
    share = (smooth(at / s.come) if s.come > 0 else 1.0) * (smooth(left / s.go) if s.go > 0 else 1.0)
    if share >= 1:
        return s
    return s.model_copy(update={n: getattr(CALM, n) + (getattr(s, n) - getattr(CALM, n)) * share for n in ("x", "y", "z", "zoom", "turn", "tilt_x", "tilt_y", "blur", "shake")})


# Pictures on their way


def in_pixels(way: np.ndarray, wide: float, high: float) -> np.ndarray:
    """The same way for a picture of this size, from its left top corner."""
    unit = min(wide, high)
    to = np.array([[unit, 0, wide / 2], [0, unit, high / 2], [0, 0, 1.0]])
    return to @ way @ np.linalg.inv(to)


MIDDLE = np.array([[1, 0, 0.5], [0, 1, 0.5], [0, 0, 1.0]])
NO_MIDDLE = np.linalg.inv(MIDDLE)


def warped(p: np.ndarray, to: np.ndarray, size: tuple[int, int], border: int = cv2.BORDER_CONSTANT, value: Sequence[float] = (0, 0, 0, 0)) -> np.ndarray:
    """`to` goes from the pixels of `p` to those of the new picture. Nothing is seen of what is behind the camera."""
    high, wide = p.shape[:2]
    empty = np.empty((size[1], size[0], *p.shape[2:]), p.dtype)
    try:
        back = np.linalg.inv(to)
    except np.linalg.LinAlgError:
        empty[:] = value[: p.shape[2]] if p.ndim == 3 else value[0]
        return empty
    ends = np.array([[0, size[0], size[0], 0], [0, 0, size[1], size[1]], [1, 1, 1, 1.0]])
    front = back[2] @ ends  # above 0 where it is in front of us
    if front.max() <= 0:
        empty[:] = value[: p.shape[2]] if p.ndim == 3 else value[0]
        return empty
    middle = back @ (size[0] / 2, size[1] / 2, 1.0)
    if middle[2] > 1e-9:  # how much smaller it is seen there
        here = middle[:2] / middle[2]
        w = to[2] @ (*here, 1.0)
        shrunk = math.sqrt(abs(np.linalg.det(to)) / abs(w) ** 3) if abs(w) > 1e-9 else 1.0
        if shrunk < 0.5 and min(wide, high) > 8:  # first smaller, or it gets rough
            by = max(0.02, shrunk * 1.4)
            p = cv2.resize(p, (max(2, round(wide * by)), max(2, round(high * by))), interpolation=cv2.INTER_AREA)
            to = to @ np.diag([wide / p.shape[1], high / p.shape[0], 1.0])
    out = cv2.warpPerspective(p, NO_MIDDLE @ to @ MIDDLE, size, flags=cv2.INTER_LINEAR, borderMode=border, borderValue=tuple(value))
    if front.min() <= 0:
        x, y = np.meshgrid(np.arange(size[0]) + 0.5, np.arange(size[1]) + 0.5)
        out[back[2, 0] * x + back[2, 1] * y + back[2, 2] <= 1e-9] = value[: p.shape[2]] if p.ndim == 3 else value[0]
    return out


@dataclass(frozen=True)
class Steps:
    """The ways to lay over each other, so a quick move is blurred, and what closes the gaps between them."""

    ways: list[np.ndarray]
    angle: float = 0.0
    gap: float = 0.0  # as a share of the short side

    def together(self, many: list[np.ndarray], unit: float) -> np.ndarray:
        return dragged(_all(many), self.angle, self.gap * unit)


def steps_of(seen: Seen, wide: int, high: int) -> Steps:
    if seen.past is None:
        return Steps([seen.way])
    now, past = seen.way / seen.way[2, 2], seen.past / seen.past[2, 2]
    unit = min(wide, high)
    ends = np.array([[-wide, wide, wide, -wide, 0], [-high, -high, high, high, 0], [2 * unit] * 5]) / (2 * unit)
    a, b = now @ ends, past @ ends
    if min(a[2].min(), b[2].min()) <= 0.02:
        return Steps([seen.way])
    moved = a[:2] / a[2] - b[:2] / b[2]
    far = float(np.linalg.norm(moved, axis=0).max())
    many = min(9, math.ceil(far * unit / 2.5))
    if many <= 1:
        return Steps([seen.way])
    x, y = moved.mean(axis=1)
    gap = math.hypot(x, y) / (many - 1)
    return Steps([past + (now - past) * n / (many - 1) for n in range(many)], math.degrees(math.atan2(y, x)), gap if gap * unit > 2.5 else 0.0)


def through(planes: Planes, seen: Seen, edge: str) -> Planes:
    """The whole picture of the video, seen by the camera."""
    done, steps = [], steps_of(seen, *planes[0].shape[1::-1])
    for plane, dark in zip(planes, DARK[len(planes)]):
        size = plane.shape[1::-1]
        many = [warped(plane, in_pixels(way, *size), size, BORDERS[edge], (dark,) * 4) for way in steps.ways]
        done.append(softened(steps.together(many, min(size)), seen.soft * min(size)))
    return done


def softened(p: np.ndarray, much: float) -> np.ndarray:
    """Out of focus: rounder than a normal blur. `much` in pixels."""
    if much < 0.35:
        return p
    by = 1
    while much / by > 6:
        by *= 2
    small = cv2.resize(p, (max(2, p.shape[1] // by), max(2, p.shape[0] // by)), interpolation=cv2.INTER_AREA) if by > 1 else p
    r = much / by
    side = 2 * math.ceil(r) + 1
    x, y = np.meshgrid(np.arange(side) - side // 2, np.arange(side) - side // 2)
    disc = np.clip(r + 0.5 - np.hypot(x, y), 0, 1).astype(np.float32)
    small = cv2.GaussianBlur(cv2.filter2D(small, -1, disc / disc.sum(), borderType=cv2.BORDER_REFLECT_101), (0, 0), 0.6)
    return cv2.resize(small, p.shape[1::-1], interpolation=cv2.INTER_LINEAR) if by > 1 else small


def _all(many: list[np.ndarray]) -> np.ndarray:
    if len(many) == 1:
        return many[0]
    total = np.zeros(many[0].shape, np.float32)
    for one in many:
        cv2.accumulate(one, total) if one.ndim == 2 or one.shape[2] in (1, 3) else np.add(total, one, out=total)
    return cv2.convertScaleAbs(total, alpha=1 / len(many))


def carried(image: np.ndarray, to: np.ndarray, seen: Seen, wide: int, high: int, fills: bool = False) -> tuple[np.ndarray, int, int] | None:
    """A picture with colors that are already times how much of it is there. `to` places it in the video. Gives what is
    seen of it, and the left top corner of that. None when nothing is. `fills`: it is as large as the video and goes on
    beside its edges."""
    unit, room = min(wide, high), math.ceil(seen.soft * min(wide, high) * 1.6) + 2
    steps = steps_of(seen, wide, high)
    ways = [in_pixels(way, wide, high) @ to for way in steps.ways]
    tall, broad = image.shape[:2]
    left, top, right, bottom = wide, high, 0, 0
    for way in ways:
        x, y, w = way @ np.array([[0, broad, broad, 0], [0, 0, tall, tall], [1, 1, 1, 1.0]])
        if w.max() <= NEAR:
            return None
        if fills or w.min() <= NEAR:  # a part of it is beside or behind the camera
            left, top, right, bottom = 0, 0, wide, high
            break
        x, y = x / w, y / w
        left, top, right, bottom = min(left, x.min()), min(top, y.min()), max(right, x.max()), max(bottom, y.max())
    left, top = (2 * math.floor(max(v, -room) / 2) for v in (left - room, top - room))
    right, bottom = (2 * math.ceil(min(v, end + room) / 2) for v, end in ((right + room, wide), (bottom + room, high)))
    if right - left < 2 or bottom - top < 2:
        return None
    here = np.array([[1, 0, -left], [0, 1, -top], [0, 0, 1.0]])
    out = steps.together([warped(image, here @ way, (right - left, bottom - top), cv2.BORDER_REFLECT_101 if fills else cv2.BORDER_CONSTANT) for way in ways], unit)
    return softened(out, seen.soft * unit), left, top


def lifted(black: np.ndarray, white: np.ndarray, seen: Seen) -> tuple[np.ndarray, np.ndarray]:
    """What an effect drew over a black and over a white picture, seen by the camera: its colors, and how much is seen of
    the picture below it. A page that fills the picture goes on beside its edges."""
    high, wide = black.shape[:2]
    clear = cv2.subtract(white, black)
    edge = max(int(np.percentile(line, 98)) for line in (clear[0], clear[-1], clear[:, 0], clear[:, -1]))
    border = cv2.BORDER_REFLECT_101 if edge < 12 else cv2.BORDER_CONSTANT
    steps = steps_of(seen, wide, high)
    ways = [in_pixels(way, wide, high) for way in steps.ways]
    done = [steps.together([warped(p, way, (wide, high), border, value) for way in ways], min(wide, high)) for p, value in ((black, (0, 0, 0, 0)), (clear, (255, 255, 255, 255)))]
    return tuple(softened(p, seen.soft * min(wide, high)) for p in done)


def draws(settings: EffectSettings) -> bool:
    """The effect puts something of its own over the picture. The others change the picture itself."""
    from ..fx.kinds import DRAWN, KINDS  # they need the camera effects, which need this folder

    kinds = [n.settings.kind for n in settings.comp.nodes if n.on and n.kind == "effect"] if settings.comp else [settings.kind]
    return all(kind in KINDS and KINDS[kind].group in DRAWN for kind in kinds)
