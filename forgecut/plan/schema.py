"""The edit plan.

Local edits, AI edits and manual edits all change this one plan, and the timeline,
edit list, preview and export all read from it. Plans never change in place: an
edit makes a new plan, so undo only has to keep the old one.

How time works
- `video` is the play order. A Clip is a part that plays, a Cut is a part that was
  removed. Both use seconds in the source file. A Cut takes no time in the finished
  video; turn it off (`enabled=False`) and that part plays again. A Clip that is turned
  off doesn't play either.
- A layer with a `clip_id` belongs to that Clip and also uses seconds in the source
  file. When the clip is moved, trimmed or restored, the layer stays in sync. It can
  also belong to a Cut: then it is hidden, and comes back when that part is restored.
- A sound effect with a `clip_id` starts at a moment of the source, but plays at its own
  speed: its length is in seconds of the finished video. It can sound on after its clip.
- A layer without a `clip_id` (music, a color look over everything) uses seconds in
  the finished video. Music can be longer than the video: then it stops where the video stops.
- A Cleanup is for the whole video, whatever its times are.
- A transition stays at the start (or the end) of its clip. Its length, end minus start, is in seconds of
  the finished video. Half of it is before the cut and half after it, so it never changes the length of the video.
- A graphic is like a sound effect: it starts at a moment of its clip, and its length and the times of its texts
  are in seconds of the finished video. So it can go on over the next cuts. An overlay does the same, and an
  effect that belongs to a clip. An effect without a clip lies over the finished video, like a color look.
- What must last until the end, however long the video becomes, ends at `WHOLE`.
- A setting with a `Curve` changes over time. The marks of a clip, and those of the zooms and colors that belong to
  a clip, are at seconds in the source file, so they stay with the picture. All other marks are at seconds of the
  finished video, counted from the start of their layer. A curve for the `speed` of a clip is a time remap.

`timing.py` turns this into times in the finished video.
"""

from enum import StrEnum
from typing import Annotated, ClassVar, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

PLAN_VERSION = 1
TINY = 1e-4  # seconds; adding up times is not exact
WHOLE = 360000.0  # seconds; longer than any video

Seconds = Annotated[float, Field(ge=0)]
Fraction = Annotated[float, Field(ge=0, le=1)]
Signed = Annotated[float, Field(ge=-1, le=1)]
Volume = Annotated[float, Field(ge=0, le=4)]
HexColor = Annotated[str, Field(pattern=r"^#[0-9A-Fa-f]{6}$")]
EditId = Annotated[str, Field(min_length=1, max_length=64)]


def new_id() -> str:
    return uuid4().hex[:12]


class MadeBy(StrEnum):
    AUTO = "auto"
    AI = "ai"
    MANUAL = "manual"


class Agent(StrEnum):
    DIRECTOR = "director"
    CUTTER = "cutter"
    SUBTITLE = "subtitle"
    EFFECTS = "effects"
    COLOR = "color"
    SOUND = "sound"
    CHECKER = "checker"


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class Edit(Model):
    """What every edit has, whatever its type."""

    id: EditId = Field(default_factory=new_id)
    start: Seconds
    end: Seconds
    made_by: MadeBy = MadeBy.MANUAL
    agent: Agent | None = None
    reason: str = Field(default="", max_length=300)
    enabled: bool = True
    locked: bool = False

    @model_validator(mode="after")
    def _ends_after_start(self):
        if self.end <= self.start:
            raise ValueError(f"end ({self.end:g}) must be after start ({self.start:g})")
        return self


# Settings that change over time

SMOOTH = (0.42, 0.0, 0.58, 1.0)


class Mark(Model):
    """What a setting is at one moment. Others call this a keyframe."""

    at: float = Field(ge=-WHOLE, le=WHOLE)
    value: float
    bend: tuple[Fraction, Annotated[float, Field(ge=-3, le=4)], Fraction, Annotated[float, Field(ge=-3, le=4)]] = Field(
        default=SMOOTH, description="The two handles of the curve to the next mark, as shares of the time and of the way between them"
    )
    hold: bool = Field(default=False, description="It stays like this until the next mark, and then jumps")


class Curve(Model):
    """The marks of one setting. Before the first and after the last one it stays as it is there."""

    name: str
    marks: tuple[Mark, ...] = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def _in_order(self):
        if any(b.at - a.at < TINY for a, b in zip(self.marks, self.marks[1:])):
            raise ValueError(f'the marks of "{self.name}" are not in order')
        return self


class Moving(Model):
    """Settings of which some can have a curve. `curves.py` says what they are at a moment."""

    MOVES: ClassVar[tuple[str, ...]] = ()

    curves: tuple[Curve, ...] = ()

    @model_validator(mode="after")
    def _curves_fit(self):
        names = [c.name for c in self.curves]
        if len(set(names)) < len(names) or not set(names) <= set(self.MOVES):
            raise ValueError(f"these settings can't have the curves {', '.join(names)}")
        return self


