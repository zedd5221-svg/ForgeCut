"""One moment of a coding edit: the editor with the code that is typed until now, seen by the camera.

The page is drawn first, flat, only where the camera looks, and then laid into the picture. Light is added to what is
below, so it also works over a video. Text is painted by Qt, which needs a QGuiApplication."""

import math
import random
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field
from functools import lru_cache

import cv2
import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QFont, QFontDatabase, QFontMetricsF, QImage, QPainter, QPen

from ..analysis.lyrics import plain
from ..core.fonts import font_of
from ..graphics.paper import pixels
from ..plan.schema import CodeLine, CodeSong, EffectSettings, SungWord
from .camera import HIGH, STYLES, Way, onto_screen, way_of
from .languages import LANGUAGES
from .themes import Theme, brackets, painted, theme_of
from .typed import Row, Typing, typed
from .write import MUSIC, phrases, write

FONTS = ("Cascadia Code", "Cascadia Mono", "Consolas", "Lucida Console", "Courier New")
ABOVE, BELOW = 8, 2  # lines around the one that is typed
SIDE = 7  # letters left of the code: line numbers and marks
KEEP = 6  # shows that stay ready
FADE = 0.9  # seconds in which it comes and goes


def _sheet(wide: int, high: int, paint: Callable[[QPainter], None]) -> np.ndarray:
    image = QImage(max(1, wide), max(1, high), QImage.Format.Format_ARGB32_Premultiplied)
    image.fill(Qt.GlobalColor.transparent)
    painter = QPainter(image)
    painter.setRenderHints(QPainter.RenderHint.Antialiasing | QPainter.RenderHint.TextAntialiasing)
    try:
        paint(painter)
    finally:
        painter.end()
    return pixels(image).copy()


def bgr(color: str) -> np.ndarray:
    return np.array([int(color[n : n + 2], 16) for n in (5, 3, 1)], np.float32)


@lru_cache(maxsize=32)
def _family(name: str) -> str:
    if name and QFontDatabase.hasFamily(name):
        return name
    return next((f for f in FONTS if QFontDatabase.hasFamily(f)), "Courier New")


@lru_cache(maxsize=64)
def _font(name: str, letter: int, leans: bool = False, thick: bool = True) -> QFont:
    """So large that a letter is `letter` pixels wide."""
    family, weight = font_of(_family(name))
    probe = QFont(family)
    probe.setPixelSize(100)
    made = QFont(family)
    made.setPixelSize(max(1, round(letter * 100 / max(20.0, QFontMetricsF(probe).horizontalAdvance("n")) * (1.0 if QFontDatabase.isFixedPitch(family) else 0.95))))
    made.setWeight(QFont.Weight.DemiBold if thick else QFont.Weight.Normal)
    made.setItalic(leans)
    made.setHintingPreference(QFont.HintingPreference.PreferNoHinting)
    return made


class Show:
    """Everything about one edit that stays the same for all of its pictures."""

    def __init__(self, code: CodeSong):
        self.code = code
        self.typing: Typing = typed(code)
        self.language = LANGUAGES.get(code.language) or LANGUAGES["typescript"]
        self.tab = self.language.tab
        self._ways: dict[tuple, Way] = {}
        self._strips: OrderedDict[tuple, np.ndarray] = OrderedDict()
        self._room = 0

    def way(self, style: str, seed: int, across: float) -> Way:
        key = (style, seed, round(across))
        if key not in self._ways:
            if len(self._ways) > 8:
                self._ways.clear()
            self._ways[key] = way_of(self.code, self.typing, style if style in STYLES else "follow", seed, round(across), self.tab)
        return self._ways[key]

    def kept(self, key: tuple, make: Callable[[], np.ndarray]) -> np.ndarray:
        """A painted piece. The ones that were not used for long go first."""
        if (there := self._strips.get(key)) is not None:
            self._strips.move_to_end(key)
            return there
        made = self._strips[key] = make()
        self._room += made.nbytes
        while self._room > 48 * 1024**2 and len(self._strips) > 24:
            self._room -= self._strips.popitem(last=False)[1].nbytes
        return made


_shows: OrderedDict[int, Show] = OrderedDict()


def show_of(code: CodeSong) -> Show:
    """The plan never changes, so the same object always has the same show."""
    there = _shows.get(id(code))
    if there is None or there.code is not code:
        there = _shows[id(code)] = Show(code)
        while len(_shows) > KEEP:
            _shows.popitem(last=False)
    _shows.move_to_end(id(code))
    return there


