"""The only thing an AI may answer: a list of edits from this file. Nothing it writes is ever run as code.

The AI names parts by the line numbers of the transcript it was shown (`view.py`). `apply.py` turns the
edits into a new EditPlan.
"""

import json
from functools import cache
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..fx import KINDS as EFFECTS
from ..fx.kinds import DRAWN
from ..plan.schema import OverlayLook, TransitionKind

FOR_A_FILE = ("logo_3d", "model_3d")  # only the user can choose the file they show
EffectKind = Literal[tuple(k for k in EFFECTS if k not in FOR_A_FILE)]
CutKind = Literal["silence", "filler", "repeat", "mistake", "boring", "off_topic", "other"]


class _Op(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)


class CutLines(_Op):
    """Remove spoken lines, or only some words of one line."""

    op: Literal["cut"]
    first: int = Field(description="number of the first line")
    last: int = Field(description="number of the last line, the same as first for one line")
    words: str = Field(description="the exact words to remove from this one line, or empty to remove the whole lines")
    kind: CutKind
    reason: str = Field(description="a few plain words for the user")


class CutTime(_Op):
    """Remove a part by time, for parts without speech."""

    op: Literal["cut_time"]
    start: float = Field(description="seconds of the finished video as shown")
    end: float
    kind: CutKind
    reason: str


class BringBack(_Op):
    """Play removed lines (the ones marked x) again."""

    op: Literal["bring_back"]
    first: int
    last: int
    words: str = Field(description="the exact words of this one line, or empty for the whole lines")


class MoveLines(_Op):
    """Move lines, with their picture, to another place."""

    op: Literal["move"]
    first: int
    last: int
    before: int = Field(description="the line they come before, or 0 for the end")
    reason: str


class SetClips(_Op):
    """Change a setting of clips."""

    op: Literal["clip"]
    clips: list[int] = Field(description="numbers of the clips, or empty for all of them")
    setting: Literal["speed", "volume", "fade_in", "fade_out", "scale", "rotation", "x", "y"]
    value: float = Field(description="speed, volume and scale: 1 is normal. Fades of the sound: seconds. rotation: degrees. x and y: -1 to 1, share of the picture")


class FixText(_Op):
    """Correct the text of a subtitle. The video does not change."""

    op: Literal["fix_text"]
    line: int = Field(description="number of the line, or 0 for everywhere")
    old: str = Field(description="the exact words that are there now")
    new: str


class Subtitles(_Op):
    """Make subtitles for all speech, or delete them all."""

    op: Literal["subtitles"]
    show: Literal["on", "off"]


class SubtitleLook(_Op):
    """Change how subtitles look."""

    op: Literal["look"]
    lines: list[int] = Field(description="numbers of the lines, or empty for all subtitles")
    setting: Literal["style", "font", "size", "color", "highlight", "outline", "x", "y"]
    value: str = Field(description="style: highlight, bold_reel, simple, cinematic or small_words. size: share of the picture height, like 0.05. Colors: #RRGGBB. x and y: the middle of the text, 0 to 1 from the left and the top")


class AddZoom(_Op):
    """Zoom in on the face for a moment."""

    op: Literal["zoom"]
    line: int = Field(description="number of the line where it happens, or 0 to use start")
    words: str = Field(description="the exact words of that line it is on, or empty for the whole line")
    start: float = Field(description="seconds of the finished video as shown, only used when line is 0")
    style: Literal["punch", "push", "pull"] = Field(description="punch: quickly there and back. push: slowly closer. pull: starts close and goes back, for the first second")
    strength: float = Field(description="1.1 is small, 1.2 is normal, 1.5 is a lot")
    reason: str


class AddTransition(_Op):
    """How one clip goes over into the next. It replaces the one that is there."""

    op: Literal["transition"]
    clip: int = Field(description="number of the clip it leads into, 1 for the start of the video, or 0 for the end of the video")
    kind: TransitionKind = Field(description="crossfade: soft, for calm videos. fade_black: through black, or from and to black at the start and the end. fade_white: through white. whip, slide, zoom_in, spin, flash and glitch: fast, for lively videos. tear: torn paper. light_leak: warm light. The others do what they are called")
    seconds: float = Field(description="0.3 is quick, 0.6 is normal, 1.5 is slow")
    reason: str


