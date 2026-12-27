"""Turns the answer of the AI into a new plan. It checks every edit: what can't be done goes back to the AI
as an error, and what the user locked or did not select is left alone."""

import re
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from ..analysis.result import Analysis
from ..auto.edit import Options as AutoOptions
from ..auto.edit import auto_edit, playing_clips
from ..auto.effects import Song, add_music, focus
from ..auto.graphics import one_more
from ..auto.overlays import one_more as one_overlay
from ..auto.reframe import shaped
from ..auto.speech import plain
from ..captions.edits import replace_text, restyle, set_text
from ..captions.look import STYLES
from ..captions.shown import shown_captions
from ..captions.transcript import parts_to_bring_back, parts_to_remove
from ..plan import edits
from ..plan.describe import LOOKS
from ..fx import KINDS as EFFECTS
from ..fx.kinds import DRAWN, POINTS
from ..fx.shapes import OPEN
from ..plan.cameras import camera
from ..plan.effects import camera_at, color_of, effect_at, set_cleanup, set_color, set_layers, sound_at, transition_at, transition_of, with_length, zoom_at
from ..plan.schema import TRACK_OF, Agent, ClipSettings, EditPlan, MadeBy
from ..plan.timing import Arrangement, Placed, format_of, plays, span
from ..project.model import MediaItem
from .schema import (
    AddCamera, AddEffect, AddGraphic, AddMusic, AddOverlay, AddShape, AddSoundEffect, AddTransition, AddZoom, AIEdit, BringBack, ChangeEffects, CleanSound, CutLines, CutTime, FixText, MoveLines, SetClips, SetColors, SetShape,
    SubtitleLook, Subtitles,
)  # fmt: skip
from .view import TextLine, View

LIMITS = {"speed": (0.1, 10), "volume": (0, 4), "fade_in": (0, 60), "fade_out": (0, 60), "scale": (0.1, 10), "rotation": (-180, 180), "x": (-1, 1), "y": (-1, 1)}
HEX = re.compile(r"#[0-9A-Fa-f]{6}")
LOCKED = "you locked them or changed them by hand"
TRACK_NAMES = {"effects": "Zooms", "fx": "Effects", "room": "Camera"}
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
    song: Callable[[float], MediaItem | None] = lambda _: None  # music for a video of this length, from the user's own files
    effect: Callable[[str], MediaItem | None] = lambda _: None  # a sound effect of this kind
    picture: Callable[[str], MediaItem | None] = lambda _: None  # a picture or a clip of this thing


@dataclass(frozen=True)
class Applied:
    plan: EditPlan
    errors: tuple[str, ...] = ()  # for the AI
    skipped: tuple[str, ...] = ()  # for the user
    sounds: tuple[MediaItem, ...] = ()  # files it uses that may not be in the project yet


class _Wrong(Exception):
    pass


