"""The only thing an AI may answer: a list of edits from this file. Nothing it writes is ever run as code.

The AI names parts by the line numbers of the transcript it was shown (`view.py`). `apply.py` turns the
edits into a new EditPlan.
"""

import json
from functools import cache
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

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
    value: str = Field(description="style: highlight, bold_reel, simple or cinematic. size: share of the picture height, like 0.05. Colors: #RRGGBB. x and y: the middle of the text, 0 to 1 from the left and the top")


Op = Annotated[CutLines | CutTime | BringBack | MoveLines | SetClips | FixText | Subtitles | SubtitleLook, Field(discriminator="op")]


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