@lru_cache(maxsize=16)
def from_text(text: str, length: float, seed: int) -> CodeSong:
    """Without a song: these lines, typed one after another in this time."""
    chance = random.Random(f"text {seed}")
    rows = [[w for w in row.split() if plain(w)] for row in text.splitlines()]
    rows = [row for row in rows if row] or [["hello", "world"]]
    letters = sum(len(w) + 1.5 for row in rows for w in row) + 5 * len(rows)
    each, at, lines = max(0.1, length - 0.9) / letters, 0.25, []
    for row in rows:
        line = []
        at += 2.5 * each
        for word in row:
            line.append(SungWord(text=word[:60], start=at, end=at + len(word) * each))
            at += (len(word) + 1.5) * each
        lines.append(line)
        at += 2.5 * each
    language = chance.choice(list(LANGUAGES))
    beats = [n * 0.5 for n in range(int(length * 2) + 1)]
    return CodeSong(end=length, lines=tuple(write(phrases(lines), language, chance, 0.6, "song", "", 0.0)), language=language, title="song", beats=tuple(beats), power=(0.5,) * len(beats))


# Pieces of the page


def _strip(show: Show, line: CodeLine, letter: int, theme: Theme, family: str) -> np.ndarray:
    """A whole line of code, as light on black."""

    def make() -> np.ndarray:
        high, base = round(letter * HIGH), letter * HIGH * 0.72
        colors = painted(line.code, show.code.language, theme)

        def paint(q: QPainter) -> None:
            straight, leaning = _font(family, letter), _font(family, letter, True)
            sizes = QFontMetricsF(straight)
            for n, (c, (color, leans)) in enumerate(zip(line.code, colors)):
                if c != " ":
                    q.setFont(leaning if leans else straight)
                    q.setPen(QColor(color))
                    q.drawText(QPointF(letter * (n + 1) + (letter - sizes.horizontalAdvance(c)) / 2, base), c)

        return _sheet(letter * (len(line.code) + 2), high, paint)[..., :3]

    return show.kept(("line", line.code, letter, theme, family), make)


def _words(show: Show, text: str, letter: int, color: str, family: str, size: float = 1.0) -> np.ndarray:
    def make() -> np.ndarray:
        high, small = round(letter * HIGH), max(1, round(letter * size))
        letters = _font(family, small, thick=False)
        wide = math.ceil(QFontMetricsF(letters).horizontalAdvance(text)) + 2
        return _sheet(wide, high, lambda q: (q.setFont(letters), q.setPen(QColor(color)), q.drawText(QPointF(0, letter * HIGH * 0.72), text)))[..., :3]

    return show.kept(("words", text, letter, color, family, size), make)


def _guesses(line: CodeLine, seed: int) -> list[str]:
    """The word that is typed, and two others that the editor would have liked."""
    words = [plain(w.text) for w in line.words if len(plain(w.text)) > 1] or ["song"]
    chance = random.Random(f"{line.code} {seed}")
    right = words[-1]
    others = [w for w in (*words[:-1], *MUSIC, "heart", "always", "forever", "nothing", "home") if w != right and w[0] != right[0]]
    return [right, *chance.sample(sorted(set(others)), 2)]


def _menu(show: Show, line: CodeLine, letter: int, theme: Theme, family: str, seed: int) -> np.ndarray:
    """What the editor thinks that comes next. With how solid it is."""

    def make() -> np.ndarray:
        rows, small = _guesses(line, seed), letter * 0.72
        high, wide = round(small * 1.95), round(small * max(18, max(map(len, rows)) + 11))
        kinds = random.Random(f"{line.code} kinds {seed}").sample(("word", "feeling", "method", "const", "promise", "verse", "chorus"), 3)

        def paint(q: QPainter) -> None:
            q.setPen(QPen(QColor(theme.glow), max(1.0, letter * 0.04)))
            q.setBrush(QColor(12, 16, 28))
            q.drawRoundedRect(QRectF(1, 1, wide - 2, high * 3 + small * 0.4 - 2), small * 0.25, small * 0.25)
            q.setPen(Qt.PenStyle.NoPen)
            choice = QColor(theme.function)
            choice.setAlphaF(0.36)
            q.setBrush(choice)
            q.drawRect(QRectF(small * 0.15, small * 0.2, wide - small * 0.3, high))
            letters, tiny = _font(family, round(small)), _font(family, max(1, round(small * 0.7)), thick=False)
            for n, word in enumerate(rows):
                top = small * 0.2 + n * high
                q.setPen(Qt.PenStyle.NoPen)
                q.setBrush(QColor(theme.names[n % len(theme.names)]))
                q.drawRoundedRect(QRectF(small * 0.55, top + high * 0.3, high * 0.4, high * 0.4), small * 0.12, small * 0.12)
                q.setFont(letters)
                q.setPen(QColor("#FFFFFF" if n == 0 else theme.sign))
                q.drawText(QRectF(small * 2.1, top, wide, high), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, word[:24])
                q.setFont(tiny)
                q.setPen(QColor(theme.sign))
                q.drawText(QRectF(0, top, wide - small * 0.6, high), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, kinds[n])

        return _sheet(wide, round(high * 3 + small * 0.4), paint)

    return show.kept(("menu", line.code, letter, theme, family, seed), make)


