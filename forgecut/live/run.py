"""Carrying out the steps against a clock. It can be paused, sped up, skipped and stopped, and the result
does not depend on any of that."""

import logging
from collections.abc import Callable
from dataclasses import dataclass, field
from math import inf

from ..plan.schema import TINY, Agent, Clip, Cut, EditPlan
from .queue import ORDER, Queue
from .steps import Claim, Spot, Step, _state, content, find_steps

log = logging.getLogger(__name__)
GLIDE, ACT, REST = 0.55, 0.45, 0.15  # seconds for one step at normal speed
LONGEST = 40.0  # seconds; an agent with many steps works faster, so it never takes much longer than this
INSTANT = inf
SPEEDS = (1.0, 2.0, 5.0, INSTANT)


@dataclass
class Worker:
    agent: Agent
    total: int
    pace: float  # below 1 when there is a lot to do
    done: int = 0
    state: str = "waiting"  # waiting, moving, working, done
    step: Step | None = None
    number: int = -1
    part: float = 0.0  # how far it is with moving or working, 0 to 1
    left: float = 0.0
    waits_for: Agent | None = None


@dataclass(frozen=True)
class Entry:
    """One line of the log. Without an agent it is about the user."""

    agent: Agent | None
    text: str
    step: Step | None = None
    at: float | None = None  # in the finished video
    skipped: bool = False


@dataclass
class Run:
    """`get` and `set` are the plan as it is now. The user may change it too: then call `user_changed`."""

    before: EditPlan
    after: EditPlan
    get: Callable[[], EditPlan]
    set: Callable[[EditPlan], None]
    steps: list[Step] | None = None
    speed: float = 1.0
    paused: bool = False
    finished: bool = False
    stopped: bool = False
    log: list[Entry] = field(default_factory=list)

    def __post_init__(self):
        self.steps = find_steps(self.before, self.after) if self.steps is None else self.steps
        self.queue = Queue(self.steps)
        count = {agent: sum(step.agent == agent for step in self.steps) for agent in ORDER}
        full = GLIDE + ACT + REST
        self.workers = [Worker(a, n, min(1.0, LONGEST / (n * full))) for a, n in count.items() if n]
        for number, worker in enumerate(self.workers):
            worker.left = 0.2 * number  # not all of them in the same beat
        self.clean = True  # nobody else changed the plan
        self.performed: list[tuple[Step, list[str]]] = []  # new ones, for the window to show; it empties this
        self._expected = self.before
        self._did: list[int] = []  # the steps that are finished, in this order
        self._mine: list[tuple[EditPlan, int, int]] = []  # before each change of the user: the plan, and how much was done and taken
        mine = self.user_changed()  # while the AI was thinking
        if mine is not None:
            self.set(mine)
        self._mine.clear()
        self._fair = self.clean

    # The clock

    def tick(self, seconds: float) -> None:
        """This much time went by."""
        if self.finished or self.paused:
            return
        if self.speed == INSTANT:
            self.skip()
            return
        seconds *= self.speed
        for worker in self.workers:
            self._work(worker, seconds)
        if not self.queue.open:
            self._end()

    def _work(self, worker: Worker, seconds: float) -> None:
        while seconds > 0 and worker.state != "done":
            if worker.state == "waiting":
                if worker.left > 0:  # a short rest
                    used = min(seconds, worker.left)
                    worker.left -= used
                    seconds -= used
                    continue
                number = self.queue.take(worker.agent)
                if number is None:
                    following = self.queue.next_of(worker.agent)
                    if following is None:
                        worker.state, worker.step = "done", None
                    else:
                        worker.step, worker.waits_for = None, self.queue.blocked_by(following)
                    return
                worker.number, worker.step, worker.waits_for = number, self.steps[number], None
                worker.state, worker.left, worker.part = "moving", GLIDE * worker.pace, 0.0
            whole = (GLIDE if worker.state == "moving" else ACT) * worker.pace
            used = min(seconds, worker.left)
            worker.left -= used
            seconds -= used
            worker.part = 1 - worker.left / whole
            if worker.left > 1e-9:
                continue
            if worker.state == "moving":
                worker.state, worker.left, worker.part = "working", ACT * worker.pace, 0.0
            else:
                self._perform(worker.number)
                worker.done += 1
                worker.state, worker.left, worker.step = "waiting", REST * worker.pace, None

    # The steps

    def _perform(self, number: int) -> None:
        step = self.steps[number]
        plan, spot = self.get(), None
        done = None if self.queue.is_taken(step) else step.do(plan)
        if done is None:
            self.clean = False
            self.log.append(Entry(step.agent, f"Left alone: {step.text[0].lower()}{step.text[1:]}. You changed this part.", step, skipped=True))
        else:
            spot = step.spot(plan)
            self._put(done)
            self.log.append(Entry(step.agent, step.text, step, spot.start))
            self.performed.append((step, step.ids(done)))
        self.queue.finish(number)
        self._did.append(number)

    def _put(self, plan: EditPlan) -> None:
        self._expected = plan
        self.set(plan)

    def _end(self) -> None:
        if self.clean and self.get() != self.after:
            self._put(self.after)  # the same edit, with the ids and the order it was planned with
        for worker in self.workers:
            worker.state, worker.step, worker.done = "done", None, worker.total
        self.finished = True

    def skip(self) -> None:
        """Everything that is left, at once. The result is exactly the same."""
        if self.finished:
            return
        numbers = list(self.queue.open)
        if self.clean:
            for number in numbers:
                step = self.steps[number]
                self.log.append(Entry(step.agent, step.text, step))
                self.queue.finish(number)
                self._did.append(number)
        else:
            real, plan = (self.get, self.set), [self.get()]
            self.get, self.set = lambda: plan[0], lambda new: plan.__setitem__(0, new)
            for number in numbers:
                self._perform(number)
            self.get, self.set = real
            self._put(plan[0])
        self._end()

    def stop(self) -> None:
        """What is finished stays."""
        if not self.finished:
            self.finished = self.stopped = True
            for worker in self.workers:
                worker.state, worker.step = "done", None

    # The user

    def user_changed(self, more: bool = False) -> EditPlan | None:
        """The plan is not what the agents made of it. They leave what the user changed alone, and it is locked.
        Gives the plan with those locks, or None when the plan is what they expect. `more` means the same
        change goes on, such as typing."""
        plan = self.get()
        if plan == self._expected:
            return None
        self.clean = False
        if not (more and self._mine):
            self._mine.append((self._expected, len(self._did), len(self.queue.taken)))
            self.log.append(Entry(None, "You changed something. The agents leave it alone, and it is locked now."))
        self.queue.taken += _touched(self._expected, plan)
        self._expected = _locked(self._expected, plan)
        return self._expected

    def take_back(self) -> bool:
        """Undo the last change of the user, and keep what the agents did since. False when there is none."""
        if self.finished or not self._mine:
            return False
        plan, done, taken = self._mine.pop()
        self.queue.taken = self.queue.taken[:taken]
        self.clean = self._fair and not self._mine
        for number in self._did[done:]:
            step = self.steps[number]
            after = None if self.queue.is_taken(step) else step.do(plan)
            self.clean = self.clean and after is not None
            plan = after or plan
        self.log.append(Entry(None, "You took your change back."))
        self._put(plan)
        return True

    @property
    def progress(self) -> float:
        return 1 - len(self.queue.open) / len(self.steps) if self.steps else 1.0

    def spot_of(self, worker: Worker) -> Spot | None:
        return worker.step.spot(self.get()) if worker.step else None