class _Work:
    def __init__(self, view: View, rules: Rules):
        self.view, self.rules, self.plan = view, rules, view.plan
        self.origin = {e.id: e.id for e in view.plan.video}  # the clip of the view that a clip of the new plan was a part of
        self.skipped: dict[str, int] = {}
        self.sounds: dict[str, MediaItem] = {}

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

    # Zooms and sounds

    def _moment(self, op: AddZoom | AddSoundEffect) -> tuple[Placed, float, float] | None:
        """The clip that has it now, and its start and end in the finished video as it is now. None when that is not for the AI."""
        if op.line:
            places = self.places(op.line, op.line, op.words, True)
            if not self.inside([op.line]):
                return self.skip(OUTSIDE)
            first, last = self.view.words[places[0]], self.view.words[places[-1]]
            clip_id, start, end = first.edit_id, first.start, last.end
        else:
            number = next((n for n, c in enumerate(self.view.clips, 1) if c.at <= op.start < c.until), None)
            if number is None:
                raise _Wrong(f"start must be between 0 and {self.view.clips[-1].until if self.view.clips else 0:.1f}")
            if not self.inside(clips=[number]):
                return self.skip(OUTSIDE)
            clip = self.view.clips[number - 1]
            clip_id, start = clip.id, clip.to_source(op.start)
            end = start
        order = Arrangement(self.plan)
        home = next((e for e in self.now(clip_id) if e.start - 0.05 <= start < e.end - 0.05), None)
        if home is None:
            raise _Wrong("this part does not play any more after your other edits")
        clip = order.clip(home.id)
        return clip, clip.to_out(max(start, home.start)), clip.to_out(min(end, home.end))

    def zoom(self, op: AddZoom) -> None:
        if self.plan.tracks.effects.locked:
            return self.skip("the Zooms track is locked")
        if not 1.02 <= op.strength <= 4:
            raise _Wrong("strength must be between 1.02 and 4")
        there = self._moment(op)
        if there is None:
            return
        clip, start, end = there
        x, y = focus(self.plan, clip, clip.to_source(start), self.rules.media, self.rules.found, format_of(self.plan, self.rules.media.get))
        settings = {"style": op.style, "strength": op.strength, "focus_x": x, "focus_y": y}
        before, long = 0.1, (max(end - start + 0.4, 0.9) if op.line and op.words.strip() else max(end - start, 1.6))
        made = zoom_at(self.plan, max(clip.at, start - before), min(long, 8.0), settings, made_by=MadeBy.AI, agent=Agent.EFFECTS, reason=op.reason.strip()[:300], locked=False)
        if made is None:
            return self.skip("there is a zoom there already")
        self.plan = made[0]

    def transition(self, op: AddTransition) -> None:
        if self.plan.tracks.transitions.locked:
            return self.skip("the Transitions track is locked")
        if not 0 <= op.clip <= len(self.view.clips) or not self.view.clips:
            raise _Wrong(f"there is no clip {op.clip}. The clips are 1 to {len(self.view.clips)}, and 0 is the end")
        if not 0.1 <= op.seconds <= 5:
            raise _Wrong("seconds must be between 0.1 and 5")
        if not self.inside(clips=[op.clip or len(self.view.clips)]):
            return self.skip(OUTSIDE)
        if op.clip:
            home, at = next(iter(self.now(self.view.clips[op.clip - 1].id)), None), "start"
            if home is None:
                raise _Wrong(f"clip {op.clip} does not play any more after your other edits")
        else:
            home, at = Arrangement(self.plan).clips[-1], "end"
        old = transition_of(self.plan, home.id, at)
        if old and old.locked and not self.rules.allow_locked:
            return self.skip(LOCKED)
        maker = {"made_by": MadeBy.AI, "agent": Agent.EFFECTS, "reason": op.reason.strip()[:300], "locked": False}
        plan, made = transition_at(self.plan, home.id, op.kind, at, op.seconds, **maker)
        self.plan = with_length(plan, [made], op.seconds, **maker)

    def effect(self, op: AddEffect) -> None:
        if self.plan.tracks.fx.locked:
            return self.skip("the Effects track is locked")
        if not 0 <= op.strength <= 1:
            raise _Wrong("strength must be between 0 and 1")
        if op.seconds and not 0.2 <= op.seconds <= 600:
            raise _Wrong("seconds must be between 0.2 and 600, or 0 for the whole video")
        knobs, drawn = EFFECTS[op.kind].knobs, EFFECTS[op.kind].group in DRAWN
        lines = [line for part in op.text.replace("\\n", "\n").split("\n") if (line := " ".join(part.split()))]
        text = ("\n" if drawn else " ").join(lines)
        if "text" in knobs and not (0 < len(text) <= (300 if drawn else 60) and len(lines) <= 12):
            raise _Wrong(f"{op.kind} needs a text of {'1 to 12 lines, with at most 300' if drawn else '1 to 60'} letters")
        settings = ({"strength": op.strength} if "strength" in knobs else {}) | ({"text": text} if "text" in knobs else {})
        maker = {"made_by": MadeBy.AI, "agent": Agent.EFFECTS, "reason": op.reason.strip()[:300], "locked": False}
        same = [l for l in self.plan.layers if l.type == "effect" and l.enabled and l.settings.kind == op.kind]
        if not op.seconds:
            if self.view.limited:
                return self.skip(OUTSIDE)
            if any(l.clip_id is None for l in same):
                return self.skip("this effect is over the whole video already")
            self.plan = effect_at(self.plan, 0, op.kind, settings=settings, whole=True, **maker)[0]
            return
        there = self._moment(op)
        if there is None:
            return
        clip, at, _ = there
        order = Arrangement(self.plan)
        if any((s := span(l, order)) and s[0] < at + op.seconds - 0.05 and at < s[1] - 0.05 for l in same):
            return self.skip("the same effect is there already")
        if {"x", "y"} <= knobs.keys() and (not drawn or op.kind in POINTS):
            settings |= dict(zip(("x", "y"), focus(self.plan, clip, clip.to_source(at), self.rules.media, self.rules.found, format_of(self.plan, self.rules.media.get))))
        self.plan = effect_at(self.plan, at, op.kind, op.seconds, settings, **maker)[0]

    def draw(self, op: AddShape) -> None:
        if self.plan.tracks.fx.locked:
            return self.skip("the Effects track is locked")
        for name, value, low, high in (("x", op.x, 0, 1), ("y", op.y, 0, 1), ("width", op.width, 0.02, 3), ("height", op.height, 0.02, 3), ("turn", op.turn, -360, 360), ("seconds", op.seconds, 0.3, 60)):
            if not low <= value <= high:
                raise _Wrong(f"{name} must be between {low} and {high}")
        if not HEX.fullmatch(op.color):
            raise _Wrong("color must be like #FF8800")
        there = self._moment(op)
        if there is None:
            return
        only_line = op.look == "line" or op.shape in OPEN
        settings = {
            "shape": op.shape, "skin": "none" if only_line else "color", "color": op.color, "color3": op.color if only_line else "#FFFFFF", "border": 0.018 if only_line or op.look == "both" else 0.0,
            "move_x": round(op.x - 0.5, 4), "move_y": round(op.y - 0.5, 4), "wide": op.width, "high": op.height, "angle": op.turn, "way": op.way,
        }  # fmt: skip
        maker = {"made_by": MadeBy.AI, "agent": Agent.EFFECTS, "reason": op.reason.strip()[:300], "locked": False}
        self.plan = effect_at(self.plan, there[1], "shape", op.seconds, settings, **maker)[0]

    def graphic(self, op: AddGraphic) -> None:
        if self.plan.tracks.graphics.locked:
            return self.skip("the Graphics track is locked")
        if not 1 <= op.seconds <= 20:
            raise _Wrong("seconds must be between 1 and 20")
        texts = [" ".join(t.split()) for t in op.texts if t.strip()]
        if any(len(t) > 60 for t in texts):
            raise _Wrong("a text must have at most 60 letters")
        if not (2 <= len(texts) <= 6 if op.kind == "list" else len(texts) <= 1):
            raise _Wrong("a list needs 2 to 6 texts, and the other kinds one text or none")
        there = self._moment(op)
        if there is None:
            return
        order, at = Arrangement(self.plan), there[1]
        if any(l.type == "graphic" and l.enabled and (s := span(l, order)) and s[0] < min(at + op.seconds, order.length) - 0.05 and at < s[1] - 0.05 for l in self.plan.layers):
            return self.skip("there is a graphic there already")
        found = {m: f for m, f in self.rules.found.items() if f}
        maker = {"made_by": MadeBy.AI, "agent": Agent.EFFECTS, "reason": op.reason.strip()[:300], "locked": False}
        made = one_more(self.plan, self.rules.media, found, format_of(self.plan, self.rules.media.get), at, op.seconds, op.kind, texts, **maker)
        self.plan = made[0] if made else self.plan

    def camera(self, op: AddCamera) -> None:
        if self.plan.tracks.room.locked:
            return self.skip("the Camera track is locked")
        if not 0 <= op.strength <= 1:
            raise _Wrong("strength must be between 0 and 1")
        if op.seconds and not 0.3 <= op.seconds <= 600:
            raise _Wrong("seconds must be between 0.3 and 600, or 0 for the whole video")
        maker = {"made_by": MadeBy.AI, "agent": Agent.EFFECTS, "reason": op.reason.strip()[:300], "locked": False}
        order, much = Arrangement(self.plan), max(0.1, 2 * op.strength)
        cameras = [s for l in self.plan.layers if l.type == "camera" and l.enabled and (s := span(l, order))]
        if not op.seconds:
            if self.view.limited:
                return self.skip(OUTSIDE)
            if cameras:
                return self.skip("there is a camera already")
            self.plan = camera_at(self.plan, 0, settings=camera(op.move, order.length, much).model_dump(), whole=True, **maker)[0]
            return
        there = self._moment(op)
        if there is None:
            return
        at, long = there[1], min(op.seconds, order.length - there[1])
        if any(s[0] < at + long - 0.05 and at < s[1] - 0.05 for s in cameras):
            return self.skip("there is a camera there already")
        self.plan = camera_at(self.plan, at, op.seconds, camera(op.move, long, much).model_dump(), **maker)[0]

    def overlay(self, op: AddOverlay) -> None:
        if self.plan.tracks.overlays.locked:
            return self.skip("the Overlays track is locked")
        shows = " ".join(op.shows.split())
        if not 0.5 <= op.seconds <= 20:
            raise _Wrong("seconds must be between 0.5 and 20")
        if not shows or len(shows) > 60:
            raise _Wrong("shows must have 1 to 60 letters")
        there = self._moment(op)
        if there is None:
            return
        order, at = Arrangement(self.plan), there[1]
        if any(l.type == "overlay" and l.enabled and (s := span(l, order)) and s[0] < min(at + op.seconds, order.length) - 0.05 and at < s[1] - 0.05 for l in self.plan.layers):
            return self.skip("there is an overlay there already")
        found, item = {m: f for m, f in self.rules.found.items() if f}, self.rules.picture(shows)
        long = min(op.seconds, max(0.5, item.duration)) if item and item.kind == "video" else op.seconds
        maker = {"made_by": MadeBy.AI, "agent": Agent.EFFECTS, "reason": op.reason.strip()[:300], "locked": False}
        media = self.rules.media | self.sounds
        made = one_overlay(self.plan, media, found, format_of(self.plan, media.get), at, long, shows[:1].upper() + shows[1:], "", item, "" if op.look == "same" else op.look, **maker)
        if made:
            self.plan = made[0]
            if item:
                self.sounds[item.id] = item

    def colors(self, op: SetColors) -> None:
        if self.plan.tracks.look.locked:
            return self.skip("the Look track is locked")
        for number in op.clips:
            if not 1 <= number <= len(self.view.clips):
                raise _Wrong(f"there is no clip {number}. The clips are 1 to {len(self.view.clips)}")
        value = self._color_value(op)
        numbers = op.clips or sorted(self.view.chosen_clips)
        if self.view.limited and not numbers:
            return self.skip(OUTSIDE)
        ids: list[str | None] = []
        for number in numbers:
            if self.inside(clips=[number]):
                ids += [e.id for e in self.now(self.view.clips[number - 1].id)]
            else:
                self.skip(OUTSIDE)
        for clip_id in ids if numbers else [None]:
            now = color_of(self.plan, clip_id)
            if now and now.locked and not self.rules.allow_locked:
                self.skip(LOCKED)
                continue
            self.plan, made = set_color(self.plan, value, clip_id, made_by=MadeBy.AI, agent=Agent.COLOR, locked=bool(now and now.locked))
            self.plan = self.plan.changed(layers=tuple(l.model_copy(update={"enabled": True}) if l.id == made else l for l in self.plan.layers))

    def _color_value(self, op: SetColors) -> dict:
        text = op.value.strip()
        if op.setting == "look":
            looks = [look for look in LOOKS if look != "custom"]
            if text not in looks:
                raise _Wrong(f"look must be one of {', '.join(looks)}")
            return {"look": text, "lut": ""}
        low = 0 if op.setting in ("intensity", "vignette", "grain") else -1
        try:
            number = float(text)
        except ValueError:
            raise _Wrong(f"{op.setting} must be a number") from None
        if not low <= number <= 1:
            raise _Wrong(f"{op.setting} must be between {low} and 1")
        return {op.setting: number}

    def sound_effect(self, op: AddSoundEffect) -> None:
        if self.plan.tracks.sounds.locked:
            return self.skip("the Sounds track is locked")
        there = self._moment(op)
        if there is None:
            return
        item = self.rules.effect(op.kind)
        if item is None:
            raise _Wrong("the user has no sound effects. Leave this out, and say that a folder with sound effects can be chosen in Auto Edit")
        made = sound_at(self.plan, item.id, there[1], min(5.0, item.duration), 0.35, made_by=MadeBy.AI, agent=Agent.SOUND, reason=op.reason.strip()[:300], locked=False)
        self.plan, self.sounds[item.id] = made[0], item

    def music(self, op: AddMusic) -> None:
        if self.plan.tracks.music.locked:
            return self.skip("the Music track is locked")
        if self.view.limited:
            return self.skip(OUTSIDE)
        if not 0 < op.volume <= 4:
            raise _Wrong("volume must be more than 0 and at most 4")
        there = [l for l in self.plan.layers if l.type == "music"]
        if not self.rules.allow_locked and any(l.locked for l in there):
            return self.skip(LOCKED)
        item = self.rules.song(Arrangement(self.plan).length)
        if item is None:
            raise _Wrong("the user has no music. Leave this out, and say that a music folder can be chosen in Auto Edit")
        plan = self.plan.changed(layers=tuple(l for l in self.plan.layers if l.type != "music"))
        old = {l.id for l in plan.layers}
        plan = add_music(plan, Song(item.id, item.duration))
        new = [l.id for l in plan.layers if l.id not in old]
        self.plan = set_layers(plan, new, {"volume": op.volume}, made_by=MadeBy.AI, agent=Agent.SOUND, locked=False)
        self.plan = self._owned(new, Agent.SOUND)
        self.sounds[item.id] = item

    def _owned(self, ids: Iterable[str], agent: Agent) -> EditPlan:
        ids = set(ids)
        return self.plan.changed(layers=tuple(l.model_copy(update={"made_by": MadeBy.AI, "agent": agent}) if l.id in ids else l for l in self.plan.layers))

    def clean(self, op: CleanSound) -> None:
        if self.plan.tracks.voice.locked:
            return self.skip("the Voice track is locked")
        if self.view.limited:
            return self.skip(OUTSIDE)
        if not (0 <= op.noise <= 1 and 0 <= op.even <= 1):
            raise _Wrong("noise and even must be between 0 and 1")
        now = next((l for l in self.plan.layers if l.type == "cleanup"), None)
        if now and now.locked and not self.rules.allow_locked:
            return self.skip(LOCKED)
        maker = {"made_by": MadeBy.AI, "agent": Agent.SOUND, "locked": bool(now and now.locked)}
        self.plan, made = set_cleanup(self.plan, {"noise": op.noise, "even": op.even}, **maker)
        self.plan = self.plan.changed(layers=tuple(l.model_copy(update={"enabled": True}) if l.id == made else l for l in self.plan.layers))

    def effects(self, op: ChangeEffects) -> None:
        track = TRACK_OF[op.kind]
        if getattr(self.plan.tracks, track).locked:
            return self.skip(f"the {TRACK_NAMES.get(track, track.capitalize())} track is locked")
        for number in op.numbers:
            if not 1 <= number <= len(self.view.effects):
                raise _Wrong(f"there is no effect {number}. The effects are 1 to {len(self.view.effects)}" if self.view.effects else "there are no effects yet")
        asked = {self.view.effects[n - 1] for n in op.numbers}
        layers = [l for l in self.plan.layers if l.type == op.kind and (l.id in asked or not op.numbers)]
        if not layers:
            raise _Wrong(f"there is no {op.kind} among these")
        limits = {"strength": (("effect",), 0, 1) if op.kind == "effect" else (("zoom",), 1, 4), "seconds": (("transition", "effect"), 0.1, 5), "volume": (("sound", "music"), 0, 4), "duck": (("music",), 0, 1)}
        if op.setting in limits:
            kinds, low, high = limits[op.setting]
            if op.kind not in kinds or not low <= op.value <= high:
                raise _Wrong(f"{op.setting} is for {' and '.join(kinds)}, between {low} and {high}")
        if self.view.limited:
            allowed = [l for l in layers if l.id in self.view.chosen or self.origin.get(l.clip_id) in self.view.chosen]
            if len(allowed) < len(layers):
                self.skip(OUTSIDE, len(layers) - len(allowed))
            layers = allowed
        free = [l for l in layers if self.rules.allow_locked or not l.locked]
        if len(free) < len(layers):
            self.skip(LOCKED, len(layers) - len(free))
        ids = {l.id for l in free}
        agent = {"zoom": Agent.EFFECTS, "transition": Agent.EFFECTS, "effect": Agent.EFFECTS, "graphic": Agent.EFFECTS, "overlay": Agent.EFFECTS, "null": Agent.EFFECTS, "camera": Agent.EFFECTS, "color": Agent.COLOR, "bars": Agent.COLOR}.get(op.kind, Agent.SOUND)
        if op.setting == "delete":
            self.plan = self.plan.changed(layers=tuple(l for l in self.plan.layers if l.id not in ids))
        elif op.setting in ("on", "off"):
            maker = {"enabled": op.setting == "on", "made_by": MadeBy.AI, "agent": agent}
            self.plan = self.plan.changed(layers=tuple(l.model_copy(update=maker) if l.id in ids else l for l in self.plan.layers))
        elif op.setting == "seconds":
            maker = {"made_by": MadeBy.AI, "agent": agent}
            self.plan = self.plan.changed(layers=tuple(l.model_copy(update={"end": l.start + op.value, **maker}) if l.id in ids and l.type == "effect" and l.clip_id else l for l in self.plan.layers))
            for layer in free:
                self.plan = with_length(self.plan, [layer.id], op.value, made_by=MadeBy.AI, agent=agent, locked=layer.locked)
        else:
            for layer in free:
                self.plan = set_layers(self.plan, [layer.id], {op.setting: op.value}, made_by=MadeBy.AI, agent=agent, locked=layer.locked)

    def shape(self, op: SetShape) -> None:
        if self.plan.tracks.effects.locked or self.plan.tracks.look.locked:
            return self.skip("the Zooms or the Look track is locked")
        if self.view.limited:
            return self.skip(OUTSIDE)
        self.plan = shaped(self.plan, op.to, self.rules.media, {m: f for m, f in self.rules.found.items() if f}, self.rules.fits, made_by=MadeBy.AI, agent=Agent.EFFECTS, locked=False)

    # Subtitles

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


