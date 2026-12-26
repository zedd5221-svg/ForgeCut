"""The picture on the card of a template: a few scenes of its own example text. Drawn by ForgeCut, with no footage."""

import zlib
from dataclasses import replace

import numpy as np

from ..auto.graphics import Said
from ..fx.draw import Struck, on_picture
from ..fx.kinds import defaults
from ..plan.schema import EffectSettings, Format
from .director import Beat, Design, Scene, beats_of, parts_of, storyboard
from .make import SHAPES, design_of
from .template import Template
from .voice import paragraphs

SHOWN = ("map", "route", "columns", "line", "portrait", "share", "things", "timeline", "compare", "photo", "boxes", "number", "quote", "list", "year", "headline", "words", "chapter")  # what tells the most
PLAIN = "Your idea\n\nA ship sails from Portugal to India. In 1950 there were 20 of them, in 2000 there were 50, and in 2020 there were 90. About 40% of them are blue."


def beats_in(text: str) -> tuple[list[Beat], float]:
    """As if it had been read aloud."""
    sentences, starts, at = [], [], 0.0
    for block in paragraphs(text):
        for sentence in block:
            starts.append(at)
            words = sentence.split()
            sentences.append(tuple(Said(f" {w}", at + 0.36 * n, at + 0.36 * n + 0.32, False) for n, w in enumerate(words)))
            at += 0.36 * len(words) + 0.4
    return beats_of(sentences, starts), at


def moment(scene: Scene, design: Design, wide: int, high: int, share: float = 0.97) -> np.ndarray:
    """One scene, when all of it is there and nothing goes yet: blue, green, red."""
    at, long, picture = share * (scene.end - scene.start), scene.end - scene.start, np.zeros((high, wide, 3), np.uint8)
    for part in parts_of(scene, design):
        if part.start < at:
            end = part.end if part.end is not None else long
            picture = on_picture(picture, Struck(EffectSettings.model_validate(defaults(part.kind) | part.settings), at - part.start, max(1.5, end - at)))
    return picture


def card(template: Template, wide: int = 480, high: int = 270) -> np.ndarray:
    """Upright scenes stand beside each other, wide ones lie in two rows."""
    width, height = SHAPES[template.shape]
    across, down = (3, 1) if width < height else (2, 2) if width > height else (2, 1)
    beats, length = beats_in(template.text or PLAIN)
    beats = beats or beats_in(PLAIN)[0]
    seed = zlib.crc32(template.id.encode())
    wishes = template.wishes(seed)
    shape = Format(width=width, height=height, fps=30)
    scenes = storyboard(beats, max(length, beats[-1].end), seed, often=wishes.often, never=wishes.never)
    liked = sorted(scenes, key=lambda s: (s.kind not in wishes.often, SHOWN.index(s.kind)))
    first = {}
    for scene in liked:
        first.setdefault(scene.kind, scene)
    some = [*first.values(), *(s for s in liked if s not in first.values())][: across * down]
    some = sorted(some, key=lambda s: s.start)
    gap = max(2, round(high / 90))
    tile_high = (high - gap * (down - 1)) // down
    tile_wide = min((wide - gap * (across - 1)) // across, round(tile_high * width / height))
    tile_high = min(tile_high, round(tile_wide * height / width)) if tile_wide < round(tile_high * width / height) else tile_high
    out = np.full((high, wide, 3), 12, np.uint8)
    left, top = (wide - across * tile_wide - gap * (across - 1)) // 2, (high - down * tile_high - gap * (down - 1)) // 2
    for n, scene in enumerate(some):
        x, y = left + n % across * (tile_wide + gap), top + n // across * (tile_high + gap)
        out[y : y + tile_high, x : x + tile_wide] = moment(scene, design_of(wishes if wishes.look else replace(wishes, seed=seed + 5 * n), shape), tile_wide, tile_high)
    return out
