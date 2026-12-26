"""Auto Effects for the picture: what a genre puts over the whole video, and short effects on strong moments. When something
is said that has an effect of its own, such as snow or a birthday, that one is used."""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from ..analysis.result import Analysis
from ..fx import KINDS, SAFE_FLASHES, defaults, flashes
from ..genres.genre import Effects
from ..plan.effects import effect_at
from ..plan.schema import Agent, EditPlan, EffectSettings, Format, MadeBy
from ..plan.timing import Arrangement, pages_of, span
from ..project.model import MediaItem
from .dress import GAP, Scare, _out, pace, pick, scene_changes, strong_moments
from .effects import BEFORE, focus, important
from .speech import plain

AUTO = {"made_by": MadeBy.AUTO, "locked": False}
SHORTEST = 0.4  # seconds
SAID_GAP = 0.5  # of the usual time in between, when it fits a word
MOST_TIMES, AGAIN = 2, 20.0  # how often the same word brings its effect, and after how many seconds
AT_SCARE = "impact"
SAID = {
    word: kind
    for kind, words in {
        "snow": "snow snowing snowy snowflake snowman winter christmas xmas niyebe pasko",
        "rain": "rain raining rainy storm stormy typhoon ulan umuulan bagyo",
        "lightning": "lightning thunder thunderstorm kidlat kulog",
        "money": "money cash dollars peso pesos rich millionaire million profit salary income jackpot pera sweldo mayaman milyon",
        "hearts": "love loves loved lovely crush romantic valentine valentines pagibig pag-ibig",
        "confetti": "birthday congratulations congrats party celebrate celebrating celebration graduation graduate anniversary champion winner win won panalo nanalo kaarawan selebrasyon",
        "fireworks": "fireworks firework paputok",
        "embers": "fire flames burning campfire bonfire volcano apoy sunog nasusunog bulkan",
        "disco": "disco nightclub dancefloor concert konsyerto",
        "sparkle": "magic magical sparkle sparkling shiny diamond diamonds gold golden ginto mahika kumikinang",
        "impact": "boom explosion explode exploded crash crashed bomb sabog sumabog bumangga",
        "glitch": "glitch hacker hacked hack virus error malware",
        "dream": "dream dreams dreaming dreamed panaginip pangarap",
        "old_film": "childhood nostalgia nostalgic grandparents kabataan nakaraan",
        "underwater": "underwater diving snorkeling scuba sisid sumisid",
        "petals": "flowers blossom blossoms wedding bulaklak kasal",
        "leaves": "autumn",
        "bubbles": "bubbles bubble soap bula",
        "heartbeat": "nervous heartbeat terrified kinakabahan kaba",
        "fog": "ghost ghosts haunted multo",
    }.items()
    for word in words.split()
}


@dataclass(frozen=True)
class Spot:
    """A moment that can get an effect."""

    at: float  # in the finished video
    score: float
    reason: str
    said: str = ""
    kind: str = ""  # the one that fits. Empty: one of the genre


def fitting(word: str) -> str:
    """The effect of this word."""
    text = plain(word)
    return SAID.get(text) or (SAID.get(text[:-1], "") if text.endswith("s") else "")


def spots(plan: EditPlan, media: dict[str, MediaItem], found: dict[str, Analysis], style: Effects, scare: Scare | None = None) -> list[Spot]:
    """The best first."""
    order, busy = Arrangement(plan), strong_moments(plan)
    calm = lambda at: all(abs(at - t) >= GAP for t in busy)  # noqa: E731
    words, done = important(order, found), []
    if style.words:
        for m in words:
            if kind := fitting(m.word.text):
                bare = m.word.text.strip().strip(".,!?…“”\"")[:60]
                done.append(Spot(max(0.0, m.at - BEFORE), 3 + m.score, f"“{bare}” is said here", bare, kind))
    if style.kinds:
        zooms = [s[0] for l in plan.layers if l.type == "zoom" and l.enabled and l.made_by == MadeBy.AUTO and l.settings.style == "punch" and (s := span(l, order))]
        near = lambda at: next((m.word.text.strip().strip(".,!?…“”\"")[:60] for m in words if -0.1 <= m.at - at < 0.4), "")  # noqa: E731
        done += [Spot(at, 2, "Goes with the zoom", near(at)) for at in zooms]
        done += [Spot(max(0.0, m.at - BEFORE), m.score, f"“{b}” is an important word", b) for m in words if m.score >= 0.6 and calm(m.at) and (b := m.word.text.strip().strip(".,!?…“”\"")[:60])]
        done += [Spot(c.at, 0.3, "The scene changes here") for c in scene_changes(plan, found, media) if calm(c.at)]
        fright = _out(plan, scare) if scare else None
        if fright is not None:
            done = [Spot(fright, 9, "The scare", kind=AT_SCARE), *(s for s in done if abs(s.at - fright) >= GAP)]
    return sorted(done, key=lambda s: (-s.score, s.at))


