from __future__ import annotations

import json

import pytest

from agentflow.compact_protocol import (ACPMessage, ContextReference, _digest,
                                        decode_message, encode_message, resolve_context_reference)
from agentflow.shared_context import SharedContextRegistry


def test_deterministic_roundtrip_and_full_fallback():
    message = ACPMessage(1, "task", "run", "task", "op", "grant-ref", ("evidence-ref",),
                         (), {"instruction": "build"})
    compact = encode_message(message)
    assert compact == encode_message(message)
    assert decode_message(compact) == message
    full = encode_message(message, peer_versions=())
    assert json.loads(full)["mode"] == "full"
    assert decode_message(full) == message
    unknown = ACPMessage(1, "future_kind", "run", "task", "op", "grant-ref", (), (), {})
    assert json.loads(encode_message(unknown))["mode"] == "full"
    assert decode_message(encode_message(unknown)) == unknown


def test_integrity_and_invalid_message_fail_closed():
    message = ACPMessage(1, "result", "run", "task", "op", "grant", (), (), {"ok": True})
    encoded = json.loads(encode_message(message))
    if encoded.get("m") == "c":
        encoded["p"] = {"ok": False}
    else:
        encoded["message"]["payload"] = {"ok": False}
    with pytest.raises(ValueError):
        decode_message(json.dumps(encoded).encode())
    with pytest.raises(ValueError):
        decode_message(b"not-json")


def test_context_reference_scope_and_digest(tmp_path):
    registry = SharedContextRegistry(tmp_path / "state.sqlite3", "project", "run")
    value = {"step": 1}
    version = registry.put_delta("plan", value)
    ref = ContextReference("project", "run", version, _digest(value))
    assert resolve_context_reference(registry, ref) == value
    with pytest.raises(PermissionError):
        resolve_context_reference(registry, ContextReference("other", "run", version, _digest(value)))
    with pytest.raises(ValueError):
        resolve_context_reference(registry, ContextReference("project", "run", version, "sha256:bad"))
