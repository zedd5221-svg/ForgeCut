"""Makes the picture of a Fusion effect: every box once, from the result back to the video.

Between the boxes go sheets: a picture, and how much of it is there. The export draws several frames at once, so
nothing here keeps anything about the frame before. Pictures and clips of the user are read before that, see `wanted`.
"""

import math
from collections.abc import Iterator
from dataclasses import dataclass, field
from functools import lru_cache

import cv2
import numpy as np
from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontMetricsF, QImage, QPainter

from ..fx.blend import blended, together
from ..fx.kinds import KINDS
from ..fx.tools import bgr, masked
from ..plan.curves import settled
from ..plan.schema import Comp, EffectNode, EffectSettings, NodeSettings, PlainNode

MOVED = ("camera", "lens", "blur")  # effects of these groups also change where the picture is, and not only its colors
FAST = 2  # masks are made this much smaller


@dataclass(frozen=True)
class Film:
    """A picture or a clip that a box needs."""

    key: str  # the effect and the box
    media_id: str
    at: float  # seconds after its start
    start: float
    loop: bool
    fit: str  # cover or inside the video, or own: with its own shape


def wanted(settings: EffectSettings, at: float, key: str) -> Iterator[Film]:
    """What has to be read from files for this moment."""
    if settings.media_id:
        yield Film(key, settings.media_id, at, 0.0, True, "own")
    for n in settings.comp.nodes if settings.comp else ():
        if n.kind == "media" and n.on and n.settings.media_id:
            yield Film(f"{key}/{n.id}", n.settings.media_id, at, n.settings.source_start, n.settings.loop, n.settings.fit)
        elif n.kind == "effect" and n.on:
            yield from wanted(n.settings, at, f"{key}/{n.id}")


@dataclass
class Sheet:
    colors: np.ndarray | None  # blue, green, red. None for a mask alone
    there: np.ndarray | None = None  # from 0 to 255. None: all of it


