"""Google Gemini."""

import base64

from ..provider import MOST_OUT, AIModel, Message, Progress, Provider, Reply, explain

NOT_CHAT = ("embedding", "tts", "image", "audio", "live", "aqa")
REFUSED = {"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII"}


class Gemini(Provider):
    id, name, order = "gemini", "Google Gemini", 3
    key_page = "https://aistudio.google.com/apikey"
    base_url = "https://generativelanguage.googleapis.com/v1beta"

    def headers(self) -> dict[str, str]:
        return {"x-goog-api-key": self.key}

    def models(self) -> list[AIModel]:
        found, page = [], ""
        for _ in range(20):
            body = self.request("GET", "/models?pageSize=200" + (f"&pageToken={page}" if page else "")).json()
            for m in body.get("models") or []:
                name = m["name"].removeprefix("models/")
                if "generateContent" in m.get("supportedGenerationMethods", ()) and not any(word in name for word in NOT_CHAT):
                    found.append(AIModel(name, m.get("displayName", ""), True, m.get("outputTokenLimit")))
            page = body.get("nextPageToken")
            if not page:
                break
        return found

    def send(self, model: AIModel, system: str, messages: list[Message], schema: dict | None, progress: Progress) -> Reply:
        said = [
            {"role": "model" if m.role == "assistant" else "user",
             "parts": [*({"inlineData": {"mimeType": "image/jpeg", "data": base64.b64encode(p).decode()}} for p in m.images), {"text": m.text}]}
            for m in messages
        ]  # fmt: skip
        config = {"responseMimeType": "application/json", "maxOutputTokens": min(MOST_OUT, model.most_out or MOST_OUT)} | ({"responseJsonSchema": schema} if schema else {})
        body = {"systemInstruction": {"parts": [{"text": system}]}, "contents": said, "generationConfig": config}
        text, end, used, size = [], "", {}, 0
        for event in self.events(f"/models/{model.id}:streamGenerateContent?alt=sse", body):
            if event.get("error"):
                raise self.problem(int(event["error"].get("code") or 500), event)
            if (event.get("promptFeedback") or {}).get("blockReason"):
                raise explain("refused", self.name)
            used = event.get("usageMetadata") or used
            for candidate in event.get("candidates") or []:
                for part in (candidate.get("content") or {}).get("parts") or []:
                    if part.get("text") and not part.get("thought"):
                        text.append(part["text"])
                        size += len(part["text"])
                        progress(size)
                end = candidate.get("finishReason") or end
        if end in REFUSED:
            raise explain("refused", self.name)
        if end == "MAX_TOKENS":
            raise explain("cut", self.name)
        return Reply("".join(text), used.get("promptTokenCount") or 0, (used.get("candidatesTokenCount") or 0) + (used.get("thoughtsTokenCount") or 0))
