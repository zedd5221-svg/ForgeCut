"""How a finished video is made: how often it zooms, where its words are, its colors. Only numbers come out of this, never a picture or a word of it.

It reads a few small pictures a second. Words are found by their shape: rows of thin, bright strokes with a sharp edge that
stay at the same height while the letters change.
"""

from collections import Counter
from collections.abc import Callable

import cv2
import numpy as np

from ..core.ffmpeg import stream_tool
from ..project.model import MediaItem
from .result import Seen, Writing

FPS = 8
LONG_SIDE = 480  # for the movement
SHORT_SIDE = 400  # for the words: smaller letters can't be told from the picture behind them
LONGEST = 180.0  # seconds that are looked at
QUICK = 4  # steps in which a quick zoom happens
PUNCH = 1.05
SLOW = 1.03
BAR = 16  # of 255: darker is a black bar


def look_at(item: MediaItem, cuts: tuple[float, ...], progress: Callable[[float], None]) -> Seen:
    scale = min(1.0, SHORT_SIDE / min(item.width, item.height), 960 / max(item.width, item.height))
    wide, high = (max(16, round(side * scale / 2) * 2) for side in (item.width, item.height))
    long = min(LONGEST, item.duration)
    args = ["-v", "error", "-t", f"{long:.3f}", "-i", item.path, "-map", "0:V:0", "-an", "-sn", "-vf", f"fps={FPS}:start_time=0,scale={wide}:{high}:flags=area,setsar=1",
            "-pix_fmt", "bgr24", "-f", "rawvideo", "pipe:1"]  # fmt: skip
    size, total = wide * high * 3, max(1, long * FPS)
    greys, lines, colors, highs, lights = [], [], [], [], []
    for number, piece in enumerate(stream_tool("ffmpeg", args, size)):
        if len(piece) < size:
            break
        frame = np.frombuffer(piece, np.uint8).reshape(high, wide, 3)
        grey = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        less = min(1.0, LONG_SIDE / max(wide, high))
        greys.append(cv2.resize(grey, None, fx=less, fy=less, interpolation=cv2.INTER_AREA) if less < 1 else grey)
        highs.append(np.percentile(grey, 60, axis=1))  # words on the bars don't matter
        lights.append(float(grey.mean()))
        if number % 2 == 0:
            lines.append(words_in(frame, grey))
        if number % 4 == 0:
            colors.append(_colors(frame, grey))
        if number % 10 == 0:
            progress(min(0.9, number / total * 0.9))
    if not greys:
        greys, highs, lights, colors, lines = [np.zeros((high, wide), np.uint8)], [np.zeros(high)], [0.0], [(0.0, 0.0, 0.0, 0.0, 0.0)], [[]]
    tall, broad = greys[0].shape
    cuts = _more_cuts(greys, tuple(c for c in cuts if c < len(greys) / FPS))
    bars, edges = _bars(np.array(highs), wide, high)
    top, bottom = (round(e * tall / high) for e in edges)
    minutes = len(greys) / FPS / 60
    masks = [_beside(lines[min(n // 2, len(lines) - 1)], broad, tall)[top:bottom] for n in range(len(greys))]
    moves = _moves([g[top:bottom] for g in greys], masks, progress)
    quick, strong, slow, slowly, near = _zooms(moves, cuts, len(greys))
    jumps = [by for c in cuts if (by := _jump(greys, c, top, bottom)) and round(c * FPS) not in near]
    middle = np.median(np.array(colors), axis=0)
    return Seen(
        punches=round((len(quick) + len(jumps)) / minutes, 2), punch=round(float(np.median([*strong, *jumps])), 3) if strong or jumps else 1.0, slow=round(slow, 3), slow_strength=round(slowly, 3),
        soft=_soft(greys, lights, cuts), light=round(float(middle[0]), 3), contrast=round(float(middle[1]), 3), saturation=round(float(middle[2]), 3), warm=round(float(middle[3]), 3),
        grain=round(float(middle[4]), 3), bars=bars, writing=_writing(lines, minutes, wide, high),
    )  # fmt: skip


def _more_cuts(greys: list[np.ndarray], cuts: tuple[float, ...]) -> tuple[float, ...]:
    """Also those where one picture slowly becomes the other: a detector of hard cuts doesn't see them."""
    small = np.array([cv2.resize(g, (48, 48), interpolation=cv2.INTER_AREA) for g in greys], np.int16)
    if len(small) < 12:
        return cuts
    far = np.array([np.abs(small[min(n + 3, len(small) - 1)] - small[max(0, n - 3)]).mean() for n in range(len(small))])
    limit, found = max(24.0, 3.5 * float(np.median(far))), list(cuts)
    for n in np.argsort(-far):
        if far[n] < limit:
            break
        if 4 <= n < len(small) - 4 and all(abs(n / FPS - c) > 1.1 for c in found):
            found.append(n / FPS)
    return tuple(sorted(found))


# Zooms


def _beside(lines: list["Line"], wide: int, high: int) -> np.ndarray:
    """Everything but the words, which stay where they are while the picture zooms."""
    mask = np.full((high, wide), 255, np.uint8)
    for x, y, w, h, *_ in lines:
        mask[max(0, int((y - h * 0.8) * high)) : int((y + h * 0.8) * high) + 1, max(0, int((x - w * 0.56) * wide)) : int((x + w * 0.56) * wide) + 1] = 0
    return mask


def _moves(greys: list[np.ndarray], masks: list[np.ndarray], progress: Callable[[float], None]) -> np.ndarray:
    """How much larger the picture became from each one to the next. 1 where that can't be seen."""
    sizes = np.ones(len(greys))
    for n in range(1, len(greys)):
        points = cv2.goodFeaturesToTrack(greys[n - 1], 160, 0.01, 8, mask=masks[n - 1])
        if points is None or len(points) < 20:
            continue
        there, found, _ = cv2.calcOpticalFlowPyrLK(greys[n - 1], greys[n], points, None, winSize=(21, 21), maxLevel=3)
        keep = found.ravel() == 1
        if keep.sum() < 16:
            continue
        way, sure = cv2.estimateAffinePartial2D(points[keep], there[keep], ransacReprojThreshold=1.5)
        if way is None or sure.sum() < max(14, 0.5 * keep.sum()):
            continue
        spread = np.ptp(points[keep][sure.ravel() == 1].reshape(-1, 2), axis=0)
        if min(spread) < 0.3 * min(greys[n].shape):  # one small thing that moves is no zoom
            continue
        sizes[n] = float(np.hypot(way[0, 0], way[1, 0]))
        if n % 20 == 0:
            progress(0.9 + 0.1 * n / len(greys))
    return np.where((sizes > 0.6) & (sizes < 1.7), sizes, 1.0)


def _zooms(sizes: np.ndarray, cuts: tuple[float, ...], count: int):
    """The quick zooms with how strong each is, the share of shots that zoom slowly, how much, and the frames of the quick ones."""
    edges = sorted({0, *(int(round(c * FPS)) for c in cuts), count})
    quick, strong, slowly, frames, shots = [], [], [], set(), 0
    for a, b in zip(edges, edges[1:]):
        a += 1 if a else 0  # the steps over the cut itself say nothing, also not when it is a soft one
        inside = np.log(sizes[a + 1 : max(a + 1, b - 1)])
        if len(inside) < 3:
            continue
        shots += 1
        way, n, rest = np.concatenate(([0], np.cumsum(inside))), 0, inside.copy()
        while n < len(way) - 1:
            ahead = way[n + 1 : n + 1 + QUICK] - way[n]
            most = int(np.argmax(np.abs(ahead)))
            if abs(ahead[most]) > np.log(PUNCH) and np.abs(rest[n : n + most + 1]).max() > 0.022:
                if ahead[most] > 0 or not quick or a + n - quick[-1] > 3 * FPS:  # going back again belongs to the zoom before it
                    quick.append(a + n)
                    strong.append(float(np.exp(abs(ahead[most]))))
                    frames.update(range(a + n - 1, a + n + QUICK + 1))
                rest[n : n + most + 1] = 0
                n += most + 1
            else:
                n += 1
        drift = float(rest.sum())
        if abs(drift) > np.log(SLOW) and len(inside) >= FPS and np.mean(np.sign(rest[np.abs(rest) > 1e-3]) == np.sign(drift)) > 0.75:
            slowly.append(float(np.exp(abs(drift))))
    return quick, strong, len(slowly) / max(1, shots), min(1.5, float(np.median(slowly))) if slowly else 1.0, frames


def _jump(greys: list[np.ndarray], cut: float, top: int, bottom: int) -> float | None:
    """A cut to the same picture, only closer."""
    n = int(round(cut * FPS))
    if not 1 <= n < len(greys) - 1:
        return None
    a, b = greys[n - 1][top:bottom], greys[min(len(greys) - 1, n + 1)][top:bottom]
    finder = cv2.ORB_create(500)
    (one, da), (two, db) = finder.detectAndCompute(a, None), finder.detectAndCompute(b, None)
    if da is None or db is None or len(one) < 40 or len(two) < 40:
        return None
    pairs = [m for m, *more in cv2.BFMatcher(cv2.NORM_HAMMING).knnMatch(da, db, k=2) if more and m.distance < 0.75 * more[0].distance]
    if len(pairs) < 25:
        return None
    way, sure = cv2.estimateAffinePartial2D(np.float32([one[m.queryIdx].pt for m in pairs]), np.float32([two[m.trainIdx].pt for m in pairs]), ransacReprojThreshold=3)
    if way is None or sure.sum() < max(20, 0.4 * len(pairs)):
        return None
    by = float(np.hypot(way[0, 0], way[1, 0]))
    return max(by, 1 / by) if 1.06 < max(by, 1 / by) < 2.5 else None


# Cuts that are not hard


def _soft(greys: list[np.ndarray], lights: list[float], cuts: tuple[float, ...]) -> dict[str, float]:
    small = [cv2.resize(g, (64, 64), interpolation=cv2.INTER_AREA).astype(np.int16) for g in greys]
    kinds: Counter[str] = Counter()
    for cut in cuts:
        n = int(round(cut * FPS))
        if not 4 <= n < len(small) - 4:
            continue
        steps = np.array([np.abs(small[k] - small[k - 1]).mean() for k in range(n - 3, n + 4)])
        steps = np.maximum(0, steps - np.median(steps))
        if steps.sum() < 3 or steps.max() / steps.sum() > 0.72:
            continue
        here, sides = lights[n - 3 : n + 4], (lights[n - 4], lights[n + 4])
        sharp = [cv2.Laplacian(greys[k], cv2.CV_16S).var() for k in (n - 4, n - 1, n, n + 1, n + 4)]
        if max(here) > max(sides) + 38:
            kinds["flash"] += 1
        elif min(here) < min(sides) * 0.45:
            kinds["fade_black"] += 1
        elif min(sharp[1:4]) < 0.35 * min(sharp[0], sharp[4]):
            kinds["whip"] += 1
        elif np.sum(steps > 0.15 * steps.sum()) >= 3:
            kinds["crossfade"] += 1
    return {kind: round(n / len(cuts), 3) for kind, n in kinds.items()} if cuts else {}


# Colors


def _colors(frame: np.ndarray, grey: np.ndarray) -> tuple[float, float, float, float, float]:
    seen = grey > BAR
    if seen.mean() < 0.05:
        return 0.0, 0.0, 0.0, 0.0, 0.0
    parts = frame[seen].astype(np.float32) / 255
    light = grey[seen].astype(np.float32) / 255
    most, least = parts.max(axis=1), parts.min(axis=1)
    noise = np.abs(cv2.Laplacian(cv2.GaussianBlur(grey, (3, 3), 0), cv2.CV_32F))
    quiet = noise[seen][light < 0.9]
    return float(light.mean()), float(light.std()), float(((most - least) / np.maximum(most, 0.05)).mean()), float(parts[:, 2].mean() - parts[:, 0].mean()), float(np.median(quiet)) / 255 if len(quiet) else 0.0


def _bars(highs: np.ndarray, wide: int, high: int) -> tuple[float | None, tuple[int, int]]:
    """Black above and below in every picture. The shape in between, and from which row to which it goes."""
    rows = np.percentile(highs, 90, axis=0) < BAR
    top = int(np.argmin(rows)) if not rows.all() else 0
    bottom = high - int(np.argmin(rows[::-1])) if not rows.all() else high
    if top < 0.03 * high or high - bottom < 0.03 * high or abs(top - (high - bottom)) > 0.03 * high or bottom - top < 0.3 * high:
        return None, (0, high)
    return round(wide / (bottom - top), 2), (top, bottom)


# Words on the picture


Line = tuple[float, float, float, float, tuple[int, int, int], tuple[int, int, int] | None, bytes]  # middle x and y, width and height as shares, color, accent, its shape


def words_in(frame: np.ndarray, grey: np.ndarray) -> list[Line]:
    """The lines of letters in one picture."""
    high, wide = grey.shape
    slope = np.abs(cv2.Sobel(grey, cv2.CV_16S, 1, 0, ksize=3))
    edges = (slope > 260).astype(np.uint8)
    near = max(5, round(min(wide, high) * 0.035)) | 1
    joined = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, np.ones((3, near), np.uint8))
    joined = cv2.morphologyEx(joined, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    count, _, boxes, _ = cv2.connectedComponentsWithStats(joined)
    found = []
    parts = sorted((tuple(int(v) for v in box[:4]) for box in boxes[1:count] if 0.008 * high < box[3] < 0.16 * high and box[2] > 3), key=lambda b: b[0])
    for x, y, w, h in _rows(parts, near):
        if w < 0.07 * wide or w < 1.4 * h or h < 6 or not 0.2 < (x + w / 2) / wide < 0.8:
            continue
        inside = edges[y : y + h, x : x + w]
        crossings = np.mean(np.abs(np.diff(inside.astype(np.int8), axis=1)).sum(axis=1)) / 2 / (w / h)  # strokes, for every piece as wide as the line is high
        if not 1.0 < crossings < 9 or not 0.12 < inside.mean() < 0.85:
            continue
        part, light = frame[y : y + h, x : x + w].reshape(-1, 3), grey[y : y + h, x : x + w]
        bright, dark = float((light > 200).mean()), float((light < 70).mean())
        colored = part.max(axis=1).astype(int) - part.min(axis=1) > 110
        clear = min(215.0, 0.8 * float(np.percentile(light, 98)))
        strokes = (light.reshape(-1) > clear) | (colored & (part.max(axis=1) > 190))
        if clear < 120 or strokes.mean() < 0.06 or dark < 0.05 and bright < 0.3:
            continue
        shades = part[strokes]
        vivid = shades.max(axis=1).astype(int) - shades.min(axis=1) > 90
        plain, strong = shades[~vivid], shades[vivid]
        main, other = (plain, strong) if len(plain) >= len(strong) else (strong, plain)
        accent = _middle(other) if len(other) > 0.1 * len(shades) and len(strong) and len(plain) else None
        if accent and max(abs(a - b) for a, b in zip(accent, _middle(main))) < 60:
            accent = None  # only the same color in another light
        shape = cv2.resize(inside.astype(np.float32), (48, 3), interpolation=cv2.INTER_AREA)  # where its strokes are, not their color: that changes with the spoken word
        found.append(((x + w / 2) / wide, (y + h / 2) / high, w / wide, h / high, _middle(main), accent, (shape > shape.mean()).tobytes()))
    return found


def _rows(parts: list[tuple[int, int, int, int]], near: int) -> list[tuple[int, int, int, int]]:
    """Words that stand beside each other are one line."""
    rows: list[list[int]] = []
    for x, y, w, h in parts:
        for row in rows:
            overlap = min(y + h, row[3]) - max(y, row[1])
            if x - row[2] < max(near, 0.9 * max(h, row[3] - row[1])) and overlap > 0.55 * min(h, row[3] - row[1]) and max(h, row[3] - row[1]) < 2.1 * min(h, row[3] - row[1]):
                row[:] = [min(row[0], x), min(row[1], y), max(row[2], x + w), max(row[3], y + h)]
                break
        else:
            rows.append([x, y, x + w, y + h])
    return [(a, b, c - a, d - b) for a, b, c, d in rows]


def _middle(shades: np.ndarray) -> tuple[int, int, int]:
    return tuple(int(v) for v in np.median(shades, axis=0)) if len(shades) else (255, 255, 255)


def _writing(pictures: list[list[Line]], minutes: float, wide: int, high: int) -> Writing | None:
    """The height at which there are words in many pictures, while they change. A sign in the picture or a logo doesn't change."""
    if len(pictures) < 4:
        return None
    places = Counter(round(line[1] / 0.04) for lines in pictures for line in {round(l[1] / 0.04): l for l in lines}.values())
    best, value = None, 0.0
    for row in places:
        there = [(n, line) for n, lines in enumerate(pictures) for line in lines if abs(line[1] / 0.04 - row) <= 1.3]
        if not there:
            continue
        share = len({n for n, _ in there}) / len(pictures)
        by_time: dict[int, list[Line]] = {}
        for n, line in there:
            by_time.setdefault(n, []).append(line)
        times = sorted(by_time)
        changes = sum(1 for n, m in zip(times, times[1:]) if m - n > 2 or not any(_same_words(a, b) for a in by_time[n] for b in by_time[m]))
        heights = np.array([l[3] for _, l in there])
        even = 1 - min(1.0, float(np.std(heights) / max(1e-6, np.mean(heights))))  # letters of one size
        centred = float(np.mean([abs(l[0] - 0.5) < 0.12 for _, l in there]))
        rate = changes / minutes
        if share < 0.12 or rate < 4 or even < 0.5:
            continue
        score = share * even * (0.4 + 0.6 * centred)
        if score > value:
            best, value = (there, share, rate), score
    if best is None:
        return None
    there, share, rate = best
    of = lambda k: float(np.median([l[k] for _, l in there]))  # noqa: E731
    accents = [l[5] for _, l in there if l[5]]
    accent = _name(np.median(np.array(accents), axis=0)) if len(accents) > 0.15 * len(there) else ""
    size = of(3)
    return Writing(share=round(share, 3), x=round(of(0), 3), y=round(of(1), 3), size=round(size, 4), wide=round(of(2) * wide / (size * high), 2), changes=round(rate, 1), color=_name(np.median(np.array([l[4] for _, l in there]), axis=0)), accent=accent)


def _same_words(a: Line, b: Line) -> bool:
    return sum(x != y for x, y in zip(a[6], b[6])) <= 30 and abs(a[2] - b[2]) < 0.1 * max(a[2], b[2]) and abs(a[0] - b[0]) < 0.03


def _name(color) -> str:
    blue, green, red = (int(round(float(v))) for v in color)
    if min(blue, green, red) > 222:
        return "#FFFFFF"
    most = max(blue, green, red)
    if most > 0:  # small pictures make the thin strokes darker than they are
        blue, green, red = (min(255, round(v * min(1.25, 250 / most))) for v in (blue, green, red))
    return f"#{red:02X}{green:02X}{blue:02X}"
