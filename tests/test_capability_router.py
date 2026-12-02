from __future__ import annotations

from datetime import datetime, timezone
from datetime import timedelta
from dataclasses import asdict
import json
import sqlite3
import sys

from agentflow.agents.contracts import AgentAvailability, AgentCapabilities
from agentflow.agents.discovery import AgentDiscovery
from agentflow.agents.registry import AdapterDescriptor
from agentflow.capability_router import Capability, CapabilityRouter, CapabilitySession
from agentflow.observability import LiveEventBus
from agentflow.global_config import GlobalConfig, load_global_config, save_global_config
from agentflow.autonomous_runtime import AutonomousRuntime
from agentflow.apl.authorized_execution import RecoveryLimits, SQLiteAuthorizedExecutionStore
from agentflow.apl.execution_identity import canonical_json, sha256_digest


def test_catalog_uses_declared_and_discovered_sources(tmp_path):
    skill = tmp_path / "example" / "SKILL.md"
    skill.parent.mkdir()
    skill.write_text("# Example", encoding="utf-8")
    report = AgentDiscovery(
        AdapterDescriptor("test-agent", "1", "2", "test", ("windows", "linux")),
        AgentAvailability("test-agent", "available", "test", "2", "adapter", "ok",
                          datetime.now(timezone.utc).isoformat()),
        AgentCapabilities("supported", (), True, False, False,
                          "agentflow", "agentflow", "agentflow", "agentflow"),
        "adapter_declaration",
    )
    router = CapabilityRouter.discover([report], skill_paths=[skill], mcp_servers=["local"],
                                       external_tools=["formatter"]).refresh()
    entries = {item.capability_id: item for item in router.catalog()}
    assert entries["skill:example"].availability == "available"
    assert entries["mcp:local"].availability == "unknown"
    assert entries["agent:test-agent:task_initialization"].evidence == "declared"
    assert router.select(["skill:example", "mcp:local"], agent_id="test-agent").missing == ("mcp:local",)


def test_selection_is_not_authorization():
    router = CapabilityRouter([Capability("tool:write", "tool", "write", "test", "test",
                                          "available", ("agent-a",), ("write",))])
    assert router.select(["tool:write"], agent_id="agent-a").missing == ("tool:write",)
    selection = router.select(["tool:write"], agent_id="agent-a", allowed_scope=["write"])
    assert selection.selected[0].capability_id == "tool:write"
    assert selection.authorized is False
    assert router.select(["tool:write"], agent_id="agent-b", allowed_scope=["write"]).missing


def test_task_selection_records_advisory_decision(tmp_path):
    bus = LiveEventBus(tmp_path / "state.sqlite3")
    router = CapabilityRouter([Capability("tool:read", "tool", "read", "test", "test",
                                          "available", ("agent-a",), ("read",))])
    decision = router.select_for_task(["tool:read"], agent_id="agent-a",
                                      allowed_scope=["read"], run_id="run-a", task_id="task-a",
                                      event_bus=bus)
    assert decision.authorized is False
    event = LiveEventBus(tmp_path / "state.sqlite3").fetch_page("run-a")["events"][0]
    assert event["event_type"] == "capability_selection"
    assert event["payload"]["selected"] == ["tool:read"]
    assert event["payload"]["authorized"] is False


def test_global_sources_roundtrip(tmp_path):
    path = tmp_path / "config.toml"
    config = GlobalConfig(execution_preferences={"auto_discover": True,
                                                 "skill_paths": [str(tmp_path / "SKILL.md")],
                                                 "mcp_servers": ["local"],
                                                 "external_tools": ["formatter"]})
    save_global_config(config, path)
    loaded = load_global_config(path)
    assert loaded is not None
    assert loaded.execution_preferences["mcp_servers"] == ["local"]
    assert loaded.execution_preferences["external_tools"] == ["formatter"]


def test_runtime_gate_and_dynamic_revocation(tmp_path):
    router = CapabilityRouter([Capability("tool:read", "tool", "read", "test", "local",
                                          "available", required_scope=("read",), evidence="verified")])
    allowed = {"tool:read"}
    runtime = AutonomousRuntime(tmp_path, "run-acr", config=GlobalConfig(), capability_router=router,
                                authorized_scope=("read",),
                                capability_authorization=lambda task, agent, cap: cap in allowed)
    executed = []

    def runner(model, task, key):
        session = task["capability_session"]
        assert session.use("tool:read", lambda: "ok") == "ok"
        executed.append(task["task_id"])
        allowed.clear()
        try:
            session.use("tool:read", lambda: executed.append("forbidden"))
        except PermissionError:
            pass
        else:
            raise AssertionError("revocation was bypassed")
        return {"ok": True}

    result = runtime.execute_tasks([{"task_id": "t1", "payload": {"required_capabilities": ["tool:read"]}}], runner)
    assert result["t1"] == "completed"
    assert executed == ["t1"]
    assert any(e["event_type"] == "capability_denied" for e in runtime.events.fetch_all("run-acr"))


