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

`timing.py` turns this into times in the finished video.
"""

from enum import StrEnum
from typing import Annotated, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

PLAN_VERSION = 1
TINY = 1e-4  # seconds; adding up times is not exact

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


class ClipSettings(Model):
    speed: float = Field(default=1, ge=0.1, le=10)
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


class Layer(Edit):
    clip_id: str | None = None


class ZoomSettings(Model):
    style: Literal["punch", "push"] = "punch"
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


class TransitionSettings(Model):
    kind: Literal["crossfade", "fade_black", "fade_white", "slide", "whip"] = "crossfade"


class Transition(Layer):
    """Leads into the clip it belongs to. Its length is end minus start."""

    type: Literal["transition"] = "transition"
    settings: TransitionSettings = TransitionSettings()


class Word(Model):
    text: str = Field(min_length=1)
    start: Seconds
    end: Seconds
    sure: Fraction = Field(default=1, description="How sure the speech model was")


class CaptionSettings(Model):
    words: tuple[Word, ...] = Field(min_length=1)
    style: Literal["highlight", "bold_reel", "simple", "cinematic"] = "simple"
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


class ColorSettings(Model):
    look: Literal["none", "teal_orange", "warm_film", "moody", "black_white"] = "none"
    intensity: Fraction = 1
    brightness: Signed = 0
    contrast: Signed = 0
    saturation: Signed = 0
    temperature: Signed = 0


class Color(Layer):
    type: Literal["color"] = "color"
    settings: ColorSettings = ColorSettings()


class SoundSettings(Model):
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
    Zoom | Reframe | Transition | Caption | Color | Sound | Music | Cleanup, Field(discriminator="type")
]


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
    music: Track = Track()
    sounds: Track = Track()


class Kept(Model):
    """A part of a file the user brought back by hand. Auto Cut leaves it in."""

    media_id: str
    start: Seconds
    end: Seconds


class EditPlan(Model):
    version: Literal[1] = PLAN_VERSION
    format: Format | None = None
    tracks: Tracks = Tracks()
    video: tuple[VideoEdit, ...] = ()
    layers: tuple[LayerEdit, ...] = ()
    kept: tuple[Kept, ...] = ()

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
        used |= {layer.settings.media_id for layer in self.layers if layer.type in ("sound", "music")}
        return used
