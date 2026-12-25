"""Any other service that understands the same requests as OpenAI, and AI on this PC, such as Ollama."""

import ipaddress
from urllib.parse import urlsplit

from ..openai_style import OpenAIStyle
from ..provider import AIError


class Custom(OpenAIStyle):
    id, name, order = "custom", "Other or local (Ollama)", 9
    needs_key = False
    has_url = True
    base_url = "http://localhost:11434/v1"

    def __init__(self, key: str = "", url: str = ""):
        super().__init__(key, tidy_url(url or self.base_url))
        if self.key and self.url.startswith("http://") and not nearby(self.url):
            raise AIError("other", "This address starts with http://, so your key could be read on the way. Use https://.")

    def unreachable(self) -> str:
        if nearby(self.url):
            return f"Nothing answers at {self.url}. Is the program, for example Ollama, running?"
        return f"{self.url} can't be reached. Check the address and your internet connection."


def tidy_url(url: str) -> str:
    """People paste the address in many forms."""
    url = url.strip()
    if "://" not in url:
        url = ("http://" if nearby(f"http://{url}") else "https://") + url
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.username or parts.password:
        raise AIError("other", "This is not a web address. It looks like http://localhost:11434/v1.")
    path = parts.path.removesuffix("/chat/completions").removesuffix("/models").rstrip("/")
    return f"{parts.scheme}://{parts.netloc}{path or '/v1'}"


def nearby(url: str) -> bool:
    """On this PC or in the same house."""
    host = urlsplit(url).hostname or ""
    if host == "localhost" or host.endswith((".local", ".localhost")):
        return True
    try:
        return ipaddress.ip_address(host).is_private
    except ValueError:
        return False
