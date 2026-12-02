"""Inference-only bridge to installed native CLI adapters via LocalRuntime."""

from __future__ import annotations

from hashlib import sha256
import json
import tempfile
from pathlib import Path
from typing import Callable
from uuid import uuid4

from .contracts import ExecutionPolicy, ExecutionRequest
from .factory import final_message
from .gateway import (ConfigurationError, InferenceCancelled, InferenceRequest,
                      InferenceResult, InferenceTimeout, ProviderProtocolError, StopReason)


class _Cancellation:
    def __init__(self, callback: Callable[[], bool] | None):
        self.callback = callback

    def is_set(self) -> bool:
        return bool(self.callback and self.callback())


class CLIInferenceProvider:
    """Run text inference with native CLI auth; tool-capable execution is not exposed."""

    def __init__(self, adapters: dict[str, object], runtime, log_directory: Path):
        self.adapters = dict(adapters)
        self.runtime = runtime
        self.log_directory = Path(log_directory)

    def complete(self, request: InferenceRequest, *, cancel=None) -> InferenceResult:
        if request.transport != "cli":
            raise ConfigurationError("CLIInferenceProvider only accepts CLI requests")
        if request.tools or request.stream or request.options:
            raise ConfigurationError("CLI inference supports text completion only; tools, streaming and options are unavailable")
        if cancel and cancel.is_cancelled():
            raise InferenceCancelled("inference cancelled before submission")
        adapter = self.adapters.get(request.cli_adapter_id)
        if adapter is None:
            raise ConfigurationError("configured CLI adapter is unavailable")
        correlation = request.correlation_id or uuid4().hex
        attempt_id = "gateway-" + sha256(correlation.encode("utf-8")).hexdigest()[:32]
        prompt = "\n\n".join(f"[{message.role}]\n{message.content}" for message in request.messages)
        prompt_digest = sha256(prompt.encode("utf-8")).hexdigest()
        with tempfile.TemporaryDirectory(prefix="agentflow-gateway-cli-") as workspace_name:
            workspace = Path(workspace_name)
            (workspace / ".git").mkdir()
            execution_request = ExecutionRequest(
                project_id="agentflow-model-gateway", task_id=attempt_id,
                definition_revision=1, definition_digest="sha256:" + prompt_digest,
                operation_id=attempt_id, workspace=workspace, instruction=prompt,
                policy=ExecutionPolicy(timeout_seconds=max(1, min(7200, int(request.timeout_seconds))),
                                       approval="never" if request.cli_adapter_id == "codex" else None),
                session_mode="inference_only")
            try:
                spec = adapter.prepare(execution_request)
            except Exception as exc:
                raise ProviderProtocolError("native CLI rejected inference request") from exc
            process_result = self.runtime.run(spec, attempt_id, execution_request.policy,
                                              lambda _identity: None, _Cancellation(
                                                  cancel.is_cancelled if cancel else None))
            if process_result.status == "timed_out":
                raise InferenceTimeout("native CLI inference timed out")
            if process_result.status != "process_succeeded":
                raise ProviderProtocolError("native CLI inference did not complete")
            try:
                interpreted = adapter.interpret(process_result)
                if interpreted.process_status != "process_succeeded":
                    raise ProviderProtocolError("native CLI reported an unsuccessful turn")
                self._reject_tool_activity(request.cli_adapter_id, process_result.stdout_path)
                text = final_message(process_result.stdout_path, request.cli_adapter_id)
            except ProviderProtocolError:
                raise
            except Exception as exc:
                raise ProviderProtocolError("native CLI returned an invalid inference result") from exc
            if cancel and cancel.is_cancelled():
                raise InferenceCancelled("native CLI finished after cancellation")
            model = interpreted.effective_model_id
            if not model or model == "unknown":
                model = request.model or "native-default"
            return InferenceResult(text, StopReason.COMPLETED, provider_id="cli:" + request.cli_adapter_id,
                                   model=model)

    def stream(self, request: InferenceRequest, *, cancel=None):
        raise ConfigurationError("configured CLI adapter does not expose streaming through this gateway")

    @staticmethod
    def _reject_tool_activity(adapter_id: str, output_path: Path) -> None:
        try:
            events = [json.loads(line) for line in output_path.read_text(encoding="utf-8").splitlines()
                      if line.strip()]
        except (OSError, ValueError) as exc:
            raise ProviderProtocolError("native CLI event stream is invalid") from exc
        if adapter_id == "codex":
            for event in events:
                item = event.get("item", {}) if isinstance(event, dict) else {}
                if isinstance(item, dict) and item.get("type") in {
                        "command_execution", "file_change", "mcp_tool_call", "web_search"}:
                    raise ProviderProtocolError("tool activity is not part of CLI inference")
        elif any(isinstance(event, dict) and event.get("event") in {
                "tool_use", "tool_result", "tool_call", "tool_start"} for event in events):
            raise ProviderProtocolError("tool activity is not part of CLI inference")
