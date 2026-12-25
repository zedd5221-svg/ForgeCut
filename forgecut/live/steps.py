"""From one edit plan to another in small real steps.

A step changes the plan as it is now, so the user can keep editing while the agents work. When nobody
touched anything, all steps together give exactly the plan that was asked for.
"""

from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, replace

from ..captions.shown import shown_captions
from ..plan.edits import _use as with_video
from ..plan.schema import TINY, Agent, Clip, ClipSettings, Cut, EditPlan, Format, LayerEdit, new_id
from ..plan.timing import Arrangement, plays

ALL = "*"
Claim = tuple[str, float, float]  # what is changed: an area, and a part of it in seconds

CUTTING = {
    "silence": "Removing {n:.1f} s of silence", "pause": "Removing a {n:.1f} s pause", "filler": "Removing a filler word", "repeat": "Removing repeated words",
    "mistake": "Removing a mistake", "boring": "Removing a slow part, {n:.1f} s", "off_topic": "Removing an off-topic part, {n:.1f} s", "other": "Removing {n:.1f} s",
}  # fmt: skip
LAYER_AGENT = {"caption": Agent.SUBTITLE, "zoom": Agent.EFFECTS, "reframe": Agent.EFFECTS, "transition": Agent.EFFECTS, "color": Agent.COLOR, "music": Agent.SOUND, "sound": Agent.SOUND, "cleanup": Agent.SOUND}  # fmt: skip
LAYER_TRACK = {"caption": "subtitles", "music": "music", "sound": "sounds", "cleanup": "voice"}
LAYER_NAME = {"zoom": "a zoom", "reframe": "the framing", "transition": "a transition", "color": "the colors", "music": "the music", "sound": "a sound effect", "cleanup": "the sound cleanup"}
NEW_LAYER = {"zoom": "Placing a zoom", "music": "Adding music under the video", "sound": "Adding a sound effect", "cleanup": "Cleaning up the sound"}


@dataclass(frozen=True)
class Spot:
    """Where something happens now, in seconds of the finished video."""

    track: str
    start: float
    end: float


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
    return any(x == ALL or y == ALL or (x == y and a < d - TINY and c < b - TINY) for x, a, b in some for y, c, d in others)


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

    @property
    def writes(self):
        return tuple((f"{l.type} {m or ''}", l.start, l.end) for l, m in (*self.old, *self.new))

    @property
    def reads(self):
        """What belongs to a clip needs the cuts around it. What has its own place in the finished video needs all of them."""
        return tuple((f"video {m}", l.start, l.end) if m else (ALL, 0, 0) for l, m in (*self.old, *self.new))

    def do(self, plan):
        owners = {e.id: e.media_id for e in plan.video}
        left, gone = list(plan.layers), 0
        for old, media_id in self.old:
            key = content(old, media_id)
            found = next((l for l in sorted(left, key=lambda l: l.id != old.id) if content(l, owners.get(l.clip_id)) == key), None)
            if found:
                left.remove(found)
                gone += 1
        if self.old and not gone:
            return None
        used = {l.id for l in left} | owners.keys()
        for layer, media_id in self.new:
            changes = {} if layer.id not in used else {"id": new_id()}
            if media_id is not None:
                owner = _owner(plan, layer, media_id)
                if owner is None:
                    continue
                changes["clip_id"] = owner
            left.append(layer.model_copy(update=changes))
            used.add(left[-1].id)
        return plan.changed(layers=tuple(left))

    def spot(self, plan):
        layer, media_id = (self.new or self.old)[0]
        track = LAYER_TRACK.get(layer.type, "effects")
        if media_id is None:
            return Spot(track, layer.start, layer.end)
        there = _spot(plan, media_id, layer.start, layer.end)
        return replace(there, track=track)

    def ids(self, plan):
        there = {l.id for l in plan.layers}
        keys = {content(l, m) for l, m in self.new}
        owners = {e.id: e.media_id for e in plan.video}
        named = [l.id for l, _ in self.new if l.id in there]
        return named or [l.id for l in plan.layers if content(l, owners.get(l.clip_id)) in keys]


