"""Turns the answer of the AI into a new plan. It checks every edit: what can't be done goes back to the AI
as an error, and what the user locked or did not select is left alone."""

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from ..analysis.result import Analysis
from ..auto.edit import Options as AutoOptions
from ..auto.edit import auto_edit, playing_clips
from ..auto.speech import plain
from ..captions.edits import replace_text, restyle, set_text
from ..captions.look import STYLES
from ..captions.shown import shown_captions
from ..captions.transcript import parts_to_bring_back, parts_to_remove
from ..plan import edits
from ..plan.schema import Agent, ClipSettings, EditPlan, MadeBy
from ..plan.timing import Arrangement, plays
from ..project.model import MediaItem
from .schema import AIEdit, BringBack, CutLines, CutTime, FixText, MoveLines, SetClips, SubtitleLook, Subtitles
from .view import TextLine, View

LIMITS = {"speed": (0.1, 10), "volume": (0, 4), "fade_in": (0, 60), "fade_out": (0, 60), "scale": (0.1, 10), "rotation": (-180, 180), "x": (-1, 1), "y": (-1, 1)}
HEX = re.compile(r"#[0-9A-Fa-f]{6}")
LOCKED = "you locked them or changed them by hand"
OUTSIDE = "they are outside of what you selected"


@dataclass(frozen=True)
class Rules:
    """What the edits need to know."""

    media: dict[str, MediaItem]
    found: dict[str, Analysis | None]
    fits: Callable
    fonts: frozenset[str] = frozenset()  # that are installed; empty: not checked
    dictionary: dict[str, str] = field(default_factory=dict)
    allow_locked: bool = False


@dataclass(frozen=True)
class Applied:
    plan: EditPlan
    errors: tuple[str, ...] = ()  # for the AI
    skipped: tuple[str, ...] = ()  # for the user


class _Wrong(Exception):
    pass


