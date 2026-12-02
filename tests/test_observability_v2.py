from __future__ import annotations

from datetime import datetime, timedelta, timezone
import json
import sqlite3

from agentflow.mcp_server import _call
from agentflow.observability import LiveEventBus
from agentflow.worker_pool import WorkerPool


def test_retention_cursor_and_reconnect(tmp_path):
    path = tmp_path / ".agentflow" / "state.sqlite3"
    path.parent.mkdir(parents=True)
    bus = LiveEventBus(path, max_events_per_run=2)
    seqs = [bus.emit("run-a", "heartbeat", worker_id="w") for _ in range(4)]
    assert bus.fetch_page("run-a", since_seq=seqs[0])["cursor_expired"] is True
    assert bus.fetch_page("run-a", since_seq=seqs[0])["first_available_seq"] == seqs[2]
    page = LiveEventBus(path).fetch_page("run-a", since_seq=seqs[1], limit=1)
    assert [event["seq"] for event in page["events"]] == [seqs[2]]
    assert page["has_more"] is True
    assert LiveEventBus(path).fetch_page("run-a", since_seq=page["next_seq"])["events"][0]["seq"] == seqs[3]
    assert LiveEventBus(path).fetch_page("run-b")["events"] == []


def test_roles_narrative_and_mcp(tmp_path):
    path = tmp_path / ".agentflow" / "state.sqlite3"
    bus = LiveEventBus(path)
    start = bus.emit("run-a", "task_started", worker_id="w", task_id="t", payload={"role": "worker"})
    bus.emit("run-a", "subagent_dispatched", worker_id="w", task_id="t", payload={"role": "security", "agent": "a"})
    done = bus.emit("run-a", "task_completed", worker_id="w", task_id="t", payload={"essential": True})
    state = LiveEventBus(path).state("run-a")
    assert {(a["role"], a["agent_id"]) for a in state["agents"]} >= {("worker", "w"), ("security", "a")}
    narrative = _call(tmp_path, "agentflow_observation", {"run_id": "run-a"})
    assert {item["evidence_seq"] for item in narrative["narratives"]} == {start, start + 1, done}
    assert _call(tmp_path, "agentflow_events", {"run_id": "run-a", "limit": 1})["has_more"]
    assert _call(tmp_path, "agentflow_agent_metrics", {"run_id": "run-a"})[
        "planning_state"] == "unavailable"


def test_persisted_worker_heartbeat_health(tmp_path):
    path = tmp_path / ".agentflow" / "state.sqlite3"
    pool = WorkerPool(path, max_concurrent_workers=1)
    pool.enqueue_tasks("run-a", [{"task_id": "t", "payload": {}}])
    pool.claim_next_task("w", run_id="run-a")
    pool.heartbeat_worker("w")
    bus = LiveEventBus(path)
    assert bus.state("run-a")["agents"][0]["health"] == "active"
    old = (datetime.now(timezone.utc) - timedelta(seconds=45)).isoformat()
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE worker_pool_tasks SET heartbeat_at=? WHERE task_id='t'", (old,))
    assert LiveEventBus(path).state("run-a")["agents"][0]["health"] == "late"
    old = (datetime.now(timezone.utc) - timedelta(seconds=100)).isoformat()
    with sqlite3.connect(path) as conn:
        conn.execute("UPDATE worker_pool_tasks SET heartbeat_at=? WHERE task_id='t'", (old,))
    assert LiveEventBus(path).state("run-a")["agents"][0]["health"] == "disconnected"


def test_correlation_and_metrics_use_existing_journals(tmp_path):
    path = tmp_path / ".agentflow" / "state.sqlite3"
    bus = LiveEventBus(path)
    seq = bus.emit("run-a", "task_completed", worker_id="worker-a", task_id="job-a",
                   payload={"essential": True})
    bus.emit("run-a", "fallback_applied", worker_id="worker-a", task_id="job-a",
             payload={"agent": "agent-b"})
    with sqlite3.connect(path) as conn:
        conn.execute("CREATE TABLE apl_authorized_run_tasks(run_id TEXT,job_id TEXT,operation_id TEXT,status TEXT,attempts INTEGER,evidence_digest TEXT,updated_at TEXT)")
        conn.execute("INSERT INTO apl_authorized_run_tasks VALUES('run-a','job-a','op-a','completed',2,'sha256:evidence','now')")
        conn.execute("CREATE TABLE review_sessions(operation_id TEXT,job_id TEXT,attempt_id TEXT,run_id TEXT)")
        conn.execute("CREATE TABLE review_events(operation_id TEXT,event_id INTEGER,event_key TEXT,state TEXT,created_at TEXT)")
        conn.execute("INSERT INTO review_sessions VALUES('op-a','job-a','attempt-a','run-a')")
        conn.execute("INSERT INTO review_events VALUES('op-a',1,'final','APPROVED','now')")
    correlations = LiveEventBus(path).correlations("run-a")
    assert correlations["event_links"][0] == {"seq": seq, "job_id": "job-a", "operation_id": "op-a",
                                             "evidence_digest": "sha256:evidence"}
    assert correlations["reviews"][0]["state"] == "APPROVED"
    metrics = LiveEventBus(path).metrics("run-a")
    assert any(item["fallbacks"] == 1 for item in metrics["agents"])
    assert all(item["cost_measured"] is None for item in metrics["agents"])
    assert metrics["planning_state"] == "unavailable"
    assert metrics["cost_state"] == "unavailable"
    assert metrics["execution_state"] == "unavailable"


