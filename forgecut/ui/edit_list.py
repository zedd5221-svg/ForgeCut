"""The Edits tab: every edit in a list, the problems that were found, and the saved versions."""

import threading
from collections import Counter

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QButtonGroup, QHBoxLayout, QLineEdit, QStackedWidget, QVBoxLayout, QWidget

from ..check.problems import Problem, find_problems, fix_problem
from ..plan.describe import KINDS, MAKERS, EditRow, edit_rows
from ..plan.schema import TRACK_OF, EditPlan
from ..project.versions import Version
from . import theme
from .commands import Commands
from .rows import RowList, RowLook
from .subtitles import Choice
from .widgets import Button, Empty, clock, label

COLORS = {kind: theme.TRACKS[track][0] for kind, track in TRACK_OF.items()} | {"cut": theme.QUIET}


def one_row(*parts) -> QHBoxLayout:
    row = QHBoxLayout()
    row.setContentsMargins(0, 0, 0, 0)
    row.setSpacing(6)
    for part in parts:
        row.addWidget(part, 1)
    return row


class EditList(QStackedWidget):
    opened = Signal()  # show the selected edit in the Inspector

    def __init__(self, commands: Commands):
        super().__init__()
        self._do = commands
        self.rows: list[EditRow] = []  # all of them; the list shows the ones that pass the filters
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search")
        self.search.setClearButtonEnabled(True)
        self.search.setAccessibleName("Search the edits")
        self.search.textChanged.connect(self._filter)
        self.kind, self.maker = Choice("Type of edit"), Choice("Made by")
        self.maker.addItem("By everyone", None)
        for made_by, name in MAKERS.items():
            self.maker.addItem({"Auto": "By Auto Edit", "AI": "By the AI", "Manual": "By me"}[name], made_by)
        self.kind.currentIndexChanged.connect(self._filter)
        self.maker.currentIndexChanged.connect(self._filter)
        self.list = RowList(self._look, many=True)
        self.list.picked.connect(self._picked)
        self.list.opened.connect(lambda _: self.opened.emit())
        self.list.icon_clicked.connect(self._icon)
        self.count = label(name="hint")
        self.all_off = Button("Turn all off")
        self.all_off.clicked.connect(self._turn_all)
        self.many = QWidget()
        buttons = [Button(name, tip=tip) for name, tip in (("Turn off", ""), ("Turn on", ""), ("Lock", "The AI and Auto Edit leave locked edits alone"), ("Delete", "As if these edits were never made. Removed parts come back."))]
        for button, what in zip(buttons, (lambda: self._do.turn(self._chosen(), False), lambda: self._do.turn(self._chosen(), True),
                                          lambda: self._do.lock(self._chosen(), True), lambda: self._do.remove(self._chosen()))):  # fmt: skip
            button.setProperty("segment", True)
            button.clicked.connect(lambda _=False, do=what: do())
        self.many.setLayout(one_row(*buttons))
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        column.addWidget(self.search)
        column.addLayout(one_row(self.kind, self.maker))
        column.addWidget(self.list, 1)
        column.addWidget(self.many)
        under = QHBoxLayout()
        under.addWidget(self.count, 1)
        under.addWidget(self.all_off)
        column.addLayout(under)
        self.addWidget(Empty("list", "No edits yet", "Every cut, subtitle and effect is listed here."))
        self.addWidget(page)
        self._stale = True
        commands.editor.selection_changed.connect(self.show_selected)

    def _look(self, row: EditRow) -> RowLook:
        eye = ("eye", theme.MUTED, "Turn off") if row.on else ("eye_off", theme.ACCENT, "Turn on")
        lock = ("lock", theme.ACCENT, "Unlock") if row.locked else ("unlock", theme.MUTED, "Lock, so the AI and Auto Edit leave it alone")
        trash = ("trash", theme.MUTED, {"cut": "Take this cut away. The part comes back.", "clip": "Back to a normal clip"}.get(row.kind, "Delete"))
        under = MAKERS[row.maker] + (f" · {row.reason}" if row.reason else "")
        return RowLook(row.text, under, clock(row.at)[:-1], COLORS[row.kind], not row.on, (eye, lock, trash))

    def showEvent(self, event):
        super().showEvent(event)
        if self._stale:
            self.refresh()

    def refresh(self) -> None:
        """Only when someone can see it: an edit can have thousands of rows."""
        self._stale = not self.isVisible()
        if self._stale:
            return
        media = self._do.media()
        self.rows = edit_rows(self._do.plan, {m: item.path.stem for m, item in media.items()})
        counts = Counter(row.kind for row in self.rows)
        kind = self.kind.currentData()
        self.kind.blockSignals(True)
        self.kind.clear()
        self.kind.addItem(f"All edits ({len(self.rows)})", None)
        for name, text in KINDS.items():
            if counts[name]:
                self.kind.addItem(f"{text} ({counts[name]})", name)
        self.kind.setCurrentIndex(max(0, self.kind.findData(kind)))
        self.kind.blockSignals(False)
        self.setCurrentIndex(1 if self.rows else 0)
        self._filter()

    def _filter(self, *_) -> None:
        kind, maker, text = self.kind.currentData(), self.maker.currentData(), self.search.text().lower().strip()
        shown = [r for r in self.rows if kind in (None, r.kind) and maker in (None, r.maker) and (not text or text in f"{r.text} {r.reason}".lower())]
        self.list.show_rows(shown)
        self.count.setText("Nothing matches" if self.rows and not shown else f"{len(shown)} of {len(self.rows)}" if len(shown) < len(self.rows) else "")
        on = any(r.on for r in shown)
        self.all_off.setVisible(kind is not None and bool(shown))
        self.all_off.setText(f"Turn all {'off' if on else 'on'}")
        self.show_selected()

    def _turn_all(self) -> None:
        shown = self.list.rows.rows
        self._do.turn([r.id for r in shown], not any(r.on for r in shown))

    def show_selected(self) -> None:
        if self._stale:
            return
        chosen = self._do.editor.selected
        numbers = [n for n, row in enumerate(self.list.rows.rows) if row.id in chosen]
        self.list.show_chosen(numbers, scroll=not self.list.underMouse())
        self.many.setVisible(len(numbers) > 1)

    def _chosen(self) -> list[str]:
        return [self.list.rows.rows[n].id for n in self.list.chosen()]

    def _picked(self) -> None:
        ids = self._chosen()
        if len(ids) == 1:
            self._do.jump(ids)
        else:
            self._do.editor.select(ids)
        self.many.setVisible(len(ids) > 1)

    def _icon(self, number: int, button: int) -> None:
        row = self.list.rows.rows[number]
        (lambda: self._do.turn([row.id], not row.on), lambda: self._do.lock([row.id], not row.locked), lambda: self._do.remove([row.id]))[button]()


