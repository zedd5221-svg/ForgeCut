"""The picture that stands for a video: the clearest moments of the finished video, and text on the one that the user chose."""

import math
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import cv2
import numpy as np
from pydantic import BaseModel, ConfigDict, Field
from PySide6.QtCore import QBuffer, QByteArray, QIODevice, QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen

from ..plan.brand import LOGO, apart, together
from ..plan.schema import EditPlan, Fraction, HexColor
from ..project.model import MediaItem

COUNT = 5
LOOKED_AT = 60  # moments
SMALL = 360  # the long side of the pictures that are compared
LARGEST_JPG = 2_000_000  # bytes; YouTube takes no larger ones


@dataclass(frozen=True)
class Frame:
    number: int
    at: float  # seconds in the finished video
    picture: QImage
    score: float
    why: str


def _plain(plan: EditPlan) -> EditPlan:
    """Without drawings that wait for a picture of the user, and without the logo: the thumbnail can have its own."""
    return plan.changed(layers=tuple(l for l in plan.layers if l.reason != LOGO and not (l.type == "overlay" and l.settings.stand_in)))


def clearest(plan: EditPlan, media: dict[str, MediaItem], progress: Callable[[float], None] = lambda _: None, stopped: Callable[[], bool] = lambda: False, count: int = COUNT) -> list[Frame]:
    """The best first, each of another moment. Without subtitles and without the intro and outro. For a background thread."""
    from ..analysis.faces import Finder
    from ..playback.pictures import Pictures, Scene

    inside, brand = apart(_plain(plan))
    scene = Scene(together(inside, brand), media, subtitles=False)
    before = sum(1 for _ in brand.intro)
    first, last = scene.firsts[before], scene.firsts[len(scene.firsts) - 1 - len(brand.outro)] if len(scene.firsts) > 1 else 0
    if last <= first:
        return []
    fps, pictures, finder, found = scene.shape.fps, Pictures(), Finder(), []
    wide, high = _within(scene.shape.width, scene.shape.height, SMALL)
    step = max(1.0, (last - first) / LOOKED_AT)
    try:
        for n in range(min(LOOKED_AT, last - first)):
            if stopped():
                return []
            number = min(last - 1, int(first + (n + 0.5) * step))
            passing = scene.look.passing(number)
            if passing and passing.first + 1 < number < passing.end - 1:
                number = min(last - 1, passing.end)
            small = _array(pictures.make(scene, number, wide, high))
            found.append((number, small, *_judge(small, finder)))
            progress((n + 1) / LOOKED_AT * 0.85)
        chosen: list[tuple] = []
        for apart_by, unlike in ((0.12, 14.0), (0.06, 8.0), (0.0, 3.0)):  # not five times the same
            for one in sorted(found, key=lambda f: -f[2]):
                if len(chosen) < count and all(abs(one[0] - c[0]) >= apart_by * (last - first) and one[0] != c[0] and np.abs(one[1].astype(np.int16) - c[1]).mean() > unlike for c in chosen):
                    chosen.append(one)
        done = []
        for number, _, score, why in chosen:
            if stopped():
                return []
            done.append(Frame(number, number / fps, picture_at(scene, pictures, number), round(score, 3), why))
            progress(0.85 + 0.15 * len(done) / len(chosen))
        return done
    finally:
        pictures.close()


def picture_at(scene, pictures, number: int) -> QImage:
    """As large as the video."""
    return pictures.make(scene, number, scene.shape.width, scene.shape.height).convertToFormat(QImage.Format.Format_RGB32)


def one_picture(plan: EditPlan, media: dict[str, MediaItem], at: float) -> Frame | None:
    """The moment that the user stopped at."""
    from ..playback.pictures import Pictures, Scene

    scene, pictures = Scene(_plain(plan), media, subtitles=False), Pictures()
    if not scene.frames:
        return None
    number = min(scene.frames - 1, max(0, int(at * scene.shape.fps + 1e-6)))
    try:
        return Frame(number, number / scene.shape.fps, picture_at(scene, pictures, number), 0, "Where the playhead is")
    finally:
        pictures.close()


