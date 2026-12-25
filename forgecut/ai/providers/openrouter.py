"""OpenRouter: one key for the models of many companies."""

from ..openai_style import OpenAIStyle
from ..provider import AIModel, Message


class OpenRouter(OpenAIStyle):
    id, name, order = "openrouter", "OpenRouter", 4
    key_page = "https://openrouter.ai/settings/keys"
    base_url = "https://openrouter.ai/api/v1"

    def models(self) -> list[AIModel]:
        self.request("GET", "/key")  # the list is public, so it doesn't tell whether the key works
        return super().models()

    def fits(self, model: dict) -> bool:
        return "text" in (model.get("architecture") or {}).get("output_modalities", ["text"])

    def model_from(self, model: dict) -> AIModel:
        sees = "image" in (model.get("architecture") or {}).get("input_modalities", ())
        return AIModel(model["id"], model.get("name", ""), sees, (model.get("top_provider") or {}).get("max_completion_tokens"))

    def body(self, model: AIModel, system: str, messages: list[Message], schema: dict | None) -> dict:
        body = super().body(model, system, messages, schema)
        return body | ({"provider": {"require_parameters": True}} if schema else {})

    def kind_of(self, status: int, said: str, codes: str) -> str:
        if status in (404, 503) and ("parameters" in said or "routing" in said or "no endpoints" in said):
            return "format"  # no company offers this model with a promised form
        return super().kind_of(status, said, codes)
