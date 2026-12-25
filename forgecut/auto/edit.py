"""Auto Edit: turns what the analysis found into a new edit plan.

It is plain calculation without files or a window, so the same input always gives the
same edits.
"""

from collections.abc import Callable
from dataclasses import dataclass

from ..analysis.result import Analysis
from ..captions.look import look_for, look_of, style_of
from ..captions.shown import shown_captions
from ..plan.layers import settle
from ..plan.schema import Agent, CaptionSettings, Clip, ClipSettings, Cut, CutSettings, EditPlan, Kept, MadeBy
from ..plan.timing import Arrangement, format_of, plays
from ..project.model import MediaItem
from .best import Piece, fit_length
from .cutter import Removal, find_removals
from .subtitles import make_captions

TARGETS = (15, 30, 60, 90)
Fits = Callable[[list[str], CaptionSettings, int, int], bool]


@dataclass(frozen=True)
class Options:
    cut: bool = True
    strength: str = "normal"
    target: int | None = None  # seconds; None keeps the full length
    subtitles: bool = True
    style: str = "highlight"
    keep_manual: bool = True  # False starts over from the original files


@dataclass(frozen=True)
class Report:
    before: float
    after: float
    cuts: int
    captions: int


@dataclass(frozen=True)
class _Region:
    """A stretch of one file that Auto Cut may divide in its own way."""

    media_id: str
    start: float
    end: float
    settings: ClipSettings = ClipSettings()


def auto_edit(plan: EditPlan, media: dict[str, MediaItem], found: dict[str, Analysis], options: Options, fits: Fits,
              dictionary: dict[str, str] | None = None) -> EditPlan:  # fmt: skip
    """`plan` must have at least one clip; `media` and `found` cover every file in it."""
    kept = plan.kept if options.keep_manual else ()
    parts = _regions(plan) if options.keep_manual else _originals(plan, media)
    cut = options.cut and not plan.tracks.video.locked
    subtitles = options.subtitles and not plan.tracks.subtitles.locked
    if plan.tracks.video.locked:
        video = plan.video
    elif cut:
        video = _cut(parts, found, options, kept)
    elif options.keep_manual:
        video = plan.video
    else:
        video = tuple(Clip(media_id=p.media_id, start=p.start, end=p.end, made_by=MadeBy.AUTO) for p in parts)
    layers = plan.layers if options.keep_manual or plan.tracks.subtitles.locked else ()
    if subtitles:
        layers = tuple(l for l in layers if l.type != "caption" or l.locked)
    layers = settle(layers, plan.video, video)
    if subtitles:
        shape = format_of(EditPlan(format=plan.format, video=video), media.get)
        look = look_for(options.style, shape.height > shape.width)
        if options.keep_manual:  # also the font, size and colors the user gave this style
            before = (l.settings for l in plan.layers if l.type == "caption" and not l.locked and l.settings.style == options.style)
            look = next((look_of(settings) for settings in before), look)
        example = CaptionSettings.model_construct(**look, words=())
        captions = make_captions(video, found, look, lambda texts: fits(texts, example, shape.width, shape.height), style_of(options.style).most_words,
                                 dictionary, tuple(l for l in layers if l.type == "caption"))  # fmt: skip
        layers = (*layers, *captions)
    return plan.changed(video=video, layers=tuple(layers), kept=kept)


def report(plan: EditPlan, media: dict[str, MediaItem]) -> Report:
    used, order = dict.fromkeys(edit.media_id for edit in plan.video), Arrangement(plan)
    return Report(
        before=sum(media[m].duration for m in used if m in media),
        after=order.length,
        cuts=sum(edit.type == "cut" and edit.enabled for edit in plan.video),
        captions=len(shown_captions(order)),
    )


def _originals(plan: EditPlan, media: dict[str, MediaItem]) -> list[_Region]:
    return [_Region(m, 0, media[m].duration) for m in dict.fromkeys(edit.media_id for edit in plan.video)]