class ProblemList(QStackedWidget):
    """`check` starts looking in the background. After that, it looks again when the edit changes."""

    count_changed = Signal(int)  # without the stand-ins, which are no mistakes
    locate = Signal(str)  # media id
    fix_text = Signal()
    checked = Signal(object)  # the problems that are not ignored, without the stand-ins

    _found = Signal(int, object)

    START, LIST, FINE = range(3)

    def __init__(self, commands: Commands, facts):
        """`facts` gives what is known now: the media, their analysis, the files that are gone, and the sounds."""
        super().__init__()
        self._do, self._facts = commands, facts
        self.all: list[Problem] = []
        self._round, self._active = 0, False
        self._found.connect(self._arrived)
        self._later = QTimer(self, interval=900, singleShot=True)
        self._later.timeout.connect(self.check)
        start = Button("Check for problems", "check", primary=True)
        start.clicked.connect(self.check)
        self.list = RowList(self._look)
        self.list.picked.connect(self._picked)
        self.list.opened.connect(lambda n: self._fix(self.list.rows.rows[n]))
        self.detail = label(name="muted", wrap=True)
        self.fix, self.ignore = Button("Fix", "fix", primary=True), Button("Ignore", tip="Don't show this one again")
        self.fix.clicked.connect(lambda: self._fix(self._current()))
        self.ignore.clicked.connect(self._ignore)
        self.fix_all = Button("Fix all of these")
        self.fix_all.clicked.connect(self._fix_all)
        self._ignored_text = label(name="hint")
        self._show_ignored = Button("Show ignored")
        self._show_ignored.clicked.connect(self._forget_ignored)
        page = QWidget()
        column = QVBoxLayout(page)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        column.addWidget(self.list, 1)
        column.addWidget(self.detail)
        column.addLayout(one_row(self.fix, self.ignore))
        column.addWidget(self.fix_all)
        under = QHBoxLayout()
        under.addWidget(self._ignored_text, 1)
        under.addWidget(self._show_ignored)
        column.addLayout(under)
        again = Button("Check again")
        again.clicked.connect(self.check)
        self.addWidget(Empty("check", "Check your edit", "Looks for cut words, subtitles that are out of sync, black pictures, jumps in the volume and more.", start))
        self.addWidget(page)
        self.addWidget(Empty("check", "No problems found", "", again))

    def _look(self, problem: Problem) -> RowLook:
        return RowLook(problem.title, problem.detail, clock(problem.at)[:-1], {"missing": theme.DANGER, "stand_in": theme.TRACKS["overlays"][0]}.get(problem.kind, theme.WARNING))

    @property
    def problems(self) -> list[Problem]:
        ignored = set(self._do.editor.project.extra.get("ignored", ()))
        return [p for p in self.all if p.key not in ignored]

    @property
    def mistakes(self) -> list[Problem]:
        return [p for p in self.problems if p.kind != "stand_in"]

    def start_over(self) -> None:
        """Another project."""
        self._round += 1
        self._active, self.all = False, []
        self.setCurrentIndex(self.START)
        self.count_changed.emit(0)

    def plan_changed(self) -> None:
        if self._active:
            self._later.start()

    def check(self) -> None:
        self._active = True
        self._round += 1
        this, plan, shape = self._round, self._do.plan, self._do.shape
        media, found, missing, sounds, extra = self._facts()
        threading.Thread(target=self._work, args=(this, plan, media, found, shape, missing, sounds, extra), daemon=True, name="problems").start()

    def _work(self, this: int, plan: EditPlan, media, found, shape, missing, sounds, extra) -> None:
        problems = find_problems(plan, media, found, shape, missing, sounds, extra, stopped=lambda: this != self._round)
        if this == self._round:
            self._found.emit(this, problems)

    def _arrived(self, this: int, problems: list[Problem]) -> None:
        if this == self._round:
            self.all = problems
            self._show()
            self.checked.emit(self.mistakes)

    def _show(self) -> None:
        problems, before = self.problems, self._current()
        self.list.show_rows(problems)
        self.setCurrentIndex(self.LIST if self.all else self.FINE)
        self.count_changed.emit(len(self.mistakes))
        hidden = len(self.all) - len(problems)
        self._ignored_text.setText(f"{hidden} ignored" if hidden else "")
        self._show_ignored.setVisible(bool(hidden))
        same = next((n for n, p in enumerate(problems) if before and p.key == before.key), None)
        self.list.show_chosen([] if same is None else [same])
        self._show_detail()

    def _current(self) -> Problem | None:
        chosen = self.list.chosen()
        return self.list.rows.rows[chosen[0]] if chosen and chosen[0] < len(self.list.rows.rows) else None

    def _show_detail(self) -> None:
        problem = self._current()
        same = [p for p in self.problems if problem and p.kind == problem.kind and p.data]
        self.detail.setText(problem.detail if problem else "Click a problem to see it." if self.problems else "You ignored all of them.")
        self.fix.setText(problem.fix if problem else "Fix")
        self.fix.setEnabled(bool(problem and problem.fix))
        self.ignore.setEnabled(problem is not None)
        self.fix_all.setVisible(len(same) > 1 and problem.kind not in ("missing", "unsure", "stand_in"))
        self.fix_all.setText(f"Fix all {len(same)} like this")

    def _picked(self) -> None:
        if problem := self._current():
            there = [i for i in problem.ids if self._do.edits([i])]
            self._do.editor.select(there)
            self._do.go_to.emit(problem.at)
        self._show_detail()

    def _fix(self, problem: Problem | None) -> None:
        if problem is None:
            return
        if problem.kind == "missing":
            self.locate.emit(problem.data[0])
        elif problem.kind == "unsure":
            self._do.editor.select(problem.ids)
            self.fix_text.emit()
        elif problem.kind == "stand_in":
            self._do.file_wanted.emit(problem.ids)
        else:
            self._apply([problem], "fix")

    def _fix_all(self) -> None:
        if problem := self._current():
            self._apply([p for p in self.problems if p.kind == problem.kind], "fix all")

    def _apply(self, problems: list[Problem], label_: str) -> None:
        if not self._do.open_all(i for p in problems for i in p.ids):
            return
        plan = self._do.plan
        for problem in problems:
            plan = fix_problem(plan, problem, self._do.media(), self._do.shape)
        if self._do.editor.apply(plan, label_):
            self.check()
        else:
            self._do.said.emit("This can't be fixed by itself. Change it on the timeline or in the Inspector.")

    def _ignore(self) -> None:
        if problem := self._current():
            self._do.editor.remember("ignored", [*self._do.editor.project.extra.get("ignored", ()), problem.key])
            self._show()

    def _forget_ignored(self) -> None:
        self._do.editor.remember("ignored", [])
        self._show()