Blend = Literal["normal", "screen", "add", "lighten", "multiply", "darken", "overlay", "soft_light", "hard_light", "difference", "color", "light"]


# The video track


class Crop(Model):
    """How much to trim off each side, as a share of the picture."""

    left: Fraction = 0
    top: Fraction = 0
    right: Fraction = 0
    bottom: Fraction = 0

    @model_validator(mode="after")
    def _leaves_a_picture(self):
        if self.left + self.right >= 1 or self.top + self.bottom >= 1:
            raise ValueError("crop removes the whole picture")
        return self


class ClipSettings(Moving):
    MOVES = ("speed", "volume", "scale", "x", "y", "rotation", "motion_blur")

    speed: float = Field(default=1, ge=0.05, le=10)
    between: Literal["none", "mix", "make"] = Field(
        default="none", description="The pictures between two pictures of the file, for slow motion. none: the last one stays. mix: both at once. make: new pictures, from how everything moves"
    )
    motion_blur: Fraction = Field(default=0, description="What moves is blurred, like by a slow shutter")
    volume: Volume = 1
    fade_in: Seconds = Field(default=0, description="Of the sound, in seconds of the finished video")
    fade_out: Seconds = 0
    crop: Crop = Crop()
    x: Signed = 0
    y: Signed = 0
    scale: float = Field(default=1, ge=0.1, le=10)
    rotation: float = Field(default=0, ge=-180, le=180)


class Clip(Edit):
    type: Literal["clip"] = "clip"
    media_id: str
    settings: ClipSettings = ClipSettings()


class CutSettings(Model):
    kind: Literal["silence", "pause", "filler", "repeat", "mistake", "boring", "off_topic", "other"] = "other"
    clip: ClipSettings | None = Field(default=None, description="How the clip was set that this part belonged to, for when it is brought back")


class Cut(Edit):
    type: Literal["cut"] = "cut"
    media_id: str
    settings: CutSettings = CutSettings()


# The layers


class Follow(Model):
    """The null that a layer follows, and how that null was when the layer began to follow it. The layer moves as
    much as the null did since then, so nothing jumps at the moment they are tied together."""

    id: str = Field(max_length=64)
    x: float = 0.5
    y: float = 0.5
    size: float = Field(default=1, gt=0)
    turn: float = 0
    depth: float = 0
    tilt_x: float = 0
    tilt_y: float = 0


class Layer(Edit):
    clip_id: str | None = None
    level: float | None = Field(default=None, ge=-1000, le=1000, description="Its place in the stack. Higher is on top. None is the normal place of its type, see `stack.py`")
    follows: Follow | None = Field(default=None, description="A null. When it is gone or turned off, the layer stays where it is by itself")
    flat: bool = Field(default=False, description="It stays on the screen: the camera doesn't move it")


class ZoomSettings(Moving):
    MOVES = ("strength", "focus_x", "focus_y")

    style: Literal["punch", "push", "pull"] = Field(default="punch", description="pull starts close and goes back at once, for the first second of a video")
    strength: float = Field(default=1.2, ge=1, le=4)
    focus_x: Fraction = 0.5
    focus_y: Fraction = 0.5


class Zoom(Layer):
    type: Literal["zoom"] = "zoom"
    settings: ZoomSettings = ZoomSettings()


class FramePoint(Model):
    time: Seconds
    x: Fraction
    y: Fraction


class ReframeSettings(Model):
    """Where the crop window is centered over time."""

    path: tuple[FramePoint, ...] = Field(min_length=1)


class Reframe(Layer):
    type: Literal["reframe"] = "reframe"
    settings: ReframeSettings


TransitionKind = Literal[
    "crossfade", "fade_black", "fade_white", "fade_color", "dissolve", "luma", "blur", "ink",
    "slide", "whip", "cover", "reveal", "bounce", "strips", "split", "film", "stretch",
    "wipe", "diagonal", "clock", "circle", "circle_close", "diamond", "heart", "star", "doors", "blinds", "checker", "squares", "tear",
    "zoom_in", "zoom_out", "spin", "swirl", "flip", "cube", "lens", "ripple", "shake",
    "flash", "light_leak", "burn", "glitch", "rgb", "pixels", "tv_off",
]  # fmt: skip


class TransitionSettings(Model):
    """What each kind does, and which of these settings it uses, is in `fx/passing.py`."""

    kind: TransitionKind = "crossfade"
    at: Literal["start", "end"] = Field(default="start", description="start: from the clip before, or from black. end: to black, for the end of the video")
    way: Literal["left", "right", "up", "down"] = Field(default="left", description="Where it moves to")
    strength: Fraction = 0.5
    soft: Fraction = Field(default=0.2, description="How soft its edge is")
    color: HexColor = "#FFFFFF"
    seed: int = Field(default=0, ge=0, le=9999, description="Another number gives another pattern")


