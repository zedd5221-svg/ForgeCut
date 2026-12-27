"""What the AI gets to see of the edit: numbered clips and numbered lines of speech, as text. No file, no
folder name and nothing else about the user."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field

from ..analysis.result import MOTION_STEP, Analysis
from ..captions.shown import shown_captions
from ..captions.transcript import Spoken, spoken_words
from ..fx.kinds import KINDS
from ..fx.shapes import called
from ..plan.describe import clip_text
from ..plan.schema import ClipSettings, ColorSettings, EditPlan, EffectSettings, Format
from ..plan.timing import Arrangement, Placed, format_of, span
from ..project.model import MediaItem

MOST_WORDS = 24
PAUSE = 0.8  # seconds; after a longer one a new line starts
MOST_SCENES = 80
MOST_EFFECTS = 150
EFFECTS = ("zoom", "transition", "effect", "graphic", "overlay", "color", "bars", "null", "camera", "sound", "music", "cleanup")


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
    effects: tuple[str, ...] = ()  # ids, in the order of their numbers
    chosen: frozenset[str] = field(default=frozenset(), repr=False)  # ids of what the user selected

    @property
    def limited(self) -> bool:
        return bool(self.chosen)

    def line(self, number: int) -> TextLine | None:
        return self.lines[number - 1] if 1 <= number <= len(self.lines) else None

    def said(self, line: TextLine) -> str:
        return " ".join(w.text for w in self.words[line.first : line.last + 1])


def make_view(plan: EditPlan, media: dict[str, MediaItem], words: Callable[[str], list], found: dict[str, Analysis | None], chosen: Iterable[str] = (),
              songs: bool = False, sounds: bool = False) -> View:  # fmt: skip
    """`words` gives the spoken words of a file. `chosen` are the ids the user selected: then only that may change.
    `songs` and `sounds` are whether the user has music and sound effects to choose from."""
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
    effects, listed = _effects(plan, order, chosen)
    text = _text(plan, order, shape, media, spoken, lines, found, line_ids, clip_ids) + listed + _own_sounds(songs, sounds)
    return View(plan, shape, spoken, lines, order.clips, text, frozenset(line_ids), frozenset(clip_ids), effects, chosen)


def _effects(plan: EditPlan, order: Arrangement, chosen: frozenset[str]) -> tuple[tuple[str, ...], str]:
    """The zooms, transitions, colors and sounds that are there, without the names of files."""
    there = [(s, l) for l in plan.layers if l.type in EFFECTS and (s := span(l, order))]
    there = sorted(there, key=lambda e: (e[1].type != "cleanup", e[0]))[:MOST_EFFECTS]
    numbers = {c.id: n for n, c in enumerate(order.clips, 1)}
    if not there:
        return (), "\n\nEFFECTS: none"
    out = ["\n\nEFFECTS (number: kind, seconds in the finished video)"]
    for n, ((start, end), layer) in enumerate(there, 1):
        s = layer.settings
        more = {
            "zoom": lambda: f", {s.style}, strength {s.strength:.2f}", "cleanup": lambda: f", noise {s.noise:.1f}, even {s.even:.1f}",
            "transition": lambda: f", {s.kind}, " + ("at the end of the video" if s.at == "end" else f"into clip {numbers[layer.clip_id]}"),
            "effect": lambda: f", {_kind(s)}" + (f", “{' / '.join(s.text.splitlines())}”" if _has_words(s) else "") + ("" if layer.clip_id else ", over the whole video"),
            "graphic": lambda: f", {s.kind}" + "".join(f", “{t.text}”" for t in s.texts),
            "overlay": lambda: f", {s.look}, “{s.shows or 'a picture'}”, {'a stand-in' if s.stand_in else 'a file of the user'}",
            "color": lambda: f", {_colors(s)}" + (f", only clip {numbers[layer.clip_id]}" if layer.clip_id else ""), "bars": lambda: f", {s.ratio:g}:1", "null": lambda: ", never seen, other layers move with it", "camera": lambda: f", {s.move or 'free'}" + ("" if layer.clip_id else ", over the whole video"),
        }.get(layer.type, lambda: f", volume {s.volume:.2f}")()  # fmt: skip
        marks = (" [selected]" if layer.id in chosen else "") + (" [locked]" if layer.locked else "") + ("" if layer.enabled else " [off]")
        out.append(f"{n}: {layer.type}, {start:.1f}-{end:.1f}{more}{marks}")
    return tuple(l.id for _, l in there), "\n".join(out)


def _colors(settings: ColorSettings) -> str:
    """The user's own look is a file, so its name stays here."""
    parts = [f"look {'the own look of the user' if settings.look == 'custom' else settings.look}"]
    return ", ".join(parts + [f"{name} {value:.2f}" for name, value in settings.model_dump(exclude={"look", "lut", "curves"}).items() if value != (name == "intensity")])


def _own_sounds(songs: bool, sounds: bool) -> str:
    return f"\n\nTHE USER'S OWN FILES: {'there is music to choose from' if songs else 'no music'}, {'there are sound effects' if sounds else 'no sound effects'}"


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


def _written(view: View) -> int:
    ids = set(view.effects)
    count = {"graphic": lambda s: len(s.texts), "overlay": lambda s: bool(s.shows), "effect": _has_words}
    return sum(count[l.type](l.settings) for l in view.plan.layers if l.type in count and l.id in ids)


def _kind(s: EffectSettings) -> str:
    if s.kind == "shape":
        return f"a drawn shape: {called(s).lower()}, {s.color3 if s.skin == 'none' else s.color}, at {s.move_x + 0.5:.2f}, {s.move_y + 0.5:.2f}"
    return "the own effect of the user" if s.kind == "fusion" else f"{s.kind}, strength {s.strength:.2f}"


def _has_words(settings: EffectSettings) -> bool:
    return settings.kind in KINDS and "text" in KINDS[settings.kind].knobs and bool(settings.text.strip()) and not settings.code  # the words of a song stay here


def summary(view: View, pictures: int = 0) -> str:
    """What is sent, in a few words for the user."""
    counts = ((len(view.lines), "line{} of speech"), (len(view.clips), "clip{} with the times"), (len(view.effects), "effect{} with the times"), (_written(view), "text{} on titles, graphics and overlays"), (pictures, "small picture{}"))
    return ", ".join(f"{count} {name.format('' if count == 1 else 's')}" for count, name in counts if count)
