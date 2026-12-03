from dataclasses import replace
from pathlib import Path
import subprocess
import sys

import pytest

from agentflow.agents import (AgentCapabilities, ExecutionError, ExecutionPolicy,
                              ExecutionRequest, NormalizedAgentState,
                              ProcessResult, normalize_execution_state)
from agentflow.agents.codex import CodexAdapter


HELP = "--json --cd --strict-config --ephemeral --ask-for-approval never on-request"


def adapter(tmp_path, monkeypatch, version="codex-cli 0.166.0", help_text=HELP):
    def fake_run(command, **kwargs):
        output = version if "--version" in command else help_text
        if command[-1] == "--help" and command == [str(Path(sys.executable)), "--help"]:
            output = "--ask-for-approval never on-request"
        if command[-2:] == ["login", "status"]:
            output = "Logged in"
        return subprocess.CompletedProcess(command, 0, output, "")
    monkeypatch.setattr(subprocess, "run", fake_run)
    return CodexAdapter(Path(sys.executable))


def request(tmp_path, policy=None, *, session_mode="default"):
    (tmp_path / ".git").mkdir(exist_ok=True)
    return ExecutionRequest("p", "t", 1, "hash", "op", tmp_path, "Do work",
                            policy or ExecutionPolicy(), session_mode=session_mode)


def test_native_sandbox_setting_is_inherited_without_agentflow_override(tmp_path, monkeypatch):
    subject = adapter(tmp_path, monkeypatch)
    spec = subject.prepare(request(tmp_path, ExecutionPolicy(approval="never")))
    assert "--sandbox" not in spec.arguments
    assert spec.effective_sandbox == "unknown"


def test_codex_invocation_does_not_set_sandbox_and_keeps_noninteractive_approval(tmp_path, monkeypatch):
    subject = adapter(tmp_path, monkeypatch)
    spec = subject.prepare(request(tmp_path, ExecutionPolicy(approval="never")))
    assert "--sandbox" not in spec.arguments
    assert "--ask-for-approval" in spec.arguments and "never" in spec.arguments
    assert spec.arguments[:3] == ("--ask-for-approval", "never", "exec")
    assert "--config" not in spec.arguments
    assert spec.cwd == request(tmp_path).workspace.resolve()
    assert spec.arguments[spec.arguments.index("-C") + 1] == str(spec.cwd)
    assert ("AGENTFLOW_MANAGED_EXECUTION", "1") in spec.environment


def test_isolated_review_uses_ephemeral_new_session_and_never_resume(tmp_path, monkeypatch):
    subject = adapter(tmp_path, monkeypatch)
    spec = subject.prepare(request(tmp_path, ExecutionPolicy(approval="never"),
                                   session_mode="isolated_review"))
    assert "--ephemeral" in spec.arguments
    assert "resume" not in spec.arguments and "--last" not in spec.arguments
    assert {"fresh-ephemeral-session", "resume-not-used"} <= set(spec.capabilities)


def test_isolated_review_fails_closed_when_cli_cannot_prove_ephemeral_mode(tmp_path, monkeypatch):
    subject = adapter(tmp_path, monkeypatch, help_text="--json --cd --strict-config")
    with pytest.raises(ExecutionError, match="verifiable ephemeral sessions"):
        subject.prepare(request(tmp_path, ExecutionPolicy(approval="never"),
                                session_mode="isolated_review"))


def test_adapter_does_not_override_codex_project_or_sandbox_configuration(tmp_path, monkeypatch):
    subject = CodexAdapter(Path(sys.executable))
    def fake_run(command, **kwargs):
        if "--version" in command:
            output = "codex-cli 0.166.0"
        elif command == [str(Path(sys.executable)), "--help"]:
            output = "--ask-for-approval never on-request"
        elif command[-2:] == ["login", "status"]:
            output = "Logged in"
        else:
            output = HELP
        return subprocess.CompletedProcess(command, 0, output, "")
    monkeypatch.setattr(subprocess, "run", fake_run)
    spec = subject.prepare(request(tmp_path, ExecutionPolicy(approval="never")))
    assert "--config" not in spec.arguments
    assert "--sandbox" not in spec.arguments


def test_unknown_version_or_capability_fails_before_spawn(tmp_path, monkeypatch):
    subject = adapter(tmp_path, monkeypatch, version="codex-cli 0.999.0")
    with pytest.raises(ExecutionError, match="não homologada"):
        subject.prepare(request(tmp_path))
    subject = adapter(tmp_path, monkeypatch, help_text="--json")
    with pytest.raises(ExecutionError, match="capacidades"):
        subject.prepare(request(tmp_path))


def test_codex_adapter_rejects_non_git_workspace(tmp_path, monkeypatch):
    subject = adapter(tmp_path, monkeypatch)
    invalid = tmp_path / "not-a-repository"
    invalid.mkdir()
    with pytest.raises(ExecutionError, match="workspace Git inválido"):
        subject.prepare(ExecutionRequest("p", "t", 1, "hash", "op", invalid, "Do work",
                                         ExecutionPolicy(approval="never")))