class Transition(Layer):
    """Leads into the clip it belongs to, or out of it."""

    type: Literal["transition"] = "transition"
    settings: TransitionSettings = TransitionSettings()


class Word(Model):
    text: str = Field(min_length=1)
    start: Seconds
    end: Seconds
    sure: Fraction = Field(default=1, description="How sure the speech model was")
    strong: bool = Field(default=False, description="An important word. Some styles show it in the highlight color")


CaptionStyle = Literal["highlight", "bold_reel", "simple", "cinematic", "small_words"]


class CaptionSettings(Model):
    words: tuple[Word, ...] = Field(min_length=1)
    style: CaptionStyle = "simple"
    font: str = "Arial"
    size: float = Field(default=0.05, gt=0, le=0.5, description="Share of the video height")
    color: HexColor = "#FFFFFF"
    highlight: HexColor = "#FFD24A"
    outline: HexColor = "#000000"
    x: Fraction = Field(default=0.5, description="The middle of the text")
    y: Fraction = 0.85
    joined: bool = Field(default=False, description="Shown as one line with the caption before it, when nothing plays between them")
    after: str = Field(default="", description="The id of the caption with the words before these, when a cut divided the line")


class Caption(Layer):
    type: Literal["caption"] = "caption"
    settings: CaptionSettings

    @model_validator(mode="after")
    def _words_in_order_and_inside(self):
        at = self.start
        for word in self.settings.words:
            if word.start < at - TINY or word.end < word.start or word.end > self.end + TINY:
                raise ValueError(f'timing of the word "{word.text}" is out of order or outside its caption')
            at = word.end
        return self


class ColorSettings(Moving):
    MOVES = ("intensity", "brightness", "contrast", "saturation", "temperature", "vignette", "grain")

    look: Literal["none", "teal_orange", "warm_film", "moody", "black_white", "custom"] = "none"
    lut: str = Field(default="", max_length=120, pattern=r'^([^\\/:*?"<>|\x00-\x1f]+\.cube)?$', description="For a custom look: the name of its file in the folder with looks")
    intensity: Fraction = 1
    brightness: Signed = 0
    contrast: Signed = 0
    saturation: Signed = 0
    temperature: Signed = 0
    vignette: Fraction = 0
    grain: Fraction = 0


class Color(Layer):
    """Without a clip it lies over everything that plays then."""

    type: Literal["color"] = "color"
    settings: ColorSettings = ColorSettings()


class BarsSettings(Moving):
    MOVES = ("ratio",)

    ratio: float = Field(default=2.39, ge=0.4, le=4, description="Width of the picture between the bars, for a height of 1")


class Bars(Layer):
    """Letterbox: black bars, so the picture looks wider."""

    type: Literal["bars"] = "bars"
    settings: BarsSettings = BarsSettings()


DEPTH = "How far behind the usual place it is, in short sides of the video. Below 0 it is nearer to us"
Depth = Annotated[float, Field(ge=-1.8, le=12)]
Tilt = Annotated[float, Field(ge=-85, le=85)]


class PathPoint(Model):
    """A point of a shape that the user drew. The box of the shape goes from -1 to 1, and `y` goes down. The handles are
    counted from the point: without them there is a corner."""

    x: float = Field(ge=-20, le=20)
    y: float = Field(ge=-20, le=20)
    in_x: float = Field(default=0, ge=-20, le=20, description="The handle towards the point before")
    in_y: float = Field(default=0, ge=-20, le=20)
    out_x: float = Field(default=0, ge=-20, le=20, description="The handle towards the next point")
    out_y: float = Field(default=0, ge=-20, le=20)


