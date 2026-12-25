"""The speech models: which ones there are, which one suits a PC, and getting them.

They are downloaded once, from Hugging Face, and then work without internet. Each one
is pinned to an exact version and checked, so everyone gets the same files.
"""

import hashlib
import importlib.util
import logging
import shutil
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from ..core.paths import models_dir
from ..core.pc import GB, PC

SMALL_FILES = ("config.json", "tokenizer.json")
MAIN_FILE = "model.bin"

log = logging.getLogger(__name__)


class AnalysisError(Exception):
    """The message is written for the user."""


@dataclass(frozen=True)
class SpeechModel:
    id: str
    name: str
    about: str
    repo: str
    version: str
    words: str  # the name of its vocabulary file
    size: int  # of the main file, in bytes
    sha256: str  # of the main file
    big: bool = False  # one of the "large" family, which has a few more files and needs an example

    @property
    def folder(self) -> Path:
        return models_dir() / self.id

    @property
    def files(self) -> tuple[str, ...]:
        return (*SMALL_FILES, self.words, *(["preprocessor_config.json"] if self.big else []), MAIN_FILE)  # the main file last: once it is there, all are

    @property
    def ready(self) -> bool:
        return all((self.folder / name).is_file() for name in self.files)


MODELS = (
    SpeechModel(
        "base", "Fastest", "Quick on any PC, but makes more mistakes, mostly in Tagalog.",
        "Systran/faster-whisper-base", "ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66", "vocabulary.txt",
        145217532, "d01c3014881c9c6f3133c182f3d2887eb6ca1c789a7538c5c007196857a0a6a9",
    ),
    SpeechModel(
        "small", "Balanced", "Good for clear speech. A fair choice without an NVIDIA graphics card.",
        "Systran/faster-whisper-small", "536b0662742c02347bc0e980a01041f333bce120", "vocabulary.txt",
        483546902, "3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671",
    ),
    SpeechModel(
        "turbo", "Best", "The most accurate choice that is still quick. Best for Tagalog and Taglish.",
        "mobiuslabsgmbh/faster-whisper-large-v3-turbo", "0a363e9161cbc7ed1431c9597a8ceaf0c4f78fcf", "vocabulary.json",
        1617884929, "e76620f83d5f5b69efd3d87e3dc180c1bd21df9fbebacfd4335e5e1efcc018da", big=True,
    ),
    SpeechModel(
        "large", "Largest", "Sometimes a little better than Best, but much slower. Needs a strong PC.",
        "Systran/faster-whisper-large-v3", "edaa852ec7e145841d8ffdb056a99866b5f0a478", "vocabulary.json",
        3087284237, "69f74147e3334731bc3a76048724833325d2ec74642fb52620eda87352e3d4f1", big=True,
    ),
)  # fmt: skip


def find_model(model_id: str) -> SpeechModel | None:
    return next((m for m in MODELS if m.id == model_id), None)


def gpu_folders() -> list[Path]:
    """Where NVIDIA's own libraries are, when they were installed (requirements-gpu.txt)."""
    found = []
    for name in ("nvidia.cublas", "nvidia.cudnn"):
        try:
            place = importlib.util.find_spec(name)
        except ModuleNotFoundError:
            return []
        if not place or not place.submodule_search_locations:
            return []
        found.append(Path(place.submodule_search_locations[0]) / "bin")
    return found


def uses_card(pc: PC) -> bool:
    return any(card.nvidia and card.memory >= 1.9 * GB for card in pc.cards) and bool(gpu_folders())


def recommend(pc: PC, card: bool) -> SpeechModel:
    """`card` says whether the speech model can run on the graphics card."""
    if card:
        strongest = max(c.memory for c in pc.cards if c.nvidia)
        return find_model("turbo" if strongest >= 3.5 * GB else "small")
    return find_model("small" if pc.cores >= 6 and pc.memory >= 7 * GB else "base")


def download(model: SpeechModel, progress: Callable[[float], None]) -> None:
    """Does nothing when it is here already. A download that was stopped goes on where it was."""
    if model.ready:
        return
    model.folder.mkdir(parents=True, exist_ok=True)
    draft = model.folder / f"{MAIN_FILE}.part"
    have = draft.stat().st_size if draft.is_file() else 0
    if shutil.disk_usage(model.folder).free < model.size - have + GB // 2:
        raise AnalysisError(f"The speech model needs {model.size / GB:.1f} GB of free space on drive {model.folder.drive}")
    try:
        for name in model.files[:-1]:
            if not (model.folder / name).is_file():
                with _open(model, name) as answer:
                    data = answer.read()
                small = model.folder / f"{name}.part"
                small.write_bytes(data)
                small.replace(model.folder / name)
        _get_main_file(model, draft, have, progress)
    except urllib.error.HTTPError as e:
        log.warning("Model download failed: %s", e)
        raise AnalysisError("The speech model could not be downloaded: the website refused it. Try again later.") from e
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
        log.warning("Model download failed: %s", e)
        raise AnalysisError("The speech model could not be downloaded. Check your internet, then try again. It goes on where it stopped.") from e
    draft.replace(model.folder / MAIN_FILE)


def _get_main_file(model: SpeechModel, draft: Path, have: int, progress: Callable[[float], None]) -> None:
    if have > model.size:
        draft.unlink()
        have = 0
    if have < model.size:
        with _open(model, MAIN_FILE, have) as answer, draft.open("ab" if have and answer.status == 206 else "wb") as out:
            while piece := answer.read(1024**2):
                out.write(piece)
                progress(min(1, out.tell() / model.size))
    if draft.stat().st_size < model.size:
        raise ConnectionError("the download stopped early")
    with draft.open("rb") as file:
        right = hashlib.file_digest(file, "sha256").hexdigest() == model.sha256
    if not right:
        draft.unlink()
        raise AnalysisError("The speech model arrived damaged. Try again.")


def _open(model: SpeechModel, name: str, start: int = 0):
    url = f"https://huggingface.co/{model.repo}/resolve/{model.version}/{name}"
    return urllib.request.urlopen(urllib.request.Request(url, headers={"Range": f"bytes={start}-"} if start else {}), timeout=30)
