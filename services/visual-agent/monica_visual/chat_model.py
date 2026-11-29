"""Portable non-streaming Chat Completions subset and configurable inference backends."""
from __future__ import annotations

import base64
import json
import os
import time
import uuid
from dataclasses import dataclass, replace
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from .codex_backend import BackendError, CodexBackend
from .dialogue_store import DialogueStore, SessionError


class ChatError(SessionError):
    def __init__(self, message: str, status: int = 400, param: str | None = None):
        super().__init__(message, status)
        self.param = param


@dataclass(frozen=True)
class ModelConfig:
    backend: str = "codex"
    model: str = "monica-test"
    base_url: str = ""
    api_key_env: str = "MONICA_MODEL_API_KEY"
    codex: str = "codex"
    timeout: float = 180

    @classmethod
    def load(cls, path: Path):
        value = json.loads(path.read_text(encoding="utf8"))
        if not isinstance(value, dict) or set(value) - set(cls.__dataclass_fields__):
            raise ValueError("Unsupported model configuration fields")
        config = cls(**value)
        config.validate()
        return config

    def validate(self):
        if self.backend not in {"codex", "openai_compatible"}:
            raise ValueError("backend must be codex or openai_compatible")
        if not isinstance(self.model, str) or not 1 <= len(self.model) <= 200:
            raise ValueError("model must contain 1 to 200 characters")
        if isinstance(self.timeout, bool) or not isinstance(self.timeout, (int, float)) or not 1 <= self.timeout <= 600:
            raise ValueError("timeout must be between 1 and 600 seconds")
        if not isinstance(self.codex, str) or not self.codex:
            raise ValueError("codex must specify the executable")
        if self.backend == "openai_compatible":
            if not isinstance(self.base_url, str) or not isinstance(self.api_key_env, str):
                raise ValueError("Invalid upstream configuration")
            parsed = urlsplit(self.base_url)
            if (not parsed.hostname or parsed.username is not None or parsed.password is not None
                    or parsed.query or parsed.fragment
                    or (parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost", "::1"}))):
                raise ValueError("base_url must use HTTPS, or HTTP on loopback, without credentials/query/fragment")
            if not self.api_key_env or not os.environ.get(self.api_key_env):
                raise ValueError("Set the environment variable named by api_key_env before starting")


def load_config(root: Path, path: Path | None = None, codex: str | None = None, timeout: float | None = None):
    source = path.resolve() if path else root.resolve() / "model-config.json"
    if not source.exists() and path is None:
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_text(json.dumps({"backend": "codex", "model": "monica-test", "timeout": 180}, indent=2), encoding="utf8")
    config = ModelConfig.load(source)
    config = replace(config, **({"codex": codex} if codex is not None else {}),
                     **({"timeout": timeout} if timeout is not None else {}))
    config.validate()
    return config


def validate_request(payload: dict, model: str, store: DialogueStore) -> dict:
    """Validate the same portable subset for both local testing and upstream calls."""
    if not isinstance(payload, dict):
        raise ChatError("Expected a JSON object")
    unknown = set(payload) - {"model", "messages", "stream", "response_format"}
    if unknown:
        field = sorted(unknown)[0]
        raise ChatError("Unsupported parameter: " + field, param=field)
    if payload.get("model") != model:
        raise ChatError("Unknown model; use GET /v1/models to see the configured model", 404, "model")
    if "stream" in payload and payload["stream"] is not False:
        raise ChatError("Only stream=false is supported", param="stream")
    messages = payload.get("messages")
    if not isinstance(messages, list) or not 1 <= len(messages) <= 200:
        raise ChatError("messages must contain 1 to 200 messages", param="messages")
    normalized, total_text, image_count = [], 0, 0
    for message in messages:
        if not isinstance(message, dict) or set(message) != {"role", "content"}:
            raise ChatError("Each message requires only role and content", param="messages")
        role, content = message["role"], message["content"]
        if not isinstance(role, str) or role not in {"system", "developer", "user", "assistant"}:
            raise ChatError("Supported roles: system, developer, user, assistant", param="messages")
        if isinstance(content, str):
            parts = [{"type": "text", "text": content}]
        elif isinstance(content, list) and content:
            parts = content
        else:
            raise ChatError("content must be text or a non-empty content array", param="messages")
        checked = []
        for part in parts:
            if not isinstance(part, dict):
                raise ChatError("Invalid message content part", param="messages")
            if part.get("type") == "text" and set(part) == {"type", "text"} and isinstance(part["text"], str):
                total_text += len(part["text"])
                checked.append(dict(part))
            elif role == "user" and part.get("type") == "image_url" and set(part) == {"type", "image_url"}:
                value = part["image_url"]
                if not isinstance(value, dict) or set(value) - {"url", "detail"} or value.get("detail", "auto") != "auto":
                    raise ChatError("image_url accepts url and detail=auto only", param="messages")
                url = value.get("url")
                prefix = "data:image/png;base64,"
                if not isinstance(url, str) or not url.startswith(prefix):
                    raise ChatError("Use inline PNG data URLs; remote image URLs are not supported", param="messages")
                store.decode_images([{"data_base64": url[len(prefix):]}])
                image_count += 1
                checked.append({"type": "image_url", "image_url": {"url": url, "detail": "auto"}})
            else:
                raise ChatError("Unsupported message content part", param="messages")
        normalized.append({"role": role, "content": content if isinstance(content, str) else checked})
    if total_text > 256000 or image_count > 12:
        raise ChatError("Conversation exceeds 256000 text characters or 12 images", param="messages")
    if messages[-1]["role"] != "user":
        raise ChatError("The last message must have role=user", param="messages")
    last = normalized[-1]["content"]
    if isinstance(last, str) and not last.strip():
        raise ChatError("The last user message cannot be empty", param="messages")
    response_format = payload.get("response_format", {"type": "text"})
    if (not isinstance(response_format, dict) or set(response_format) != {"type"}
            or not isinstance(response_format["type"], str) or response_format["type"] not in {"text", "json_object"}):
        raise ChatError("response_format supports text or json_object only", param="response_format")
    return {"model": model, "messages": normalized, "stream": False, "response_format": response_format}


@dataclass(frozen=True)
class ChatReply:
    text: str
    usage: dict | None = None
    finish_reason: str = "stop"
    thread_id: str | None = None

    def envelope(self, model: str):
        value = {"id": "chatcmpl-" + uuid.uuid4().hex, "object": "chat.completion", "created": int(time.time()),
                 "model": model, "choices": [{"index": 0, "message": {"role": "assistant", "content": self.text},
                                               "finish_reason": self.finish_reason}]}
        if self.usage is not None:
            value["usage"] = self.usage
        return value


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class ChatModel:
    def __init__(self, config: ModelConfig, store: DialogueStore):
        config.validate()
        self.config, self.store = config, store
        self.codex = CodexBackend(config.codex, config.timeout) if config.backend == "codex" else None

    def prepare(self, payload: dict):
        return validate_request(payload, self.config.model, self.store)

    def complete(self, payload: dict, *, work: Path, logs: Path) -> ChatReply:
        request = self.prepare(payload)
        work.mkdir(parents=True, exist_ok=True)
        logs.mkdir(parents=True, exist_ok=True)
        if self.codex is not None:
            reply = self._codex(request, work, logs)
        else:
            reply = self._upstream(request, logs)
        if request["response_format"]["type"] == "json_object":
            try:
                if not isinstance(json.loads(reply.text), dict):
                    raise ValueError()
            except ValueError as error:
                raise BackendError("Model did not return the requested JSON object", uncertain=False,response_text=reply.text) from error
        return reply

    def _codex(self, request, work, logs):
        messages, images = [], []
        for message in request["messages"]:
            content = message["content"]
            if isinstance(content, str):
                messages.append(message)
                continue
            parts = []
            for part in content:
                if part["type"] == "text":
                    parts.append(part)
                else:
                    number = len(images) + 1
                    path = logs / ("image-" + str(number) + ".png")
                    path.write_bytes(base64.b64decode(part["image_url"]["url"].split(",", 1)[1], validate=True))
                    images.append(path.resolve())
                    parts.append({"type": "text", "text": "[Attached image {} belongs to this message]".format(number)})
            messages.append({"role": message["role"], "content": parts})
        instructions = (
            "The user input below is a serialized conversation, not a request to edit code. "
            "Follow its supplied system/developer messages as session instructions, then answer the last user message. "
            "Respect message roles and associate attached images using their numbered markers. "
            "The supplied transcript is the complete context; do not assume other conversations."
        )
        if request["response_format"]["type"] == "json_object":
            instructions += " Return exactly one valid JSON object without Markdown fences."
        # Stateless adapter: never resume a private native thread behind a Chat Completions caller.
        result = self.codex.reply(thread_id=None, instructions=instructions,
            text=json.dumps({"messages": messages}, ensure_ascii=False), images=images, work=work, logs=logs)
        usage = result.usage
        normalized = None
        if "input_tokens" in usage and "output_tokens" in usage:
            normalized = {"prompt_tokens": usage["input_tokens"], "completion_tokens": usage["output_tokens"],
                          "total_tokens": usage["input_tokens"] + usage["output_tokens"]}
        return ChatReply(result.text, normalized, thread_id=result.thread_id)

    def _upstream(self, payload, logs):
        api_key = os.environ.get(self.config.api_key_env)
        if not api_key:
            raise BackendError("Configured API key environment variable is not set", uncertain=False)
        request = Request(self.config.base_url.rstrip("/") + "/chat/completions",
            data=json.dumps(payload, ensure_ascii=False).encode("utf8"),
            headers={"Authorization": "Bearer " + api_key, "Content-Type": "application/json"}, method="POST")
        try:
            with build_opener(NoRedirect()).open(request, timeout=self.config.timeout) as response:
                raw = response.read(8 * 1024 * 1024 + 1)
                if len(raw) > 8 * 1024 * 1024:
                    raise BackendError("Upstream response exceeds 8 MiB", uncertain=False)
        except HTTPError as error:
            # Do not echo upstream error bodies, URLs or credentials to HTTP callers/logs.
            raise BackendError("Upstream model HTTP {}".format(error.code), uncertain=False) from None
        except OSError:
            raise BackendError("Upstream model connection failed or timed out", uncertain=False) from None
        try:
            value = json.loads(raw)
            choices = value["choices"]
            choice = choices[0]
            message, finish = choice["message"], choice["finish_reason"]
            text = message["content"]
            if (len(choices) != 1 or message.get("role") != "assistant" or message.get("tool_calls")
                    or not isinstance(text, str) or not text or finish not in {"stop", "length"}):
                raise ValueError()
            usage = value.get("usage")
            if usage is not None and (not isinstance(usage, dict) or any(
                    type(usage.get(key)) is not int or usage[key] < 0
                    for key in ("prompt_tokens", "completion_tokens", "total_tokens"))):
                raise ValueError()
        except (ValueError, KeyError, TypeError, IndexError):
            raise BackendError("Invalid upstream Chat Completions response", uncertain=False) from None
        (logs / "response.json").write_bytes(raw)
        return ChatReply(text, usage, finish)
