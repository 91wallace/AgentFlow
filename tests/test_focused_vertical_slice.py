"""Focused synthetic checks across local init, plan, start, consent and adapters."""

import subprocess

import pytest

from agentflow.agents.contracts import ExecutionError
from agentflow.agents.factory import create_registry
from agentflow.agents.registry import AgentRegistry, AdapterDescriptor
from agentflow.cli import main
from agentflow.config import load_config
from agentflow.direct_planning import run_direct_planning


pytestmark = pytest.mark.focused_vertical_slice


def _git_repo(path):
    subprocess.run(["git", "init", "-q", str(path)], check=True)
    return path


def test_init_then_direct_plan_start_uses_preserved_project_configuration(tmp_path, monkeypatch):
    root = _git_repo(tmp_path / "project")
    monkeypatch.setattr("agentflow.agents.discovery.discover_agents", lambda *args, **kwargs: [])
    assert main(["init", "--path", str(root), "--non-interactive"]) == 0

    config = root / ".agentflow" / "config.toml"
    original = config.read_bytes()
    answers = iter(["Criar relatório", "Sem rede", "pytest", "Manter API", "s"])
    starts = []
    assert run_direct_planning(root, input_fn=lambda _: next(answers), start_fn=starts.append) == 0

    assert config.read_bytes() == original
    assert load_config(config).effective_agent == "codex"
    assert starts == ["Criar relatório"]
    assert "Criar relatório" in (root / "plan.md").read_text(encoding="utf-8")


def test_init_apb_resume_requires_confirmation_before_execution(tmp_path, monkeypatch):
    root = _git_repo(tmp_path / "project")
    monkeypatch.setattr("agentflow.agents.discovery.discover_agents", lambda *args, **kwargs: [])
    assert main(["init", "--path", str(root), "--non-interactive"]) == 0

    starts = []
    answers = iter(["Exportar dados", "Sem rede", "arquivo CSV", "Manter formato", "n"])
    assert run_direct_planning(root, input_fn=lambda _: next(answers), start_fn=starts.append) == 0
    saved = (root / ".agentflow-plan-state.json").read_text(encoding="utf-8")
    assert '"completed": true' in saved
    assert '"confirmed": false' in saved
    assert starts == []

    # Resuming the persisted plan still asks for explicit Start consent.
    answers = iter(["c", "s"])
    assert run_direct_planning(root, input_fn=lambda _: next(answers), start_fn=starts.append) == 0
    assert starts == ["Exportar dados"]
    persisted = (root / ".agentflow-plan-state.json").read_text(encoding="utf-8")
    assert '"confirmed": true' in persisted


def test_direct_plan_recovery_preserves_previous_plan_and_does_not_start_early(tmp_path):
    root = _git_repo(tmp_path / "project")
    (root / "plan.md").write_text("# Plano anterior\nPreservar conteúdo\n", encoding="utf-8")
    starts = []

    answers = iter(["Novo objetivo", "Limites", ""])
    assert run_direct_planning(root, input_fn=lambda _: next(answers), start_fn=starts.append) == 1
    assert starts == []
    assert '"objective": "Novo objetivo"' in (root / ".agentflow-plan-state.json").read_text(encoding="utf-8")

    answers = iter(["Aceite", "n"])
    assert run_direct_planning(root, input_fn=lambda _: next(answers), start_fn=starts.append) == 0
    assert starts == []
    assert "Novo objetivo" in (root / "plan.md").read_text(encoding="utf-8")
    assert "Preservar conteúdo" in (root / "plan.md.bak").read_text(encoding="utf-8")


def test_direct_plan_requires_explicit_start_consent(tmp_path):
    root = _git_repo(tmp_path / "project")
    starts = []
    answers = iter(["Objetivo", "Limites", "Aceite", "Decisões", "n"])
    assert run_direct_planning(root, input_fn=lambda _: next(answers), start_fn=starts.append) == 0
    assert starts == []


def test_shared_adapter_contract_is_accepted_and_builtin_registry_is_composed():
    class SubstituteAdapter:
        def prepare(self, request):
            return request

        def interpret(self, result):
            return result

    descriptor = AdapterDescriptor("substitute", "1", "1", "agent", ("windows",))
    registry = AgentRegistry()
    adapter = SubstituteAdapter()
    registry.register(descriptor, adapter)
    assert registry.resolve("substitute") is adapter

    builtin_ids = create_registry().ids()
    assert {"codex", "antigravity", "opencode", "claude-code", "gemini"} <= set(builtin_ids)


def test_shared_adapter_contract_rejects_incomplete_implementation():
    class IncompleteAdapter:
        def prepare(self, request):
            return request

    registry = AgentRegistry()
    descriptor = AdapterDescriptor("incomplete", "1", "1", "agent", ("windows",))
    with pytest.raises(ExecutionError, match="não implementa o contrato"):
        registry.register(descriptor, IncompleteAdapter())
