"""What a genre does, in a few plain words."""

from ..captions.look import style_of
from ..fx import name_of
from ..plan.describe import TRANSITIONS, color_text
from .genre import Genre

OVERLAYS = {
    "sticker": "Stickers", "card": "Pictures", "paper": "Pictures on torn paper", "full": "Pictures over the whole video", "plain": "Pictures", "polaroid": "Instant photos", "circle": "Round pictures",
    "neon": "Pictures in a neon frame", "window": "Pictures in a window", "phone": "Pictures on a phone", "comic": "Comic pictures",
}  # fmt: skip
SPEED = {"light": "Slow", "normal": "Normal", "aggressive": "Fast"}


def _cuts(genre: Genre) -> str:
    cut, parts = genre.cutting, []
    if cut.shots:
        parts.append(f"shots of about {cut.shots:.0f} s")
    if cut.ending < 0.95:
        parts.append("faster to the end")
    if cut.ending > 1.05:
        parts.append("slower to the end")
    if cut.slow < 0.95:
        parts.append("some slow motion")
    if cut.punchline:
        parts.append("a pause before a punchline")
    if cut.scare:
        parts.append("one sudden scare")
    return ", ".join([SPEED[cut.strength], *parts])


def _zooms(genre: Genre) -> str:
    zooms, parts = genre.zooms, []
    if zooms.words or zooms.action:
        parts.append(("Sudden" if zooms.strength >= 1.3 else "Quick") + (" zooms on important words" if zooms.words else " zooms where a lot happens"))
    if zooms.opening > 1.05:
        parts.insert(0, "starts close")
        parts[1:2] = [p[0].lower() + p[1:] for p in parts[1:2]]
    if zooms.slow != "never":
        parts.append("slowly closer" + (" in long shots" if parts else ""))
    text = ", ".join(parts) or "None"
    return text[0].upper() + text[1:]


def _transitions(genre: Genre) -> str:
    kinds = sorted(genre.transitions.kinds, key=lambda k: -genre.transitions.kinds[k]) if genre.transitions.share else []
    parts = [TRANSITIONS[k].lower() for k in kinds[:3]]
    text = ", ".join(parts) or "hard cuts"
    if genre.transitions.opening or genre.transitions.closing:
        text += ", a fade at the start and the end" if genre.transitions.opening and genre.transitions.closing else ", a fade at the start" if genre.transitions.opening else ", a fade at the end"
    return text[0].upper() + text[1:]


def _effects(genre: Genre) -> str:
    fx = genre.effects
    parts = [name_of(kind) for kind in sorted(fx.kinds, key=lambda k: -fx.kinds[k])[:3]]
    if fx.words:
        parts.append("some that fit what is said, such as snow")
    text = ", ".join(p if n == 0 else p[0].lower() + p[1:] if not p[:3].isupper() else p for n, p in enumerate(parts))
    if fx.whole:
        names = " and ".join(name_of(kind) for kind in fx.whole)
        text += f"{'; ' if text else ''}{names.lower() if text else names} all the time"
    return text[:1].upper() + text[1:]


def _graphics(genre: Genre) -> str:
    paper = genre.graphics
    if paper.style == "none":
        return "None"
    return "Torn paper with titles" + (", lists" if paper.lists else "") + (", and a page at the end" if paper.ending else "")


def _overlays(genre: Genre) -> str:
    over = genre.overlays
    return f"{OVERLAYS[over.style]} of what is said, about every {over.every:.0f} s" if over.style != "none" else "None"


def told(genre: Genre) -> list[tuple[str, str]]:
    """Every part of the edit, and what the genre does with it."""
    words = style_of(genre.captions.style).name + (", big" if genre.captions.size > 1.08 else ", small" if genre.captions.size < 0.92 else "")
    if genre.captions.share < 0.95:
        words += ", only the important lines"
    colors = color_text(genre.colors)
    loud = "quiet" if genre.music.volume < 0.24 else "loud" if genre.music.volume > 0.4 else ""
    music = ", ".join([m for m in (", ".join(genre.music.moods[:3]), loud) if m]) or "Any song"
    return [
        ("Cuts", _cuts(genre)), ("Zooms", _zooms(genre)), ("Transitions", _transitions(genre)), *([("Effects", _effects(genre))] if genre.effects.kinds or genre.effects.whole or genre.effects.words else []), *([("Graphics", _graphics(genre))] if genre.graphics.style != "none" else []), *([("Overlays", _overlays(genre))] if genre.overlays.style != "none" else []), ("Colors", "As they are" if colors == "No change" else colors),
        ("Subtitles", words), ("Music", music[0].upper() + music[1:]), ("Sounds", "Loud" if genre.sounds.volume > 0.5 else "Quiet" if genre.sounds.volume < 0.3 else "Normal"),
    ]  # fmt: skip
