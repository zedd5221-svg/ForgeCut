"""Looks for mistakes in the edit that are easy to miss: words that are cut in half, subtitles
that are out of sync or can't be read, black pictures, jumps in the volume, missing files.
At the end come the overlays that are still stand-ins. Those are no mistakes, only something the user can do.

`find_problems` only looks. `fix_problem` gives back a new plan.
"""

import re
import statistics
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from difflib import SequenceMatcher

import numpy as np

from ..analysis.result import FACE_STEP, MOTION_STEP, Analysis
from ..captions.edits import set_times
from ..captions.layout import lay_out_shown
from ..captions.shown import Shown, in_clip, on_picture, shown_captions
from ..fx import SAFE_FLASHES, flashes, name_of
from ..fx.kinds import calmer
from ..graphics.layout import seen_on
from ..plan.edits import delete, remove_parts, set_clips, trim
from ..plan.effects import set_layers
from ..plan.layers import caption_with
from ..plan.schema import WITH_FILE, Caption, CaptionSettings, EditPlan, Format, Word
from ..plan.timing import Arrangement, Placed, frames_of, overlays_of, pages_of, source_time, span
from ..project.model import MediaItem
from ..render.colors import read_cube
from ..render.picture import layers_by_clip, shot_of
from ..render.sound import RATE, Extra, Mixer

INSIDE = 0.06  # seconds a cut may be inside a word: the times of words are not more exact
LATE = 0.35  # seconds; from here on everyone sees that a subtitle is out of sync
UNSURE = 0.45
SHORT = 0.25  # seconds; a shorter clip is only a flash
STILL = 0.02  # a picture that moves less than this is frozen; also a camera that stands still moves more
FROZEN = 2.0
JUMP = 10.0  # decibels
QUIET = -45.0
TALL_TOP, TALL_BOTTOM = 0.08, 0.83  # a phone app puts its buttons over the rest of a vertical video

TITLES = {
    "missing": "File not found", "look": "Color look not found", "word": "Cut inside a word", "sync": "Subtitle out of sync", "overlap": "Two subtitles at once",
    "area": "Text where it can't be read", "face": "Text over a face", "unsure": "Maybe not the right word", "black": "Black picture",
    "frozen": "Frozen picture", "short": "Very short clip", "loud": "The volume jumps", "flash": "Flashing light", "stand_in": "Stand-in to replace",
}  # fmt: skip


@dataclass(frozen=True)
class Problem:
    kind: str
    at: float  # in seconds of the finished video
    ids: tuple[str, ...]  # the edits it is about
    detail: str
    key: str  # stays the same after other changes, so an ignored problem stays ignored
    fix: str = ""  # what the button says. Empty when only the user can fix it
    data: tuple = ()

    @property
    def title(self) -> str:
        return TITLES[self.kind]


def find_problems(plan: EditPlan, media: dict[str, MediaItem], found: dict[str, Analysis | None], shape: Format, missing: set[str] = frozenset(),
                  sounds: dict[str, np.ndarray] | None = None, extra: dict[str, Extra] | None = None, stopped: Callable[[], bool] = lambda: False) -> list[Problem]:  # fmt: skip
    """`missing` are the files that are gone. `sounds` are the unpacked sounds, for the volume."""
    order = Arrangement(plan)
    known = {m: a for m, a in found.items() if a is not None}
    problems: list[Problem] = []
    for look in (
        lambda: _missing(order, plan, media, missing), lambda: _lost_looks(plan, order), lambda: _cut_words(order, known), lambda: _out_of_sync(plan, known), lambda: _overlaps(order),
        lambda: _unreadable(plan, order, shape), lambda: _over_faces(plan, order, media, known, shape), lambda: _unsure(order), lambda: _dark_and_still(order, known),
        lambda: _short(order), lambda: _jumps(order, sounds or {}, extra), lambda: _flashing(order, plan), lambda: _stand_ins(order),
    ):  # fmt: skip
        if stopped():
            return []
        problems += look()
    return sorted(problems, key=lambda p: (p.kind != "missing", p.kind == "stand_in", p.at))


