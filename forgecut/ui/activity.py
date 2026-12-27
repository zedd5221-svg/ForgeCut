"""What the agents do: who is working on what, how far they are, and everything they did."""

from collections.abc import Callable

from PySide6.QtCore import QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QPainter
from PySide6.QtWidgets import QButtonGroup, QFrame, QHBoxLayout, QMenu, QProgressBar, QSizePolicy, QSpacerItem, QVBoxLayout, QWidget

from ..live.run import INSTANT, SPEEDS, Entry, Worker
from ..plan.schema import Agent
from . import theme
from .icons import icon
from .live import LiveView
from .overlay import NAMES
from .rows import RowList, RowLook
from .widgets import Button, OneLine, Panel, clock, label


class Dot(QWidget):
    def __init__(self, color: str):
        super().__init__()
        self._color = QColor(color)
        self.setFixedSize(12, 12)

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(self._color)
        painter.drawEllipse(self.rect().adjusted(1, 1, -1, -1))


class AgentRow(QFrame):
    def __init__(self, agent: Agent, follow: Callable[[bool], None]):
        super().__init__()
        self.setObjectName("agent")
        self.agent, self.finished = agent, False
        self.name = label(NAMES[agent], "cardTitle")
        self.count = label(name="muted")
        self.task = OneLine("muted", Qt.TextElideMode.ElideRight)
        self.follow = Button(icon_name="follow", tip=f"Follow: the view moves along with {NAMES[agent]}")
        self.follow.setCheckable(True)
        self.follow.setProperty("small", True)
        self.follow.setIconSize(QSize(16, 16))
        self.follow.clicked.connect(follow)
        self.bar = QProgressBar(maximum=1000, textVisible=False)
        self.bar.setFixedHeight(4)
        self.bar.setStyleSheet(f"QProgressBar {{ max-height: 4px; min-height: 4px; border-radius: 2px; }} QProgressBar::chunk {{ background: {theme.AGENTS[agent]}; border-radius: 2px; }}")
        top = QHBoxLayout()
        top.setSpacing(8)
        top.addWidget(Dot(theme.AGENTS[agent]))
        top.addWidget(self.name)
        top.addStretch()
        top.addWidget(self.count)
        top.addWidget(self.follow)
        column = QVBoxLayout(self)
        column.setContentsMargins(10, 3, 6, 7)
        column.setSpacing(3)
        column.addLayout(top)
        column.addWidget(self.task)
        column.addWidget(self.bar)

    def show_worker(self, worker: Worker, followed: bool, thinking: str = "") -> None:
        self.count.setText(f"{worker.done} of {worker.total}" if worker.total else "")
        if thinking:
            task = thinking
        elif worker.state == "done":
            task = "Finished" if worker.total else "No problems found"
        elif worker.step:
            task = worker.step.text
        elif worker.waits_for:
            task = f"Waiting for {NAMES[worker.waits_for]}"
        else:
            task = "Looking for problems" if worker.agent == Agent.CHECKER else "Ready"
        if self.task.text() != task:
            self.task.setText(task)
        self.bar.setMaximum(1000 if worker.total or worker.state == "done" else 0)  # without an end while nobody knows it
        self.bar.setValue(round(1000 * worker.done / worker.total) if worker.total else 1000)
        self.finished = worker.state == "done"
        self.follow.setChecked(followed)
        self.follow.setIcon(icon("follow", theme.ACCENT if followed else theme.MUTED))


