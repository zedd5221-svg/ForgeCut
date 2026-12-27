"""From one edit plan to another in small real steps.

A step changes the plan as it is now, so the user can keep editing while the agents work. When nobody
touched anything, all steps together give exactly the plan that was asked for.
"""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, replace

from ..captions.shown import shown_captions
from ..documentary import REASON
from ..fx import name_of
from ..fx.shapes import called
from ..plan.cameras import MOVES as CAMERA_MOVES
from ..plan.brand import INTRO, OUTRO, is_brand
from ..plan.describe import LOOKS, TRANSITIONS, shape_text
from ..plan.edits import _use as with_video
from ..plan.layers import anchor
from ..plan.schema import TINY, TRACK_OF, Agent, Clip, ClipSettings, CodeLine, ColorSettings, Cut, EditPlan, EffectSettings, Format, GenreUse, LayerEdit, new_id
from ..plan.timing import Arrangement, plays

ALL = "*"
CUTS = "video *"  # every clip of every file
PAPER = {"behind": "Putting paper behind the person", "list": "Making a page with a list", "frame": "Putting the video on a page"}
Claim = tuple[str, float, float]  # what is changed: an area, and a part of it in seconds

CUTTING = {
    "silence": "Removing {n:.1f} s of silence", "pause": "Removing a {n:.1f} s pause", "filler": "Removing a filler word", "repeat": "Removing repeated words",
    "mistake": "Removing a mistake", "boring": "Removing a slow part, {n:.1f} s", "off_topic": "Removing an off-topic part, {n:.1f} s", "other": "Removing {n:.1f} s",
}  # fmt: skip
LAYER_AGENT = {"caption": Agent.SUBTITLE, "zoom": Agent.EFFECTS, "reframe": Agent.EFFECTS, "transition": Agent.EFFECTS, "effect": Agent.EFFECTS, "graphic": Agent.EFFECTS, "overlay": Agent.EFFECTS, "color": Agent.COLOR, "bars": Agent.COLOR, "null": Agent.EFFECTS, "camera": Agent.EFFECTS, "music": Agent.SOUND, "sound": Agent.SOUND, "cleanup": Agent.SOUND}  # fmt: skip
COLOR_AMOUNTS = ("look", "brightness", "contrast", "saturation", "temperature", "vignette", "grain")
LAYER_NAME = {"zoom": "a zoom", "reframe": "the framing", "transition": "a transition", "effect": "an effect", "graphic": "the paper", "overlay": "an overlay", "color": "the colors", "bars": "the letterbox", "music": "the music", "sound": "a sound effect", "cleanup": "the sound cleanup", "null": "a null", "camera": "the camera"}
NEW_LAYER = {"zoom": "Placing a zoom", "color": "Setting the colors", "bars": "Adding the black bars", "music": "Adding music under the video", "sound": "Adding a sound effect", "cleanup": "Cleaning up the sound"}


@dataclass(frozen=True)
class Spot:
    """Where something happens now, in seconds of the finished video."""

    track: str
    start: float
    end: float
    seen: float | None = None  # when the result is seen best, if that isn't at the start

    @property
    def shown(self) -> float:
        return self.start if self.seen is None else self.seen


@dataclass(frozen=True)
class Slider:
    """A setting that moves while the agent works, from 0 to 1."""

    name: str
    was: float
    now: float


@dataclass(frozen=True)
class Step:
    agent: Agent
    text: str  # what the agent says while it does this

    @property
    def writes(self) -> tuple[Claim, ...]:
        """No other step may touch these at the same time."""
        return ((ALL, 0, 0),)

    @property
    def reads(self) -> tuple[Claim, ...]:
        """These must be ready."""
        return ()

    def do(self, plan: EditPlan) -> EditPlan | None:
        """None when it can't be done any more."""
        raise NotImplementedError

    def spot(self, plan: EditPlan) -> Spot:
        return Spot("video", 0, Arrangement(plan).length)

    def ids(self, plan: EditPlan) -> list[str]:
        """The edits it made or changed, in the plan as it is now."""
        return []


@dataclass(frozen=True)
class Look(Step):
    """The Checker shows a problem that it found. Nothing changes."""

    at: float = 0
    about: tuple[str, ...] = ()

    @property
    def writes(self):
        return ()

    def do(self, plan):
        return plan

    def spot(self, plan):
        return Spot("video", self.at, self.at)

    def ids(self, plan):
        return list(self.about)


def conflict(a: Step, b: Step) -> bool:
    return touches(a.writes, b.writes) or touches(a.writes, b.reads) or touches(a.reads, b.writes)


def touches(some: Iterable[Claim], others: Iterable[Claim]) -> bool:
    others = tuple(others)
    return any(ALL in (x, y) or (x == y and a < d - TINY and c < b - TINY) or (CUTS in (x, y) and x.startswith("video ") and y.startswith("video ")) for x, a, b in some for y, c, d in others)


# The video track


@dataclass(frozen=True)
class Start(Step):
    """The files as they were, before anything is cut."""

    video: tuple[Clip, ...] = ()

    def do(self, plan):
        return plan.changed(video=self.video, layers=(), kept=())

    def ids(self, plan):
        return [e.id for e in plan.video]


@dataclass(frozen=True)
class Shape(Step):
    format: Format | None = None

    @property
    def writes(self):
        return (("format", 0, 1),)

    def do(self, plan):
        return plan.changed(format=self.format)


