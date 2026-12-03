"""Codex CLI adapter. Probing never starts an agent session."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
from datetime import datetime, timezone

from .contracts import (AgentAvailability, AgentCapabilities, AgentResult, ExecutionError,
                        ExecutionRequest, NormalizedAgentState, ProcessResult, ProcessSpec,
                        normalize_execution_state)


TESTED_VERSIONS = {"0.166.0", "0.169.0", "0.172.0", "0.173.0"}


class CodexAdapter:
    adapter_id = "codex"
    api_version = "1"

    def __init__(self, executable: Path | None = None, *, allow_unverified_version: bool = False):
        resolved = str(executable) if executable else shutil.which("codex")
        if not resolved or not Path(resolved).is_file():
            raise ExecutionError("Codex CLI não encontrado")
        self.executable = Path(resolved).resolve()
        self.allow_unverified_version = allow_unverified_version

    def discover(self) -> AgentAvailability:
        checked_at = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        try:
            version_text = self._probe("--version")
        except ExecutionError:
            return AgentAvailability(self.adapter_id, "unavailable", str(self.executable), None,
                                     "codex_cli_probe", "probe_failed", checked_at)
        match = re.search(r"codex-cli (\d+\.\d+\.\d+)", version_text)
        if not match:
            return AgentAvailability(self.adapter_id, "unknown", str(self.executable), None,
                                     "codex_cli_probe", "version_unrecognized", checked_at)
        version = match.group(1)
        tested = version in TESTED_VERSIONS
        return AgentAvailability(
            self.adapter_id, "available" if tested else "unknown", str(self.executable), version,
            "codex_cli_version", "version_tested" if tested else "version_not_homologated",
            checked_at,
        )

    def capabilities(self) -> AgentCapabilities:
        return AgentCapabilities(
            task_initialization="supported", structured_result_format=("jsonl",),
            agent_session_tracking=False, agent_session_cancellation=False,
            agent_session_recovery=False,
            process_monitoring_owner="agentflow.runtime.local",
            process_cancellation_owner="agentflow.runtime.local",
            process_recovery_owner="agentflow.state.execution",
            evidence_collection_owner="agentflow.state.execution",
        )

    def discover_authentication(self) -> str:
        """Use Codex's supported status command; never parse credentials or tokens."""
        try:
            output = self._probe("login", "status").casefold()
        except ExecutionError:
            return "unknown"
        if ("not logged in" in output or "not authenticated" in output
                or "logged out" in output):
            return "unauthenticated"
        if "logged in" in output or "authenticated" in output:
            return "authenticated"
        return "unknown"

    def prepare_task(self, request: ExecutionRequest) -> ProcessSpec:
        return self.prepare(request)

    def collect_result(self, result: ProcessResult) -> AgentResult:
        return self.interpret(result)

    @staticmethod
    def normalize_state(status: str) -> NormalizedAgentState:
        return normalize_execution_state(status)

    def _probe(self, *args: str) -> str:
        inherited = ("PATH", "HOME", "USERPROFILE", "CODEX_HOME", "SYSTEMROOT", "COMSPEC", "TEMP", "TMP", "APPDATA", "LOCALAPPDATA")
        environment = {key: os.environ[key] for key in inherited if key in os.environ}
        try:
            completed = subprocess.run([str(self.executable), *args], capture_output=True, text=True,
                                       timeout=10, check=False, encoding="utf-8", errors="replace",
                                       env=environment)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ExecutionError(f"pré-checagem Codex falhou: {type(exc).__name__}") from exc
        if completed.returncode:
            raise ExecutionError(f"pré-checagem Codex rejeitada: {' '.join(args)}")
        return completed.stdout + completed.stderr

    def prepare(self, request: ExecutionRequest) -> ProcessSpec:
        version_text = self._probe("--version")
        match = re.search(r"codex-cli (\d+\.\d+\.\d+)", version_text)
        if not match or (match.group(1) not in TESTED_VERSIONS and not self.allow_unverified_version):
            raise ExecutionError("versão Codex CLI não homologada")
        help_text = self._probe("exec", "--help")
        required = ("--json", "--cd", "--strict-config")
        if request.session_mode not in {"default", "isolated_review", "inference_only"}:
            raise ExecutionError("invalid Codex session mode")
        if request.session_mode in {"isolated_review", "inference_only"} and "--ephemeral" not in help_text:
            raise ExecutionError("Codex CLI lacks verifiable ephemeral sessions")
        if request.session_mode == "inference_only" and "--sandbox" not in help_text:
            raise ExecutionError("Codex CLI lacks a verifiable read-only inference sandbox")
        if any(flag not in help_text for flag in required):
            raise ExecutionError("Codex CLI não oferece capacidades exigidas")
        global_help = self._probe("--help")
        if "--ask-for-approval" not in global_help or "never" not in global_help or "on-request" not in global_help:
            raise ExecutionError("Codex CLI sem opção verificável de aprovação")
        self._probe("login", "status")
        approval = request.policy.approval
        if approval not in ("never", "on-request"):
            raise ExecutionError("política de aprovação inválida")
        if approval == "on-request":
            raise ExecutionError("aprovação interativa incompatível com execução não interativa")
        if not request.workspace.is_dir() or not (request.workspace / ".git").exists():
            raise ExecutionError("workspace Git inválido")
        # --ask-for-approval is a root-level Codex CLI option in 0.167.0;
        # placing it after `exec` is rejected by that command parser.
        workspace = request.workspace.resolve()
        args = ["--ask-for-approval", approval,
                "exec", "--strict-config", "--json", "-C", str(workspace)]
        if request.session_mode == "inference_only":
            # The gateway supplies an empty temporary workspace with no project
            # trust to inherit; this flag avoids prompting or persisting trust.
            args.extend(("--sandbox", "read-only", "--ephemeral", "--skip-git-repo-check"))
        elif request.session_mode == "isolated_review":
            args.append("--ephemeral")
        args.append("-")
        return ProcessSpec(self.executable, tuple(args), request.workspace.resolve(), request.instruction,
                           (("AGENTFLOW_MANAGED_EXECUTION", "1"),),
                           "codex", match.group(1), "unknown", approval,
                           ("jsonl", "stdin", "strict-config", "approval-policy",
                            "native-sandbox-config-unmodified") +
                           (("fresh-ephemeral-session", "resume-not-used")
                            if request.session_mode in {"isolated_review", "inference_only"} else ()) +
                           (("native-read-only-sandbox", "inference-only")
                            if request.session_mode == "inference_only" else ()) +
                           (("experimental-unverified-version",) if match.group(1) not in TESTED_VERSIONS else ()))

    def interpret(self, result: ProcessResult) -> AgentResult:
        if result.status != "process_succeeded":
            return AgentResult(result.status, "processo não concluído")
        try:
            lines = result.stdout_path.read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeError) as exc:
            raise ExecutionError("saída JSONL do Codex inválida") from exc
        event_types = []
        last_type = None
        malformed = 0
        for line in lines:
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except ValueError:
                # Codex 0.172 can emit malformed intermediate command telemetry
                # when a tool output contains raw newlines. It is not execution
                # proof; require a valid terminal event after all such telemetry.
                malformed += 1
                last_type = None
                continue
            if not isinstance(event, dict) or not isinstance(event.get("type"), str):
                malformed += 1
                last_type = None
                continue
            last_type = event["type"]
            event_types.append(last_type)
        if (not event_types or last_type != "turn.completed"
                or event_types.count("turn.completed") != 1 or "turn.failed" in event_types):
            raise ExecutionError("Codex não confirmou conclusão do turno")
        suffix = f"; malformed_intermediate_events={malformed}" if malformed else ""
        return AgentResult(result.status, "turn.completed" + suffix)