def _missing(order: Arrangement, plan: EditPlan, media, missing: set[str]) -> list[Problem]:
    done = []
    for media_id in sorted(missing & plan.media_ids()):
        first = next(((c.at, c.id) for c in order.clips if c.edit.media_id == media_id), None) or next(
            ((there[0], l.id) for l in plan.layers if _uses(l, media_id) and (there := span(l, order))), None)  # fmt: skip
        name = media[media_id].path.name if media_id in media else "A file"
        done.append(Problem("missing", first[0] if first else 0, (first[1],) if first else (), f"{name} was moved, renamed or deleted.", f"missing {media_id}", "Locate file…", (media_id,)))
    return done


def _uses(layer, media_id: str) -> bool:
    if layer.type == "effect":
        return media_id in layer.settings.files()
    return layer.type in WITH_FILE and layer.settings.media_id == media_id


def _lost_looks(plan: EditPlan, order: Arrangement) -> list[Problem]:
    """A .cube file that isn't in the app's folder any more. The picture then has no look."""
    done = []
    for layer in plan.layers:
        if layer.type == "color" and layer.enabled and layer.settings.look == "custom" and (there := span(layer, order)) and read_cube(layer.settings.lut) is None:
            name = layer.settings.lut or "The file"
            done.append(Problem("look", there[0], (layer.id,), f"{name} was moved or deleted, so its colors are not shown. Add it again in the Inspector.", f"look {layer.settings.lut}", "Use no look", (layer.id,)))
    return done


def _flashing(order: Arrangement, plan: EditPlan) -> list[Problem]:
    done = []
    for layer in plan.layers:
        if layer.type == "effect" and layer.enabled and not plan.tracks.fx.hidden and (there := span(layer, order)) and (many := flashes(layer.settings)) > SAFE_FLASHES + 0.05:
            text = f"{name_of(layer.settings.kind)} flashes {many:.0f} times in a second. More than {SAFE_FLASHES} can be dangerous for people with epilepsy."
            done.append(Problem("flash", there[0], (layer.id,), text, f"flash {layer.settings.kind} {many:.1f}", "Make it slower", (layer.id,)))
    return done


def _stand_ins(order: Arrangement) -> list[Problem]:
    """One for everything that is shown, also when it is there more than once."""
    groups: dict[str, list] = defaultdict(list)
    for over in overlays_of(order):
        if over.layer.settings.stand_in:
            groups[over.layer.settings.shows.lower() or over.layer.id].append(over)
    done = []
    for name, overs in groups.items():
        shows, many = overs[0].layer.settings.shows, f" It is there {len(overs)} times." if len(overs) > 1 else ""
        what = f"There is no picture of “{shows}” yet, so ForgeCut drew one." if shows else "This is only a drawing."
        done.append(Problem("stand_in", overs[0].start, tuple(o.layer.id for o in overs), f"{what}{many} Put your own picture or clip there, or keep it.", f"stand-in {name}", "Choose a file…"))
    return done


def _goes_on(a: Placed | None, b: Placed | None) -> bool:
    """Nothing was removed between them."""
    return bool(a and b) and a.edit.media_id == b.edit.media_id and abs(a.edit.end - b.edit.start) < 0.01


def _cut_words(order: Arrangement, found: dict[str, Analysis]) -> list[Problem]:
    done = []
    for number, clip in enumerate(order.clips):
        text = found.get(clip.edit.media_id)
        if not text or not text.transcript:
            continue
        words = text.transcript.words
        before = order.clips[number - 1] if number else None
        after = order.clips[number + 1] if number + 1 < len(order.clips) else None
        for side, edge, whole in (("start", clip.edit.start, _goes_on(before, clip)), ("end", clip.edit.end, _goes_on(clip, after))):
            if whole:
                continue
            for word in _around(words, edge):
                if word.start + INSIDE < edge < word.end - INSIDE:
                    heard = (word.end - edge if side == "start" else edge - word.start) / (word.end - word.start)
                    better = (word.start if side == "start" else word.end) if heard >= 0.5 else (word.end if side == "start" else word.start)
                    done.append(Problem("word", clip.at if side == "start" else clip.until, (clip.id,), f'The cut goes through "{word.text.strip()}".',
                                        f"word {clip.edit.media_id} {word.start:.2f} {side}", "Move the cut", (clip.id, side, better)))  # fmt: skip
    return done


