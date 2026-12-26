"""What the chat, Auto Edit and the settings need to know to use the AI."""

from collections.abc import Callable, Iterable
from pathlib import Path

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QFontDatabase

from ..ai.apply import Rules
from ..ai.choice import Choice, load_choice
from ..ai.pictures import moments
from ..ai.prompt import SYSTEM
from ..ai.session import Question
from ..ai.team import TEAM, told
from ..ai.usage import Usage
from ..ai.view import View, make_view
from ..auto.folders import LONGEST_EFFECT, SHORTEST_SONG, OwnFiles
from ..auto.overlays import over_items
from ..captions.layout import fits
from ..core.settings import Settings
from ..plan.schema import EditPlan
from ..project.editor import Editor
from ..project.model import MediaItem


class Assistant(QObject):
    changed = Signal()  # another AI, another limit, or more tokens used

    def __init__(self, settings: Settings, editor: Editor, media: Callable[[], dict[str, MediaItem]], words: Callable[[str], list], found: Callable, parent: QObject | None = None):
        """`words` gives the spoken words of a media file, `found` its analysis."""
        super().__init__(parent)
        self.settings, self.usage = settings, Usage(settings)
        self._editor, self.media, self._words, self._found = editor, media, words, found
        self.choice: Choice | None = None
        self.refresh()

    def refresh(self) -> None:
        self.choice = load_choice(self.settings)
        self.changed.emit()

    @property
    def project_tokens(self) -> int:
        return self._editor.project.extra.get("tokens", 0)

    def count(self, tokens: int) -> None:
        self._editor.remember("tokens", self.project_tokens + tokens)
        self.changed.emit()

    def view(self, plan: EditPlan, chosen: Iterable[str] = ()) -> View:
        have = [item.duration for item in self.media().values() if item.kind == "audio"]
        songs, sounds = any(long >= SHORTEST_SONG for long in have) or self._folder("music_folder"), any(long <= LONGEST_EFFECT for long in have) or self._folder("sounds_folder")
        return make_view(plan, self.media(), self._words, {m: self._found(m) for m in plan.media_ids()}, chosen, bool(songs), bool(sounds))

    def _folder(self, name: str) -> Path | None:
        folder = self.settings.get(name, "")
        return Path(folder) if folder and Path(folder).is_dir() else None

    def rules(self, plan: EditPlan, allow_locked: bool = False) -> Rules:
        media = self.media()
        pictures = self._folder("pictures_folder") if self.settings.get("auto_edit", {}).get("pictures") else None
        own = OwnFiles(list(media.values()), self._folder("music_folder"), self._folder("sounds_folder"), self.settings.get("last_song", ""), pictures, over_items(media.values(), plan))
        return Rules(media, {m: self._found(m) for m in plan.media_ids()}, fits, frozenset(QFontDatabase.families()), self.settings.get("dictionary", {}), allow_locked, own.song, own.effect, own.picture)

    def sees(self) -> bool:
        """Whether the chosen model may be able to look at pictures."""
        return bool(self.choice and self.choice.model.images is not False)

    def question(self, plan: EditPlan, text: str, chosen: Iterable[str] = (), talk: tuple = (), allow_locked: bool = False, pictures: bool = False) -> Question:
        times = tuple(moments(plan)) if pictures and self.sees() and any(m.kind == "video" for m in self.media().values()) else ()
        chosen = tuple(chosen)
        return Question(self.view(plan, chosen), self.rules(plan, allow_locked), text, talk, times, lambda newer: self.view(newer, chosen))

    def estimate(self, question: Question) -> int:
        """About how many tokens this sends. A team sends the edit once for every agent."""
        name, asked = self.choice.provider.id if self.choice else "", [told(question, role) for role in TEAM] if self.team else [question]
        return sum(self.usage.estimate(name, SYSTEM, [one.message()]) for one in asked)

    @property
    def team(self) -> bool:
        """Every agent asks the AI itself. Without it, one request makes the whole plan."""
        return self.settings.get("ai_team", False)

    def set_team(self, on: bool) -> None:
        self.settings.set("ai_team", on)
        self.changed.emit()
