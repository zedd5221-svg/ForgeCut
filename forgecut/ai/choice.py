"""Which AI the user chose, from the settings."""

from dataclasses import asdict, dataclass

from ..core.settings import Settings
from .keys import load_key
from .provider import AIModel, Provider
from .providers import all_providers


@dataclass(frozen=True)
class Choice:
    provider: type[Provider]
    model: AIModel
    url: str = ""

    @property
    def name(self) -> str:
        model = self.model.name or self.model.id
        return model if self.provider.name.lower() in model.lower() else f"{self.provider.name}, {model}"

    def open(self) -> Provider:
        return self.provider(load_key(self.provider.id), self.url)


def load_choice(settings: Settings) -> Choice | None:
    """None when no AI is ready to use."""
    saved = settings.get("ai", {})
    provider = all_providers().get(saved.get("provider", ""))
    model = saved.get("models", {}).get(saved.get("provider", ""))
    if provider is None or not model or (provider.needs_key and not load_key(provider.id)):
        return None
    return Choice(provider, AIModel(**model), saved.get("url", "") if provider.has_url else "")


def save_choice(settings: Settings, provider: str, model: AIModel | None, url: str = "") -> None:
    saved = settings.get("ai", {})
    models = saved.get("models", {}) | ({provider: asdict(model)} if model else {})
    settings.set("ai", {"provider": provider, "models": models, "url": url or saved.get("url", "")})