def _around(words, moment: float) -> list:
    low, high = 0, len(words)
    while low < high:
        middle = (low + high) // 2
        low, high = (middle + 1, high) if words[middle].end < moment else (low, middle)
    return words[low : low + 2]


def _plain(text: str) -> str:
    return re.sub(r"\W+", "", text).lower()


def _out_of_sync(plan: EditPlan, found: dict[str, Analysis]) -> list[Problem]:
    order, done = Arrangement(plan), []
    spoken = {m: a.transcript.words for m, a in found.items() if a.transcript}
    owners = {clip.id: clip for clip in order.clips}
    for caption in plan.layers:
        clip = owners.get(caption.clip_id) if caption.type == "caption" and caption.enabled else None
        if clip is None or clip.edit.media_id not in spoken:
            continue
        words = caption.settings.words
        near = [w for w in spoken[clip.edit.media_id] if caption.start - 4 < w.start < caption.end + 4]
        match = SequenceMatcher(None, [_plain(w.text) for w in words], [_plain(w.text) for w in near], autojunk=False)
        late = [words[a + n].start - near[b + n].start for a, b, size in match.get_matching_blocks() for n in range(size)]
        if len(late) < max(1, len(words) * 0.5) or (len(words) == 1 and len(_plain(words[0].text)) < 4):
            continue
        shift = statistics.median(late)
        shift, late = shift / clip.speed_at(caption.start), shift
        if abs(shift) > LATE:
            how = f"{abs(shift):.1f} seconds too {'late' if shift > 0 else 'early'}"
            done.append(Problem("sync", clip.to_out(max(clip.edit.start, caption.start)), (caption.id,), f'"{_brief(caption)}" is {how}.',
                                f"sync {caption.id} {late:.1f}", "Put it back", (caption.id, shift)))  # fmt: skip
    return done


def _brief(caption: Caption | Shown) -> str:
    text = caption.text if isinstance(caption, Shown) else " ".join(w.text for w in caption.settings.words)
    return text if len(text) <= 40 else text[:38].rstrip() + "…"


def _overlaps(order: Arrangement) -> list[Problem]:
    parts = []
    clips = {clip.id: clip for clip in order.clips}
    for caption in order.plan.layers:
        if caption.type == "caption" and caption.enabled:
            if caption.clip_id is None:
                parts.append((caption.start, caption.end, caption))
            elif caption.clip_id in clips and (part := in_clip(clips[caption.clip_id], caption)):
                parts.append((part.start, part.end, caption))
    parts.sort(key=lambda p: p[0])
    done = []
    for (start, end, one), (start_two, _, two) in zip(parts, parts[1:]):
        if end - start_two > 0.2:
            done.append(Problem("overlap", start_two, (one.id, two.id), f'"{_brief(one)}" and "{_brief(two)}" are on screen together.',
                                f"overlap {one.id} {two.id}", "Shorten the first", (one.id, start_two)))  # fmt: skip
    return done


