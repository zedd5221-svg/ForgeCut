"""Shows a run of the agents in the window. Every cursor stands for a step that really changes the edit."""

import logging
import time
from collections import deque
from collections.abc import Callable

from PySide6.QtCore import QObject, QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication

from ..core.settings import Settings
from ..live.run import INSTANT, SPEEDS, Entry, Run, Worker
from ..live.steps import Genre, Layers, Look, Shape, Spot, Step, Tune
from ..plan.schema import Agent, EditPlan
from ..plan.timing import Arrangement
from ..project.editor import Editor
from . import theme
from .overlay import FULL, LEAST, NAMES, Overlay, Pointer

log = logging.getLogger(__name__)
FRAME = 16  # milliseconds: 60 pictures a second
SHINES = 1.1  # seconds that a changed item glows
HOLD = 0.8  # seconds the agents wait after the user did something
LOOKS_AT = 6  # problems the Checker goes to; the list has them all


def eased(part: float) -> float:
    part = min(1.0, max(0.0, part))
    return part * part * (3 - 2 * part)


class Show:
    """Where the cursors are. The window and the replay both use this."""

    def __init__(self, run: Run, place: Callable[[Step, Spot], QRectF], start: QPointF, motion: bool = True):
        """`place` gives the place of a step on the screen, `start` is where the cursors come from."""
        self.run, self._place, self._start, self.motion = run, place, start, motion
        self._at: dict[Agent, QPointF] = {}
        self._from: dict[Agent, tuple[int, QPointF]] = {}
        self._trail: dict[Agent, deque] = {}
        self._lit: list[list] = []  # ids, color, seconds left

    def glow(self, seconds: float) -> dict[str, str]:
        """What was changed a moment ago, with the color of the agent."""
        for step, ids in self.run.performed:
            self._lit.append([ids, theme.AGENTS[step.agent], SHINES])
        self.run.performed.clear()
        for one in self._lit:
            one[2] -= seconds
        self._lit = [one for one in self._lit if one[2] > 0]
        return {i: color for ids, color, _ in self._lit for i in ids}

    def pointers(self) -> list[Pointer]:
        if self.run.finished:
            return []
        shown = []
        for number, worker in enumerate(self.run.workers):
            if worker.state == "done":
                continue
            here = self._at.setdefault(worker.agent, self._start + QPointF(28 * number, 22 * number))
            target = None
            if worker.step:
                spot = self.run.spot_of(worker)
                target = self._place(worker.step, spot)
                if self._from.get(worker.agent, (-1,))[0] != worker.number:
                    self._from[worker.agent] = worker.number, here
                goal = self._goal(worker, target)
                if worker.state == "moving":
                    start, part = self._from[worker.agent][1], eased(worker.part)
                    here = start + (goal - start) * part
                else:
                    here = goal
                self._at[worker.agent] = here
            press = eased(worker.part) if worker.state == "working" else 0.0
            trail = self._trail.setdefault(worker.agent, deque(maxlen=7))
            trail.append((here.x(), here.y()))
            text = self._text(worker)
            waits = not worker.step
            slider = worker.step.slider if isinstance(worker.step, Layers) else None
            moved = (slider.name, slider.was + (slider.now - slider.was) * press) if slider else None
            shown.append(Pointer(worker.agent, here.x(), here.y(), text, press, target if target is None or press or not self.motion else None,
                                 0.6 if waits else 1.0, self.motion, list(trail) if worker.state == "moving" else [], moved))  # fmt: skip
        return shown

    def _goal(self, worker: Worker, target: QRectF) -> QPointF:
        """While it works, it drags over the part that it changes."""
        across = eased(worker.part) if worker.state == "working" and target.width() > 12 else 0.0
        inside = target.width() - 6 if target.width() > 12 else target.width() / 2
        return QPointF(target.left() + (3 + (inside - 3) * across if target.width() > 12 else inside), target.center().y())

    def _text(self, worker: Worker) -> str:
        if not worker.step:
            return f"Waiting for {NAMES[worker.waits_for]}" if worker.waits_for else ""
        text = worker.step.text
        if worker.state == "working" and text.startswith("Typing “"):
            return text[: 8 + max(1, round((len(text) - 8) * worker.part))]
        return text


