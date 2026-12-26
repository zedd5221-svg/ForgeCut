"""Draws 3D things over a picture, with the renderer of OpenCV.

The camera is `FAR` away from the picture and looks at its middle. One unit is the short side of the picture, so a thing
that is 1 high at z = 0 is as high as a wide picture, in every size of it. Only the part with the things is drawn, twice as fine as the picture.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass, field

import cv2
import numpy as np

from ..fx.tools import laid, masked, screen, soft
from .mesh import Mesh
from .skins import CELL, REACH, wall

FAR = 2.3
NEAR = 0.12  # nothing closer to the camera than this is drawn
FINE = 1.6
WITH_PICTURE = 1.25  # the same, when a video is on it: that needs no finer edges than it has itself
MOST = 1.2  # so many times the pixels of the picture are drawn at most, before they are made smaller again
BENDS = 0.07  # how far glass moves what is behind it
MIRROR = 0.62  # how much what is seen in a flat side changes from one end to the other

Skin = tuple[str, str]  # a material and a color


@dataclass(frozen=True, eq=False)
class Body:
    mesh: Mesh
    pose: np.ndarray  # 4 × 4
    front: Skin = ("plastic", "#FFFFFF")
    side: Skin | None = None  # None: like the front
    picture: np.ndarray | None = None  # on the front, blue, green, red
    solid: float = 1.0
    plain: bool = field(default=False)  # its own colors as they are, without light


# Moving things


def turned(x: float = 0.0, y: float = 0.0, z: float = 0.0) -> np.ndarray:
    """Degrees: first around z, then its top away from us, then around the upright axis."""
    a, b, c = (math.radians(v) for v in (x, y, z))
    one = np.array([(1, 0, 0), (0, math.cos(a), math.sin(a)), (0, -math.sin(a), math.cos(a))])
    two = np.array([(math.cos(b), 0, math.sin(b)), (0, 1, 0), (-math.sin(b), 0, math.cos(b))])
    three = np.array([(math.cos(c), math.sin(c), 0), (-math.sin(c), math.cos(c), 0), (0, 0, 1)])
    done = np.eye(4)
    done[:3, :3] = two @ one @ three
    return done


def at(x: float = 0.0, y: float = 0.0, z: float = 0.0, size: float = 1.0) -> np.ndarray:
    done = np.diag([size, size, size, 1.0])
    done[:3, 3] = x, y, z
    return done


def spot(p: np.ndarray, x: float, y: float) -> tuple[float, float]:
    """Where a place of the picture (in shares) is at z = 0."""
    high, wide = p.shape[:2]
    side = min(high, wide)
    return (x - 0.5) * wide / side, (0.5 - y) * high / side


def seen(points: np.ndarray, high: int, wide: int) -> np.ndarray:
    """Where points in space are in the picture, in pixels."""
    side = min(high, wide)
    by = FAR * side / np.maximum(1e-6, FAR - points[..., 2])
    return np.stack([wide / 2 + points[..., 0] * by, high / 2 - points[..., 1] * by], -1)


def placed(points: np.ndarray, pose: np.ndarray) -> np.ndarray:
    return points @ pose[:3, :3].T + pose[:3, 3]


# Drawing


@dataclass(frozen=True, eq=False)
class Drawn:
    image: np.ndarray  # blue, green, red already times how solid it is, and that
    left: int
    top: int
    bend: np.ndarray | None = None  # with glass: from where its light comes, in units of `BENDS`


def drawn(bodies: Sequence[Body], high: int, wide: int) -> Drawn | None:
    """None when nothing is seen."""
    side, ready = min(high, wide), []
    for body in bodies:
        points = placed(body.mesh.points, body.pose)
        if body.solid > 0.003 and len(points) and points[:, 2].max() < FAR - NEAR:
            ready.append((body, points))
    if not ready:
        return None
    places = np.concatenate([seen(points, high, wide) for _, points in ready])
    left, top = (max(0, math.floor(v) - 2) for v in places.min(0))
    right, bottom = (min(most, math.ceil(v) + 2) for v, most in zip(places.max(0), (wide, high)))
    if right - left < 2 or bottom - top < 2:
        return None
    broad, tall = right - left, bottom - top
    fine = min(WITH_PICTURE if any(b.picture is not None for b, _ in ready) else FINE, math.sqrt(MOST * high * wide / (broad * tall)))
    rows, columns = max(2, round(tall * fine)), max(2, round(broad * fine))
    skins, points, faces, looks, more, count, own = [], [], [], [], [], 0, False
    for body, there in ready:
        rows_of = []
        for skin in (body.front, body.side or body.front):
            if skin not in skins:
                skins.append(skin)
            rows_of.append(skins.index(skin) + 1)
        way = body.pose[:3, :3]
        normals = body.mesh.normals @ way.T
        normals = normals / np.maximum(1e-9, np.linalg.norm(normals, axis=1, keepdims=True))
        row = np.where(body.mesh.parts > 0.5, rows_of[1], rows_of[0])
        looks.append(np.column_stack([normals[:, 0] * 0.5 + 0.5, normals[:, 1] * 0.5 + 0.5, row / 255]))
        own = own or body.picture is not None or body.mesh.colors is not None
        points.append(there), faces.append(body.mesh.faces + count)
        count += len(there)
    points, faces, looks = np.concatenate(points), np.concatenate(faces).astype(np.int32), np.concatenate(looks)
    a, b, c = (points[faces[:, n]] for n in range(3))
    to_us = (np.cross(b - a, c - a) * (np.float32((0, 0, FAR)) - a)).sum(1) > 0
    faces = faces[to_us | (looks[faces[:, 0], 2] < 0)].reshape(-1, 1, 3)
    if not len(faces):
        return None
    # the middle of the part that is drawn becomes the middle of the view
    x, y = ((left + right) / 2 - wide / 2) / side / FAR, (high / 2 - (top + bottom) / 2) / side / FAR
    away = FAR - points[:, 2]
    view = np.float32(np.column_stack([points[:, 0] - x * away, points[:, 1] - y * away, -away])).reshape(-1, 1, 3)
    angle = 2 * math.atan(tall / side / FAR / 2)
    options = cv2.TriangleRasterizeSettings()
    options.setCullingMode(cv2.RASTERIZE_CULLING_NONE)
    options.setShadingType(cv2.RASTERIZE_SHADING_SHADED)
    last = float(away.max()) + 1

    def raster(values: np.ndarray, empty: float = 0.0) -> np.ndarray:
        out, depth = np.full((rows, columns, 3), empty, np.float32), np.full((rows, columns), last, np.float32)
        return cv2.triangleRasterize(view, faces, np.float32(values).reshape(-1, 1, 3), out, depth, np.eye(4, dtype=np.float32), angle, NEAR, last, options)[0]

    found = raster(looks)
    # from where a place looks to the place on the ball of its material
    by, half = CELL / (2 * REACH), CELL / 2 - 0.5
    where = cv2.transform(found, np.float32([[2 * by, 0, 0, half - by], [0, -2 * by, 255 * CELL, half + by]]))
    across, down = np.linspace(left, right, columns, dtype=np.float32), np.linspace(top, bottom, rows, dtype=np.float32)
    room = REACH - 1.02
    where[..., 0] += np.clip((across - wide / 2) / side * MIRROR, -room, room) * by
    where[..., 1] += (np.clip((down - high / 2) / side * MIRROR, -room, room) * by)[:, None]
    done = cv2.remap(wall(tuple(skins)), where, None, cv2.INTER_LINEAR)
    if own:
        done = _with_pictures(done, ready, raster)
    solid = {b.solid for b, _ in ready}
    if len(solid) == 1:
        done = cv2.convertScaleAbs(done, alpha=solid.pop()) if min(solid) < 1 else done
    else:
        shares = np.concatenate([np.full((len(p), 3), b.solid) for b, p in ready])
        done = cv2.multiply(done, cv2.merge([raster(shares)[..., 0]] * 4), scale=1, dtype=cv2.CV_8U)
    bend = None
    if any(skin[0] == "glass" for skin in skins):
        rows_of = np.isin(np.arange(256), [n + 1 for n, skin in enumerate(skins) if skin[0] == "glass"]).astype(np.float32)
        glass = rows_of[np.round(found[..., 2] * 255).astype(np.uint8)]
        bend = cv2.resize(np.dstack([(found[..., 0] * 2 - 1) * glass, (found[..., 1] * 2 - 1) * glass]), (broad, tall), interpolation=cv2.INTER_AREA)
    return Drawn(cv2.resize(done, (broad, tall), interpolation=cv2.INTER_AREA), left, top, bend)


def _with_pictures(done: np.ndarray, ready, raster) -> np.ndarray:
    """Pictures and own colors, in the light that is there."""
    values = []
    for number, (body, points) in enumerate(ready):
        mesh = body.mesh
        if body.picture is not None and mesh.places is not None:
            on = mesh.parts < 0.5
            values.append(np.where(on[:, None], np.column_stack([mesh.places, np.full(len(points), (number + 1) / 255)]), (0, 0, 0)))
        else:
            values.append(np.zeros((len(points), 3)))
    found = raster(np.concatenate(values))
    which = np.round(found[..., 2] * 255).astype(np.uint8)
    colors = done[..., :3]
    for number, (body, _) in enumerate(ready):
        if body.picture is None or body.mesh.places is None:
            continue
        here = cv2.compare(which, number + 1, cv2.CMP_EQ)
        high, wide = body.picture.shape[:2]
        # a picture that is much larger than it is seen would shimmer
        across = found[..., :2]
        small = body.picture
        step = max(1.0, math.sqrt(high * wide / max(1, cv2.countNonZero(here))))
        if step > 1.6:
            small = cv2.resize(small, (max(2, round(wide / step)), max(2, round(high / step))), interpolation=cv2.INTER_AREA)
        size = np.float32((small.shape[1], small.shape[0]))
        maps = across * size - 0.5
        film = cv2.remap(small, maps, None, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
        film = film if body.plain else cv2.multiply(film, colors, scale=1 / 232)
        if film.shape[2] == 4:
            film = film[..., :3]
        colors = cv2.copyTo(film, here, colors.copy())
    if any(b.mesh.colors is not None for b, _ in ready):
        paints = [np.column_stack([b.mesh.colors]) if b.mesh.colors is not None else np.full((len(p), 3), 1.0) for b, p in ready]
        colors = cv2.multiply(colors, raster(np.concatenate(paints)), scale=1.08, dtype=cv2.CV_8U)
    return np.dstack([colors, done[..., 3]])


def _apart(bodies: Sequence[Body], high: int, wide: int) -> list[list[Body]]:
    """Groups that don't touch each other in the picture, the furthest first. Drawn alone, each needs only a small part."""
    room, found = min(high, wide) * 0.02, []
    for body in bodies:
        points = placed(_box(body.mesh), body.pose)
        if points[:, 2].max() >= FAR - NEAR:
            continue
        spots = seen(points, high, wide)
        now = [*(spots.min(0) - room), *(spots.max(0) + room), [body], float(body.pose[2, 3])]
        while touched := [g for g in found if g[0] < now[2] and now[0] < g[2] and g[1] < now[3] and now[1] < g[3]]:
            for g in touched:
                found.remove(g)
                now = [min(g[0], now[0]), min(g[1], now[1]), max(g[2], now[2]), max(g[3], now[3]), g[4] + now[4], min(g[5], now[5])]
        found.append(now)
    parts = [max(0, min(wide, g[2]) - max(0, g[0])) * max(0, min(high, g[3]) - max(0, g[1])) for g in found]
    if sum(parts) > 0.6 * high * wide:  # so close that together they need no more
        return [list(bodies)]
    return [g[4] for g in sorted(found, key=lambda g: g[5])]


