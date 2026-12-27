"""Finding and running FFmpeg. Arguments are always a list, never a shell string."""

import shutil
import subprocess
import tempfile
from collections.abc import Iterator
from pathlib import Path

from .paths import app_dir, temp_dir

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_LOW_PRIORITY = getattr(subprocess, "BELOW_NORMAL_PRIORITY_CLASS", 0)


class FFmpegError(Exception):
    pass


def find_tool(name: str) -> str | None:
    """`name` is "ffmpeg" or "ffprobe". A copy in `tools` beside the app wins."""
    bundled = app_dir() / "tools" / f"{name}.exe"
    return str(bundled) if bundled.is_file() else shutil.which(name)


def missing_tools() -> list[str]:
    return [name for name in ("ffmpeg", "ffprobe") if find_tool(name) is None]


def run_tool(name: str, args: list[str | Path], timeout: float = 60) -> bytes:
    exe = find_tool(name)
    if exe is None:
        raise FFmpegError(f"{name} is not installed")
    try:
        done = subprocess.run(
            [exe, *map(str, args)],
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=timeout,
            creationflags=_NO_WINDOW,
        )
    except subprocess.TimeoutExpired as e:
        raise FFmpegError(f"{name} took longer than {timeout:g} seconds") from e
    except OSError as e:
        raise FFmpegError(f"{name} could not start: {e}") from e
    if done.returncode != 0:
        detail = done.stderr.decode("utf-8", "replace").strip()
        raise FFmpegError(detail[-600:] or f"{name} failed with code {done.returncode}")
    return done.stdout


def tool_command(name: str, args: list[str | Path]) -> list[str]:
    exe = find_tool(name)
    if exe is None:
        raise FFmpegError(f"{name} is not installed")
    return [exe, *map(str, args)]


def stream_tool(name: str, args: list[str | Path], size: int, messages: list[str] | None = None, background: bool = False) -> Iterator[bytes]:
    """The output in pieces of `size` bytes, for output too big to hold at once. The last
    piece can be shorter. What the tool wrote about its work is added to `messages`.
    `background` lets the other programs on the PC go first."""
    exe = find_tool(name)
    if exe is None:
        raise FFmpegError(f"{name} is not installed")
    with tempfile.TemporaryFile(dir=temp_dir()) as errors:
        try:
            process = subprocess.Popen(
                [exe, *map(str, args)], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=errors,
                creationflags=_NO_WINDOW | (_LOW_PRIORITY if background else 0), bufsize=max(size, 65536),
            )
        except OSError as e:
            raise FFmpegError(f"{name} could not start: {e}") from e
        try:
            while piece := process.stdout.read(size):
                yield piece
            code = process.wait()
        finally:
            process.kill()  # when the reader stopped early; does nothing after a normal end
            process.stdout.close()
            process.wait()  # until then it still holds its files
        errors.seek(0)
        said = errors.read().decode("utf-8", "replace").strip()
        if code != 0:
            raise FFmpegError(said[-600:] or f"{name} failed with code {code}")
        if messages is not None:
            messages.append(said)
