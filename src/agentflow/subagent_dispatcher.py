"""Specialized subagent dispatcher connected to GlobalConfig.subagents."""

from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Callable

from .global_config import GlobalConfig, RoleModelConfig, SUBAGENT_ROLES, load_global_config


@dataclass
class SubagentDispatchRecord:
    task_id: str
    role: str
    agent: str
    provider: str
    model: str
    supported: bool
    result: Any = None
    isolation_status: str = "unverified"
    session_identity_sha256: str = ""


class SubagentDispatcher:
    """Resolves and dispatches tasks to configured specialized subagents."""

    def __init__(self, config: GlobalConfig | None = None) -> None:
        self.config = config or load_global_config()
        self.records: list[SubagentDispatchRecord] = []

    def resolve_role(self, role: str) -> RoleModelConfig:
        if self.config is not None:
            if role == "adversarial":
                return self.config.adversarial
            if role in self.config.subagents:
                return self.config.subagents[role]
            return self.config.worker_default
        return RoleModelConfig(agent="codex")

    def create_inference_provider(self, *, root=None):
        """Build the explicitly configured model gateway at the composition edge."""
        if self.config is None or not self.config.inference_gateway:
            return None
        gateway = self.config.inference_gateway
        if not gateway.get("enabled", True):
            return None
        if gateway.get("provider") == "cli":
            from pathlib import Path
            from .agents.cli_gateway import CLIInferenceProvider
            from .agents.factory import create_registry
            from .runtime.local import LocalRuntime
            adapter_id = gateway["adapter"]
            adapter = create_registry().resolve(adapter_id)
            log_directory = Path(root or Path.cwd()) / ".agentflow" / "runs" / "model-gateway-cli"
            return CLIInferenceProvider({adapter_id: adapter}, LocalRuntime(log_directory), log_directory)
        from .agents.gateway import OpenAICompatibleProvider
        return OpenAICompatibleProvider(
            model=gateway.get("model", ""), endpoint=gateway.get("endpoint", ""),
            api_key_env=gateway.get("api_key_env", ""),
            timeout_seconds=float(gateway.get("timeout_seconds", 60)))

    def create_native_executor(
        self,
        *,
        root=None,
        allowed_tools: frozenset[str] = frozenset(),
        tool_handlers: dict[str, Callable[[dict[str, Any]], Any]] | None = None,
        contextual_tool_handlers: dict[str, Callable[[dict[str, Any], dict[str, Any]], Any]] | None = None,
        tool_schemas: dict[str, dict[str, Any]] | None = None,
        authorize_tool: Callable[[str, dict[str, Any]], bool] | None = None,
        workspace_root=None,
    ):
        """Build a NativeGatewayExecutor over the configured Model Gateway provider."""
        if (self.config is None or not self.config.inference_gateway
                or self.config.inference_gateway.get("provider") != "openai_compatible"):
            return None
        provider = self.create_inference_provider(root=root)
        if provider is None:
            return None
        from .agents.native_executor import NativeGatewayExecutor
        return NativeGatewayExecutor(provider, allowed_tools=allowed_tools, tool_handlers=tool_handlers,
                                     contextual_tool_handlers=contextual_tool_handlers,
                                     tool_schemas=tool_schemas, authorize_tool=authorize_tool,
                                     workspace_root=workspace_root)

    def dispatch(
        self,
        task_id: str,
        role: str,
        executor: Callable[[RoleModelConfig, str, str], Any],
        *,
        supports_delegation: Callable[[RoleModelConfig], bool] | None = None,
        isolation_evidence: Callable[[], dict[str, Any] | None] | None = None,
    ) -> SubagentDispatchRecord:
        if role not in SUBAGENT_ROLES and role != "adversarial":
            raise ValueError(f"Unsupported subagent role: {role!r}")
        if role == "adversarial" and self.config is not None and not self.config.adversarial_enabled:
            raise RuntimeError("Adversarial subagent is disabled by configuration")

        selected = self.resolve_role(role)
        supported = True if supports_delegation is None else bool(supports_delegation(selected))
        if not supported and self.config is not None:
            selected = self.config.worker_default

        result = executor(selected, role, task_id)
        evidence = isolation_evidence() if isolation_evidence is not None else None
        isolation_status = "unverified"
        session_identity = ""
        if type(evidence) is dict and evidence.get("status") == "verified_local_controls":
            candidate = evidence.get("session_identity_sha256", "")
            if (type(candidate) is str and re.fullmatch(r"sha256:[0-9a-f]{64}", candidate)
                    and evidence.get("resume_used") is False
                    and isinstance(evidence.get("mechanism"), str)):
                isolation_status = "verified_local_controls"
                session_identity = candidate
        record = SubagentDispatchRecord(
            task_id=task_id,
            role=role,
            agent=selected.agent,
            provider=selected.provider,
            model=selected.model,
            supported=supported,
            result=result,
            isolation_status=isolation_status,
            session_identity_sha256=session_identity,
        )
        self.records.append(record)
        return record