def _unreadable(plan: EditPlan, order: Arrangement, shape: Format) -> list[Problem]:
    """One problem for all subtitles that have the same place and size."""
    tall = shape.height > shape.width
    groups: dict[tuple, list[tuple[Shown, str]]] = defaultdict(list)
    for line in shown_captions(order):
        box = lay_out_shown(line, shape.width, shape.height).rect
        why = ""
        if box.left() < 0 or box.right() > shape.width or box.top() < 0 or box.bottom() > shape.height:
            why = "wide"
        elif tall and (box.top() < TALL_TOP * shape.height or box.bottom() > TALL_BOTTOM * shape.height):
            why = "buttons"
        if why:
            groups[why, line.settings.size, line.settings.y, line.settings.style].append((line, why))
    done = []
    for (why, size, y, _), lines in groups.items():
        first = lines[0][0]
        many = f"{len(lines)} subtitles are" if len(lines) > 1 else f'"{_brief(first)}" is'
        what = "too big for the picture" if why == "wide" else "where phone apps put their buttons and text"
        ids = tuple(dict.fromkeys(i for line, _ in lines for i in line.ids))
        done.append(Problem("area", first.start, ids, f"{many} {what}.", f"area {why} {size:.3f} {y:.2f} {len(lines)}", "Make it fit" if why == "wide" else "Move it", (why,)))
    return done


def over_faces(plan: EditPlan, media: dict[str, MediaItem], found: dict[str, Analysis], shape: Format) -> list[Problem]:
    """Only the subtitles that cover a face."""
    return _over_faces(plan, Arrangement(plan), media, {m: a for m, a in found.items() if a is not None}, shape)


def _over_faces(plan: EditPlan, order: Arrangement, media, found: dict[str, Analysis], shape: Format) -> list[Problem]:
    owned, firsts = layers_by_clip(order), frames_of(order, shape.fps)
    groups: dict[tuple, list[tuple[Shown, float]]] = defaultdict(list)
    pages = pages_of(order)
    for line in on_picture(order):
        number, page = order.index_at((line.start + line.end) / 2), next((p for p in pages if p.start <= (line.start + line.end) / 2 < p.end), None)
        clip = order.clips[number]
        item, known = media.get(clip.edit.media_id), found.get(clip.edit.media_id)
        if not item or not known or not known.faces:
            continue
        text = lay_out_shown(line, shape.width, shape.height).rect
        shot = shot_of(clip, item, shape, owned, plan.tracks.effects.hidden)
        moment = source_time(clip, max(firsts[number], round((line.start + line.end) / 2 * shape.fps)), shape.fps)
        covered = 0.0
        for face in known.faces[min(len(known.faces) - 1, int(moment / FACE_STEP))]:
            left, top = shot.seen(face.x, face.y, moment)
            right, bottom = shot.seen(face.x + face.w, face.y + face.h, moment)
            if page:
                corners = [seen_on(page.layer.settings, x / shape.width, y / shape.height) for x, y in ((left, top), (right, bottom))]
                if None in corners:
                    continue
                (left, top), (right, bottom) = ((x * shape.width, y * shape.height) for x, y in corners)
            wide, high = min(right, text.right()) - max(left, text.left()), min(bottom, text.bottom()) - max(top, text.top())
            if wide > 0 and high > 0:
                covered = max(covered, high / max(1.0, bottom - top))
        if covered > 0.18:  # a chin is all right
            groups[line.settings.y, line.settings.size].append((line, covered))
    done = []
    for (y, size), lines in groups.items():
        first = lines[0][0]
        many = f"{len(lines)} subtitles cover" if len(lines) > 1 else f'"{_brief(first)}" covers'
        ids = tuple(dict.fromkeys(i for line, _ in lines for i in line.ids))
        done.append(Problem("face", first.start, ids, f"{many} a face.", f"face {y:.2f} {size:.3f} {len(lines)}", "Move it", ()))
    return done


def _unsure(order: Arrangement) -> list[Problem]:
    by_id = {l.id: l for l in order.plan.layers if l.type == "caption"}
    done = []
    for line in shown_captions(order):
        words = [w for w in line.words if by_id[w.caption_id].settings.words[w.number].sure < UNSURE]
        if words and not all(by_id[i].locked for i in line.ids):
            texts = ", ".join(f'"{w.text}"' for w in words[:4])
            done.append(Problem("unsure", words[0].start, line.ids, f"The speech model was not sure about {texts}.", f"unsure {line.text}", "Check the text"))
    return done


