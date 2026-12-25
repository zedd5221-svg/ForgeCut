"""One queue for all agents, so two of them never change the same item at once.

The steps are in an order that is known to work. A step may start early when everything before it that
touches the same items is done. That way the result is always the same as doing them one by one.
"""

from ..plan.schema import Agent
from .steps import Claim, Step, conflict, touches

ORDER = tuple(Agent)


class Queue:
    def __init__(self, steps: list[Step]):
        self.steps = steps
        self.open = list(range(len(steps)))  # not finished
        self.busy: dict[Agent, int] = {}
        self.taken: list[Claim] = []  # what the user changed; agents leave it alone
        self._waits_for = [[a for a in range(b) if conflict(steps[a], steps[b])] for b in range(len(steps))]

    def next_of(self, agent: Agent) -> int | None:
        return next((n for n in self.open if self.steps[n].agent == agent), None)

    def blocked_by(self, number: int) -> Agent | None:
        """The agent that must finish something first."""
        open_ = set(self.open)
        return next((self.steps[n].agent for n in self._waits_for[number] if n in open_), None)

    def take(self, agent: Agent) -> int | None:
        """The next step for this agent, when it may start now."""
        number = self.next_of(agent)
        if number is None or agent in self.busy or self.blocked_by(number) is not None:
            return None
        self.busy[agent] = number
        return number

    def finish(self, number: int) -> None:
        self.open.remove(number)
        self.busy = {agent: n for agent, n in self.busy.items() if n != number}

    def is_taken(self, step: Step) -> bool:
        return bool(self.taken) and touches(step.writes, self.taken)
