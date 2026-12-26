"""Reads 3D files of the user: .glb, .gltf, .obj, .stl and .ply.

Everything is read here, as numbers and pictures, and nothing in a file is ever run. A file can name others (its colors
and pictures): only files in its own folder are opened. Where a file breaks the rules, the user gets a message."""

import base64
import hashlib
import json
import logging
import math
import re
import struct
import zipfile
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote

import cv2
import numpy as np
from PySide6.QtCore import QBuffer, QByteArray, QIODevice
from PySide6.QtGui import QImageReader

from ..core.paths import shapes_dir
from ..plan.schema import new_id
from ..project.model import MediaItem
from .mesh import Mesh, centered, flat_normals

log = logging.getLogger(__name__)
TYPES = (".glb", ".gltf", ".obj", ".stl", ".ply")
MOST_BYTES = 250_000_000
MOST_FACES = 4_000_000  # in a file
DRAWN_FACES = 60_000  # more are made simpler, or the preview would stand still
MOST_PIXELS = 70_000_000  # of a picture on it
SHEET = 2048  # pixels of the side of the picture with all its pictures
SHARP = math.cos(math.radians(38))  # sides with a larger angle between them have an edge
PICTURES = (".png", ".jpg", ".jpeg", ".bmp", ".webp", ".tga", ".tif", ".tiff")
NOT_ONE = "The file is damaged or is not really a 3D model."
TOO_LARGE = "This 3D model is too large. Export it with fewer details."
PACKED = "This 3D model is packed in a way that ForgeCut can't read. Export it again without compression."


class ModelError(Exception):
    """The message is written for the user."""


GRAY = (0.78, 0.78, 0.78)


@dataclass(frozen=True, eq=False)
class Paint:
    """What a part is painted with."""

    color: tuple[float, float, float] = GRAY  # blue, green, red, as they are seen
    picture: np.ndarray | None = None  # blue, green, red


@dataclass
class Piece:
    points: np.ndarray
    faces: np.ndarray
    normals: np.ndarray | None = None
    places: np.ndarray | None = None
    colors: np.ndarray | None = None
    paint: Paint = field(default_factory=Paint)


def read(path: Path) -> Mesh:
    """The model with its middle at 0 and its largest side 1 long."""
    path = Path(path)
    try:
        if path.stat().st_size > MOST_BYTES:
            raise ModelError(TOO_LARGE)
        pieces = {".glb": _gltf, ".gltf": _gltf, ".obj": _obj, ".stl": _stl, ".ply": _ply}[path.suffix.lower()](path)
        return _together(pieces)
    except ModelError:
        raise
    except OSError as e:
        raise ModelError("The file can't be read.") from e
    except (KeyError, IndexError, ValueError, TypeError, AttributeError, struct.error, RecursionError, OverflowError, cv2.error) as e:
        raise ModelError(NOT_ONE) from e
    except MemoryError as e:
        raise ModelError(TOO_LARGE) from e


# Kept for the next time

WAY = 1  # another number when models are read in another way, so the old copies are not used


def load(item: MediaItem) -> Mesh | None:
    """The model of a file of the project. Reading a large one takes seconds, so a copy is kept. None when it can't be read."""
    file = copy_of(item)
    try:
        with np.load(file, allow_pickle=False) as kept:
            has = lambda name: kept[name] if name in kept else None  # noqa: E731
            return Mesh(kept["points"], kept["faces"], kept["normals"], np.zeros(len(kept["points"]), np.float32), has("places"), has("colors"), has("texture"))
    except (OSError, ValueError, KeyError, EOFError, zipfile.BadZipFile):
        pass
    try:
        mesh = read(item.path)
    except ModelError as e:
        log.warning("Can't read %s: %s", item.path, e)
        return None
    keep(item, mesh)
    return mesh


def copy_of(item: MediaItem) -> Path:
    return shapes_dir() / f"{hashlib.sha1(f'{item.path}|{item.size}|{item.modified}|{WAY}'.encode()).hexdigest()}.npz"


def keep(item: MediaItem, mesh: Mesh) -> None:
    file = copy_of(item)
    draft = file.with_name(f"{file.stem}.{new_id()}.part.npz")
    try:
        np.savez(draft, **{name: value for name in ("points", "faces", "normals", "places", "colors", "texture") if (value := getattr(mesh, name)) is not None})
        draft.replace(file)
    except OSError as e:  # such as a full drive
        log.warning("Could not keep a copy of %s: %s", item.path, e)
        draft.unlink(missing_ok=True)


# From pieces to one


