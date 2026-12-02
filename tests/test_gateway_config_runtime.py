from __future__ import annotations

import pytest

from agentflow.agents.gateway import InferenceMessage, InferenceRequest, InferenceResult, StopReason
from agentflow.autonomous_runtime import AutonomousRuntime
from agentflow.capability_router import Capability, CapabilityRouter, CapabilitySession
from agentflow.global_config import GlobalConfig, GlobalConfigError, load_global_config, save_global_config


GATEWAY = {"enabled": True, "provider": "openai_compatible", "model": "test-model",
           "endpoint": "https://example.invalid/v1/chat/completions",
           "api_key_env": "TEST_GATEWAY_KEY", "timeout_seconds": 12}
CLI_GATEWAY = {"enabled": True, "provider": "cli", "adapter": "codex", "timeout_seconds": 12}


def test_global_gateway_config_roundtrips_without_secrets(tmp_path):
    path = tmp_path / "config.toml"
    config = GlobalConfig(inference_gateway=GATEWAY)
    save_global_config(config, path)
    loaded = load_global_config(path)
    assert loaded.inference_gateway == GATEWAY
    assert "TEST_GATEWAY_KEY" in path.read_text(encoding="utf-8")
    assert "api_key =" not in path.read_text(encoding="utf-8")


def test_gateway_configuration_is_validated(tmp_path):
    with pytest.raises(GlobalConfigError, match="api_key_env"):
        save_global_config(GlobalConfig(inference_gateway={**GATEWAY, "api_key_env": "bad-name"}),
                           tmp_path / "bad.toml")


def test_cli_gateway_configuration_needs_no_api_key_and_roundtrips(tmp_path):
    path = tmp_path / "cli.toml"
    config = GlobalConfig(inference_gateway=CLI_GATEWAY)
    save_global_config(config, path)
    assert load_global_config(path).inference_gateway == CLI_GATEWAY
    assert "api_key" not in path.read_text(encoding="utf-8")


def test_cli_gateway_configuration_rejects_api_transport_fields():
    with pytest.raises(GlobalConfigError, match="não aceita endpoint"):
        GlobalConfig(inference_gateway={**CLI_GATEWAY, "endpoint": "https://example.invalid"}).validate()


def test_runtime_dispatches_gateway_only_after_acr_apl_authorization(tmp_path):
    router = CapabilityRouter([Capability("agentflow:inference", "tool", "inference", "test", "gateway",
                                          "available", ("codex",))])
    runtime = AutonomousRuntime(tmp_path, "run-gateway", config=GlobalConfig(inference_gateway=CLI_GATEWAY),
                                capability_router=router,
                                capability_authorization=lambda task, agent, cap: True)

    class Provider:
        def complete(self, request):
            assert request.transport == "cli"
            assert request.cli_adapter_id == "codex"
            assert not request.api_key_env
            assert request.correlation_id == "run-gateway:task-gateway"
            return InferenceResult("answer", StopReason.COMPLETED, model=request.model)

    runtime.inference_provider = Provider()
    seen = []

    def runner(_model, task, _idempotency_key):
        seen.append(task["inference_result"].text)
        return {"ok": True}

    results = runtime.execute_tasks([{"task_id": "task-gateway", "depends_on": [], "payload": {
        "use_inference_gateway": True, "inference_prompt": "hello"}}], runner)
    assert results == {"task-gateway": "completed"}
    assert seen == ["answer"]
    assert any(event["event_type"] == "inference_gateway_completed"
               for event in runtime.events.fetch_events("run-gateway"))


def test_runtime_rejects_gateway_when_apl_authorization_denies(tmp_path):
    router = CapabilityRouter([Capability("agentflow:inference", "tool", "inference", "test", "gateway",
                                          "available", ("codex",))])
    runtime = AutonomousRuntime(tmp_path, "run-denied", config=GlobalConfig(inference_gateway=GATEWAY),
                                capability_router=router,
                                capability_authorization=lambda *_: False)

    class Provider:
        def complete(self, request):
            pytest.fail("provider called without APL authorization")

    runtime.inference_provider = Provider()
    session = CapabilitySession(router, run_id="run-denied", task_id="task-denied", agent_id="codex",
                                allowed_scope=(), event_bus=runtime.events,
                                authorization_check=lambda cap: False)
    assert not session.request("agentflow:inference")
    with pytest.raises(PermissionError):
        session.use("agentflow:inference", lambda: runtime.inference_provider.complete(None))