@dataclass(frozen=True)
class Genre(Step):
    """The edit remembers which genre it was made with."""

    genre: GenreUse | None = None

    @property
    def writes(self):
        return (("genre", 0, 1),)

    def do(self, plan):
        return plan.changed(genre=self.genre)


@dataclass(frozen=True)
class Put(Step):
    """This part of a file becomes this clip or cut, whatever it was."""

    edit: Clip | Cut = None
    after_id: str = ""  # how the clip after it is called in the finished plan

    @property
    def writes(self):
        return ((f"video {self.edit.media_id}", self.edit.start, self.edit.end),)

    def do(self, plan):
        return put(plan, self.edit, self.after_id)

    def spot(self, plan):
        return _spot(plan, self.edit.media_id, self.edit.start, self.edit.end)

    def ids(self, plan):
        middle = (self.edit.start + self.edit.end) / 2
        return [e.id for e in plan.video if e.media_id == self.edit.media_id and e.start <= middle <= e.end]


@dataclass(frozen=True)
class Move(Step):
    """A part of a file goes to another place: before the clip that has this moment, or to the end."""

    media_id: str = ""
    start: float = 0
    end: float = 0
    before: tuple[str, float] | None = None

    @property
    def writes(self):
        return ((f"video {self.media_id}", self.start, self.end), ("order", 0, 1))

    def do(self, plan):
        video = _carved(plan.video, self.media_id, self.start, self.end)
        if video is None:
            return None
        moving = [e for e in video if e.media_id == self.media_id and e.start >= self.start - TINY and e.end <= self.end + TINY]
        rest = [e for e in video if e not in moving]
        at = len(rest)
        if self.before:
            media_id, moment = self.before
            opened = _carved(tuple(rest), media_id, moment, None)
            place = next((n for n, e in enumerate(opened or ()) if e.media_id == media_id and abs(e.start - moment) < TINY), None)
            if place is None:
                return None
            rest, at = list(opened), place
        return with_video(plan, (*rest[:at], *moving, *rest[at:]))

    def spot(self, plan):
        return _spot(plan, self.media_id, self.start, self.end)

    def ids(self, plan):
        return [e.id for e in plan.video if e.media_id == self.media_id and e.start >= self.start - TINY and e.end <= self.end + TINY and plays(e)]


def _spot(plan: EditPlan, media_id: str, start: float, end: float) -> Spot:
    order = Arrangement(plan)
    inside = [c for c in order.clips if c.edit.media_id == media_id and c.edit.start < end - TINY and c.edit.end > start + TINY]
    if inside:
        outs = [t for c in inside for t in (c.to_out(max(start, c.edit.start)), c.to_out(min(end, c.edit.end)))]
        return Spot("video", min(outs), max(outs))
    at = 0.0  # it doesn't play: the place where it was
    for edit in plan.video:
        if edit.media_id == media_id and edit.start < end - TINY and edit.end > start + TINY:
            break
        at = order.clip(edit.id).until if plays(edit) else at
    return Spot("video", at, at)


def _carved(video: tuple, media_id: str, start: float, end: float | None, after_id: str = "") -> tuple | None:
    """The same, but with an edge at both moments. None when this part isn't there in one piece."""
    used = {e.id for e in video}
    for at in (start, end):
        if at is None:
            continue
        done = []
        for edit in video:
            if edit.media_id == media_id and edit.start + TINY < at < edit.end - TINY:
                name = after_id if after_id and after_id not in used and at == end else new_id()
                used.add(name)
                done += [edit.model_copy(update={"end": at}), edit.model_copy(update={"id": name, "start": at})]
            else:
                done.append(edit)
        video = tuple(done)
    if end is None:
        return video
    places = [n for n, e in enumerate(video) if e.media_id == media_id and e.start >= start - TINY and e.end <= end + TINY]
    whole = places and abs(video[places[0]].start - start) < 0.001 and abs(video[places[-1]].end - end) < 0.001
    return video if whole and places == list(range(places[0], places[-1] + 1)) else None


def put(plan: EditPlan, edit: Clip | Cut, after_id: str = "") -> EditPlan | None:
    video = _carved(plan.video, edit.media_id, edit.start, edit.end, after_id)
    if video is None:
        return None
    inside = lambda e: e.media_id == edit.media_id and e.start >= edit.start - TINY and e.end <= edit.end + TINY  # noqa: E731
    place = next(n for n, e in enumerate(video) if inside(e))
    rest = [e for e in video if not inside(e)]
    if any(e.id == edit.id for e in rest):
        edit = edit.model_copy(update={"id": new_id()})
    return with_video(plan, (*rest[:place], edit, *rest[place:]))


# The layers


