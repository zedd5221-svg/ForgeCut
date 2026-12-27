"""Whether everything ForgeCut needs is there and starts. `tools/build_exe.py` runs it in the packaged app after every build:

    ForgeCutWorker.exe forgecut.core.selfcheck
"""

import importlib
import importlib.metadata
import json
import pkgutil
import subprocess
import sys
import tempfile
import time
import traceback
from pathlib import Path

import numpy as np


def _modules() -> str:
    import forgecut

    names = [m.name for m in pkgutil.walk_packages(forgecut.__path__, "forgecut.") if not m.name.endswith("__main__")]
    for name in names:
        importlib.import_module(name)
    if len(names) < 150:
        raise AssertionError(f"only {len(names)} modules")
    return f"{len(names)} modules"


def _files() -> str:
    from ..documentary import template
    from ..genres import store
    from ..world import atlas

    genres, templates, places = store.all_genres(), template.all_templates(), atlas.places()
    if len(genres) < 24 or len(templates) < 8 or len(places) < 1000:
        raise AssertionError(f"{len(genres)} genres, {len(templates)} templates, {len(places)} places")
    return f"{len(genres)} genres, {len(templates)} templates, {len(places)} places"


def _window() -> str:
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QColor, QFontDatabase, QGuiApplication, QImage, QImageReader
    from PySide6.QtMultimedia import QMediaDevices

    app = QGuiApplication.instance() or QGuiApplication(["selfcheck"])
    image = QImage(16, 16, QImage.Format.Format_RGB32)
    image.fill(QColor("red"))
    for kind in ("png", "jpg"):
        data = QByteArray()
        out = QBuffer(data)
        out.open(QIODevice.OpenModeFlag.WriteOnly)
        if not image.save(out, kind) or QImage.fromData(data).size() != image.size():
            raise AssertionError(f"no {kind} pictures")
    kinds = {bytes(k).decode() for k in QImageReader.supportedImageFormats()}
    if missing := {"png", "jpg", "webp", "svg"} - kinds:
        raise AssertionError(f"no {missing} pictures")
    QMediaDevices.audioOutputs()  # needs the plugins for sound
    if not QFontDatabase.families():
        raise AssertionError("no fonts")
    return f"{app.platformName()}, {len(kinds)} kinds of pictures"


def _pictures() -> str:
    from ..analysis.faces import Finder
    from ..render.person import ASSETS

    Finder()
    import cv2

    for name in ("person.tflite", "person_wide.tflite"):
        cv2.dnn.readNetFromTFLite(np.frombuffer((ASSETS / name).read_bytes(), np.uint8))
    return f"OpenCV {cv2.__version__}, faces and persons"


def _tools() -> str:
    from .ffmpeg import run_tool
    from .paths import temp_dir

    with tempfile.TemporaryDirectory(dir=temp_dir()) as place:
        file = Path(place) / "try ñ.mp4"
        run_tool("ffmpeg", ["-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:d=1", "-f", "lavfi", "-i", "sine=d=1", "-c:v", "libx264", "-c:a", "aac", file])
        found = json.loads(run_tool("ffprobe", ["-v", "error", "-show_streams", "-of", "json", file]))
        import av

        with av.open(str(file)) as video:
            frames = sum(1 for _ in video.decode(video=0))
    if len(found["streams"]) != 2 or frames != 25:
        raise AssertionError(f"{len(found['streams'])} streams, {frames} pictures")
    return "FFmpeg makes and reads a video"


def _hearing() -> str:
    from ..analysis.beats import find_beats
    from ..analysis.models import gpu_folders

    rate = 16000
    sound = np.zeros(rate * 12, np.float32)
    for at in range(0, len(sound), rate // 2):
        sound[at : at + 400] = np.sin(np.arange(400) * 0.4) * np.linspace(1, 0, 400)
    beats = find_beats(sound)
    import ctranslate2
    from faster_whisper.vad import VadOptions, get_speech_timestamps

    get_speech_timestamps(sound, VadOptions())  # needs a model that is inside the library
    return f"{len(beats)} beats, CTranslate2 {ctranslate2.__version__}, libraries for the graphics card: {'yes' if gpu_folders() else 'no'}"


def _voice() -> str:
    import onnxruntime
    import scipy.signal

    scipy.signal.butter(2, 0.1)
    return f"ONNX Runtime {onnxruntime.__version__}"


def _services() -> str:
    import anthropic
    import keyring
    import requests

    anthropic.Anthropic(api_key="nothing").messages  # noqa: B018 loads its parts
    if not Path(requests.certs.where()).is_file():
        raise AssertionError("no certificates")
    keeper = type(keyring.get_keyring()).__name__
    if "WinVault" not in keeper:
        raise AssertionError(f"keys would be kept by {keeper}")
    return f"Anthropic {anthropic.__version__}, keys in {keeper}"


def _downloads() -> str:
    from ..downloader import ytdlp

    said = subprocess.run([*ytdlp._yt_dlp("-v"), "--version"], capture_output=True, text=True, timeout=100, stdin=subprocess.DEVNULL)
    if said.returncode or ytdlp.installed_version() not in said.stdout:
        raise AssertionError(said.stdout[-500:] + said.stderr[-1500:])
    import yt_dlp_ejs  # noqa: F401

    from yt_dlp.utils._jsruntime import DenoJsRuntime

    from .paths import app_dir

    engine = DenoJsRuntime(str(app_dir() / "tools" / "deno.exe") if getattr(sys, "frozen", False) else None).info
    if not engine or not engine.supported:
        raise AssertionError("no engine for YouTube")
    return f"yt-dlp {ytdlp.installed_version()}, deno {engine.version}"


CHECKS = (("Modules", _modules), ("Files", _files), ("Window", _window), ("Pictures", _pictures), ("FFmpeg", _tools), ("Hearing", _hearing),
          ("Voice", _voice), ("AI services", _services), ("Downloads", _downloads))  # fmt: skip


def main() -> int:
    bad = 0
    for name, check in CHECKS:
        began = time.monotonic()
        try:
            print(f"ok    {name}: {check()} ({time.monotonic() - began:.1f} s)", flush=True)
        except Exception:  # every kind of mistake counts here
            bad += 1
            print(f"BAD   {name}\n{traceback.format_exc()}", flush=True)
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
