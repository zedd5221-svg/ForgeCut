"""Things that the user saves, each as one JSON file in a folder of the app. Such a file can also come from someone else, so every value in it is checked."""

import json
import logging
import re
import zlib
from collections.abc import Callable
from pathlib import Path
from typing import Generic, TypeVar

from pydantic import BaseModel, ValidationError

log = logging.getLogger(__name__)
OWN = "my_"
LARGEST = 300_000  # bytes
Kept = TypeVar("Kept", bound=BaseModel)


class ShelfError(Exception):
    """The message is written for the user."""


class Shelf(Generic[Kept]):
    """`kind` must have `id`, `name` and `about`. `what` is how the user calls one, such as "template"."""

    def __init__(self, kind: type[Kept], folder: Callable[[], Path], what: str):
        self._kind, self._folder, self._what = kind, folder, what

    def read(self, file: Path) -> Kept:
        try:
            if file.stat().st_size > LARGEST:
                raise ValueError("too large")
            return self._kind.model_validate_json(file.read_bytes())
        except OSError as e:
            raise ShelfError(f"{file.name} can't be read.") from e
        except (ValueError, ValidationError) as e:
            log.warning("Can't use the %s %s: %s", self._what, file.name, str(e)[:500])
            raise ShelfError(f"{file.name} is not a {self._what} of ForgeCut, or it is damaged.") from e

    def all(self) -> list[Kept]:
        found = []
        for file in sorted(self._folder().glob(f"{OWN}*.json")):
            try:
                found.append(self.read(file).model_copy(update={"id": file.stem}))
            except ShelfError:
                continue
        return sorted(found, key=lambda one: one.name.lower())

    def get(self, one_id: str) -> Kept | None:
        return next((one for one in self.all() if one.id == one_id), None)

    def save(self, one: Kept, name: str, about: str = "") -> Kept:
        """One with the same name is replaced."""
        name = " ".join(name.split())[:40]
        if not name:
            raise ShelfError("Give it a name first.")
        word = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
        one = one.model_copy(update={"id": (OWN + (word or f"{self._what}_{zlib.crc32(name.encode())}"))[:60], "name": name, "about": about.strip()[:120]})
        self.write(one, self._folder() / f"{one.id}.json")
        return one

    def write(self, one: Kept, file: Path) -> None:
        draft = file.with_name(file.name + ".part")
        try:
            draft.write_text(json.dumps(one.model_dump(mode="json"), indent=2, ensure_ascii=False), encoding="utf-8")
            draft.replace(file)
        except OSError as e:
            draft.unlink(missing_ok=True)
            raise ShelfError(f"Could not save to {file.parent}. Check that the folder exists and has free space.") from e

    def bring(self, file: Path) -> Kept:
        """One from a file of someone else. It never takes the place of one that is there."""
        one, names = self.read(file), {have.name.lower() for have in self.all()}
        name, number = one.name, 2
        while name.lower() in names:
            name, number = f"{one.name[:36]} {number}", number + 1
        return self.save(one, name, one.about)

    def delete(self, one_id: str) -> None:
        if re.fullmatch(rf"{OWN}[a-z0-9_]{{1,60}}", one_id):
            (self._folder() / f"{one_id}.json").unlink(missing_ok=True)