def test_apl_metrics_aggregate_receipt_usage_and_parallel_wall_span(tmp_path):
    path = tmp_path / ".agentflow" / "state.sqlite3"
    bus = LiveEventBus(path)
    with sqlite3.connect(path) as conn:
        conn.executescript("""
            CREATE TABLE apl_authorized_runs(run_id TEXT,cycle_id TEXT,started_at TEXT);
            CREATE TABLE apl_authorized_run_tasks(run_id TEXT,job_id TEXT,status TEXT,attempts INTEGER,
                consumed_seconds REAL,consumed_budget REAL,outcome_json TEXT);
            CREATE TABLE apl_authorized_run_events(event_id INTEGER PRIMARY KEY,run_id TEXT,job_id TEXT,event_type TEXT,occurred_at TEXT,payload_json TEXT DEFAULT '{}');
            CREATE TABLE apl_planner_events(cycle_id TEXT,status TEXT,occurred_at TEXT,event_id INTEGER);
        """)
        conn.execute("INSERT INTO apl_authorized_runs VALUES(?,?,?)",
                     ("run-a", "cycle-a", "2026-01-01T00:00:00+00:00"))
        usage = {"input_tokens": 20, "cached_input_tokens": 8, "cache_write_input_tokens": 0,
                 "output_tokens": 4, "reasoning_output_tokens": 1}
        for job, start, end in (("a", "00:00:02", "00:00:08"),
                                ("b", "00:00:03", "00:00:09")):
            receipt = {"kind": "codex_process_receipt", "agent_id": "codex", "model_id": "gpt-test",
                       "invocation": {"token_usage": usage, "event_types": ["turn.completed"]}}
            conn.execute("INSERT INTO apl_authorized_run_tasks VALUES(?,?,?,?,?,?,?)",
                         ("run-a", job, "completed", 1, 6.0, 0.0,
                          json.dumps({"evidence": [receipt]})))
            conn.executemany("INSERT INTO apl_authorized_run_events(run_id,job_id,event_type,occurred_at) VALUES(?,?,?,?)", [
                ("run-a", job, "task.reserved", f"2026-01-01T00:00:01+00:00"),
                ("run-a", job, "task.process_started", f"2026-01-01T{start}+00:00"),
                ("run-a", job, "task.completed", f"2026-01-01T{end}+00:00")])
        conn.executemany("INSERT INTO apl_planner_events VALUES(?,?,?,?)", [
            ("cycle-a", "started", "2026-01-01T00:00:00+00:00", 1),
            ("cycle-a", "succeeded", "2026-01-01T00:00:02+00:00", 2)])
    metrics = bus.metrics("run-a")
    assert metrics["planning_seconds"] == 2.0
    assert metrics["execution_seconds_sum"] == 12.0
    assert metrics["parallel_wall_seconds"] == 7.0
    assert metrics["wait_seconds"] == 3.0
    assert metrics["model_call_count"] == 2
    assert metrics["model_call_count_state"] == "measured_from_Codex_turn_events"
    assert metrics["phase_durations"]["inference"] is None
    assert metrics["agent_metrics"][0]["token_usage"]["input_tokens"] == 40
    assert metrics["model_usage"][0]["token_usage"]["input_tokens"] == 40
    assert metrics["cost_state"] == "estimated_APL_budget_not_provider_cost"


def test_checklist_rebuilds_from_authoritative_apl_state_and_incremental_events(tmp_path):
    from test_apl_authorized_execution import _snapshot, _grant
    from agentflow.apl.authorized_execution import SQLiteAuthorizedExecutionStore

    path = tmp_path / ".agentflow" / "state.sqlite3"
    path.parent.mkdir(parents=True)
    store = SQLiteAuthorizedExecutionStore(str(path))
    snapshot = _snapshot()
    run_id = store.create(cycle_id=snapshot.cycle_id, grant=_grant(snapshot), snapshot=snapshot)
    bus = LiveEventBus(path)
    first = bus.emit(run_id, "task_started", worker_id="codex", task_id="first",
                     payload={"agent": "codex"})
    view = LiveEventBus(path).checklist(run_id)
    assert view["total"] == 2 and view["completed"] == 0
    assert next(task for task in view["tasks"] if task["id"] == "first")["status"] == "pending"
    store._task_transition(run_id, "first", "ready", "running", "task.started", {}, "now")
    store._task_transition(run_id, "second", "ready", "running", "task.started", {}, "now")
    refreshed = LiveEventBus(path).checklist(run_id, since_seq=first - 1)
    assert next(task for task in refreshed["tasks"] if task["id"] == "first")["status"] == "running"
    assert sum(task["parallel"] for task in refreshed["tasks"]) == 2
    assert refreshed["activities"][0]["type"] == "task_started"
    assert LiveEventBus(path).checklist(run_id)["tasks"] == refreshed["tasks"]
    assert _call(tmp_path, "agentflow_checklist", {"run_id": run_id})["total"] == 2
    incremental = LiveEventBus(path).checklist(
        run_id, since_seq=refreshed["next_seq"],
        since_apl_event_id=refreshed["next_apl_event_id"])
    assert incremental["activities"] == []