@dataclass
class _Run:
    comp: Comp
    picture: np.ndarray
    one: object  # the `Struck` it belongs to
    person: np.ndarray | None
    motion: np.ndarray | None
    films: dict[str, np.ndarray]
    made: dict[str, Sheet | None] = field(default_factory=dict)

    def __post_init__(self):
        self.nodes = {n.id: n for n in self.comp.nodes}
        self.into = {(l.target, l.port): l.source for l in self.comp.links}
        self.high, self.wide = self.picture.shape[:2]

    def sheet(self, node_id: str | None) -> Sheet | None:
        """What comes out of this box. None when that is nothing."""
        if node_id is None:
            return None
        if node_id not in self.made:
            node = self.nodes[node_id]
            self.made[node_id] = getattr(self, f"_{node.kind}")(node) if node.on else self._before(node)
        return self.made[node_id]

    def _before(self, node, port: str = "in") -> Sheet | None:
        return self.sheet(self.into.get((node.id, port)))

    def _mask_of(self, node) -> np.ndarray | None:
        """None when none is connected."""
        found = self._before(node, "mask")
        return as_mask(found) if found else None

    # The boxes

    def _video(self, _node) -> Sheet:
        return Sheet(self.picture)

    def _result(self, node) -> Sheet | None:
        return self._before(node)

    def _sound(self, _node) -> None:
        return None

    def _effect(self, node: EffectNode) -> Sheet | None:
        from ..fx.draw import Struck, on_picture  # it needs this

        below = self._before(node)
        if below is None:
            return None
        s, at, step = node.settings, self.one.at, self.one.step
        past = settled(s, at - step) if s.curves and at >= step else None
        struck = Struck(settled(s, at), at, self.one.left, past, id=f"{self.one.id}/{node.id}", step=step)
        colors, there = as_colors(below), below.there if below.colors is not None else None
        group = KINDS[s.kind].group if s.kind in KINDS else ""
        if there is not None and group == "light":  # it also shines around what is there
            out = on_picture(masked(np.zeros_like(colors), colors, there), struck, self.person, self.motion, self.films)
            there = cv2.max(there, cv2.max(*(cv2.max(out[..., 0], out[..., n]) for n in (1, 2))))
            out = cv2.divide(out, cv2.merge([there] * 3), scale=255)
        else:
            out = on_picture(colors, struck, self.person, self.motion, self.films)
            if there is not None and group in MOVED:
                there = on_picture(cv2.merge([there] * 3), struck, self.person, self.motion, self.films)[..., 0]
        mask = self._mask_of(node)
        return Sheet(masked(colors, out, mask) if mask is not None else out, there)

    def _merge(self, node: PlainNode) -> Sheet | None:
        below, above, s = self._before(node), self._before(node, "over"), settled(node.settings, self.one.at)
        if above is None or s.opacity <= 0:
            return below
        colors, there = as_colors(above), above.there if above.colors is not None else None
        colors, there = placed(colors, there, s)
        mask = self._mask_of(node)
        if mask is not None:
            there = mask if there is None else cv2.multiply(there, mask, scale=1 / 255)
        if below is None:
            return Sheet(colors, _less(there, s.opacity, colors))
        under = as_colors(below)
        if below.there is None or below.colors is None:
            return Sheet(together(under, colors, s.blend, float(s.opacity), there))
        a = _less(there, s.opacity, colors)
        a = np.full(under.shape[:2], 255, np.uint8) if a is None else a
        both = cv2.add(a, cv2.multiply(below.there, cv2.bitwise_not(a), scale=1 / 255))
        mixed = colors if s.blend == "normal" else masked(colors, blended(under, colors, s.blend), below.there)
        share = cv2.divide(a, both, scale=255)
        return Sheet(masked(under, mixed, share), both)

    def _mask(self, node: PlainNode) -> Sheet:
        s, before = settled(node.settings, self.one.at), self._before(node)
        if s.shape == "person":
            there = self.person if self.person is not None else np.zeros((self.high, self.wide), np.uint8)
            if s.soft > 0.02:
                there = cv2.GaussianBlur(there, (0, 0), 0.03 * float(s.soft) * min(self.wide, self.high) + 0.1)
        elif s.shape == "light":
            light = cv2.cvtColor(as_colors(before) if before else self.picture, cv2.COLOR_BGR2GRAY)
            edge, soft = float(s.amount) * 255, max(4.0, float(s.soft) * 200)
            there = cv2.LUT(light, np.clip((np.arange(256) - edge) / soft * 255 + 127.5, 0, 255).astype(np.uint8))
        else:
            there = shape_mask(s, self.wide, self.high)
        if s.invert:
            there = cv2.bitwise_not(there)
        if before is not None and s.shape != "light":  # only where both are
            there = cv2.multiply(there, as_mask(before), scale=1 / 255)
        return Sheet(None, there)

    def _media(self, node: PlainNode) -> Sheet | None:
        film = self.films.get(f"{self.one.id}/{node.id}")
        if film is None:
            return None
        if film.shape[:2] != (self.high, self.wide):
            film = cv2.resize(film, (self.wide, self.high), interpolation=cv2.INTER_AREA)
        there = film[..., 3]
        return Sheet(cv2.cvtColor(film, cv2.COLOR_BGRA2BGR), None if int(there.min()) == 255 else there.copy())

    def _color(self, node: PlainNode) -> Sheet:
        s = settled(node.settings, self.one.at)
        return Sheet(colored(s.way, s.color, s.color2, float(s.angle), self.wide, self.high))

    def _text(self, node: PlainNode) -> Sheet | None:
        s, unit = settled(node.settings, self.one.at), min(self.wide, self.high)
        letters = written(s.text, s.font, max(4, round(float(s.size) * unit)))
        if letters is None:
            return None
        high, wide = letters.shape
        to = np.float32([[1, 0, self.wide * (0.5 + s.x) - wide / 2], [0, 1, self.high * (0.5 + s.y) - high / 2]])
        there = cv2.warpAffine(letters, to, (self.wide, self.high), flags=cv2.INTER_LINEAR)
        return Sheet(np.full((self.high, self.wide, 3), bgr(s.color), np.uint8), there)

    def _key(self, node: PlainNode) -> Sheet | None:
        below = self._before(node)
        if below is None:
            return None
        s, colors = settled(node.settings, self.one.at), as_colors(below)
        away = keyed(colors, s)
        there = away if below.there is None else cv2.multiply(away, below.there, scale=1 / 255)
        return Sheet(without_spill(colors, s.color), there)


def as_colors(sheet: Sheet) -> np.ndarray:
    return cv2.merge([sheet.there] * 3) if sheet.colors is None else sheet.colors