class EffectSettings(Moving):
    """A video effect. What each kind does, which of these settings it uses and how they are called is in `fx/`."""

    MOVES = ("strength", "amount", "size", "angle", "x", "y", "move_x", "move_y", "zoom", "tilt_x", "tilt_y", "turn_x", "turn_y", "blur", "opacity", "depth",
             "wide", "high", "corner", "border", "begin", "until", "shift", "morph", "shadow", "glow")  # fmt: skip

    kind: str = Field(default="glitch", pattern=r"^[a-z0-9_]{1,40}$")
    where: Literal["all", "person", "behind"] = Field(default="all", description="person: only on the person. behind: on everything but the person")
    strength: Fraction = 0.6
    speed: Fraction = 0.5
    size: Fraction = 0.5
    amount: Fraction = 0.5
    angle: float = Field(default=0, ge=-3600, le=3600, description="Degrees")
    x: Fraction = 0.5
    y: Fraction = 0.5
    color: HexColor = "#FFFFFF"
    color2: HexColor = "#000000"
    color3: HexColor = "#FFFFFF"
    text: str = Field(default="", max_length=400, description="Motion graphics can have several lines")
    font: str = Field(default="", max_length=80)
    way: str = Field(default="", pattern=r"^[a-z0-9_]{0,30}$", description="How it comes and goes")
    skin: str = Field(default="", pattern=r"^[a-z0-9_]{0,30}$", description="What a 3D thing is made of")
    shape: str = Field(default="", pattern=r"^[a-z0-9_]{0,30}$")
    media_id: str = Field(default="", max_length=64, description="A picture, a clip or a 3D model of the user in the effect")
    fade_in: float = Field(default=0, ge=0, le=20, description="Seconds in which it comes")
    fade_out: float = Field(default=0, ge=0, le=20)
    seed: int = Field(default=0, ge=0, le=9999, description="Another number gives another pattern")
    move_x: float = Field(default=0, ge=-3, le=3, description="How far the picture moves, as a share of its width")
    move_y: float = Field(default=0, ge=-3, le=3)
    zoom: float = Field(default=1, ge=0.05, le=20, description="How close the picture is")
    tilt_x: float = Field(default=0, ge=-85, le=85, description="Degrees. The top goes away from us")
    tilt_y: float = Field(default=0, ge=-85, le=85, description="Degrees. The right side goes away from us")
    turn_x: float = Field(default=0, ge=-3600, le=3600, description="Degrees, of a 3D thing. Its top goes away from us")
    turn_y: float = Field(default=0, ge=-3600, le=3600, description="Degrees, of a 3D thing around its upright middle")
    blur: Fraction = Field(default=0, description="How much its own movement is blurred")
    edge: Literal["black", "mirror", "stretch", "blur"] = Field(default="black", description="What is seen where the picture moved away")
    opacity: Fraction = 1
    blend: Blend = Field(default="normal", description="How it comes together with the picture below it")
    depth: Depth = Field(default=0, description="For what is drawn over the picture, such as a title. " + DEPTH)
    wide: float = Field(default=0.5, ge=0, le=6, description="Of a shape, as a share of the short side of the video")
    high: float = Field(default=0.5, ge=0, le=6)
    corner: Fraction = Field(default=0, description="How round the corners of a shape are")
    count: float = Field(default=5, ge=3, le=24, description="How many corners a polygon or a star has")
    border: float = Field(default=0.02, ge=0, le=0.5, description="How wide the line around a shape is, as a share of the short side")
    line: str = Field(default="", pattern=r"^[a-z0-9_]{0,30}$", description="How that line looks")
    tip: str = Field(default="", pattern=r"^[a-z0-9_]{0,30}$", description="What is at the ends of an open line")
    begin: Fraction = Field(default=0, description="Where the line begins, as a share of its length")
    until: Fraction = Field(default=1, description="And where it ends")
    shift: float = Field(default=0, ge=-50, le=50, description="How far both are moved along the line. 1 is once around")
    becomes: str = Field(default="", pattern=r"^[a-z0-9_]{0,30}$", description="The other shape that it turns into")
    morph: Fraction = Field(default=1, description="How far it has turned into that shape")
    shadow: Fraction = 0
    glow: Fraction = 0
    path: tuple[PathPoint, ...] = Field(default=(), max_length=300, description="A shape that the user drew with the pen")
    closed: bool = Field(default=True, description="Whether that one goes back to its first point")
    comp: "Comp | None" = Field(default=None, description="For the kind fusion: what it is made of")
    code: "CodeSong | None" = Field(default=None, description="For the kind coding: what is typed. Without it, the text is typed")

    def files(self) -> set[str]:
        """The media files in it."""
        return ({self.media_id} if self.media_id else set()) | (self.comp.media_ids() if self.comp else set())

    def without_file(self, media_id: str = "") -> "EffectSettings":
        """It has this file no more. Without an id, it has none at all."""
        changes = {"media_id": ""} if self.media_id and media_id in ("", self.media_id) else {}
        if self.code and media_id in ("", self.code.media_id):
            changes["code"] = None
        if self.comp:
            changes["comp"] = self.comp.without_file(media_id)
        return self.model_copy(update=changes) if changes else self


# A coding edit: the words of a song, typed as code


class SungWord(Model):
    """Its times are seconds in the file of the song."""

    text: str = Field(min_length=1, max_length=60)
    start: Seconds
    end: Seconds


class CodeLine(Model):
    """One line of code. Its words say when it is typed, see `coding/typed.py`. Without words it is typed right after the line before."""

    code: str = Field(default="", max_length=200)
    depth: int = Field(default=0, ge=0, le=12, description="How many times it is indented")
    words: tuple[SungWord, ...] = Field(default=(), max_length=60)
    extra: Literal["", "error", "suggest", "ghost", "select"] = Field(default="", description="What the editor shows beside it")
    note: str = Field(default="", max_length=60, description="What the error says")


