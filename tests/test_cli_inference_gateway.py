from pathlib import Path

import pytest

from agentflow.agents.cli_gateway import CLIInferenceProvider
from agentflow.agents.contracts import AgentResult, ProcessResult, ProcessSpec
from agentflow.agents.gateway import (ConfigurationError, InferenceMessage, InferenceRequest,
                                      ProviderProtocolError)


class _Adapter:
    def prepare(self, request):
        assert request.session_mode == "inference_only"
        return ProcessSpec(Path("cli"), (), request.workspace, request.instruction, (),
                           "codex", "test", "unknown", "never")

    def interpret(self, _result):
        return AgentResult("process_succeeded", "ok", effective_model_id="observed-model")


class _Runtime:
    def run(self, _spec, _attempt_id, _policy, _on_started, _cancel):
        out = self.stdout_path
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text('{"type":"item.completed","item":{"type":"agent_message","text":"answer"}}\n',
                       encoding="utf-8")
        return ProcessResult("process_succeeded", 0, out, out.with_name("stderr.log"),
                             "", "", 0, 0, "completed")

    def __init__(self, path):
        self.stdout_path = path


def _request(**kwargs):
    return InferenceRequest((InferenceMessage("user", "hello"),), transport="cli",
                            cli_adapter_id="codex", correlation_id="run:task", **kwargs)


def test_cli_gateway_uses_inference_only_adapter_and_local_runtime(tmp_path):
    provider = CLIInferenceProvider({"codex": _Adapter()}, _Runtime(tmp_path / "out" / "stdout.log"),
                                    tmp_path / "logs")
    result = provider.complete(_request())
    assert result.text == "answer"
    assert result.provider_id == "cli:codex"
    assert result.model == "observed-model"


@pytest.mark.parametrize("kwargs", [{"tools": ({"name": "write"},)}, {"stream": True},
                                      {"options": (("model", "other"),)}])
def test_cli_gateway_does_not_promote_agent_tools_to_inference(kwargs, tmp_path):
    provider = CLIInferenceProvider({"codex": _Adapter()}, _Runtime(tmp_path / "out" / "stdout.log"),
                                    tmp_path / "logs")
    with pytest.raises(ConfigurationError):
        provider.complete(_request(**kwargs))


def test_cli_gateway_rejects_tool_activity_reported_by_adapter(tmp_path):
    path = tmp_path / "out" / "stdout.log"

    class ToolRuntime(_Runtime):
        def run(self, *_args):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text('{"type":"item.completed","item":{"type":"command_execution"}}\n',
                            encoding="utf-8")
            return ProcessResult("process_succeeded", 0, path, path.with_name("stderr.log"),
                                 "", "", 0, 0, "completed")

    provider = CLIInferenceProvider({"codex": _Adapter()}, ToolRuntime(path), tmp_path / "logs")
    with pytest.raises(ProviderProtocolError, match="tool activity"):
        provider.complete(_request())
