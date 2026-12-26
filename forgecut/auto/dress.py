"""What a genre does with an edit besides cutting it: slow motion, transitions, colors, and a scare.

A transition is only put where the scene changes, and two strong effects are never close together.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np

from ..analysis.result import MOTION_STEP, Analysis
from ..fx.passing import KINDS as PASSINGS
from ..genres.genre import Genre, Transitions
from ..plan.edits import split
from ..plan.effects import color_of, longest_transition, set_color, transition_at, transition_of, zoom_at
from ..plan.schema import Agent, Caption, Clip, Cut, CutSettings, EditPlan, Kept, MadeBy, new_id
from ..plan.timing import Arrangement, Placed, passage_of, plays, span
from ..project.model import MediaItem
from ..render.colors import changes_nothing

GAP = 2.5  # seconds at least between two strong effects
GENTLE = ("stretch", "film", "reveal", "cover", "light_leak", "burn", "lens", "ripple")
STRONG = ("fade_white", *(k.id for k in PASSINGS.values() if k.group in ("move", "camera", "light") and k.id not in GENTLE))
AUTO = {"made_by": MadeBy.AUTO, "locked": False}
NEAR = 0.6  # seconds; a clip is not divided closer to its edges
FILM = 24  # pictures per second; slow motion with fewer would stutter
SLOWER = 0.85  # less slow than this isn't seen as slow motion
JUMP = 0.4  # seconds that are cut out just before the scare


def pick(weights: dict[str, float], number: int) -> str:
    """The kind for the `number`-th time, so that all of them are used as often as they should be."""
    total, used = sum(weights.values()), dict.fromkeys(weights, 0)
    chosen = ""
    for n in range(number + 1):
        chosen = max(weights, key=lambda k: weights[k] / total * (n + 1) - used[k])
        used[chosen] += 1
    return chosen


# Slow motion


def unslowed(video: Sequence[Clip | Cut]) -> tuple[Clip | Cut, ...]:
    """Without the slow motion of the last time."""
    return tuple(
        e.model_copy(update={"settings": e.settings.model_copy(update={"speed": 1}), "agent": Agent.CUTTER, "reason": ""}) if _is_slowed(e) else e for e in video
    )


def _is_slowed(edit: Clip | Cut) -> bool:
    return edit.type == "clip" and edit.made_by == MadeBy.AUTO and edit.agent == Agent.EFFECTS and not edit.locked and edit.settings.speed < 1 and Placed(edit, 0).pace is None


def slow_down(video: Sequence[Clip | Cut], media: dict[str, MediaItem], found: dict[str, Analysis], speed: float, most: float | None) -> tuple[Clip | Cut, ...]:
    """Every second shot without speech, when the file has enough pictures for it. `most` is how long the video may get."""
    done, turn = list(video), 0
    length = sum(Placed(e, 0).length for e in video if plays(e))
    for number, edit in enumerate(video):
        item = media.get(edit.media_id)
        if edit.type != "clip" or not plays(edit) or edit.locked or item is None or item.kind != "video" or edit.settings.speed != 1 or Placed(edit, 0).pace or edit.end - edit.start < 1.2:
            continue
        slow = max(speed, FILM / item.fps) if item.fps else 1
        if slow > SLOWER or _talks(edit, found):
            continue
        turn += 1
        more = (edit.end - edit.start) * (1 / slow - 1)
        if turn % 2 and (most is None or length + more <= most * 1.03):
            settings = edit.settings.model_copy(update={"speed": round(slow, 3)})
            done[number] = edit.model_copy(update={"settings": settings, "made_by": MadeBy.AUTO, "agent": Agent.EFFECTS, "reason": "Slow motion, because nobody talks here"})
            length += more
    return tuple(done)


def _talks(edit: Clip | Cut, found: dict[str, Analysis]) -> bool:
    known = found.get(edit.media_id)
    return bool(known and known.transcript and any(w.end > edit.start and w.start < edit.end for w in known.transcript.words))


# The scare


@dataclass(frozen=True)
class Scare:
    media_id: str
    moment: float  # of the source


def find_scare(parts: Sequence, found: dict[str, Analysis]) -> Scare | None:
    """Where suddenly the most happens. `parts` are stretches of files. Not in the first seconds: a scare needs time before it."""
    best = [(much, part.media_id, moment) for n, part in enumerate(parts)
            for moment, much in peaks(found.get(part.media_id), part.start + (1.5 if n else 3), part.end - 0.8)]  # fmt: skip
    if not best:
        return None
    _, media_id, moment = max(best, key=lambda b: b[0])
    return Scare(media_id, moment)


def around(scare: Scare) -> Kept:
    """What has to be seen for it: the quiet before, and what happens."""
    return Kept(media_id=scare.media_id, start=max(0, scare.moment - 2.5), end=scare.moment + 2)


def jump_to(video: Sequence[Clip | Cut], scare: Scare, found: dict[str, Analysis], kept: Sequence[Kept] = ()) -> tuple[Clip | Cut, ...]:
    """A sudden cut to that moment. Never through a word, and not through what the user brought back."""
    before, moment = scare.moment - JUMP, scare.moment
    number = next((n for n, e in enumerate(video) if e.type == "clip" and plays(e) and not e.locked and e.media_id == scare.media_id and e.start + 0.5 < before and e.end > moment + 0.4), None)
    if number is None:
        return tuple(video)
    edit, spoken = video[number], found[scare.media_id].transcript
    said = spoken and any(w.end > before and w.start < moment for w in spoken.words)
    if said or any(k.media_id == edit.media_id and k.start < moment and k.end > before for k in kept):
        return tuple(video)
    gone = Cut(media_id=edit.media_id, start=before, end=moment, made_by=MadeBy.AUTO, agent=Agent.CUTTER, reason="A sudden cut, right at the scare",
               settings=CutSettings(clip=None if edit.settings == type(edit.settings)() else edit.settings))  # fmt: skip
    parts = edit.model_copy(update={"end": before}), gone, edit.model_copy(update={"id": new_id(), "start": moment})
    return (*video[:number], *parts, *video[number + 1 :])


def peaks(known: Analysis | None, start: float, end: float, least: float = 3.0) -> list[tuple[float, float]]:
    """The moments where the picture moves this many times as much as usual, with how much. Not where the scene changes."""
    if known is None or not known.motion:
        return []
    usual = max(0.3, float(np.median(known.motion)))
    first, last = max(0, int(np.ceil(start / MOTION_STEP))), min(len(known.motion), int(end / MOTION_STEP) + 1)
    done = []
    for step in range(first, last):
        moment = step * MOTION_STEP
        if known.motion[step] >= usual * least and start <= moment <= end and not any(abs(c - moment) < 0.6 for c in known.cuts or ()):
            done.append((moment, known.motion[step] / usual))
    return done


def show_scare(plan: EditPlan, scare: Scare, strength: float) -> EditPlan:
    at = _out(plan, scare)
    made = zoom_at(plan, at, 0.9, {"style": "punch", "strength": round(max(1.35, strength), 3)}, agent=Agent.EFFECTS, reason="The scare", **AUTO) if at is not None else None
    return made[0] if made else plan


def _out(plan: EditPlan, scare: Scare) -> float | None:
    clip = next((c for c in Arrangement(plan).clips if c.edit.media_id == scare.media_id and c.edit.start - 1e-3 <= scare.moment < c.edit.end), None)
    return clip.to_out(max(scare.moment, clip.edit.start)) if clip else None


# Transitions


@dataclass(frozen=True)
class Change:
    """The scene changes here: between two clips, or inside one."""

    at: float  # in the finished video
    clip_id: str  # the clip after it, or the one it is in
    moment: float | None = None  # of the source, inside a clip


def scene_changes(plan: EditPlan, found: dict[str, Analysis], media: dict[str, MediaItem]) -> list[Change]:
    order, done = Arrangement(plan), []
    for number, clip in enumerate(order.clips):
        known = found.get(clip.edit.media_id)
        cuts = known.cuts or () if known else ()
        half = 0.5 / (media[clip.edit.media_id].fps or 30)
        before = order.clips[number - 1] if number else None
        if before and not (before.edit.locked or clip.edit.locked):
            a, b = before.edit, clip.edit
            if a.media_id != b.media_id or b.start < a.end - 1 or any(a.end - half <= c <= b.start + half for c in cuts):
                done.append(Change(clip.at, clip.id))
        if clip.edit.type == "clip" and not clip.edit.locked:
            done += [Change(clip.to_out(c), clip.id, c) for c in cuts if clip.edit.start + NEAR < c < clip.edit.end - NEAR]
    return done


def add_transitions(plan: EditPlan, media: dict[str, MediaItem], found: dict[str, Analysis], style: Transitions, ending: float = 1) -> EditPlan:
    order = Arrangement(plan)
    if not order.clips:
        return plan
    more = {"agent": Agent.EFFECTS, **AUTO}
    first, last = order.clips[0], order.clips[-1]
    if style.opening and not first.edit.locked and transition_of(plan, first.id) is None:
        plan, _ = transition_at(plan, first.id, style.opening, "start", min(style.edge_length, order.length / 3), reason="The video begins softly", **more)
    if style.closing and not last.edit.locked and transition_of(plan, last.id, "end") is None:
        plan, _ = transition_at(plan, last.id, style.closing, "end", min(style.edge_length, order.length / 3), reason="The video ends softly", **more)
    if not style.kinds or not style.share:
        return plan
    times = [p.cut for l in plan.layers if l.type == "transition" and l.locked and l.enabled and (p := passage_of(l, order))]
    passed = count = 0
    for change in scene_changes(plan, found, media):
        kind = pick(style.kinds, count)
        gap = max(style.every, GAP if kind in STRONG else 0) * _pace(ending, change.at, order.length)
        if any(abs(change.at - t) < max(gap, GAP if kind in STRONG else 0) for t in times):
            continue
        passed += 1
        if int(passed * style.share + 1e-6) == int((passed - 1) * style.share + 1e-6) and count:  # not all of them, but always the first
            continue
        plan, clip_id = _divided(plan, change)
        if transition_of(plan, clip_id) is not None:
            continue
        new, layer_id = transition_at(plan, clip_id, kind, "start", style.length, reason="The scene changes here", **more)
        layer = next(l for l in new.layers if l.id == layer_id)
        room = longest_transition(passage_of(layer, Arrangement(new))) * 0.9
        if room < 0.15:
            continue
        if room < style.length:
            layer = layer.model_copy(update={"end": layer.start + room})
            new = new.changed(layers=tuple(layer if l.id == layer_id else l for l in new.layers))
        plan, count = new, count + 1
        times.append(change.at)
    return plan


def _divided(plan: EditPlan, change: Change) -> tuple[EditPlan, str]:
    """The clip that starts where the scene changes."""
    if change.moment is None:
        return plan, change.clip_id
    media_id = next(e.media_id for e in plan.video if e.id == change.clip_id)
    owner = next(e for e in plan.video if e.media_id == media_id and plays(e) and e.start < change.moment < e.end)
    plan = split(plan, owner.id, change.moment)
    return plan, next(e.id for e in plan.video if e.media_id == media_id and plays(e) and abs(e.start - change.moment) < 1e-6)


def _pace(ending: float, at: float, length: float) -> float:
    return 1 + (ending - 1) * at / max(length, 0.1)


def pace(ending: float, length: float) -> Callable[[float], float]:
    """How long things take at a moment of the video, compared with its start."""
    return lambda at: _pace(ending, at, length)


def strong_moments(plan: EditPlan) -> list[float]:
    """Where a strong effect is already."""
    order = Arrangement(plan)
    done = [p.cut for l in plan.layers if l.type == "transition" and l.enabled and l.settings.kind in STRONG and (p := passage_of(l, order))]
    return done + [s[0] for l in plan.layers if l.type == "zoom" and l.enabled and l.settings.style == "punch" and (s := span(l, order))]


# Colors and subtitles


def add_colors(plan: EditPlan, genre: Genre) -> EditPlan:
    if color_of(plan) is not None or changes_nothing(genre.colors) and not genre.colors.vignette and not genre.colors.grain:
        return plan
    return set_color(plan, genre.colors.model_dump(), agent=Agent.COLOR, reason=f"The colors of {genre.name}"[:200], **AUTO)[0]


def important_captions(captions: Sequence[Caption], share: float, score: Callable[[Caption], float]) -> list[Caption]:
    """Only the lines that matter most. A line that was divided stays together."""
    if share >= 1 or not captions:
        return list(captions)
    lines: list[list[Caption]] = []
    for caption in captions:
        if lines and (caption.settings.after or caption.settings.joined):
            lines[-1].append(caption)
        else:
            lines.append([caption])
    order = sorted(range(len(lines)), key=lambda n: -max(map(score, lines[n])))
    keep = set(order[: max(1, round(len(lines) * share))])
    return [c for n, line in enumerate(lines) if n in keep for c in line]