class CodeSong(Model):
    """What is typed, and the song it belongs to. All times are seconds in the file of the song, so the code stays with the song when it is moved or cut."""

    media_id: str = Field(default="", max_length=64)
    begin: Seconds = 0
    end: Seconds = 0
    lines: tuple[CodeLine, ...] = Field(default=(), max_length=3000)
    beats: tuple[Seconds, ...] = Field(default=(), max_length=20000)
    power: tuple[Fraction, ...] = Field(default=(), max_length=20000, description="How strong each beat is")
    language: str = Field(default="typescript", pattern=r"^[a-z0-9_]{1,30}$")
    title: str = Field(default="", max_length=80, description="The name of the file in the editor")
    maker: str = Field(default="", max_length=60)


# Fusion: an effect that the user builds from connected boxes


class NodeSettings(Moving):
    """Of every box that isn't an effect. Which ones are used is in `fusion/kinds.py`."""

    MOVES = ("opacity", "x", "y", "zoom", "angle", "wide", "high", "soft", "amount", "size", "volume")

    blend: Blend = "normal"
    opacity: Fraction = 1
    x: float = Field(default=0, ge=-3, le=3, description="How far its middle is from the middle of the video, as a share of its width")
    y: float = Field(default=0, ge=-3, le=3)
    zoom: float = Field(default=1, ge=0.02, le=20)
    angle: float = Field(default=0, ge=-180, le=180)
    shape: Literal["circle", "box", "stripe", "person", "light"] = "circle"
    wide: float = Field(default=0.5, ge=0, le=3)
    high: float = Field(default=0.5, ge=0, le=3)
    soft: Fraction = 0.2
    invert: bool = False
    media_id: str = Field(default="", max_length=64)
    source_start: Seconds = 0
    loop: bool = Field(default=True, description="A clip starts again when it is over")
    fit: Literal["cover", "inside"] = "cover"
    volume: Volume = 0.8
    delay: Seconds = Field(default=0, description="Seconds after the effect starts")
    fade_in: Seconds = 0
    fade_out: Seconds = 0
    color: HexColor = "#FF8A3D"
    color2: HexColor = "#3A6BFF"
    way: Literal["plain", "down", "right", "around"] = Field(default="plain", description="plain: one color. The others go from the first color to the second one")
    text: str = Field(default="Text", max_length=120)
    font: str = Field(default="Impact", max_length=80)
    size: float = Field(default=0.16, gt=0, le=2, description="Of the letters, compared with the short side")
    amount: Fraction = 0.4


class _Node(Model):
    id: EditId = Field(default_factory=new_id)
    left: float = Field(default=0, ge=-100_000, le=100_000, description="Its place in the panel")
    top: float = Field(default=0, ge=-100_000, le=100_000)
    on: bool = True


class EffectNode(_Node):
    kind: Literal["effect"] = "effect"
    settings: EffectSettings


PlainKind = Literal["video", "result", "merge", "mask", "media", "color", "text", "key", "sound"]


class PlainNode(_Node):
    kind: PlainKind
    settings: NodeSettings = NodeSettings()


Node = Annotated[EffectNode | PlainNode, Field(discriminator="kind")]
Port = Literal["in", "over", "mask", "sound"]
PORTS: dict[str, tuple[Port, ...]] = {
    "video": (), "result": ("in", "sound"), "effect": ("in", "mask"), "merge": ("in", "over", "mask"), "mask": ("in",), "media": (), "color": (), "text": (), "key": ("in",), "sound": (),
}  # fmt: skip


class Link(Model):
    source: str
    target: str
    port: Port = "in"


