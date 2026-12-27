"""The packaged app: which programs it starts, how yt-dlp gets newer without pip, and what a new build leaves alone."""

import hashlib
import importlib.util
import io
import json
import os
import struct
import subprocess
import sys
import threading
import zipfile
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from forgecut import programs
from forgecut.analysis import models
from forgecut.core import paths, process
from forgecut.downloader import update, ytdlp

ROOT = Path(__file__).parents[1]
spec = importlib.util.spec_from_file_location("build_exe", ROOT / "tools" / "build_exe.py")
build_exe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(build_exe)


@pytest.fixture
def packaged(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    for module in (process, ytdlp, models):
        monkeypatch.setattr(module, "app_dir", lambda: tmp_path)
    return tmp_path


def test_the_programs_beside_the_window(packaged):
    worker = str(packaged / "ForgeCutWorker.exe")
    assert process.program("forgecut.render.worker", "job ñ.json") == [worker, "forgecut.render.worker", "job ñ.json"]
    command = ytdlp.info_command("https://example.com/v")
    assert command[:2] == [worker, "yt_dlp"] and command[command.index("--js-runtimes") + 1] == f"deno:{packaged / 'tools' / 'deno.exe'}" and command[-2:] == ["--", "https://example.com/v"]
    assert ytdlp.update_command() == [worker, "forgecut.downloader.update"]
    assert not models.gpu_folders()
    (packaged / "gpu").mkdir()
    for name in ("cublas64_12.dll", "cudnn64_9.dll"):
        (packaged / "gpu" / name).touch()
    assert models.gpu_folders() == [packaged / "gpu"]


def test_without_packaging_python_starts_them():
    assert process.program("forgecut.render.worker", "x")[1:] == ["-X", "utf8", "-u", "-m", "forgecut.render.worker", "x"]
    assert "-I" in ytdlp.info_command("https://example.com/v") and "pip" in ytdlp.update_command()


@pytest.mark.parametrize("asked", [[], ["os"], ["forgecut.ui.main_window"], ["-c", "print(1)"], ["subprocess", "x"]])
def test_only_our_own_programs_start(asked, monkeypatch, capsys):
    monkeypatch.setattr(sys, "argv", ["ForgeCutWorker.exe", *asked])
    assert programs.main() == 2 and "started by it" in capsys.readouterr().err


def test_a_program_gets_what_was_meant_for_it(monkeypatch, tmp_path):
    monkeypatch.setattr(sys, "argv", ["ForgeCutWorker.exe", "forgecut.downloader.update"])
    seen = []
    monkeypatch.setattr(update, "main", lambda: seen.append(sys.argv) or 0)
    assert programs.main() == 0 and seen == [["ForgeCutWorker.exe"]]


def test_a_folder_that_cannot_be_written_to_is_told(tmp_path):
    (tmp_path / "data").touch()  # a file where the folder should be
    code = "import sys; from PySide6.QtWidgets import QMessageBox; QMessageBox.warning = lambda *a: print(a[2]); from forgecut.__main__ import main; sys.exit(main())"
    place = {"FORGECUT_DATA": str(tmp_path / "data"), "QT_QPA_PLATFORM": "offscreen"}
    done = subprocess.run([process.python_exe(), "-X", "utf8", "-c", code], capture_output=True, text=True, encoding="utf-8", cwd=ROOT, env=os.environ | place, timeout=60)
    assert done.returncode == 1 and "Move the whole folder" in done.stdout and "Traceback" not in done.stderr, done.stderr


# A newer yt-dlp


def wheel(**files) -> bytes:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as pack:
        for name, text in files.items():
            pack.writestr(name.replace("__", "/", 1) + ".py", text)
    return out.getvalue()


@pytest.fixture
def index():
    """Stands in for PyPI: the same answers, on this PC."""
    files, pages = {}, {}

    class Answers(BaseHTTPRequestHandler):
        def do_GET(self):
            body = files.get(self.path) or (json.dumps(pages[self.path]).encode() if self.path in pages else None)
            self.send_response(200 if body else 404)
            self.send_header("Content-Length", str(len(body or b"")))
            self.end_headers()
            self.wfile.write(body or b"")

        def log_message(self, *_):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Answers)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    server.files, server.pages = files, pages
    server.here = f"127.0.0.1:{server.server_port}"

    def add(name, version, body, python=">=3.10", needs=(), sha=None, yanked=False):
        file = f"/files/{name}-{version}-py3-none-any.whl"
        files[file] = body
        about = {"filename": file.split("/")[-1], "url": f"http://{server.here}{file}", "size": len(body), "digests": {"sha256": sha or hashlib.sha256(body).hexdigest()},
                 "packagetype": "bdist_wheel", "requires_python": python, "yanked": yanked}  # fmt: skip
        pages[f"/{name}/{version}/json"] = {"info": {"version": version, "requires_dist": list(needs)}, "urls": [about]}
        pages.setdefault(f"/{name}/json", {"releases": {}})["releases"][version] = [about]

    server.add = add
    yield server
    server.shutdown()
    server.server_close()


