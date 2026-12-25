"""Saving and opening .forgecut files. Each one is a small SQLite database.

The original videos are never copied or changed; the project only points at them.
"""

import json
import logging
import os
import sqlite3
import zlib
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from pydantic import ValidationError

from ..plan.schema import EditPlan
from .model import MediaItem, Project
from .versions import Version

FILE_VERSION = 1
APPLICATION_ID = 0x46435554  # "FCUT", so we can tell our files from other databases

log = logging.getLogger(__name__)


class ProjectError(Exception):
    """The message is written for the user."""


def save_project(project: Project, path: Path) -> None:
    path = Path(path).absolute()
    write_project(project, path)
    project.path = path
    project.dirty = False


def write_project(project: Project, path: Path, **more) -> None:
    """Write a new file beside the old one, then swap them, so a crash can't ruin a project.
    `more` is stored with it, and doesn't matter for opening it."""
    media = [{**item.model_dump(mode="json"), "relative": _relative(item.path, path.parent)} for item in project.media]
    rows = {
        "saved_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "media": media,
        "plan": project.plan.model_dump(mode="json"),
        "extra": project.extra,
        **more,
    }
    draft = path.with_name(path.name + ".saving")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        draft.unlink(missing_ok=True)
        with closing(sqlite3.connect(draft)) as db, db:
            db.execute(f"PRAGMA application_id = {APPLICATION_ID}")
            db.execute(f"PRAGMA user_version = {FILE_VERSION}")
            db.execute("CREATE TABLE project (key TEXT PRIMARY KEY, value TEXT NOT NULL)")
            db.executemany("INSERT INTO project VALUES (?, ?)", [(k, json.dumps(v)) for k, v in rows.items()])
            db.execute("CREATE TABLE versions (id TEXT PRIMARY KEY, name TEXT NOT NULL, saved TEXT NOT NULL, auto INTEGER NOT NULL, plan BLOB NOT NULL)")
            saved = [(v.id, v.name, v.when.isoformat(), int(v.auto), v.packed) for v in reversed(project.versions)]
            db.executemany("INSERT INTO versions VALUES (?, ?, ?, ?, ?)", saved)
        os.replace(draft, path)
    except (OSError, sqlite3.Error) as e:
        log.exception("Could not save %s", path)
        try:
            draft.unlink(missing_ok=True)
        except OSError:
            pass
        raise ProjectError(
            f"Could not save to {path.parent}. Check that the folder still exists, is not read-only, and has free space."
        ) from e


def open_project(path: Path) -> Project:
    path = Path(path).absolute()
    if not path.is_file():
        raise ProjectError(f"{path.name} is no longer at {path.parent}.")
    try:
        with closing(sqlite3.connect(path)) as db:
            if db.execute("PRAGMA application_id").fetchone()[0] != APPLICATION_ID:
                raise ProjectError(f"{path.name} is not a ForgeCut project.")
            if db.execute("PRAGMA user_version").fetchone()[0] > FILE_VERSION:
                raise ProjectError(f"{path.name} was made with a newer ForgeCut. Update the app to open it.")
            rows = {key: json.loads(value) for key, value in db.execute("SELECT key, value FROM project")}
            versions = _read_versions(db)
        media = [_find_media(entry, path.parent) for entry in rows["media"]]
        plan = EditPlan.model_validate(rows["plan"])
    except (sqlite3.DatabaseError, KeyError, ValueError, ValidationError) as e:
        log.exception("Could not open %s", path)
        raise ProjectError(f"{path.name} is damaged or is not a ForgeCut project.") from e
    return Project(media=media, plan=plan, path=path, versions=versions, extra=rows.get("extra", {}))


def _read_versions(db: sqlite3.Connection) -> list[Version]:
    """Older projects have none. One that is damaged must not keep the project from opening."""
    if not db.execute("SELECT name FROM sqlite_master WHERE name = 'versions'").fetchone():
        return []
    versions = []
    for row in db.execute("SELECT id, name, saved, auto, plan FROM versions ORDER BY rowid DESC"):
        try:
            versions.append(Version.unpack(*row))
        except (ValueError, zlib.error) as e:
            log.warning("A saved version can't be read: %s", e)
    return versions


def read_extra(path: Path, name: str):
    """One of the things stored with `more`. None when it isn't there or can't be read."""
    try:
        with closing(sqlite3.connect(path)) as db:
            row = db.execute("SELECT value FROM project WHERE key = ?", (name,)).fetchone()
        return json.loads(row[0]) if row else None
    except (sqlite3.Error, ValueError):
        return None


def _relative(file: Path, folder: Path) -> str | None:
    try:
        return os.path.relpath(file, folder)
    except ValueError:  # on another drive
        return None


def _find_media(entry: dict, folder: Path) -> MediaItem:
    """If a project folder was moved together with its videos, find them in the new place."""
    relative = entry.pop("relative", None)
    item = MediaItem.model_validate(entry)
    if relative and not item.path.is_file():
        moved = Path(os.path.normpath(folder / relative))
        if moved.is_file():
            return item.model_copy(update={"path": moved})
    return item
