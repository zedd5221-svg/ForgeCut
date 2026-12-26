"""Where the pieces of a graphic lie, and when each of them comes in.

Places are in units of the short side of the video, from its left top corner. Times are seconds after the graphic starts.
"""

from dataclasses import dataclass, replace
from functools import lru_cache

import numpy as np

from ..plan.schema import GraphicSettings
from .paper import WHITE, Look

SLIDE = 0.34  # seconds that a piece moves
POP = 0.2
COVERED = 1.0  # seconds until the paper covers the room
SHRINK = 0.42  # seconds; the video becomes a picture on the page
FRAME = (0.10, 0.215, 0.90, 0.945)  # left, top, right and bottom of that picture, as shares of the video
TILT = -1.6  # degrees
BORDER = 0.02
TITLE = (0.86, 0.31)  # the most a title takes: a share of the width, and units


@dataclass(frozen=True)
class Piece:
    look: Look
    x: float  # its middle
    y: float
    at: float = 0
    how: str = "still"  # still (there from the start), left, right, top, bottom (where it slides in from), pop, wipe (from left to right)
    front: bool = False  # before the person


def seen_on(settings: GraphicSettings, x: float, y: float) -> tuple[float, float] | None:
    """Where a place of the picture is while the graphic is there, as shares of the video. None when it can't be seen."""
    if settings.kind == "list":
        return None
    if settings.kind == "frame":
        left, top, right, bottom = FRAME
        return left + x * (right - left), top + y * (bottom - top)
    return x, y + settings.lower


@lru_cache(maxsize=48)
def pieces_of(settings: GraphicSettings, width: int, height: int) -> tuple[Piece, ...]:
    """The ones at the back first."""
    unit = min(width, height)
    return tuple(_KINDS[settings.kind](settings, width / unit, height / unit, np.random.default_rng([settings.seed, len(settings.kind)])))


def dark(color: str, share: float = 0.88) -> str:
    return "#" + "".join(f"{round(int(color[n : n + 2], 16) * share):02X}" for n in (1, 3, 5))


def title_text(text: str, wide: bool = False) -> str:
    """In capitals, and on two lines when it is long and the video isn't `wide`."""
    text = " ".join(text.upper().split())
    words = text.split(" ")
    if len(text) <= 11 or len(words) == 1 or wide:
        return text
    return min((" ".join(words[:n]) + "\n" + " ".join(words[n:]) for n in range(1, len(words))), key=lambda t: max(map(len, t.split("\n"))))


def _behind(s: GraphicSettings, w: float, h: float, chance: np.random.Generator) -> list[Piece]:
    """The room is covered from all sides, then the title comes in above the person."""
    light = _lighter(s.paper)
    cells = [  # left, top, right, bottom, from where, how it is printed, its color. As shares of the video
        (-0.10, 0.24, 0.60, 0.72, "left", "grid", s.paper), (0.46, 0.22, 1.10, 0.68, "right", "plain", light),
        (0.38, -0.10, 1.10, 0.33, "right", "grid", s.paper), (-0.10, -0.10, 0.54, 0.35, "top", "plain", light),
        (-0.10, 0.60, 0.56, 1.10, "left", "grid", s.paper), (0.44, 0.58, 1.10, 1.10, "bottom", "grid", s.paper),
    ]  # fmt: skip
    turned = chance.random() < 0.5
    done = []
    for number, (a, b, c, d, side, pattern, color) in enumerate(cells):
        if turned:
            a, c, side = 1 - c, 1 - a, {"left": "right", "right": "left"}.get(side, side)
        look = Look("paper", (c - a) * w, (d - b) * h, float(chance.uniform(-2.2, 2.2)), color, pattern, seed=_seed(chance))
        done.append(Piece(look, (a + c) / 2 * w, (b + d) / 2 * h, number * 0.12, side))
    left = turned
    side = lambda share: share if left else 1 - share  # noqa: E731
    news = Look("paper", 0.36, 0.52, float(chance.uniform(4, 11)) * (1 if left else -1), "#E4DFD2", "news", seed=_seed(chance))
    done.append(Piece(news, side(0.03) * w, 0.56 * h, 0.62, "left" if left else "right"))
    corner = Look("paper", 0.42, 0.30, float(chance.uniform(18, 30)) * (-1 if left else 1), s.accent, seed=_seed(chance))
    done.append(Piece(corner, side(0.99) * w, 0.03 * h, 0.72, "top"))
    done += _title(s, w, h, chance, 1 - side(0))
    other = Look("paper", 0.34, 0.26, float(chance.uniform(-14, -5)), "#E4DFD2", "news", seed=_seed(chance))
    done.append(Piece(other, (1 - side(0.02)) * w, 0.985 * h, 0.8, "bottom", front=True))
    strip = Look("paper", 1.24 * w, 0.24, float(chance.uniform(-1.2, 1.2)), s.paper, "grid", "t", seed=_seed(chance))
    done.append(Piece(strip, w / 2, h + 0.045, 0.45, "bottom", front=True))
    done.append(Piece(Look("tape", 0.2, 0.055, float(chance.uniform(-12, 12)), s.accent, seed=_seed(chance)), side(0.86) * w, h - 0.055, 0.85, "pop", front=True))
    return done


