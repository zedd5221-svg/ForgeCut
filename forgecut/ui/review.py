"""Review mode: plays about two seconds around every edit, one by one, and asks what to do with it."""

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QVBoxLayout

from ..plan.describe import MAKERS, edit_text, reviewable, when
from ..plan.timing import Arrangement
from .commands import Commands
from .widgets import Button, OneLine

AROUND = 1.0  # seconds, before and after


class ReviewBar(QFrame):
    play_part = Signal(float, float)  # from and to, in seconds of the edit
    fix_wanted = Signal()
    closed = Signal()

    def __init__(self, commands: Commands):
        super().__init__()
        self.setObjectName("reviewBar")
        self._do = commands
        self.stops: list[tuple[str, ...]] = []
        self.number = 0
        self._title, self._why = OneLine("panelTitle"), OneLine("hint")
        self.back, self.next = Button(icon_name="back", tip="The edit before"), Button(icon_name="next", tip="The next edit")
        self.again = Button(icon_name="replay", tip="Play again")
        close = Button(icon_name="close", tip="Stop reviewing (Esc)")
        self.keep = Button("Keep", "check", primary=True, tip="It is good. The AI and Auto Edit leave it alone from now on. (Enter)")
        self.fix = Button("Fix", "fix", tip="Change it in the Inspector or on the timeline")
        self.remove = Button("Remove", "trash", tip="Take this edit away. A removed part comes back.")
        self.back.clicked.connect(lambda: self.go(self.number - 1))
        self.next.clicked.connect(lambda: self.go(self.number + 1))
        self.again.clicked.connect(self.play)
        close.clicked.connect(self.stop)
        self.keep.clicked.connect(self._keep)
        self.fix.clicked.connect(self.fix_wanted)
        self.remove.clicked.connect(self._remove)
        words = QVBoxLayout()
        words.setSpacing(0)
        words.addWidget(self._title)
        words.addWidget(self._why)
        row = QHBoxLayout(self)
        row.setContentsMargins(10, 6, 6, 6)
        row.setSpacing(4)
        row.addWidget(self.back)
        row.addWidget(self.next)
        row.addLayout(words, 1)
        for button in (self.again, self.keep, self.fix, self.remove, close):
            row.addWidget(button)
        self.hide()

    @property
    def active(self) -> bool:
        return bool(self.stops)

    @property
    def ids(self) -> tuple[str, ...]:
        return self.stops[self.number]

    def start(self) -> bool:
        """False when there is nothing to review."""
        self.stops = reviewable(self._do.plan) or reviewable(self._do.plan, again=True)
        if not self.stops:
            return False
        self.show()
        self.go(0)
        self.keep.setFocus(Qt.FocusReason.OtherFocusReason)
        return True

    def stop(self) -> None:
        if self.stops:
            self.stops = []
            self.hide()
            self.closed.emit()

    def go(self, number: int) -> None:
        if not 0 <= number < len(self.stops):
            return
        self.number = number
        self._do.editor.select(self.ids)
        self.show_stop()
        self.play()

    def show_stop(self) -> None:
        """Also after the plan changed, because the edit itself may be gone."""
        if not self.stops:
            return
        there = self._do.edits(self.ids)
        names = {m: item.path.stem for m, item in self._do.media().items()}
        self.back.setEnabled(self.number > 0)
        self.next.setEnabled(self.number + 1 < len(self.stops))
        for button in (self.keep, self.fix, self.remove, self.again):
            button.setEnabled(bool(there))
        text = ", ".join(edit_text(e, names) for e in there) or "This edit is gone"
        self._title.setText(f"{self.number + 1} of {len(self.stops)}  ·  {text}")
        self._why.setText(" · ".join(dict.fromkeys(part for e in there for part in (MAKERS[e.made_by], e.reason) if part)))

    def play(self) -> None:
        if (at := when(self._do.plan, self.ids[0])) is not None:
            edit = self._do.edits(self.ids)[0]
            order = Arrangement(self._do.plan)
            until = at + min(3.0, edit.end - edit.start) if edit.type not in ("clip", "cut") else at
            self.play_part.emit(max(0.0, at - AROUND), min(order.length, until + AROUND))

    def _forward(self) -> None:
        if self.number + 1 < len(self.stops):
            self.go(self.number + 1)
        else:
            self._do.said.emit(f"You reviewed all {len(self.stops)} edits.")
            self.stop()

    def _keep(self) -> None:
        self._do.lock(self.ids, True)
        self._forward()

    def _remove(self) -> None:
        self._do.remove(self.ids)
        self._forward()
