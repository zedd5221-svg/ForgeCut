"""A newer yt-dlp for the packaged ForgeCut, which has no pip.

It comes from the same place as pip's (PyPI) and is checked the same way, and then lies in a folder of its own
in `data/yt-dlp`. The one inside the app is never changed, so a bad update can be undone by deleting that folder.
"""

import json
import shutil
import sys
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

from packaging.requirements import Requirement
from packaging.specifiers import SpecifierSet
from packaging.version import InvalidVersion, Version

from ..core.fetch import Damaged, fetch
from ..core.paths import data_dir

INDEX = "https://pypi.org/pypi"
SAFE = ("https", "files.pythonhosted.org")  # files come only from here
BIGGEST = 60 * 1024**2
FINISHED = "finished"


class UpdateError(Exception):
    pass


@dataclass(frozen=True)
class Installed:
    version: str
    folder: Path


def folder() -> Path:
    return data_dir() / "yt-dlp"


def newest(than: str) -> Installed | None:
    """The newest one that was downloaded, when it is newer than the one inside the app."""
    here = _number(than) or Version("0")
    found = [(number, place) for place in (folder().iterdir() if folder().is_dir() else ()) if (number := _number(place.name)) and (place / FINISHED).is_file()]
    number, place = max(found, default=(here, None), key=lambda f: f[0])
    return Installed(str(place.name), place) if place and number > here else None


def update(have: str, index: str = INDEX, safe: tuple[str, str] = SAFE) -> str:
    """Gets the newest yt-dlp that works with our Python, and the part of it that YouTube needs. The answer is its version."""
    listed = _ask(f"{index}/yt-dlp/json").get("releases") or {}
    fitting = [number for name, files in listed.items() if (number := _number(name)) and not number.is_prerelease and _wheel(files)]
    if not fitting:
        raise UpdateError("no version of yt-dlp fits this ForgeCut")
    best = max(fitting)
    if best <= (_number(have) or Version("0")):
        return have
    name = next(n for n, files in listed.items() if _number(n) == best and _wheel(files))
    about = _ask(f"{index}/yt-dlp/{name}/json")
    wheels = [_wheel(about.get("urls") or []) or _wheel(listed[name])]
    for text in (about.get("info") or {}).get("requires_dist") or ():
        needed = Requirement(text)
        pins = [s.version for s in needed.specifier if s.operator == "=="]
        if needed.name == "yt-dlp-ejs" and pins:
            wheels.append(_wheel(_ask(f"{index}/yt-dlp-ejs/{pins[0]}/json").get("urls") or []))
            break
    if None in wheels:
        raise UpdateError("a part of yt-dlp is missing")

    draft = folder() / f"{name}.part"
    shutil.rmtree(draft, ignore_errors=True)
    draft.mkdir(parents=True)
    try:
        for n, wheel in enumerate(wheels):
            if urlsplit(wheel["url"])[:2] != safe:
                raise UpdateError("the file is somewhere else")
            if not 0 < int(wheel["size"]) <= BIGGEST:
                raise UpdateError("the file is too big")
            packed = draft / f"{n}.zip"
            fetch(lambda start, url=wheel["url"]: _open(url, start), packed, int(wheel["size"]), wheel["digests"]["sha256"], lambda done: None)
            with zipfile.ZipFile(packed) as pack:
                if sum(f.file_size for f in pack.infolist()) > 5 * BIGGEST:
                    raise UpdateError("the file is too big")
                pack.extractall(draft)  # it never writes outside the folder
            packed.unlink()
        if not (draft / "yt_dlp" / "__init__.py").is_file():
            raise UpdateError("yt-dlp is not in the file")
        (draft / FINISHED).touch()
        place = folder() / name
        shutil.rmtree(place, ignore_errors=True)
        draft.rename(place)
    finally:
        shutil.rmtree(draft, ignore_errors=True)
    for old in folder().iterdir():  # only the newest is used
        if old != place and _number(old.name):
            shutil.rmtree(old, ignore_errors=True)
    return name


def _number(text: str) -> Version | None:
    try:
        return Version(text)
    except InvalidVersion:
        return None


def _wheel(files: list[dict]) -> dict | None:
    """The file for any PC, when our Python can run it."""
    for file in files:
        fits = SpecifierSet(file.get("requires_python") or "").contains(".".join(map(str, sys.version_info[:3])))
        if file.get("packagetype") == "bdist_wheel" and str(file.get("filename")).endswith("-none-any.whl") and not file.get("yanked") and fits:
            return file
    return None


def _open(url: str, start: int = 0):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"Range": f"bytes={start}-"} if start else {}), timeout=30)


def _ask(url: str) -> dict:
    with _open(url) as answer:
        return json.loads(answer.read(BIGGEST))


def main() -> int:
    from importlib.metadata import version

    ours = version("yt-dlp")
    newer = newest(ours)
    try:
        print(update(newer.version if newer else ours))
        return 0
    except (UpdateError, Damaged, OSError, ValueError, KeyError, TypeError, zipfile.BadZipFile) as e:
        print(f"{type(e).__name__}: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
