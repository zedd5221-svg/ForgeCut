"""Many services and local programs understand the same requests as OpenAI."""

import base64

from .provider import MOST_OUT, AIModel, Message, Progress, Provider, Reply, explain


class OpenAIStyle(Provider):
    limit_name = "max_tokens"

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.key}"} if self.key else {}

    def models(self) -> list[AIModel]:
        found = self.request("GET", "/models").json().get("data") or []
        return sorted((self.model_from(m) for m in found if self.fits(m)), key=lambda m: m.id)

    def fits(self, _model: dict) -> bool:
        return True

    def model_from(self, model: dict) -> AIModel:
        return AIModel(model["id"])

    def body(self, model: AIModel, system: str, messages: list[Message], schema: dict | None) -> dict:
        said: list[dict] = [{"role": "system", "content": system}]
        for message in messages:
            pictures = [{"type": "image_url", "image_url": {"url": "data:image/jpeg;base64," + base64.b64encode(p).decode()}} for p in message.images]
            said.append({"role": message.role, "content": [{"type": "text", "text": message.text}, *pictures] if pictures else message.text})
        form = {"type": "json_schema", "json_schema": {"name": "edits", "strict": True, "schema": schema}} if schema else None
        return {
            "model": model.id, "messages": said, "stream": True, "stream_options": {"include_usage": True},
            self.limit_name: min(MOST_OUT, model.most_out or MOST_OUT),
        } | ({"response_format": form} if form else {})  # fmt: skip

    def send(self, model: AIModel, system: str, messages: list[Message], schema: dict | None, progress: Progress) -> Reply:
        text, end, used, refused, size = [], "", {}, False, 0
        for event in self.events("/chat/completions", self.body(model, system, messages, schema)):
            if event.get("error"):
                raise self.problem(int(event["error"].get("code") or 500) if str(event["error"].get("code")).isdigit() else 500, event)
            used = event.get("usage") or used
            for choice in event.get("choices") or []:
                if choice.get("error"):
                    raise self.problem(500, choice)
                delta = choice.get("delta") or {}
                refused = refused or bool(delta.get("refusal"))
                if piece := delta.get("content"):
                    text.append(piece)
                    size += len(piece)
                    progress(size)
                end = choice.get("finish_reason") or end
        if refused or end == "content_filter":
            raise explain("refused", self.name)
        if end == "length":
            raise explain("cut", self.name)
        return Reply("".join(text), used.get("prompt_tokens") or 0, used.get("completion_tokens") or 0)