def _box(mesh: Mesh) -> np.ndarray:
    low, high = mesh.points.min(0), mesh.points.max(0)
    return np.array([[(low, high)[a][0], (low, high)[b][1], (low, high)[c][2]] for a in (0, 1) for b in (0, 1) for c in (0, 1)])


def over(p: np.ndarray, bodies: Sequence[Body], shadow: float = 0.4, glow: float = 0.0) -> np.ndarray:
    """The things over a picture. `shadow` is how dark their soft shadow is, `glow` how much light comes from them."""
    bodies = [b for b in bodies if b.solid > 0.003]
    for group in _apart(bodies, *p.shape[:2]) if len(bodies) > 1 else [bodies] if bodies else []:
        p = _over(p, group, shadow, glow)
    return p


def _over(p: np.ndarray, bodies: Sequence[Body], shadow: float, glow: float) -> np.ndarray:
    high, wide = p.shape[:2]
    made = drawn(bodies, high, wide)
    if made is None:
        return p
    image, left, top = made.image, made.left, made.top
    side, (tall, broad) = min(high, wide), image.shape[:2]
    if made.bend is not None:
        x, y = np.meshgrid(np.arange(left, left + broad, dtype=np.float32), np.arange(top, top + tall, dtype=np.float32))
        behind = cv2.remap(p, x - made.bend[..., 0] * side * BENDS, y + made.bend[..., 1] * side * BENDS, cv2.INTER_LINEAR, borderMode=cv2.BORDER_REFLECT_101)
        p = p.copy()
        p[top : top + tall, left : left + broad] = behind
    if shadow > 0 or glow > 0:
        wider = math.ceil(side * (0.09 if glow > 0 else 0.055))
        a, b, c, d = max(0, left - wider), max(0, top - wider), min(wide, left + broad + wider), min(high, top + tall + wider)
        room = cv2.copyMakeBorder(image, top - b, d - top - tall, left - a, c - left - broad, cv2.BORDER_CONSTANT, value=(0, 0, 0, 0))
        out = p.copy()
        part = out[b:d, a:c]
        if shadow > 0:
            fall = round(side * 0.018)
            dark = soft(cv2.copyMakeBorder(room[: d - b - fall, : c - a, 3], fall, 0, 0, 0, cv2.BORDER_CONSTANT, value=0) if fall else room[..., 3], side * 0.018)
            part[:] = _shaded(part, dark, shadow)
        if glow > 0:
            light = cv2.addWeighted(soft(room[..., :3], side * 0.012), 0.6 * glow, soft(room[..., :3], side * 0.04), 0.9 * glow, 0)
            part[:] = screen(part, light)
        part[:] = laid(part, room)
        return out
    out = p.copy()
    out[top : top + tall, left : left + broad] = laid(out[top : top + tall, left : left + broad], image)
    return out