def _together(pieces: Sequence[Piece]) -> Mesh:
    pieces = [p for p in (_checked(p) for p in pieces) if len(p.faces)]
    if not pieces:
        raise ModelError("There are no surfaces in this 3D model.")
    if sum(len(p.faces) for p in pieces) > MOST_FACES:
        raise ModelError(TOO_LARGE)
    texture = None
    if any(p.paint.picture is not None and p.places is not None for p in pieces):
        texture = _one_sheet(pieces)
    count = np.cumsum([0, *(len(p.points) for p in pieces)])
    points = np.concatenate([p.points for p in pieces]).astype(np.float64)
    faces = np.concatenate([p.faces + start for p, start in zip(pieces, count)]).astype(np.int32)
    places = np.concatenate([p.places for p in pieces]).astype(np.float32) if texture is not None else None
    colors = None
    if any(p.colors is not None for p in pieces) or (texture is None and any(p.paint.color != GRAY for p in pieces)):
        paint = lambda p: (1.0, 1.0, 1.0) if texture is not None else p.paint.color  # noqa: E731
        colors = np.concatenate([(p.colors if p.colors is not None else np.ones((len(p.points), 3))) * paint(p) for p in pieces]).astype(np.float32)
    low, high = points.min(0), points.max(0)
    points = (points - (low + high) / 2) / max(1e-12, float((high - low).max()))
    normals = [p.normals for p in pieces]
    if any(n is None for n in normals):
        points, faces, normals, places, colors = _rounded(points, faces, places, colors)
    else:
        normals = np.concatenate(normals).astype(np.float64)
    if len(faces) > DRAWN_FACES:
        points, faces, normals, places, colors = _lighter(points, faces, normals, places, colors)
    if not _closed(points, faces):  # both sides are seen: leaves, cloth, or a file with sides that are the wrong way around
        start = len(points)
        points, normals = np.concatenate([points, points]), np.concatenate([normals, -normals])
        faces = np.concatenate([faces, faces[:, ::-1] + start])
        places, colors = (np.concatenate([v, v]) if v is not None else None for v in (places, colors))
    if not len(faces):
        raise ModelError("There are no surfaces in this 3D model.")
    long = np.linalg.norm(normals, axis=1, keepdims=True)
    normals = np.where(long > 1e-9, normals / np.maximum(1e-9, long), (0, 0, 1))
    mesh = Mesh(np.float32(points), np.int32(faces), np.float32(normals), np.zeros(len(points), np.float32), places, colors, texture)
    return centered(mesh)


def _checked(piece: Piece) -> Piece:
    points, faces = np.asarray(piece.points, np.float64).reshape(-1, 3), np.asarray(piece.faces, np.int64).reshape(-1, 3)
    if len(faces) and (faces.min() < 0 or faces.max() >= len(points)):
        raise ModelError(NOT_ONE)
    fine = np.isfinite(points).all(1) & (np.abs(points) < 1e12).all(1)
    if not fine.all():
        faces, points = faces[fine[faces].all(1)], np.where(fine[:, None], points, 0)
    used = np.zeros(len(points), bool)
    used[faces] = True
    if not used.all():  # points without a surface would move the middle
        numbers = np.cumsum(used) - 1
        faces, points = numbers[faces], points[used]
    keep = lambda v, wide: None if v is None else np.nan_to_num(np.asarray(v, np.float64).reshape(-1, wide)[used])  # noqa: E731
    return Piece(points, faces, keep(piece.normals, 3), keep(piece.places, 2), keep(piece.colors, 3), piece.paint)


MIX = np.array([0x9E3779B97F4A7C15, 0xC2B2AE3D27D4EB4F, 0x165667B19E3779F9, 0xD6E8FEB86659FD93, 0xFF51AFD7ED558CCD, 0xC4CEB9FE1A85EC53, 0x94D049BB133111EB, 0xBF58476D1CE4E5B9], np.uint64)


