"""Reading the genres: those that come with the app, and the user's own in the data folder."""

import json
import logging
import re
import zlib
from pathlib import Path

from pydantic import ValidationError

from ..core.paths import genres_dir
from ..plan.schema import GenreUse
from .genre import CLEAN, Genre, mix, with_level

PRESETS = Path(__file__).parent / "presets"
OWN = "my_"  # how the ids of the user's genres start
LARGEST = 100_000  # bytes

log = logging.getLogger(__name__)


def read(file: Path) -> Genre | None:
    try:
        if file.stat().st_size > LARGEST:
            raise ValueError("too large for a genre")
        genre = Genre.model_validate_json(file.read_bytes())
        if genre.id != file.stem:
            raise ValueError(f"its id is {genre.id}")
        return genre
    except (OSError, ValueError, ValidationError) as e:
        log.warning("Can't use the genre %s: %s", file.name, e)
        return None


def all_genres() -> list[Genre]:
    """The user's own come last."""
    found = {}
    for folder in (PRESETS, genres_dir()):
        for file in sorted(folder.glob("*.json")):
            genre = read(file)
            if genre and genre.id not in found and genre.id != CLEAN.id and is_own(genre.id) == (folder != PRESETS):
                found[genre.id] = genre
    return list(found.values())


def is_own(genre_id: str) -> bool:
    return genre_id.startswith(OWN)


def resolve(use: GenreUse | None, genres: list[Genre]) -> Genre:
    """What to edit with. A genre that is gone counts as Clean."""
    if use is None:
        return CLEAN
    known = {g.id: g for g in genres}
    genre, other = known.get(use.id, CLEAN), known.get(use.other)
    return with_level(mix(genre, other, use.share) if other else genre, use.level)


def save_own(genre: Genre, name: str, about: str = "") -> Genre:
    """A new card. One with the same name is replaced."""
    name = " ".join(name.split())[:40]
    if not name:
        raise ValueError("a genre needs a name")
    word = re.sub(r"[^a-z0-9]+", "_", name.lower()).strip("_")
    genre = genre.model_copy(update={"id": (OWN + (word or f"genre_{zlib.crc32(name.encode())}"))[:64], "name": name, "about": about[:100]})
    file = genres_dir() / f"{genre.id}.json"
    draft = file.with_suffix(".part")
    draft.write_text(json.dumps(genre.model_dump(mode="json"), indent=2, ensure_ascii=False), encoding="utf-8")
    draft.replace(file)
    return genre


def delete_own(genre_id: str) -> None:
    if is_own(genre_id) and re.fullmatch(r"[a-z0-9_]{1,64}", genre_id):
        (genres_dir() / f"{genre_id}.json").unlink(missing_ok=True)
