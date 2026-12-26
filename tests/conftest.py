import os
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QPA_FONTDIR", os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "Fonts"))

import pytest

from forgecut.core.ffmpeg import run_tool

TEMP = Path(__file__).parent.parent / "data" / "tests"  # not on C:, which is nearly full: then the app makes no copies of videos
TEMP.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("PYTEST_DEBUG_TEMPROOT", str(TEMP))

SMALL = ["-c:v", "libx264", "-preset", "ultrafast", "-pix_fmt", "yuv420p"]
PICTURE = ["-f", "lavfi", "-i", "testsrc2=s=320x180:r=30:d=2"]
TONE = ["-f", "lavfi", "-i", "sine=d=2"]


@pytest.fixture(autouse=True)
def own_data_folder(tmp_path, monkeypatch):
    """Tests never touch the user's real settings, log or cache."""
    monkeypatch.setenv("FORGECUT_DATA", str(tmp_path / "forgecut data"))


@pytest.fixture(scope="session")
def clips(tmp_path_factory):
    """Tiny real files, one for each kind of video the app must handle."""
    folder = tmp_path_factory.mktemp("clips & 100% #1 ñ")

    def make(name, *args):
        run_tool("ffmpeg", ["-v", "error", "-y", *args, folder / name])

    first = (
        ("normal's [1].mp4", *PICTURE, *TONE, *SMALL, "-c:a", "aac", "-shortest"),
        ("silent.mp4", *PICTURE, *SMALL),
        ("variable.mp4", *PICTURE, "-vf", "select=not(mod(n\\,3))+lt(n\\,20)", "-fps_mode", "vfr", *SMALL),
        ("song.mp3", *TONE, "-c:a", "libmp3lame"),
    )
    with ThreadPoolExecutor() as pool:  # side by side: this is most of the time that a small test run takes
        live = pool.submit(run_tool, "ffmpeg", ["-v", "error", *PICTURE, "-c:v", "libvpx", "-f", "webm", "-"])  # a pipe can't store the length
        list(pool.map(lambda args: make(*args), first))
    make("phone.mp4", "-display_rotation", "90", "-i", folder / "silent.mp4", "-c", "copy")
    run_tool("ffmpeg", ["-v", "error", "-y", "-i", folder / "song.mp3", "-i", folder / "silent.mp4", "-map", "0", "-map", "1", "-frames:v", "1",
                        "-c:a", "copy", "-c:v", "mjpeg", "-pix_fmt", "yuvj420p", "-disposition:v", "attached_pic", folder / "cover art.mp3"])
    (folder / "no length.webm").write_bytes(live.result())
    (folder / "broken.mp4").write_bytes(b"not a video" * 500)
    (folder / "notes.txt").write_text("hello")
    return folder


@pytest.fixture(scope="session")
def app():
    from PySide6.QtWidgets import QApplication

    from forgecut.ui.theme import apply_theme

    app = QApplication.instance() or QApplication([])
    apply_theme(app)
    return app


@pytest.fixture(autouse=True)
def own_keys():
    """No test may ever read or change the real password store of the user."""
    import keyring

    from .fake_ai import MemoryKeys

    keyring.set_keyring(MemoryKeys())


@pytest.fixture
def ai():
    from .fake_ai import FakeAI

    fake = FakeAI()
    yield fake
    fake.close()
