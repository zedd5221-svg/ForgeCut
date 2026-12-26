"""Small 3D files, made here number by number. Nobody else's models are used."""

import json
import struct
from pathlib import Path

import cv2
import numpy as np


def cube(size=2.0, sides=6):
    """24 points: every side has its own. The first `sides` sides."""
    points, normals, places, faces = [], [], [], []
    for axis, way in ((2, 1), (0, 1), (2, -1), (0, -1), (1, 1), (1, -1))[:sides]:
        normal = np.eye(3)[axis] * way
        up = np.array((0, 1, 0)) if axis != 1 else np.array((0, 0, -way))
        right = np.cross(up, normal)
        start = len(points)
        for x, y in ((-1, 1), (-1, -1), (1, -1), (1, 1)):
            points.append((normal + right * x + up * y) * size / 2)
            normals.append(normal)
            places.append(((x + 1) / 2, (1 - y) / 2))
        faces += [(start, start + 1, start + 2), (start, start + 2, start + 3)]
    return np.float32(points), np.float32(normals), np.float32(places), np.array(faces)


def ball(rings=24, around=48):
    """The points are shared, without directions."""
    a, b = np.meshgrid(np.linspace(0, np.pi, rings + 1), np.arange(around) / around * 2 * np.pi, indexing="ij")
    points = np.stack([np.sin(a) * np.cos(b), np.cos(a), -np.sin(a) * np.sin(b)], -1).reshape(-1, 3)
    k = np.arange(rings * around).reshape(rings, around)
    right = np.roll(k, -1, axis=1)
    faces = np.concatenate([np.stack([k, k + around, right + around], -1).reshape(-1, 3), np.stack([k, right + around, right], -1).reshape(-1, 3)])
    return points, faces


