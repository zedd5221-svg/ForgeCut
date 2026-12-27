"""Making a genre of the edit that is there: "Save as my genre"."""

from collections import Counter
from statistics import median

from ..captions.look import style_of
from ..auto.fx import SAID
from ..fx import KINDS, defaults
from ..plan.effects import color_of
from ..plan.schema import ColorSettings, EditPlan, Format
from ..plan.timing import Arrangement, passage_of, span
from .genre import Genre


def from_plan(plan: EditPlan, base: Genre, shape: Format) -> Genre:
    """What can be seen in the edit comes from it: colors, transitions, zooms, subtitles and how loud things are.
    How it is cut comes from the genre it was made with."""
    order = Arrangement(plan)
    of = {kind: [l for l in plan.layers if l.type == kind and l.enabled] for kind in ("zoom", "transition", "caption", "music", "sound", "graphic", "overlay", "effect")}
    color = color_of(plan)
    genre = base.model_copy(update={"colors": color.settings if color and color.enabled else ColorSettings()})
    genre = genre.model_copy(update={"zooms": _zooms(of["zoom"], order, base), "transitions": _transitions(of["transition"], order, base)})
    genre = genre.model_copy(update={"graphics": _graphics(of["graphic"], order, base), "overlays": _overlays(of["overlay"], order, base), "effects": _effects(of["effect"], order, base)})
    if of["caption"]:
        style = style_of(Counter(l.settings.style for l in of["caption"]).most_common(1)[0][0])
        size = median(l.settings.size for l in of["caption"] if l.settings.style == style.id)
        normal = style.tall_size if shape.height > shape.width else style.size
        genre = genre.model_copy(update={"captions": base.captions.model_copy(update={"style": style.id, "size": round(min(2, max(0.5, size / normal)), 3)})})
    if of["music"]:
        first = of["music"][0].settings
        genre = genre.model_copy(update={"music": base.music.model_copy(update={"volume": min(1.0, first.volume), "duck": first.duck})})
    if of["sound"]:
        genre = genre.model_copy(update={"sounds": base.sounds.model_copy(update={"volume": round(min(1.0, median(l.settings.volume for l in of["sound"])), 3)})})
    return genre


def _effects(layers: list, order: Arrangement, base: Genre):
    """With all of their settings, because the user may have changed any of them."""
    layers = [l for l in layers if l.settings.kind in KINDS and l.settings.kind != "shape"]  # a drawing belongs to one video
    whole, short = [l for l in layers if l.clip_id is None], [l for l in layers if l.clip_id is not None]
    counts = Counter(l.settings.kind for l in short)
    said = set(SAID.values()) - set(base.effects.kinds)  # these came with a word, and don't belong to the genre
    if base.effects.words:
        counts = Counter({kind: n for kind, n in counts.items() if kind not in said})
    settings = {}
    for layer in (*short, *whole):
        now = layer.settings.model_copy(update={"seed": 0, "text": ""})
        if layer.clip_id is not None and "x" in KINDS[now.kind].knobs:  # that was the place of the face
            now = now.model_copy(update={name: defaults(now.kind)[name] for name in ("x", "y")})
        if now.model_dump() != defaults(now.kind) | {"text": ""}:
            settings[now.kind] = now if now.text or not layer.settings.text else now.model_copy(update={"text": layer.settings.text})
    changes = {"kinds": {kind: round(n / counts.total(), 3) for kind, n in counts.items()}, "whole": {l.settings.kind: l.settings.strength for l in whole}, "settings": settings, "strength": 1.0}
    starts = sorted(s[0] for l in short if (s := span(l, order)))
    if len(starts) > 1:
        changes["every"] = round(min(120, max(2.5, median(b - a for a, b in zip(starts, starts[1:])))), 2)
    return base.effects.model_copy(update=changes)


