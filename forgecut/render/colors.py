"""The colors of the edit. All color settings of a moment become one table (a 3D LUT), and FFmpeg's
`lut3d` looks up every pixel in it. The preview and the export use the same table, so they agree.

Black always stays black, so the empty part beside a picture never turns grey.
"""

import re
import shutil
import uuid
from collections import OrderedDict
from functools import lru_cache
from pathlib import Path

import av
import cv2
import numpy as np

from ..core.paths import looks_dir, temp_dir
from ..plan.schema import ColorSettings

SIZE = 33  # steps in the table, for each of red, green and blue
LARGEST = 65
LUMA = np.array([0.2126, 0.7152, 0.0722])


class LookError(Exception):
    """The message is written for the user."""


# The settings


def _grey(rgb: np.ndarray) -> np.ndarray:
    return (rgb @ LUMA)[..., None]


def _smooth(x: np.ndarray, low: float, high: float) -> np.ndarray:
    part = np.clip((x - low) / (high - low), 0, 1)
    return part * part * (3 - 2 * part)


def _contrast(rgb: np.ndarray, much: float) -> np.ndarray:
    """A curve through black, the middle and white. Below 0 it is flatter in the middle."""
    power = 2.0**much
    up = rgb**power
    return up / np.maximum(up + (1 - rgb) ** power, 1e-9)


def _tint(rgb: np.ndarray, color: tuple[float, float, float], where: np.ndarray, much: float) -> np.ndarray:
    """More of a color in the parts that `where` says. It adds nothing to black."""
    color = np.array(color)
    room = np.minimum(1.0, _grey(rgb) * 4)
    return rgb + (color - color @ LUMA) * where * room * much


def _teal_orange(rgb: np.ndarray) -> np.ndarray:
    out = _contrast(rgb, 0.22)
    grey = _grey(out)
    out = _tint(out, (0.0, 0.52, 0.62), 1 - _smooth(grey, 0.05, 0.6), 0.2)
    out = _tint(out, (1.0, 0.55, 0.18), _smooth(grey, 0.3, 0.9), 0.15)
    return _grey(out) + (out - _grey(out)) * 1.08


def _warm_film(rgb: np.ndarray) -> np.ndarray:
    out = _contrast(rgb, 0.1) ** 0.95 * np.array([0.99, 0.955, 0.86])  # white like old paper
    grey = _grey(out)
    out = grey + (out - grey) * 0.9
    out = _tint(out, (0.95, 0.5, 0.2), np.ones_like(grey), 0.06)
    return _tint(out, (0.2, 0.55, 0.45), 1 - _smooth(grey, 0.0, 0.35), 0.06)


def _moody(rgb: np.ndarray) -> np.ndarray:
    out = _contrast(rgb, 0.3) ** 1.22
    grey = _grey(out)
    out = grey + (out - grey) * 0.62
    out = _tint(out, (0.15, 0.45, 0.75), 1 - _smooth(grey, 0.15, 0.8), 0.14)
    return out * np.array([0.97, 1.0, 1.03])


def _black_white(rgb: np.ndarray) -> np.ndarray:
    return _contrast(np.repeat((rgb @ np.array([0.36, 0.54, 0.10]))[..., None], 3, axis=-1), 0.25)


_MADE = {"teal_orange": _teal_orange, "warm_film": _warm_film, "moody": _moody, "black_white": _black_white}


def changes_nothing(c: ColorSettings) -> bool:
    """For the table. A vignette and grain are not in it."""
    return not (c.brightness or c.contrast or c.saturation or c.temperature) and (c.look == "none" or c.intensity == 0 or (c.look == "custom" and not c.lut))


def graded(rgb: np.ndarray, c: ColorSettings) -> np.ndarray:
    """Colors from 0 to 1, in the last direction red, green and blue."""
    out = rgb
    if c.temperature:
        warm = out * (1 + np.array([0.16, 0.02, -0.24]) * c.temperature)
        out = np.clip(warm * (_grey(out) / np.maximum(_grey(warm), 1e-9)), 0, 1)
    if c.brightness:
        out = out ** (2.0**-c.brightness)
    if c.contrast:
        out = _contrast(out, c.contrast)
    if c.saturation:
        out = np.clip(_grey(out) + (out - _grey(out)) * (1 + c.saturation), 0, 1)
    if c.look != "none" and c.intensity:
        look = read_cube(c.lut) if c.look == "custom" and c.lut else None
        seen = _sample(look, out) if look is not None else _MADE[c.look](out) if c.look in _MADE else out
        out = np.clip(out + (np.clip(seen, 0, 1) - out) * c.intensity, 0, 1)
    return np.clip(out, 0, 1)


