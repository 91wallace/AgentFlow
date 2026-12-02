from __future__ import annotations

from agentflow.agents.antigravity import AntigravityAdapter
from agentflow.agents.claude_code import ClaudeCodeAdapter
from agentflow.agents.codex import CodexAdapter
from agentflow.agents.opencode import OpenCodeAdapter
from agentflow.global_config import GlobalConfig
from agentflow.subagent_dispatcher import SubagentDispatcher


def test_gateway_is_opt_in_and_existing_cli_adapter_exports_remain():
    assert all(adapter is not None for adapter in
               (CodexAdapter, AntigravityAdapter, OpenCodeAdapter, ClaudeCodeAdapter))
    dispatcher = SubagentDispatcher(GlobalConfig())
    assert dispatcher.create_inference_provider() is None


def test_gateway_factory_uses_existing_provider_contract():
    dispatcher = SubagentDispatcher(GlobalConfig(inference_gateway={
        "enabled": True, "provider": "openai_compatible", "model": "m",
        "endpoint": "https://example.invalid/v1/chat/completions", "api_key_env": "GW_KEY",
    }))
    assert dispatcher.create_inference_provider().provider_id == "openai_compatible"