def _alike(rows: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Rows of whole numbers: where each different one is first, and which of these every row is. Much faster than sorting the rows themselves."""
    one = np.zeros(len(rows), np.uint64)
    for k in range(rows.shape[1]):
        one = (one ^ (one >> np.uint64(29))) * MIX[-1] + rows[:, k].astype(np.uint64) * MIX[k]
    _, first, numbers = np.unique(one, return_index=True, return_inverse=True)
    return first, numbers.reshape(-1)


def _rounded(points, faces, places, colors):
    """Finds out which edges are sharp, for a file that doesn't say so."""
    welded = _alike(np.round(points * 20000).astype(np.int64))[1][faces]
    middle = np.zeros((int(welded.max()) + 1, 3))
    middle[welded.ravel()] = points[faces.ravel()]
    a, b, c = (points[faces[:, n]] for n in range(3))
    flat = np.cross(b - a, c - a)
    flat /= np.maximum(1e-15, np.linalg.norm(flat, axis=1, keepdims=True))
    soft = flat_normals(middle, welded)[welded]  # triangles × 3 corners × 3
    sharp = (soft * flat[:, None]).sum(2) < SHARP
    corners = np.where(sharp[..., None], flat[:, None], soft).reshape(-1, 3)
    old = faces.ravel()
    first, numbers = _alike(np.column_stack([old, np.round(corners * 200).astype(np.int64)]))
    old = old[first]
    return points[old], numbers.reshape(-1, 3).astype(np.int32), corners[first], places[old] if places is not None else None, colors[old] if colors is not None else None


def _lighter(points, faces, normals, places, colors):
    """The same shape with fewer triangles: points that are close together become one."""
    a, b, c = (points[faces[:, n]] for n in range(3))
    surface = float(np.linalg.norm(np.cross(b - a, c - a), axis=1).sum()) / 2
    fine = min(420.0, math.sqrt(DRAWN_FACES / max(1e-6, 2 * surface)) * 1.1)  # about two triangles for every small square of it
    looks = np.round(normals / np.maximum(1e-9, np.linalg.norm(normals, axis=1, keepdims=True)) * 1.4).astype(np.int64)
    more = [looks] + ([np.round(places * 48).astype(np.int64)] if places is not None else [])
    while True:
        first, numbers = _alike(np.column_stack([np.round(points * fine).astype(np.int64), *more]))
        now = numbers[faces]
        now = now[(now[:, 0] != now[:, 1]) & (now[:, 1] != now[:, 2]) & (now[:, 0] != now[:, 2])]
        if len(now):
            turned = np.argmin(now, axis=1)[:, None]
            now = np.take_along_axis(now, (turned + np.arange(3)) % 3, axis=1)
            now = now[np.sort(_alike(now)[0])]
        if len(now) <= DRAWN_FACES or fine < 12:
            return points[first], now[:DRAWN_FACES].astype(np.int32), normals[first], places[first] if places is not None else None, colors[first] if colors is not None else None
        fine *= max(0.5, min(0.92, math.sqrt(DRAWN_FACES / len(now))))


def _closed(points: np.ndarray, faces: np.ndarray) -> bool:
    """Whether almost every edge has a triangle on both sides, and they look the same way."""
    f = _alike(np.round(points * 5000).astype(np.int64))[1][faces].astype(np.int64)
    f = f[(f[:, 0] != f[:, 1]) & (f[:, 1] != f[:, 2]) & (f[:, 0] != f[:, 2])]
    if not len(f):
        return False
    a, b = np.concatenate([f[:, 0], f[:, 1], f[:, 2]]), np.concatenate([f[:, 1], f[:, 2], f[:, 0]])
    many = int(f.max()) + 1
    there, back = np.unique(a * many + b), np.unique(b * many + a)
    return len(np.setxor1d(there, back, assume_unique=True)) < 0.01 * len(there)


def _one_sheet(pieces: list[Piece]) -> np.ndarray:
    """All pictures of the model in one. The places in it are changed in the pieces."""
    paints: dict[int, tuple[Paint, list[Piece]]] = {}
    for piece in pieces:
        paints.setdefault(id(piece.paint), (piece.paint, []))[1].append(piece)
    many = sum(p.picture is not None for p, _ in paints.values())
    side = SHEET if many == 1 else SHEET // 2 if many <= 4 else SHEET // 4 if many <= 16 else SHEET // 8
    cells = []
    for paint, mine in paints.values():
        if paint.picture is None or any(p.places is None for p in mine):
            cells.append((np.full((8, 8, 3), np.round(np.float32(paint.color) * 255), np.uint8), None, mine))
            continue
        reach = np.ones(2)
        for piece in mine:  # a picture can be there several times, side by side
            corners = piece.places[piece.faces]
            first = np.floor(corners.min(1) + 1e-4)
            if first.any():
                old = piece.faces.ravel()
                piece.points = piece.points[old]
                piece.normals, piece.colors = (v[old] if v is not None else None for v in (piece.normals, piece.colors))
                piece.places = (corners - first[:, None]).reshape(-1, 2)
                piece.faces = np.arange(len(old)).reshape(-1, 3)
            reach = np.maximum(reach, piece.places.max(0) if len(piece.places) else 1)
        times = np.minimum(4, np.ceil(reach - 1e-3)).astype(int)
        picture = paint.picture
        by = min(1.0, side / max(picture.shape[1] * times[0], picture.shape[0] * times[1]))
        if by < 1:
            picture = cv2.resize(picture, (max(4, round(picture.shape[1] * by)), max(4, round(picture.shape[0] * by))), interpolation=cv2.INTER_AREA)
        if paint.color != (1.0, 1.0, 1.0):
            picture = np.clip(np.round(picture * np.float32(paint.color)), 0, 255).astype(np.uint8)
        cells.append((np.tile(picture, (times[1], times[0], 1)), times, mine))
    edge, spots, x, y, tall = 4, {}, 0, 0, 0
    order = sorted(range(len(cells)), key=lambda k: -cells[k][0].shape[0])
    wide = max(SHEET, max(c[0].shape[1] for c in cells) + 2 * edge) if len(cells) > 1 else cells[0][0].shape[1] + 2 * edge
    for k in order:
        h, w = cells[k][0].shape[0] + 2 * edge, cells[k][0].shape[1] + 2 * edge
        if x + w > wide:
            x, y, tall = 0, y + tall, 0
        spots[k], x, tall = (x, y), x + w, max(tall, h)
    sheet = np.full((y + tall, wide, 3), 200, np.uint8)
    for k, (picture, times, mine) in enumerate(cells):
        (left, top), (h, w) = spots[k], picture.shape[:2]
        sheet[top : top + h + 2 * edge, left : left + w + 2 * edge] = cv2.copyMakeBorder(picture, *[edge] * 4, cv2.BORDER_REPLICATE)
        for piece in mine:
            inside = np.full((len(piece.points), 2), 0.5) if times is None else np.clip(piece.places / times, 0, 1)
            piece.places = (inside * (w, h) + (left + edge, top + edge)) / (sheet.shape[1], sheet.shape[0])
    return sheet


# Pictures and files next to it


def _beside(folder: Path, name: str) -> Path | None:
    """A file that the model names, but only when it is in the folder of the model."""
    parts = [p for p in re.split(r"[\\/]+", name.strip().strip('"')) if p not in ("", ".", "..")]
    if not parts or any(":" in p or "\0" in p for p in parts):
        parts = parts[-1:] if parts and ":" not in parts[-1] and "\0" not in parts[-1] else []
    for path in (folder.joinpath(*parts), folder / parts[-1]) if parts else ():
        if path.is_file() and path.resolve().is_relative_to(folder.resolve()) and path.stat().st_size <= MOST_BYTES:
            return path
    return None


def _picture(data: bytes) -> np.ndarray | None:
    """Blue, green, red. None when it can't be read: the model is then shown without it."""
    kept = QByteArray(data)
    buffer = QBuffer(kept)
    buffer.open(QIODevice.OpenModeFlag.ReadOnly)
    size = QImageReader(buffer).size()
    if size.isValid() and size.width() * size.height() > MOST_PIXELS:
        return None
    try:
        return cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
    except cv2.error:
        return None


def _seen(linear: np.ndarray) -> np.ndarray:
    """How light is stored in glTF, to how it is shown."""
    v = np.clip(np.asarray(linear, np.float64), 0, 1)
    return np.where(v <= 0.0031308, v * 12.92, 1.055 * v ** (1 / 2.4) - 0.055)


# glTF

NUMBERS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4, "MAT4": 16}
KINDS = {5120: np.int8, 5121: np.uint8, 5122: np.int16, 5123: np.uint16, 5125: np.uint32, 5126: np.float32}