def _graphics(layers: list, order: Arrangement, base: Genre):
    if not layers:
        return base.graphics.model_copy(update={"style": "none"})
    places = sorted(s for l in layers if (s := span(l, order)))
    looks = Counter(tuple(getattr(l.settings, name) for name in ("color", "accent", "paper", "font")) for l in layers).most_common(1)[0][0]
    changes = dict(zip(("color", "accent", "paper", "font"), looks)) | {"style": "paper", "lists": any(l.settings.kind == "list" for l in layers) or base.graphics.lists}
    if places:
        changes["long"] = round(min(20, max(2.5, median(b - a for a, b in places))), 2)
    if len(places) > 1:
        changes["gap"] = round(min(60, max(0, median(b[0] - a[1] for a, b in zip(places, places[1:])))), 2)
    return base.graphics.model_copy(update=changes)


def _overlays(layers: list, order: Arrangement, base: Genre):
    small = [l for l in layers if l.settings.look != "full"]
    if not small:
        return base.overlays.model_copy(update={"style": "none"})
    look, enter = (Counter(getattr(l.settings, name) for l in small).most_common(1)[0][0] for name in ("look", "enter"))
    changes = {name: Counter(getattr(l.settings, name) for l in small).most_common(1)[0][0] for name in ("leave", "loop", "loop_strength")}
    changes |= {"style": look, "enter": enter, "size": round(min(1, max(0.1, median(l.settings.size for l in small))), 3), "long": round(min(20, max(1, median(l.end - l.start for l in small))), 2)}
    changes |= dict(zip(("color", "accent"), [c for c, _ in Counter(l.settings.color for l in small).most_common(2)]))
    starts = sorted(s[0] for l in small if (s := span(l, order)))
    if len(starts) > 1:
        changes["every"] = round(min(120, max(2, median(b - a for a, b in zip(starts, starts[1:])))), 2)
    return base.overlays.model_copy(update=changes)


def _zooms(layers: list, order: Arrangement, base: Genre):
    punches = [l for l in layers if l.settings.style == "punch"]
    pushes = [l for l in layers if l.settings.style == "push"]
    pulls = [l.settings.strength for l in layers if l.settings.style == "pull"]
    opening = {"opening": round(min(2.5, max(pulls, default=1)), 3)}
    if not layers:
        return base.zooms.model_copy(update={"words": False, "action": False, "slow": "never"} | opening)
    changes = {"slow": "always" if pushes else "never"} | opening
    if punches:
        changes |= {"words": True, "strength": round(min(2, median(l.settings.strength for l in punches)), 3)}
    else:
        changes |= {"words": False, "action": False}
    if pushes:
        changes["slow_strength"] = round(min(2, median(l.settings.strength for l in pushes)), 3)
    starts = sorted(s[0] for l in layers if (s := span(l, order)))
    if len(starts) > 2:
        changes["every"] = round(min(60, max(2.5, median(b - a for a, b in zip(starts, starts[1:])))), 2)
    return base.zooms.model_copy(update=changes)


def _transitions(layers: list, order: Arrangement, base: Genre):
    places = [(l, p) for l in layers if (p := passage_of(l, order))]
    between = [(l, p) for l, p in places if p.before and p.after]
    edges = {"opening": next((l for l, p in places if not p.before), None), "closing": next((l for l, p in places if not p.after), None)}
    changes: dict = {name: l.settings.kind if l else None for name, l in edges.items()}
    if any(edges.values()):
        changes["edge_length"] = round(min(5, max(0.1, max(l.end - l.start for l in edges.values() if l))), 2)
    counts = Counter(l.settings.kind for l, _ in between)
    changes["kinds"] = {kind: round(n / counts.total(), 3) for kind, n in counts.items()}
    if between:
        changes |= {"share": base.transitions.share if base.transitions.kinds else 1.0, "length": round(min(5, max(0.1, median(l.end - l.start for l, _ in between))), 2)}
    return base.transitions.model_copy(update=changes)
