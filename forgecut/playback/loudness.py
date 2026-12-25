"""Finds out how much louder the preview must play, while it can already play. The export does the same before it starts."""

import threading

from PySide6.QtCore import QObject, QTimer, Signal

from ..plan.schema import EditPlan
from ..plan.timing import Arrangement
from ..render.sound import Extra, Level, Mixer

WAIT = 500  # milliseconds; not while something is dragged


class Loudness(QObject):
    changed = Signal()

    _found = Signal(int, float)

    def __init__(self, parent: QObject | None = None):
        super().__init__(parent)
        self.level = Level()  # the mixer of the preview uses this one
        self._round, self._key, self._what = 0, None, None
        self._later = QTimer(self, singleShot=True, interval=WAIT)
        self._later.timeout.connect(self._listen)
        self._found.connect(self._arrived)

    def want(self, plan: EditPlan, sounds: dict, extra: dict[str, Extra]) -> None:
        """Listens again only when something changed that can be heard."""
        heard = tuple(l for l in plan.layers if l.type in ("music", "sound", "cleanup"))
        tracks = plan.tracks
        ready = tuple(sorted(sounds)), tuple(sorted((m, e.clean is not None, len(e.speech)) for m, e in extra.items()))
        key = (tuple(e for e in plan.video), heard, tracks.voice.hidden, tracks.music.hidden, tracks.sounds.hidden, ready)
        if key == self._key:
            return
        self._key, self._what = key, (plan, dict(sounds), dict(extra))
        self._round += 1
        self._later.start()

    def close(self) -> None:
        self._round += 1
        self._later.stop()

    def _listen(self) -> None:
        plan, sounds, extra = self._what
        this = self._round
        mixer = Mixer(Arrangement(plan), sounds, extra=extra)
        if mixer.target is None:
            self._arrived(this, 0.0)
        else:
            threading.Thread(target=self._work, args=(this, mixer), daemon=True, name="loudness").start()

    def _work(self, this: int, mixer: Mixer) -> None:
        level = mixer.wanted_level(lambda: this != self._round)
        if level is not None and this == self._round:
            self._found.emit(this, level)

    def _arrived(self, this: int, level: float) -> None:
        if this == self._round and abs(level - self.level.db) > 0.01:
            self.level.db = level
            self.changed.emit()
