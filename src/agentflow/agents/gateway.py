"""Provider-neutral inference contracts and a small OpenAI-compatible HTTP adapter.

This module deliberately does not dispatch tools or integrate with the CLI
agent-selection path. Secrets are resolved only at the HTTP boundary.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import json
import os
import re
import socket
import time
from typing import Callable, Iterator, Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen


class InferenceError(RuntimeError):
    """Base class for normalized inference failures; messages never contain URLs or headers."""

    code = "inference_error"


class ConfigurationError(InferenceError):
    code = "configuration_error"


class AuthenticationError(InferenceError):
    code = "authentication_error"


class RateLimitError(InferenceError):
    code = "rate_limited"


class ProviderUnavailableError(InferenceError):
    code = "provider_unavailable"


class ProviderProtocolError(InferenceError):
    code = "provider_protocol_error"


class InferenceTimeout(InferenceError):
    code = "timeout"


class InferenceCancelled(InferenceError):
    code = "cancelled"


class InferenceOutcomeUnknown(InferenceError):
    code = "outcome_unknown"


class StreamTruncated(ProviderProtocolError):
    code = "stream_truncated"


class StopReason(str, Enum):
    COMPLETED = "completed"
    TOOL_CALLS = "tool_calls"
    LENGTH = "length"
    FILTERED = "filtered"
    UNKNOWN = "unknown"


class EventKind(str, Enum):
    TEXT = "text"
    TOOL_CALL = "tool_call"
    COMPLETED = "completed"


@dataclass(frozen=True)
class InferenceMessage:
    role: str
    content: str
    tool_call_id: str = ""
    tool_calls: tuple[dict, ...] = ()

    def __post_init__(self):
        if self.role not in {"system", "user", "assistant", "developer", "tool"}:
            raise ConfigurationError("unsupported message role")
        if type(self.content) is not str:
            raise ConfigurationError("message content must be text")
        if self.role == "tool" and not self.tool_call_id:
            raise ConfigurationError("tool result requires a call id")
        if self.role != "assistant" and self.tool_calls:
            raise ConfigurationError("only assistant messages may contain tool calls")


@dataclass(frozen=True)
class ToolProposal:
    call_id: str
    name: str
    arguments_json: str

    def __post_init__(self):
        if not self.call_id or not self.name:
            raise ProviderProtocolError("tool call identity is missing")
        try:
            args = json.loads(self.arguments_json)
        except (TypeError, json.JSONDecodeError) as exc:
            raise ProviderProtocolError("tool call arguments are invalid JSON") from exc
        if type(args) is not dict:
            raise ProviderProtocolError("tool call arguments must be an object")


@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int | None = None
    output_tokens: int | None = None
    total_tokens: int | None = None
    unit: str = "tokens"
    provenance: str = "provider"
    cached_input_tokens: int | None = None
    cache_write_input_tokens: int | None = None

    def __post_init__(self):
        for value in (self.input_tokens, self.output_tokens, self.total_tokens,
                      self.cached_input_tokens, self.cache_write_input_tokens):
            if value is not None and (type(value) is not int or value < 0):
                raise ProviderProtocolError("provider usage count is invalid")


@dataclass(frozen=True)
class InferenceRequest:
    messages: tuple[InferenceMessage, ...]
    model: str = ""
    endpoint: str = ""
    api_key_env: str = ""
    timeout_seconds: float = 60
    stream: bool = False
    options: tuple[tuple[str, object], ...] = ()
    tools: tuple[dict, ...] = ()
    correlation_id: str = ""
    transport: str = "api"
    cli_adapter_id: str = ""

    def __post_init__(self):
        if not self.messages:
            raise ConfigurationError("messages are required")
        if self.transport not in {"api", "cli"}:
            raise ConfigurationError("unsupported inference transport")
        if self.transport == "api":
            if not self.model:
                raise ConfigurationError("model is required for API transport")
            if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", self.api_key_env):
                raise ConfigurationError("credential environment variable name is invalid")
            parts = urlsplit(self.endpoint)
            if parts.scheme not in {"http", "https"} or not parts.netloc or parts.username or parts.password:
                raise ConfigurationError("endpoint must be an HTTP(S) URL without userinfo")
            if parts.query or parts.fragment:
                raise ConfigurationError("endpoint query and fragment are unsupported")
        elif (self.cli_adapter_id not in {"codex", "antigravity"} or self.endpoint or self.api_key_env
              or self.tools):
            raise ConfigurationError("CLI inference requires a supported adapter and no API credentials/tools")
        if type(self.timeout_seconds) not in (int, float) or self.timeout_seconds <= 0:
            raise ConfigurationError("timeout must be positive")
        if len({key for key, _ in self.options}) != len(self.options):
            raise ConfigurationError("duplicate request option")


@dataclass(frozen=True)
class InferenceEvent:
    kind: EventKind
    text: str = ""
    tool_call: ToolProposal | None = None
    stop_reason: StopReason | None = None
    usage: TokenUsage | None = None


@dataclass(frozen=True)
class InferenceResult:
    text: str
    stop_reason: StopReason
    usage: TokenUsage | None = None
    tool_calls: tuple[ToolProposal, ...] = ()
    provider_id: str = "openai_compatible"
    model: str = ""


class CancellationToken(Protocol):
    def is_cancelled(self) -> bool: ...


class InferenceProvider(Protocol):
    def complete(self, request: InferenceRequest, *, cancel: CancellationToken | None = None) -> InferenceResult: ...
    def stream(self, request: InferenceRequest, *, cancel: CancellationToken | None = None) -> Iterator[InferenceEvent]: ...


@dataclass
class _FlagCancellation:
    flag: Callable[[], bool]

    def is_cancelled(self) -> bool:
        return bool(self.flag())


def _usage(value) -> TokenUsage | None:
    if value is None:
        return None
    if type(value) is not dict:
        raise ProviderProtocolError("provider usage is invalid")
    prompt = value.get("prompt_tokens")
    completion = value.get("completion_tokens")
    details = value.get("prompt_tokens_details") or value.get("input_tokens_details") or {}
    cached = (details.get("cached_tokens") if type(details) is dict else None)
    cache_write = value.get("cache_write_input_tokens")
    if type(cache_write) is not int:
        cache_write = None
    return TokenUsage(prompt, completion, value.get("total_tokens"),
                      cached_input_tokens=cached, cache_write_input_tokens=cache_write)


def _stop(value) -> StopReason:
    return {"stop": StopReason.COMPLETED, "tool_calls": StopReason.TOOL_CALLS,
            "length": StopReason.LENGTH, "content_filter": StopReason.FILTERED}.get(value, StopReason.UNKNOWN)


def _tool_calls(items) -> tuple[ToolProposal, ...]:
    proposals = []
    for item in items or ():
        function = item.get("function") or {}
        raw_args = function.get("arguments", "{}")
        if not isinstance(raw_args, str):
            raw_args = json.dumps(raw_args, separators=(",", ":"))
        proposals.append(ToolProposal(str(item.get("id", "")), str(function.get("name", "")), raw_args))
    return tuple(proposals)


class OpenAICompatibleProvider:
    """OpenAI Chat Completions-compatible provider using urllib only."""

    provider_id = "openai_compatible"
    capabilities = frozenset({"chat", "streaming", "usage", "tool_calls"})

    def __init__(self, *, opener=urlopen, model: str = "", endpoint: str = "",
                 api_key_env: str = "", timeout_seconds: float = 60):
        self._opener = opener
        self.model = model
        self.endpoint = endpoint
        self.api_key_env = api_key_env
        self.timeout_seconds = timeout_seconds

    def _payload(self, request: InferenceRequest, stream: bool) -> dict:
        payload = {"model": request.model,
                   "messages": [{"role": m.role, "content": m.content,
                                 **({"tool_call_id": m.tool_call_id} if m.tool_call_id else {}),
                                 **({"tool_calls": list(m.tool_calls)} if m.tool_calls else {})}
                                for m in request.messages],
                   "stream": stream}
        payload.update(dict(request.options))
        if request.tools:
            payload["tools"] = list(request.tools)
        if stream:
            payload["stream_options"] = {"include_usage": True}
        return payload

    def _open(self, request: InferenceRequest, stream: bool):
        token = os.environ.get(request.api_key_env)
        if not token:
            raise AuthenticationError("configured credential environment variable is missing")
        body = json.dumps(self._payload(request, stream), separators=(",", ":")).encode("utf-8")
        http_request = Request(request.endpoint, data=body, method="POST", headers={
            "Authorization": "Bearer " + token,
            "Content-Type": "application/json",
            "Accept": "text/event-stream" if stream else "application/json",
        })
        try:
            return self._opener(http_request, timeout=request.timeout_seconds)
        except HTTPError as exc:
            if exc.code in (401, 403):
                raise AuthenticationError("provider rejected credentials") from None
            if exc.code == 429:
                raise RateLimitError("provider rate limit") from None
            if exc.code >= 500:
                raise ProviderUnavailableError("provider unavailable") from None
            raise ProviderProtocolError("provider rejected request") from None
        except (TimeoutError, socket.timeout) as exc:
            raise InferenceTimeout("provider request timed out") from None
        except URLError as exc:
            if isinstance(exc.reason, (TimeoutError, socket.timeout)):
                raise InferenceTimeout("provider request timed out") from None
            raise ProviderUnavailableError("provider connection failed") from None

    def complete(self, request: InferenceRequest, *, cancel: CancellationToken | None = None) -> InferenceResult:
        if request.stream:
            raise ConfigurationError("complete requires stream=False")
        if cancel and cancel.is_cancelled():
            raise InferenceCancelled("inference cancelled before submission")
        response = self._open(request, False)
        try:
            try:
                data = json.loads(response.read().decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                raise ProviderProtocolError("provider returned invalid JSON") from exc
        finally:
            response.close()
        try:
            choice = data["choices"][0]
            message = choice["message"]
            text = message.get("content") or ""
            calls = _tool_calls(message.get("tool_calls", ()))
            reason = _stop(choice.get("finish_reason"))
            usage = _usage(data.get("usage"))
        except (KeyError, IndexError, TypeError, AttributeError) as exc:
            raise ProviderProtocolError("provider response shape is invalid") from exc
        return InferenceResult(text, reason, usage, calls, self.provider_id, request.model)

    def stream(self, request: InferenceRequest, *, cancel: CancellationToken | None = None) -> Iterator[InferenceEvent]:
        if not request.stream:
            raise ConfigurationError("stream requires stream=True")
        if cancel and cancel.is_cancelled():
            raise InferenceCancelled("inference cancelled before submission")
        response = self._open(request, True)
        terminal = False
        text_parts: list[str] = []
        tool_parts: dict[int, dict] = {}
        stop_reason = StopReason.UNKNOWN
        usage = None
        deadline = time.monotonic() + request.timeout_seconds
        try:
            while True:
                if cancel and cancel.is_cancelled():
                    raise InferenceOutcomeUnknown("stream cancelled after submission; outcome unknown")
                if time.monotonic() >= deadline:
                    raise InferenceOutcomeUnknown("stream timed out after submission; outcome unknown")
                line = response.readline()
                if not line:
                    break
                if not line.startswith(b"data:"):
                    continue
                raw = line[5:].strip()
                if raw == b"[DONE]":
                    terminal = True
                    break
                try:
                    data = json.loads(raw)
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    raise ProviderProtocolError("provider stream event is invalid JSON") from exc
                usage = _usage(data.get("usage")) or usage
                for choice in data.get("choices", ()):
                    delta = choice.get("delta") or {}
                    fragment = delta.get("content") or ""
                    if fragment:
                        text_parts.append(fragment)
                        yield InferenceEvent(EventKind.TEXT, text=fragment)
                    for call in delta.get("tool_calls", ()):
                        index = call.get("index", 0)
                        state = tool_parts.setdefault(index, {"id": "", "name": "", "arguments": ""})
                        state["id"] += call.get("id", "")
                        function = call.get("function") or {}
                        state["name"] += function.get("name", "")
                        state["arguments"] += function.get("arguments", "")
                    if choice.get("finish_reason") is not None:
                        stop_reason = _stop(choice["finish_reason"])
            if not terminal:
                raise StreamTruncated("provider stream ended without [DONE]")
            for index in sorted(tool_parts):
                state = tool_parts[index]
                proposal = ToolProposal(state["id"], state["name"], state["arguments"] or "{}")
                yield InferenceEvent(EventKind.TOOL_CALL, tool_call=proposal)
            yield InferenceEvent(EventKind.COMPLETED, stop_reason=stop_reason, usage=usage)
        finally:
            response.close()


__all__ = ["AuthenticationError", "CancellationToken", "ConfigurationError", "EventKind",
           "InferenceCancelled", "InferenceError", "InferenceEvent", "InferenceMessage",
           "InferenceOutcomeUnknown", "InferenceProvider", "InferenceRequest", "InferenceResult",
           "InferenceTimeout", "OpenAICompatibleProvider", "ProviderProtocolError",
           "ProviderUnavailableError", "RateLimitError", "StopReason", "StreamTruncated",
           "TokenUsage", "ToolProposal"]