def _dark_and_still(order: Arrangement, found: dict[str, Analysis]) -> list[Problem]:
    done = []
    for clip in order.clips:
        known = found.get(clip.edit.media_id)
        if not known:
            continue
        spans = [("black", s.start, s.end, 0.1) for s in known.black or ()] + [("frozen", a, b, FROZEN) for a, b in _frozen(known)]
        for kind, start, end, least in spans:
            a, b = max(start, clip.edit.start), min(end, clip.edit.end)
            if b - a >= least:
                done.append(Problem(kind, clip.to_out(a), (clip.id,), f"{clip.to_out(b) - clip.to_out(a):.1f} seconds of {'black' if kind == 'black' else 'a picture that does not move'}.",
                                    f"{kind} {clip.edit.media_id} {start:.1f}", "Remove it", (clip.id, a, b)))  # fmt: skip
    return done


def _frozen(known: Analysis) -> list[tuple[float, float]]:
    """Not in slideshows and screen recordings, where the picture often stands still."""
    motion = np.array(known.motion or (), float)
    if not len(motion) or np.median(motion) < 0.15:
        return []
    edges = np.flatnonzero(np.diff(np.concatenate(([0], motion < STILL, [0]))))
    return [(a * MOTION_STEP, b * MOTION_STEP) for a, b in zip(edges[::2], edges[1::2]) if (b - a) * MOTION_STEP >= FROZEN]


def _short(order: Arrangement) -> list[Problem]:
    done = []
    for number, clip in enumerate(order.clips):
        before, after = order.clips[number - 1] if number else None, order.clips[number + 1] if number + 1 < len(order.clips) else None
        if clip.length < SHORT and len(order.clips) > 1 and not _goes_on(before, clip) and not _goes_on(clip, after):
            done.append(Problem("short", clip.at, (clip.id,), f"This clip is only {clip.length:.2f} seconds long.", f"short {clip.edit.media_id} {clip.edit.start:.2f}", "Remove it", (clip.id,)))
    return done


