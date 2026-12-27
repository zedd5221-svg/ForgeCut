"""Auto Cut with an AI: it reads what is said and removes what is boring, slow or off topic.

ForgeCut makes its own cuts first, so the AI only gets what is left. If the AI can't help, the result
is the same as without one.
"""

from collections.abc import Callable
from dataclasses import replace

from ..ai.choice import Choice
from ..ai.prompt import best_parts
from ..ai.provider import AIError
from ..ai.session import Question, ask
from ..ai.usage import Usage
from ..captions.lines import Fits
from ..plan.edits import lock
from ..plan.schema import EditPlan, MadeBy
from .edit import Options, auto_edit


def with_ai(plan: EditPlan, media: dict, found: dict, options: Options, fits: Fits, dictionary: dict[str, str], choice: Choice, usage: Usage,
            question: Callable[[EditPlan, str], Question], progress: Callable[[str, int], None], stopped: Callable[[], bool]) -> tuple[EditPlan, int, str]:  # fmt: skip
    """The edit, how many tokens it used, and why the AI could not help."""
    first = auto_edit(plan, media, found, replace(options, target=None, subtitles=False, brand=None), fits, dictionary)
    try:
        outcome = ask(choice, question(first, best_parts(options.target)), usage, progress, stopped)
    except AIError as e:
        if e.kind == "stopped":
            raise
        return auto_edit(plan, media, found, options, fits, dictionary), 0, e.text
    old = {e.id for e in first.video if e.type == "cut" and e.locked}
    chosen = [e.id for e in outcome.applied.plan.video if e.type == "cut" and e.made_by == MadeBy.AI and e.id not in old]
    held = lock(outcome.applied.plan, chosen, True)  # so the second round of our own cuts leaves them as they are
    done = auto_edit(held, media, found, replace(options, keep_manual=True), fits, dictionary)
    return lock(done, chosen, False), outcome.tokens, ""
