"""Claude, from Anthropic. The only one with its own library, which takes care of retries.

That library takes seconds to load, so it is only loaded when Claude is asked something, and not when the app starts.
"""

from __future__ import annotations

import base64
import logging
from typing import TYPE_CHECKING

from ..provider import MOST_OUT, TIMEOUT, AIError, AIModel, Message, Progress, Provider, Reply, explain

if TYPE_CHECKING:
    import anthropic

log = logging.getLogger(__name__)


class Claude(Provider):
    id, name, order = "claude", "Claude", 1
    key_page = "https://platform.claude.com/settings/keys"
    base_url = "https://api.anthropic.com"

    def _client(self) -> anthropic.Anthropic:
        import anthropic

        return anthropic.Anthropic(api_key=self.key, base_url=self.url, timeout=anthropic.Timeout(TIMEOUT[1], connect=TIMEOUT[0]), max_retries=1)

    def models(self) -> list[AIModel]:
        import anthropic

        with self._client() as client:
            try:
                found = list(client.models.list(limit=100))
            except anthropic.APIError as e:
                raise self._explain(e) from None
        return [AIModel(m.id, m.display_name, True, m.max_tokens) for m in found]

    def send(self, model: AIModel, system: str, messages: list[Message], schema: dict | None, progress: Progress) -> Reply:
        import anthropic

        said = [{"role": m.role, "content": [*map(_picture, m.images), {"type": "text", "text": m.text}]} for m in messages]
        form = {"output_config": {"format": {"type": "json_schema", "schema": schema}}} if schema else {}
        size = 0
        with self._client() as client:
            try:
                with client.messages.stream(
                    model=model.id, max_tokens=min(MOST_OUT, model.most_out or MOST_OUT), messages=said,
                    system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}], **form,
                ) as stream:  # fmt: skip
                    for piece in stream.text_stream:
                        size += len(piece)
                        progress(size)
                    answer = stream.get_final_message()
            except anthropic.APIError as e:
                raise self._explain(e) from None
        if answer.stop_reason == "refusal":
            raise explain("refused", self.name)
        if answer.stop_reason in ("max_tokens", "model_context_window_exceeded"):
            raise explain("cut", self.name)
        used = answer.usage
        read = used.input_tokens + (used.cache_creation_input_tokens or 0) + (used.cache_read_input_tokens or 0)
        # When the answer never got the right form, this is empty or half, and it is asked again like any other wrong answer.
        text = "" if answer.stop_reason == "schema_enforcement_failed" else "".join(b.text for b in answer.content if b.type == "text")
        return Reply(text, read, used.output_tokens)

    def _explain(self, e: anthropic.APIError) -> AIError:
        import anthropic

        if isinstance(e, anthropic.APITimeoutError):
            return AIError("internet", f"{self.name} did not answer in time. Try again.")
        if isinstance(e, anthropic.APIConnectionError):
            return AIError("internet", self.unreachable())
        if isinstance(e, anthropic.APIStatusError):
            body = e.body if isinstance(e.body, dict) else {"error": {"message": e.message}}
            return self.problem(e.status_code, body, e.response.headers.get("retry-after", ""))
        log.warning("Claude: %s", type(e).__name__)
        return explain("busy", self.name)


def _picture(jpeg: bytes) -> dict:
    return {"type": "image", "source": {"type": "base64", "media_type": "image/jpeg", "data": base64.b64encode(jpeg).decode()}}
