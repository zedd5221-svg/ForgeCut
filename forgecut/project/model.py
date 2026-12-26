"""A project: the media the user added, and the edit plan."""

from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from ..plan.schema import EditPlan, new_id
from .versions import Version


class MediaItem(BaseModel):
    """One media file. Width and height are as shown, after rotation."""

    model_config = ConfigDict(frozen=True)

    id: str = Field(default_factory=new_id)
    path: Path
    kind: Literal["video", "audio", "image", "model"]
    duration: float  # 0 for a picture and a 3D model
    size: int
    modified: int
    width: int = 0
    height: int = 0
    rotation: int = 0
    fps: float = 0
    variable_fps: bool = False
    hdr: bool = False
    matrix: str = ""  # how its colors are stored, when the file says so: bt709, bt601 or bt2020
    video_codec: str = ""
    audio_codec: str = ""
    sample_rate: int = 0
    channels: int = 0

    @property
    def has_audio(self) -> bool:
        return bool(self.audio_codec)

    @property
    def flat(self) -> bool:
        """A picture or a clip: it can lie over the video."""
        return self.kind in ("video", "image")

    @property
    def plays(self) -> bool:
        """It has a length, and can be a clip on the timeline."""
        return self.kind in ("video", "audio")

    @property
    def vertical(self) -> bool:
        return self.height > self.width

    @property
    def colors(self) -> str:
        """Many files don't say how their colors are stored. Then players go by the size, and so do we."""
        return self.matrix or ("bt709" if max(self.width, self.height) >= 1280 or min(self.width, self.height) > 576 else "bt601")


class MediaInUse(Exception):
    pass


class Project:
    def __init__(self, media: list[MediaItem] | None = None, plan: EditPlan | None = None, path: Path | None = None, versions: list[Version] | None = None, extra: dict | None = None):
        self.media = media or []
        self.plan = plan or EditPlan()
        self.path = path
        self.versions = versions or []  # the newest first
        self.extra = extra or {}  # small things that are saved with it: ignored problems, the chat, used tokens
        self.dirty = False

    @property
    def name(self) -> str:
        return self.path.stem if self.path else "Untitled project"

    def add_media(self, item: MediaItem) -> None:
        self.media.append(item)
        self.dirty = True

    def remove_media(self, media_id: str) -> None:
        if media_id in self.plan.media_ids():
            raise MediaInUse(media_id)
        self.media = [m for m in self.media if m.id != media_id]
        self.dirty = True

    def replace_media(self, item: MediaItem) -> None:
        """Swap in new details for the media with the same id, such as after relinking."""
        self.media = [item if m.id == item.id else m for m in self.media]
        self.dirty = True