def _gltf(path: Path) -> list[Piece]:
    data, blob = path.read_bytes(), None
    if data[:4] == b"glTF":
        if struct.unpack_from("<I", data, 4)[0] != 2:
            raise ModelError("This 3D model has an old format. Save it as glTF 2.0.")
        at, text = 12, b""
        while at + 8 <= len(data):
            size, kind = struct.unpack_from("<II", data, at)
            chunk = data[at + 8 : at + 8 + size]
            text, blob = (chunk if kind == 0x4E4F534A else text), (chunk if kind == 0x004E4942 and blob is None else blob)
            at += 8 + size
        data = text
    return _Gltf(json.loads(data), blob, path.parent).pieces()


class _Gltf:
    def __init__(self, doc: dict, blob: bytes | None, folder: Path):
        self.doc, self.blob, self.folder = doc, blob, folder
        self._buffers: dict[int, bytes] = {}
        self._paints: dict = {}
        self._pictures: dict[int, np.ndarray | None] = {}
        if set(doc.get("extensionsRequired", ())) & {"KHR_draco_mesh_compression", "EXT_meshopt_compression"}:
            raise ModelError(PACKED)

    def file(self, uri: str) -> bytes:
        if uri.startswith("data:"):
            return base64.b64decode(uri.partition(",")[2])
        found = _beside(self.folder, unquote(uri))
        if found is None:
            raise ModelError("A file that belongs to this 3D model is missing. Keep all of its files in one folder, or export it as .glb.")
        return found.read_bytes()

    def buffer(self, number: int) -> bytes:
        if number not in self._buffers:
            uri = self.doc["buffers"][number].get("uri")
            self._buffers[number] = self.file(uri) if uri else self.blob or b""
        return self._buffers[number]

    def view(self, number: int, start: int, kind, count: int, wide: int) -> np.ndarray:
        view = self.doc["bufferViews"][number]
        step = view.get("byteStride") or np.dtype(kind).itemsize * wide
        return np.ndarray((count, wide), np.dtype(kind).newbyteorder("<"), self.buffer(view["buffer"]), view.get("byteOffset", 0) + start, (step, np.dtype(kind).itemsize))

    def numbers(self, number: int, whole: bool = False) -> np.ndarray:
        a = self.doc["accessors"][number]
        count, wide, kind = int(a["count"]), NUMBERS[a["type"]], KINDS[a["componentType"]]
        if not 0 <= count <= 3 * MOST_FACES:
            raise ModelError(TOO_LARGE)
        values = self.view(a["bufferView"], a.get("byteOffset", 0), kind, count, wide) if "bufferView" in a else np.zeros((count, wide), kind)
        if some := a.get("sparse"):
            values, at, new = values.copy(), some["indices"], some["values"]
            rows = self.view(at["bufferView"], at.get("byteOffset", 0), KINDS[at["componentType"]], int(some["count"]), 1)[:, 0]
            values[rows] = self.view(new["bufferView"], new.get("byteOffset", 0), kind, int(some["count"]), wide)
        if whole:
            return values.astype(np.int64)
        values = values.astype(np.float64)
        return np.maximum(-1, values / np.iinfo(kind).max) if a.get("normalized") and kind != np.float32 else values

    def picture(self, texture: dict | None) -> np.ndarray | None:
        if not texture:
            return None
        found = self.doc["textures"][texture["index"]]
        number = found.get("source", found.get("extensions", {}).get("EXT_texture_webp", {}).get("source"))
        if number is None:
            return None
        if number not in self._pictures:
            image = self.doc["images"][number]
            try:
                if "bufferView" in image:
                    view = self.doc["bufferViews"][image["bufferView"]]
                    start = view.get("byteOffset", 0)
                    data = self.buffer(view["buffer"])[start : start + view["byteLength"]]
                else:
                    data = self.file(image["uri"])
                self._pictures[number] = _picture(data)
            except ModelError:  # without the picture it is still worth seeing
                self._pictures[number] = None
        return self._pictures[number]

    def paint(self, number: int | None) -> tuple[Paint, dict, bool]:
        """How it is painted, how the picture is moved on it, and whether it can be seen at all."""
        if number not in self._paints:
            m = self.doc["materials"][number] if number is not None else {}
            basic = m.get("pbrMetallicRoughness", {})
            color, texture = basic.get("baseColorFactor", (1, 1, 1, 1)), basic.get("baseColorTexture")
            if (old := m.get("extensions", {}).get("KHR_materials_pbrSpecularGlossiness")) and not basic:
                color, texture = old.get("diffuseFactor", (1, 1, 1, 1)), old.get("diffuseTexture")
            seen = tuple(float(v) for v in _seen(color[:3])[::-1])
            there = m.get("alphaMode", "OPAQUE") != "BLEND" or color[3] > 0.04
            self._paints[number] = Paint(seen, self.picture(texture)), texture or {}, there
        return self._paints[number]

    def pieces(self) -> list[Piece]:
        doc, found, nodes = self.doc, [], self.doc.get("nodes", [])
        scenes = doc.get("scenes") or [{"nodes": range(len(nodes))}]
        waiting = [(n, np.eye(4), 0) for n in scenes[doc.get("scene", 0)].get("nodes", ())]
        seen = 0
        while waiting:
            number, above, deep = waiting.pop()
            node, seen = nodes[number], seen + 1
            if deep > 200 or seen > 200_000:
                raise ModelError(NOT_ONE)
            pose = above @ _pose(node)
            waiting += [(n, pose, deep + 1) for n in node.get("children", ())]
            if "mesh" in node:
                for part in doc["meshes"][node["mesh"]]["primitives"]:
                    found += self.part(part, np.eye(4) if "skin" in node else pose)
                if sum(len(p.faces) for p in found) > MOST_FACES:
                    raise ModelError(TOO_LARGE)
        return found

    def part(self, part: dict, pose: np.ndarray) -> list[Piece]:
        has, mode = part["attributes"], part.get("mode", 4)
        if part.get("extensions", {}).keys() & {"KHR_draco_mesh_compression"}:
            raise ModelError(PACKED)
        paint, texture, there = self.paint(part.get("material"))
        if mode not in (4, 5, 6) or "POSITION" not in has or not there:
            return []
        points = self.numbers(has["POSITION"])
        order = self.numbers(part["indices"], True)[:, 0] if "indices" in part else np.arange(len(points))
        if mode == 4:
            faces = order[: len(order) // 3 * 3].reshape(-1, 3)
        elif mode == 5:
            faces = np.column_stack([order[:-2], order[1:-1], order[2:]])
            faces[1::2] = faces[1::2][:, [1, 0, 2]]
        else:
            faces = np.column_stack([np.full(max(0, len(order) - 2), order[0]), order[1:-1], order[2:]])
        normals = self.numbers(has["NORMAL"]) if "NORMAL" in has else None
        colors = _seen(self.numbers(has["COLOR_0"])[:, 2::-1]) if "COLOR_0" in has else None
        move = texture.get("extensions", {}).get("KHR_texture_transform", {})
        places = has.get(f"TEXCOORD_{move.get('texCoord', texture.get('texCoord', 0))}")
        places = self.numbers(places) if places is not None and paint.picture is not None else None
        if places is not None and move:
            turn, (sx, sy) = move.get("rotation", 0.0), move.get("scale", (1, 1))
            c, s = math.cos(turn), math.sin(turn)
            places = (places * (sx, sy)) @ np.array([(c, -s), (s, c)]) + move.get("offset", (0, 0))
        way = pose[:3, :3]
        points = points @ way.T + pose[:3, 3]
        if np.linalg.det(way) < 0:
            faces = faces[:, ::-1]
        if normals is not None:
            normals = normals @ np.linalg.pinv(way)
        return [Piece(points, faces, normals, places, colors, paint)]


def _pose(node: dict) -> np.ndarray:
    if "matrix" in node:
        return np.array(node["matrix"], np.float64).reshape(4, 4).T
    done = np.eye(4)
    x, y, z, w = np.array(node.get("rotation", (0, 0, 0, 1)), np.float64)
    turn = np.array([
        (1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)),
        (2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)),
        (2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)),
    ])  # fmt: skip
    done[:3, :3] = turn * np.array(node.get("scale", (1, 1, 1)), np.float64)
    done[:3, 3] = node.get("translation", (0, 0, 0))
    return done


