"""Makes the Windows program: a folder `dist/ForgeCut` with ForgeCut.exe that works on a PC without Python.

    .venv\\Scripts\\python -m pip install --no-cache-dir -r requirements-build.txt
    .venv\\Scripts\\python tools\\build_exe.py            add --gpu for the libraries of NVIDIA cards (1.8 GB more), --zip for one file to give away

What you made with the packaged ForgeCut (`dist/ForgeCut/data`) stays when you build again.
"""

import argparse
import importlib.metadata
import os
import shutil
import struct
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORK, OUT = ROOT / "build" / "exe", ROOT / "dist" / "ForgeCut"
KEPT = {"data"}
sys.path.insert(0, str(ROOT))

VERSION = """VSVersionInfo(ffi=FixedFileInfo(filevers={numbers}, prodvers={numbers}), kids=[
  StringFileInfo([StringTable('040904B0', [StringStruct('ProductName', 'ForgeCut'), StringStruct('FileDescription', 'ForgeCut'),
    StringStruct('FileVersion', '{text}'), StringStruct('ProductVersion', '{text}')])]),
  VarFileInfo([VarStruct('Translation', [1033, 1200])])])
"""
NOTE = """ForgeCut {version}

Open ForgeCut.exe. (ForgeCutWorker.exe is started by it, never by you.)

- Keep the whole folder together, in a place where you may save files. Not in "Program Files".
- Everything ForgeCut makes for itself is in the folder "data" here. To move to a newer ForgeCut, put your old "data" in the new folder.
- The first time you use speech to text, it downloads a speech model (up to 3 GB). After that it works without internet.
- The folder "gpu", when there is one, makes speech to text faster with an NVIDIA graphics card. Without such a card you can delete it.
- Windows may say that it doesn't know this program, because it is not signed: "More info", then "Run anyway".

The licenses of everything inside are in the folder "licenses". FFmpeg (tools\\ffmpeg.exe) is under the GPL; its source is at https://ffmpeg.org
and this build is from https://www.gyan.dev/ffmpeg/builds. Qt and PySide6 are under the LGPL; their source is at https://code.qt.io.
"""


def say(text: str) -> None:
    print(f"\n== {text}", flush=True)


def icon(file: Path) -> None:
    """The logo of the app as an .ico with every size."""
    from PySide6.QtCore import QBuffer, QByteArray, QIODevice
    from PySide6.QtGui import QGuiApplication

    from forgecut.ui.icons import logo

    app = QGuiApplication.instance() or QGuiApplication([])  # noqa: F841
    sizes, pictures = (16, 24, 32, 48, 64, 128, 256), []
    whole = logo()
    for size in sizes:
        data = QByteArray()
        out = QBuffer(data)
        out.open(QIODevice.OpenModeFlag.WriteOnly)
        whole.pixmap(size, size).toImage().save(out, "png")
        pictures.append(bytes(data))
    head, at = struct.pack("<HHH", 0, 1, len(sizes)), 6 + 16 * len(sizes)
    for size, picture in zip(sizes, pictures):
        head += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(picture), at)
        at += len(picture)
    file.write_bytes(head + b"".join(pictures))


def prepare() -> str:
    from forgecut import __version__

    WORK.mkdir(parents=True, exist_ok=True)
    (WORK / "window.py").write_text("import sys\n\nfrom forgecut.__main__ import main\n\nsys.exit(main())\n", encoding="utf-8")
    (WORK / "worker.py").write_text("import sys\n\nfrom forgecut.programs import main\n\nsys.exit(main())\n", encoding="utf-8")
    numbers = tuple(int(n) for n in (__version__.split(".") + ["0"] * 4)[:4])
    (WORK / "version.txt").write_text(VERSION.format(numbers=numbers, text=__version__), encoding="utf-8")
    icon(WORK / "ForgeCut.ico")
    return __version__


def pack() -> Path:
    temp = WORK / "temp"
    temp.mkdir(exist_ok=True)
    made = WORK / "out"
    # Its own folders are here too, because the C: drive is often the small one.
    env = os.environ | {"TEMP": str(temp), "TMP": str(temp), "PYINSTALLER_CONFIG_DIR": str(WORK / "cache")}
    command = [sys.executable, "-m", "PyInstaller", "--noconfirm", "--log-level", "WARN", "--distpath", str(made), "--workpath", str(ROOT / "build"), str(ROOT / "tools" / "forgecut.spec")]
    subprocess.run(command, env=env, check=True, cwd=ROOT)
    return made / "ForgeCut"


