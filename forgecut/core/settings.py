"""App settings and the recent projects list, in a small SQLite file."""

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any

MAX_RECENT = 10


class Settings:
    def __init__(self, file: Path):
        self._file = file
        with closing(self._open()) as db, db:
            db.execute("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value TEXT NOT NULL)")

    def _open(self) -> sqlite3.Connection:
        return sqlite3.connect(self._file, timeout=5)

    def get(self, key: str, default: Any = None) -> Any:
        with closing(self._open()) as db:
            row = db.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return default if row is None else json.loads(row[0])

    def set(self, key: str, value: Any) -> None:
        with closing(self._open()) as db, db:
            db.execute("INSERT OR REPLACE INTO settings VALUES (?, ?)", (key, json.dumps(value)))

    def recent(self) -> list[Path]:
        return [Path(p) for p in self.get("recent", [])]

    def add_recent(self, path: Path) -> None:
        self._save_recent([path, *(p for p in self.recent() if p != path)])

    def drop_recent(self, path: Path) -> None:
        self._save_recent([p for p in self.recent() if p != path])

    def _save_recent(self, paths: list[Path]) -> None:
        self.set("recent", [str(p) for p in paths[:MAX_RECENT]])
