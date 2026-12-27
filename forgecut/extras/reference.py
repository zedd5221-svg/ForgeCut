"""From a reel that the user likes to a style template: how fast it cuts and zooms, its subtitles and its colors.

Only the numbers of `analysis/style.py` are used. Nothing of its pictures, its words or its music gets into the template.
"""

from ..analysis.result import Analysis, Seen, Writing
from ..auto.effects import CALM, LIVELY
from ..captions.look import look_for
from ..genres.genre import CLEAN, Captions, Cutting, Overlays, Transitions, Zooms
from ..plan.schema import ColorSettings
from ..project.model import MediaItem
from .style import Style, Words

NORMAL = {"light": 0.45, "contrast": 0.21, "saturation": 0.36, "warm": 0.03}  # of a video as it comes from a phone
KINDS = {"crossfade": "crossfades", "flash": "white flashes", "fade_black": "fades to black", "whip": "whips"}


class NothingSeen(Exception):
    """The message is written for the user."""


def shots_in(item: MediaItem, found: Analysis) -> float:
    """How long its shots are, in seconds."""
    return item.duration / (len(found.cuts or ()) + 1)


def style_of(item: MediaItem, found: Analysis, name: str = "") -> Style:
    seen = found.seen
    if seen is None:
        raise NothingSeen("This video has not been looked at yet.")
    tall, shot = item.height > item.width, shots_in(item, found)
    strength = "aggressive" if shot < 2.2 else "normal" if shot < 6 else "light"
    punch, every = min(1.5, max(1.08, seen.punch)), 60 / max(1.0, seen.punches)
    if tall:  # a reel gets them faster and stronger than what its genre says: see `add_zooms`
        punch, every = 1 + (punch - 1) * 0.18 / 0.25, every * CALM / LIVELY
    zooms = Zooms(
        words=seen.punches >= 1, action=seen.punches >= 1, slow="always" if seen.slow >= 0.4 else "without_speech" if seen.slow >= 0.15 else "never",
        strength=round(punch, 3) if seen.punches >= 1 else 1.18, slow_strength=round(min(1.3, max(1.04, seen.slow_strength)), 3) if seen.slow >= 0.15 else 1.1,
        every=round(min(60, max(2.5, every)), 2) if seen.punches >= 1 else 6,
    )  # fmt: skip
    kinds = {kind: min(1.0, share) for kind, share in seen.soft.items() if share >= 0.08}
    total = sum(kinds.values())
    length = 0.7 if kinds and max(kinds, key=kinds.get) in ("crossfade", "fade_black") else 0.3
    passing = Transitions(kinds={k: round(v / total, 3) for k, v in kinds.items()}, share=round(min(1.0, total), 3), every=round(max(1.0, min(4.0, shot)), 2), length=length) if kinds else Transitions()
    words = words_of(seen.writing, tall)
    colors = colors_of(seen)
    genre = CLEAN.model_copy(update={
        "id": "reference", "name": name or "Reference", "about": "", "sample": ("street", "stage") if shot < 2.5 else ("hills", "sea"),
        "cutting": Cutting(strength=strength, shots=round(min(60, max(0.8, shot)), 2)), "zooms": zooms, "transitions": passing, "colors": colors,
        "captions": Captions(style=words.style if words else "simple"), "overlays": Overlays(),
    })  # fmt: skip
    bars = seen.bars is not None and not tall and seen.bars > 2.1
    return Style(
        name=(name or "Reference")[:40], genre=genre, shape="reel" if tall else "wide" if bars else "cinema" if item.width > item.height else "same", length=length_of(item.duration),
        subtitles=seen.writing is not None, words=words, zooms=zooms.words or zooms.slow != "never", transitions=bool(kinds), graphics=False, overlays=False, video_effects=False, colors=colors != ColorSettings(),
    )  # fmt: skip


def length_of(seconds: float) -> int | None:
    """Only short videos are meant to be as short as they are."""
    return next((n for n in (15, 30, 60, 90) if seconds <= n * 1.25), None)


