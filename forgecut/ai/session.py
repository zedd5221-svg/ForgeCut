"""One question to the AI and its answer, in the background. A wrong answer goes back with what is wrong, twice at most."""

import logging
import threading
from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import QObject, Signal

from ..plan.schema import EditPlan
from .apply import Applied, Rules, apply_edit
from .choice import Choice
from .pictures import take
from .prompt import SYSTEM, message, try_again
from .provider import AIError, Message
from .schema import AIEdit, WrongAnswer, answer_schema, read_answer
from .usage import Usage
from .view import View

log = logging.getLogger(__name__)
RETRIES = 2


@dataclass(frozen=True)
class Question:
    """`pictures` are moments of the finished video, for models that can see."""

    view: View
    rules: Rules
    instruction: str
    talk: tuple[tuple[str, str], ...] = ()
    pictures: tuple[float, ...] = ()
    again: Callable[[EditPlan], View] | None = None  # the same view of a newer plan, for a team

    def message(self, images: tuple[bytes, ...] | None = None, times: tuple[float, ...] | None = None) -> Message:
        times = self.pictures if times is None else times
        return Message("user", message(self.view, self.instruction, list(self.talk), list(times)), images if images is not None else (b"",) * len(times))


@dataclass(frozen=True)
class Outcome:
    answer: AIEdit
    applied: Applied
    tokens: int


def ask(choice: Choice, question: Question, usage: Usage, progress: Callable[[str, int], None] = lambda *_: None, stopped: Callable[[], bool] = lambda: False,
        only: frozenset[str] = frozenset()) -> Outcome:  # fmt: skip
    """Waits for the answer. Raises AIError. Other edits than `only` are left out."""
    provider, shots = choice.open(), []
    if question.pictures:
        progress("Taking pictures from your edit", 0)
        shots = take(question.view.plan, question.rules.media, list(question.pictures), stopped)
    messages = [question.message(tuple(p for _, p in shots), tuple(t for t, _ in shots))]
    tokens, answer, applied = 0, None, None
    for attempt in range(RETRIES + 1):
        if stopped():
            raise AIError("stopped", "Stopped.")
        usage.check(usage.estimate(provider.id, SYSTEM, messages))
        text = "Thinking" if not attempt else "Correcting its answer"
        progress(text, 0)
        reply = provider.ask(choice.model, SYSTEM, messages, answer_schema(), lambda size, t=text: progress(t, size))
        used_in = reply.tokens_in or usage.estimate(provider.id, SYSTEM, messages)
        used_out = reply.tokens_out or len(reply.text) // 3
        usage.add(used_in, used_out)
        if reply.tokens_in:
            usage.learn(provider.id, SYSTEM, messages, reply.tokens_in)
        tokens += used_in + used_out
        progress(text, len(reply.text))
        try:
            answer = read_answer(reply.text)
            if only:
                answer = answer.model_copy(update={"edits": [edit for edit in answer.edits if edit.op in only]})
            applied = apply_edit(question.view, answer, question.rules)
            if not applied.errors:
                return Outcome(answer, applied, tokens)
            wrong = "\n".join(applied.errors)
        except WrongAnswer as e:
            answer, wrong = None, str(e)
        log.info("The answer of the AI had mistakes (try %s): %s", attempt + 1, wrong[:500])
        messages = [messages[0], Message("assistant", reply.text or "{}"), Message("user", try_again(wrong))]
    if answer is None or applied is None:
        raise AIError("answer", "The AI did not give an answer that ForgeCut can use. Try again, or choose another model in AI settings.")
    count = len(applied.errors)
    left = f"{'One edit' if count == 1 else f'{count} edits'} of the AI could not be done."
    return Outcome(answer, Applied(applied.plan, applied.errors, (*applied.skipped, left)), tokens)


class Session(QObject):
    """Runs `ask` in a thread. One at a time; a new one or `stop` makes an old answer count for nothing."""

    progressed = Signal(str, int)  # what it does, and how many letters of the answer there are
    finished = Signal(object)  # Outcome
    failed = Signal(str, str)  # kind, text

    _news = Signal(int, str, object)

    def __init__(self, usage: Usage, parent: QObject | None = None):
        super().__init__(parent)
        self.usage = usage
        self._round, self.busy = 0, False
        self._news.connect(self._arrived)

    def start(self, choice: Choice, question: Question, team: bool = False) -> None:
        self._round += 1
        self.busy = True
        threading.Thread(target=self._run, args=(self._round, choice, question, team), daemon=True, name="ai").start()

    def stop(self) -> None:
        self._round += 1
        self.busy = False

    def _run(self, this: int, choice: Choice, question: Question, team: bool) -> None:
        from .team import ask_team

        try:
            outcome = (ask_team if team else ask)(choice, question, self.usage, lambda text, size: self._tell(this, "progress", (text, size)), lambda: this != self._round)
            self._tell(this, "done", outcome)
        except AIError as e:
            self._tell(this, "failed", (e.kind, e.text))
        except Exception:
            log.exception("The AI request failed")
            self._tell(this, "failed", ("other", "Something went wrong. The log has details (Help > Open log folder)."))

    def _tell(self, this: int, what: str, value) -> None:
        if this == self._round:
            self._news.emit(this, what, value)

    def _arrived(self, this: int, what: str, value) -> None:
        if this != self._round:
            return
        if what == "progress":
            self.progressed.emit(*value)
            return
        self.busy = False
        self.finished.emit(value) if what == "done" else self.failed.emit(*value)