class ActivityPanel(Panel):
    closed = Signal()
    entry_clicked = Signal(object)  # Entry
    replay_clicked = Signal()
    review_clicked = Signal()
    again_clicked = Signal()

    def __init__(self, live: LiveView):
        super().__init__()
        self._live = live
        self.can_go_again = False  # Auto Edit made this, so other settings can be tried
        self.result = ""
        self.options = Button(icon_name="sliders", tip="How the agents are shown")
        self.options.clicked.connect(self._open_options)
        close = Button(icon_name="close", tip="Back to the resources")
        close.clicked.connect(self.closed)
        head = QHBoxLayout()
        head.setSpacing(2)
        head.addWidget(label("Agents", "panelTitle"), 1)
        for button in (self.options, close):
            button.setProperty("small", True)
            button.setIconSize(QSize(16, 16))
            head.addWidget(button)
        self.status = label(name="muted", wrap=True)

        self.pause = Button("Pause", "pause")
        self.pause.clicked.connect(lambda: live.pause(not live.paused))
        self.stop = Button("Stop", "stop", tip="Stop here. The edits that are finished stay.")
        self.stop.clicked.connect(live.stop)
        self.skip = Button("Skip", "skip", tip="Skip the animation: finish at once, with exactly the same result")
        self.skip.setAccessibleName("Skip animation")
        self.skip.clicked.connect(live.skip)
        self.controls = QWidget()
        column = QVBoxLayout(self.controls)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        row = QHBoxLayout()
        row.setSpacing(6)
        for button, share in ((self.pause, 8), (self.stop, 7), (self.skip, 7)):
            button.setProperty("narrow", True)
            row.addWidget(button, share)
        column.addLayout(row)
        self.speeds = QButtonGroup(self)
        row = QHBoxLayout()
        row.setSpacing(4)
        for number, speed in enumerate(SPEEDS):
            button = Button("Instant" if speed == INSTANT else f"{speed:g}x", tip="No animation" if speed == INSTANT else f"The agents work at {speed:g}x speed")
            button.setProperty("segment", True)
            button.setCheckable(True)
            self.speeds.addButton(button, number)
            row.addWidget(button, 1)
        self.speeds.idClicked.connect(lambda number: live.set_speed(SPEEDS[number]))
        self._speeds = QWidget()
        row.setContentsMargins(0, 0, 0, 0)
        self._speeds.setLayout(row)
        column.addWidget(self._speeds)

        self._rows: dict[Agent, AgentRow] = {}
        self._fits: tuple = ()  # what the room was measured for
        self._agents = QVBoxLayout()
        self._agents.setSpacing(6)
        self.log = RowList(self._look)
        self.log.clicked.connect(lambda index: self.entry_clicked.emit(self.log.rows.rows[index.row()]))
        self.log.opened.connect(lambda number: self.entry_clicked.emit(self.log.rows.rows[number]))
        self.log.setAccessibleName("What the agents did")

        self.after = QWidget()
        column = QVBoxLayout(self.after)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        self.review = Button("Review edits", "check", primary=True, tip="Go through the edits one by one")
        self.review.clicked.connect(self.review_clicked)
        self.replay = Button("Replay", "replay", tip="Watch the agents again, or save it as a video")
        self.replay.clicked.connect(self.replay_clicked)
        self.again = Button("Other settings", "sliders", tip="Take this edit back and choose again")
        self.again.clicked.connect(self.again_clicked)
        column.addWidget(self.review)
        row = QHBoxLayout()
        row.setSpacing(6)
        row.addWidget(self.replay, 1)
        row.addWidget(self.again, 1)
        column.addLayout(row)

        self.body.addLayout(head)
        self.body.addWidget(self.status)
        self.body.addWidget(self.controls)
        self.body.addLayout(self._agents)
        self.body.addWidget(self.log, 1)
        self._room = QSpacerItem(0, 0)  # when there is no list
        self.body.addSpacerItem(self._room)
        self.body.addWidget(self.after)
        self.setMinimumHeight(1)  # the panel fits itself into the room there is
        live.changed.connect(self.refresh)
        live.moved.connect(self.refresh)
        self.refresh()

    def _look(self, entry: Entry) -> RowLook:
        name = NAMES[entry.agent] if entry.agent else "You"
        return RowLook(entry.text, name, clock(entry.at)[:-1] if entry.at is not None else "", theme.AGENTS[entry.agent] if entry.agent else theme.ACCENT, entry.skipped)

    def refresh(self) -> None:
        live, run = self._live, self._live.run
        thinking = bool(live.thinking)
        workers = [Worker(Agent.DIRECTOR, 0, 1, state="working")] if thinking else live.workers
        self._show_agents(workers, live.thinking)
        self.controls.setVisible(live.moving)
        self.after.setVisible(run is not None and run.finished and not live.moving and not thinking)
        self.again.setVisible(self.can_go_again)
        self.replay.setEnabled(run is not None and bool(run.steps))
        self.pause.setText("Resume" if live.paused else "Pause")
        self.pause.setIcon(icon("play" if live.paused else "pause"))
        self.stop.setEnabled(live.busy)
        self.speeds.button(SPEEDS.index(live.speed)).setChecked(True)
        self.status.setText(self._status())
        rows = [] if thinking or run is None else run.log
        self._fit()
        at_end = self.log.verticalScrollBar().value() >= self.log.verticalScrollBar().maximum() - 60
        if len(rows) != len(self.log.rows.rows) or (rows and rows[0] is not self.log.rows.rows[0]):
            self.log.show_rows(list(rows))
            if at_end:
                QTimer.singleShot(0, self.log.scrollToBottom)  # when the buttons above and below have their places

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._fit()

    def _fit(self) -> None:
        """With little room the agents get one line each, then the list goes, then the speeds, and then the agents that are ready.
        When all are finished and that is not enough, the list of what they did says more than the agents. Nothing is squeezed."""
        now = (self.size(), tuple((a, r.finished) for a, r in self._rows.items()), self.controls.isHidden(), self.after.isHidden(), self.status.text())
        if now == self._fits:
            return
        self._fits = now
        ways = [(True, True, True, True), (True, False, True, True), (True, False, False, True)]
        ways += [(True, False, False, False)] if self.after.isHidden() else [(False, False, True, True), (False, False, False, True)]
        for agents, task, log, speeds in ways:
            for row in self._rows.values():
                row.setVisible(agents)
                row.task.setVisible(task)
                row.updateGeometry()
            self.log.setVisible(log)
            self._speeds.setVisible(speeds)
            self._room.changeSize(0, 0, vData=QSizePolicy.Policy.Minimum if log else QSizePolicy.Policy.Expanding)
            if self._has_room():
                return
        for row in sorted(self._rows.values(), key=lambda r: not r.finished)[:-1]:  # one always stays
            row.hide()
            if self._has_room():
                return

    def _has_room(self) -> bool:
        self.controls.updateGeometry()
        self.body.invalidate()
        self.body.activate()
        return self.body.minimumHeightForWidth(self.width()) <= self.height()  # with all the lines of the text

    def _status(self) -> str:
        live, run = self._live, self._live.run
        if live.thinking:
            return "Director is thinking. The agents start when the answer of the AI is here."
        if run is None:
            return "Press Auto Edit, or ask the AI in the chat, and the agents show here what they do."
        if live.paused:
            return "Paused. You can change anything yourself, also while they work."
        if live.busy:
            left = len(run.queue.open)
            return f"{len(run.steps) - left} of {len(run.steps)} edits done. You can work too: they leave alone what you change."
        count = sum(e.agent not in (None, Agent.CHECKER) and not e.skipped for e in run.log)
        ended = f"Stopped after {_count(count, 'edit')}. They stay, and Undo takes them all back." if run.stopped else f"Finished: {_count(count, 'edit')}. Undo takes them all back."
        return f"{self.result}\n{ended}" if self.result else ended

    def _show_agents(self, workers: list[Worker], thinking: str) -> None:
        wanted = [w.agent for w in workers]
        for agent in [a for a in self._rows if a not in wanted]:
            row = self._rows.pop(agent)
            self._agents.removeWidget(row)
            row.setParent(None)
        for number, worker in enumerate(workers):
            if worker.agent not in self._rows:
                row = self._rows[worker.agent] = AgentRow(worker.agent, lambda on, a=worker.agent: self._follow(a if on else None))
                self._agents.insertWidget(number, row)
            self._rows[worker.agent].show_worker(worker, self._live.follow == worker.agent and self._live.busy, thinking)
            self._rows[worker.agent].follow.setVisible(self._live.busy)

    def _follow(self, agent: Agent | None) -> None:
        self._live.follow = agent
        self.refresh()

    def _open_options(self) -> None:
        menu = QMenu(self)
        fill_options(menu, self._live)
        menu.exec(self.options.mapToGlobal(self.options.rect().bottomLeft()))


def fill_options(menu: QMenu, live: LiveView) -> None:
    for text, on, change in (("Show the agents at work", live.on, live.set_on), ("Reduced motion: highlights only", live.calm, live.set_calm)):
        action = menu.addAction(text)
        action.setCheckable(True)
        action.setChecked(on)
        action.toggled.connect(change)


def _count(number: int, name: str) -> str:
    return f"{number} {name}" + ("" if number == 1 else "s")
