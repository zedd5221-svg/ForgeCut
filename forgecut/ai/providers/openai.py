from ..openai_style import OpenAIStyle

NOT_CHAT = ("embedding", "tts", "whisper", "dall-e", "image", "audio", "realtime", "moderation", "transcribe", "search", "davinci", "babbage", "sora", "instruct")


class OpenAI(OpenAIStyle):
    id, name, order = "openai", "OpenAI", 2
    key_page = "https://platform.openai.com/api-keys"
    base_url = "https://api.openai.com/v1"
    limit_name = "max_completion_tokens"

    def fits(self, model: dict) -> bool:
        """The list also has models that can't chat."""
        return not any(word in model["id"] for word in NOT_CHAT)
