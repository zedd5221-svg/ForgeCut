"""How things move from one picture to the next. With that, new pictures can be made between two of them (frame
generation, for slow motion), and what moves can be blurred like by a slow shutter.

The movement (optical flow) is always measured in small grey pictures of the same size, so the small preview and the
large export find the same. A flow has two numbers for every place, how far it goes to the right and down, in pixels
of that small picture. Planes are those of the preview (blue, green, red, nothing) or of yuv420p, as in `look.py`.
"""

import math
import threading
from collections.abc import Sequence
from functools import lru_cache

import cv2
import numpy as np

Planes = list[np.ndarray]
LONG = 480  # pixels of the long side of the small pictures
CUT = 20.0  # this much is still different after everything moved: it is another scene
SURE = 1.5  # pixels; the flows there and back may differ this much
FAST = True
TURNS = 2  # until it is known what comes to a place
STILL = 0.35  # pixels; less isn't seen
_own = threading.local()


def _finder(fast: bool):
    name = "fast" if fast else "good"
    if not hasattr(_own, name):
        finder = cv2.DISOpticalFlow_create(cv2.DISOPTICAL_FLOW_PRESET_FAST if fast else cv2.DISOPTICAL_FLOW_PRESET_MEDIUM)
        setattr(_own, name, finder)
    return getattr(_own, name)


def small_size(width: int, height: int) -> tuple[int, int]:
    scale = LONG / max(width, height)
    return max(16, round(width * scale / 2) * 2), max(16, round(height * scale / 2) * 2)


def small(planes: Sequence[np.ndarray]) -> np.ndarray:
    """The grey picture in which the movement is measured."""
    light = planes[0]
    high, wide = light.shape[:2]
    size = small_size(wide, high)
    light = cv2.resize(light, size, interpolation=cv2.INTER_AREA if wide > size[0] else cv2.INTER_LINEAR)
    if light.ndim == 3:
        return cv2.cvtColor(light, cv2.COLOR_BGRA2GRAY if light.shape[2] == 4 else cv2.COLOR_BGR2GRAY)
    return cv2.convertScaleAbs(cv2.subtract(light, 16), alpha=255 / 219)


def flow(a: np.ndarray, b: np.ndarray, fast: bool = FAST) -> np.ndarray:
    """Where everything in the grey picture `a` is in `b`."""
    return _finder(fast).calc(a, b, None)


@lru_cache(maxsize=8)
def _places(width: int, height: int) -> np.ndarray:
    return np.dstack(np.meshgrid(np.arange(width, dtype=np.float32), np.arange(height, dtype=np.float32)))


def _room(name: str, like: tuple[int, ...]) -> np.ndarray:
    """Memory that is used again in the next picture: asking Windows for it takes longer than the work itself."""
    rooms = _own.__dict__.setdefault("rooms", {})
    key = name, like
    if key not in rooms:
        if len(rooms) > 24:
            rooms.clear()
        rooms[key] = np.empty(like, np.float32)
    return rooms[key]


def _seen(picture: np.ndarray, moved: np.ndarray) -> np.ndarray:
    """The picture where every place shows what is this far away from it."""
    where = cv2.add(_places(moved.shape[1], moved.shape[0]), moved, dst=_room("where", moved.shape))
    return cv2.remap(picture, where, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)


def _other_scene(rest: float, change: float) -> bool:
    """`rest` is how much two pictures differ after everything moved, and `change` how much before."""
    return rest > CUT and rest > 0.35 * change


class Between:
    """Two pictures that follow each other, and all the pictures between them."""

    def __init__(self, a: np.ndarray, b: np.ndarray):
        """The small grey pictures."""
        self.there, self.back = flow(a, b), flow(b, a)
        moved = _seen(a, self.back)  # `a`, but everything already went to its place in `b`
        rest, change = cv2.absdiff(moved, b).mean(), cv2.absdiff(a, b).mean()
        apart = [np.linalg.norm(one + _seen(other, one), axis=2) for one, other in ((self.there, self.back), (self.back, self.there))]
        self._sure = [np.exp(-((off / SURE) ** 2)).astype(np.float32) + 0.02 for off in apart]
        lost = min(float((sure < 0.15).mean()) for sure in self._sure)  # where it isn't known what went where
        self.cut = _other_scene(rest, change) or (lost > 0.65 and rest > CUT / 2.5)
        self._ways: dict[float, tuple[np.ndarray, ...]] = {}

    def _way(self, share: float) -> tuple[np.ndarray, ...]:
        """For every place of the new picture, how far away it is in `a` and in `b`, and how much of each is seen."""
        key = round(share, 4)
        if key not in self._ways:
            found = []
            for one, sure, part in ((self.there, self._sure[0], share), (self.back, self._sure[1], 1 - share)):
                here = one
                for _ in range(TURNS):  # what is here at this moment started somewhere else
                    here = _seen(one, -part * here)
                found += [-part * here, _seen(sure, -part * here) * (1 - part)]
            to_a, much_a, to_b, much_b = found
            whole = much_a + much_b
            self._ways = {key: (to_a, to_b, cv2.GaussianBlur(much_b / whole, (0, 0), 1.2))}
        return self._ways[key]

    def picture(self, a: Planes, b: Planes, share: float) -> Planes:
        """`share` is the time after `a`, from 0 to 1."""
        to_a, to_b, much = self._way(share)
        done = []
        light = [_moved(p[0], to) for p, to in ((a, to_a), (b, to_b))]
        # Where the two don't agree, the closer one is seen alone: better than both at once.
        apart = cv2.absdiff(*(small([p]) for p in light))
        doubt = cv2.blur(cv2.convertScaleAbs(cv2.subtract(apart, 24), alpha=5), (3, 3)).astype(np.float32) / 255
        much = much + ((much > 0.5).astype(np.float32) - much) * doubt
        for n, (one, other) in enumerate(zip(a, b)):
            one, other = light if n == 0 else (_moved(one, to_a), _moved(other, to_b))
            part = cv2.resize(much, one.shape[1::-1], interpolation=cv2.INTER_LINEAR)
            done.append(cv2.blendLinear(one, other, cv2.subtract(1.0, part), part))
        return done