class Comp(Model):
    """Boxes and the lines between them. The picture goes from `video` to `result`."""

    nodes: tuple[Node, ...] = Field(max_length=80)
    links: tuple[Link, ...] = Field(default=(), max_length=300)

    @model_validator(mode="after")
    def _makes_sense(self):
        kinds = {n.id: n.kind for n in self.nodes}
        if len(kinds) < len(self.nodes) or [*kinds.values()].count("video") != 1 or [*kinds.values()].count("result") != 1:
            raise ValueError("it needs one box for the video, one for the result, and every box needs its own id")
        taken, below = set(), {}
        for link in self.links:
            if link.source not in kinds or link.target not in kinds or link.port not in PORTS[kinds[link.target]] or kinds[link.source] == "result":
                raise ValueError("a line goes to a place that doesn't exist")
            if (kinds[link.source] == "sound") != (link.port == "sound"):
                raise ValueError("a sound only goes to the sound of the result")
            if link.port != "sound" and (link.target, link.port) in taken:
                raise ValueError("two lines go to the same place")
            taken.add((link.target, link.port))
            below.setdefault(link.target, []).append(link.source)
        seen: dict[str, int] = {}

        def visit(node: str) -> None:
            if seen.get(node) == 1:
                raise ValueError("the lines go in a circle")
            if node not in seen:
                seen[node] = 1
                for before in below.get(node, ()):
                    visit(before)
                seen[node] = 2

        for node in kinds:
            visit(node)
        return self

    def node(self, node_id: str) -> "EffectNode | PlainNode | None":
        return next((n for n in self.nodes if n.id == node_id), None)

    def media_ids(self) -> set[str]:
        found = {n.settings.media_id for n in self.nodes if n.kind in ("media", "sound") and n.settings.media_id}
        for n in self.nodes:
            if n.kind == "effect":
                found |= n.settings.files()
        return found

    def without_file(self, media_id: str = "") -> "Comp":
        """The boxes with this file have none any more. Without an id, none of them has one."""

        def cleared(n: "EffectNode | PlainNode") -> "EffectNode | PlainNode":
            if n.kind == "effect":
                return n.model_copy(update={"settings": n.settings.without_file(media_id)}) if n.settings.files() else n
            return n.model_copy(update={"settings": n.settings.model_copy(update={"media_id": ""})}) if n.settings.media_id and media_id in ("", n.settings.media_id) else n

        return self.model_copy(update={"nodes": tuple(map(cleared, self.nodes))})


for _model in (EffectSettings, EffectNode, PlainNode, Comp):
    _model.model_rebuild()


class Effect(Layer):
    """Without a clip it lies over everything that plays then."""

    type: Literal["effect"] = "effect"
    settings: EffectSettings = EffectSettings()


class GraphicText(Model):
    text: str = Field(min_length=1, max_length=60)
    at: Seconds = Field(default=0, description="When it appears, in seconds of the finished video after the graphic starts")


class GraphicSettings(Model):
    """Paper cut-outs that move into the picture."""

    kind: Literal["behind", "list", "frame"] = Field(
        default="behind", description="behind: paper covers the room behind the person. list: a page of paper with numbered lines. frame: the video becomes a picture on paper"
    )
    texts: tuple[GraphicText, ...] = Field(default=(), max_length=6, description="The title, or the lines of a list")
    y: Fraction = Field(default=0.15, description="The middle of the title")
    lower: float = Field(default=0, ge=0, le=0.4, description="How far the person moves down to leave room for the title, as a share of the height")
    color: HexColor = Field(default="#FFD93B", description="Of the highlighter")
    accent: HexColor = Field(default="#2FA39B", description="Of the tape and the small pieces")
    paper: HexColor = "#EFE9DB"
    font: str = "Impact"
    seed: int = Field(default=0, ge=0, le=9999, description="Another number lays the paper in another way")
    subtitles: bool = Field(default=True, description="Whether subtitles are shown on it")


class Graphic(Layer):
    type: Literal["graphic"] = "graphic"
    settings: GraphicSettings = GraphicSettings()


OverlayLook = Literal["sticker", "card", "paper", "full", "plain", "polaroid", "circle", "neon", "window", "phone", "comic"]
Way = Literal["pop", "slide", "fade", "none", "rise", "drop", "grow", "slam", "spin", "flip", "swing", "bounce", "roll", "wipe", "blur", "flicker"]
Loop = Literal["none", "float", "wiggle", "pulse", "heartbeat", "swing", "spin", "shake", "bounce", "orbit", "jelly", "drift", "blink"]


class OverlaySettings(Moving):
    """A picture or a clip that lies over the video. Without a file it is a stand-in: a drawing of the same thing,
    until the user puts a file of their own there."""

    MOVES = ("x", "y", "size", "turn", "opacity", "shadow", "edge", "loop_strength", "depth", "tilt_x", "tilt_y")

    media_id: str = Field(default="", max_length=64, description="The picture or the clip. Empty for a stand-in")
    shows: str = Field(default="", max_length=60, description="What it is a picture of, such as coffee")
    icon: str = Field(default="", max_length=16, description="The emoji on the stand-in")
    look: OverlayLook = Field(
        default="sticker", description="sticker: with a white edge around it. card: a picture with round corners. paper: glued on, with tape. full: over the whole video. The others are painted in `graphics/frames.py`"
    )
    x: float = Field(default=0.5, ge=-1, le=2, description="Its middle, as a share of the video")
    y: float = Field(default=0.3, ge=-1, le=2)
    size: float = Field(default=0.42, ge=0.08, le=2, description="Its longest side, compared with the short side of the video")
    turn: float = Field(default=0, ge=-180, le=180, description="Degrees")
    depth: Depth = Field(default=0, description=DEPTH)
    tilt_x: Tilt = Field(default=0, description="Degrees. The top goes away from us")
    tilt_y: Tilt = Field(default=0, description="Degrees. The right side goes away from us")
    enter: Way = Field(default="pop", description="How it comes. See `graphics/moves.py`")
    leave: Literal["same", Way] = Field(default="same", description="How it goes")
    come: float = Field(default=0.26, ge=0.05, le=3, description="Seconds in which it comes")
    go: float = Field(default=0.2, ge=0.05, le=3)
    loop: Loop = Field(default="none", description="What it does while it is there")
    loop_speed: Fraction = 0.5
    loop_strength: Fraction = 0.5
    opacity: float = Field(default=1, ge=0, le=1)
    blend: Blend = Field(default="normal", description="How it comes together with the picture below it")
    shadow: Fraction = Field(default=0.42, description="How dark its shadow is")
    edge: float = Field(default=1, ge=0, le=3, description="How wide the edge around it is. 1 is normal for its look")
    edge_color: HexColor = "#FFFFFF"
    mirror: bool = Field(default=False, description="Left and right are changed")
    key: bool = Field(default=False, description="Green screen: the parts of the file in `key_color` are taken out")
    key_color: HexColor = "#00B140"
    key_amount: Fraction = Field(default=0.4, description="How far from that color it may be")
    key_soft: Fraction = 0.3
    source_start: Seconds = Field(default=0, description="Where a clip starts. After its end the last picture stays")
    label: bool = Field(default=False, description="Whether its word is written below it. On a stand-in it always is")
    color: HexColor = Field(default="#FFD93B", description="Of the stand-in, and of its word")
    seed: int = Field(default=0, ge=0, le=9999, description="Another number tears the paper in another way")

    @property
    def stand_in(self) -> bool:
        return not self.media_id