def test_dynamic_request_revoke_and_disappearance(tmp_path):
    skill = tmp_path / "docs" / "SKILL.md"
    skill.parent.mkdir()
    skill.write_text("# Documentation", encoding="utf-8")
    router = CapabilityRouter.discover([], skill_paths=[skill])
    bus = LiveEventBus(tmp_path / "state.sqlite3")
    permitted = True
    session = CapabilitySession(router, run_id="run-x", task_id="t", agent_id="agent-a",
                                allowed_scope=(), event_bus=bus,
                                authorization_check=lambda cap: permitted)
    assert session.request("skill:docs")
    assert session.use("skill:docs", lambda: "used") == "used"
    skill.unlink()
    try:
        session.use("skill:docs", lambda: "unsafe")
    except PermissionError as exc:
        assert str(exc) == "capability_unavailable"
    else:
        raise AssertionError("removed skill remained usable")
    session.revoke("skill:docs")
    assert not session.request("skill:docs")
    assert {event["event_type"] for event in bus.fetch_all("run-x")} >= {
        "capability_request", "capability_unavailable", "capability_revoked"}


def test_runtime_uses_real_apl_store_for_each_tool_use(tmp_path):
    path = tmp_path / ".agentflow" / "state.sqlite3"
    path.parent.mkdir()
    store = SQLiteAuthorizedExecutionStore(str(path))
    binding = canonical_json({"authorized_scope": ["read"], "allowed_operations": ["job:t"],
                              "expires_at": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
                              "executor_id": "codex"})
    plan = canonical_json([])
    limits = canonical_json(asdict(RecoveryLimits()))
    with sqlite3.connect(path) as conn:
        conn.execute("INSERT INTO apl_authorized_runs(run_id,cycle_id,grant_id,binding_json,binding_digest,plan_json,plan_digest,recovery_limits_json,recovery_limits_digest,status,started_at) VALUES(?,?,?,?,?,?,?,?,?,'running',?)",
                     ("run-apl", "cycle", "grant", binding, sha256_digest(binding), plan,
                      sha256_digest(plan), limits, sha256_digest(limits), datetime.now(timezone.utc).isoformat()))
        conn.execute("INSERT INTO apl_authorized_run_tasks(run_id,job_id,status,operation_id,updated_at) VALUES('run-apl','t','running','op-t','now')")
    router = CapabilityRouter([Capability("tool:read", "tool", "read", "test", "local",
                                          "available", required_scope=("read",), evidence="verified")])
    runtime = AutonomousRuntime(tmp_path, "run-apl", config=GlobalConfig(),
                                capability_router=router, apl_store=store)

    def runner(model, task, key):
        session = task["capability_session"]
        assert session.use("tool:read", lambda: "ok") == "ok"
        with sqlite3.connect(path) as conn:
            conn.execute("UPDATE apl_authorized_runs SET status='blocked' WHERE run_id='run-apl'")
        try:
            session.use("tool:read", lambda: "unsafe")
        except PermissionError:
            return "revoked"
        raise AssertionError("APL revocation not enforced")

    result = runtime.execute_tasks([{"task_id": "t", "payload": {"required_capabilities": ["tool:read"]}}], runner)
    assert result["t"] == "completed"


def test_mcp_stdio_negotiation_discovers_tools_without_calling_them():
    script = (
        "import json,sys\n"
        "for line in sys.stdin:\n"
        " m=json.loads(line); i=m.get('id')\n"
        " if i==1: print(json.dumps({'jsonrpc':'2.0','id':1,'result':{'protocolVersion':'2024-11-05'}}),flush=True)\n"
        " if i==2: print(json.dumps({'jsonrpc':'2.0','id':2,'result':{'tools':[{'name':'read'}]}}),flush=True)\n"
    )
    router = CapabilityRouter.discover([], mcp_servers=["local"],
                                       mcp_commands={"local": (sys.executable, "-c", script)}).refresh()
    entries = {item.capability_id: item for item in router.catalog()}
    assert entries["mcp:local"].evidence == "verified"
    assert entries["mcp:local:tool:read"].availability == "available"
