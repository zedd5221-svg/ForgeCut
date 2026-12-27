# What goes into the Windows program. Don't run this yourself: use tools/build_exe.py, which adds the rest.
import sys
from pathlib import Path

from PyInstaller.utils.hooks import collect_all, collect_data_files, collect_submodules, copy_metadata

ROOT = Path(SPECPATH).parent
WORK = ROOT / "build" / "exe"

datas = [(str(ROOT / "forgecut" / part), f"forgecut/{part}") for part in ("assets", "genres/presets", "documentary/templates")]
binaries, hidden = [], []
for name in ("faster_whisper", "yt_dlp", "yt_dlp_ejs"):  # they find their files and parts only while they run
    d, b, h = collect_all(name)
    datas, binaries, hidden = datas + d, binaries + b, hidden + h
datas += copy_metadata("yt-dlp") + copy_metadata("keyring") + collect_data_files("librosa") + collect_data_files("certifi")
hidden += collect_submodules("forgecut") + ["anthropic.resources", "packaging.requirements", "keyring.backends.Windows"]

# A newer yt-dlp than the one in the app may need a part of Python that nothing else uses.
NOT = {"tkinter", "turtle", "turtledemo", "idlelib", "lib2to3", "test", "ensurepip", "venv", "antigravity", "this", "_tkinter", "pty", "tty", "curses", "readline", "crypt"}
hidden += sorted(name for name in sys.stdlib_module_names if name not in NOT and not name.startswith("_"))
for name in ("http", "urllib", "email", "xml", "json", "html", "importlib", "concurrent", "asyncio", "encodings", "ctypes", "sqlite3", "logging"):
    hidden += collect_submodules(name, filter=lambda m: ".test" not in m)

UNUSED = ["tkinter", "matplotlib", "IPython", "pytest", "_pytest", "pip", "setuptools", "nvidia", "PyInstaller", "pandas", "torch", "tensorflow", "PIL", "sphinx",
          "PySide6.QtQml", "PySide6.QtQuick", "PySide6.QtWebEngineCore", "PySide6.QtPdf", "PySide6.QtDesigner", "PySide6.QtTest"]  # fmt: skip


def slim(found):
    """Leaves out the parts of Qt that come along but are never used: pages, PDF and a keyboard on the screen."""
    never = ("Qt6Quick", "Qt6Qml", "Qt6Pdf", "Qt6VirtualKeyboard", "Qt6WebEngine", "Qt6Designer", "Qt6ShaderTools", "qtvirtualkeyboardplugin", "qpdf.dll")
    found.binaries = [b for b in found.binaries if not any(n in b[0] for n in never)]
    found.datas = [d for d in found.datas if "PySide6\\translations" not in d[0] and "PySide6/translations" not in d[0]]
    return found


# Two programs that share all files: the window, and the one that does the work beside it (see forgecut/programs.py).
both = slim(Analysis([str(WORK / "window.py"), str(WORK / "worker.py")], pathex=[str(ROOT)], datas=datas, binaries=binaries, hiddenimports=hidden, excludes=UNUSED))
pack = PYZ(both.pure)
look = dict(icon=str(WORK / "ForgeCut.ico"), upx=False, exclude_binaries=True)
window_exe = EXE(pack, [s for s in both.scripts if s[0] != "worker"], [], name="ForgeCut", console=False, version=str(WORK / "version.txt"), **look)
worker_exe = EXE(pack, [s for s in both.scripts if s[0] != "window"], [("X utf8=1", None, "OPTION"), ("u", None, "OPTION")], name="ForgeCutWorker", console=True, version=str(WORK / "version.txt"), **look)
COLLECT(window_exe, worker_exe, both.binaries, both.datas, name="ForgeCut", upx=False)
