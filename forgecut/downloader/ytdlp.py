"""Everything ForgeCut knows about yt-dlp: its commands, output and errors.

yt-dlp runs as its own program. A download can then be stopped at any moment, and
an update works without restarting ForgeCut. It never gets cookies or a login, so
only public videos work.
"""

import importlib
import json
import re
import sys
from dataclasses import dataclass, field
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from ..core.ffmpeg import find_tool
from ..core.paths import app_dir
from ..core.process import program, python_exe
from . import update

BEST, AUDIO = "best", "audio"


class DownloadError(Exception):
    """The message is written for the user."""


@dataclass(frozen=True)
class VideoInfo:
    title: str
    duration: float
    site: str
    author: str
    thumbnail: str
    lines: int  # the short side of the best picture: 1080 for 1080p, also when vertical
    has_audio: bool

    def choices(self) -> list[tuple[str, str]]:
        """The qualities that make sense for this video, as (id, text)."""
        found = [(BEST, f"Best ({self.lines}p)" if self.lines else "Best")]
        found += [(q, f"{q}p") for q in ("1080", "720") if int(q) < self.lines]
        return [*found, (AUDIO, "Audio only")] if self.has_audio else found


# Commands


def _yt_dlp(*args: str) -> list[str]:
    engine = ["--js-runtimes", f"deno:{app_dir() / 'tools' / 'deno.exe'}"] if _packaged() else []  # else it finds the one that pip installed
    return program("yt_dlp", "--ignore-config", "--no-cache-dir", "--no-playlist", "--no-colors", "--socket-timeout", "20", *engine, *args, alone=True)


def _packaged() -> bool:
    return bool(getattr(sys, "frozen", False))


def info_command(url: str) -> list[str]:
    return _yt_dlp("--dump-single-json", "--flat-playlist", "--", url)


def download_command(url: str, quality: str) -> list[str]:
    """Saves into the current folder. The size and progress lines are read by Progress."""
    if quality == AUDIO:
        pick = ["-f", "ba/b", "-S", "channels:2,acodec:aac", "--extract-audio", "--audio-format", "m4a"]
    else:
        # At the same size, prefer what edits smoothly: H.264, normal colors, stereo.
        size = "res" if quality == BEST else f"res:{quality}"
        pick = ["-f", "bv*+ba/b", "-S", f"{size},fps,hdr:sdr,vcodec:h264,channels:2,acodec:aac", "--merge-output-format", "mp4/mkv"]
    return _yt_dlp(
        *pick,
        "--windows-filenames",
        "--output", "%(title).80s.%(ext)s",
        "--ffmpeg-location", str(Path(find_tool("ffmpeg") or "ffmpeg").parent),
        "--progress", "--newline", "--progress-delta", "0.25",
        "--print", "before_dl:FC|size|%(filesize,filesize_approx)s|%(requested_formats.:.format_id)j",
        "--progress-template", "download:FC|part|%(info.format_id)s|%(progress.downloaded_bytes)s|%(progress.total_bytes,progress.total_bytes_estimate)s|%(progress.speed)s",
        "--progress-template", "postprocess:FC|finishing",
        "--", url,
    )  # fmt: skip


def update_command() -> list[str]:
    if _packaged():  # there is no pip
        return program("forgecut.downloader.update")
    return [python_exe(), "-I", "-m", "pip", "install", "--quiet", "--upgrade", "--no-cache-dir", "--disable-pip-version-check", "yt-dlp[default,deno]"]


def installed_version() -> str:
    importlib.invalidate_caches()  # it may just have been updated
    try:
        ours = version("yt-dlp")
    except PackageNotFoundError:
        ours = "not installed"
    newer = update.newest(ours) if _packaged() else None
    return newer.version if newer else ours


# Output