def _regions(plan: EditPlan) -> list[_Region | Clip | Cut]:
    """Locked clips and cuts stay as they are. What lies between them is put back together, to be cut again."""
    parts: list[_Region | Clip | Cut] = []
    for edit in plan.video:
        if edit.locked:
            parts.append(edit)
            continue
        last = parts[-1] if parts else None
        settings = edit.settings if edit.type == "clip" else edit.settings.clip
        if isinstance(last, _Region) and last.media_id == edit.media_id and abs(last.end - edit.start) < 0.001 and settings in (None, last.settings):
            parts[-1] = _Region(last.media_id, last.start, edit.end, last.settings)
        else:
            parts.append(_Region(edit.media_id, edit.start, edit.end, settings or ClipSettings()))
    return parts


def _cut(parts: list[_Region | Clip | Cut], found: dict[str, Analysis], options: Options, kept: tuple[Kept, ...]) -> tuple[Clip | Cut, ...]:
    removals: list[list[Removal]] = [
        _spare(find_removals(found.get(p.media_id, Analysis()), p.start, p.end, options.strength), p.media_id, kept) if isinstance(p, _Region) else []
        for p in parts
    ]
    if options.target:
        _shorten(parts, removals, found, options.target)
    video: list[Clip | Cut] = []
    for part, gone in zip(parts, removals):
        video += _divide(part, gone) if isinstance(part, _Region) else [part]
    return tuple(video)


def _spare(removals: list[Removal], media_id: str, kept: tuple[Kept, ...]) -> list[Removal]:
    """Not the parts the user brought back."""
    for keep in kept:
        if keep.media_id == media_id:
            sides = [(r, a, b) for r in removals for a, b in ((r.start, min(r.end, keep.start)), (max(r.start, keep.end), r.end))]
            removals = [Removal(a, b, r.kind, r.reason) for r, a, b in sides if b - a > 0.1]
    return removals


def _shorten(parts, removals: list[list[Removal]], found: dict[str, Analysis], target: int) -> None:
    """Adds what doesn't fit to the removals. Clips the user locked count, but are never shortened."""
    locked = Arrangement(EditPlan(video=tuple(p for p in parts if not isinstance(p, _Region)))).length
    pieces, home = [], []
    for number, part in enumerate(parts):
        if isinstance(part, _Region):
            for a, b in _kept(part, removals[number]):
                pieces.append(Piece(part.media_id, a, b))
                home.append(number)
    reason = f"Outside the best {target} seconds"
    for number, piece, kept in zip(home, pieces, fit_length(pieces, found, max(1, target - locked))):
        at = piece.start
        for a, b in [*kept, (piece.end, piece.end)]:
            if a - at > 0.01:
                removals[number].append(Removal(at, a, "boring", reason))
            at = max(at, b)
    for number in range(len(parts)):
        removals[number] = _merge_same(sorted(removals[number], key=lambda r: r.start), reason)


def _merge_same(removals: list[Removal], reason: str) -> list[Removal]:
    """Everything before and after the chosen part is one long cut, not hundreds of small ones."""
    done: list[Removal] = []
    for r in removals:
        if done and r.start - done[-1].end < 0.01 and reason in (r.reason, done[-1].reason):
            done[-1] = Removal(done[-1].start, max(done[-1].end, r.end), "boring", reason)
        else:
            done.append(r)
    return done


def _kept(part: _Region, gone: list[Removal]) -> list[tuple[float, float]]:
    kept, at = [], part.start
    for r in gone:
        if r.start - at > 0.001:
            kept.append((at, r.start))
        at = r.end
    if part.end - at > 0.001:
        kept.append((at, part.end))
    return kept


def _divide(part: _Region, gone: list[Removal]) -> list[Clip | Cut]:
    before = None if part.settings == ClipSettings() else part.settings
    edits: list[Clip | Cut] = [
        Cut(media_id=part.media_id, start=r.start, end=r.end, made_by=MadeBy.AUTO, agent=Agent.CUTTER, reason=r.reason, settings=CutSettings(kind=r.kind, clip=before))
        for r in gone
    ]
    edits += [
        Clip(media_id=part.media_id, start=a, end=b, made_by=MadeBy.AUTO, agent=Agent.CUTTER, settings=part.settings) for a, b in _kept(part, gone)
    ]
    return sorted(edits, key=lambda e: e.start)


def playing_clips(plan: EditPlan) -> bool:
    return any(plays(edit) for edit in plan.video)
