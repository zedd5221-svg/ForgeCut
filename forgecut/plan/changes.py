"""What is different between two plans, in plain words. For the chat, which lists what the AI changed."""

from bisect import bisect_left
from dataclasses import dataclass

from .describe import clip_text, cut_text, layer_text, shape_text
from .schema import EditPlan
from .timing import Arrangement, Placed, plays

LOOK = ("style", "font", "size", "color", "highlight", "outline", "x", "y")


@dataclass(frozen=True)
class Change:
    kind: str
    text: str
    ids: tuple[str, ...]  # in the new plan
    at: float  # in the finished video


def changes(before: EditPlan, after: EditPlan, names: dict[str, str]) -> list[Change]:
    old, new = Arrangement(before), Arrangement(after)
    done = [*_cuts(before, after, new), *_clips(old, new), *_captions(before, after, new), *_others(before, after, new, names)]
    return sorted(done, key=lambda c: c.at)


def _cuts(before: EditPlan, after: EditPlan, new: Arrangement) -> list[Change]:
    known, done, at = {e.id: e for e in before.video}, [], 0.0
    for edit in after.video:
        if plays(edit):
            at = new.clip(edit.id).until
        elif edit.id not in known or plays(known[edit.id]):
            text = cut_text(edit) if edit.type == "cut" else "Clip turned off"
            done.append(Change("cut", text + (f": {edit.reason}" if edit.reason else ""), (edit.id,), at))
    return done


def _home(clip: Placed, order: Arrangement) -> Placed | None:
    """The clip that had this part before."""
    middle = (clip.edit.start + clip.edit.end) / 2
    same = [c for c in order.clips if c.edit.media_id == clip.edit.media_id and c.edit.start - 0.01 <= middle <= c.edit.end + 0.01]
    return next((c for c in same if c.id == clip.id), same[0] if same else None)


def _clips(old: Arrangement, new: Arrangement) -> list[Change]:
    done, homes = [], []
    for clip in new.clips:
        home = _home(clip, old)
        if home is None:
            done.append(Change("clip", f"Plays again, {clip.length:.1f} s", (clip.id,), clip.at))
            continue
        homes.append((home.to_out(max(clip.edit.start, home.edit.start)), clip))
        if clip.settings != home.settings:
            text = clip_text(clip.settings)
            done.append(Change("clip", "Back to a normal clip" if text == "Clip" else text, (clip.id,), clip.at))
    stay = longest_rise([at for at, _ in homes])
    done += [Change("move", f"Moved from {_clock(at)}", (clip.id,), clip.at) for n, (at, clip) in enumerate(homes) if n not in stay]
    return done


def longest_rise(values: list[float]) -> set[int]:
    """The places of the most values that are still in order. The other ones were moved."""
    ends: list[float] = []
    where: list[int] = []
    before = [-1] * len(values)
    for n, value in enumerate(values):
        at = bisect_left(ends, value)
        before[n] = where[at - 1] if at else -1
        ends[at : at + 1], where[at : at + 1] = [value], [n]
    found, n = set(), where[-1] if where else -1
    while n >= 0:
        found.add(n)
        n = before[n]
    return found


def _captions(before: EditPlan, after: EditPlan, new: Arrangement) -> list[Change]:
    old = {l.id: l for l in before.layers if l.type == "caption"}
    now = [l for l in after.layers if l.type == "caption"]
    if not old and now:
        return [Change("caption", f"Made {_count(len(now), 'subtitle')}", tuple(l.id for l in now), _at(now[0], new))]
    if old and not now:
        return [Change("caption", "Deleted the subtitles", (), 0.0)]
    done, looks = [], []
    look = {tuple(getattr(l.settings, name) for name in LOOK) for l in old.values()}
    for layer in now:
        was = old.get(layer.id)
        mine = tuple(getattr(layer.settings, name) for name in LOOK)
        if was is None:
            if mine not in look:
                looks.append(layer)
            continue
        a, b = " ".join(w.text for w in was.settings.words), " ".join(w.text for w in layer.settings.words)
        if a != b and layer.settings.style == was.settings.style and not (a in b or b in a and layer.made_by == was.made_by):
            done.append(Change("caption", f"“{_short(a)}” is now “{_short(b)}”", (layer.id,), _at(layer, new)))
        elif mine != tuple(getattr(was.settings, name) for name in LOOK):
            looks.append(layer)
    if looks:
        done.append(Change("caption", f"New look for {_count(len(looks), 'subtitle')}", tuple(l.id for l in looks), _at(looks[0], new)))
    return done


def _others(before: EditPlan, after: EditPlan, new: Arrangement, names: dict[str, str]) -> list[Change]:
    old = {l.id: l for l in before.layers if l.type != "caption"}
    done, frames = [], []
    for layer in after.layers:
        if layer.type == "caption":
            continue
        was = old.pop(layer.id, None)
        if was is None or was.settings != layer.settings or (was.enabled != layer.enabled) or abs(was.start - layer.start) + abs(was.end - layer.end) > 0.02:
            if layer.type == "reframe":
                frames.append(layer)
            else:
                first = bool(new.clips) and layer.clip_id == new.clips[0].id
                done.append(Change(layer.type, layer_text(layer, names, first), (layer.id,), _at(layer, new)))
    if before.format != after.format:
        old = {i: l for i, l in old.items() if l.type != "reframe"}  # they go with the shape
        shape = shape_text(after.format)
        done.append(Change("reframe", f"Now {'a ' if 'reel' in shape else ''}{shape}" if shape else "The shape of the video changed", tuple(l.id for l in frames), 0.0))
    elif frames:
        done.append(Change("reframe", f"New framing in {_count(len(frames), 'clip')}", tuple(l.id for l in frames), _at(frames[0], new)))
    if old:
        done.append(Change("deleted", f"Deleted {_count(len(old), 'effect')}", (), 0.0))
    return done


def _at(layer, order: Arrangement) -> float:
    if layer.clip_id is None:
        return layer.start
    clip = order.clip(layer.clip_id)
    return clip.to_out(min(max(layer.start, clip.edit.start), clip.edit.end)) if clip else 0.0


def _short(text: str) -> str:
    return text if len(text) <= 34 else text[:32].rstrip() + "…"


def _clock(seconds: float) -> str:
    return f"{int(seconds // 60)}:{seconds % 60:04.1f}"


def _count(number: int, name: str) -> str:
    return f"{number} {name}" + ("" if number == 1 else "s")