def get(index, have="2026.1.1"):
    return update.update(have, f"http://{index.here}", ("http", index.here))


def test_a_newer_yt_dlp_gets_its_own_folder(index):
    needs = ('yt-dlp-ejs==0.9.0; extra == "default"',)
    index.add("yt-dlp", "2026.12.12", wheel(yt_dlp____init__="new = 1"), needs=needs)
    index.add("yt-dlp", "2027.02.02", wheel(yt_dlp____init__="new = 2"), python=">=3.99")  # our Python can't run it
    index.add("yt-dlp", "2027.01.01", wheel(yt_dlp____init__="new = 3"), yanked=True)
    index.add("yt-dlp-ejs", "0.9.0", wheel(yt_dlp_ejs="part = 1"))
    old = update.folder() / "2026.02.02"
    old.mkdir(parents=True)
    (old / update.FINISHED).touch()
    assert update.newest("2026.1.1").version == "2026.02.02" and update.newest("2026.12.12") is None
    assert get(index) == "2026.12.12"
    now = update.newest("2026.1.1")
    assert now.version == "2026.12.12" and (now.folder / "yt_dlp" / "__init__.py").read_text() == "new = 1" and (now.folder / "yt_dlp_ejs.py").is_file()
    assert [f.name for f in update.folder().iterdir()] == ["2026.12.12"]
    assert get(index, "2026.12.12") == "2026.12.12"  # there is nothing newer


def test_a_wrong_yt_dlp_is_never_used(index):
    index.add("yt-dlp", "2026.12.13", wheel(yt_dlp____init__="bad = 1"), sha="0" * 64)
    with pytest.raises(update.Damaged):
        get(index)
    index.add("yt-dlp", "2026.12.14", wheel(other____init__="bad = 1"))
    with pytest.raises(update.UpdateError):
        get(index)
    index.add("yt-dlp", "2026.12.15", wheel(yt_dlp____init__="bad = 1"))
    with pytest.raises(update.UpdateError):  # it is not where the files of PyPI are
        update.update("2026.1.1", f"http://{index.here}")
    assert update.newest("2026.12.12") is None and not [f for f in update.folder().iterdir() if f.name.startswith("2026.12.1") and f.name != "2026.12.12"]


def test_a_newer_yt_dlp_is_the_one_that_starts(tmp_path):
    place = tmp_path / "yt-dlp" / "2099.01.01"
    (place / "yt_dlp").mkdir(parents=True)
    (place / "yt_dlp" / "__init__.py").write_text("import sys\ndef main(): print('the new one', sys.argv[1:])", encoding="utf-8")
    (place / update.FINISHED).touch()
    code = "import sys; sys.argv = ['x', 'yt_dlp', '--version']; from forgecut.programs import main; sys.exit(main())"
    done = subprocess.run([process.python_exe(), "-c", code], capture_output=True, text=True, cwd=ROOT, env=os.environ | {"FORGECUT_DATA": str(tmp_path)}, timeout=60)
    assert done.stdout.strip() == "the new one ['--version']", done.stderr


# Building


def test_a_new_build_keeps_what_the_user_made(tmp_path, monkeypatch):
    monkeypatch.setattr(build_exe, "OUT", tmp_path / "ForgeCut")
    old, new = tmp_path / "ForgeCut", tmp_path / "made"
    for folder in (old / "data", old / "_internal", new / "_internal"):
        folder.mkdir(parents=True)
    (old / "data" / "settings.db").write_text("mine")
    (old / "_internal" / "gone.dll").touch()
    (new / "ForgeCut.exe").write_text("new")
    build_exe.replace(new)
    assert (old / "data" / "settings.db").read_text() == "mine" and not (old / "_internal" / "gone.dll").exists() and (old / "ForgeCut.exe").read_text() == "new"


def test_the_icon_has_every_size(app, tmp_path):
    build_exe.icon(tmp_path / "x.ico")
    data = (tmp_path / "x.ico").read_bytes()
    assert struct.unpack("<HHH", data[:6]) == (0, 1, 7)
    size, at = struct.unpack("<II", data[6 + 16 * 6 + 8 : 6 + 16 * 7])
    assert data[at : at + 8] == b"\x89PNG\r\n\x1a\n" and at + size == len(data)


def test_all_our_files_go_into_the_app():
    """A file that is not Python has to be named in tools/forgecut.spec."""
    named = ("assets", "genres/presets", "documentary/templates")
    text = (ROOT / "tools" / "forgecut.spec").read_text(encoding="utf-8")
    assert all(f'"{part}"' in text for part in named)
    others = [f.relative_to(ROOT / "forgecut").as_posix() for f in (ROOT / "forgecut").rglob("*") if f.is_file() and f.suffix not in (".py", ".pyc")]
    assert others and all(f.startswith(named) for f in others)
    assert paths.app_dir() == ROOT