def _title(s: GraphicSettings, w: float, h: float, chance: np.random.Generator, arrow: float) -> list[Piece]:
    if not s.texts:
        return []
    first, text = s.texts[0], title_text(s.texts[0].text, w > h)
    wide, high = TITLE[0] * w, min(TITLE[1] * (1 if "\n" in text else 0.86), 0.34 * h)
    size = _size(text, s.font, wide, high)
    y = min(max(s.y * h, size[1] / 2 + 0.03), h - size[1] / 2 - 0.03)
    turn = float(chance.uniform(-2.5, 0.5))
    stroke = Look("marker", min(size[0] + 0.12, 0.96 * w), max(0.07, size[1] * 0.46), turn, s.color, seed=_seed(chance))
    done = [
        Piece(stroke, w / 2, y + size[1] * 0.16, max(0.0, first.at - 0.06), "wipe"),
        Piece(Look("words", *size, turn, text=text, font=s.font), w / 2, y, first.at, "pop"),
    ]
    if s.kind == "behind" and size[0] < 0.8 * w:
        done.append(Piece(Look("spark", 0.12, 0.12, 48 if arrow > 0.5 else -20, "#D8432F", seed=_seed(chance)), w / 2 + size[0] / 2 + 0.035, y - size[1] / 2, first.at + 0.16, "pop"))
    return done


def _size(text: str, font: str, wide: float, high: float) -> tuple[float, float]:
    """Of the letters, when they are as large as they can be."""
    from .paper import letters

    there = letters(text, font).boundingRect()
    if there.isEmpty():
        return wide, high
    scale = min(wide / there.width(), high / there.height())
    return there.width() * scale, there.height() * scale


def _page(s: GraphicSettings, w: float, h: float, chance: np.random.Generator) -> list[Piece]:
    """A whole page, with some pieces at its edges."""
    page = Look("paper", 1.2 * max(w, 1), 1.2 * h, 0, s.paper, "grid", "", seed=_seed(chance), shadow=0)
    top = Look("paper", 1.3 * w, 0.30, float(chance.uniform(-3, 3)), _lighter(s.paper), "plain", "b", seed=_seed(chance))
    news = [Look("paper", 0.40, 0.56, float(chance.uniform(6, 14)) * turn, "#E4DFD2", "news", seed=_seed(chance)) for turn in (1, -1)]
    corner = [Look("paper", 0.44, 0.30, float(chance.uniform(20, 34)) * turn, color, seed=_seed(chance)) for turn, color in ((1, s.accent), (-1, "#E4713A"))]
    return [
        Piece(page, w / 2, h / 2), Piece(top, w / 2, 0.0),
        Piece(news[0], 0.02 * w, 0.90 * h), Piece(news[1], 0.99 * w, 0.30 * h),
        Piece(corner[0], 0.98 * w, 0.985 * h), Piece(corner[1], 0.0, 0.02 * h),
    ]  # fmt: skip