def test_codex_exposes_common_lifecycle_contract_without_claiming_session_recovery(
        tmp_path, monkeypatch):
    subject = adapter(tmp_path, monkeypatch)
    availability = subject.discover()
    assert availability.status == "available"
    assert availability.version == "0.166.0"
    assert availability.reason_code == "version_tested"
    capability = subject.capabilities()
    assert isinstance(capability, AgentCapabilities)
    assert capability.structured_result_format == ("jsonl",)
    assert capability.agent_session_tracking is False
    assert capability.agent_session_cancellation is False
    assert capability.agent_session_recovery is False
    assert capability.process_monitoring_owner == "agentflow.runtime.local"
    assert capability.process_cancellation_owner == "agentflow.runtime.local"
    assert capability.process_recovery_owner == "agentflow.state.execution"


def test_codex_experimental_version_is_discovered_but_not_marked_homologated(
        tmp_path, monkeypatch):
    subject = adapter(tmp_path, monkeypatch, version="codex-cli 0.167.0")
    availability = subject.discover()
    assert availability.status == "unknown"
    assert availability.reason_code == "version_not_homologated"


def test_codex_0169_version_is_behaviorally_homologated(tmp_path, monkeypatch):
    subject = adapter(tmp_path, monkeypatch, version="codex-cli 0.169.0")
    availability = subject.discover()
    assert availability.status == "available"
    assert availability.version == "0.169.0"
    assert availability.reason_code == "version_tested"


def test_codex_0172_version_is_behaviorally_homologated_for_ephemeral_jsonl(
        tmp_path, monkeypatch):
    subject = adapter(tmp_path, monkeypatch, version="codex-cli 0.172.0")
    availability = subject.discover()
    assert availability.status == "available"
    assert availability.version == "0.172.0"
    assert availability.reason_code == "version_tested"
    spec = subject.prepare(request(tmp_path, ExecutionPolicy(approval="never"),
                                   session_mode="isolated_review"))
    assert spec.arguments[:3] == ("--ask-for-approval", "never", "exec")
    assert "--ephemeral" in spec.arguments
    assert spec.arguments[-1] == "-"
    assert "resume" not in spec.arguments and "--last" not in spec.arguments
    assert {"fresh-ephemeral-session", "resume-not-used"} <= set(spec.capabilities)
    assert "--sandbox" not in spec.arguments


def test_codex_0173_version_is_behaviorally_homologated_for_inference_only_jsonl(
        tmp_path, monkeypatch):
    subject = adapter(tmp_path, monkeypatch, version="codex-cli 0.173.0",
                      help_text=HELP + " --sandbox read-only")
    availability = subject.discover()
    assert availability.status == "available"
    assert availability.version == "0.173.0"
    assert availability.reason_code == "version_tested"
    spec = subject.prepare(request(tmp_path, ExecutionPolicy(approval="never"),
                                   session_mode="inference_only"))
    assert spec.arguments[:3] == ("--ask-for-approval", "never", "exec")
    assert "--sandbox" in spec.arguments and "read-only" in spec.arguments
    assert "--ephemeral" in spec.arguments
    assert spec.arguments[-1] == "-"
    assert "experimental-unverified-version" not in spec.capabilities


def test_unknown_newer_codex_version_stays_unhomologated(tmp_path, monkeypatch):
    subject = adapter(tmp_path, monkeypatch, version="codex-cli 0.174.0")
    availability = subject.discover()
    assert availability.status == "unknown"
    assert availability.reason_code == "version_not_homologated"
    with pytest.raises(ExecutionError, match="não homologada"):
        subject.prepare(request(tmp_path, session_mode="isolated_review"))


def test_codex_ignores_malformed_intermediate_telemetry_only_with_terminal_event(tmp_path, monkeypatch):
    subject = adapter(tmp_path, monkeypatch)
    log = tmp_path / "events.jsonl"
    log.write_text('{"type":"item.completed","item":{"type":"command_execution","output":"bad "line"}}\n'
                   '{"type":"turn.completed"}\n', encoding="utf-8")
    result = ProcessResult("process_succeeded", 0, log, tmp_path / "stderr.log",
                           "sha256:out", "sha256:err", log.stat().st_size, 0, "")
    interpreted = subject.interpret(result)
    assert interpreted.process_status == "process_succeeded"
    assert "turn.completed" in interpreted.summary
    assert "malformed_intermediate_events=1" in interpreted.summary


def test_codex_does_not_accept_malformed_or_failed_terminal_event(tmp_path, monkeypatch):
    subject = adapter(tmp_path, monkeypatch)
    log = tmp_path / "events.jsonl"
    result = ProcessResult("process_succeeded", 0, log, tmp_path / "stderr.log",
                           "sha256:out", "sha256:err", 0, 0, "")
    log.write_text('{"type":"turn.completed"', encoding="utf-8")
    with pytest.raises(ExecutionError, match="não confirmou conclusão"):
        subject.interpret(result)
    log.write_text('{"type":"turn.completed"}\n{"type":"turn.failed"}\n', encoding="utf-8")
    with pytest.raises(ExecutionError, match="não confirmou conclusão"):
        subject.interpret(result)


def test_shared_state_normalization_preserves_ambiguous_outcomes():
    assert normalize_execution_state("prepared") is NormalizedAgentState.READY
    assert normalize_execution_state("running") is NormalizedAgentState.RUNNING
    assert normalize_execution_state("process_succeeded") is NormalizedAgentState.SUCCEEDED
    assert normalize_execution_state("cancelled") is NormalizedAgentState.CANCELLED
    assert normalize_execution_state("timed_out") is NormalizedAgentState.UNKNOWN
    assert normalize_execution_state("interrupted") is NormalizedAgentState.UNKNOWN
    assert normalize_execution_state("future-status") is NormalizedAgentState.UNKNOWN