# OBJ


def _obj(path: Path) -> list[Piece]:
    text = path.read_bytes().decode("utf-8", "replace").replace("\\\n", " ").replace("\\\r\n", " ")
    points, places, normals = [], [], []
    paints: dict[str, Paint] = {}
    parts: dict[str, list[int]] = {}
    corners: dict[str, int] = {}
    mine = parts.setdefault("", [])
    for line in text.splitlines():
        line = line.lstrip()
        if line.startswith("v "):
            points.append(line[2:].split())
        elif line.startswith("vt "):
            places.append(line[3:].split()[:2])
        elif line.startswith("vn "):
            normals.append(line[3:].split()[:3])
        elif line.startswith("f "):
            words = line[2:].split()
            if "-" in line:
                words = [_from_start(w, len(points), len(places), len(normals)) for w in words]
            at = [corners.setdefault(w, len(corners)) for w in words]
            for k in range(1, len(at) - 1):
                mine += (at[0], at[k], at[k + 1])
        elif line.startswith("usemtl"):
            mine = parts.setdefault(line[6:].strip(), [])
        elif line.startswith("mtllib"):
            if found := _beside(path.parent, line[6:]):
                paints |= _mtl(found)
    if not corners:
        return []
    numbers = np.zeros((len(corners), 3), np.int64)
    for word, k in corners.items():
        for n, one in enumerate(word.split("/")[:3]):
            numbers[k, n] = int(one) if one else 0
    if numbers[:, 0].min() < 1 or (numbers < 0).any():
        raise ModelError(NOT_ONE)
    all_points = np.array([p[:3] for p in points], np.float64)
    colors = np.array([p[3:6] for p in points], np.float64)[:, ::-1] if all(len(p) in (6, 7) for p in points) else None
    colors = colors / (255 if colors.max() > 1.01 else 1) if colors is not None and colors.size else None
    pick = lambda values, n, wide: np.array([v + ["0"] * (wide - len(v)) for v in values], np.float64)[numbers[:, n] - 1] if values and numbers[:, n].min() > 0 else None  # noqa: E731
    spots, looks = pick(places, 1, 2), pick(normals, 2, 3)
    if spots is not None:
        spots = np.column_stack([spots[:, 0], 1 - spots[:, 1]])  # up is down in pictures
    where = all_points[numbers[:, 0] - 1]
    shades = colors[numbers[:, 0] - 1] if colors is not None else None
    plain = Paint((1.0, 1.0, 1.0)) if colors is not None else Paint()
    return [Piece(where, np.array(faces).reshape(-1, 3), looks, spots, shades, paints.get(name, plain)) for name, faces in parts.items() if faces]


