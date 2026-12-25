"""What the AI gets to see of the edit: numbered clips and numbered lines of speech, as text. No file, no
folder name and nothing else about the user."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from ..analysis.result import MOTION_STEP, Analysis
from ..captions.shown import shown_captions
from ..captions.transcript import Spoken, spoken_words
from ..plan.describe import clip_text
from ..plan.schema import ClipSettings, EditPlan, Format
from ..plan.timing import Arrangement, Placed, format_of
from ..project.model import MediaItem

MOST_WORDS = 24
PAUSE = 0.8  # seconds; after a longer one a new line starts
MOST_SCENES = 80


@dataclass(frozen=True)
class TextLine:
    number: int
    first: int  # the place of its first and last word in `View.words`
    last: int
    on: bool
    edit_id: str
    start: float  # in the finished video
    end: float


@dataclass(frozen=True)
class View:
    plan: EditPlan
    shape: Format
    words: list[Spoken]
    lines: list[TextLine]
    clips: tuple[Placed, ...]
    text: str
    chosen_lines: frozenset[int] = frozenset()
    chosen_clips: frozenset[int] = frozenset()
    chosen: frozenset[str] = field(default=frozenset(), repr=False)  # ids of what the user selected

    @property
    def limited(self) -> bool:
        return bool(self.chosen)

    def line(self, number: int) -> TextLine | None:
        return self.lines[number - 1] if 1 <= number <= len(self.lines) else None

    def said(self, line: TextLine) -> str:
        return " ".join(w.text for w in self.words[line.first : line.last + 1])


def make_view(plan: EditPlan, media: dict[str, MediaItem], words: Callable[[str], list], found: dict[str, Analysis | None], chosen: Iterable[str] = ()) -> View:
    """`words` gives the spoken words of a file. `chosen` are the ids the user selected: then only that may change."""
    order, chosen = Arrangement(plan), frozenset(chosen)
    shape = format_of(plan, media.get)
    spoken = spoken_words(plan, words)
    lines = _lines(spoken, order, plan)
    by_id = {l.id: l for l in plan.layers}
    line_ids, clip_ids = set(), {n for n, c in enumerate(order.clips, 1) if c.id in chosen}
    for line in lines:
        a, b = spoken[line.first].start, spoken[line.last].end
        texts = (by_id[i] for i in chosen if i in by_id and by_id[i].clip_id == line.edit_id)
        if line.edit_id in chosen or any(t.start < b - 0.05 and t.end > a + 0.05 for t in texts):
            line_ids.add(line.number)
    return View(plan, shape, spoken, lines, order.clips, _text(plan, order, shape, media, spoken, lines, found, line_ids, clip_ids),
                frozenset(line_ids), frozenset(clip_ids), chosen)  # fmt: skip


def _lines(words: list[Spoken], order: Arrangement, plan: EditPlan) -> list[TextLine]:
    starts, at = {}, 0.0
    for edit in plan.video:  # where a removed part is
        placed = order.clip(edit.id)
        starts[edit.id] = at
        at = placed.until if placed else at
    done, first = [], 0
    for n, word in enumerate(words):
        after = words[n + 1] if n + 1 < len(words) else None
        if after and after.edit_id == word.edit_id and not word.text.endswith((".", "?", "!", "…")) and after.start - word.end < PAUSE and n + 1 - first < MOST_WORDS:
            continue
        clip = order.clip(word.edit_id)
        start, end = (clip.to_out(max(words[first].start, clip.edit.start)), clip.to_out(min(word.end, clip.edit.end))) if clip else (starts[word.edit_id],) * 2
        done.append(TextLine(len(done) + 1, first, n, word.on, word.edit_id, start, end))
        first = n + 1
    return done


def _text(plan, order: Arrangement, shape: Format, media, words, lines, found, chosen_lines: set[int], chosen_clips: set[int]) -> str:
    names = {m: f"file {n}" for n, m in enumerate(dict.fromkeys(e.media_id for e in plan.video), 1)}
    kind = "vertical" if shape.height > shape.width else "square" if shape.height == shape.width else "horizontal"
    out = [f"THE VIDEO: {order.length:.1f} seconds, {kind} {shape.width}x{shape.height}"]
    out.append("\nCLIPS (number: seconds in the finished video, where it is from)")
    for n, clip in enumerate(order.clips, 1):
        special = f", {clip_text(clip.settings).lower()}" if clip.settings != ClipSettings() else ""
        marks = (" [selected]" if n in chosen_clips else "") + (" [locked]" if clip.edit.locked else "")
        out.append(f"{n}: {clip.at:.1f}-{clip.until:.1f}, {names[clip.edit.media_id]}{special}{marks}")
    if lines:
        out.append("\nWHAT IS SAID (line number, seconds in the finished video, text; x means removed: it does not play)")
        for line in lines:
            times = f"{line.start:.1f}-{line.end:.1f}" if line.on else "x"
            mark = " [selected]" if line.number in chosen_lines else ""
            out.append(f"{line.number} ({times}){mark} {' '.join(w.text for w in words[line.first : line.last + 1])}")
    else:
        out.append("\nNobody speaks in this video, or the speech was not analyzed.")
    if scenes := _scenes(order, found):
        out.append("\nSCENES (seconds in the finished video, how much moves)")
        out += scenes
    shown = shown_captions(order)
    if shown:
        look = shown[0].settings
        out.append(f"\nSUBTITLES: on. Style {look.style}, font {look.font}, size {look.size:.3f}, color {look.color}, highlight {look.highlight}, x {look.x:.2f}, y {look.y:.2f}")
    else:
        out.append("\nSUBTITLES: off")
    return "\n".join(out)


def _scenes(order: Arrangement, found: dict[str, Analysis | None]) -> list[str]:
    parts = []
    for clip in order.clips:
        known = found.get(clip.edit.media_id)
        if not known or known.cuts is None or not known.motion:
            continue
        edges = [clip.edit.start, *(c for c in known.cuts if clip.edit.start + 0.2 < c < clip.edit.end - 0.2), clip.edit.end]
        for a, b in zip(edges, edges[1:]):
            moves = known.motion[int(a / MOTION_STEP) : max(int(a / MOTION_STEP) + 1, int(b / MOTION_STEP))]
            level = sum(moves) / len(moves) if moves else 0
            parts.append(f"{clip.to_out(a):.1f}-{clip.to_out(b):.1f} {'still' if level < 0.3 else 'calm' if level < 2 else 'lively' if level < 6 else 'wild'}")
    return parts if len(parts) <= MOST_SCENES else []


def summary(view: View, pictures: int = 0) -> str:
    """What is sent, in a few words for the user."""
    parts = [f"{len(view.lines)} lines of speech" if view.lines else "", f"{len(view.clips)} clips with their times", f"{pictures} small pictures" if pictures else ""]
    return ", ".join(p for p in parts if p)