def choose(ideas: Sequence[Spot], every: float, length: float, slower=lambda _: 1.0, there: Sequence[float] = (), covered: Sequence[tuple[float, float]] = ()) -> list[Spot]:
    """In the order they come, with some time between them."""
    chosen: list[Spot] = []
    for spot in ideas:
        gap = max(GAP, every * slower(spot.at) * (SAID_GAP if spot.kind else 1))
        same = [c.at for c in chosen if spot.kind and c.kind == spot.kind]
        if spot.at > length - SHORTEST or any(a - SHORTEST < spot.at < b for a, b in covered) or len(same) >= MOST_TIMES or any(abs(spot.at - t) < AGAIN for t in same):
            continue
        if all(abs(spot.at - t) >= gap for t in (*there, *(c.at for c in chosen))):
            chosen.append(spot)
    return sorted(chosen, key=lambda s: s.at)


def settings_for(kind: str, style: Effects, whole: float | None = None) -> dict:
    """How this genre has it. `whole` is its strength over the whole video."""
    if kind in style.settings:
        return style.settings[kind].model_dump() | {"kind": kind}
    settings = defaults(kind)
    return settings | {"strength": round(min(1.0, settings["strength"] * style.strength if whole is None else whole), 4)}


def add_fx(plan: EditPlan, media: dict[str, MediaItem], found: dict[str, Analysis], shape: Format, style: Effects, ending: float = 1, scare: Scare | None = None) -> EditPlan:
    order = Arrangement(plan)
    if not order.clips:
        return plan
    has = {l.settings.kind for l in plan.layers if l.type == "effect" and l.clip_id is None}
    for number, (kind, strength) in enumerate(style.whole.items()):
        if kind in KINDS and kind not in has:
            plan, _ = effect_at(plan, 0, kind, settings=settings_for(kind, style, strength) | {"seed": number + 1}, whole=True, agent=Agent.EFFECTS, reason="Part of the genre", **AUTO)
    covered = [(p.start, p.end) for p in pages_of(order) if p.layer.settings.kind != "behind"]
    there = [s[0] for l in plan.layers if l.type == "effect" and l.clip_id is not None and l.enabled and (s := span(l, order))]
    faces = any(any(known.faces) for known in found.values() if known and known.faces)
    count = 0
    for number, spot in enumerate(choose(spots(plan, media, found, style, scare), style.every, order.length, pace(ending, order.length), there, covered)):
        kind = spot.kind
        if not kind:
            can = {k: w for k, w in style.kinds.items() if k in KINDS and (faces or not _needs_person(k, style)) and (spot.said or "text" not in KINDS[k].knobs) and flashes(EffectSettings(**settings_for(k, style))) <= SAFE_FLASHES}
            if not can:
                continue
            kind, count = pick(can, count), count + 1
        settings = settings_for(kind, style) | {"seed": number * 7 + 1}
        clip = order.clip_at(spot.at)
        if {"x", "y"} <= KINDS[kind].knobs.keys():
            settings |= dict(zip(("x", "y"), focus(plan, clip, clip.to_source(spot.at), media, found, shape)))
        if "text" in KINDS[kind].knobs and spot.said:
            settings["text"] = spot.said.upper()
        end = min([spot.at + KINDS[kind].long, order.length, *(a for a, _ in covered if a > spot.at)])
        if end - spot.at >= SHORTEST:
            plan, _ = effect_at(plan, spot.at, kind, end - spot.at, settings, agent=Agent.EFFECTS, reason=spot.reason, **AUTO)
    return plan


def _needs_person(kind: str, style: Effects) -> bool:
    return KINDS[kind].person or settings_for(kind, style)["where"] != "all"


def counted(plan: EditPlan) -> Counter:
    """How often each kind is used."""
    return Counter(l.settings.kind for l in plan.layers if l.type == "effect" and l.enabled)
