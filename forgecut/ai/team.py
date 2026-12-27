"""Team mode: every agent asks the AI itself, one after another, and only for its own part. Each of them
sees the edit as the one before left it. That gives more detail, and uses more tokens."""

import logging
from collections.abc import Callable
from dataclasses import dataclass, replace

from ..plan.schema import Agent
from .apply import Applied
from .choice import Choice
from .provider import AIError
from .schema import AIEdit
from .session import Outcome, Question, ask
from .usage import Usage

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Role:
    agent: Agent
    name: str
    ops: frozenset[str]
    task: str


TEAM = (
    Role(Agent.CUTTER, "Cutter", frozenset({"cut", "cut_time", "bring_back", "move", "clip"}), "what is said and shown, in which order, and the speed, place and volume of clips"),
    Role(Agent.EFFECTS, "Effects agent", frozenset({"zoom", "transition", "effect", "draw", "camera", "graphic", "overlay", "shape", "effects"}), "the zooms, the transitions, the video effects, the shapes that are drawn, the camera, the paper graphics, the pictures over the video, and the shape of the video"),
    Role(Agent.COLOR, "Color agent", frozenset({"colors", "effects"}), "the colors of the picture, and the black bars"),
    Role(Agent.SOUND, "Sound agent", frozenset({"music", "sound_effect", "clean_sound", "effects"}), "the music, the sound effects and the sound cleanup"),
    Role(Agent.SUBTITLE, "Subtitle agent", frozenset({"subtitles", "look", "fix_text"}), "the subtitles: whether they are there, their text and how they look"),
)


def told(question: Question, role: Role) -> Question:
    """The same instruction, for one agent."""
    ops = ", ".join(f'"{op}"' for op in sorted(role.ops))
    text = (
        f"{question.instruction}\n\nYou work in a team, and you are the {role.name}. Do only your own part of this instruction: {role.task}. Use only {ops}. "
        "The others do the rest. When there is nothing for you to do, give no edits and leave \"say\" empty."
    )
    return replace(question, instruction=text)


def ask_team(choice: Choice, question: Question, usage: Usage, progress: Callable[[str, int], None] = lambda *_: None, stopped: Callable[[], bool] = lambda: False) -> Outcome:
    """Like `ask`, with one request for every agent. Raises AIError when nothing could be done."""
    tokens, now = 0, question
    says, edits, skipped, sounds = [], [], [], {}
    applied: Applied | None = None
    for number, role in enumerate(TEAM):
        if applied is not None:
            view = question.again(applied.plan)
            if question.view.limited and not view.limited:
                break  # nothing is left of what the user selected
            now = replace(question, view=view)
        try:
            one = ask(choice, told(now, role), usage, lambda text, size, r=role: progress(f"{r.name}: {text[0].lower()}{text[1:]}", size), stopped, role.ops)
        except AIError as e:
            if e.kind == "stopped" or applied is None:
                raise
            log.info("The %s could not answer: %s", role.name, e.kind)
            skipped.append(f"The {role.name} could not do its part. {e.text}")
            break
        tokens += one.tokens
        applied = one.applied
        skipped += one.applied.skipped
        sounds |= {item.id: item for item in one.applied.sounds}
        edits += one.answer.edits
        if one.answer.say.strip() and (one.answer.edits or number == 0):
            says.append(one.answer.say.strip())
    return Outcome(AIEdit(say=" ".join(says), edits=edits), Applied(applied.plan, applied.errors, tuple(skipped), tuple(sounds.values())), tokens)