def _touched(old: EditPlan, new: EditPlan) -> list[Claim]:
    """Where the two plans are different."""
    claims: list[Claim] = []
    for media_id in {e.media_id for e in (*old.video, *new.video)}:
        edges = sorted({t for plan in (old, new) for e in plan.video if e.media_id == media_id for t in (e.start, e.end)})
        for a, b in zip(edges, edges[1:]):
            if b - a > TINY and _at(old, media_id, (a + b) / 2) != _at(new, media_id, (a + b) / 2):
                claims.append((f"video {media_id}", a, b))
    before, after = ({content(l, owners.get(l.clip_id)): (l, owners.get(l.clip_id)) for l in plan.layers} for plan, owners in ((p, {e.id: e.media_id for e in p.video}) for p in (old, new)))
    for key in before.keys() ^ after.keys():
        layer, media_id = before.get(key) or after[key]
        claims.append((f"{layer.type} {media_id or ''}", layer.start, layer.end))
        if media_id:
            claims.append((f"video {media_id}", layer.start, layer.end))  # it must not be cut away either
    if old.format != new.format:
        claims.append(("format", 0, 1))
    return claims


def _at(plan: EditPlan, media_id: str, moment: float) -> list[tuple]:
    return [_state(e) for e in plan.video if e.media_id == media_id and e.start <= moment < e.end]


def _locked(old: EditPlan, new: EditPlan) -> EditPlan:
    """What the user made or changed is locked now."""
    known = {e.id: e for e in (*old.video, *old.layers)}

    def own(edit: Clip | Cut | object):
        was = known.get(edit.id)
        if edit.locked or (was is not None and _same(was, edit)):
            return edit
        if edit.type in ("clip", "cut") and _at(old, edit.media_id, (edit.start + edit.end) / 2) == [_state(edit)]:
            return edit  # only its edges are somewhere else, because of what is beside it
        return edit.model_copy(update={"locked": True})

    return new.changed(video=tuple(map(own, new.video)), layers=tuple(map(own, new.layers)))


def _same(a, b) -> bool:
    if a.type in ("clip", "cut"):
        return a.type == b.type and _state(a) == _state(b) and (a.start, a.end) == (b.start, b.end)
    return (a.start, a.end, a.enabled, a.settings) == (b.start, b.end, b.enabled, b.settings)