class AddEffect(_Op):
    """A video effect on the picture, for a moment or over the whole video."""

    op: Literal["effect"]
    kind: EffectKind = Field(description="what it does is in its name, such as snow, vhs, shake, comic, old_film or soft_background (blurs behind the person). hide and censor cover the place x, y. Kinds with words are listed in the rules")
    line: int = Field(description="number of the line where it starts, or 0 to use start")
    words: str = Field(description="the exact words of that line where it starts, or empty for the start of the line")
    start: float = Field(description="seconds of the finished video as shown, only used when line is 0")
    seconds: float = Field(description="how long it stays: 0.5 to 1 for a hit such as shake or flash, 2 to 5 for the others, or 0 for the whole video")
    strength: float = Field(description="0 to 1. 0.6 is normal")
    text: str = Field(description="only for kinds with words: the words to show, with \\n between lines. Otherwise empty")
    reason: str


def kinds_with_words() -> str:
    """For the rules: what the text of each kind is."""
    own, titles = [], []
    for kind in (k for k in EFFECTS.values() if "text" in k.knobs and k.id not in FOR_A_FILE):
        label = kind.knobs["text"].label
        (titles if kind.group in DRAWN and label == "Your text" else own).append(kind.id if label == "Your text" else f"{kind.id} ({label[0].lower()}{label[1:]})")
    return f"titles of 1 to 3 short lines: {', '.join(titles)}. With a text of their own: {', '.join(own)}"


class AddGraphic(_Op):
    """Torn paper that moves into the picture, with big words on it."""

    op: Literal["graphic"]
    line: int = Field(description="number of the line where it starts, or 0 to use start")
    words: str = Field(description="the exact words of that line where it starts, or empty for the start of the line")
    start: float = Field(description="seconds of the finished video as shown, only used when line is 0")
    seconds: float = Field(description="how long it stays: 3 to 8 is normal")
    kind: Literal["behind", "list", "frame"] = Field(description="behind: paper covers the room behind the person, with a title above the head. list: a page with numbered lines instead of the video. frame: the video becomes a picture on a page, good for the end")
    texts: list[str] = Field(description="behind and frame: one title of 1 to 3 words, or empty. list: 2 to 6 lines of 1 to 4 words. Each comes in when its words are said")
    reason: str


class AddOverlay(_Op):
    """A small picture or clip over the video, of something that is talked about."""

    op: Literal["overlay"]
    line: int = Field(description="number of the line where it comes, or 0 to use start")
    words: str = Field(description="the exact words of that line where it comes, or empty for the start of the line")
    start: float = Field(description="seconds of the finished video as shown, only used when line is 0")
    seconds: float = Field(description="how long it stays: 1.5 to 4 is normal")
    shows: str = Field(description="the thing to see, in 1 to 3 plain words such as coffee cup. The app uses the user's own picture of it, or else draws a stand-in that the user can replace")
    look: Literal["same", OverlayLook] = Field(description="same: like the others in this video. sticker: cut out with a white edge. card: with round corners. paper: on torn paper with tape. full: over the whole video, for a clip of what is talked about. polaroid, circle, neon, window, phone and comic: in such a frame. plain: without a frame")
    reason: str


class SetColors(_Op):
    """Change the colors of the picture."""

    op: Literal["colors"]
    clips: list[int] = Field(description="numbers of the clips, or empty for the whole video")
    setting: Literal["look", "intensity", "brightness", "contrast", "saturation", "temperature", "vignette", "grain"]
    value: str = Field(description="look: none, teal_orange, warm_film, moody or black_white. intensity of the look, vignette and grain: 0 to 1. The others: -1 to 1, 0 is normal, 0.1 is a little. temperature: minus is colder")