@dataclass(frozen=True)
class Layers(Step):
    """Takes some layers away and puts others in their place. Each comes with the file its times are of."""

    old: tuple[tuple[LayerEdit, str | None], ...] = ()
    new: tuple[tuple[LayerEdit, str | None], ...] = ()
    came_from: tuple[Claim, ...] = ()  # a cut divided a longer layer into these, so that cut comes first

    @property
    def writes(self):
        cuts = ((f"video {m}", l.start - 0.001, l.start + 0.001) for l, m in self.new if l.type == "transition")  # it can divide a clip there
        return (*((f"{l.type} {m or ''}", l.start, l.end) for l, m in (*self.old, *self.new)), *cuts)

    @property
    def reads(self):
        """What belongs to a clip needs the cuts around it. What has its own place in the finished video needs all of them."""
        return (*((f"video {m}", l.start, l.end) if m else (CUTS, 0, 0) for l, m in (*self.old, *self.new)), *self.came_from)

    def do(self, plan):
        owners = {e.id: e.media_id for e in plan.video}
        left, gone = list(plan.layers), 0
        for old, media_id in self.old:
            key = content(old, media_id)
            found = next((l for l in sorted(left, key=lambda l: l.id != old.id) if content(l, owners.get(l.clip_id)) == key), None)
            if found is None and old.type in ("color", "transition"):  # these go along with the edges of their clip
                found = next((l for l in left if owners.get(l.clip_id) == media_id and _goes_along(l, old)), None)
            if found:
                left.remove(found)
                gone += 1
        if self.old and self.new and not gone and self.old[0][0].type not in ("color", "transition"):
            return None  # somebody took it away. Colors and transitions can also be gone because their clip changed
        used = {l.id for l in left} | owners.keys()
        for layer, media_id in self.new:
            changes = {} if layer.id not in used else {"id": new_id()}
            if layer.type == "transition" and media_id is not None:
                plan = _with_edge(plan.changed(layers=tuple(left)), layer, media_id)
                left = list(plan.layers)
            if media_id is not None:
                owner = _owner(plan, layer, media_id)
                if owner is None:
                    continue
                changes["clip_id"] = owner
            left.append(layer.model_copy(update=changes))
            used.add(left[-1].id)
        return plan.changed(layers=tuple(left))

    @property
    def slider(self) -> Slider | None:
        """The one that changes most, when this sets colors."""
        if (self.new or self.old)[0][0].type != "color":
            return None
        was, now = (_amounts(part[0][0].settings) if part else {} for part in (self.old, self.new))
        name = max(COLOR_AMOUNTS, key=lambda n: abs(now.get(n, 0) - was.get(n, 0)))
        if abs(now.get(name, 0) - was.get(name, 0)) < 0.005:
            return None
        low = 0 if name in ("look", "vignette", "grain") else -1
        look = next((LOOKS[p[0][0].settings.look] for p in (self.new, self.old) if p and p[0][0].settings.look != "none"), "")
        return Slider(look if name == "look" else name.capitalize(), *((v.get(name, 0) - low) / (1 - low) for v in (was, now)))

    def spot(self, plan):
        layer, media_id = (self.new or self.old)[0]
        track = TRACK_OF[layer.type]
        if media_id is None:
            return Spot(track, layer.start, min(layer.end, max(layer.start, Arrangement(plan).length)))
        if layer.type == "transition":  # its times are a place and a length
            near = _spot(plan, media_id, anchor(layer) - 0.001, anchor(layer) + 0.001)
            half = (layer.end - layer.start) / 2
            return Spot(track, max(0.0, near.start - half), near.end + half)
        if layer.type in ("graphic", "overlay", "effect", "null", "camera"):  # it can go on over the next clips
            start = _spot(plan, media_id, layer.start, layer.start + 0.01).start
            end = max(start, min(start + layer.end - layer.start, Arrangement(plan).length))
            return Spot(track, start, end, start + 0.7 * (end - start) if _of_a_scene(layer) else None)  # its scene is complete then
        there = _spot(plan, media_id, layer.start, layer.end)
        return replace(there, track=track)

    def ids(self, plan):
        there = {l.id for l in plan.layers}
        keys = {content(l, m) for l, m in self.new}
        owners = {e.id: e.media_id for e in plan.video}
        named = [l.id for l, _ in self.new if l.id in there]
        return named or [l.id for l in plan.layers if content(l, owners.get(l.clip_id)) in keys]


def _amounts(settings: ColorSettings) -> dict[str, float]:
    return {name: getattr(settings, name) for name in COLOR_AMOUNTS[1:]} | {"look": 0 if settings.look == "none" else settings.intensity}


def _goes_along(layer: LayerEdit, old: LayerEdit) -> bool:
    same = (layer.type, layer.settings, layer.enabled) == (old.type, old.settings, old.enabled)
    return same and (layer.clip_id == old.clip_id or layer.start < old.end - TINY and layer.end > old.start + TINY)


def _with_edge(plan: EditPlan, layer: LayerEdit, media_id: str) -> EditPlan:
    """A transition is between two clips. Where the scene changes inside a clip, that becomes two first."""
    video = _carved(plan.video, media_id, layer.start, None)
    return plan if video is None or len(video) == len(plan.video) else with_video(plan, video)


def _owner(plan: EditPlan, layer: LayerEdit, media_id: str) -> str | None:
    middle = anchor(layer)
    if layer.type == "caption":
        middle = (layer.settings.words[0].start + layer.settings.words[0].end) / 2
    holding = [e for e in plan.video if e.media_id == media_id and e.start - TINY <= middle <= e.end + TINY]
    return next((e.id for e in holding if e.id == layer.clip_id), holding[0].id if holding else None)


def content(layer: LayerEdit, media_id: str | None) -> tuple:
    """What a layer is, without its id and without who made it."""
    settings = layer.settings.model_copy(update={"after": ""}) if layer.type == "caption" else layer.settings
    return layer.type, media_id, round(layer.start, 3), round(layer.end, 3), layer.enabled, settings.model_dump_json(), layer.follows, layer.flat, layer.level


# A coding edit, which is one effect that is made bit by bit