@lru_cache(maxsize=32)
def _table(settings: tuple[ColorSettings, ...], _version: tuple) -> np.ndarray:
    size = max([SIZE, *(len(look) for c in settings if c.look == "custom" and c.lut and (look := read_cube(c.lut)) is not None)])
    steps = np.linspace(0, 1, size)
    blue, green, red = np.meshgrid(steps, steps, steps, indexing="ij")
    rgb = np.stack([red, green, blue], axis=-1).reshape(-1, 3)
    for one in settings:
        rgb = graded(rgb, one)
    return rgb


def _version(settings: tuple[ColorSettings, ...]) -> tuple:
    """Changes when a file with a look was replaced or deleted."""
    return tuple(_stamp(looks_dir() / c.lut) for c in settings if c.look == "custom" and c.lut)


def table(settings: tuple[ColorSettings, ...]) -> np.ndarray:
    """One row of red, green and blue for every step. Red changes the fastest, like in a .cube file."""
    return _table(settings, _version(settings))


# Files with looks


def _stamp(file: Path) -> tuple[int, int] | None:
    try:
        found = file.stat()
        return found.st_mtime_ns, found.st_size
    except OSError:
        return None


def read_cube(name: str) -> np.ndarray | None:
    """The look of an imported file, with blue, green and red as the first three directions. None when the file is gone or broken."""
    file = looks_dir() / name
    return _read(file, _stamp(file))


@lru_cache(maxsize=8)
def _read(file: Path, stamp) -> np.ndarray | None:
    try:
        return parse_cube(file) if stamp else None
    except (LookError, OSError):
        return None


def parse_cube(file: Path) -> np.ndarray:
    if file.stat().st_size > 40_000_000:
        raise LookError("This file is too large for a look.")
    size, flat, low, high, rows = 0, 0, np.zeros(3), np.ones(3), []
    for line in file.read_text(encoding="utf-8", errors="replace").splitlines():
        words = line.split("#")[0].split()
        if not words or words[0].upper() == "TITLE":
            continue
        try:
            if words[0].upper() == "LUT_3D_SIZE":
                size = int(words[1])
            elif words[0].upper() == "LUT_1D_SIZE":
                flat = int(words[1])
            elif words[0].upper() == "DOMAIN_MIN":
                low = np.array([float(w) for w in words[1:4]])
            elif words[0].upper() == "DOMAIN_MAX":
                high = np.array([float(w) for w in words[1:4]])
            elif re.match(r"[-+.\d]", words[0]):
                rows.append([float(w) for w in words[:3]])
        except (ValueError, IndexError):
            raise LookError("This is not a complete .cube file.") from None
    if flat and not size:
        raise LookError("This .cube file has a 1D look. ForgeCut needs a 3D one.")
    if not 2 <= size <= LARGEST or len(rows) != size**3 or any(len(r) != 3 for r in rows) or low.shape != (3,) or high.shape != (3,):
        raise LookError("This is not a complete .cube file.")
    found = np.array(rows)
    if not np.isfinite(found).all():
        raise LookError("This is not a complete .cube file.")
    found = found.reshape(size, size, size, 3)
    if low.any() or (high != 1).any():  # it was made for other values than 0 to 1
        if (high <= low).any():
            raise LookError("This is not a complete .cube file.")
        steps = np.linspace(0, 1, size)
        blue, green, red = np.meshgrid(steps, steps, steps, indexing="ij")
        rgb = np.stack([red, green, blue], axis=-1)
        found = _sample(found, np.clip((rgb - low) / (high - low), 0, 1).reshape(-1, 3)).reshape(size, size, size, 3)
    return np.clip(found, 0, 1)


def _sample(look: np.ndarray, rgb: np.ndarray) -> np.ndarray:
    from scipy.ndimage import map_coordinates

    at = rgb.reshape(-1, 3)[:, ::-1].T * (len(look) - 1)
    return np.stack([map_coordinates(look[..., n], at, order=1, mode="nearest") for n in range(3)], axis=-1).reshape(rgb.shape)


def import_cube(file: Path) -> str:
    """Copies a look into the app's own folder and gives its name there."""
    parse_cube(file)
    name = re.sub(r'[\\/:*?"<>|\x00-\x1f]', "", file.stem).strip()[:80] or "Look"
    content = file.read_bytes()
    for number in range(1, 1000):
        to = looks_dir() / (f"{name}.cube" if number == 1 else f"{name} {number}.cube")
        if not to.exists():
            shutil.copyfile(file, to)
            return to.name
        if to.read_bytes() == content:
            return to.name
    raise LookError("There are too many looks with this name.")


def imported() -> list[str]:
    return sorted((f.name for f in looks_dir().glob("*.cube")), key=str.lower)


# Changing the pixels

QUICK = 17  # steps in the table while the colors change from picture to picture