def as_mask(sheet: Sheet) -> np.ndarray:
    """A picture can be a mask too: where it is, or else how bright it is."""
    return sheet.there if sheet.there is not None else cv2.cvtColor(sheet.colors, cv2.COLOR_BGR2GRAY)


def _less(there: np.ndarray | None, opacity: float, like: np.ndarray) -> np.ndarray | None:
    if opacity >= 1:
        return there
    return np.full(like.shape[:2], round(255 * float(opacity)), np.uint8) if there is None else cv2.convertScaleAbs(there, alpha=float(opacity))


def placed(colors: np.ndarray, there: np.ndarray | None, s: NodeSettings) -> tuple[np.ndarray, np.ndarray | None]:
    """Moved, resized and turned."""
    if abs(s.x) < 1e-5 and abs(s.y) < 1e-5 and abs(s.zoom - 1) < 1e-5 and abs(s.angle) < 1e-4:
        return colors, there
    high, wide = colors.shape[:2]
    if there is None:
        there = np.full((high, wide), 255, np.uint8)
    zoom, source = float(s.zoom), 1.0
    if zoom < 0.5:  # first smaller, or it gets rough
        source = max(0.02, zoom * 1.4)
        size = max(2, round(wide * source)), max(2, round(high * source))
        colors, there = (cv2.resize(p, size, interpolation=cv2.INTER_AREA) for p in (colors, there))
        source = size[0] / wide
    to = cv2.getRotationMatrix2D(((colors.shape[1] - 1) / 2, (colors.shape[0] - 1) / 2), -float(s.angle), zoom / source)
    to[:, 2] += [wide * (0.5 + float(s.x)) - 0.5 - (colors.shape[1] - 1) / 2, high * (0.5 + float(s.y)) - 0.5 - (colors.shape[0] - 1) / 2]
    way = cv2.INTER_CUBIC if zoom > 1.02 else cv2.INTER_LINEAR
    return cv2.warpAffine(colors, to, (wide, high), flags=way, borderMode=cv2.BORDER_REPLICATE), cv2.warpAffine(there, to, (wide, high), flags=cv2.INTER_LINEAR)


