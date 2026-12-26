"""What helps to find things again: folders, colors and stars for the files, pieces of edits that the user kept, and notes.

There are two shelves. One belongs to the project and is saved in it (`Project.extra`). The other one is there for every
project, and also has files of its own: only where they are, the files themselves stay where the user has them.
"""

import json
import logging
import os
from collections.abc import Iterable
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..core.paths import resources_dir
from ..plan.pieces import Piece
from ..plan.schema import new_id
from .model import MediaItem

log = logging.getLogger(__name__)

KEY = "resources"  # in `Project.extra`
COLORS = {"red": "Red", "orange": "Orange", "yellow": "Yellow", "green": "Green", "blue": "Blue", "purple": "Purple"}
Color = Literal["", "red", "orange", "yellow", "green", "blue", "purple"]
LONGEST_NAME = 60
LONGEST_NOTE = 5000


class _Saved(BaseModel):
    model_config = ConfigDict(frozen=True)


class Folder(_Saved):
    id: str = Field(default_factory=new_id, max_length=64)
    name: str = Field(max_length=LONGEST_NAME)
    color: Color = ""
    open: bool = True


class Tag(_Saved):
    """What the user gave to a file, a piece or a note."""

    folder: str = Field(default="", max_length=64)
    color: Color = ""
    star: bool = False


class Thing(_Saved):
    """A piece of an edit, or a note."""

    id: str = Field(default_factory=new_id, max_length=64)
    kind: Literal["piece", "note"]
    name: str = Field(max_length=LONGEST_NAME)
    text: str = Field(default="", max_length=LONGEST_NOTE, description="Of a note")
    piece: Piece | None = None
    files: tuple[MediaItem, ...] = Field(default=(), description="The files of the piece, on the shelf for all projects")
    picture: str = Field(default="", max_length=400_000, description="A small JPEG, as base64")


class Shelf(BaseModel):
    folders: list[Folder] = []
    tags: dict[str, Tag] = {}  # by the id of a file or a thing
    things: list[Thing] = []
    files: list[MediaItem] = []  # only on the shelf for all projects

    def tag(self, thing_id: str) -> Tag:
        return self.tags.get(thing_id) or Tag()

    def folder(self, folder_id: str) -> Folder | None:
        return next((f for f in self.folders if f.id == folder_id), None)

    def thing(self, thing_id: str) -> Thing | None:
        return next((t for t in self.things if t.id == thing_id), None)

    def file(self, media_id: str) -> MediaItem | None:
        return next((f for f in self.files if f.id == media_id), None)

    def give(self, ids: Iterable[str], **what) -> None:
        """A folder, a color or a star for these."""
        for one in ids:
            new = Tag.model_validate(self.tag(one).model_dump() | what)
            if new == Tag():
                self.tags.pop(one, None)
            else:
                self.tags[one] = new

    def folder_named(self, name: str, new: bool = False) -> Folder:
        """The folder with this name, made when there is none. With `new`, always another one: "New folder 2"."""
        name = tidy_name(name) or "New folder"
        taken = {f.name.lower(): f for f in self.folders}
        if not new and name.lower() in taken:
            return taken[name.lower()]
        number, other = 1, name
        while other.lower() in taken:
            number += 1
            other = f"{name[: LONGEST_NAME - 5]} {number}"
        self.folders.append(made := Folder(name=other))
        return made

    def change_folder(self, folder_id: str, **what) -> None:
        if "name" in what and not (what := what | {"name": tidy_name(what["name"])})["name"]:
            return
        self.folders = [Folder.model_validate(f.model_dump() | what) if f.id == folder_id else f for f in self.folders]

    def drop_folder(self, folder_id: str) -> None:
        """What is in it stays, without a folder."""
        self.folders = [f for f in self.folders if f.id != folder_id]
        self.give([i for i, tag in self.tags.items() if tag.folder == folder_id], folder="")

    def change_thing(self, thing_id: str, **what) -> None:
        if "name" in what and not (what := what | {"name": tidy_name(what["name"])})["name"]:
            return
        self.things = [Thing.model_validate(t.model_dump() | what) if t.id == thing_id else t for t in self.things]

    def drop(self, ids: Iterable[str]) -> None:
        ids = set(ids)
        self.things = [t for t in self.things if t.id not in ids]
        self.files = [f for f in self.files if f.id not in ids]
        for one in ids:
            self.tags.pop(one, None)

    def tidy(self, media_ids: Iterable[str]) -> None:
        """Without what belongs to files that are gone. Folders that don't exist are left out."""
        there = {*media_ids, *(t.id for t in self.things), *(f.id for f in self.files)}
        folders = {f.id for f in self.folders}
        self.tags = {i: t if t.folder in folders or not t.folder else t.model_copy(update={"folder": ""}) for i, t in self.tags.items() if i in there}
        self.tags = {i: t for i, t in self.tags.items() if t != Tag()}

    def dump(self) -> dict:
        """Only what is not empty: most projects have nothing here."""
        return {name: value for name, value in self.model_dump(mode="json").items() if value}


def tidy_name(name: str) -> str:
    return " ".join(str(name).split())[:LONGEST_NAME]


def shelf_of(raw: object) -> Shelf:
    """What was saved. What can't be read is left out, so the rest is not lost."""
    if not isinstance(raw, dict):
        return Shelf()
    shelf = Shelf()
    for name, model in (("folders", Folder), ("things", Thing), ("files", MediaItem)):
        for one in raw.get(name) or ():
            try:
                getattr(shelf, name).append(model.model_validate(one))
            except ValidationError as e:
                log.warning("Something in the resources can't be read (%s): %s", name, e.errors()[0]["msg"])
    for one, tag in (raw.get("tags") or {}).items():
        try:
            shelf.tags[str(one)] = Tag.model_validate(tag)
        except ValidationError:
            log.warning("A tag in the resources can't be read")
    return shelf


def _file() -> Path:
    return resources_dir() / "always_here.json"


def load_own() -> Shelf:
    """The shelf for all projects."""
    file = _file()
    try:
        return shelf_of(json.loads(file.read_bytes())) if file.is_file() else Shelf()
    except (OSError, ValueError) as e:
        log.warning("The resources for all projects can't be read: %s", e)
        try:  # never write over what may still be saved by hand
            file.replace(file.with_suffix(".unreadable.json"))
        except OSError:
            pass
        return Shelf()


def save_own(shelf: Shelf) -> None:
    file = _file()
    draft = file.with_suffix(".part")
    try:
        draft.write_text(json.dumps(shelf.dump(), ensure_ascii=False), encoding="utf-8")
        os.replace(draft, file)
    except OSError:
        log.exception("The resources for all projects could not be saved")
