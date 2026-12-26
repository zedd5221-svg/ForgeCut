"""Which subtitles are on screen, and when, in seconds of the finished video."""

from collections import defaultdict
from dataclasses import dataclass, replace

from ..documentary import INK, REASON, SAYS_IT, ground_of, is_light
from ..plan.schema import Caption, CaptionSettings, EditPlan
from ..plan.timing import Arrangement, Placed, pages_of, span

JOIN_GAP = 1.2  # a sentence that goes on after a cut stays one line, unless it pauses this long


@dataclass(frozen=True)
class ShownWord:
    text: str
    start: float
    end: float
    caption_id: str
    number: int  # its place in that caption
    strong: bool = False


@dataclass(frozen=True)
class Shown:
    start: float
    end: float
    words: tuple[ShownWord, ...]
    settings: CaptionSettings  # for the look; use `words` for the text

    @property
    def text(self) -> str:
        return " ".join(word.text for word in self.words)

    @property
    def ids(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(word.caption_id for word in self.words))

    @property
    def strong(self) -> frozenset[int]:
        return frozenset(number for number, word in enumerate(self.words) if word.strong)

    def word_at(self, out: float) -> int:
        """The word that is spoken now, or was spoken last. -1 before the first one."""
        spoken = -1
        for number, word in enumerate(self.words):
            if word.start <= out + 1e-6:
                spoken = number
        return spoken


def in_clip(clip: Placed, caption: Caption) -> Shown | None:
    """The part of a caption that plays in its clip. None when nothing does."""
    start, end = clip.edit.start, clip.edit.end
    words = tuple(
        ShownWord(word.text, clip.to_out(max(word.start, start)), clip.to_out(min(word.end, end)), caption.id, number, word.strong)
        for number, word in enumerate(caption.settings.words)
        if start <= (word.start + word.end) / 2 < end
    )
    return Shown(clip.to_out(max(caption.start, start)), clip.to_out(min(caption.end, end)), words, caption.settings) if words else None


def shown_captions(arrangement: Arrangement, all_tracks: bool = False) -> list[Shown]:
    """None when the subtitle track is hidden, unless `all_tracks` asks for them anyway."""
    if arrangement.plan.tracks.subtitles.hidden and not all_tracks:
        return []
    owned: dict[str | None, list[Caption]] = defaultdict(list)
    by_id: dict[str, Caption] = {}
    for layer in arrangement.plan.layers:
        if layer.type == "caption" and layer.enabled:
            owned[layer.clip_id].append(layer)
            by_id[layer.id] = layer
    lines: list[Shown] = []
    last: tuple[Placed, Caption] | None = None
    for clip in arrangement.clips:
        for caption in sorted(owned.get(clip.id, ()), key=lambda c: c.start):
            part = in_clip(clip, caption)
            if part is None:
                continue
            if caption.settings.joined and lines and _goes_on(last, (clip, caption), lines[-1], part) and not _lost_its_start(caption, by_id, arrangement):
                lines[-1] = replace(lines[-1], end=part.end, words=lines[-1].words + part.words)
            else:
                lines.append(part)
            last = clip, caption
    for caption in owned.get(None, ()):  # not tied to a clip: these times are already of the finished video
        words = tuple(ShownWord(w.text, w.start, w.end, caption.id, n, w.strong) for n, w in enumerate(caption.settings.words))
        lines.append(Shown(caption.start, min(caption.end, arrangement.length), words, caption.settings))
    lines = [line for line in lines if line.end > line.start]
    lines.sort(key=lambda line: line.start)
    return [replace(a, end=min(a.end, b.start)) if b.start > a.start else a for a, b in zip(lines, lines[1:])] + lines[-1:]


def on_picture(arrangement: Arrangement) -> list[Shown]:
    """The lines that are drawn: not while a graphic is shown that has no place for them, or a documentary has the same words
    in large letters. A subtitle file still has all of them."""
    lines, busy = shown_captions(arrangement), [(p.start, p.end) for p in pages_of(arrangement) if not p.layer.settings.subtitles]
    ours = [(*there, l.settings) for l in arrangement.plan.layers if l.type == "effect" and l.enabled and l.reason.startswith(REASON) and (there := span(l, arrangement))]
    busy += [(start, end) for start, end, s in ours if s.kind in SAYS_IT]
    for start, end in busy:
        parts = [(line, a, b) for line in lines for a, b in ((line.start, min(line.end, start)), (max(line.start, end), line.end))]
        lines = [line if (a, b) == (line.start, line.end) else replace(line, start=a, end=b) for line, a, b in parts if b - a > 0.02]
    pages = sorted((start, end, color) for start, end, s in ours if (color := ground_of(s)))
    pages = [(a, min(b, following[0]), color) for (a, b, color), following in zip(pages, pages[1:])] + pages[-1:]  # each one comes over the one before it
    return _on_pages(lines, pages, {l.id for l in arrangement.plan.layers if l.type == "caption" and l.locked}) if pages else lines


def _on_pages(lines: list[Shown], pages: list[tuple[float, float, str]], locked: set[str]) -> list[Shown]:
    """White subtitles become dark on a light page of a documentary. What the user colored stays."""
    done = []
    for line in lines:
        here = [(min(b, line.end) - max(a, line.start), color) for a, b, color in pages if min(b, line.end) - max(a, line.start) > 0.15]
        if here and line.settings.color.upper() == "#FFFFFF" and not locked & set(line.ids) and sum(long for long, _ in here) > line.end - line.start - 0.35:
            sides = {is_light(color): color for _, color in here}
            color, outline = (INK if True in sides else "#FFFFFF", next(iter(sides.values()))) if len(sides) == 1 else ("#FFFFFF", INK)  # it can be read on both
            line = replace(line, settings=line.settings.model_copy(update={"color": color, "outline": outline}))
        done.append(line)
    return done


def _lost_its_start(caption: Caption, by_id: dict[str, Caption], arrangement: Arrangement) -> bool:
    """The first words of this line were cut out. What is left is still its own line."""
    for _ in range(50):
        before = by_id.get(caption.settings.after)
        if before is None or arrangement.clip(before.clip_id):
            return False
        if not before.settings.joined:
            return True
        caption = before
    return False


def _goes_on(last: tuple[Placed, Caption], now: tuple[Placed, Caption], before: Shown, after: Shown) -> bool:
    """Still the same sentence: not when the clips were put in another order."""
    return (
        last[0].edit.media_id == now[0].edit.media_id
        and last[1].end <= now[1].start + 0.05
        and now[1].start - last[1].end < 60
        and after.start - before.end < JOIN_GAP
    )


def srt(plan: EditPlan, lines: list[list[str]] | None = None) -> str:
    """A subtitle file for other players. `lines` has the text of each caption, already divided into lines."""
    shown = shown_captions(Arrangement(plan))
    parts = []
    for number, line in enumerate(shown):
        text = "\n".join(lines[number]) if lines else line.text
        parts.append(f"{number + 1}\n{_srt_time(line.start)} --> {_srt_time(line.end)}\n{text}\n")
    return "\n".join(parts)


def _srt_time(seconds: float) -> str:
    ms = round(seconds * 1000)
    return f"{ms // 3600000:02}:{ms // 60000 % 60:02}:{ms // 1000 % 60:02},{ms % 1000:03}"