class Overlay(Layer):
    type: Literal["overlay"] = "overlay"
    settings: OverlaySettings = OverlaySettings()


# A null, and the camera. `render/room.py` has the rules of the room in which everything stands


class NullSettings(Moving):
    """Something that is never seen. Other layers follow it: they move, grow and turn around it together."""

    MOVES = ("x", "y", "size", "turn", "depth", "tilt_x", "tilt_y", "wiggle")

    name: str = Field(default="Null", max_length=40)
    x: float = Field(default=0.5, ge=-2, le=3, description="Its place, as a share of the video. What follows it turns around this place")
    y: float = Field(default=0.5, ge=-2, le=3)
    size: float = Field(default=1, ge=0.02, le=20)
    turn: float = Field(default=0, ge=-3600, le=3600, description="Degrees")
    depth: Depth = Field(default=0, description=DEPTH)
    tilt_x: Tilt = Field(default=0, description="Degrees. The top goes away from us")
    tilt_y: Tilt = Field(default=0, description="Degrees. The right side goes away from us")
    wiggle: Fraction = Field(default=0, description="Moves around its place by chance")
    wiggle_speed: Fraction = 0.35
    seed: int = Field(default=0, ge=0, le=9999)


class Null(Layer):
    type: Literal["null"] = "null"
    settings: NullSettings = NullSettings()


class CameraSettings(Moving):
    """Looks at the video and everything that lies over it, but not at the subtitles. What is farther away moves less."""

    MOVES = ("x", "y", "z", "zoom", "turn", "tilt_x", "tilt_y", "focus", "blur", "shake", "behind")

    move: str = Field(default="", pattern=r"^[a-z0-9_]{0,30}$", description="The ready-made move that it started as")
    x: float = Field(default=0.5, ge=-3, le=4, description="The place it is in front of, as a share of the video")
    y: float = Field(default=0.5, ge=-3, le=4)
    z: float = Field(default=0, ge=-10, le=12, description="How far forward it is, in short sides of the video. It passes what is nearer")
    zoom: float = Field(default=1, ge=0.1, le=12, description="Closer by the lens only: everything grows the same")
    turn: float = Field(default=0, ge=-3600, le=3600, description="Degrees")
    tilt_x: Tilt = Field(default=0, description="Degrees. It looks from higher up")
    tilt_y: Tilt = Field(default=0, description="Degrees. It looks from the right")
    way: Literal["orbit", "head"] = Field(default="orbit", description="orbit: it goes around what it looks at. head: it stays where it is and looks around")
    lens: float = Field(default=50, ge=12, le=300, description="Millimeters. A short one shows more depth")
    behind: float = Field(default=1.0, ge=0, le=12, description="How far behind everything else the video is. It keeps its size")
    focus: Depth = Field(default=0, description="The depth that is sharp")
    blur: Fraction = Field(default=0, description="How soft everything is that is not at that depth")
    shake: Fraction = 0
    shake_speed: Fraction = 0.4
    seed: int = Field(default=0, ge=0, le=9999)
    trail: Fraction = Field(default=0.35, description="Motion blur of a quick move")
    edge: Literal["mirror", "stretch", "black"] = Field(default="mirror", description="What is seen beside the video")
    come: float = Field(default=0, ge=0, le=20, description="Seconds in which it goes to its place")
    go: float = Field(default=0, ge=0, le=20)


