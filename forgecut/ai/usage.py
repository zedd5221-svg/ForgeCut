"""How many tokens were used, and the limit for every month."""

import json
import threading
from datetime import date

from ..core.settings import Settings
from .provider import AIError, Message
from .schema import answer_schema

LIMIT = 1_000_000
WARN = 0.8
PICTURE = 300  # tokens for a small picture, about the same everywhere
LETTERS = 3.5  # in a token, until we know it better


class Usage:
    def __init__(self, settings: Settings):
        self._settings, self._lock = settings, threading.Lock()

    @property
    def limit(self) -> int:
        """0 is no limit."""
        return self._settings.get("ai_limit", LIMIT)

    def set_limit(self, tokens: int) -> None:
        self._settings.set("ai_limit", max(0, int(tokens)))

    @property
    def used(self) -> int:
        """This month, everything together."""
        return sum(self._settings.get("ai_used", {}).get(_month(), (0, 0)))

    def add(self, tokens_in: int, tokens_out: int) -> None:
        with self._lock:
            months = self._settings.get("ai_used", {})
            before = months.get(_month(), (0, 0))
            months[_month()] = [before[0] + tokens_in, before[1] + tokens_out]
            self._settings.set("ai_used", {m: months[m] for m in sorted(months)[-24:]})

    @property
    def share(self) -> float:
        return self.used / self.limit if self.limit else 0.0

    @property
    def warning(self) -> str:
        if self.limit and self.share >= 1:
            return "You reached your AI limit for this month. Raise it in AI settings to go on."
        if self.share >= WARN:
            return f"You used {self.share:.0%} of your AI limit for this month."
        return ""

    def check(self, tokens: int = 0) -> None:
        """Before every request. `tokens` is about what it will use."""
        if self.limit and self.used + tokens > self.limit:
            left = max(0, self.limit - self.used)
            raise AIError("limit", self.warning if not left else f"This needs about {tokens:,} tokens, but only {left:,} are left of your limit for this month. You can raise it in AI settings.")

    # Guessing

    def estimate(self, provider: str, system: str, messages: list[Message]) -> int:
        """About how many tokens a request sends."""
        letters, pictures = _size(system, messages)
        return round(letters / self._letters(provider)) + pictures * PICTURE

    def learn(self, provider: str, system: str, messages: list[Message], tokens: int) -> None:
        """Every service counts in its own way, so the next guess is better."""
        letters, pictures = _size(system, messages)
        real = tokens - pictures * PICTURE
        if real > 200:
            with self._lock:
                known = self._settings.get("ai_letters", {})
                known[provider] = round(0.5 * self._letters(provider) + 0.5 * min(6.0, max(1.5, letters / real)), 3)
                self._settings.set("ai_letters", known)

    def _letters(self, provider: str) -> float:
        return self._settings.get("ai_letters", {}).get(provider, LETTERS)


def _size(system: str, messages: list[Message]) -> tuple[int, int]:
    form = len(json.dumps(answer_schema(), separators=(",", ":")))
    return len(system) + form + sum(len(m.text) for m in messages), sum(len(m.images) for m in messages)


def _month() -> str:
    return date.today().strftime("%Y-%m")
