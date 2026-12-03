"""Synthetic contract tests; no real provider or network calls are made."""

import json

import pytest

from agentflow.agents.gateway import (
    AuthenticationError, ConfigurationError, EventKind, InferenceCancelled,
    InferenceMessage, InferenceOutcomeUnknown, InferenceRequest,
    OpenAICompatibleProvider, ProviderProtocolError, RateLimitError,
    StopReason, StreamTruncated, TokenUsage,
)


class Response:
    def __init__(self, body):
        self.lines = iter(body.splitlines(keepends=True))
        self.closed = False

    def read(self):
        return "".join(self.lines).encode()

    def readline(self):
        return next(self.lines, "").encode()

    def close(self):
        self.closed = True


def request(**kwargs):
    args = {"messages": (InferenceMessage("user", "hi"),), "model": "model-x",
            "endpoint": "https://example.invalid/v1/chat/completions", "api_key_env": "GW_TEST_KEY"}
    args.update(kwargs)
    return InferenceRequest(**args)


def test_complete_translates_usage_and_structured_tool_calls_without_execution(monkeypatch):
    monkeypatch.setenv("GW_TEST_KEY", "do-not-leak")
    body = {"choices": [{"message": {"content": "", "tool_calls": [
        {"id": "call-1", "function": {"name": "lookup", "arguments": '{"q":"x"}'}}]},
        "finish_reason": "tool_calls"}], "usage": {"prompt_tokens": 4, "completion_tokens": 2}}
    response = Response(json.dumps(body))
    seen = {}

    def opener(http_request, timeout):
        seen["request"] = http_request
        seen["timeout"] = timeout
        return response

    result = OpenAICompatibleProvider(opener=opener).complete(request(tools=({"type": "function"},)))
    assert result.stop_reason is StopReason.TOOL_CALLS
    assert result.usage == TokenUsage(4, 2, None)
    assert result.tool_calls[0].name == "lookup"
    assert result.tool_calls[0].arguments_json == '{"q":"x"}'
    assert "do-not-leak" not in repr(result)
    assert json.loads(seen["request"].data)["tools"] == [{"type": "function"}]
    assert seen["request"].get_header("Authorization") == "Bearer do-not-leak"
    assert seen["timeout"] == 60
    assert response.closed


def test_credential_is_environment_only_and_missing_secret_is_safe(monkeypatch):
    monkeypatch.delenv("GW_TEST_KEY", raising=False)
    config = request()
    assert "do-not-leak" not in repr(config)
    with pytest.raises(AuthenticationError, match="credential environment variable") as error:
        OpenAICompatibleProvider().complete(config)
    assert "GW_TEST_KEY" not in str(error.value)


@pytest.mark.parametrize("endpoint", ["https://user:secret@example.invalid/x", "file:///tmp/x", "https://x/y?key=z"])
def test_endpoint_rejects_userinfo_non_http_and_query(endpoint):
    with pytest.raises(ConfigurationError):
        request(endpoint=endpoint)


def test_complete_maps_http_auth_and_rate_limit(monkeypatch):
    from urllib.error import HTTPError

    monkeypatch.setenv("GW_TEST_KEY", "secret")
    for status, expected in ((401, AuthenticationError), (429, RateLimitError)):
        def opener(*args, _status=status, **kwargs):
            raise HTTPError("https://example.invalid", _status, "secret message", {}, None)
        with pytest.raises(expected) as error:
            OpenAICompatibleProvider(opener=opener).complete(request())
        assert "secret" not in str(error.value)


def test_usage_reports_cached_tokens_only_from_explicit_provider_usage(monkeypatch):
    monkeypatch.setenv("GW_TEST_KEY", "secret")
    body = json.dumps({"choices": [{"message": {"content": "done"},
                                    "finish_reason": "stop"}],
                       "usage": {"prompt_tokens": 100, "completion_tokens": 10,
                                 "total_tokens": 110,
                                 "prompt_tokens_details": {"cached_tokens": 64}}})
    result = OpenAICompatibleProvider(opener=lambda *a, **k: Response(body)).complete(request())
    assert result.usage.input_tokens == 100
    assert result.usage.cached_input_tokens == 64
    assert result.usage.output_tokens == 10

    uncached = OpenAICompatibleProvider(opener=lambda *a, **k: Response(json.dumps({
        "choices": [{"message": {"content": "done"}, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 100, "completion_tokens": 10}}))).complete(request())
    assert uncached.usage.cached_input_tokens is None


def test_complete_maps_timeout_and_invalid_payload(monkeypatch):
    monkeypatch.setenv("GW_TEST_KEY", "secret")
    with pytest.raises(Exception) as timeout:
        OpenAICompatibleProvider(opener=lambda *a, **k: (_ for _ in ()).throw(TimeoutError())).complete(request())
    assert timeout.value.code == "timeout"
    with pytest.raises(ProviderProtocolError):
        OpenAICompatibleProvider(opener=lambda *a, **k: Response("not-json")).complete(request())


def test_stream_preserves_order_reports_usage_terminal_and_tool_proposal(monkeypatch):
    monkeypatch.setenv("GW_TEST_KEY", "secret")
    frames = [
        {"choices": [{"delta": {"content": "A"}, "finish_reason": None}]},
        {"choices": [{"delta": {"content": "B", "tool_calls": [
            {"index": 0, "id": "call-", "function": {"name": "look", "arguments": "{\"x\":"}}]},
            "finish_reason": None}]},
        {"choices": [{"delta": {"tool_calls": [
            {"index": 0, "id": "1", "function": {"name": "up", "arguments": "1}"}}]},
            "finish_reason": "tool_calls"}], "usage": {"prompt_tokens": 3}},
    ]
    body = "".join("data: " + json.dumps(frame) + "\n\n" for frame in frames) + "data: [DONE]\n\n"
    events = list(OpenAICompatibleProvider(opener=lambda *a, **k: Response(body)).stream(request(stream=True)))
    assert [event.text for event in events if event.kind is EventKind.TEXT] == ["A", "B"]
    proposals = [event.tool_call for event in events if event.kind is EventKind.TOOL_CALL]
    assert proposals[0].call_id == "call-1" and proposals[0].name == "lookup"
    assert proposals[0].arguments_json == '{"x":1}'
    assert events[-1].kind is EventKind.COMPLETED
    assert events[-1].stop_reason is StopReason.TOOL_CALLS


def test_stream_truncation_and_cancellation_are_not_success(monkeypatch):
    monkeypatch.setenv("GW_TEST_KEY", "secret")
    body = 'data: {"choices":[{"delta":{"content":"partial"}}]}\n\n'
    with pytest.raises(StreamTruncated):
        list(OpenAICompatibleProvider(opener=lambda *a, **k: Response(body)).stream(request(stream=True)))

    class Cancel:
        def is_cancelled(self):
            return True

    with pytest.raises(InferenceCancelled):
        list(OpenAICompatibleProvider().stream(request(stream=True), cancel=Cancel()))

    class AfterFirstRead(Response):
        def readline(self):
            self.calls = getattr(self, "calls", 0) + 1
            if self.calls == 1:
                return b'data: {"choices":[]}\n'
            return super().readline()

    class MidCancel:
        def __init__(self): self.calls = 0
        def is_cancelled(self):
            self.calls += 1
            return self.calls > 1

    with pytest.raises(InferenceOutcomeUnknown):
        list(OpenAICompatibleProvider(opener=lambda *a, **k: AfterFirstRead("data: [DONE]\n")).stream(
            request(stream=True), cancel=MidCancel()))