def checks(a=(40, 40, 230), b=(240, 240, 240), n=4, side=64) -> np.ndarray:
    """A chess board, blue green red. Its left top is `a`, with a green corner."""
    y, x = np.mgrid[0:side, 0:side] * n // side
    made = np.where(((x + y) % 2)[..., None], np.uint8(b), np.uint8(a)).astype(np.uint8)
    made[: side // 8, : side // 8] = (30, 200, 30)
    return made


def png(picture) -> bytes:
    return cv2.imencode(".png", picture)[1].tobytes()


def gltf(path: Path, packed=True, **more) -> Path:
    """A cube with a chess board, and a small red one on top of it. As .glb, or with files beside it."""
    points, normals, places, faces = cube()
    together = np.column_stack([points, normals, places]).astype("<f4").tobytes()  # one after the other for each point
    order, picture = faces.astype("<u2").tobytes(), png(checks())
    blob, views = b"", []
    for part, step in ((together, 32), (order, 0), (picture, 0)):
        views.append({"buffer": 0, "byteOffset": len(blob), "byteLength": len(part)} | ({"byteStride": step} if step else {}))
        blob += part + b"\0" * (-len(part) % 4)
    look = lambda start, kind: {"bufferView": 0, "byteOffset": start, "componentType": 5126, "count": 24, "type": kind}  # noqa: E731
    has = {"POSITION": 0, "NORMAL": 1, "TEXCOORD_0": 2}
    doc = {
        "asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}],
        "nodes": [{"children": [1, 2], "scale": [3, 3, 3]}, {"mesh": 0}, {"mesh": 1, "translation": [0, 1.5, 0], "rotation": [0, 0.7071068, 0, 0.7071068], "scale": [0.5, 0.5, 0.5]}],
        "meshes": [{"primitives": [{"attributes": has, "indices": 3, "material": 0}]}, {"primitives": [{"attributes": has, "indices": 3, "material": 1}]}],
        "materials": [{"pbrMetallicRoughness": {"baseColorTexture": {"index": 0}}}, {"pbrMetallicRoughness": {"baseColorFactor": [1, 0, 0, 1]}}],
        "textures": [{"source": 0}], "images": [{"bufferView": 2, "mimeType": "image/png"}],
        "accessors": [look(0, "VEC3"), look(12, "VEC3"), look(24, "VEC2"), {"bufferView": 1, "componentType": 5123, "count": 36, "type": "SCALAR"}],
        "bufferViews": views, "buffers": [{"byteLength": len(blob)}],
    } | more  # fmt: skip
    if packed:
        text = json.dumps(doc).encode()
        text += b" " * (-len(text) % 4)
        path.write_bytes(struct.pack("<4sII", b"glTF", 2, 28 + len(text) + len(blob)) + struct.pack("<I4s", len(text), b"JSON") + text + struct.pack("<I4s", len(blob), b"BIN\0") + blob)
    else:
        (path.parent / "all numbers.bin").write_bytes(blob)
        doc["buffers"][0]["uri"] = "all%20numbers.bin"
        path.write_text(json.dumps(doc))
    return path


def obj(path: Path, picture="my picture.png", colors="colors.mtl") -> Path:
    """Four sides with a chess board, two that are blue. With squares, and numbers from the end."""
    cv2.imencode(".png", checks())[1].tofile(path.parent / "my picture.png")
    (path.parent / "colors.mtl").write_text(f"newmtl board\nKd 0.8 0.8 0.8\nmap_Kd {picture}\n\nnewmtl blue one\nKd 0 0 1\n")
    points, _, places, _ = cube()
    lines = [f"mtllib {colors}", "# made by a test"]
    for side in range(6):
        lines += [f"v {x} {y} {z}" for x, y, z in points[side * 4 : side * 4 + 4]] + [f"vt {u} {1 - v}" for u, v in places[side * 4 : side * 4 + 4]]
        lines += [f"usemtl {'board' if side < 4 else 'blue one'}", "f -4/-4 -3/-3 -2/-2 -1/-1"]
    path.write_text("\n".join(lines))
    return path


def stl(path: Path, points, faces, text=False) -> Path:
    corners = np.asarray(points, np.float32)[faces]
    if text:
        path.write_text("solid x\n" + "".join("facet normal 0 0 0\nouter loop\n" + "".join(f"vertex {a:e} {b:e} {c:e}\n" for a, b, c in t) + "endloop\nendfacet\n" for t in corners) + "endsolid x\n")
    else:
        rows = np.zeros(len(corners), np.dtype([("n", "<f4", 3), ("p", "<f4", (3, 3)), ("x", "<u2")]))
        rows["p"] = corners
        path.write_bytes(b"solid but not text".ljust(80) + struct.pack("<I", len(rows)) + rows.tobytes())
    return path


def ply(path: Path, kind="ascii", mixed=False) -> Path:
    """A cube with colors at its points: red on the left, green on the right. With squares, or also triangles."""
    points, *_ = cube()
    paint = np.where(points[:, :1] > 0, (0, 255, 0), (255, 0, 0)).astype(np.uint8)
    lines = [list(range(k, k + 4)) for k in range(0, 24, 4)]
    if mixed:
        lines[-1:] = [[20, 21, 22], [20, 22, 23]]
    head = f"ply\nformat {kind} 1.0\ncomment hi\nelement vertex 24\n" + "".join(f"property float {a}\n" for a in "xyz") + "".join(f"property uchar {c}\n" for c in ("red", "green", "blue"))
    head += f"element face {len(lines)}\nproperty list uchar int vertex_indices\nend_header\n"
    if kind == "ascii":
        body = "".join(f"{x} {y} {z} {r} {g} {b}\n" for (x, y, z), (r, g, b) in zip(points, paint)) + "".join(f"{len(l)} {' '.join(map(str, l))}\n" for l in lines)
        path.write_text(head + body)
    else:
        way = ">" if "big" in kind else "<"
        body = b"".join(struct.pack(way + "fff", *p) + bytes(c) for p, c in zip(points.tolist(), paint)) + b"".join(struct.pack(f"{way}B{len(l)}i", len(l), *l) for l in lines)
        path.write_bytes(head.encode() + body)
    return path