def read_info(output: str) -> VideoInfo:
    try:
        found = json.loads(output)
    except ValueError:
        found = None
    if not isinstance(found, dict):
        raise DownloadError(explain(""))
    if found.get("_type") == "playlist":
        raise DownloadError("This link has more than one video. Use the link of one video.")
    if found.get("live_status") in ("is_live", "is_upcoming"):
        raise DownloadError("This is a live video. Try again after it ends.")
    formats = [f for f in found.get("formats") or [] if not f.get("has_drm")]
    if not formats:
        raise DownloadError("This video is copy-protected, so it can't be downloaded.")

    pictures = [f for f in formats if f.get("vcodec") != "none" and f.get("width") and f.get("height")]
    site, thumbnail = str(found.get("extractor_key") or ""), str(found.get("thumbnail") or "")
    if site == "Youtube":  # a small picture that every video has
        thumbnail = f"https://i.ytimg.com/vi/{found.get('id')}/mqdefault.jpg"
    return VideoInfo(
        title=str(found.get("title") or "Untitled video"),
        duration=float(found.get("duration") or 0),
        site={"Youtube": "YouTube"}.get(site, site),
        author=str(found.get("channel") or found.get("uploader") or ""),
        thumbnail=thumbnail if thumbnail.startswith("https://") else "",
        lines=max((min(f["width"], f["height"]) for f in pictures), default=0),
        has_audio=any(f.get("acodec") not in ("none", None) for f in formats),
    )


@dataclass
class Progress:
    """Adds up yt-dlp's progress. Picture and sound are often two separate files."""

    size: int | None = None
    parts: int = 1
    speed: float | None = None
    finishing: bool = False
    _done: dict[str, float] = field(default_factory=dict)
    _expected: dict[str, float] = field(default_factory=dict)

    def read(self, line: str) -> bool:
        """False when the line is not about progress."""
        kind, *values = line.strip().split("|")[1:] if line.startswith("FC|") else [""]
        if kind == "size" and len(values) == 2:
            size = _number(values[0])
            self.size = int(size) if size else None
            self.parts = max(1, values[1].count('"') // 2)
        elif kind == "part" and len(values) == 4:
            part, done, total, speed = values[0], *map(_number, values[1:])
            self.finishing = False
            self.speed = speed
            self._done[part] = done or 0
            if total:
                self._expected[part] = total
        elif kind == "finishing":
            self.finishing = True
        else:
            return False
        return True

    @property
    def fraction(self) -> float | None:
        """None when the site doesn't say how big the file is."""
        known = len(self._done) >= self.parts and self._done.keys() == self._expected.keys()
        total = self.size or (sum(self._expected.values()) if known else 0)
        return min(1.0, sum(self._done.values()) / total) if total else None

    @property
    def space_needed(self) -> int:
        """Joining picture and sound writes a second copy before the parts are deleted."""
        return (self.size or 0) * (2 if self.parts > 1 else 1)


def _number(text: str) -> float | None:
    try:
        return float(text)
    except ValueError:
        return None


# Errors

_REASONS = (
    # The first match wins, so the most specific reasons come first.
    (("not a bot",), "The site wants proof that you are not a bot. Wait a while, then try again."),
    (("confirm your age", "age-restricted", "age restricted"), "This video has an age limit and needs a login, so ForgeCut can't download it."),
    (("private",), "This video is private, so ForgeCut can't download it."),
    (("members-only", "members only", "join this channel", "available to this channel's members"), "This video is only for paying members."),
    (("requires payment", "purchase", "to rent"), "This video has to be bought or rented."),
    (("drm",), "This video is copy-protected, so it can't be downloaded."),
    (("live event will begin", "premieres in", "premiere will begin"), "This video has not started yet. Try again after it ends."),
    (("in your country", "geo restrict", "geo-restrict"), "This video is blocked in your country."),
    (("ip address is blocked",), "The site refuses to show this video to your connection."),
    (("no space left", "not enough space", "errno 28"), "The drive is full. Free some space or change the folder, then try again."),
    (("http error 429", "too many requests"), "Too many downloads in a short time. Wait a while, then try again."),
    (("getaddrinfo", "failed to resolve", "name resolution", "timed out", "connection refused", "connection reset", "connection aborted", "network is unreachable", "unreachable host"),
     "Can't reach the site. Check your internet, then try again."),
    (("login", "log in", "sign in"), "This video needs a login, so ForgeCut can't download it."),
    (("unavailable", "not available", "removed", "deleted", "does not exist", "http error 404"), "This video is not available. It may be deleted or blocked in your country."),
)  # fmt: skip


def explain(errors: str) -> str:
    """A plain reason for the user, from yt-dlp's error output."""
    lines = [line.lower() for line in errors.splitlines() if line.startswith("ERROR")]
    text = "\n".join(lines).replace("requested format is not available", "")
    for signs, reason in _REASONS:
        if re.search(rf"\b({'|'.join(map(re.escape, signs))})\b", text):
            return reason
    return "The download failed. The site may have changed: press Update yt-dlp, then try again."
