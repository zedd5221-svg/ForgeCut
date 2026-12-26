"""Fusion effects to start from. The user can open each of them and change every box."""

from dataclasses import dataclass
from functools import lru_cache

from ..fx.kinds import defaults
from ..plan.schema import Comp, Curve, EffectNode, EffectSettings, Link, Mark, NodeSettings, PlainNode
from .editing import tidy


@dataclass(frozen=True)
class Ready:
    id: str
    name: str
    about: str
    comp: Comp
    words: str = ""


def _comp(boxes: dict[str, tuple[str, dict]], lines: str) -> Comp:
    """`lines` are like "video>glow glow>merge.over"."""
    nodes = []
    for name, (kind, s) in ({"video": ("video", {}), "result": ("result", {})} | boxes).items():
        if kind.startswith("effect:"):
            nodes.append(EffectNode(id=name, settings=EffectSettings.model_validate(defaults(kind[7:]) | {"fade_in": 0, "fade_out": 0} | s)))
        else:
            nodes.append(PlainNode(id=name, kind=kind, settings=NodeSettings.model_validate(s)))
    links = []
    for line in lines.split():
        source, target = line.split(">")
        target, _, port = target.partition(".")
        links.append(Link(source=source, target=target, port=port or "in"))
    return tidy(Comp(nodes=tuple(nodes), links=tuple(links)))


def _moves(name: str, *marks: tuple[float, float]) -> Curve:
    return Curve(name=name, marks=tuple(Mark(at=at, value=value) for at, value in marks))


@lru_cache(maxsize=1)
def ready() -> tuple[Ready, ...]:
    return (
        Ready("neon_title", "Neon title", "Shining letters that pop up. Write your own words in the Text box", _comp({
            "words": ("text", {"text": "YOUR TITLE", "size": 0.19, "color": "#FF4FD8"}), "shine": ("effect:glow", {"strength": 1, "size": 0.6, "amount": 1}),
            "both": ("merge", {"y": -0.18, "curves": (_moves("zoom", (0, 0.4), (0.25, 1.12), (0.4, 1)), _moves("opacity", (0, 0), (0.18, 1)))}),
        }, "words>shine video>both shine>both.over both>result"), "text words letters glow"),
        Ready("title_behind", "Title behind you", "Large words between the person and the background", _comp({
            "words": ("text", {"text": "WOW", "size": 0.55, "color": "#FFFFFF"}), "you": ("mask", {"shape": "person", "invert": True, "soft": 0}),
            "both": ("merge", {"y": -0.12, "curves": (_moves("y", (0, 0.1), (0.4, -0.12)), _moves("opacity", (0, 0), (0.25, 1)))}),
        }, "video>both words>both.over you>both.mask both>result"), "text words person depth"),
        Ready("floating", "Small over a soft background", "The video in the middle, with a blurred, larger one behind it", _comp({
            "soft": ("effect:blur", {"strength": 0.8}), "dark": ("effect:wash", {"strength": 0.25, "color": "#101018"}),
            "both": ("merge", {"curves": (_moves("zoom", (0, 1), (0.5, 0.72)),)}),
        }, "video>soft soft>dark dark>both video>both.over both>result"), "frame picture in picture blur"),
        Ready("spotlight", "Look here", "Everything gets dark, except one round place. Move it to what matters", _comp({
            "dark": ("color", {"color": "#05060C"}), "place": ("mask", {"shape": "circle", "wide": 0.62, "high": 0.62, "soft": 0.35, "invert": True}),
            "both": ("merge", {"curves": (_moves("opacity", (0, 0), (0.35, 0.78)),)}),
        }, "video>both dark>both.over place>both.mask both>result"), "vignette focus circle dark"),
        Ready("dream", "Dream light", "What is bright starts to shine softly", _comp({
            "soft": ("effect:blur", {"strength": 0.55}), "both": ("merge", {"blend": "screen", "opacity": 0.6}),
        }, "video>soft video>both soft>both.over both>result"), "glow soft romantic"),
        Ready("two_lights", "Two lights", "Colored light from both sides, like in a music video", _comp({
            "lights": ("color", {"way": "right", "color": "#FF2E88", "color2": "#1B6BFF"}), "both": ("merge", {"blend": "overlay", "opacity": 0.75}),
        }, "video>both lights>both.over both>result"), "neon color music pink blue"),
        Ready("sharp_you", "Only you are sharp", "The background is blurred and a little darker, the person stays as it is", _comp({
            "soft": ("effect:blur", {"strength": 0.45}), "you": ("mask", {"shape": "person", "invert": True, "soft": 0.1}),
        }, "video>soft you>soft.mask soft>result"), "portrait background blur person"),
        Ready("cinema_stripe", "Sharp stripe", "Sharp in the middle, blurred above and below, like a small model", _comp({
            "soft": ("effect:blur", {"strength": 0.6}), "middle": ("mask", {"shape": "stripe", "high": 0.55, "soft": 0.7, "invert": True}),
        }, "video>soft middle>soft.mask soft>result"), "tilt shift miniature"),
        Ready("echo", "Ghost zoom", "A larger, see-through copy comes toward you", _comp({
            "both": ("merge", {"blend": "lighten", "curves": (_moves("zoom", (0, 1), (0.7, 1.35)), _moves("opacity", (0, 0.75), (0.7, 0)))}),
        }, "video>both video>both.over both>result"), "beat music pulse copy"),
        Ready("own_light", "My light or smoke", "Lays your own clip of light, smoke or dust over the video. Choose the file in the box Picture or clip", _comp({
            "clip": ("media", {}), "both": ("merge", {"blend": "screen"}),
        }, "video>both clip>both.over both>result"), "vfx overlay fire footage"),
        Ready("green_screen", "My green screen clip", "Lays your own clip over the video and takes its green away. Choose the file in the box Picture or clip", _comp({
            "clip": ("media", {}), "away": ("key", {"color": "#00C030"}), "both": ("merge", {}),
        }, "clip>away video>both away>both.over both>result"), "vfx chroma key"),
        Ready("hit", "Hit with sound", "A shake, a flash and your own sound together. Choose the file in the box Sound", _comp({
            "shake": ("effect:shake", {"curves": (_moves("strength", (0, 1), (0.5, 0)),)}), "flash": ("effect:rgb", {"curves": (_moves("strength", (0, 1), (0.4, 0)),)}),
            "sound": ("sound", {}),
        }, "video>shake shake>flash flash>result sound>result.sound"), "sfx impact boom"),
    )  # fmt: skip


def settings_of(one: Ready) -> dict:
    return EffectSettings(kind="fusion", text=one.name, comp=one.comp).model_dump()
