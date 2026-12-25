"""How loud something sounds, in LUFS, the way ITU-R BS.1770 says. TikTok and YouTube play at about -14."""

from functools import cache

import numpy as np

RATE = 48000
STEP = RATE // 10  # a tenth of a second
SILENT = -70.0


@cache
def _filters() -> np.ndarray:
    """What ears do: they hear high sounds louder, and very low ones hardly. For 48 kHz only."""
    head = [1.53512485958697, -2.69169618940638, 1.19839281085285, 1.0, -1.69065929318241, 0.73248077421585]
    low = [1.0, -2.0, 1.0, 1.0, -1.99004745483398, 0.99007225036621]
    return np.array([head, low])


class Meter:
    """Gets the sound piece by piece."""

    def __init__(self):
        self._state = np.zeros((2, 2, 2))
        self._rest = np.zeros((0, 2), np.float32)
        self._powers: list[np.ndarray] = []  # of every tenth of a second

    def feed(self, samples: np.ndarray) -> None:
        from scipy.signal import sosfilt

        heard, self._state = sosfilt(_filters(), samples, axis=0, zi=self._state)
        heard = np.concatenate((self._rest, heard.astype(np.float32)))
        whole = len(heard) // STEP
        self._rest = heard[whole * STEP :]
        if whole:
            self._powers.append((heard[: whole * STEP].reshape(whole, STEP, 2) ** 2).mean(axis=1).sum(axis=1))

    @property
    def tenths(self) -> np.ndarray:
        return np.concatenate(self._powers) if self._powers else np.zeros(0)

    def blocks(self) -> np.ndarray:
        """The power of 0.4 seconds, for every tenth."""
        tenths = self.tenths
        return np.convolve(tenths, np.full(4, 0.25), "valid") if len(tenths) >= 4 else tenths

    def loudness(self) -> float:
        """Over everything. Silence doesn't count. SILENT when there is nothing else."""
        blocks = self.blocks()
        loud = blocks[blocks > from_lufs(SILENT)]
        if not len(loud):
            return SILENT
        loud = loud[loud > loud.mean() * 0.1]  # 10 below the average is a pause
        return float(to_lufs(loud.mean()))


def to_lufs(power):
    return -0.691 + 10 * np.log10(np.maximum(power, 1e-12))


def from_lufs(level: float) -> float:
    return 10 ** ((level + 0.691) / 10)