ORDER = (SetClips, BringBack, MoveLines, SetShape, ChangeEffects, AddZoom, AddTransition, AddEffect, AddShape, AddCamera, AddGraphic, AddOverlay, SetColors, AddSoundEffect, AddMusic, CleanSound, Subtitles, SubtitleLook, FixText)  # after the cuts


def apply_edit(view: View, answer: AIEdit, rules: Rules) -> Applied:
    """The plan of the view with these edits. The original plan is not changed. Edits that are wrong are left out."""
    work, errors = _Work(view, rules), []
    numbered = list(enumerate(answer.edits))
    work.cut([(n, op) for n, op in numbered if isinstance(op, (CutLines, CutTime))], errors)
    if not playing_clips(work.plan) and view.clips:
        return Applied(view.plan, ("these edits remove the whole video. Keep the most important parts",))
    does = {SetShape: work.shape, ChangeEffects: work.effects, AddZoom: work.zoom, AddTransition: work.transition, AddEffect: work.effect, AddShape: work.draw, AddCamera: work.camera, AddGraphic: work.graphic, AddOverlay: work.overlay, SetColors: work.colors, AddSoundEffect: work.sound_effect, AddMusic: work.music, CleanSound: work.clean,
            SetClips: work.clips, BringBack: work.bring_back, MoveLines: work.move, Subtitles: work.subtitles, SubtitleLook: work.look, FixText: work.text}  # fmt: skip
    for kind in ORDER:
        for number, op in numbered:
            if isinstance(op, kind):
                try:
                    does[kind](op)
                except _Wrong as e:
                    errors.append(f"edits[{number}]: {e}")
    skipped = tuple(f"{'One thing was' if count == 1 else f'{count} things were'} left alone, because {why if count > 1 else _one(why)}." for why, count in work.skipped.items())
    used = work.plan.media_ids()
    return Applied(work.plan, tuple(errors), skipped, tuple(item for item in work.sounds.values() if item.id in used))


def _one(why: str) -> str:
    return {LOCKED: "you locked it or changed it by hand", OUTSIDE: "it is outside of what you selected"}.get(why, why)
