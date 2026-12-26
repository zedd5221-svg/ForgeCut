"""The top of every page of the Inspector."""

from PySide6.QtWidgets import QHBoxLayout, QVBoxLayout, QWidget

from ..plan import curves, marks
from ..plan.describe import MAKERS
from ..plan.marks import Target
from .commands import Commands
from .fields import Field
from .widgets import Button, label


class Page(QWidget):
    """The top of every page: what is selected, who made it and why, and the buttons for every kind of edit."""

    node = ""  # the box of a Fusion effect, on the page of one

    def __init__(self, commands: Commands):
        super().__init__()
        self._do, self.ids = commands, ()
        self.moving: dict[str, Field] = {}  # the settings that can have marks
        self.title = label(name="panelTitle", wrap=True)
        self.about = label(name="hint", wrap=True)
        self.on = Button("Turn off", tip="Take it out for now, without losing it")
        self.locked = Button("Lock", tip="Locked edits are never changed by the AI or by Auto Edit")
        for button in (self.on, self.locked):
            button.setProperty("segment", True)
        self.on.clicked.connect(lambda: commands.turn(self.ids, not self._is_on))
        self.locked.clicked.connect(lambda: commands.lock(self.ids, not self._is_locked))
        buttons = QHBoxLayout()
        buttons.setSpacing(6)
        buttons.addWidget(self.on, 1)
        buttons.addWidget(self.locked, 1)
        self.column = QVBoxLayout(self)
        self.column.setContentsMargins(4, 10, 6, 6)
        self.column.setSpacing(12)
        head = QVBoxLayout()
        head.setSpacing(3)
        head.addWidget(self.title)
        head.addWidget(self.about)
        self.column.addLayout(head)
        self.column.addLayout(buttons)

    # Marks: settings that change over time

    def with_marks(self, fields: dict[str, Field], can: tuple[str, ...]) -> None:
        """Those of `can` get a button for marks, and the others the room of one."""
        for name, field in fields.items():
            if name not in can:
                field.leave_room()
                continue
            field.can_have_marks()
            field.marked.connect(lambda n=name: self._do.toggle_mark(self.ids, n, self.node))
            field.asked.connect(lambda what, n=name: self._asked(what, n))
            self.moving[name] = field

    def _asked(self, what: str, name: str) -> None:
        if what == "clear":
            self._do.clear_marks(self.ids, name, self.node)
        elif what == "graph":
            self._do.show_setting(name)
        else:
            self._do.step_mark(self.ids, -1 if what == "before" else 1, name, self.node)

    def show_moment(self, always: bool = False) -> None:
        """What the settings with marks are at the playhead. `always`: also when nothing moves, to take the old signs away."""
        if not self.ids or not self.moving:
            return
        target, plan, now = Target(self.ids[0], self.node), self._do.plan, self._do.playhead
        settings = marks.settings_of(plan, target)
        if settings is None or not settings.curves and not always:
            return
        at = marks.time_at(plan, target, now, self._do.order) if settings.curves else None
        near = marks.near_of(plan, target, now, self._do.shape.fps, self._do.order) if at is not None else 0.0
        for name, field in self.moving.items():
            curve = curves.curve_of(settings, name)
            if curve and at is not None:
                field.show_value(curves.value_of(settings, name, at))
            field.show_marks("none" if curve is None else "here" if at is not None and curves.near(curve, at, near) is not None else "some")

    def show_head(self, edits: list, title: str, about: str = "") -> None:
        self.ids = tuple(e.id for e in edits)
        first = edits[0]
        made = {"Auto": "Made by Auto Edit", "AI": "Made by the AI", "Manual": ""}[MAKERS[first.made_by]]
        self.title.setText(title)
        text = " · ".join(part for part in (about, made, first.reason) if part)
        self.about.setText(text)
        self.about.setVisible(bool(text))
        self._is_on, self._is_locked = first.enabled, all(e.locked for e in edits)
        self.on.setText("Turn off" if self._is_on else "Turn on")
        self.locked.setText("Unlock" if self._is_locked else "Lock")