class AddSoundEffect(_Op):
    """One short sound from the user's own folder."""

    op: Literal["sound_effect"]
    line: int = Field(description="number of the line where it happens, or 0 to use start")
    words: str = Field(description="the exact words of that line where it starts, or empty for the start of the line")
    start: float = Field(description="seconds of the finished video as shown, only used when line is 0")
    kind: Literal["move", "pop", "hit"] = Field(description="move: a whoosh. pop: a small click. hit: a heavy sound")
    reason: str


class AddMusic(_Op):
    """A song from the user's own files, under the whole video."""

    op: Literal["music"]
    volume: float = Field(description="0.3 is normal under speech, 1 is as loud as the file. It gets quieter by itself when someone speaks")


class CleanSound(_Op):
    """Clean up the sound of the whole video, at a normal loudness."""

    op: Literal["clean_sound"]
    noise: float = Field(description="how much noise is taken away, 0 to 1. 0.7 is normal")
    even: float = Field(description="how even the voice becomes, 0 to 1. 0.6 is normal")


class ChangeEffects(_Op):
    """Change or delete effects that are there: the ones in the EFFECTS list."""

    op: Literal["effects"]
    kind: Literal["zoom", "transition", "effect", "graphic", "overlay", "color", "bars", "sound", "music", "cleanup"]
    numbers: list[int] = Field(description="numbers from the EFFECTS list, or empty for all of this kind")
    setting: Literal["delete", "off", "on", "strength", "seconds", "volume", "duck"]
    value: float = Field(description="strength of zooms: 1 to 4, and of video effects: 0 to 1. seconds: how long transitions and video effects take, 0.1 to 5. volume of music and sounds: 0 to 4. duck: 0 to 1, how much quieter music gets under speech. Otherwise 0")


class SetShape(_Op):
    """The shape of the finished video. In a reel, the frame follows the face."""

    op: Literal["shape"]
    to: Literal["reel", "cinema", "wide", "original"] = Field(description="reel: vertical, 9:16. cinema: 16:9. wide: 16:9 with black bars, like a film in 2.39:1. original: like the first file")


Op = Annotated[
    CutLines | CutTime | BringBack | MoveLines | SetClips | FixText | Subtitles | SubtitleLook | AddZoom | AddTransition | AddEffect | AddGraphic | AddOverlay | SetColors | AddSoundEffect | AddMusic | CleanSound | ChangeEffects | SetShape,
    Field(discriminator="op"),
]


class AIEdit(_Op):
    say: str = Field(description="one or two short sentences to the user, in the user's language")
    edits: list[Op]


KEEP = {"type", "properties", "items", "enum", "anyOf", "description", "required", "additionalProperties"}


@cache
def answer_schema() -> dict:
    """As plain JSON schema that every service accepts: no references, no limits, every field needed."""
    whole = AIEdit.model_json_schema()
    parts = whole.pop("$defs", {})

    def plain(part, inside: bool = False):
        if isinstance(part, list):
            return [plain(p) for p in part]
        if not isinstance(part, dict):
            return part
        if "$ref" in part:
            return plain(parts[part["$ref"].rsplit("/", 1)[1]])
        if inside:  # names of fields, not keywords
            return {name: plain(value) for name, value in part.items()}
        part = dict(part)
        if "const" in part:
            part["enum"] = [part.pop("const")]
        if "oneOf" in part:
            part["anyOf"] = part.pop("oneOf")
        done = {name: plain(value, name == "properties") for name, value in part.items() if name in KEEP}
        if done.get("type") == "object":
            done |= {"required": list(done["properties"]), "additionalProperties": False}
        return done

    return plain(whole)


class WrongAnswer(ValueError):
    """What is wrong, in words for the AI."""


def read_answer(text: str) -> AIEdit:
    """Some models put their JSON between other text."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end < start:
        raise WrongAnswer("The answer has no JSON object.")
    try:
        found = json.loads(text[start : end + 1], strict=False)
    except ValueError as e:
        raise WrongAnswer(f"The answer is not valid JSON: {e}") from None
    try:
        return AIEdit.model_validate(found)
    except ValidationError as e:
        problems = [f"{'.'.join(str(p) for p in x['loc'])}: {x['msg']}" for x in e.errors(include_url=False)[:12]]
        raise WrongAnswer("\n".join(problems)) from None
