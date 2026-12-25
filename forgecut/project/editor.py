"""Every change of the plan goes through here, so everything can be undone and the whole
window hears about it. It also knows what is selected."""

import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass

from PySide6.QtCore import QObject, Signal

from ..plan.schema import EditPlan
from .model import Project
from .versions import Version, added

TOGETHER = 1.5  # seconds; typing and dragging are one step, not hundreds


@dataclass
class Step:
    label: str
    plan: EditPlan  # the plan on the other side of this step
    kind: str = ""
    when: float = 0.0


class Editor(QObject):
    changed = Signal()
    selection_changed = Signal()
    versions_changed = Signal()
    remembered = Signal()

    def __init__(self, project: Project, parent: QObject | None = None):
        super().__init__(parent)
        self.project = project
        self._undo: list[Step] = []
        self._redo: list[Step] = []
        self.selected: frozenset[str] = frozenset()  # ids of clips, cuts and captions
        self._take_back: Callable[[], None] | None = None  # while the agents work: what undo does
        self.goes_on = False  # the last change was more of the one before it, such as typing

    @property
    def plan(self) -> EditPlan:
        return self.project.plan

    def use(self, project: Project) -> None:
        """Another project was opened; its history starts empty."""
        self._take_back = None
        self.project = project
        self._undo.clear()
        self._redo.clear()
        self.selected = frozenset()
        self.changed.emit()
        self.selection_changed.emit()
        self.versions_changed.emit()

    def apply(self, plan: EditPlan, label: str, kind: str = "") -> bool:
        """`kind` joins changes of the same thing that follow quickly. False when nothing changed."""
        if plan == self.plan:
            return False
        now = time.monotonic()
        last = self._undo[-1] if self._undo else None
        self.goes_on = bool(kind and last and last.kind == kind and now - last.when < TOGETHER and not self._redo)
        if self.goes_on or self._take_back:
            last.kind, last.when = kind, now
        else:
            self._undo.append(Step(label, self.plan, kind, now))
        self._redo.clear()
        self._set(plan)
        return True

    # While the agents work, everything that happens is one step

    def begin(self, label: str, take_back: Callable[[], None]) -> None:
        """Until `end`, undo calls `take_back` instead."""
        self._undo.append(Step(label, self.plan))
        self._redo.clear()
        self._take_back = take_back

    def quietly(self, plan: EditPlan) -> None:
        """A change by an agent. `tell` lets the window know, not for every one of them."""
        self.project.plan = plan
        self.project.dirty = True

    def tell(self) -> None:
        self._set(self.plan)

    def end(self) -> None:
        self._take_back = None
        self._undo[-1].kind = ""
        if self._undo[-1].plan == self.plan:
            self._undo.pop()

    def keep_version(self, name: str, auto: bool = False) -> None:
        """A copy of the edit as it is now, to go back to."""
        self.project.versions = added(self.project.versions, Version(name, self.plan, auto))
        self.project.dirty = True
        self.versions_changed.emit()

    def drop_version(self, version_id: str) -> None:
        self.project.versions = [v for v in self.project.versions if v.id != version_id]
        self.project.dirty = True
        self.versions_changed.emit()

    def remember(self, name: str, value) -> None:
        """Something small that belongs to the project, but is not a part of the edit."""
        if self.project.extra.get(name) != value:
            self.project.extra = {**self.project.extra, name: value}
            self.project.dirty = True
            self.remembered.emit()

    def _set(self, plan: EditPlan) -> None:
        self.project.plan = plan
        self.project.dirty = True
        there = self.selected & {edit.id for edit in (*plan.video, *plan.layers)}
        lost, self.selected = there != self.selected, there
        self.changed.emit()
        if lost:
            self.selection_changed.emit()

    def select(self, ids: Iterable[str]) -> None:
        ids = frozenset(ids)
        if ids != self.selected:
            self.selected = ids
            self.selection_changed.emit()

    def forget(self, media_id: str) -> None:
        """The file left the project, so no step may bring its clips back."""
        self._undo = [step for step in self._undo if media_id not in step.plan.media_ids()]
        self._redo = [step for step in self._redo if media_id not in step.plan.media_ids()]
        self.project.versions = [v for v in self.project.versions if media_id not in v.plan.media_ids()]
        self.versions_changed.emit()

    def undo(self) -> None:
        if self._take_back:
            self._take_back()
        elif self._undo:
            step = self._undo.pop()
            self._redo.append(Step(step.label, self.plan))
            self._set(step.plan)

    def redo(self) -> None:
        if self._redo:
            step = self._redo.pop()
            self._undo.append(Step(step.label, self.plan))
            self._set(step.plan)

    @property
    def undo_label(self) -> str:
        """What undo would take back. Empty when there is nothing."""
        return self._undo[-1].label if self._undo else ""

    @property
    def redo_label(self) -> str:
        return self._redo[-1].label if self._redo else ""
