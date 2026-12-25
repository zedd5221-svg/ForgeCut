"""Finding links to single videos in whatever the user pasted.

Every link is rebuilt from its checked parts, so two forms of the same link count
as one video, and nothing the user didn't mean ever reaches yt-dlp.
"""

import re
from urllib.parse import parse_qs, urlsplit

_LINK = re.compile(r"(?:https?://)?(?:[\w-]+\.)+[a-z]{2,}/[^\s<>\"']*", re.IGNORECASE)
_VIDEO_ID = re.compile(r"[\w-]{11}")
_TIKTOK_VIDEO = re.compile(r"/(@[\w.-]*)/video/(\d+)")
_TIKTOK_SHORT = re.compile(r"/(?:t/)?(\w+)")

ONE_VIDEO = "Use the link of one video, not a playlist, channel or profile"


class LinkError(ValueError):
    """The message is written for the user."""


def read_links(text: str) -> tuple[list[str], list[str]]:
    """The video links in the text, and what was wrong with the rest."""
    links: list[str] = []
    problems: list[str] = []
    for line in filter(None, map(str.strip, text.splitlines())):
        found = _LINK.findall(line)
        if not found:
            problems.append(f"Not a link: {_short(line)}")
        for link in found:
            try:
                links.append(clean_link(link))
            except LinkError as e:
                problems.append(f"{e}: {_short(link)}")
    return list(dict.fromkeys(links)), problems


def clean_link(link: str) -> str:
    parts = urlsplit(link if "://" in link else f"https://{link}")
    host = (parts.hostname or "").lower()
    if host == "youtu.be" or _on(host, "youtube.com") or _on(host, "youtube-nocookie.com"):
        return _youtube(host, parts)
    if _on(host, "tiktok.com"):
        return _tiktok(host, parts)
    raise LinkError("Only YouTube and TikTok links work")


def _on(host: str, site: str) -> bool:
    return host == site or host.endswith("." + site)


def _youtube(host: str, parts) -> str:
    steps = [s for s in parts.path.split("/") if s]
    if host == "youtu.be":
        video = steps[0] if steps else ""
    elif steps[:1] == ["watch"]:
        video = parse_qs(parts.query).get("v", [""])[0]
    elif len(steps) > 1 and steps[0] in ("shorts", "live", "embed", "v"):
        video = steps[1]
    else:
        video = ""
    if not _VIDEO_ID.fullmatch(video):
        raise LinkError(ONE_VIDEO)
    return f"https://www.youtube.com/watch?v={video}"


def _tiktok(host: str, parts) -> str:
    if video := _TIKTOK_VIDEO.match(parts.path):
        return f"https://www.tiktok.com/{video[1]}/video/{video[2]}"
    if "/photo/" in parts.path:
        raise LinkError("This TikTok is a set of photos, not a video")
    # Links from the phone app: vm.tiktok.com/CODE, vt.tiktok.com/CODE or tiktok.com/t/CODE
    if host in ("vm.tiktok.com", "vt.tiktok.com") or parts.path.startswith("/t/"):
        if code := _TIKTOK_SHORT.fullmatch(parts.path.rstrip("/")):
            return f"https://{'www.tiktok.com/t' if parts.path.startswith('/t/') else host}/{code[1]}/"
    raise LinkError(ONE_VIDEO)


def _short(text: str) -> str:
    return text if len(text) <= 60 else text[:57] + "…"