def _from_start(word: str, *many: int) -> str:
    """-1 is the last one so far."""
    return "/".join(str(int(one) + 1 + count) if one.startswith("-") else one for one, count in zip(word.split("/"), many))


def _mtl(path: Path) -> dict[str, Paint]:
    made, name = {}, None
    pictures: dict[str, np.ndarray | None] = {}
    for line in path.read_bytes().decode("utf-8", "replace").splitlines():
        words = line.split()
        if not words:
            continue
        if words[0] == "newmtl":
            name = line.strip()[6:].strip()
            made[name] = Paint()
        elif name is not None and words[0] == "Kd" and len(words) >= 4:
            made[name] = Paint(tuple(min(1.0, max(0.0, float(v))) for v in words[3:0:-1]), made[name].picture)
        elif name is not None and words[0].lower() == "map_kd" and len(words) > 1:
            file = words[-1] if words[1].startswith("-") else line.strip()[6:].strip()
            if file not in pictures:
                found = _beside(path.parent, file)
                pictures[file] = _picture(found.read_bytes()) if found and found.suffix.lower() in PICTURES else None
            if pictures[file] is not None:
                dark = max(made[name].color) < 0.02  # some programs write black and mean the picture
                made[name] = Paint((1.0, 1.0, 1.0) if dark or made[name].color == GRAY else made[name].color, pictures[file])
    return made