def _error(show: Show, text: str, letter: int, family: str) -> np.ndarray:
    def make() -> np.ndarray:
        small = max(1, round(letter * 0.68))
        letters, high = _font(family, small, thick=False), round(letter * HIGH)
        wide = math.ceil(QFontMetricsF(letters).horizontalAdvance("! " + text) + small * 2)

        def paint(q: QPainter) -> None:
            q.setPen(Qt.PenStyle.NoPen)
            q.setBrush(QColor(120, 12, 34, 190))
            q.drawRoundedRect(QRectF(0, high * 0.16, wide, high * 0.7), small * 0.4, small * 0.4)
            q.setFont(letters)
            q.setPen(QColor("#FF6B81"))
            q.drawText(QRectF(small, high * 0.16, wide, high * 0.7), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, "! " + text)

        return _sheet(wide, high, paint)

    return show.kept(("error", text, letter, family), make)


def file_name(code: CodeSong) -> str:
    language = LANGUAGES.get(code.language) or LANGUAGES["typescript"]
    name = "".join(c if c.isalnum() else "-" for c in (code.title or "song").lower())
    while "--" in name:
        name = name.replace("--", "-")
    return (name.strip("-") or "song")[:40] + language.ending


def _tabs(show: Show, letter: int, theme: Theme, family: str) -> np.ndarray:
    """The top of the editor: the open files, and where the file is."""

    def make() -> np.ndarray:
        code, high = show.code, round(letter * HIGH)
        name, small = file_name(code), max(1, round(letter * 0.8))
        second = (code.maker or "readme") + (".md" if not code.maker else "")
        letters = _font(family, small, thick=False)
        sizes = QFontMetricsF(letters)
        first = sizes.horizontalAdvance(name) + small * 5
        next_one = sizes.horizontalAdvance(second) + small * 4
        path = " › ".join((*show.language.path, name, "…"))
        wide = math.ceil(max(first + next_one + letter * 26, sizes.horizontalAdvance(path) + letter * 4))

        def paint(q: QPainter) -> None:
            q.fillRect(QRectF(0, 0, wide, high), QColor(16, 20, 32))
            q.fillRect(QRectF(0, 0, first, high), QColor(9, 12, 22))
            q.fillRect(QRectF(0, 0, first, max(1.0, high * 0.05)), QColor(theme.function))
            q.setFont(letters)
            q.setPen(Qt.PenStyle.NoPen)
            for at, color in ((small * 1.1, theme.function), (first + small * 1.1, theme.names[0])):
                q.setBrush(QColor(color))
                q.drawEllipse(QPointF(at, high * 0.5), small * 0.32, small * 0.32)
            q.setPen(QColor(theme.text))
            q.drawText(QRectF(small * 2, 0, first, high), Qt.AlignmentFlag.AlignVCenter, name)
            q.setPen(QColor(theme.sign))
            q.drawText(QRectF(0, 0, first - small * 0.8, high), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, "×")
            q.drawText(QRectF(first + small * 2, 0, next_one, high), Qt.AlignmentFlag.AlignVCenter, second)
            q.setPen(QColor(theme.comment))
            q.drawText(QRectF(small, high, wide, high), Qt.AlignmentFlag.AlignVCenter, path)

        return _sheet(wide, high * 2, paint)[..., :3]

    return show.kept(("tabs", letter, theme, family), make)


# The page