def words_of(writing: Writing | None, tall: bool) -> Words | None:
    if writing is None:
        return None
    count = writing.wide / 3.1  # a word with its space is about three letter heights wide
    several = writing.accent != ""
    big = writing.size > (0.043 if tall else 0.07)
    style = "bold_reel" if big and count <= 4.5 else "small_words" if several and count <= 3 else "highlight" if several else "simple"
    look = look_for(style, tall)
    size = min(0.12, max(0.02, writing.size))
    return Words(style=style, font=look["font"], size=round(size, 4), color=writing.color, highlight=writing.accent or look["highlight"], outline=look["outline"],
                 x=0.5 if abs(writing.x - 0.5) < 0.08 else round(writing.x, 3), y=round(min(0.93, max(0.07, writing.y)), 3), tall=tall)  # fmt: skip


def colors_of(seen: Seen) -> ColorSettings:
    """A step towards its colors, and not all the way: the user's own video is not a normal one either."""
    if seen.saturation < 0.05:
        return ColorSettings(look="black_white", contrast=_signed((seen.contrast - NORMAL["contrast"]) * 1.5, 0.3))
    settings = {
        "brightness": _signed((seen.light - NORMAL["light"]) * 0.6, 0.2), "contrast": _signed((seen.contrast - NORMAL["contrast"]) * 2, 0.35),
        "saturation": _signed((seen.saturation - NORMAL["saturation"]) * 1.1, 0.35), "temperature": _signed((seen.warm - NORMAL["warm"]) * 1.4, 0.35),
        "grain": round(min(0.35, max(0.0, seen.grain - 0.03) * 7), 2),
    }  # fmt: skip
    return ColorSettings(**{name: value if abs(value) >= 0.03 else 0.0 for name, value in settings.items()})


def _signed(value: float, most: float) -> float:
    return round(max(-most, min(most, value)), 2)


def told(item: MediaItem, found: Analysis) -> list[tuple[str, str]]:
    """What was seen, in plain words: what it is about, and how it is."""
    seen, shot = found.seen, shots_in(item, found)
    cuts = len(found.cuts or ())
    rows = [("Cuts", f"A new shot every {shot:.1f} seconds, {cuts} cuts in all" if cuts else "One shot without cuts")]
    soft = [f"{KINDS[k]} ({v:.0%} of the cuts)" for k, v in sorted(seen.soft.items(), key=lambda p: -p[1]) if v >= 0.08]
    rows.append(("Transitions", _sentence(", ".join(soft)) if soft else "Hard cuts"))
    zooms = []
    if seen.punches >= 1:
        zooms.append(f"a quick zoom about every {60 / seen.punches:.0f} seconds, {seen.punch - 1:.0%} closer")
    if seen.slow >= 0.15:
        zooms.append(f"{seen.slow:.0%} of the shots slowly move closer or away")
    rows.append(("Zooms", _sentence("; ".join(zooms)) if zooms else "None that can be seen"))
    if text := seen.writing:
        place = "at the top" if text.y < 0.35 else "in the middle" if text.y < 0.6 else "below the middle" if text.y < 0.8 else "at the bottom"
        size = "big" if text.size > (0.043 if item.height > item.width else 0.07) else "small" if text.size < 0.03 else "normal"
        rows.append(("Subtitles", f"{size.capitalize()} words {place}, new ones about every {60 / text.changes:.1f} seconds" + (", with some words in another color" if text.accent else "")))
    else:
        rows.append(("Subtitles", "None that can be seen"))
    parts = [name for name, on in (
        ("black and white", seen.saturation < 0.05), ("bright", seen.light > 0.55), ("dark", seen.light < 0.32), ("strong contrast", seen.contrast > 0.26), ("soft contrast", seen.contrast < 0.15),
        ("strong colors", seen.saturation > 0.48), ("pale colors", 0.05 <= seen.saturation < 0.24), ("warm", seen.warm > 0.1), ("cool", seen.warm < -0.05), ("some grain", seen.grain > 0.05)) if on]  # fmt: skip
    rows.append(("Colors", _sentence(", ".join(parts)) if parts else "Natural"))
    shape = "Vertical" if item.height > item.width else "Square" if item.height == item.width else "Wide"
    rows.append(("Shape", f"{shape}, {seen.bars:.2f}:1 between black bars" if seen.bars else shape))
    return rows


def _sentence(text: str) -> str:
    return text[:1].upper() + text[1:]
