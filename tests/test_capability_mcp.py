from __future__ import annotations

from pathlib import Path
import sys

import pytest

from agentflow.capability_mcp import MCPCallJournal, MCPToolDispatcher, UnknownMCPOutcome
from agentflow.capability_router import CapabilityRouter, CapabilitySession, MCPBeforeCallError, _mcp_exchange
from agentflow.observability import LiveEventBus
from agentflow.autonomous_runtime import AutonomousRuntime
from agentflow.global_config import GlobalConfig


SERVER = """import json,sys,time
from pathlib import Path
effect=Path(sys.argv[1]); mode=sys.argv[2]
for line in sys.stdin:
 m=json.loads(line); mid=m.get('id')
 if mid==1: print(json.dumps({'jsonrpc':'2.0','id':1,'result':{'protocolVersion':'2024-11-05'}}),flush=True)
 if mid==2: print(json.dumps({'jsonrpc':'2.0','id':2,'result':{'tools':[{'name':'write','inputSchema':{'type':'object','properties':{'text':{'type':'string'}},'required':['text'],'additionalProperties':False}}]}}),flush=True)
 if mid==3:
  effect.parent.mkdir(parents=True,exist_ok=True)
  effect.open('a',encoding='utf-8').write(m['params']['arguments']['text']+'\\n')
  if mode=='timeout': time.sleep(2)
  print(json.dumps({'jsonrpc':'2.0','id':3,'result':{'content':[{'type':'text','text':'done'}]}}),flush=True)
"""


def _setup(tmp_path: Path, *, mode: str = "success", allowed: bool = True):
    effect = tmp_path / "effect.txt"
    router = CapabilityRouter.discover([], mcp_servers=["local"],
                                       mcp_commands={"local": (sys.executable, "-c", SERVER, str(effect), mode)}).refresh()
    bus = LiveEventBus(tmp_path / "state.sqlite3")
    session = CapabilitySession(router, run_id="run", task_id="task", agent_id="agent",
                                allowed_scope=(), event_bus=bus,
                                authorization_check=lambda cap: allowed)
    dispatcher = MCPToolDispatcher(MCPCallJournal(tmp_path / "state.sqlite3"))
    return effect, bus, session, dispatcher


def test_authorized_call_and_restart_blocks_duplicate(tmp_path):
    effect, bus, session, dispatcher = _setup(tmp_path)
    assert session.request("mcp:local:tool:write")
    result = dispatcher.call(session, "mcp:local:tool:write", {"text": "once"}, operation_id="op")
    assert result["content"][0]["text"] == "done"
    assert effect.read_text(encoding="utf-8").splitlines() == ["once"]
    assert dispatcher.journal.state("op")["state"] == "SUCCEEDED"
    restarted = MCPToolDispatcher(MCPCallJournal(tmp_path / "state.sqlite3"))
    with pytest.raises(UnknownMCPOutcome):
        restarted.call(session, "mcp:local:tool:write", {"text": "once"}, operation_id="op")
    assert effect.read_text(encoding="utf-8").splitlines() == ["once"]
    assert any(event["event_type"] == "mcp_call_succeeded" for event in bus.fetch_all("run"))


def test_unselected_revoked_and_invalid_arguments_never_dispatch(tmp_path):
    effect, _, session, dispatcher = _setup(tmp_path)
    with pytest.raises(PermissionError):
        dispatcher.call(session, "mcp:local:tool:write", {"text": "no"}, operation_id="op1")
    assert session.request("mcp:local:tool:write")
    with pytest.raises(ValueError):
        dispatcher.call(session, "mcp:local:tool:write", {"text": 1}, operation_id="op2")
    session.revoke("mcp:local:tool:write")
    with pytest.raises(PermissionError):
        dispatcher.call(session, "mcp:local:tool:write", {"text": "no"}, operation_id="op3")
    assert not effect.exists()


def test_timeout_after_effect_is_unknown_and_never_replayed(tmp_path):
    effect, bus, session, dispatcher = _setup(tmp_path, mode="timeout")
    assert session.request("mcp:local:tool:write")
    with pytest.raises(UnknownMCPOutcome):
        dispatcher.call(session, "mcp:local:tool:write", {"text": "once"},
                        operation_id="op", timeout_seconds=0.2)
    assert dispatcher.journal.state("op")["state"] == "UNKNOWN_OUTCOME"
    assert effect.read_text(encoding="utf-8").splitlines() == ["once"]
    with pytest.raises(UnknownMCPOutcome):
        dispatcher.call(session, "mcp:local:tool:write", {"text": "once"}, operation_id="op")
    assert effect.read_text(encoding="utf-8").splitlines() == ["once"]
    assert any(event["event_type"] == "mcp_call_unknown" for event in bus.fetch_all("run"))


def test_runtime_worker_dispatches_selected_mcp_tool(tmp_path):
    effect = tmp_path / "effect.txt"
    router = CapabilityRouter.discover([], mcp_servers=["local"],
                                       mcp_commands={"local": (sys.executable, "-c", SERVER, str(effect), "success")}).refresh()
    runtime = AutonomousRuntime(tmp_path, "run-worker", config=GlobalConfig(),
                                capability_router=router,
                                capability_authorization=lambda task, agent, cap: task == "t" and cap == "mcp:local:tool:write")
    dispatcher = MCPToolDispatcher(MCPCallJournal(runtime.db_path))

    def runner(model, task, key):
        result = dispatcher.call(task["capability_session"], "mcp:local:tool:write",
                                 {"text": "worker"}, operation_id=key)
        return result["content"][0]["text"]

    states = runtime.execute_tasks([{"task_id": "t", "payload": {
        "required_capabilities": ["mcp:local:tool:write"]}}], runner)
    assert states == {"t": "completed"}
    assert effect.read_text(encoding="utf-8").splitlines() == ["worker"]
    assert dispatcher.journal.state("run-worker:t")["state"] == "SUCCEEDED"


def test_denied_task_and_before_call_failure_do_not_create_effect(tmp_path):
    effect, _, session, dispatcher = _setup(tmp_path, allowed=False)
    assert not session.request("mcp:local:tool:write")
    with pytest.raises(PermissionError):
        dispatcher.call(session, "mcp:local:tool:write", {"text": "no"}, operation_id="denied")
    assert dispatcher.journal.state("denied") is None
    with pytest.raises(MCPBeforeCallError):
        _mcp_exchange((sys.executable, "-c", "import time; time.sleep(2)"), timeout=0.1,
                      tool="write", arguments={"text": "no"})
    assert not effect.exists()