def add_tools(to: Path) -> None:
    from forgecut.core.ffmpeg import find_tool

    tools, papers = to / "tools", to / "licenses"
    tools.mkdir(exist_ok=True)
    papers.mkdir(exist_ok=True)
    for name in ("ffmpeg", "ffprobe"):
        found = find_tool(name)
        if not found:
            sys.exit(f"{name} is not on this PC: winget install Gyan.FFmpeg")
        real = Path(found).resolve()
        shutil.copy2(real, tools)
        for paper in ("LICENSE", "README.txt"):
            if (real.parents[1] / paper).is_file():
                shutil.copy2(real.parents[1] / paper, papers / f"FFmpeg {Path(paper).stem}.txt")
    shutil.copy2(Path(sys.executable).with_name("deno.exe"), tools)


def add_papers(to: Path) -> None:
    """The licenses of all Python packages here. A few of them are only used for tests: too many papers do no harm."""
    for package in importlib.metadata.distributions():
        name = package.metadata["Name"]
        for file in package.files or ():
            if any(word in file.name.upper() for word in ("LICENSE", "LICENCE", "COPYING", "NOTICE")) and ".dist-info" in str(file.parent) and file.locate().is_file():
                place = to / "licenses" / name
                place.mkdir(parents=True, exist_ok=True)
                shutil.copy2(file.locate(), place / file.name)


def add_gpu(to: Path) -> None:
    from forgecut.analysis.models import gpu_folders

    folders = gpu_folders()
    if not folders:
        sys.exit("The libraries of NVIDIA are not installed: .venv\\Scripts\\python -m pip install --no-cache-dir -r requirements-gpu.txt")
    (to / "gpu").mkdir(exist_ok=True)
    for folder in folders:
        for file in folder.glob("*.dll"):
            shutil.copy2(file, to / "gpu")


def replace(made: Path) -> None:
    """The new program takes the place of the old one. What the user made with it stays."""
    OUT.mkdir(parents=True, exist_ok=True)
    for old in OUT.iterdir():
        if old.name not in KEPT:
            shutil.rmtree(old) if old.is_dir() else old.unlink()
    for new in made.iterdir():
        shutil.move(new, OUT / new.name)


def check(folder: Path) -> bool:
    env = os.environ | {"FORGECUT_DATA": str(WORK / "data"), "PATH": os.path.join(os.environ["SystemRoot"], "System32")}  # as on a PC without Python and FFmpeg
    return subprocess.run([str(folder / "ForgeCutWorker.exe"), "forgecut.core.selfcheck"], env=env, cwd=folder).returncode == 0


def main() -> None:
    read = argparse.ArgumentParser(description="Makes the Windows program of ForgeCut")
    read.add_argument("--gpu", action="store_true", help="with the libraries for NVIDIA graphics cards")
    read.add_argument("--zip", action="store_true", help="also one .zip file to give away")
    wanted, began = read.parse_args(), time.monotonic()

    say("Getting ready")
    version = prepare()
    say("Packing (this takes some minutes)")
    made = pack()
    say("Adding FFmpeg, deno and the licenses")
    add_tools(made)
    add_papers(made)
    if wanted.gpu:
        add_gpu(made)
    (made / "README.txt").write_text(NOTE.format(version=version), encoding="utf-8")
    say("Trying it")
    if not check(made):
        sys.exit(f"\nThe program has a problem, see above. It stays in {made}, and {OUT} was not changed.")
    replace(made)
    size = sum(f.stat().st_size for f in OUT.rglob("*") if f.is_file() and "data" not in f.relative_to(OUT).parts[:1])
    say(f"Done in {(time.monotonic() - began) / 60:.1f} minutes: {OUT / 'ForgeCut.exe'} ({size / 1024**3:.1f} GB)")
    if wanted.zip:
        say("Making the .zip")
        for left in WORK.glob("zip/*"):
            shutil.rmtree(left)
        clean = WORK / "zip" / "ForgeCut"
        shutil.copytree(OUT, clean, ignore=lambda folder, names: KEPT & set(names) if Path(folder) == OUT else set())  # never what the user made
        print(shutil.make_archive(str(ROOT / "dist" / f"ForgeCut-{version}"), "zip", clean.parent))
        shutil.rmtree(clean.parent)


if __name__ == "__main__":
    main()