def _list(s: GraphicSettings, w: float, h: float, chance: np.random.Generator) -> list[Piece]:
    """Every line comes in when it is said: its number, and the words on a strip of paper."""
    done, count = _page(s, w, h, chance), len(s.texts)
    if not count:
        return done
    top, bottom = 0.10 * h, (0.80 if s.subtitles else 0.92) * h
    step = min((bottom - top) / count, 0.42)
    first = (top + bottom) / 2 - step * (count - 1) / 2
    high = min(step * 0.62, 0.23)
    for number, one in enumerate(s.texts):
        text = " ".join(one.text.upper().split())
        across, _ = _size(text, s.font, 0.80 * w - 0.09, high - 0.075)
        wide = max(0.42 * w, across + 0.13)
        lean = (0.012 if number % 2 else -0.012) * w
        x, y, turn = w / 2 + lean, first + number * step + high * 0.12, float(chance.uniform(-1.8, 1.8))
        strip = Look("paper", wide, high, turn, WHITE, text=text, font=s.font, seed=_seed(chance))
        tag = Look("paper", high * 0.86, high * 0.50, turn - 4, s.color if number % 2 else s.accent, text=f"{number + 1:02d}", font=s.font, seed=_seed(chance), shadow=0.3)
        done.append(Piece(replace(strip, text="", color=dark(s.paper), pattern="news", width=wide * 0.96, turn=turn + 2.5, seed=_seed(chance)), x + 0.02, y + high * 0.16, one.at, "pop"))
        done.append(Piece(strip, x, y, one.at, "pop"))
        done.append(Piece(tag, x - wide / 2 + high * 0.34, y - high * 0.56, one.at + 0.07, "pop"))
        if number % 2 == 0:
            done.append(Piece(Look("spark", 0.10, 0.10, 45, "#D8432F", seed=_seed(chance)), x + wide / 2 + 0.005, y - high * 0.55, one.at + 0.16, "pop"))
    return done


def _frame(s: GraphicSettings, w: float, h: float, chance: np.random.Generator) -> list[Piece]:
    """The video itself is no piece. It lies on the page, below all that is in front."""
    done = _page(s, w, h, chance)
    left, _, right, bottom = FRAME
    done.append(Piece(Look("tape", 0.24, 0.06, -38, s.accent, seed=_seed(chance)), left * w + 0.01, (bottom - 0.01) * h, SHRINK, "pop", front=True))
    done.append(Piece(Look("tape", 0.24, 0.06, 40, s.color, seed=_seed(chance)), right * w - 0.02, (FRAME[1] + 0.02) * h, SHRINK + 0.06, "pop", front=True))
    if not s.texts:
        return done
    one, text = s.texts[0], title_text(s.texts[0].text, w > h)
    wide, high = 0.80 * w, min(0.27 if "\n" in text else 0.21, 0.14 * h)
    size = _size(text, s.font, wide, high)
    y = min(max(s.y * h, size[1] / 2 + 0.06), h - size[1] / 2 - 0.06)
    turn, start = float(chance.uniform(-2.2, 0.8)), max(0.0, one.at - 0.22)
    strip = Look("paper", size[0] + 0.15, size[1] + 0.10, turn, WHITE, seed=_seed(chance))
    stroke = Look("marker", size[0] + 0.05, size[1] * 0.74, turn, s.color, seed=_seed(chance))
    words = [replace(piece, front=True) for piece in (
        Piece(strip, w / 2, y, start, "top"), Piece(stroke, w / 2, y + size[1] * 0.06, start + 0.14, "wipe"),
        Piece(Look("words", *size, turn, text=text, font=s.font), w / 2, y, one.at, "pop"),
    )]  # fmt: skip
    return done + words


def _lighter(color: str) -> str:
    return "#" + "".join(f"{round(255 - (255 - int(color[n : n + 2], 16)) * 0.45):02X}" for n in (1, 3, 5))


def _seed(chance: np.random.Generator) -> int:
    return int(chance.integers(0, 2**31))


_KINDS = {"behind": _behind, "list": _list, "frame": _frame}