class Camera(Layer):
    type: Literal["camera"] = "camera"
    settings: CameraSettings = CameraSettings()


class SoundSettings(Moving):
    MOVES = ("volume",)

    media_id: str
    source_start: Seconds = 0
    volume: Volume = 1
    fade_in: Seconds = 0
    fade_out: Seconds = 0


class Sound(Layer):
    type: Literal["sound"] = "sound"
    settings: SoundSettings


class MusicSettings(SoundSettings):
    volume: Volume = 0.3
    duck: Fraction = Field(default=0.6, description="How much to lower the music under speech")


class Music(Layer):
    type: Literal["music"] = "music"
    settings: MusicSettings


class CleanupSettings(Model):
    noise: Fraction = Field(default=0.7, description="How much of the background noise goes away")
    even: Fraction = Field(default=0.6, description="How much quiet and loud speech come together")
    loudness: float | None = Field(default=-14, ge=-30, le=-8, description="LUFS of the finished video. None leaves it as it is")


class Cleanup(Layer):
    type: Literal["cleanup"] = "cleanup"
    settings: CleanupSettings = CleanupSettings()


VideoEdit = Annotated[Clip | Cut, Field(discriminator="type")]
LayerEdit = Annotated[
    Zoom | Reframe | Transition | Effect | Caption | Graphic | Overlay | Color | Bars | Null | Camera | Sound | Music | Cleanup, Field(discriminator="type")
]
OWN_LENGTH = ("sound", "graphic", "overlay", "effect", "null", "camera")  # these start in source seconds, and last in seconds of the finished video
WITH_FILE = ("sound", "music", "overlay")  # these can have a file of their own


class Format(Model):
    """The shape of the finished video. Unset means: same as the first clip."""

    width: int = Field(ge=16, le=8192, multiple_of=2)
    height: int = Field(ge=16, le=8192, multiple_of=2)
    fps: float = Field(gt=0, le=240)


class Track(Model):
    hidden: bool = Field(default=False, description="Not shown, or for sound: muted. In the preview and in the finished video")
    locked: bool = Field(default=False, description="Nothing on it changes until it is unlocked")


class Tracks(Model):
    video: Track = Track()
    subtitles: Track = Track()
    voice: Track = Track()
    effects: Track = Track()
    transitions: Track = Track()
    fx: Track = Track()
    graphics: Track = Track()
    overlays: Track = Track()
    look: Track = Track()
    room: Track = Track()
    music: Track = Track()
    sounds: Track = Track()


TRACK_OF = {
    "clip": "video", "cut": "video", "zoom": "effects", "reframe": "effects", "transition": "transitions", "effect": "fx", "graphic": "graphics", "overlay": "overlays", "color": "look", "bars": "look", "null": "room", "camera": "room",
    "caption": "subtitles", "cleanup": "voice", "music": "music", "sound": "sounds",
}  # fmt: skip


class Kept(Model):
    """A part of a file the user brought back by hand. Auto Cut leaves it in."""

    media_id: str
    start: Seconds
    end: Seconds


class GenreUse(Model):
    """Which genre the edit was made with, so it can be shown and changed later."""

    id: str = Field(max_length=64)
    name: str = Field(max_length=80)
    level: Literal["light", "normal", "strong"] = "normal"
    other: str = Field(default="", max_length=64, description="The id of a second genre that is mixed in")
    share: Fraction = Field(default=1, description="How much of the first one")


class EditPlan(Model):
    version: Literal[1] = PLAN_VERSION
    format: Format | None = None
    tracks: Tracks = Tracks()
    video: tuple[VideoEdit, ...] = ()
    layers: tuple[LayerEdit, ...] = ()
    kept: tuple[Kept, ...] = ()
    genre: GenreUse | None = None

    @model_validator(mode="after")
    def _ids_add_up(self):
        seen: set[str] = set()
        for edit in (*self.video, *self.layers):
            if edit.id in seen:
                raise ValueError(f'two edits share the id "{edit.id}"')
            seen.add(edit.id)
        owners = {edit.id for edit in self.video}
        for layer in self.layers:
            if layer.clip_id is not None and layer.clip_id not in owners:
                raise ValueError(f'{layer.type} "{layer.id}" belongs to a clip that does not exist: "{layer.clip_id}"')
        return self

    def changed(self, **parts) -> "EditPlan":
        """The same plan with other parts, checked like a new one."""
        return EditPlan(**({name: getattr(self, name) for name in EditPlan.model_fields} | parts))

    def media_ids(self) -> set[str]:
        """Every media file this plan uses."""
        used = {edit.media_id for edit in self.video}
        for layer in self.layers:
            if layer.type in WITH_FILE and layer.settings.media_id:
                used.add(layer.settings.media_id)
            elif layer.type == "effect":
                used |= layer.settings.files()
        return used