def looked_up(picture: np.ndarray, settings: tuple[ColorSettings, ...]) -> np.ndarray:
    """Blue, green, red. Without a graph of FFmpeg, because that takes long to make: for colors that change all the time."""
    settings = tuple(c.model_copy(update={"vignette": 0, "grain": 0}) for c in settings if not changes_nothing(c))
    if not settings:
        return picture
    steps = np.linspace(0, 1, QUICK)
    blue, green, red = np.meshgrid(steps, steps, steps, indexing="ij")
    rgb = np.stack([red, green, blue], axis=-1).reshape(-1, 3)
    for one in settings:
        rgb = graded(rgb, one)
    # All the slices of blue lie side by side, with red from left to right and green from top to bottom.
    flat = rgb.reshape(QUICK, QUICK, QUICK, 3)[..., ::-1].transpose(1, 0, 2, 3).reshape(QUICK, QUICK * QUICK, 3)
    flat = np.ascontiguousarray(flat * 255, np.float32)
    b, g, r = cv2.split(picture)
    to = np.arange(256, dtype=np.float32) * (QUICK - 1) / 255
    low = np.minimum(np.floor(to), QUICK - 2)
    x, y = cv2.add(cv2.LUT(r, to), cv2.LUT(b, low * QUICK)), cv2.LUT(g, to)
    one, other = (cv2.remap(flat, x + more, y, cv2.INTER_LINEAR) for more in (0, QUICK))
    share = cv2.LUT(b, to - low)
    return cv2.convertScaleAbs(cv2.blendLinear(one, other, cv2.subtract(1.0, share), share))


class Grader:
    """Changes the colors of pictures. Every thread needs its own."""

    MOST = 6

    def __init__(self):
        self._graphs: OrderedDict[tuple, tuple] = OrderedDict()

    def bgra(self, picture: np.ndarray, settings: tuple[ColorSettings, ...]) -> np.ndarray:
        """A picture of the preview: height, width, and blue, green, red, nothing."""
        high, wide = picture.shape[:2]
        frame = av.VideoFrame(wide, high, "bgr0")
        plane = frame.planes[0]
        np.frombuffer(plane, np.uint8).reshape(high, plane.line_size)[:, : wide * 4] = picture.reshape(high, wide * 4)
        out = self._run(frame, "bgr0", settings)
        plane = out.planes[0]
        return np.frombuffer(plane, np.uint8).reshape(-1, plane.line_size)[:high, : wide * 4].reshape(high, wide, 4)

    def yuv(self, picture: np.ndarray, width: int, height: int, settings: tuple[ColorSettings, ...]) -> np.ndarray:
        """A picture of the export: yuv420p, all in one row."""
        frame = av.VideoFrame.from_ndarray(picture.reshape(height * 3 // 2, width), format="yuv420p")
        return self._run(frame, "yuv420p", settings).to_ndarray().reshape(-1)

    def _run(self, frame: av.VideoFrame, kind: str, settings: tuple[ColorSettings, ...]) -> av.VideoFrame:
        settings = tuple(c.model_copy(update={"vignette": 0, "grain": 0}) for c in settings if not changes_nothing(c))
        if not settings:
            return frame
        key = kind, frame.width, frame.height, settings, _version(settings)
        if key not in self._graphs:
            self._graphs[key] = _graph(frame.width, frame.height, kind, table(settings))
            while len(self._graphs) > self.MOST:
                self._graphs.popitem(last=False)
        self._graphs.move_to_end(key)
        _, into, out = self._graphs[key]
        frame.pts = None
        into.push(frame)
        return out.pull()


def _graph(width: int, height: int, kind: str, rows: np.ndarray) -> tuple:
    graph = av.filter.Graph()
    into = graph.add_buffer(width=width, height=height, format=av.VideoFormat(kind, width, height), time_base="1/30")
    out = graph.add("buffersink")
    file = temp_dir() / f"look {uuid.uuid4().hex}.cube"
    try:
        size = round(len(rows) ** (1 / 3))
        file.write_text(f"LUT_3D_SIZE {size}\n" + "\n".join("%.5f %.5f %.5f" % row for row in map(tuple, rows.tolist())) + "\n", encoding="ascii")
        steps = [graph.add("lut3d", file=str(file), interp="tetrahedral")]
        if kind == "yuv420p":
            steps = [
                graph.add("scale", in_color_matrix="bt709", in_range="tv", out_range="pc", flags="bilinear"),
                graph.add("format", "gbrp10le"),
                *steps,
                graph.add("scale", out_color_matrix="bt709", in_range="pc", out_range="tv", flags="bilinear"),
                graph.add("format", "yuv420p"),
            ]
        last = into
        for step in (*steps, out):
            last.link_to(step)
            last = step
        graph.configure()
    finally:
        file.unlink(missing_ok=True)  # FFmpeg has read it now
    return graph, into, out
