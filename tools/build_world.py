"""Makes the map files in forgecut/assets/world from the free files of Natural Earth (public domain, naturalearthdata.com).

Only needed to make them again: python tools/build_world.py <folder with the four .zip files>
It reads nothing but numbers and names from them.
"""

import io
import json
import struct
import sys
import zipfile
from pathlib import Path

import cv2
import numpy as np

OUT = Path(__file__).resolve().parents[1] / "forgecut" / "assets" / "world"
FINE = 1000  # steps in a degree: about 100 m


def table(data: bytes) -> list[dict]:
    """The names in a .dbf file."""
    many, head, long = struct.unpack("<IHH", data[4:12])
    fields, at = [], 32
    while data[at] != 0x0D:
        fields.append((data[at : at + 11].split(b"\0")[0].decode(), data[at + 16]))
        at += 32
    rows = []
    for n in range(many):
        row, at, found = data[head + n * long : head + (n + 1) * long], 1, {}
        for name, wide in fields:
            found[name.upper()] = row[at : at + wide].decode("utf-8", "replace").strip().strip("\0")
            at += wide
        rows.append(found)
    return rows


def outlines(data: bytes) -> list[list[np.ndarray]]:
    """The rings of every record in a .shp file, as longitude and latitude."""
    at, shapes = 100, []
    while at < len(data):
        long = struct.unpack(">I", data[at + 4 : at + 8])[0] * 2
        body, at = data[at + 8 : at + 8 + long], at + 8 + long
        kind = struct.unpack("<I", body[:4])[0]
        if kind in (5, 15, 25):
            parts, points = struct.unpack("<II", body[36:44])
            starts = [*struct.unpack(f"<{parts}I", body[44 : 44 + 4 * parts]), points]
            xy = np.frombuffer(body, "<f8", points * 2, 44 + 4 * parts).reshape(-1, 2)
            shapes.append([xy[a:b] for a, b in zip(starts, starts[1:])])
        elif kind in (1, 11, 21):
            shapes.append([np.frombuffer(body, "<f8", 2, 4).reshape(1, 2)])
        else:
            shapes.append([])
    return shapes


def simple(ring: np.ndarray, fine: float) -> np.ndarray:
    """Without the points that nobody sees."""
    return cv2.approxPolyDP(ring.astype(np.float32).reshape(-1, 1, 2), fine, True).reshape(-1, 2)


def packed(shapes: list[list[np.ndarray]], fine: float, smallest: float) -> dict[str, np.ndarray]:
    """All rings in one long list: small numbers from point to point, which take little room in the file."""
    points, rings, owners = [], [], []
    for n, shape in enumerate(shapes):
        kept = [r for ring in shape if len(r := simple(ring, fine)) >= 3]
        large = [r for r in kept if cv2.contourArea(r) >= smallest]
        for ring in large or sorted(kept, key=cv2.contourArea)[-1:]:
            whole = np.round(ring * FINE).astype(np.int32)
            points.append(np.diff(whole, axis=0, prepend=np.zeros((1, 2), np.int32)))
            rings.append(len(whole))
            owners.append(n)
    return {"points": np.concatenate(points), "rings": np.array(rings, np.int32), "owners": np.array(owners, np.int32)}


def opened(folder: Path, part: str) -> dict[str, bytes]:
    file = next(p for p in sorted(folder.rglob("*.zip")) if any(part in n for n in zipfile.ZipFile(p).namelist()))
    with zipfile.ZipFile(file) as z:
        return {Path(n).suffix.lower(): z.read(n) for n in z.namelist() if Path(n).suffix.lower() in (".shp", ".dbf", ".tif")}


def main(folder: Path) -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    land = opened(folder, "admin_0_countries")
    rows = table(land[".dbf"])
    names = [{"name": r["NAME_EN"] or r["NAME"], "code": r["ADM0_A3"], "iso": r["ISO_A3_EH"], "also": sorted({r[k] for k in ("NAME", "NAME_LONG", "ADMIN", "FORMAL_EN", "BRK_NAME") if r.get(k)} - {r["NAME_EN"]}),
              "at": [round(float(r["LABEL_X"]), 3), round(float(r["LABEL_Y"]), 3)], "people": int(float(r["POP_EST"]))} for r in rows]  # fmt: skip
    np.savez_compressed(OUT / "countries.npz", **packed(outlines(land[".shp"]), 0.008, 0.002))
    parts = opened(folder, "admin_1_states")
    found = table(parts[".dbf"])
    shapes = outlines(parts[".shp"])
    keep = [n for n, r in enumerate(found) if shapes[n]]
    provinces = [{"name": found[n]["NAME_EN"] or found[n]["NAME"], "also": sorted({found[n]["NAME"], *found[n]["NAME_ALT"].split("|")} - {"", found[n]["NAME_EN"]})[:4], "land": found[n]["ADM0_A3"], "region": found[n]["REGION"]} for n in keep]
    np.savez_compressed(OUT / "provinces.npz", **packed([shapes[n] for n in keep], 0.006, 0.0004))
    towns = opened(folder, "populated_places")
    cities = []
    for r in table(towns[".dbf"]):
        cities.append([r["NAME"], r["NAMEASCII"] if r["NAMEASCII"] != r["NAME"] else "", [a for a in r["NAMEALT"].split("|") if a][:3], round(float(r["LONGITUDE"]), 3), round(float(r["LATITUDE"]), 3), r["ADM0_A3"], int(float(r["POP_MAX"])), int(r["FEATURECLA"] == "Admin-0 capital")])
    (OUT / "names.json").write_text(json.dumps({"countries": names, "provinces": provinces, "cities": cities}, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
    hills = cv2.imdecode(np.frombuffer(opened(folder, "SR_LR.tif")[".tif"], np.uint8), cv2.IMREAD_GRAYSCALE)
    print("hills", hills.shape, hills.min(), hills.max(), np.bincount(hills.ravel()).argmax())
    cv2.imwrite(str(OUT / "hills.jpg"), cv2.resize(hills, (4096, 2048), interpolation=cv2.INTER_AREA), [cv2.IMWRITE_JPEG_QUALITY, 84])
    high, wide = hills.shape
    for row in range(4):
        for column in range(8):
            tile = hills[row * high // 4 : (row + 1) * high // 4, column * wide // 8 : (column + 1) * wide // 8]
            cv2.imwrite(str(OUT / f"hills_{row}_{column}.jpg"), tile, [cv2.IMWRITE_JPEG_QUALITY, 82])
    (OUT / "LICENSE.txt").write_text("Made with Natural Earth. Free vector and raster map data @ naturalearthdata.com. Public domain.\n", encoding="utf-8")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