class VersionList(QWidget):
    preview = Signal(object)  # Version, or None to go back to the edit
    restore = Signal(object)

    def __init__(self, commands: Commands):
        super().__init__()
        self._do = commands
        self.name = QLineEdit()
        self.name.setPlaceholderText("Name of this version")
        self.name.setAccessibleName("Name of this version")
        self.name.setMaxLength(80)
        self.name.returnPressed.connect(self._save)
        self.save = Button("Save")
        self.save.clicked.connect(self._save)
        top = QHBoxLayout()
        top.setSpacing(6)
        top.addWidget(self.name, 1)
        top.addWidget(self.save)
        self.list = RowList(self._look)
        self.list.picked.connect(self._picked)
        self.list.opened.connect(lambda n: self.restore.emit(self.list.rows.rows[n]))
        self.show_button, self.restore_button, self.delete_button = Button("Preview", "eye"), Button("Restore"), Button("Delete")
        self.show_button.clicked.connect(lambda: self.preview.emit(self.current))
        self.restore_button.clicked.connect(lambda: self.restore.emit(self.current))
        self.delete_button.clicked.connect(lambda: self._do.editor.drop_version(self.current.id))
        self.none = label("Save the edit as it is now, and go back to it whenever you want. One is saved by itself before every Auto Edit and every AI edit.", "hint", wrap=True)
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(8)
        column.addLayout(top)
        column.addWidget(self.none)
        column.addWidget(self.list, 1)
        column.addLayout(one_row(self.show_button, self.restore_button, self.delete_button))
        commands.editor.versions_changed.connect(self.refresh)
        self.refresh()

    def _look(self, version: Version) -> RowLook:
        from ..plan.timing import Arrangement

        how = "Saved by itself" if version.auto else "Saved by you"
        return RowLook(version.name, f"{how} · {clock(Arrangement(version.plan).length)[:-1]} long", f"{version.when:%b %d, %H:%M}", theme.MUTED if version.auto else theme.ACCENT)

    @property
    def current(self) -> Version | None:
        chosen = self.list.chosen()
        return self.list.rows.rows[chosen[0]] if chosen else None

    def refresh(self) -> None:
        self.list.show_rows(list(self._do.editor.project.versions))
        self.none.setVisible(not self._do.editor.project.versions)
        self._picked()

    def _picked(self) -> None:
        for button in (self.show_button, self.restore_button, self.delete_button):
            button.setEnabled(self.current is not None)

    def _save(self) -> None:
        if not self._do.plan.video:
            self._do.said.emit("There is nothing to save yet.")
            return
        number = 1 + sum(not v.auto for v in self._do.editor.project.versions)
        self._do.editor.keep_version(self.name.text().strip() or f"Version {number}")
        self.name.clear()


