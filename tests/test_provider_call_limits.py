"""Guardrails proving provider tests stay synthetic unless credentials exist."""

import json
import os
from urllib.error import HTTPError

import pytest

from agentflow.agents.gateway import AuthenticationError, InferenceMessage, InferenceRequest, OpenAICompatibleProvider


KEY_NAME = "AGENTFLOW_TEST_GATEWAY_KEY"
SENTINEL = "test-only-secret-value"


def _request():
    return InferenceRequest(
        (InferenceMessage("user", "synthetic test"),),
        "synthetic-model",
        "https://example.invalid/v1/chat/completions",
        KEY_NAME,
    )


def test_provider_contract_uses_fake_transport_and_never_prints_secret(monkeypatch, capsys):
    monkeypatch.setenv(KEY_NAME, SENTINEL)

    class Response:
        def read(self):
            return json.dumps({"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}).encode()
        def close(self):
            pass

    provider = OpenAICompatibleProvider(opener=lambda *_args, **_kwargs: Response())
    assert provider.complete(_request()).text == "ok"
    assert SENTINEL not in capsys.readouterr().out
    assert SENTINEL not in repr(_request())


def test_provider_does_not_contact_transport_without_api_key(monkeypatch):
    monkeypatch.delenv(KEY_NAME, raising=False)
    calls = []
    provider = OpenAICompatibleProvider(opener=lambda *args, **kwargs: calls.append((args, kwargs)))

    with pytest.raises(AuthenticationError):
        provider.complete(_request())
    assert calls == []


def test_api_key_presence_is_checked_without_reading_or_printing_value(capsys):
    # Only presence is observed; the environment value is never fetched or emitted.
    present = KEY_NAME in os.environ
    print(f"{KEY_NAME}_PRESENT={present}")
    captured = capsys.readouterr().out
    assert f"{KEY_NAME}_PRESENT=" in captured
    assert SENTINEL not in captured


def test_provider_http_error_redacts_sensitive_message(monkeypatch):
    monkeypatch.setenv(KEY_NAME, SENTINEL)

    def reject(*_args, **_kwargs):
        raise HTTPError("https://example.invalid", 401, SENTINEL, {}, None)

    with pytest.raises(AuthenticationError) as error:
        OpenAICompatibleProvider(opener=reject).complete(_request())
    assert SENTINEL not in str(error.value)