@dataclass
class Page:
    """A part of the page, flat. Counts in letters from the start of the code, and in lines."""

    left: int
    top: int
    letter: int
    picture: np.ndarray
    lights: list[tuple[float, float, str, float]] = field(default_factory=list)  # glowing places: x, y, color, how strong

    @property
    def line(self) -> int:
        return round(self.letter * HIGH)

    def add(self, x: float, row: float, piece: np.ndarray, much: float = 1.0) -> None:
        """Light on the page."""
        if (cut := self._cut(x, row, piece)) and much > 0.01:
            (a, b, c, d), piece = cut
            lit = piece if much > 0.995 else cv2.convertScaleAbs(piece, alpha=much)
            self.picture[b:d, a:c] = cv2.add(self.picture[b:d, a:c], lit)

    def lay(self, x: float, row: float, piece: np.ndarray, much: float = 1.0) -> None:
        """Something solid: blue, green, red and how solid it is."""
        if (cut := self._cut(x, row, piece)) and much > 0.01:
            (a, b, c, d), piece = cut
            there = piece if much > 0.995 else cv2.convertScaleAbs(piece, alpha=much)
            below = self.picture[b:d, a:c].astype(np.uint16) * (255 - there[..., 3:].astype(np.uint16)) // 255
            self.picture[b:d, a:c] = np.minimum(255, below + there[..., :3]).astype(np.uint8)

    def fill(self, x: float, row: float, wide: float, high: float, color: np.ndarray, much: float = 1.0) -> None:
        a, c = (min(max(0, round((v - self.left) * self.letter)), self.picture.shape[1]) for v in (x, x + wide))
        b, d = (min(max(0, round((v - self.top) * self.line)), self.picture.shape[0]) for v in (row, row + high))
        if c > a and d > b and much > 0.01:
            self.picture[b:d, a:c] = cv2.add(self.picture[b:d, a:c], np.broadcast_to((color * much).clip(0, 255).astype(np.uint8), (d - b, c - a, 3)))

    def _cut(self, x: float, row: float, piece: np.ndarray):
        a, b = round((x - self.left) * self.letter), round((row - self.top) * self.line)
        high, wide = piece.shape[:2]
        c, d = min(self.picture.shape[1], a + wide), min(self.picture.shape[0], b + high)
        left, top = max(0, a), max(0, b)
        return ((left, top, c, d), piece[top - b : d - b, left - a : c - a]) if c > left and d > top else None


def _size(letter: float) -> int:
    """Pieces are painted in a few sizes only, so they can be used again."""
    return min(150, max(5, math.ceil(5 * 1.22 ** math.ceil(math.log(max(5.0, letter) / 5) / math.log(1.22) - 0.15))))


