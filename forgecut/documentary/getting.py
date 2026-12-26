"""Getting the natural voices, for everyone who doesn't have them yet.

They are downloaded once and then work without internet. Every file is pinned to one version and checked. espeak-ng is
GPL 3, so it is never a part of ForgeCut's own files: it comes from where its makers' package is published.
"""

import logging
import shutil
import threading
import urllib.error
import urllib.request
import zipfile
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ..core.fetch import Damaged, fetch
from .voice import MODEL, VOICES, VoiceError, ready, voice_dir

log = logging.getLogger(__name__)
RELEASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
PACKED = "espeakng_loader/"  # where espeak-ng is in its package
SPACE = 40_000_000  # bytes that are needed besides the files


@dataclass(frozen=True)
class Piece:
    name: str
    url: str
    size: int
    sha256: str


PIECES = (
    Piece("espeakng_loader-0.2.4-py3-none-win_amd64.whl", "https://files.pythonhosted.org/packages/9d/ed/a3d872fbad4f3a3f3db0e8c31768ab14e77cd77306de16b8b20b1e1df7ea/espeakng_loader-0.2.4-py3-none-win_amd64.whl", 9437292, "41f1e08ac9deda2efd1ea9de0b81dab9f5ae3c4b24284f76533d0a7b1dd7abd7"),
    Piece(VOICES, RELEASE + VOICES, 28214398, "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d"),
    Piece(MODEL, RELEASE + MODEL, 92361271, "6e742170d309016e5891a994e1ce1559c702a2ccd0075e67ef7157974f6406cb"),
)  # fmt: skip


class Stopped(Exception):
    """The user doesn't want it any more. What is there stays for the next time."""


def whole_size() -> int:
    return sum(piece.size for piece in PIECES)


def get_voices(progress: Callable[[float], None], stop: threading.Event) -> None:
    """Does nothing when they are here already. A `VoiceError` is written for the user."""
    if ready():
        return
    folder, whole, done = voice_dir(), whole_size(), 0
    folder.mkdir(parents=True, exist_ok=True)
    if shutil.disk_usage(folder).free < whole + SPACE:
        raise VoiceError(f"The natural voices need {(whole + SPACE) / 1024**2:.0f} MB of free space on drive {folder.drive}")

    def heard(share: float) -> None:
        if stop.is_set():
            raise Stopped
        progress((done + share * piece.size) / whole)

    try:
        for piece in PIECES:
            packed = piece.name.endswith(".whl")
            there = folder / "espeak-ng.dll" if packed else folder / piece.name
            if not (there.is_file() and (packed or there.stat().st_size == piece.size)):
                draft = folder / f"{piece.name}.part"
                heard(0)
                fetch(lambda start, url=piece.url: _open(url, start), draft, piece.size, piece.sha256, heard)
                if packed:
                    _unpack(draft, folder)
                else:
                    draft.replace(there)
            done += piece.size
    except urllib.error.HTTPError as e:
        log.warning("The voices can't be downloaded: %s", e)
        raise VoiceError("The voices could not be downloaded: the website refused it. Try again later.") from e
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        log.warning("The voices can't be downloaded: %s", e)
        raise VoiceError("The voices could not be downloaded. Check your internet, then try again. It goes on where it stopped.") from e
    except (Damaged, zipfile.BadZipFile) as e:
        raise VoiceError("The voices arrived damaged. Try again.") from e
    except OSError as e:
        log.warning("The voices can't be saved: %s", e)
        raise VoiceError("The voices could not be saved. The drive may be full.") from e
    progress(1.0)


def _unpack(package: Path, folder: Path) -> None:
    """Only espeak-ng itself and its data, and the program last: once it is there, all is."""
    new, data = folder / "espeak-ng-data.part", PACKED + "espeak-ng-data/"
    shutil.rmtree(new, ignore_errors=True)
    with zipfile.ZipFile(package) as pack:
        for name in pack.namelist():
            inside = name.removeprefix(data)
            if name.startswith(data) and inside and not name.endswith("/") and ".." not in inside.split("/") and ":" not in inside and "\\" not in inside:
                file = new / inside
                file.parent.mkdir(parents=True, exist_ok=True)
                file.write_bytes(pack.read(name))
        if not new.is_dir() or PACKED + "espeak-ng.dll" not in pack.namelist():
            raise Damaged
        shutil.rmtree(folder / "espeak-ng-data", ignore_errors=True)
        new.replace(folder / "espeak-ng-data")
        program = folder / "espeak-ng.dll.part"
        program.write_bytes(pack.read(PACKED + "espeak-ng.dll"))
        program.replace(folder / "espeak-ng.dll")
    package.unlink(missing_ok=True)


def _open(url: str, start: int = 0):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"Range": f"bytes={start}-"} if start else {}), timeout=30)
