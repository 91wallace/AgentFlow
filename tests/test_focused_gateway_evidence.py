"""Focused synthetic evidence for gateway configuration and integration."""

import json

import pytest

from agentflow.agents.gateway import InferenceMessage, InferenceRequest, InferenceResult, StopReason
from agentflow.autonomous_runtime import AutonomousRuntime
from agentflow.capability_router import Capability, CapabilityRouter, CapabilitySession
from agentflow.global_config import GlobalConfig, GlobalConfigError, load_global_config, save_global_config
from agentflow.subagent_dispatcher import SubagentDispatcher


GATEWAY = {
    "enabled": True,
    "provider": "openai_compatible",
    "model": "synthetic-model",
    "endpoint": "https://example.invalid/v1/chat/completions",
    "api_key_env": "AGENTFLOW_TEST_GATEWAY_KEY",
    "timeout_seconds": 9,
}


def _session(runtime, *, authorized):
    router = CapabilityRouter([Capability(
        "agentflow:inference", "tool", "inference", "test", "gateway", "available", ("codex",)
    )])
    return CapabilitySession(
        router,
        run_id=runtime.run_id,
        task_id="gateway-task",
        agent_id="codex",
        allowed_scope=(),
        event_bus=runtime.events,
        authorization_check=lambda _capability: authorized,
    )


def test_gateway_global_config_and_dispatcher_factory_roundtrip_without_secret(tmp_path):
    config_path = tmp_path / "config.toml"
    save_global_config(GlobalConfig(inference_gateway=GATEWAY), config_path)
    loaded = load_global_config(config_path)

    assert loaded.inference_gateway == GATEWAY
    serialized = config_path.read_text(encoding="utf-8")
    assert "AGENTFLOW_TEST_GATEWAY_KEY" in serialized
    assert "api_key =" not in serialized
    assert SubagentDispatcher(loaded).create_inference_provider().provider_id == "openai_compatible"


def test_gateway_rejects_invalid_configuration_and_keeps_disabled_opt_in():
    with pytest.raises(GlobalConfigError):
        GlobalConfig(inference_gateway={**GATEWAY, "api_key_env": "invalid-name"}).validate()
    assert SubagentDispatcher(GlobalConfig(inference_gateway={"enabled": False})).create_inference_provider() is None


def test_runtime_gateway_requires_authorization_and_preserves_request_correlation(tmp_path):
    runtime = AutonomousRuntime(
        tmp_path, "gateway-evidence", config=GlobalConfig(inference_gateway=GATEWAY),
        capability_authorization=lambda *_: True,
    )

    class Provider:
        def complete(self, request):
            assert request.correlation_id == "gateway-evidence:gateway-task"
            return InferenceResult("synthetic response", StopReason.COMPLETED, model=request.model)

    runtime.inference_provider = Provider()
    session = _session(runtime, authorized=True)
    assert session.request("agentflow:inference")
    request = InferenceRequest(
        (InferenceMessage("user", "synthetic prompt"),), GATEWAY["model"], GATEWAY["endpoint"],
        GATEWAY["api_key_env"], correlation_id="gateway-evidence:gateway-task",
    )
    assert session.use("agentflow:inference", lambda: runtime.inference_provider.complete(request)).text == "synthetic response"


def test_runtime_denial_prevents_provider_call(tmp_path):
    runtime = AutonomousRuntime(
        tmp_path, "gateway-denied", config=GlobalConfig(inference_gateway=GATEWAY),
        capability_authorization=lambda *_: False,
    )

    class Provider:
        def complete(self, _request):
            pytest.fail("provider called without authorization")

    runtime.inference_provider = Provider()
    session = _session(runtime, authorized=False)
    assert not session.request("agentflow:inference")
    with pytest.raises(PermissionError):
        session.use("agentflow:inference", lambda: runtime.inference_provider.complete(None))


def test_tool_call_results_remain_structured_proposals():
    from agentflow.agents.gateway import ToolProposal

    proposal = ToolProposal("call-1", "lookup", json.dumps({"query": "x"}))
    result = InferenceResult("", StopReason.TOOL_CALLS, tool_calls=(proposal,))
    assert result.tool_calls == (proposal,)