def _owner(plan: EditPlan, layer: LayerEdit, media_id: str) -> str | None:
    middle = (layer.start + layer.end) / 2
    if layer.type == "caption":
        middle = (layer.settings.words[0].start + layer.settings.words[0].end) / 2
    holding = [e for e in plan.video if e.media_id == media_id and e.start - TINY <= middle <= e.end + TINY]
    return next((e.id for e in holding if e.id == layer.clip_id), holding[0].id if holding else None)


def content(layer: LayerEdit, media_id: str | None) -> tuple:
    """What a layer is, without its id and without who made it."""
    settings = layer.settings.model_copy(update={"after": ""}) if layer.type == "caption" else layer.settings
    return layer.type, media_id, round(layer.start, 3), round(layer.end, 3), layer.enabled, settings.model_dump_json()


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
            more, plan = _video_steps(plan, after)
            steps += more
            if plan.format != after.format:
                steps.append(Shape(Agent.DIRECTOR, _shape_text(after.format), after.format))
            for step in _layer_steps(plan, after):
                plan = step.do(plan) or plan
                steps.append(step)
            if same_edit(plan.changed(format=after.format), after):
                return steps
        except _Hard:
            continue
    return [_Whole(Agent.DIRECTOR, "Putting the edit together", after)]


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
    files = len({clip.media_id for clip in video})
    step = Start(Agent.DIRECTOR, f"Putting {'the video' if files == 1 else f'{files} files'} on the timeline", video)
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
            clip = Clip(media_id=media_id, start=start, end=end)
            follows = [e for e in after.video if e.media_id in there]
            last = follows and after.video.index(follows[-1]) < next(n for n, e in enumerate(after.video) if e.media_id == media_id)
            if not last:
                raise _Hard
            step = _Add(Agent.DIRECTOR, "Adding a file at the end", clip)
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

    def do(self, plan):
        return with_video(plan, (*plan.video, self.clip))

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
    if "speed" in changed:
        return {"text": f"Setting the speed to {new.speed:g}x"}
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
    return "Making it a vertical reel" if shape.height > shape.width else "Changing the shape of the video"


def _frame_steps(old: list, new: list) -> list[Step]:
    """All framing at once: with one step for every clip, a reel would take minutes."""
    if not old and not new:
        return []
    moves = any(len(l.settings.path) > 1 for l, _ in new)
    text = "Removing the framing" if not new else "Following the face" if moves else "Choosing the frame"
    return [Layers(Agent.EFFECTS, text, tuple(old), tuple(new))]


def _other_steps(old: list, new: list) -> list[Step]:
    steps = _frame_steps(*([p for p in part if p[0].type == "reframe"] for part in (old, new)))
    old, new = ([p for p in part if p[0].type != "reframe"] for part in (old, new))
    left = list(old)
    for layer, media_id in new:
        was = next((o for o in left if o[0].id == layer.id), None) or next(
            (o for o in left if o[0].type == layer.type and o[1] == media_id and o[0].start < layer.end and o[0].end > layer.start), None)  # fmt: skip
        if was:
            left.remove(was)
        text = f"Changing {LAYER_NAME[layer.type]}" if was else NEW_LAYER.get(layer.type, f"Adding {LAYER_NAME[layer.type]}")
        if layer.type == "zoom" and not was and layer.reason.startswith("“"):
            text = f"Zooming in on {layer.reason[: layer.reason.find('”') + 1]}"
        steps.append(Layers(LAYER_AGENT[layer.type], text, (was,) if was else (), ((layer, media_id),)))
    gone = [Layers(LAYER_AGENT[l.type], f"Removing {LAYER_NAME[l.type]}", ((l, m),)) for l, m in left]
    return gone + steps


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
    return [(m, round(a, 3), round(b, 3), s) for m, a, b, s in playing], layers, plan.format


def _count(number: int, name: str) -> str:
    return f"{number} {name}" + ("" if number == 1 else "s")


def _short(text: str) -> str:
    return text if len(text) <= 40 else text[:38].rstrip() + "…"
