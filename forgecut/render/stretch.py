"""Playing sound faster or slower without changing how high it sounds.

Short pieces of the sound are laid over each other, closer together or further apart. Every
piece may shift a little, to where it fits best on the one before it (this is called WSOLA).
"""

from collections import OrderedDict
from collections.abc import Callable

import numpy as np

HOP = 480  # samples; a new piece starts every hundredth of a second
SEARCH = 480  # how far a piece may shift
STEP = 6  # the best place is searched in a coarser copy, which is quick and good enough
BLOCK = HOP * 400  # 4 seconds at a time
MOST_BLOCKS = 24
_FADE = np.hanning(2 * HOP + 1)[:HOP, None].astype(np.float32)


def stretch(source: np.ndarray, count: int, wanted: np.ndarray) -> np.ndarray:
    """`count` samples of stretched sound. `wanted` says for every piece (`count // HOP + 2` of them) where in the
    source it is, in samples. The numbers stay as they were."""
    pieces = count // HOP + 2
    margin = SEARCH + 3 * HOP
    start = float(wanted[0])
    first = int(start) - margin
    need = int(wanted[-1] - start) + 3 * HOP + 2 * margin + 2 * HOP
    sound = np.zeros((need, source.shape[1]), np.float32)
    a, b = max(0, first), min(len(source), first + need)
    if b > a:
        sound[a - first : b - first] = source[a:b]
    rough = sound[: len(sound) // STEP * STEP].mean(axis=1).reshape(-1, STEP).mean(axis=1)
    out = np.empty((pieces * HOP, source.shape[1]), np.float32)
    width, reach = 2 * HOP // STEP, SEARCH // STEP
    at = margin
    for number in range(pieces):
        if number:
            goes_on = at + HOP  # what would come next if the piece before just went on
            wish = margin + round(float(wanted[number]) - start)
            pattern = rough[goes_on // STEP : goes_on // STEP + width]
            places = rough[wish // STEP - reach : wish // STEP + reach + width]
            fits = np.correlate(places, pattern, "valid")
            power = np.cumsum(np.concatenate(([0.0], places.astype(np.float64) ** 2)))
            fits = fits / np.sqrt(np.maximum(power[width:] - power[:-width], 1.0))[: len(fits)]
            at_new = (wish // STEP - reach + int(np.argmax(fits))) * STEP
            out[number * HOP : (number + 1) * HOP] = sound[goes_on : goes_on + HOP] * (1 - _FADE) + sound[at_new : at_new + HOP] * _FADE
            at = at_new
        else:
            out[:HOP] = sound[at : at + HOP]
    return out[:count]


class Stretcher:
    """The stretched sound of one clip. Any part of it can be asked for; it is made in blocks and remembered."""

    def __init__(self, source: np.ndarray, place: Callable[[np.ndarray], np.ndarray]):
        """`place` gives for samples of the clip, counted from its start, which samples of the source they are."""
        self._source, self._place = source, place
        self._blocks: OrderedDict[int, np.ndarray] = OrderedDict()

    def _block(self, number: int) -> np.ndarray:
        if number not in self._blocks:
            # A little longer than it should be, so it can fade into the next one.
            many = BLOCK + HOP
            self._blocks[number] = stretch(self._source, many, self._place(number * BLOCK + np.arange(many // HOP + 2) * float(HOP)))
            while len(self._blocks) > MOST_BLOCKS:
                self._blocks.popitem(last=False)
        self._blocks.move_to_end(number)
        return self._blocks[number]

    def read(self, begin: int, stop: int) -> np.ndarray:
        """Samples of the clip, counted from its start."""
        out = np.empty((stop - begin, self._source.shape[1]), np.float32)
        at = begin
        while at < stop:
            number, inside = divmod(at, BLOCK)
            count = min(stop - at, BLOCK - inside)
            part = self._block(number)[inside : inside + count]
            if number and inside < HOP:
                blend = min(count, HOP - inside)
                part = part.copy()
                fade = _FADE[inside : inside + blend]
                part[:blend] = part[:blend] * fade + self._block(number - 1)[BLOCK + inside : BLOCK + inside + blend] * (1 - fade)
            out[at - begin : at - begin + count] = part
            at += count
        return out