def _page(show: Show, s: EffectSettings, theme: Theme, t: float, left: int, right: int, top: int, bottom: int, letter: int) -> Page:
    rows, typing = show.typing.rows, show.typing
    page = Page(left, top, letter, np.zeros((round(letter * HIGH) * (bottom - top), letter * (right - left), 3), np.uint8))
    move = typing.cursor(t)
    current = int(typing.row[move]) if move >= 0 else 0
    column = float(typing.column[move]) if move >= 0 else 0.0
    glow = bgr(theme.glow)
    if s.shape == "grid":
        for x in range(left - left % 4, right, 4):
            page.fill(x, top, 0.05, bottom - top, glow, 0.12)
        for y in range(top, bottom, 2):
            page.fill(left, y, right - left, 0.03, glow, 0.12)
    if top <= -1:
        page.add(-SIDE + 1, -3, _tabs(show, letter, theme, s.font), 0.85)
    if not rows:
        return page
    now = rows[current]
    indent = now.line.depth * show.tab
    since = max(0.0, t - now.come) if move >= 0 else 0.0
    page.fill(left, current, right - left, 1, bgr(theme.band), 0.52 * min(1.0, since / 0.12 + 0.2))
    seen = [n for n in range(max(0, top), min(len(rows), bottom)) if n == current or (len(rows[n].times) and rows[n].times[0] <= t) or (not rows[n].line.code and n < current)]
    for n in seen:
        row, x = rows[n], rows[n].line.depth * show.tab
        away = abs(current - n)
        much = 1.0 if n == current else max(0.2, 0.66 * math.exp(-(away - 1) / 4.2))
        if n == current - 1:  # the one before gets darker slowly
            much += (1 - much) * math.exp(-since / 0.18)
        page.add(-2.2 - 0.62 * len(str(n + 1)), n, _words(show, str(n + 1), letter, theme.text if n == current else theme.sign, s.font, 0.62), 0.8 if n == current else 0.4)
        if row.line.code:
            page.fill(-1.3, n + 0.04, 0.16, 0.92, bgr("#2EA043" if n % 7 else "#D29922"), 0.75)
        for k in range(row.line.depth):
            page.fill(k * show.tab + 0.1, n, 0.05, 1, bgr(theme.sign), 0.28)
        there = int(np.searchsorted(row.times, t + 1e-6, side="right"))
        if not there:
            continue
        strip = _strip(show, row.line, letter, theme, s.font)
        page.add(x - 1, n, strip[:, : letter * (there + 1) + (letter if there == len(row.line.code) else 0)], much)
        if n != current:
            continue
        fresh = int(np.searchsorted(row.times, t - 0.11, side="right"))  # the newest letters are brighter
        if fresh < there:
            page.add(x + fresh, n, strip[:, letter * (fresh + 1) : letter * (there + 1)], 0.35)
        flipped = strip[::-1, : letter * (there + 1)]  # and all of it is seen again below, as in a dark mirror
        fading = np.linspace(0.42, 0.0, flipped.shape[0], dtype=np.float32)[:, None, None]
        page.add(x - 1, n + 0.94, (flipped * fading).astype(np.uint8))
        for a, b in brackets(row.line.code):  # brackets that belong together light up for a moment
            if b < there and (age := t - float(row.times[b])) < 0.7:
                for place in (a, b):
                    _box(page, x + place, n, bgr(theme.brackets[0]), 0.7 * (1 - age / 0.7))
        _extra(page, show, s, theme, row, n, x, there, t)
    if move >= 0:
        came = float(typing.at[move])
        was = float(typing.column[move - 1]) if move and typing.row[move - 1] == current else column
        slid = was + (column - was) * (1 - math.exp(-(t - came) / 0.022))
        idle = t - came
        lit = 1.0 if idle < 0.6 else 0.5 + 0.5 * math.cos((idle - 0.6) * math.pi * 1.7) ** 3
        wrong = now.line.extra == "error" and len(now.times) and t > now.times[len(now.times) // 2]
        color = bgr("#FFB3C1") if wrong else 255 - (255 - glow) * 0.35
        page.fill(indent + slid + 0.02, current + 0.1, 0.2, 0.8, color, max(0.0, lit))
        page.lights.append((indent + slid, (current + 0.5) * HIGH, "#FF5C7A" if wrong else theme.glow, 0.9 * max(0.15, lit)))
    return page


def _box(page: Page, x: float, row: float, color: np.ndarray, much: float) -> None:
    for a, b, wide, high in ((x, row + 0.08, 1, 0.04), (x, row + 0.88, 1, 0.04), (x, row + 0.08, 0.06, 0.84), (x + 0.94, row + 0.08, 0.06, 0.84)):
        page.fill(a, b, wide, high, color, much)


def _extra(page: Page, show: Show, s: EffectSettings, theme: Theme, row: Row, n: int, x: int, there: int, t: float) -> None:
    """What the editor shows beside the line."""
    line, letter = row.line, page.letter
    if not line.extra or not len(row.times):
        return
    spans = [row.places[k] for k in sorted(row.places)]
    if line.extra == "ghost":  # it already knows how the line ends
        strip = _strip(show, line, letter, theme, s.font)
        page.add(x + there, n, strip[:, letter * (there + 1) :], 0.2 * min(1.0, (t - row.come) / 0.2))
    elif line.extra == "error":
        a, b = max(spans, key=lambda p: p[1] - p[0], default=(0, len(line.code)))
        if there > a:
            age = t - float(row.times[a])
            wave = _squiggle(show, min(b, there) - a, letter)
            page.add(x + a, n, wave, min(1.0, age / 0.1))
            page.lights.append((x + (a + b) / 2, (n + 0.5) * HIGH, "#FF2E4D", 0.5 * min(1.0, age / 0.3)))
        if line.note and (age := t - float(row.times[min(b, len(row.times)) - 1])) > 0:
            come = min(1.0, age / 0.16)
            page.lay(x + len(line.code) + 2.4 - 0.8 * (1 - come), n, _error(show, line.note, letter, s.font), come)
    elif line.extra == "select":
        age = t - float(row.times[-1]) - 0.05
        if age > 0:
            page.fill(x, n + 0.02, len(line.code) * min(1.0, age / 0.2), 0.96, bgr(theme.function), 0.34)
    elif line.extra == "suggest" and spans:
        a, b = spans[-1]
        first, last = float(row.times[a]) - 0.12, float(row.times[b - 1]) + 0.05
        come = min(1.0, max(0.0, (t - first) / 0.09)) * min(1.0, max(0.0, 1 - (t - last) / 0.12))
        if come > 0:
            page.lay(x + a, n + 1.08 + 0.1 * (1 - come), _menu(show, line, letter, theme, s.font, s.seed), come)


def _squiggle(show: Show, many: int, letter: int) -> np.ndarray:
    def make() -> np.ndarray:
        wide, high = letter * max(1, many), round(letter * HIGH)
        x = np.arange(wide * 2) / 2
        y = high * 0.88 + letter * 0.09 * np.sin(x / letter * 2 * math.pi * 1.6)
        picture = np.zeros((high, wide, 3), np.uint8)
        cv2.polylines(picture, [np.round(np.stack([x, y], 1) * 16).astype(np.int32)], False, (92, 64, 255), max(1, round(letter * 0.08)), cv2.LINE_AA, 4)
        return picture

    return show.kept(("wave", many, letter), make)


# Behind the code


@lru_cache(maxsize=4)
def _noise(high: int, wide: int) -> np.ndarray:
    """So that dark colors don't show rings."""
    return np.random.default_rng(3).integers(0, 3, (high, wide, 1), np.uint8).repeat(3, 2)


def _behind(s: EffectSettings, theme: Theme, t: float, beat: float, wide: int, high: int) -> np.ndarray | None:
    chance = np.random.default_rng(s.seed + 11)
    a, b = bgr(theme.haze[0]), bgr(theme.haze[1])
    if s.shape == "haze":
        w, h = max(8, wide // 24), max(8, high // 24)
        y, x = np.mgrid[0:h, 0:w].astype(np.float32)
        light = np.zeros((h, w, 3), np.float32)
        for n, color in enumerate((a, b, a * 0.6 + b * 0.4)):
            p, q, r = chance.random(3) * 6.28
            cx, cy = (0.5 + 0.38 * math.sin(t * (0.23 + 0.05 * n) + p)) * w, (0.5 + 0.36 * math.sin(t * (0.19 + 0.04 * n) + q)) * h
            light += np.exp(-(((x - cx) / (0.42 * w)) ** 2 + ((y - cy) / (0.3 * h)) ** 2))[..., None] * color * (0.42 + 0.12 * math.sin(t * 0.7 + r))
        big = cv2.resize(light * (0.42 + 0.2 * beat), (wide, high), interpolation=cv2.INTER_CUBIC)
        return cv2.add(big.clip(0, 255).astype(np.uint8), _noise(high, wide))
    if s.shape == "dust":
        w, h, many = max(8, wide // 2), max(8, high // 2), 34
        picture, side = np.zeros((h, w, 3), np.uint8), min(w, h)
        x, y, far, turn = (chance.random(many) for _ in range(4))
        for n in range(many):
            px = (x[n] + 0.03 * math.sin(t * 0.6 + turn[n] * 6.28)) * w
            py = ((y[n] - t * (0.012 + 0.05 * far[n])) % 1.1 - 0.05) * h
            color = ((a if n % 2 else b) * 0.7 + bgr(theme.glow) * 0.12) * (1.1 - 0.75 * far[n]) * (0.7 + 0.4 * beat)  # the near ones are large and faint
            cv2.circle(picture, (round(px * 16), round(py * 16)), round((0.004 + 0.045 * far[n] ** 2) * side * 16), color.clip(0, 255).tolist(), -1, cv2.LINE_AA, 4)
        return cv2.resize(cv2.GaussianBlur(picture, (0, 0), max(0.8, side * 0.005)), (wide, high), interpolation=cv2.INTER_LINEAR)
    if s.shape == "rain":
        tall = max(8, round(min(wide, high) / 26))
        across, down = math.ceil(wide / tall / 0.62), math.ceil(high / tall)
        letters = _letters(s.font, max(5, round(tall * 0.62)), tall)
        speed, start = 3 + 8 * chance.random(across), chance.random(across) * down * 2
        head = (start + t * speed) % (down * 1.9)
        trail = head[None] - np.arange(down)[:, None]
        light = np.where(trail >= 0, np.exp(-trail / 5.5), 0) * 0.34
        which = (chance.integers(0, len(letters), (down, across)) + int(t * 3) * chance.integers(0, 2, (down, across))) % len(letters)
        page = (letters[which] * light[..., None, None]).transpose(0, 2, 1, 3).reshape(down * tall, -1)
        page = page[:high, :wide]
        page = np.pad(page, ((0, high - page.shape[0]), (0, wide - page.shape[1])))
        return (page[..., None] / 255 * (bgr(theme.glow) * 0.9)).clip(0, 255).astype(np.uint8)
    return None


@lru_cache(maxsize=4)
def _letters(family: str, wide: int, high: int) -> np.ndarray:
    font = _font(family, wide)
    return np.stack([_sheet(wide, high, lambda q, c=c: (q.setFont(font), q.setPen(QColor("#FFFFFF")), q.drawText(QRectF(-wide, 0, wide * 3, high), Qt.AlignmentFlag.AlignCenter, c)))[..., 3] for c in "01{}[]()<>=;:+*/&|!?#$%azkxy"]).astype(np.float32)


# All of it


def moment(p: np.ndarray, s: EffectSettings, at: float, left: float, song: float | None = None) -> np.ndarray:
    """`p` is the picture below. `song` is where the song is now, or None when it isn't in the video."""
    code = s.code or from_text(s.text, round(at + left, 2), s.seed)
    show, t = show_of(code), song if song is not None else code.begin + at
    high, wide = p.shape[:2]
    side = min(high, wide)
    theme = theme_of(s.skin, s.color, s.color2, s.color3)
    letter = side * (0.03 + 0.074 * s.size)
    way = show.way(s.way, s.seed, wide / letter)
    there = _smooth((t - code.begin) / 0.5 + 0.5) * _smooth(min((code.end - t) / FADE, left / 0.35 + 0.05))
    if there <= 0.004:
        return cv2.convertScaleAbs(p, alpha=1.0) if s.x <= 0 else p
    beat = way.pulse(t) * s.speed
    light, middle, slope = _seen(show, s, theme, way, t, letter, beat, wide, high)
    out = _focused(light, middle, slope, s.blur, side)
    out = _glowing(out, s.strength * (1 + 0.45 * beat), side)
    if there < 0.995:
        out = cv2.convertScaleAbs(out, alpha=there)
    if (split := round(side * 0.011 * max(0.0, way.pulse(t, 0.07) * s.speed - 0.28))) > 0:  # the colors come apart on a strong beat
        blue, red = out[..., 0].copy(), out[..., 2].copy()
        out[:, :-split, 0], out[:, split:, 2] = blue[:, split:], red[:, :-split]
    behind = _behind(s, theme, t, beat, wide, high)
    below = cv2.convertScaleAbs(p, alpha=max(0.0, 1 - s.x * there)) if s.x > 0 else p
    if behind is not None:
        below = cv2.add(below, cv2.convertScaleAbs(behind, alpha=there * (0.35 + 0.65 * s.x)))
    return cv2.add(below, out)


def _smooth(share: float) -> float:
    share = min(1.0, max(0.0, share))
    return share * share * (3 - 2 * share)


def _seen(show: Show, s: EffectSettings, theme: Theme, way: Way, t: float, letter: float, beat: float, wide: int, high: int) -> tuple[np.ndarray, tuple[float, float], float]:
    """The page as the camera sees it, where in the picture the cursor is, and how much the line there slopes."""
    much, side = 1.7 * s.amount, min(wide, high)

    def look(at: float) -> np.ndarray:
        point = way.at(at).copy()
        point[1] += 0.5 * HIGH  # the middle of the line
        point[5] *= 1 + 0.05 * way.pulse(at) * s.speed
        return onto_screen(point, letter, wide, high, much, s.angle)

    now, x, y = look(t), *way.at(t)[:2]
    close = way.at(t)[5]
    back = np.linalg.inv(now)
    corners = back @ np.array([[0, wide, wide, 0, wide / 2, wide / 2], [0, 0, high, high, 0, high], [1] * 6], float)
    ahead = corners[2] > 1e-6
    xs, ys = corners[0][ahead] / corners[2][ahead], corners[1][ahead] / corners[2][ahead]
    if not len(xs):
        xs, ys = np.array([x]), np.array([y])
    reach = 1.7 * wide / letter / close
    left, right = max(math.floor(min(xs.min(), x)), math.floor(x - reach), -SIDE - 12) - 1, min(math.ceil(max(xs.max(), x)), math.ceil(x + reach)) + 1
    current = y / HIGH
    top = max(math.floor(ys.min() / HIGH), math.floor(current) - round(ABOVE / min(1, close)), -4)
    bottom = min(math.ceil(ys.max() / HIGH), math.ceil(current) + BELOW + 3) + 1
    left, right, top, bottom = left, max(right, left + 4), top, max(bottom, top + 2)
    size = _size(letter * close)
    page = _page(show, s, theme, t, left, right, top, bottom, size)
    line = page.line / HIGH  # the rounded height of a line, in letters
    to_page = np.array([[1 / size, 0, left], [0, 1 / line, top * HIGH], [0, 0, 1]])
    flags = cv2.INTER_LINEAR
    # what moves quickly is blurred, as by a real camera
    before, spots = look(t - 0.021), np.array([[x, x + 4, x], [y, y, y - 2 * HIGH], [1, 1, 1]], float)
    moved = max(float(np.hypot(*((a[:2] / a[2]) - (b[:2] / b[2])))) for a, b in zip((now @ spots).T, (before @ spots).T))
    many = min(12, max(1, math.ceil(moved / max(1.5, side * 0.0035))))
    if many == 1:
        light = cv2.warpPerspective(page.picture, now @ to_page, (wide, high), flags=flags)
    else:
        share = 0.5 if many > 3 else 1.0  # a quick one is blurred anyway, so a small picture is enough
        w, h = max(1, round(wide * share)), max(1, round(high * share))
        less = np.diag([w / wide, h / high, 1.0])
        whole = np.zeros((h, w, 3), np.uint16)
        for n in range(many):
            whole = cv2.add(whole, cv2.warpPerspective(page.picture, less @ look(t - 0.021 * n / (many - 1)) @ to_page, (w, h), flags=flags), dtype=cv2.CV_16U)
        light = cv2.convertScaleAbs(whole, alpha=1 / many)
        if (step := moved / (many - 1)) > 1.2:  # no stripes between them
            light = cv2.GaussianBlur(light, (0, 0), min(9.0, step * 0.42) * share)
        if share < 1:
            light = cv2.resize(light, (wide, high), interpolation=cv2.INTER_LINEAR)
    for lx, ly, color, strong in page.lights:
        place = now @ np.array([lx, ly, 1.0])
        if place[2] > 1e-6:
            _shine(light, place[0] / place[2], place[1] / place[2], letter * close * 3.4, bgr(color) * 0.3 * strong * (0.35 + s.strength))
    a, b = (now @ np.array([x + d, y + 0.5 * HIGH, 1.0]) for d in (0.0, 3.0))
    a, b = a[:2] / a[2], b[:2] / b[2]
    return light, (float(a[0]), float(a[1])), math.atan2(b[1] - a[1], b[0] - a[0])


@lru_cache(maxsize=2)
def _spot(size: int) -> np.ndarray:
    y, x = np.mgrid[0:size, 0:size].astype(np.float32) / (size - 1) * 2 - 1
    return (np.maximum(0, 1 - np.sqrt(x * x + y * y)) ** 2.2)[..., None]


def _shine(p: np.ndarray, x: float, y: float, reach: float, color: np.ndarray) -> None:
    """A soft light, added to the picture."""
    a, b, c, d = math.floor(x - reach), math.floor(y - reach), math.ceil(x + reach), math.ceil(y + reach)
    left, top, right, bottom = max(0, a), max(0, b), min(p.shape[1], c), min(p.shape[0], d)
    if right - left < 2 or bottom - top < 2 or c - a > 4 * max(p.shape):
        return
    m = np.array([[63 / (c - a), 0, (left - a) * 63 / (c - a)], [0, 63 / (d - b), (top - b) * 63 / (d - b)]], np.float32)
    light = cv2.warpAffine(_spot(64) * color.astype(np.float32), m, (right - left, bottom - top), flags=cv2.INTER_LINEAR | cv2.WARP_INVERSE_MAP)
    p[top:bottom, left:right] = cv2.add(p[top:bottom, left:right], light.clip(0, 255).astype(np.uint8))


def _focused(p: np.ndarray, middle: tuple[float, float], slope: float, much: float, side: int) -> np.ndarray:
    """Sharp is only the line that is typed, near the cursor."""
    if much <= 0.02:
        return p
    high, wide = p.shape[:2]
    half = cv2.resize(p, (max(1, wide // 2), max(1, high // 2)), interpolation=cv2.INTER_AREA)
    soft = cv2.resize(cv2.GaussianBlur(half, (0, 0), max(0.5, side * 0.0075 * much)), (wide, high), interpolation=cv2.INTER_LINEAR)
    w, h = max(2, wide // 16), max(2, high // 16)
    y, x = np.mgrid[0:h, 0:w].astype(np.float32)
    dx, dy = (x + 0.5) * wide / w - middle[0], (y + 0.5) * high / h - middle[1]
    along, away = dx * math.cos(slope) + dy * math.sin(slope), -dx * math.sin(slope) + dy * math.cos(slope)
    far = np.sqrt((away / (0.3 * side)) ** 2 + (along / (0.62 * side)) ** 2)
    blurred = cv2.resize(np.clip((far - 0.3) / 0.75, 0, 1), (wide, high), interpolation=cv2.INTER_LINEAR)
    return cv2.blendLinear(p, soft, 1 - blurred, blurred)


def _glowing(p: np.ndarray, much: float, side: int) -> np.ndarray:
    if much <= 0.02:
        return p
    high, wide = p.shape[:2]
    small = cv2.resize(p, (max(1, wide // 4), max(1, high // 4)), interpolation=cv2.INTER_AREA)
    small = cv2.subtract(small, (34, 34, 34, 0))  # only what is bright glows
    near, far = cv2.GaussianBlur(small, (0, 0), max(0.5, side * 0.0022)), cv2.GaussianBlur(small, (0, 0), max(0.8, side * 0.0085))
    light = cv2.addWeighted(near, 0.42 * much, far, 1.0 * much, 0)
    return cv2.add(p, cv2.resize(light, (wide, high), interpolation=cv2.INTER_LINEAR))

