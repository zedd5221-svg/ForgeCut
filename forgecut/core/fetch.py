"""Getting a large file from the internet. A download that was stopped goes on where it was, and the file is checked."""

import hashlib
from collections.abc import Callable
from pathlib import Path


class Damaged(Exception):
    """What arrived is another file than the one that was wanted."""


def fetch(open_at: Callable, draft: Path, size: int, sha256: str, progress: Callable[[float], None]) -> None:
    """`open_at` opens the file on the internet from a place in it. `progress` hears the share that is there, and may stop it with an error."""
    have = draft.stat().st_size if draft.is_file() else 0
    if have > size:
        draft.unlink()
        have = 0
    if have < size:
        with open_at(have) as answer, draft.open("ab" if have and answer.status == 206 else "wb") as out:
            while piece := answer.read(1024**2):
                out.write(piece)
                progress(min(1, out.tell() / size))
    if draft.stat().st_size < size:
        raise ConnectionError("the download stopped early")
    with draft.open("rb") as file:
        right = hashlib.file_digest(file, "sha256").hexdigest() == sha256
    if not right:
        draft.unlink()
        raise Damaged
