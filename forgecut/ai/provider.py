"""What every AI service can do for ForgeCut. A new service is one new file in `providers`, with one class."""

import json
import logging
from collections.abc import Callable, Iterator
from dataclasses import dataclass, replace

import requests

log = logging.getLogger(__name__)
TIMEOUT = (15, 300)  # seconds, to connect and between two pieces of the answer
MOST_OUT = 32_000  # tokens; an edit of a long video has hundreds of lines


class AIError(Exception):
    """`kind`: key, credits, rate, internet, busy, model, refused, cut, answer, limit, format, stopped or other."""

    def __init__(self, kind: str, text: str):
        super().__init__(text)
        self.kind, self.text = kind, text


@dataclass(frozen=True)
class AIModel:
    id: str
    name: str = ""
    images: bool | None = None  # None when the service doesn't tell
    most_out: int | None = None


@dataclass(frozen=True)
class Message:
    role: str  # user or assistant
    text: str
    images: tuple[bytes, ...] = ()  # JPEG


@dataclass(frozen=True)
class Reply:
    text: str
    tokens_in: int = 0
    tokens_out: int = 0


Progress = Callable[[int], None]  # how many letters of the answer have arrived


class Provider:
    id = ""
    name = ""
    order = 50  # in the list
    key_page = ""  # where the user makes a key
    needs_key = True
    base_url = ""
    has_url = False  # the user types the address

    def __init__(self, key: str = "", url: str = ""):
        self.key = key.strip()
        self.url = (url or self.base_url).rstrip("/")

    def models(self) -> list[AIModel]:
        """The models this key can use. It also tells whether the key works."""
        raise NotImplementedError

    def send(self, model: AIModel, system: str, messages: list[Message], schema: dict | None, progress: Progress) -> Reply:
        """`schema` is the exact form of the answer. A service that can't promise it raises AIError("format")."""
        raise NotImplementedError

    def ask(self, model: AIModel, system: str, messages: list[Message], schema: dict, progress: Progress = lambda _: None) -> Reply:
        """The answer is JSON. When the service can't promise the form, the form is explained in words, and checked later."""
        try:
            return self.send(model, system, messages, schema, progress)
        except AIError as e:
            if e.kind != "format":
                raise
            log.info("%s: %s can't promise the form of its answer", self.name, model.id)
        words = f"{system}\n\nAnswer with one JSON object and nothing else. It must match this JSON schema:\n{json.dumps(schema, separators=(',', ':'))}"
        return self.send(model, words, messages, None, progress)

    # For the services that are used with plain requests

    def headers(self) -> dict[str, str]:
        return {}

    def request(self, method: str, path: str, body: dict | None = None, stream: bool = False) -> requests.Response:
        try:
            answer = requests.request(method, self.url + path, headers=self.headers(), json=body, stream=stream, timeout=TIMEOUT, allow_redirects=False)
        except requests.exceptions.Timeout:
            raise AIError("internet", f"{self.name} did not answer in time. Try again.") from None
        except requests.exceptions.RequestException as e:
            log.warning("%s: %s", self.name, type(e).__name__)
            raise AIError("internet", self.unreachable()) from None
        if answer.status_code >= 300:
            raise self.problem(answer.status_code, _json(answer), str(answer.headers.get("Retry-After", "")))
        return answer

    def unreachable(self) -> str:
        return f"{self.name} can't be reached. Check your internet connection."

    def events(self, path: str, body: dict) -> Iterator[dict]:
        """An answer that comes in pieces (server-sent events)."""
        with self.request("POST", path, body, stream=True) as answer:
            answer.encoding = "utf-8"
            try:
                for line in answer.iter_lines(decode_unicode=True):
                    if line and line.startswith("data:") and (text := line[5:].strip()) != "[DONE]":
                        try:
                            yield json.loads(text)
                        except ValueError:
                            raise AIError("answer", f"{self.name} sent an answer that can't be read. Try again.") from None
            except requests.exceptions.RequestException:
                raise AIError("internet", f"The connection to {self.name} was lost. Try again.") from None

    def problem(self, status: int, body: dict, wait: str = "") -> AIError:
        """In words the user understands. The details go to the log."""
        error = body.get("error") if isinstance(body, dict) else None
        error = error if isinstance(error, dict) else {"message": str(error or "")}
        said = str(error.get("message") or "")
        log.warning("%s answered %s: %s", self.name, status, said[:500])
        kind = self.kind_of(status, said.lower(), f"{error.get('code')} {error.get('type')} {error.get('status')}".lower())
        return explain(kind, self.name, said, wait)

    def kind_of(self, status: int, said: str, codes: str) -> str:
        if "insufficient_quota" in codes or "credit_balance" in codes or status == 402 or "credit balance" in said:
            return "credits"
        if status in (401, 403) or "api key not valid" in said or "invalid api key" in said or "api_key_invalid" in codes:
            return "key"
        if status == 429:
            return "rate"
        if status == 404:
            return "model"
        if status in (400, 422) and any(word in said for word in ("response_format", "json_schema", "responsejsonschema", "response_json_schema", "output_config", "structured output", "schema")):
            return "format"
        return "busy" if status in (408, 500, 502, 503, 504, 529) else "other"


def explain(kind: str, name: str, said: str = "", wait: str = "") -> AIError:
    soon = f" Try again in {wait} seconds." if wait.isdigit() and int(wait) <= 600 else " Wait a minute and try again."
    texts = {
        "key": f"{name} does not accept this API key. Check it in AI settings.",
        "credits": f"Your {name} account has no credits left. Add some on their website.",
        "rate": f"Too many requests to {name} right now.{soon}",
        "busy": f"{name} is busy or has a problem. Try again in a moment.",
        "model": f"{name} does not have this model, or your key can't use it. Choose another one in AI settings.",
        "refused": f"{name} declined this request. Say it in other words.",
        "cut": "The answer was too long and was cut off. Ask for less at once, or select a part first.",
        "format": f"{name} can't answer in the form ForgeCut needs. Choose another model.",
        "other": f"{name} could not do this" + (f": {said[:200]}" if said else "."),
    }
    return AIError(kind, texts[kind])


def _json(answer: requests.Response) -> dict:
    try:
        body = answer.json()
    except ValueError:
        return {}
    return body[0] if isinstance(body, list) and body else body  # Google puts it in a list


def with_images(models: list[AIModel], images: bool) -> list[AIModel]:
    return [replace(m, images=images) for m in models]