SONG = "code."  # what is in `settings.code`
CODE_LOOK = {  # who sets what
    Agent.COLOR: ("skin", "color", "color2", "color3", "strength", "blur"), Agent.EFFECTS: ("way", "amount", "angle", "size", "speed"), Agent.DIRECTOR: ("shape",), Agent.SOUND: (SONG + "beats", SONG + "power"),
}  # fmt: skip
BARE = {"skin": "white", "way": "follow", "shape": "black", SONG + "beats": (), SONG + "power": (), SONG + "lines": ()}  # an editor with nothing in it
MOST_TYPING = 26  # steps


@dataclass(frozen=True)
class Tune(Step):
    """Some settings of a coding edit. Everything else stays as it is now, so the agents can work on it together."""

    layer: LayerEdit = None
    changes: tuple[tuple[str, object, object], ...] = ()  # the setting, what it was, and what it becomes
    typed: tuple[CodeLine, ...] = ()  # lines that are added

    @property
    def writes(self):
        return tuple((f"code {self.layer.id} {name}", 0, 1) for name in ([SONG + "lines"] if self.typed else [c[0] for c in self.changes]))

    @property
    def reads(self):
        return ((f"effect {self._media or ''}", self.layer.start, self.layer.end), (CUTS, 0, 0))

    _media: str | None = None

    def _there(self, plan: EditPlan) -> LayerEdit | None:
        song = self.layer.settings.code
        coded = [l for l in plan.layers if l.type == "effect" and l.settings.code and (l.settings.code.media_id, l.settings.code.begin) == (song.media_id, song.begin)]
        return next((l for l in coded if l.id == self.layer.id), coded[-1] if coded else None)

    def do(self, plan):
        layer = self._there(plan)
        if layer is None:
            return None
        now, new = layer.settings, {}
        for name, was, becomes in self.changes:
            if _setting(now, name) != was:
                return None  # the user chose something else meanwhile
            new[name] = becomes
        if self.typed:
            new[SONG + "lines"] = (*now.code.lines, *self.typed)
        done = layer.model_copy(update={"settings": _with_settings(now, new)})
        return plan.changed(layers=tuple(done if l is layer else l for l in plan.layers))

    def spot(self, plan):
        layer, order = self._there(plan), Arrangement(plan)
        if layer is None or not self.typed:
            start = layer.start if layer else 0.0
            return Spot("fx", start, min(layer.end, order.length) if layer else order.length, start + 0.35 * (order.length - start))
        words = [w for line in self.typed for w in line.words]
        if not words:
            return Spot("fx", layer.start, layer.start)
        start, end = (_heard(order, layer.settings.code.media_id, at) for at in (words[0].start, words[-1].end))
        return Spot("fx", start, max(start, end), max(start, end))

    def ids(self, plan):
        layer = self._there(plan)
        return [layer.id] if layer else []


def _heard(order: Arrangement, song: str, at: float) -> float:
    """When this moment of the song is in the finished video."""
    if (found := order.nearest(song, at)) is not None:
        return found
    under = next((l for l in order.plan.layers if l.type == "music" and l.settings.media_id == song), None)
    return min(order.length, max(0.0, under.start + at - under.settings.source_start)) if under else 0.0


def _setting(settings: EffectSettings, name: str) -> object:
    return getattr(settings.code, name.removeprefix(SONG)) if name.startswith(SONG) else getattr(settings, name)


def _with_settings(settings: EffectSettings, new: dict[str, object]) -> EffectSettings:
    inside = {name.removeprefix(SONG): value for name, value in new.items() if name.startswith(SONG)}
    outside = {name: value for name, value in new.items() if not name.startswith(SONG)}
    return settings.model_copy(update=outside | ({"code": settings.code.model_copy(update=inside)} if inside else {}))


def _code_steps(layer: LayerEdit, media_id: str | None, was: tuple[LayerEdit, str | None] | None) -> list[Step]:
    """The lines are typed one after the other, while the others choose the colors, the camera and what is behind them."""
    from ..coding.languages import LANGUAGES

    now = layer.settings
    old = was[0] if was and was[1] == media_id and was[0].settings.code and content(was[0].model_copy(update={"settings": now}), media_id) == content(layer, media_id) else None
    song = ("media_id", "begin", "end", "language")
    if old and all(getattr(old.settings.code, name) == getattr(now.code, name) for name in song):
        first, steps, lines = old.settings, [], ()  # the same code: only what is different changes
        other = [n for n in EffectSettings.model_fields if n != "code"] + [SONG + n for n in ("title", "maker", "lines")]
    else:
        first, lines, other = _with_settings(now, BARE), now.code.lines, []
        language = LANGUAGES[now.code.language].name if now.code.language in LANGUAGES else "code"
        text = f"Starting again, in {language}" if was else f"Opening the editor: {language}"
        steps = [Layers(Agent.EFFECTS, text, (was,) if was else (), ((layer.model_copy(update={"settings": first}), media_id),))]
    tune = lambda agent, text, names: [Tune(agent, text, layer, made, _media=media_id)] if (made := _different(first, now, names)) else []  # noqa: E731
    known = {name for names in CODE_LOOK.values() for name in names}
    more = [n for n in other if n not in known]
    looks = [tune(agent, _code_text(agent, now), names) for agent, names in CODE_LOOK.items()]
    if changed := _different(first, now, [n for n in more if n == SONG + "lines"]):
        many = sum(a != b for a, b in zip(changed[0][1], changed[0][2])) + abs(len(changed[0][1]) - len(changed[0][2]))
        looks.append([Tune(Agent.SUBTITLE, f"Changing {_count(many, 'line')} of code", layer, changed, _media=media_id)])
    looks.append(tune(Agent.DIRECTOR, "Changing the coding edit", [n for n in more if n != SONG + "lines"]))
    typing = [Tune(Agent.SUBTITLE, f"Typing “{_short(next((l.code for l in part if l.code), ''))}”", layer, (), part, media_id) for part in _in_parts(lines)]
    return steps + [step for look in looks for step in look] + typing