def _within(wide: int, high: int, most: int) -> tuple[int, int]:
    share = min(1.0, most / max(wide, high))
    return max(2, round(wide * share / 2) * 2), max(2, round(high * share / 2) * 2)


def _array(image: QImage) -> np.ndarray:
    image = image.convertToFormat(QImage.Format.Format_RGB32)
    rows = np.frombuffer(image.constBits(), np.uint8).reshape(image.height(), image.bytesPerLine())
    return rows[:, : image.width() * 4].reshape(image.height(), image.width(), 4)[:, :, :3].copy()


def _judge(picture: np.ndarray, finder) -> tuple[float, str]:
    """How good it is as a thumbnail, and why in a few words."""
    grey = cv2.cvtColor(picture, cv2.COLOR_BGR2GRAY)
    sharp = min(1.0, math.log1p(cv2.Laplacian(grey, cv2.CV_32F).var()) / 7.5)
    light, contrast = float(grey.mean()) / 255, min(1.0, float(grey.std()) / 70)
    lit = 1 - min(1.0, abs(light - 0.5) / 0.42) ** 2
    vivid = min(1.0, float((picture.max(axis=2).astype(np.int16) - picture.min(axis=2)).mean()) / 90)
    faces, face = finder.look(cv2.cvtColor(picture, cv2.COLOR_BGR2RGB)), 0.0
    clear = 0.0
    if faces:
        left, top, right, bottom, sure = max(faces, key=lambda f: (f[2] - f[0]) * (f[3] - f[1]))
        part = grey[max(0, int(top)) : int(bottom) + 1, max(0, int(left)) : int(right) + 1]
        size = (right - left) * (bottom - top) / grey.size
        clear = min(1.0, math.log1p(cv2.Laplacian(part, cv2.CV_32F).var()) / 7.0) if part.size else 0.0
        face = sure * min(1.0, 0.4 + size / 0.08 * 0.6) * (0.5 + 0.5 * clear)
    score = 0.34 * sharp + 0.18 * contrast + 0.14 * lit + 0.1 * vivid + 0.24 * face
    if light < 0.06 or light > 0.97 or contrast < 0.08:
        score *= 0.2
    why = [name for name, on in (("a clear face", face > 0.55), ("sharp", sharp > 0.72), ("strong contrast", contrast > 0.8), ("strong colors", vivid > 0.65), ("good light", lit > 0.92)) if on][:2]
    text = " and ".join(why) if why else "one of the clearest moments"
    return score, text[:1].upper() + text[1:]


# Text on it


class Design(BaseModel):
    """What stands on the picture. The place is the middle of the text, as shares."""

    model_config = ConfigDict(frozen=True, extra="ignore", allow_inf_nan=False)

    text: str = Field(default="", max_length=200)
    font: str = Field(default="Impact", max_length=60)
    size: float = Field(default=0.16, ge=0.03, le=0.6, description="The height of a line, compared with the short side")
    color: HexColor = "#FFFFFF"
    accent: HexColor = "#FFD24A"
    dark: HexColor = "#000000"
    style: Literal["outline", "box", "shadow"] = "outline"
    strong: Literal["none", "last", "first"] = Field(default="none", description="Which line has the other color")
    capitals: bool = True
    turn: float = Field(default=0, ge=-30, le=30)
    x: Fraction = 0.5
    y: Fraction = 0.78
    logo: bool = False


def lines_of(design: Design, wide: float, unit: float) -> list[str]:
    """As the user divided them, and again where a line is wider than the picture."""
    text = design.text.upper() if design.capitals else design.text
    metrics, lines = QFontMetricsF(_font(design, unit)), []
    for line in text.splitlines():
        now = ""
        for word in line.split():
            if now and metrics.horizontalAdvance(f"{now} {word}") > wide * 0.92:
                lines.append(now)
                now = word
            else:
                now = f"{now} {word}".strip()
        if now:
            lines.append(now)
    return lines


def _font(design: Design, unit: float) -> QFont:
    font = QFont(design.font)
    font.setPixelSize(max(4, round(design.size * unit)))
    font.setBold(design.font not in ("Impact", "Arial Black"))
    return font


