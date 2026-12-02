from datetime import datetime, timezone
from pathlib import Path
import sys

from agentflow.agents.contracts import AgentAvailability
from agentflow.agents.discovery import AgentDiscovery
from agentflow.agents.models import ModelDescriptor
from agentflow.agents.registry import AdapterDescriptor
from agentflow.autonomous_runtime import AutonomousRuntime
from agentflow.global_config import GlobalConfig, RoleModelConfig
from agentflow.process_errors import SpawnFailure


def _reports():
    observed = datetime.now(timezone.utc).isoformat()
    reports = []
    for agent, provider, cost in (("codex", "openai-codex", "0"),
                                  ("antigravity", "google-antigravity", "1")):
        availability = AgentAvailability(agent, "available", str(Path(sys.executable).resolve()),
            "1.0.0", "test", "version_observed", observed)
        model = ModelDescriptor(provider, "native-default", "observed",
            availability="available", observed_at=observed, source="test inventory",
            input_cost_per_million=cost, output_cost_per_million=cost,
            cost_currency="USD", cost_source="synthetic fixture")
        reports.append(AgentDiscovery(AdapterDescriptor(agent, "1", "1", agent, ("windows",)),
            availability, models=(model,), model_listing="supported", authentication="authenticated"))
    return tuple(reports)


def _config():
    return GlobalConfig(worker_default=RoleModelConfig(agent="codex"),
        model_routing={"enabled": True, "id": "runtime-routing", "required_capabilities": [],
            "excluded_failure_classes": [], "escalation_evidence_ids": [], "max_attempts": 2,
            "authorization_required": True, "authorized_alternatives": [
                ["openai-codex", "native-default"], ["google-antigravity", "native-default"]]})


def test_runtime_persists_routing_and_replaces_executor_only_after_pre_spawn_failure(tmp_path, monkeypatch):
    reports = _reports()
    monkeypatch.setattr("agentflow.agents.discovery.discover_agents", lambda *_a, **_k: reports)

    class Adapter:
        def __init__(self, binding):
            self.binding = binding
            self.adapter = self
        def discover(self):
            return AgentAvailability(self.binding.agent_id, "available", self.binding.executable,
                                     self.binding.adapter_version, "test", "version_observed",
                                     datetime.now(timezone.utc).isoformat())

    monkeypatch.setattr("agentflow.agents.factory.create_role_adapter", lambda binding: Adapter(binding))
    calls = []

    def runner(binding, task, _idempotency):
        calls.append(binding.agent)
        assert task["task_id"] == "route-task"
        if binding.agent == "codex":
            raise SpawnFailure("executor unavailable before process start")
        return "completed once"

    root = tmp_path / "project"
    root.mkdir()
    runtime = AutonomousRuntime(root, "route-run", config=_config())
    assert runtime.execute_tasks([{"task_id": "route-task", "depends_on": [],
        "title": "small task", "description": "do the task", "payload": {}}], runner) == {
            "route-task": "completed"}
    assert calls == ["codex", "antigravity"]
    record = runtime.dispatcher.records[-1]
    assert record.agent == "antigravity"
    selected = [event for event in runtime.events.fetch_events("route-run")
                if event["event_type"] == "model_routing_selected"]
    replacements = [event for event in runtime.events.fetch_events("route-run")
                    if event["event_type"] == "model_executor_replaced"]
    assert selected and selected[0]["payload"]["adapter"] == "codex"
    assert replacements and replacements[0]["payload"]["adapter"] == "antigravity"
    assert replacements[0]["payload"]["selection_authorized"] is True
    assert replacements[0]["payload"]["execution_authorized"] is False
    reconnected = AutonomousRuntime(root, "route-run", config=_config())
    assert any(delta["key"] == "assignment:route-task" for delta in reconnected.poll_context_deltas())

    # The new runtime process has only the persisted cooldown; it must not call Codex again.
    from agentflow.fallback_executor import _COOLDOWN_LOCK, _COOLDOWN_UNTIL
    with _COOLDOWN_LOCK:
        _COOLDOWN_UNTIL.clear()
    second = AutonomousRuntime(root, "route-run-after-restart", config=_config())
    second_calls = []
    second.execute_tasks([{"task_id": "route-task-2", "depends_on": [],
        "title": "another small task", "description": "do another task", "payload": {}}],
        lambda binding, *_args: second_calls.append(binding.agent) or "completed once")
    assert second_calls == ["antigravity"]