def _shaded(part: np.ndarray, dark: np.ndarray, much: float) -> np.ndarray:
    left = cv2.subtract(np.full_like(dark, 255), cv2.convertScaleAbs(dark, alpha=much))
    return cv2.multiply(part, cv2.merge([left] * 3), scale=1 / 255)


# Flat pictures in space


def corners(wide: float, high: float) -> np.ndarray:
    """Of a flat thing: left top, right top, right bottom, left bottom."""
    return np.array([(-wide / 2, high / 2, 0.0), (wide / 2, high / 2, 0.0), (wide / 2, -high / 2, 0.0), (-wide / 2, -high / 2, 0.0)])


def facing(pose: np.ndarray) -> float:
    """How much the front of a flat thing looks at the camera: 1 is straight at it, less than 0 is away."""
    look = pose[:3, :3] @ (0, 0, 1)
    way = np.array((0, 0, FAR)) - pose[:3, 3]
    return float(look @ way / max(1e-9, np.linalg.norm(look) * np.linalg.norm(way)))


def laid_on(p: np.ndarray, picture: np.ndarray, wide: float, high: float, pose: np.ndarray, light: float = 1.0, outline: np.ndarray | None = None,
            solid: float = 1.0, mask: np.ndarray | None = None) -> np.ndarray:  # fmt: skip
    """A picture on a flat thing of this size, changed in `p` itself. `outline` (n × 2) are its edges when it is no plain
    rectangle. `mask` says what of the picture is there, as large as it is, and then nothing is cut off."""
    down, across = p.shape[:2]
    points = placed(corners(wide, high), pose)
    if points[:, 2].max() >= FAR - NEAR:
        return p
    spots = seen(points, down, across)
    edge = spots if outline is None else seen(placed(np.column_stack([outline, np.zeros(len(outline))]), pose), down, across)
    left, top = (max(0, math.floor(v) - 1) for v in edge.min(0))
    right, bottom = (min(most, math.ceil(v) + 2) for v, most in zip(edge.max(0), (across, down)))
    if right - left < 1 or bottom - top < 1:
        return p
    h, w = picture.shape[:2]
    size = abs(cv2.contourArea(np.float32(spots)))
    step = math.sqrt(h * w / max(4.0, size))
    if step > 1.5:  # smaller first, or fine lines shimmer
        picture = cv2.resize(picture, (max(2, round(w / step)), max(2, round(h / step))), interpolation=cv2.INTER_AREA)
        mask = cv2.resize(mask, picture.shape[1::-1], interpolation=cv2.INTER_AREA) if mask is not None else None
        h, w = picture.shape[:2]
    to = cv2.getPerspectiveTransform(np.float32([(0, 0), (w, 0), (w, h), (0, h)]) - 0.5, np.float32(spots - (left, top)))
    room = (right - left, bottom - top)
    film = cv2.warpPerspective(picture, to, room, flags=cv2.INTER_LINEAR, borderMode=cv2.BORDER_REPLICATE)
    if light != 1:
        film = cv2.convertScaleAbs(film, alpha=light)
    if mask is None:
        there = np.zeros(room[::-1], np.uint8)
        cv2.fillPoly(there, [np.round((edge - (left, top)) * 16).astype(np.int32)], 255, cv2.LINE_AA, 4)
    else:
        there = cv2.warpPerspective(mask, to, room, flags=cv2.INTER_LINEAR)
    if solid < 1:
        there = cv2.convertScaleAbs(there, alpha=solid)
    part = p[top:bottom, left:right]
    part[:] = masked(part, film, there)
    return p