def draw(picture: QImage, design: Design, logo: QImage | None = None, logo_at: tuple[float, float, float, float] | None = None) -> QImage:
    """A new picture with the text on it. `logo_at` is its middle, its longest side compared with the short side, and how solid it is."""
    done = picture.convertToFormat(QImage.Format.Format_RGB32).copy()
    painter = QPainter(done)
    painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.SmoothPixmapTransform | QPainter.RenderHint.TextAntialiasing)
    wide, high = done.width(), done.height()
    unit = min(wide, high)
    if design.logo and logo is not None and not logo.isNull() and logo_at:
        x, y, size, solid = logo_at
        most = max(logo.width(), logo.height())
        w, h = logo.width() / most * size * unit, logo.height() / most * size * unit
        painter.setOpacity(solid)
        painter.drawImage(QRectF(x * wide - w / 2, y * high - h / 2, w, h), logo)
        painter.setOpacity(1)
    if design.text.strip():
        _write(painter, design, wide, high, unit)
    painter.end()
    return done


def text_box(design: Design, wide: float, high: float) -> QRectF:
    """Where the text is, for dragging it."""
    unit = min(wide, high)
    font, lines = _font(design, unit), lines_of(design, wide, unit)
    metrics, line = QFontMetricsF(font), design.size * unit * 1.12
    most = max((metrics.horizontalAdvance(l) for l in lines), default=0.0)
    return QRectF(design.x * wide - most / 2, design.y * high - line * len(lines) / 2, most, line * len(lines))


def _write(painter: QPainter, design: Design, wide: float, high: float, unit: float) -> None:
    font, lines = _font(design, unit), lines_of(design, wide, unit)
    metrics, line = QFontMetricsF(font), design.size * unit * 1.12
    dark, strong = QColor(design.dark), {"first": 0, "last": len(lines) - 1}.get(design.strong, -1)
    painter.save()
    painter.translate(design.x * wide, design.y * high)
    painter.rotate(design.turn)
    top = -line * len(lines) / 2
    rows = []
    for n, text in enumerate(lines):
        across = metrics.horizontalAdvance(text)
        path = QPainterPath()
        path.addText(QPointF(-across / 2, top + n * line + (line + metrics.capHeight()) / 2), font, text)
        rows.append((n, across, path, QColor(design.accent if n == strong else design.color)))
    if design.style == "box":
        for n, across, _, color in rows:  # the letters are dark or light, whichever can be read
            pad = 0.18 * line
            painter.fillRect(QRectF(-across / 2 - pad, top + n * line, across + 2 * pad, line + 0.5), color)
    for n, _, path, color in rows:
        if design.style == "outline":
            painter.strokePath(path, QPen(dark, 0.17 * design.size * unit, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
        elif design.style == "shadow":
            shade = QColor(dark)
            for step, alpha in ((0.075, 70), (0.055, 110), (0.035, 170)):
                shade.setAlpha(alpha)
                painter.fillPath(path.translated(step * design.size * unit, step * design.size * unit), shade)
    for n, _, path, color in rows:
        if design.style == "box":
            color = QColor("#101010") if color.lightnessF() > 0.45 else QColor("#FFFFFF")
        painter.fillPath(path, color)
    painter.restore()


def save(picture: QImage, file: Path) -> None:
    """PNG or JPG, by its ending. A JPG stays below the size that YouTube takes. Raises OSError."""
    kind = "PNG" if file.suffix.lower() == ".png" else "JPG"
    for quality in (95, 88, 80, 70, 55) if kind == "JPG" else (-1,):
        data = QByteArray()
        buffer = QBuffer(data)
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        if not picture.save(buffer, kind, quality):
            raise OSError("The picture could not be made")
        buffer.close()
        if kind == "PNG" or data.size() <= LARGEST_JPG:
            break
    draft = file.with_name(file.name + ".part")
    try:
        draft.write_bytes(data.data())
        draft.replace(file)
    finally:
        draft.unlink(missing_ok=True)