def _different(a: EffectSettings, b: EffectSettings, names: Iterable[str]) -> tuple[tuple[str, object, object], ...]:
    return tuple((n, _setting(a, n), _setting(b, n)) for n in names if _setting(a, n) != _setting(b, n))


def _code_text(agent: Agent, now: EffectSettings) -> str:
    from ..coding.camera import STYLES
    from ..coding.themes import names
    from ..fx.coding import BACKS

    return {
        Agent.COLOR: f"Coloring the code: {names().get(now.skin, 'your colors').lower()}", Agent.EFFECTS: f"Moving the camera: {STYLES.get(now.way, 'follows the cursor').lower()}",
        Agent.DIRECTOR: f"Behind the code: {BACKS.get(now.shape, 'nothing').lower()}", Agent.SOUND: "Putting the typing on the beat",
    }[agent]  # fmt: skip


def _in_parts(lines: tuple[CodeLine, ...]) -> list[tuple[CodeLine, ...]]:
    """A line that is sung, with the ones after it that have no words. When there are very many, several together."""
    parts: list[list[CodeLine]] = []
    for line in lines:
        if line.words or not parts:
            parts.append([line])
        else:
            parts[-1].append(line)
    size = -(-len(parts) // MOST_TYPING) or 1
    return [tuple(line for part in parts[n : n + size] for line in part) for n in range(0, len(parts), size)]


# Finding the steps


class _Hard(Exception):
    """The two plans are too different to go from one to the other piece by piece."""


def find_steps(before: EditPlan, after: EditPlan) -> list[Step]:
    """In an order that works one by one. Some of them can also be done at the same time: see `queue.py`."""
    if before == after:
        return []
    for begin in (_no_start, _start):
        try:
            steps, plan = begin(before, after)
            first = plan
            more, plan = _video_steps(plan, after)
            steps += more
            if plan.genre != after.genre:
                steps.append(Genre(Agent.DIRECTOR, f"Going for {after.genre.name}" if after.genre else "Leaving out the genre", after.genre))
            if plan.format != after.format:
                steps.append(Shape(Agent.DIRECTOR, _shape_text(after.format), after.format))
            for step in _layer_steps(plan, after):
                plan = step.do(plan) or plan
                steps.append(_with_origin(step, first))
            if same_edit(plan.changed(format=after.format, genre=after.genre), after):
                return steps
        except _Hard:
            continue
    return [_Whole(Agent.DIRECTOR, "Putting the edit together", after)]


def _with_origin(step: Step, first: EditPlan) -> Step:
    """A cut in the middle of a subtitle divides it, and only then its second half can be corrected."""
    if not isinstance(step, Layers) or not step.old:
        return step
    owners = {e.id: e.media_id for e in first.video}
    long = [(l.type, f"video {owners.get(l.clip_id)}", l.start, l.end) for l in first.layers if l.clip_id]
    claims = {(video, a, b) for old, m in step.old for kind, video, a, b in long if (kind, video) == (old.type, f"video {m}") and a < old.end - TINY and old.start < b - TINY and (a < old.start - TINY or b > old.end + TINY)}
    return replace(step, came_from=tuple(sorted(claims))) if claims else step


@dataclass(frozen=True)
class _Whole(Step):
    plan: EditPlan = None

    def do(self, _plan):
        return self.plan


def _no_start(before: EditPlan, _after: EditPlan) -> tuple[list[Step], EditPlan]:
    if not before.video:
        raise _Hard
    return [], before


def _start(_before: EditPlan, after: EditPlan) -> tuple[list[Step], EditPlan]:
    video = tuple(Clip(media_id=m, start=a, end=b) for m, a, b in _runs(after))
    files = {clip.media_id for clip in video}
    songs = {l.settings.code.media_id for l in after.layers if l.type == "effect" and l.settings.code}
    what = f"{len(files)} files" if len(files) > 1 else "the song" if files <= songs else "what is said" if any(map(_of_a_scene, after.layers)) else "the video"
    step = Start(Agent.DIRECTOR, f"Putting {what} on the timeline", video)
    return [step], EditPlan(format=_before.format, tracks=_before.tracks, video=video)


def _runs(plan: EditPlan) -> list[tuple[str, float, float]]:
    """The parts of the files on the video track, as if nothing in them was cut."""
    runs: list[tuple[str, float, float]] = []
    for edit in plan.video:
        if runs and runs[-1][0] == edit.media_id and abs(runs[-1][2] - edit.start) < TINY:
            runs[-1] = (edit.media_id, runs[-1][1], edit.end)
        else:
            runs.append((edit.media_id, edit.start, edit.end))
    return runs


def _parts(plan: EditPlan) -> dict[str, list[Clip | Cut]]:
    """By file, in the order of the file. Every moment may be there only once."""
    parts: dict[str, list[Clip | Cut]] = {}
    for edit in sorted(plan.video, key=lambda e: e.start):
        mine = parts.setdefault(edit.media_id, [])
        if mine and edit.start < mine[-1].end - TINY:
            raise _Hard
        mine.append(edit)
    return parts


def _state(edit: Clip | Cut) -> tuple:
    settings = edit.settings if edit.type == "clip" else edit.settings.clip or ClipSettings()
    return (True, settings) if plays(edit) else (False, None)


def _video_steps(plan: EditPlan, after: EditPlan) -> tuple[list[Step], EditPlan]:
    steps: list[Step] = []
    there, wanted = _parts(plan), _parts(after)
    for media_id, start, end in _runs(after):
        if media_id not in there:  # a file that was not in the edit yet
            place = next(n for n, e in enumerate(after.video) if e.media_id == media_id)
            known = [n for n, e in enumerate(after.video) if e.media_id in there]
            first = bool(known) and place < known[0]
            if not known or not first and place < known[-1]:
                raise _Hard
            reason = after.video[place].reason if is_brand(after.video[place]) else ""
            text = {INTRO: "Putting your intro before the video", OUTRO: "Putting your outro after the video"}.get(reason, f"Adding a file at the {'start' if first else 'end'}")
            step = _Add(Agent.DIRECTOR, text, Clip(media_id=media_id, start=start, end=end, reason=reason), first)
            steps.append(step)
            plan = step.do(plan)
    there = _parts(plan)
    if there.keys() != wanted.keys() or any(abs(there[m][0].start - wanted[m][0].start) > 0.001 or abs(there[m][-1].end - wanted[m][-1].end) > 0.001 for m in there):
        raise _Hard
    names = {(e.media_id, round(e.start, 4)): e.id for e in after.video}
    for edit in after.video:
        now = [e for e in plan.video if e.media_id == edit.media_id and e.start < edit.end - TINY and e.end > edit.start + TINY]
        if all(_state(e) == _state(edit) for e in now):
            continue
        step = Put(Agent.CUTTER, "", edit, names.get((edit.media_id, round(edit.end, 4)), ""))
        step = replace(step, **_put_text(edit, now))
        steps.append(step)
        plan = step.do(plan)
        if plan is None:
            raise _Hard
    for step in _moves(plan, after):
        steps.append(step)
        plan = step.do(plan)
        if plan is None:
            raise _Hard
    return steps, plan


@dataclass(frozen=True)
class _Add(Step):
    clip: Clip = None
    first: bool = False  # before everything that is there

    def do(self, plan):
        return with_video(plan, (self.clip, *plan.video) if self.first else (*plan.video, self.clip))

    def ids(self, plan):
        return [self.clip.id] if any(e.id == self.clip.id for e in plan.video) else []


def _put_text(edit: Clip | Cut, now: list[Clip | Cut]) -> dict:
    n = edit.end - edit.start
    if not plays(edit):
        kind = edit.settings.kind if edit.type == "cut" else "other"
        return {"text": CUTTING[kind].format(n=n)}
    if not any(plays(e) for e in now):
        return {"text": f"Bringing back {n:.1f} s"}
    old = next((_state(e)[1] for e in now if plays(e)), ClipSettings())
    new = _state(edit)[1]
    changed = {name for name in ClipSettings.model_fields if getattr(old, name) != getattr(new, name)}
    speeds = [next((c for c in s.curves if c.name == "speed"), None) for s in (old, new)]
    if speeds[0] != speeds[1]:
        return {"text": "Shaping how fast it plays" if speeds[1] else f"Setting the speed to {new.speed:g}x"}
    if "speed" in changed:
        return {"text": f"Setting the speed to {new.speed:g}x"}
    if "between" in changed:
        return {"text": {"none": "No pictures in between", "mix": "Mixing the pictures in between", "make": "Making new pictures in between"}[new.between], "agent": Agent.EFFECTS}
    if "motion_blur" in changed:
        return {"text": "Adding motion blur" if new.motion_blur else "Taking the motion blur away", "agent": Agent.EFFECTS}
    if changed & {"volume", "fade_in", "fade_out"}:
        return {"text": f"Setting the volume to {new.volume:.0%}" if "volume" in changed else "Fading the sound", "agent": Agent.SOUND}
    return {"text": "Changing the picture of a clip", "agent": Agent.EFFECTS}


def _moves(plan: EditPlan, after: EditPlan) -> list[Step]:
    """Which parts that play must go somewhere else. As few as possible."""
    edges: dict[str, set[float]] = {}
    for edit in (*plan.video, *after.video):
        if plays(edit):
            edges.setdefault(edit.media_id, set()).update((round(edit.start, 4), round(edit.end, 4)))

    def pieces(which: EditPlan) -> list[tuple[str, float, float]]:
        done = []
        for edit in which.video:
            if plays(edit):
                cuts = sorted(t for t in edges[edit.media_id] if edit.start - TINY <= t <= edit.end + TINY)
                done += [(edit.media_id, a, b) for a, b in zip(cuts, cuts[1:]) if b - a > TINY * 2]
        return done

    old, new = pieces(plan), pieces(after)
    if Counter(old) != Counter(new):
        raise _Hard
    if old == new:
        return []
    place = {piece: n for n, piece in enumerate(old)}
    stay = rising([place[piece] for piece in new])
    steps, n = [], 0
    while n < len(new):
        if n in stay:
            n += 1
            continue
        media_id, start, end = new[n]
        n += 1
        while n < len(new) and n not in stay and new[n][0] == media_id and abs(new[n][1] - end) < TINY * 2 and place[new[n]] == place[new[n - 1]] + 1:
            end = new[n][2]
            n += 1
        anchor = next((new[k] for k in range(n, len(new)) if k in stay), None)
        steps.append(Move(Agent.CUTTER, f"Moving {end - start:.1f} s to another place", media_id, start, end, anchor[:2] if anchor else None))
    return steps


def rising(values: list[int]) -> set[int]:
    """The places of the longest part that is still in order."""
    from ..plan.changes import longest_rise

    return longest_rise(values)


def _layer_steps(plan: EditPlan, after: EditPlan) -> list[Step]:
    here, there = {e.id: e.media_id for e in plan.video}, {e.id: e.media_id for e in after.video}
    wanted = Counter(content(l, there.get(l.clip_id)) for l in after.layers)
    old: list[tuple[LayerEdit, str | None]] = []
    for layer in plan.layers:
        key = content(layer, here.get(layer.clip_id))
        if wanted[key]:
            wanted[key] -= 1
        else:
            old.append((layer, here.get(layer.clip_id)))
    new = []
    for layer in after.layers:
        key = content(layer, there.get(layer.clip_id))
        if wanted[key]:
            wanted[key] -= 1
            new.append((layer, there.get(layer.clip_id)))
    steps = _caption_steps(after, [o for o in old if o[0].type == "caption"], [n for n in new if n[0].type == "caption"])
    return steps + _other_steps([o for o in old if o[0].type != "caption"], [n for n in new if n[0].type != "caption"])


def _caption_steps(after: EditPlan, old: list, new: list) -> list[Step]:
    groups: list[tuple[list, list]] = []  # old and new captions of the same words
    fresh = list(new)
    for layer, media_id in sorted(old, key=lambda o: o[0].start):
        same = [n for n in fresh if n[1] == media_id and (n[0].id == layer.id or (n[0].start < layer.end - TINY and n[0].end > layer.start + TINY))]
        fresh = [n for n in fresh if n not in same]
        last = groups[-1] if groups else None
        if last and not same and any(n[1] == media_id and n[0].start < layer.end - TINY and n[0].end > layer.start + TINY for n in last[1]):
            last[0].append((layer, media_id))
        else:
            groups.append(([(layer, media_id)], same))
    said = lambda parts: " ".join(w.text for l, _ in parts for w in l.settings.words)  # noqa: E731
    gone = [o for a, b in groups if not b for o in a]
    looks = [(a, b) for a, b in groups if b and said(a) == said(b)]
    texts = [(a, b) for a, b in groups if b and said(a) != said(b)]
    steps: list[Step] = []
    if gone:
        steps.append(Layers(Agent.SUBTITLE, f"Removing {_count(len(gone), 'old subtitle')}", tuple(gone)))
    if looks:
        a, b = tuple(o for a, _ in looks for o in a), tuple(n for _, b in looks for n in b)
        steps.append(Layers(Agent.SUBTITLE, f"Changing the look of {_count(len(b), 'subtitle')}", a, b))
    steps += [Layers(Agent.SUBTITLE, f"Correcting “{_short(said(b))}”", tuple(a), tuple(b)) for a, b in texts]
    by_id = {l.id: (l, m) for l, m in fresh}
    lines = [[by_id.pop(i) for i in line.ids if i in by_id] for line in shown_captions(Arrangement(after), all_tracks=True)]
    lines = [line for line in lines if line]
    if hidden := list(by_id.values()):  # of removed parts: they come back with that part
        lines[-1:] = [[*lines[-1], *hidden]] if lines else [hidden]
    steps += [Layers(Agent.SUBTITLE, f"Typing “{_short(said(line[:1] if len(line) > 3 else line))}”", (), tuple(line)) for line in lines]
    return steps


def _shape_text(shape: Format | None) -> str:
    if shape is None:
        return "Back to the shape of the original"
    name = shape_text(shape)
    return f"Making it {'a ' if 'reel' in name else ''}{name.split(',')[0]}" if name else "Changing the shape of the video"


def _frame_steps(old: list, new: list) -> list[Step]:
    """All framing at once: with one step for every clip, a reel would take minutes."""
    if not old and not new:
        return []
    moves = any(len(l.settings.path) > 1 for l, _ in new)
    text = "Removing the framing" if not new else "Following the face" if moves else "Choosing the frame"
    return [Layers(Agent.EFFECTS, text, tuple(old), tuple(new))]


def _color_steps(old: list, new: list) -> list[Step]:
    """The colors of clips, all at once: when a clip is cut or grows, its colors are divided or joined."""
    if not old and not new:
        return []
    return [Layers(Agent.COLOR, "Removing the colors" if not new else "Changing the colors" if old else "Setting the colors", tuple(old), tuple(new))]


def _other_steps(old: list, new: list) -> list[Step]:
    frame, color = (lambda p: p[0].type == "reframe"), (lambda p: p[0].type == "color" and p[1] is not None)
    steps = _frame_steps(*(list(filter(frame, part)) for part in (old, new))) + _color_steps(*(list(filter(color, part)) for part in (old, new)))
    old, new = ([p for p in part if not frame(p) and not color(p)] for part in (old, new))
    before, after = ({l.id for l, _ in part} for part in (old, new))
    scenes = _scenes([p for p in new if _of_a_scene(p[0]) and p[0].id not in before])  # one that is only changed is an ordinary layer
    again = [o for o in old if scenes and _of_a_scene(o[0]) and o[0].id not in after]
    if again:
        steps.append(Layers(Agent.EFFECTS, f"Removing {_count(len(_scenes(again)), 'old scene')}", tuple(again)))
    left = [o for o in old if not any(o is a for a in again)]
    songs = {l.settings.code.media_id for l, _ in new if l.type == "effect" and l.settings.code}
    for scene in scenes:
        steps.append(Layers(Agent.EFFECTS, _scene_text(scene), (), tuple(scene)))
    shown = {id(part) for scene in scenes for part in scene}
    for layer, media_id in (p for p in new if id(p) not in shown):
        was = next((o for o in left if o[0].id == layer.id), None) or next(
            (o for o in left if o[0].type == layer.type and o[1] == media_id and o[0].start < layer.end and o[0].end > layer.start), None)  # fmt: skip
        if was:
            left.remove(was)
        if layer.type == "effect" and layer.settings.code and layer.settings.code.lines:
            steps += _code_steps(layer, media_id, was)
            continue
        text = f"Changing {LAYER_NAME[layer.type]}" if was else NEW_LAYER.get(layer.type, f"Adding {LAYER_NAME[layer.type]}")
        if layer.type == "zoom" and not was and layer.reason.startswith("“"):
            text = f"Zooming in on {layer.reason[: layer.reason.find('”') + 1]}"
        if layer.type == "zoom" and not was and layer.settings.style == "pull":
            text = "Starting close to the face"
        if layer.type == "graphic" and not was:
            title = layer.settings.texts[0].text if layer.settings.texts and layer.settings.kind != "list" else ""
            text = f"Writing “{_short(title)}” on paper" if title else PAPER[layer.settings.kind]
        if layer.type in ("effect", "transition"):
            text = f"{'Changing to' if was else 'Adding'} {(name_of if layer.type == 'effect' else TRANSITIONS.get)(layer.settings.kind)}"
        if layer.type == "effect" and layer.settings.kind == "shape":
            text = f"{'Changing' if was else 'Drawing'} a shape: {called(layer.settings).lower()}"
        if layer.type == "overlay" and not was and layer.settings.shows:
            text = f"{'Drawing' if layer.settings.stand_in else 'Showing'} “{_short(layer.settings.shows)}”"
        if layer.type == "camera" and layer.settings.move in CAMERA_MOVES and layer.settings.move != "free":
            text = f"{'Changing the camera to' if was else 'Moving the camera:'} {CAMERA_MOVES[layer.settings.move].name.lower()}"
        if layer.type == "music" and not was and layer.settings.media_id in songs:
            text = "Putting the song under your video"
        if layer.type == "null":
            text = f"{'Changing' if was else 'Placing'} the null “{_short(layer.settings.name)}”"
        steps.append(Layers(LAYER_AGENT[layer.type], text, (was,) if was else (), ((layer, media_id),)))
    gone = [Layers(LAYER_AGENT[l.type], f"Removing {LAYER_NAME[l.type]}", ((l, m),)) for l, m in left]
    return gone + steps


def _of_a_scene(layer: LayerEdit) -> bool:
    """Of a documentary."""
    return layer.type == "effect" and layer.reason.startswith(REASON)


def _scenes(parts: list) -> list[list]:
    """The parts of each scene. They come one after the other, with the same words."""
    scenes: list[list] = []
    for part in parts:
        if scenes and scenes[-1][-1][0].reason == part[0].reason and part[0].start < max(l.end for l, _ in scenes[-1]):
            scenes[-1].append(part)
        else:
            scenes.append([part])
    return scenes


def _scene_text(scene: list) -> str:
    """Such as: Map: “From 1565 on, large ships sailed…”"""
    kinds = [l.settings.kind for l, _ in scene]
    main = next((k for k in kinds if k != "doc_page"), kinds[0])
    said = scene[0][0].reason.partition("“")[2].removesuffix("”")
    return f"{name_of(main)}: “{_short(said)}”" if said else f"Making a scene: {name_of(main).lower()}"


def same_edit(a: EditPlan, b: EditPlan) -> bool:
    """Whether two plans show and say exactly the same. Ids and who made it don't count."""
    return _seen(a) == _seen(b)


def _seen(plan: EditPlan) -> tuple:
    playing: list[tuple] = []
    for edit in plan.video:
        if plays(edit):
            settings = _state(edit)[1]
            if playing and playing[-1][0] == edit.media_id and abs(playing[-1][2] - edit.start) < 0.001 and playing[-1][3] == settings:
                playing[-1] = (*playing[-1][:2], edit.end, settings)
            else:
                playing.append((edit.media_id, edit.start, edit.end, settings))
    owners = {e.id: e.media_id for e in plan.video}
    layers = Counter(content(l, owners.get(l.clip_id)) for l in plan.layers)
    return [(m, round(a, 3), round(b, 3), s) for m, a, b, s in playing], layers, plan.format, plan.genre


def _count(number: int, name: str) -> str:
    return f"{number} {name}" + ("" if number == 1 else "s")


def _short(text: str) -> str:
    return text if len(text) <= 40 else text[:38].rstrip() + "…"