def shape_mask(s: NodeSettings, wide: int, high: int) -> np.ndarray:
    """A circle, a box or a stripe. Its sizes are shares of the short side."""
    small, tall = max(2, wide // FAST), max(2, high // FAST)
    unit = min(small, tall)
    x = (np.arange(small, dtype=np.float32) + 0.5 - small * (0.5 + float(s.x))) / unit
    y = ((np.arange(tall, dtype=np.float32) + 0.5 - tall * (0.5 + float(s.y))) / unit)[:, None]
    turn = math.radians(s.angle)
    across, down = x * math.cos(turn) + y * math.sin(turn), y * math.cos(turn) - x * math.sin(turn)
    half_wide, half_high = max(1e-3, float(s.wide) / 2), max(1e-3, float(s.high) / 2)
    if s.shape == "circle":
        far = (np.sqrt((across / half_wide) ** 2 + (down / half_high) ** 2) - 1) * min(half_wide, half_high)
    elif s.shape == "stripe":
        far = np.abs(down) - half_high
    else:
        far = np.maximum(np.abs(across) - half_wide, np.abs(down) - half_high)
    soft = max(1.2 / unit, float(s.soft) * 0.5)  # how wide the edge is
    share = np.clip(0.5 - far / soft, 0, 1)
    share = share * share * (3 - 2 * share)
    return cv2.resize((np.broadcast_to(share, (tall, small)) * 255).astype(np.uint8), (wide, high), interpolation=cv2.INTER_LINEAR)


@lru_cache(maxsize=12)
def colored(way: str, first: str, second: str, angle: float, wide: int, high: int) -> np.ndarray:
    """Nobody may change it: it is kept."""
    a, b = (np.float32(bgr(c)) for c in (first, second))
    if way == "plain":
        out = np.full((high, wide, 3), bgr(first), np.uint8)
    else:
        x, y = (np.arange(wide, dtype=np.float32) + 0.5) / wide - 0.5, ((np.arange(high, dtype=np.float32) + 0.5) / high - 0.5)[:, None]
        if way == "around":
            share = np.sqrt((x * wide) ** 2 + (y * high) ** 2) / math.hypot(wide / 2, high / 2)
        else:
            turn = math.radians(angle + (90 if way == "down" else 0))
            share = (x * math.cos(turn) + y * math.sin(turn)) / max(1e-3, abs(math.cos(turn)) + abs(math.sin(turn))) + 0.5
        share = np.broadcast_to(np.clip(share, 0, 1), (high, wide))[..., None]
        noise = np.random.default_rng(7).random((high, wide, 1), np.float32) - 0.5  # or stripes are seen in a slow change
        out = np.clip(a + (b - a) * share + noise + 0.5, 0, 255).astype(np.uint8)
    out.flags.writeable = False
    return out


@lru_cache(maxsize=24)
def written(text: str, family: str, size: int) -> np.ndarray | None:
    """How much of the text is at every place."""
    lines = [line for line in text.splitlines()] or [text]
    if not text.strip():
        return None
    font = QFont(family)
    font.setPixelSize(size)
    metrics = QFontMetricsF(font)
    pad = size * 0.25
    wide = min(8000, math.ceil(max(metrics.horizontalAdvance(line) for line in lines) + 2 * pad))
    high = min(8000, math.ceil(metrics.lineSpacing() * len(lines) + 2 * pad))
    image = QImage(wide, high, QImage.Format.Format_Grayscale8)
    image.fill(0)
    painter = QPainter(image)
    try:
        painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
        painter.setFont(font)
        painter.setPen(QColor(255, 255, 255))
        for number, line in enumerate(lines):
            box = QRectF(0, pad + number * metrics.lineSpacing(), wide, metrics.lineSpacing())
            painter.drawText(box, int(Qt.AlignmentFlag.AlignCenter | Qt.TextFlag.TextDontClip), line)
    finally:
        painter.end()
    done = np.frombuffer(image.constBits(), np.uint8).reshape(high, image.bytesPerLine())[:, :wide].copy()
    done.flags.writeable = False
    return done


def keyed(colors: np.ndarray, s: NodeSettings) -> np.ndarray:
    """How much stays of every place: nothing where the picture has this color. How bright it is doesn't matter much."""
    key = cv2.cvtColor(np.uint8([[bgr(s.color)]]), cv2.COLOR_BGR2YCrCb)[0, 0].astype(np.float32)
    small = cv2.cvtColor(colors, cv2.COLOR_BGR2YCrCb)
    far = np.sqrt((small[..., 1].astype(np.float32) - key[1]) ** 2 + (small[..., 2].astype(np.float32) - key[2]) ** 2)
    strong = max(20.0, float(math.hypot(key[1] - 128, key[2] - 128)))  # how far this color is from grey
    edge = strong * (0.15 + 0.85 * float(s.amount))
    soft = strong * (0.05 + 0.6 * float(s.soft))
    return np.clip((far - edge + soft / 2) / soft * 255, 0, 255).astype(np.uint8)


def without_spill(colors: np.ndarray, color: str) -> np.ndarray:
    """The light of a green or blue wall on hair and skin."""
    key = bgr(color)
    main = int(np.argmax(key))
    if main == 2 or key[main] < 1.3 * max(1, sorted(key)[1]):  # a red wall would take the red out of skin
        return colors
    parts = list(cv2.split(colors))
    parts[main] = cv2.min(parts[main], cv2.max(*(p for n, p in enumerate(parts) if n != main)))
    return cv2.merge(parts)


def fused(picture: np.ndarray, comp: Comp, one, person: np.ndarray | None, motion: np.ndarray | None, films: dict[str, np.ndarray]) -> np.ndarray:
    """The finished picture. `one` is the `Struck` of the whole effect. With nothing connected to the result, the picture stays as it was."""
    run = _Run(comp, picture, one, person, motion, films)
    made = run.sheet(next(n.id for n in comp.nodes if n.kind == "result"))
    if made is None:
        return picture
    colors = as_colors(made)
    return colors if made.there is None or made.colors is None else masked(np.zeros_like(colors), colors, made.there)


def pieces(picture: np.ndarray, comp: Comp, one, person: np.ndarray | None = None, films: dict[str, np.ndarray] | None = None) -> dict[str, np.ndarray]:
    """What comes out of every box, for the small pictures in the panel. Where nothing is, it is dark grey."""
    run, done = _Run(comp, picture, one, person, None, films or {}), {}
    for node in comp.nodes:
        made = run.sheet(node.id)
        if made is not None:
            colors = as_colors(made)
            done[node.id] = colors if made.there is None or made.colors is None else masked(np.full_like(colors, 38), colors, made.there)
    return done