class _Work:
    def __init__(self, view: View, rules: Rules):
        self.view, self.rules, self.plan = view, rules, view.plan
        self.origin = {e.id: e.id for e in view.plan.video}  # the clip of the view that a clip of the new plan was a part of
        self.skipped: dict[str, int] = {}

    # Finding what the AI means

    def line(self, number: int) -> TextLine:
        found = self.view.line(number)
        if found is None:
            raise _Wrong(f"there is no line {number}. The lines are 1 to {len(self.view.lines)}")
        return found

    def places(self, first: int, last: int, words: str, on: bool) -> list[int]:
        """The numbers of words in the view."""
        a, b = self.line(first), self.line(last)
        if last < first:
            raise _Wrong(f"last ({last}) comes before first ({first})")
        if words.strip():
            if first != last:
                raise _Wrong("give the words of one line only, or leave words empty")
            wanted = [p for p in map(plain, words.split()) if p]
            said = [plain(w.text) for w in self.view.words[a.first : a.last + 1]]
            at = next((n for n in range(len(said) - len(wanted) + 1) if said[n : n + len(wanted)] == wanted), None) if wanted else None
            if at is None:
                raise _Wrong(f'line {first} does not have the words "{words}". It says: "{self.view.said(a)}"')
            chosen = list(range(a.first + at, a.first + at + len(wanted)))
        else:
            chosen = list(range(a.first, b.last + 1))
        there = [n for n in chosen if self.view.words[n].on == on]
        if not there:
            raise _Wrong(f"line {first} {'is removed already' if on else 'is not removed'}")
        return there

    def skip(self, why: str, count: int = 1) -> None:
        self.skipped[why] = self.skipped.get(why, 0) + count

    def inside(self, lines: Iterable[int] = (), clips: Iterable[int] = ()) -> bool:
        return not self.view.limited or (all(n in self.view.chosen_lines for n in lines) and all(n in self.view.chosen_clips for n in clips))

    def free(self, clip_id: str, start: float, end: float) -> bool:
        """Whether the AI may take this part out."""
        if self.rules.allow_locked:
            return True
        clip = next(e for e in self.view.plan.video if e.id == clip_id)
        if clip.locked or any(k.media_id == clip.media_id and k.start < end - 0.05 and k.end > start + 0.05 for k in self.view.plan.kept):
            return False
        return not any(l.locked and l.clip_id == clip_id and l.start < end - 0.05 and l.end > start + 0.05 for l in self.view.plan.layers)

    def now(self, clip_id: str) -> list:
        """The clips that this clip of the view is now."""
        return [e for e in self.plan.video if plays(e) and self.origin.get(e.id) == clip_id]

    def use(self, plan: EditPlan) -> None:
        old = [e for e in self.plan.video]
        for edit in plan.video:
            if edit.id not in self.origin:
                middle = (edit.start + edit.end) / 2
                home = next((o for o in old if o.media_id == edit.media_id and o.start - 0.001 <= middle <= o.end + 0.001), None)
                self.origin[edit.id] = self.origin.get(home.id, home.id) if home else edit.id
        self.plan = plan

    def mark(self, before: EditPlan, agent: Agent, reason: str = "") -> None:
        """The subtitles that are new or different were changed by the AI, not by hand."""
        old = {l.id: l for l in before.layers}
        layers = tuple(
            l if old.get(l.id) == l else l.model_copy(update={"made_by": MadeBy.AI, "agent": agent, "reason": reason, "locked": l.id in old and old[l.id].locked})
            for l in self.plan.layers
        )
        self.plan = self.plan.changed(layers=layers)

    # The edits, one kind at a time

    def cut(self, ops: list[tuple[int, CutLines | CutTime]], errors: list[str]) -> None:
        for number, op in ops:
            try:
                if self.plan.tracks.video.locked:
                    self.skip("the Video track is locked")
                    continue
                parts = self._cut_words(op) if isinstance(op, CutLines) else self._cut_time(op)
                free = [p for p in parts if self.free(*p)]
                if len(free) < len(parts):
                    self.skip(LOCKED, len(parts) - len(free))
                # A clip may be in pieces by now, because of the cuts before this one.
                now = [(e.id, max(a, e.start), min(b, e.end)) for clip_id, a, b in free for e in self.now(clip_id) if min(b, e.end) - max(a, e.start) > 0.01]
                if now:
                    self.use(edits.remove_parts(self.plan, now, op.reason.strip()[:300] or "Removed by the AI", kind=op.kind, made_by=MadeBy.AI, agent=Agent.CUTTER, locked=False))
            except _Wrong as e:
                errors.append(f"edits[{number}]: {e}")

    def _cut_words(self, op: CutLines) -> list[tuple[str, float, float]]:
        chosen = self.places(op.first, op.last, op.words, True)
        if self.view.limited:
            ok = [n for n in chosen if any(l.first <= n <= l.last and l.number in self.view.chosen_lines for l in self.view.lines[op.first - 1 : op.last])]
            if len(ok) < len(chosen):
                self.skip(OUTSIDE)
            chosen = ok
        return parts_to_remove(self.view.plan, self.view.words, chosen)

    def _cut_time(self, op: CutTime) -> list[tuple[str, float, float]]:
        length = self.view.clips[-1].until if self.view.clips else 0
        if not 0 <= op.start < op.end or op.start >= length:
            raise _Wrong(f"start and end must be between 0 and {length:.1f}, and start before end")
        parts = []
        for number, clip in enumerate(self.view.clips, 1):
            a, b = max(op.start, clip.at), min(op.end, clip.until)
            if b - a > 0.01:
                if self.inside(clips=[number]):
                    parts.append((clip.id, clip.to_source(a), clip.to_source(b)))
                else:
                    self.skip(OUTSIDE)
        return parts

    def bring_back(self, op: BringBack) -> None:
        if self.plan.tracks.video.locked:
            return self.skip("the Video track is locked")
        chosen = self.places(op.first, op.last, op.words, False)
        if not self.inside(range(op.first, op.last + 1)):
            return self.skip(OUTSIDE)
        by_id = {e.id: e for e in self.plan.video}
        parts = [p for p in parts_to_bring_back(self.view.plan, self.view.words, chosen) if p[0] in by_id]
        free = [p for p in parts if self.rules.allow_locked or not by_id[p[0]].locked]
        if len(free) < len(parts):
            self.skip(LOCKED, len(parts) - len(free))
        if free:
            kept = self.plan.kept  # that is a list of what the user wants, not the AI
            self.use(edits.bring_back(self.plan, free).changed(kept=kept))

    def clips(self, op: SetClips) -> None:
        if self.plan.tracks.video.locked:
            return self.skip("the Video track is locked")
        for number in op.clips:
            if not 1 <= number <= len(self.view.clips):
                raise _Wrong(f"there is no clip {number}. The clips are 1 to {len(self.view.clips)}")
        low, high = LIMITS[op.setting]
        if not low <= op.value <= high:
            raise _Wrong(f"{op.setting} must be between {low} and {high}")
        numbers = op.clips or sorted(self.view.chosen_clips) or range(1, len(self.view.clips) + 1)
        for number in numbers:
            clip = self.view.clips[number - 1]
            if not self.inside(clips=[number]):
                self.skip(OUTSIDE)
            elif not self.rules.allow_locked and (clip.edit.locked or (clip.edit.made_by == MadeBy.MANUAL and clip.settings != ClipSettings())):
                self.skip(LOCKED)
            else:
                agent = Agent.SOUND if op.setting in ("volume", "fade_in", "fade_out") else Agent.EFFECTS
                self.use(edits.set_clips(self.plan, [e.id for e in self.now(clip.id)], {op.setting: op.value}, made_by=MadeBy.AI, agent=agent))

    def move(self, op: MoveLines) -> None:
        if self.plan.tracks.video.locked:
            return self.skip("the Video track is locked")
        a, b, target = self.line(op.first), self.line(op.last), self.line(op.before) if op.before else None
        if op.last < op.first or (target and op.first <= op.before <= op.last):
            raise _Wrong("a line can't be moved into itself")
        if not (a.on and b.on and (target is None or target.on)):
            raise _Wrong("only lines that play can be moved, and only before a line that plays")
        if not self.inside(range(op.first, op.last + 1)):
            return self.skip(OUTSIDE)
        owners = {self.view.words[n].edit_id for n in range(a.first, b.last + 1)}
        if not self.rules.allow_locked and any(e.id in owners and e.locked for e in self.view.plan.video):
            return self.skip(LOCKED)
        start, end = self._edge(range(a.first, b.last + 1), False), self._edge(range(b.last, a.first - 1, -1), True)
        goal = self._edge(range(target.first, target.last + 1), False) if target else None
        order = [e.id for e in self.plan.video if plays(e)]
        if start not in order or end not in order or order.index(end) < order.index(start) or (goal and goal not in order):
            raise _Wrong("these lines are not next to each other any more")
        moving = order[order.index(start) : order.index(end) + 1]
        if goal in moving:
            raise _Wrong("a line can't be moved into itself")
        rest = [i for i in order if i not in moving]
        plan = edits.move(self.plan, moving, rest.index(goal) if goal else len(rest))
        maker = {"made_by": MadeBy.AI, "agent": Agent.CUTTER, "reason": op.reason.strip()[:300] or "Moved by the AI"}
        self.use(plan.changed(video=tuple(e.model_copy(update=maker) if e.id in moving and e.type == "clip" and not e.locked else e for e in plan.video)))

    def _edge(self, places: Iterable[int], after: bool) -> str | None:
        """Splits the video before (or after) the first of these words that still plays. The id of the clip that has it now."""
        words = self.view.words
        there = lambda w: any(e.start <= (w.start + w.end) / 2 <= e.end for e in self.now(w.edit_id))  # noqa: E731
        word = next((n for n in places if there(words[n])), None)
        if word is None:
            return None
        this = words[word]
        other = words[word + 1] if after and word + 1 < len(words) else words[word - 1] if not after and word else None
        middle = (this.start + this.end) / 2
        home = next((e for e in self.now(this.edit_id) if e.start <= middle <= e.end), None)
        if other and other.edit_id == this.edit_id:
            at = (this.end + other.start) / 2 if after else (other.end + this.start) / 2
            if home.start < at < home.end:
                self.use(edits.split(self.plan, home.id, at))
                home = next((e for e in self.now(this.edit_id) if e.start <= middle <= e.end), home)
        return home.id

    def text(self, op: FixText) -> None:
        if self.plan.tracks.subtitles.locked:
            return self.skip("the Subtitles track is locked")
        old = [p for p in map(plain, op.old.split()) if p]
        if not old or not op.new.strip():
            raise _Wrong("old and new must both have words")
        before = self.plan
        if op.line == 0:
            plan, count = replace_text(self.plan, op.old.strip(), op.new.strip())
            if not count:
                raise _Wrong(f'no subtitle has the words "{op.old}"')
            if self.view.limited:
                return self.skip(OUTSIDE)
            if not self.rules.allow_locked:
                locked = {l.id: l for l in before.layers if l.locked}
                plan = plan.changed(layers=tuple(locked.get(l.id, l) for l in plan.layers))
            self.plan = plan
            return self.mark(before, Agent.SUBTITLE, "Corrected the text")
        line = self.line(op.line)
        if not self.inside([op.line]):
            return self.skip(OUTSIDE)
        words = self.view.words[line.first : line.last + 1]
        by_id = {l.id: l for l in self.plan.layers}
        for shown in shown_captions(Arrangement(self.plan)):
            owners = [by_id[i] for i in shown.ids]
            if not any(self.origin.get(o.clip_id) == line.edit_id and o.start < words[-1].end + 0.3 and o.end > words[0].start - 0.3 for o in owners):
                continue
            texts = [w.text for w in shown.words]
            said = [plain(t) for t in texts]
            at = next((n for n in range(len(said) - len(old) + 1) if said[n : n + len(old)] == old), None)
            if at is None:
                continue
            if any(o.locked for o in owners) and not self.rules.allow_locked:
                return self.skip(LOCKED)
            self.plan = set_text(self.plan, shown.ids, " ".join([*texts[:at], *op.new.split(), *texts[at + len(old) :]]))
            return self.mark(before, Agent.SUBTITLE, "Corrected the text")
        raise _Wrong(f'the subtitles of line {op.line} do not have the words "{op.old}"' + ("" if shown_captions(Arrangement(self.plan)) else ". There are no subtitles; turn them on first"))

    def subtitles(self, op: Subtitles) -> None:
        if self.plan.tracks.subtitles.locked:
            return self.skip("the Subtitles track is locked")
        if self.view.limited:
            return self.skip(OUTSIDE)
        before = self.plan
        if op.show == "off":
            left = tuple(l for l in self.plan.layers if l.type != "caption" or (l.locked and not self.rules.allow_locked))
            if any(l.type == "caption" for l in left):
                self.skip(LOCKED, sum(l.type == "caption" for l in left))
            self.plan = self.plan.changed(layers=left)
            return
        found = {m: a for m, a in self.rules.found.items() if a}
        if not any(a.transcript and a.transcript.words for a in found.values()):
            raise _Wrong("there is no speech to make subtitles from")
        style = next((l.settings.style for l in before.layers if l.type == "caption"), "highlight")
        self.plan = auto_edit(self.plan, self.rules.media, found, AutoOptions(cut=False, subtitles=True, style=style), self.rules.fits, self.rules.dictionary)
        self.mark(before, Agent.SUBTITLE)

    def look(self, op: SubtitleLook) -> None:
        if self.plan.tracks.subtitles.locked:
            return self.skip("the Subtitles track is locked")
        captions = [l for l in self.plan.layers if l.type == "caption"]
        if not captions:
            raise _Wrong("there are no subtitles; turn them on first")
        value = self._look_value(op)
        numbers, ids = op.lines or sorted(self.view.chosen_lines if self.view.limited else ()), None
        if numbers or self.view.limited:
            ids = set()
            for number in numbers:
                line = self.line(number)
                if not self.inside([number]):
                    self.skip(OUTSIDE)
                    continue
                a, b = self.view.words[line.first].start, self.view.words[line.last].end
                ids |= {l.id for l in captions if self.origin.get(l.clip_id) == line.edit_id and l.start < b - 0.05 and l.end > a + 0.05}
            if not ids:
                return
        touched = [l for l in captions if ids is None or l.id in ids]
        if not self.rules.allow_locked and (locked := sum(l.locked for l in touched)):
            self.skip(LOCKED, locked)
        before = self.plan
        self.plan = restyle(self.plan, {op.setting: value}, self.view.shape, self.rules.fits, ids, spare_locked=not self.rules.allow_locked)
        self.mark(before, Agent.SUBTITLE, "Changed the look")

    def _look_value(self, op: SubtitleLook):
        value = op.value.strip()
        if op.setting == "style":
            if value not in {s.id for s in STYLES}:
                raise _Wrong(f"style must be one of {', '.join(s.id for s in STYLES)}")
            return value
        if op.setting == "font":
            known = {f.lower(): f for f in self.rules.fonts}
            if known and value.lower() not in known:
                raise _Wrong(f'the font "{value}" is not installed. Use a common Windows font, like Arial, Impact, Georgia or Segoe UI')
            return known.get(value.lower(), value)
        if op.setting in ("color", "highlight", "outline"):
            if not HEX.fullmatch(value):
                raise _Wrong(f"{op.setting} must look like #FFD24A")
            return value.upper()
        try:
            number = float(value)
        except ValueError:
            raise _Wrong(f"{op.setting} must be a number") from None
        low, high = (0.015, 0.3) if op.setting == "size" else (0, 1)
        if not low <= number <= high:
            raise _Wrong(f"{op.setting} must be between {low} and {high}")
        return number