def _level(samples: np.ndarray) -> float:
    """How loud the speech is in it, in decibels: the pauses between the words don't count."""
    step = RATE // 20
    parts = samples[: len(samples) // step * step].reshape(-1, step, 2)
    if not len(parts):
        return -120.0
    power = np.sort((parts**2).mean(axis=(1, 2)))[-max(1, len(parts) // 3) :]
    return float(10 * np.log10(max(1e-12, power.mean())))


def _jumps(order: Arrangement, sounds: dict[str, np.ndarray], extra: dict[str, Extra] | None = None) -> list[Problem]:
    if order.plan.tracks.voice.hidden or not sounds:
        return []
    mixer, done = Mixer(order, sounds, music=False, extra=extra), []
    for a, b in zip(order.clips, order.clips[1:]):
        if _goes_on(a, b) and a.settings.volume == b.settings.volume:
            continue
        if a.edit.media_id not in sounds or b.edit.media_id not in sounds or min(a.length, b.length) < 0.5:
            continue
        at, near = round(b.at * RATE), 2 * RATE
        first = min(near, round(a.length * RATE))
        before, after = _level(mixer.read(at - first, first)), _level(mixer.read(at, min(near, round(b.length * RATE))))
        if min(before, after) > QUIET and abs(after - before) > JUMP:
            how = "louder" if after > before else "quieter"
            done.append(Problem("loud", b.at, (b.id,), f"The next clip is much {how} ({abs(after - before):.0f} dB).", f"loud {b.edit.media_id} {b.edit.start:.2f}",
                                "Make them equal", (b.id, 10 ** ((before - after) / 20))))  # fmt: skip
    return done


# Fixing


def fix_problem(plan: EditPlan, problem: Problem, media: dict[str, MediaItem], shape: Format) -> EditPlan:
    """The same plan when it can't be fixed by itself."""
    data = problem.data
    if problem.kind == "word":
        clip = Arrangement(plan).clip(data[0])
        if clip is None:
            return plan
        start, end = (data[2], clip.edit.end) if data[1] == "start" else (clip.edit.start, data[2])
        return trim(plan, clip.id, start, end, media[clip.edit.media_id].duration)
    if problem.kind == "sync":
        line = next((l for l in shown_captions(Arrangement(plan), all_tracks=True) if data[0] in l.ids), None)
        return set_times(plan, line.ids, line.start - data[1], line.end - data[1]) if line else plan
    if problem.kind == "overlap":
        return _end_before(plan, *data)
    if problem.kind in ("area", "face"):
        return _move_text(plan, problem, shape)
    if problem.kind in ("black", "frozen"):
        return remove_parts(plan, [data], problem.title)
    if problem.kind == "look":
        return set_layers(plan, data, {"look": "none", "lut": ""})
    if problem.kind == "flash":
        layer = next((l for l in plan.layers if l.id == data[0]), None)
        return set_layers(plan, data, calmer(layer.settings).model_dump()) if layer else plan
    if problem.kind == "short":
        return delete(plan, data)
    if problem.kind == "loud":
        clip = Arrangement(plan).clip(data[0])
        return set_clips(plan, [data[0]], {"volume": round(min(4.0, max(0.05, clip.settings.volume * data[1])), 2)}) if clip else plan
    return plan


def _end_before(plan: EditPlan, caption_id: str, out: float) -> EditPlan:
    """The words of this subtitle are spread over the time that is left. Without time, it goes away."""
    caption = next((l for l in plan.layers if l.id == caption_id), None)
    if caption is None:
        return plan
    clip = Arrangement(plan).clip(caption.clip_id)
    limit = clip.to_source(out) if clip else out
    if limit - caption.start < 0.2:
        return plan.changed(layers=tuple(l for l in plan.layers if l.id != caption_id))
    share = (limit - caption.start) / (caption.end - caption.start)
    words = [Word(text=w.text, start=caption.start + (w.start - caption.start) * share, end=caption.start + (w.end - caption.start) * share, sure=w.sure) for w in caption.settings.words]
    shorter = caption_with(caption, words, caption.start, max(limit, words[-1].end), locked=True)
    return plan.changed(layers=tuple(shorter if l.id == caption_id else l for l in plan.layers))


def _move_text(plan: EditPlan, problem: Problem, shape: Format) -> EditPlan:
    order, ids = Arrangement(plan), set(problem.ids)
    lines = [l for l in shown_captions(order) if ids & set(l.ids)]
    if not lines:
        return plan
    changes: dict = {}
    if problem.data == ("wide",):
        size = lines[0].settings.size
        while size > 0.02 and any((box := _box(l, shape, size=size)).width() > shape.width * 0.9 or box.height() > shape.height * 0.4 for l in lines):
            size *= 0.95
        changes["size"] = round(size, 4)
        high = max(_box(l, shape, size=size).height() for l in lines) / shape.height
        changes["y"] = round(min(1 - high / 2 - 0.02, max(high / 2 + 0.02, lines[0].settings.y)), 3)
    elif problem.kind == "area":
        high = max(_box(l, shape).height() for l in lines) / shape.height
        changes["y"] = round(min(TALL_BOTTOM - high / 2 - 0.01, max(TALL_TOP + high / 2 + 0.01, lines[0].settings.y)), 3)
    else:  # from a face: down, or up when it is low already
        tall = shape.height > shape.width
        y = lines[0].settings.y
        changes["y"] = (0.78 if tall else 0.9) if y < (0.7 if tall else 0.84) else (0.14 if tall else 0.1)
    layers = tuple(
        l.model_copy(update={"settings": CaptionSettings.model_validate(l.settings.model_dump() | changes)}) if l.id in ids else l for l in plan.layers
    )
    return plan.changed(layers=layers)


def _box(line: Shown, shape: Format, **changes):
    from dataclasses import replace

    settings = line.settings.model_copy(update=changes)
    return lay_out_shown(replace(line, settings=settings), shape.width, shape.height).rect