class LiveView(QObject):
    """Carries out edits in the project. One run at a time."""

    changed = Signal()  # began, paused, ended, or another speed
    moved = Signal()  # there is news in the log or the progress

    def __init__(self, settings: Settings, editor: Editor, overlay: Overlay, place: Callable[[Step, Spot], QRectF], home: Callable[[], QPointF],
                 glow: Callable[[dict[str, str]], None], go_to: Callable[[float], None], playing: Callable[[], bool], parent: QObject | None = None):  # fmt: skip
        super().__init__(parent)
        self.settings, self.editor, self.overlay = settings, editor, overlay
        self._place, self._home, self._set_glow, self._go_to, self._playing = place, home, glow, go_to, playing
        self.run: Run | None = None  # the last one stays, for the log and the replay
        self.follow: Agent | None = None
        self.check: Run | None = None  # the Checker, going to the problems it found
        self.checking = False  # it is still looking
        self._active: Run | None = None  # the one that moves now
        self._done: Callable[[Run], None] | None = None
        self._show: Show | None = None
        self._own = self._fresh = False
        self._last = self._hold = self._tell_after = self._go_after = 0.0
        self._slow = FRAME / 1000
        self._glowing: dict[str, str] = {}
        self.thinking = ""  # what the Director is doing while an answer is on its way
        self.timer = QTimer(self, interval=FRAME)
        self.timer.setTimerType(Qt.TimerType.PreciseTimer)
        self.timer.timeout.connect(self._tick)
        editor.changed.connect(self._edited)

    # Settings

    @property
    def on(self) -> bool:
        return self.settings.get("live", True)

    @property
    def calm(self) -> bool:
        """Only highlights, no moving cursors. As Windows is set, until the user chooses."""
        saved = self.settings.get("live_calm")
        if saved is None:
            style = QApplication.styleHints()  # kept, because Qt deletes the next one together with it
            hints = style.accessibility()
            return hints.motionPreference() == Qt.MotionPreference.ReducedMotion if hasattr(hints, "motionPreference") else False
        return saved

    def set_on(self, on: bool) -> None:
        self.settings.set("live", on)
        if not on:
            self.skip()
        self.changed.emit()

    def set_calm(self, calm: bool) -> None:
        self.settings.set("live_calm", calm)
        if self._show:
            self._show.motion = not calm
        self.changed.emit()

    @property
    def speed(self) -> float:
        saved = self.settings.get("live_speed", 1.0)
        return INSTANT if saved == 0 else float(saved) if saved in SPEEDS else 1.0

    def set_speed(self, speed: float) -> None:
        self.settings.set("live_speed", 0 if speed == INSTANT else speed)
        if self._active:
            self._active.speed = speed
        self.changed.emit()

    # A run

    @property
    def busy(self) -> bool:
        return self.run is not None and not self.run.finished

    def carry_out(self, before: EditPlan, after: EditPlan, label: str, done: Callable[[Run], None], follow: Agent = Agent.CUTTER) -> None:
        """The agents turn `before` into `after`, as one step that can be undone. The edit may have been changed since `before`.
        The preview shows what `follow` does."""
        self.finish()
        self.think("")
        self._done, self.check, self.checking = done, None, False
        self.editor.begin(label, self._undo)
        self.run = Run(before, after, lambda: self.editor.plan, self._set, speed=self.speed if self.on else INSTANT)
        agents = [w.agent for w in self.run.workers]
        self.follow = follow if follow in agents else agents[0] if agents else None
        self._fresh = True
        self._begin(self.run)

    def start_check(self) -> None:
        """The Checker looks for problems now. `look_at` has what it found."""
        self.checking = True
        self.changed.emit()

    def look_at(self, problems: list) -> None:
        """The Checker goes to the problems that it found."""
        if not self.checking or self.busy:
            return
        self.checking = False
        steps = [Look(Agent.CHECKER, p.title, p.at, tuple(p.ids)) for p in problems[:LOOKS_AT]]
        self.check = Run(self.editor.plan, self.editor.plan, lambda: self.editor.plan, lambda _: None, steps, speed=self.speed if self.on else INSTANT)
        self.check.log = self.run.log
        if not problems:
            self.run.log.append(Entry(Agent.CHECKER, "No problems found."))
        elif len(problems) > LOOKS_AT:
            self.run.log.append(Entry(Agent.CHECKER, f"Found {len(problems)} problems. The Edits tab has them all."))
        self._begin(self.check)

    def think(self, text: str) -> None:
        """The Director waits for the answer of the AI. Empty when it is there."""
        if text == self.thinking or (text and self._active):
            return
        self.thinking = text
        if self._active is None:
            here = self._home()
            show = text and self.on and not self.calm
            self.overlay.show_pointers([Pointer(Agent.DIRECTOR, here.x(), here.y(), "Director is thinking")] if show else [])
        self.changed.emit()

    @property
    def workers(self) -> list[Worker]:
        """Everyone who has something to do in this run."""
        found = [*self.run.workers] if self.run else []
        looked = self.check and (self.check.workers or [Worker(Agent.CHECKER, 0, 1, state="done")])
        return found + (looked if looked else [Worker(Agent.CHECKER, 0, 1, state="working")] if self.checking else [])

    def _begin(self, run: Run) -> None:
        self._active = run
        self._show = Show(run, self._place, self._home(), not self.calm)
        self._last = time.perf_counter()
        self._hold = self._tell_after = self._go_after = 0.0
        self.overlay.painting.level = FULL
        self._slow = FRAME / 1000
        self.changed.emit()
        if run.speed == INSTANT or not run.steps:
            run.skip()
            self._end()
        else:
            if run is self.run:
                self._tell()
            self.timer.start()

    @property
    def moving(self) -> bool:
        """The agents work, or the Checker shows what it found."""
        return self._active is not None

    @property
    def paused(self) -> bool:
        return self._active is not None and self._active.paused

    def pause(self, on: bool) -> None:
        if self._active:
            self._active.paused = on
            self.changed.emit()

    def skip(self) -> None:
        """Finish at once, with the same result."""
        if self._active:
            self._active.paused = False
            self._active.skip()
            self._end()

    finish = skip

    def stop(self) -> None:
        """What is finished stays."""
        if self._active:
            self._active.stop()
            self._end()

    def forget(self) -> None:
        """Another project."""
        self.think("")
        self._done = None
        self.stop()
        self.run, self.check, self.checking = None, None, False
        self.changed.emit()

    def _undo(self) -> None:
        """Undo while they work: first what the user changed, or else the whole run."""
        if self.run.take_back():
            self._tell()
            self.moved.emit()
        else:
            done, self._done = self._done, None
            self.stop()
            self.editor.undo()
            if done:
                done(self.run)

    def _set(self, plan: EditPlan) -> None:
        self.editor.quietly(plan)
        self._fresh = True

    def _tell(self) -> None:
        """The window hears about it. When that is slow, it happens less often."""
        self._fresh = False
        self._own = True
        start = time.perf_counter()
        try:
            self.editor.tell()
        finally:
            self._own = False
        now = time.perf_counter()
        self._tell_after = now + min(0.5, max(0.03, (now - start) * 2))

    def _edited(self) -> None:
        """Something changed the plan. When it was not an agent, it was the user."""
        if self._own or self._active is None:
            return
        if self._active is self.check:  # the problems may be somewhere else now
            self.stop()
            return
        self._hold = time.perf_counter() + HOLD
        mine = self.run.user_changed(self.editor.goes_on)
        if mine is not None:
            if mine != self.editor.plan:
                self.editor.quietly(mine)
            self._tell()
            self.moved.emit()

    def _tick(self) -> None:
        now = time.perf_counter()
        passed, self._last = now - self._last, now
        self._measure(passed)
        run, lines = self._active, len(self._active.log)
        busy = now < self._hold or bool(QApplication.mouseButtons() & Qt.MouseButton.LeftButton)  # the user is doing something
        if not busy and not run.paused:
            run.tick(min(0.1, passed))
        self._shine(passed)
        if len(run.log) != lines:
            self._follow_agent(run.log[lines:], now)
            self.moved.emit()
        if run.finished:
            self._end()
            return
        if self._fresh and now >= self._tell_after:
            self._tell()
        self.overlay.show_pointers(self._show.pointers())

    def _measure(self, passed: float) -> None:
        """A slow PC gets fewer effects."""
        self._slow += (passed - self._slow) * 0.05
        painting = self.overlay.painting
        if self._slow > 0.034 and painting.level < LEAST:
            painting.level += 1
            self._slow = FRAME / 1000
            log.info("The live view is slow here, so it shows fewer effects (%s)", painting.level)

    def _shine(self, passed: float) -> None:
        glow = self._show.glow(passed)
        if glow != self._glowing:
            self._glowing = glow
            self._set_glow(glow)

    def _follow_agent(self, news: list[Entry], now: float) -> None:
        last = next((e for e in reversed(news) if e.agent in (self.follow, Agent.CHECKER) and e.at is not None), None) if self.follow else None
        if last and now >= self._go_after and not self._playing():
            self._go_after = now + 0.25
            if self._fresh:
                self._tell()
            self._go_to(min(last.at, Arrangement(self.editor.plan).length))

    def _end(self) -> None:
        self.timer.stop()
        ended, self._active = self._active, None
        self.overlay.show_pointers([])
        self._glowing = {}
        self._set_glow({})
        if ended is self.run:
            self.editor.end()
            self._tell()
            done, self._done = self._done, None
            self.changed.emit()
            if done:
                done(self.run)
        else:
            self.changed.emit()


def is_look(step: Step) -> bool:
    """It changes how all subtitles or the whole picture look, not one thing on the timeline."""
    return in_picture(step) or (isinstance(step, Layers) and step.text.startswith("Changing the look"))


def in_picture(step: Step) -> bool:
    """It is seen best in the picture, so the cursor goes there."""
    return isinstance(step, (Shape, Genre)) or (isinstance(step, Tune) and not step.typed)