# STL and PLY


def _stl(path: Path) -> list[Piece]:
    data = path.read_bytes()
    count = struct.unpack_from("<I", data, 80)[0] if len(data) >= 84 else 0
    if count and len(data) >= 84 + 50 * count:
        if count > MOST_FACES:
            raise ModelError(TOO_LARGE)
        points = np.ndarray((count, 9), "<f4", data, 96, (50, 4)).reshape(-1, 3)
    else:
        found = re.findall(rb"vertex\s+(\S+)\s+(\S+)\s+(\S+)", data)
        points = np.array(found[: len(found) // 3 * 3], dtype="S32").astype(np.float64)
    points = np.asarray(points, np.float32).reshape(-1, 3)
    first, numbers = _alike((points + 0.0).view(np.int32))  # the corners of triangles are in it again and again
    return [Piece(points[first][:, (0, 2, 1)] * (1, 1, -1), numbers.reshape(-1, 3))]  # in these files z is up


PLY = {
    "char": "i1", "int8": "i1", "uchar": "u1", "uint8": "u1", "short": "i2", "int16": "i2", "ushort": "u2", "uint16": "u2",
    "int": "i4", "int32": "i4", "uint": "u4", "uint32": "u4", "float": "f4", "float32": "f4", "double": "f8", "float64": "f8",
}  # fmt: skip


def _ply(path: Path) -> list[Piece]:
    data = path.read_bytes()
    end = re.search(rb"end_header[ \t]*\r?\n", data)
    if not data.startswith(b"ply") or not end:
        raise ModelError(NOT_ONE)
    kind, elements = "", []
    for line in data[: end.start()].decode("ascii", "replace").splitlines():
        words = line.split()
        if words[:1] == ["format"]:
            kind = words[1]
        elif words[:1] == ["element"]:
            elements.append((words[1], int(words[2]), []))
            if not 0 <= elements[-1][1] <= 3 * MOST_FACES:
                raise ModelError(TOO_LARGE)
        elif words[:1] == ["property"]:
            elements[-1][2].append((words[-1], [PLY[w] for w in words[2:4]] if words[1] == "list" else PLY[words[1]]))
    read = _ply_text if kind == "ascii" else _ply_numbers
    found = read(data[end.end() :], elements, ">" if "big" in kind else "<")
    values, order = found["vertex"]
    column = lambda names: np.column_stack([values[n] for n in names]).astype(np.float64) if all(n in values for n in names) else None  # noqa: E731
    points, colors = column("xyz"), column(("blue", "green", "red"))
    if colors is not None and values["red"].dtype.kind != "f":
        colors = colors / 255
    elif colors is not None and kind == "ascii" and colors.max(initial=0) > 1.01:
        colors = colors / 255
    faces = found.get("face", ({}, np.zeros((0, 3))))[1]
    return [Piece(points, faces, column(("nx", "ny", "nz")), None, colors, Paint((1.0, 1.0, 1.0)) if colors is not None else Paint())]


def _fan(lines: Sequence[Sequence[int]]) -> np.ndarray:
    made = []
    for line in lines:
        for k in range(1, len(line) - 1):
            made += (line[0], line[k], line[k + 1])
    return np.array(made, np.int64).reshape(-1, 3)


def _is_faces(name: str) -> bool:
    return name in ("vertex_indices", "vertex_index")


def _ply_text(data: bytes, elements, _) -> dict:
    lines, at, found = data.decode("ascii", "replace").splitlines(), 0, {}
    lines = [l for l in lines if l.strip()]
    for name, count, has in elements:
        rows, at = lines[at : at + count], at + count
        if len(rows) < count:
            raise ModelError(NOT_ONE)
        if any(isinstance(kind, list) for _, kind in has):
            faces = []
            for row in rows:
                words, k = row.split(), 0
                for key, kind in has:
                    if isinstance(kind, list):
                        many = int(words[k])
                        if _is_faces(key):
                            faces.append([int(w) for w in words[k + 1 : k + 1 + many]])
                        k += many + 1
                    else:
                        k += 1
            found[name] = ({}, _fan(faces))
        else:
            table = np.array([row.split()[: len(has)] for row in rows], np.float64).reshape(count, len(has))
            found[name] = ({key: table[:, k] for k, (key, _) in enumerate(has)}, None)
    return found


def _ply_numbers(data: bytes, elements, order: str) -> dict:
    at, found = 0, {}
    for name, count, has in elements:
        if not any(isinstance(kind, list) for _, kind in has):
            row = np.dtype([(key, order + kind) for key, kind in has])
            table = np.frombuffer(data, row, count, at)
            found[name], at = ({key: table[key] for key, _ in has}, None), at + row.itemsize * count
            continue
        if count == 0:
            found[name] = ({}, np.zeros((0, 3), np.int64))
            continue
        fields, spot = [], at  # as if all lists are as long as in the first row: usually they are
        for key, kind in has:
            if isinstance(kind, list):
                many = int(np.frombuffer(data, order + kind[0], 1, spot)[0])
                if not 0 <= many < 10000:
                    raise ModelError(NOT_ONE)
                fields += [(key + "#", order + kind[0]), (key, order + kind[1], (many,))]
                spot += np.dtype(kind[0]).itemsize + np.dtype(kind[1]).itemsize * many
            else:
                fields.append((key, order + kind))
                spot += np.dtype(kind).itemsize
        row = np.dtype(fields)
        mine = next((key for key, kind in has if isinstance(kind, list) and _is_faces(key)), None)
        if at + row.itemsize * count <= len(data):
            table = np.frombuffer(data, row, count, at)
            if all((table[key + "#"] == table.dtype[key].shape[0]).all() for key, kind in has if isinstance(kind, list)):
                lines = table[mine].astype(np.int64) if mine else np.zeros((count, 3), np.int64)
                faces = np.concatenate([lines[:, [0, k, k + 1]] for k in range(1, lines.shape[1] - 1)]) if lines.shape[1] > 2 else np.zeros((0, 3), np.int64)
                found[name], at = ({}, faces), at + row.itemsize * count
                continue
        faces = []
        for _ in range(count):
            for key, kind in has:
                if isinstance(kind, list):
                    many = int(np.frombuffer(data, order + kind[0], 1, at)[0])
                    at += np.dtype(kind[0]).itemsize
                    if key == mine:
                        faces.append(np.frombuffer(data, order + kind[1], many, at).tolist())
                    at += np.dtype(kind[1]).itemsize * many
                else:
                    at += np.dtype(kind).itemsize
        found[name] = ({}, _fan(faces))
    return found