class EditsPanel(QWidget):
    def __init__(self, commands: Commands, facts):
        super().__init__()
        self.edits, self.problems, self.versions = EditList(commands), ProblemList(commands, facts), VersionList(commands)
        self.segments = QButtonGroup(self)
        self.views = QStackedWidget()
        names = []
        for number, (name, view) in enumerate((("Edits", self.edits), ("Problems", self.problems), ("Versions", self.versions))):
            button = Button(name)
            button.setCheckable(True)
            button.setProperty("segment", True)
            self.segments.addButton(button, number)
            self.views.addWidget(view)
            names.append(button)
        self.segments.idToggled.connect(lambda number, on: self.views.setCurrentIndex(number) if on else None)
        self.segments.button(0).setChecked(True)
        self.problems.count_changed.connect(lambda count: self.segments.button(1).setText(f"Problems {count}" if count else "Problems"))
        column = QVBoxLayout(self)
        column.setContentsMargins(0, 10, 0, 0)
        column.setSpacing(8)
        column.addLayout(one_row(*names))
        column.addWidget(self.views, 1)

    def show_view(self, view: QWidget) -> None:
        self.segments.button(self.views.indexOf(view)).setChecked(True)

    def refresh(self) -> None:
        self.edits.refresh()
        self.problems.plan_changed()