def _large(way: np.ndarray, width: int, height: int, much: float = 1.0) -> np.ndarray:
    """`way` is as large as the small pictures. This is for a picture of this size."""
    return cv2.resize(way * np.float32([width / way.shape[1] * much, height / way.shape[0] * much]), (width, height), dst=_room("large", (height, width, 2)), interpolation=cv2.INTER_LINEAR)


def _moved(plane: np.ndarray, way: np.ndarray) -> np.ndarray:
    return _seen(np.ascontiguousarray(plane), _large(way, *plane.shape[1::-1]))


def mixed(a: Planes, b: Planes, share: float) -> Planes:
    """Both at once."""
    return [cv2.addWeighted(one, 1 - share, other, share, 0) for one, other in zip(a, b)]


def smeared(planes: Planes, way: np.ndarray | None, shutter: float) -> Planes:
    """What moves is blurred along its way. `way` is the flow from the picture before, and `shutter` how much of the
    time between two pictures it is open."""
    if way is None or shutter <= 0:
        return planes
    long = np.linalg.norm(way, axis=2)
    most = float(np.percentile(long[::4, ::4], 99.5)) * shutter
    if most < STILL:
        return planes
    way = _spread(way, long, most / shutter)
    turns = min(4, max(1, math.ceil(math.log2(max(2.0, most * planes[0].shape[1] / way.shape[1] / 3)))))  # each one lays twice as many pictures over each other
    whole = planes[0].shape[1] / way.shape[1] * shutter
    seen = np.clip((cv2.magnitude(way[..., 0], way[..., 1]) * whole - 0.6) / 2.0, 0, 1)  # what moves this little stays as sharp as it was
    done = []
    for plane in planes:
        size = plane.shape[1::-1]
        wide, high = max(2, size[0] // 2), max(2, size[1] // 2)  # in half the size: the blur hides that
        now, large, places = cv2.resize(plane, (wide, high), interpolation=cv2.INTER_AREA), _large(way, wide, high, shutter / 4), _places(wide, high)
        for turn in range(turns):
            one, other = (cv2.remap(now, cv2.scaleAdd(large, side / 2**turn, places, dst=_room("where", large.shape)), None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE) for side in (1, -1))
            now = cv2.addWeighted(one, 0.5, other, 0.5, 0)
        part = cv2.resize(seen, size, dst=_room("part", (size[1], size[0])), interpolation=cv2.INTER_LINEAR)
        rest = cv2.subtract(1.0, part, dst=_room("rest", part.shape))
        done.append(cv2.blendLinear(np.ascontiguousarray(plane), cv2.resize(now, size, interpolation=cv2.INTER_LINEAR), rest, part))
    return done


def since(before: np.ndarray, now: np.ndarray) -> np.ndarray | None:
    """Where everything in the grey picture `now` was in the one before it. None when that was another scene."""
    way = flow(now, before)
    rest, change = cv2.absdiff(_seen(before, way), now).mean(), cv2.absdiff(before, now).mean()
    return None if _other_scene(rest, change) else way


def _spread(way: np.ndarray, long: np.ndarray, most: float) -> np.ndarray:
    """A blur also goes over the edge of what moves, so places close to it move too."""
    reach = min(40, max(1, round(most / 2)))
    by = max(1, reach // 4)  # in a coarser picture, where it is quick
    size = way.shape[1] // by, way.shape[0] // by
    coarse, far = cv2.resize(way, size, interpolation=cv2.INTER_AREA), cv2.resize(long.astype(np.float32), size, interpolation=cv2.INTER_AREA)
    around = np.ones((2 * (reach // by) + 1,) * 2, np.uint8)
    furthest = cv2.dilate(far, around)
    fast = (far >= furthest * 0.97).astype(np.float32)  # the fastest place around every place
    total = cv2.blur(fast, around.shape) + 1e-4
    near = cv2.merge([cv2.blur(coarse[..., n] * fast, around.shape) / total for n in (0, 1)])
    mine = np.clip(cv2.resize(cv2.GaussianBlur(furthest - far, (0, 0), 1), way.shape[1::-1]) / max(1.0, most * 0.5), 0, 1)[..., None]
    return (way * (1 - mine) + cv2.resize(near, way.shape[1::-1], interpolation=cv2.INTER_LINEAR) * mine).astype(np.float32)