ORDER = (SetClips, BringBack, MoveLines, Subtitles, SubtitleLook, FixText)  # after the cuts


def apply_edit(view: View, answer: AIEdit, rules: Rules) -> Applied:
    """The plan of the view with these edits. The original plan is not changed. Edits that are wrong are left out."""
    work, errors = _Work(view, rules), []
    numbered = list(enumerate(answer.edits))
    work.cut([(n, op) for n, op in numbered if isinstance(op, (CutLines, CutTime))], errors)
    if not playing_clips(work.plan) and view.clips:
        return Applied(view.plan, ("these edits remove the whole video. Keep the most important parts",))
    does = {SetClips: work.clips, BringBack: work.bring_back, MoveLines: work.move, Subtitles: work.subtitles, SubtitleLook: work.look, FixText: work.text}
    for kind in ORDER:
        for number, op in numbered:
            if isinstance(op, kind):
                try:
                    does[kind](op)
                except _Wrong as e:
                    errors.append(f"edits[{number}]: {e}")
    skipped = tuple(f"{'One thing was' if count == 1 else f'{count} things were'} left alone, because {why if count > 1 else _one(why)}." for why, count in work.skipped.items())
    return Applied(work.plan, tuple(errors), skipped)


def _one(why: str) -> str:
    return {LOCKED: "you locked it or changed it by hand", OUTSIDE: "it is outside of what you selected"}.get(why, why)
