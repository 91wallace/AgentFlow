"""Real-process tests for the detached worker and stdio MCP server."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
from datetime import datetime, timedelta, timezone

import pytest

from agentflow import worker
from agentflow.state.sqlite import SQLiteStore


def _init_workspace(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    db_path = root / ".agentflow" / "state.sqlite3"
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with SQLiteStore(db_path, execution=True, git=True, validation=True,
                     agent_models=True, sdd=True, roles=True, review=True, workers=True):
        pass
    return db_path


def _mcp_rpc(proc: subprocess.Popen, req_id: int, method: str, params: dict | None = None) -> dict:
    payload = {"jsonrpc": "2.0", "id": req_id, "method": method}
    if params is not None:
        payload["params"] = params
    assert proc.stdin is not None and proc.stdout is not None
    proc.stdin.write((json.dumps(payload) + "\n").encode("utf-8"))
    proc.stdin.flush()
    line = proc.stdout.readline().decode("utf-8")
    if not line:
        err = proc.stderr.read().decode("utf-8", errors="replace") if proc.stderr else ""
        raise AssertionError(f"MCP server closed stdout unexpectedly (rc={proc.poll()}): {err}")
    return json.loads(line)


def _start_isolated_ssh_server(fixture_dir: Path, username: str):
    """Start a test-owned loopback sshd with fixture-only host/client keys."""
    import contextlib

    @contextlib.contextmanager
    def server():
        sshd, ssh, keygen = (shutil.which(name) for name in ("sshd", "ssh", "ssh-keygen"))
        if not all((sshd, ssh, keygen)):
            pytest.skip("OpenSSH test binaries are not installed")
        ssh_dir = fixture_dir / "ssh-test"
        ssh_dir.mkdir(parents=True, exist_ok=True)
        client_key, host_key = ssh_dir / "client", ssh_dir / "host"
        for key in (client_key, host_key):
            subprocess.run([keygen, "-q", "-t", "ed25519", "-N", "", "-f", str(key)],
                           check=True, capture_output=True, text=True, timeout=10)
        authorized = ssh_dir / "authorized_keys"
        authorized.write_text(client_key.with_suffix(".pub").read_text(encoding="utf-8"),
                              encoding="utf-8")
        known_hosts = ssh_dir / "known_hosts"
        log_path = ssh_dir / "sshd.log"
        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            port = listener.getsockname()[1]
        config = ssh_dir / "sshd_config"
        posix = lambda path: str(path).replace("\\", "/")
        config.write_text("\n".join((
            f"Port {port}", "ListenAddress 127.0.0.1", f"HostKey {posix(host_key)}",
            f"AuthorizedKeysFile {posix(authorized)}", "StrictModes no",
            "PubkeyAuthentication yes", "PasswordAuthentication no",
            f"AllowUsers {username}", "LogLevel ERROR", "Subsystem sftp internal-sftp", "",
        )), encoding="utf-8")
        with log_path.open("wb") as log_file:
            process = subprocess.Popen(
                [sshd, "-D", "-e", "-f", str(config)], stdin=subprocess.DEVNULL,
                stdout=log_file, stderr=log_file,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        try:
            deadline = time.monotonic() + 8
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    raise AssertionError(log_path.read_text(encoding="utf-8", errors="replace"))
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                        break
                except OSError:
                    time.sleep(0.1)
            else:
                raise AssertionError("isolated_sshd_start_timeout")
            yield ssh, port, client_key, known_hosts
        finally:
            process.terminate()
            try:
                process.wait(timeout=4)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=3)
            assert process.returncode is not None
            if ssh_dir.resolve().parent != fixture_dir.resolve():
                raise AssertionError("ssh_fixture_path_escape")
            shutil.rmtree(ssh_dir)

    return server()


def test_worker_schema_uses_dedicated_active_run_id_column(tmp_path):
    db_path = _init_workspace(tmp_path / "repo")
    with sqlite3.connect(db_path) as db:
        cols = [row[1] for row in db.execute("PRAGMA table_info(managed_workers)").fetchall()]
    assert "active_run_id" in cols
    assert "state_db" in cols


def test_worker_shutdown_migration_preserves_existing_command_history(tmp_path):
    from agentflow.state.sqlite import SQLiteStore
    from agentflow.state.worker_schema import WORKER_SCHEMA

    path = tmp_path / "state.sqlite3"
    with SQLiteStore(path, execution=True, git=True, validation=True,
                     agent_models=True, sdd=True, roles=True, review=True):
        pass
    with sqlite3.connect(path) as db:
        now = "2026-12-02T00:00:00+00:00"
        for statement in WORKER_SCHEMA:
            db.execute(statement)
        db.execute("INSERT INTO schema_migrations VALUES(10,?)", (now,))
        db.execute("PRAGMA user_version=10")
        db.execute("INSERT INTO managed_workers VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   ("workspace", "worker", str(path), None, str(tmp_path), "identity",
                    1, "marker", now, now, now))
        db.execute("INSERT INTO worker_commands(workspace_id,command_id,kind,payload_json,state,created_at) "
                   "VALUES(?,?,?,?,?,?)",
                   ("workspace", "prior-command", "start", "{}", "completed", now))

    with SQLiteStore(path, execution=True, git=True, validation=True,
                     agent_models=True, sdd=True, roles=True, review=True,
                     workers=True) as store:
        assert store.db.execute("PRAGMA user_version").fetchone()[0] == 11
        assert store.db.execute("SELECT kind,state FROM worker_commands "
                                "WHERE command_id='prior-command'").fetchone() == ("start", "completed")
        store.db.execute("INSERT INTO worker_commands(workspace_id,command_id,kind,payload_json,state,created_at) "
                         "VALUES(?,?,?,?,?,?)",
                         ("workspace", "shutdown-command", "shutdown", "{}", "queued",
                          "2026-12-02T00:01:00+00:00"))


def test_worker_rejects_second_process_even_with_same_worker_id(tmp_path):
    root = tmp_path / "repo"
    db_path = _init_workspace(root)
    workspace_id = worker._identity(root)
    worker._record_worker(root, workspace_id, "af-worker-single", os.getpid(), worker._worker_marker())
    with pytest.raises(worker.WorkerError, match="worker_already_running"):
        worker._record_worker(root, workspace_id, "af-worker-single", 99_999_999, "")


def test_cli_diagnostic_extracts_only_safe_error_code():
    diagnostic = worker._safe_cli_diagnostic("", "Erro: local_execution_contract_expired at secret-token=abc\n")
    assert diagnostic == {"error_code": "local_execution_contract_expired"}


def test_worker_inspect_returns_none_when_uninitialized(tmp_path):
    assert worker.inspect(tmp_path / "missing") is None


def test_supervisor_detects_ready_command_without_dispatch(tmp_path):
    root = tmp_path / "repo"
    db_path = _init_workspace(root)
    workspace_id = worker._identity(root)
    old = "2020-01-01T00:00:00+00:00"
    with sqlite3.connect(db_path) as db:
        db.execute("INSERT INTO managed_workers VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (workspace_id, "worker-1", str(db_path), None, str(root), workspace_id,
                    99999999, "dead", old, old, old))
        db.execute("INSERT INTO worker_commands(workspace_id,command_id,kind,payload_json,state,created_at) "
                   "VALUES(?,?,?,?,?,?)", (workspace_id, "cmd-1", "start", "{}", "queued", old))
    report = worker.supervisor_status(root)
    assert report["state"] == "attention_required"
    assert {item["kind"] for item in report["diagnoses"]} == {
        "worker_process_missing", "command_ready_without_dispatch"}


def test_supervisor_does_not_report_missing_worker_after_normal_shutdown(tmp_path):
    root = tmp_path / "repo"
    db_path = _init_workspace(root)
    workspace_id = worker._identity(root)
    now = worker._now()
    with sqlite3.connect(db_path) as db:
        db.execute("INSERT INTO managed_workers VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (workspace_id, "worker-stopped", str(db_path), None, str(root), workspace_id,
                    0, None, now, now, now))
        db.execute("INSERT INTO worker_commands(workspace_id,command_id,kind,payload_json,state,result_json,created_at) "
                   "VALUES(?,?,?,?,?,?,?)",
                   (workspace_id, "shutdown-complete", "shutdown", "{}", "completed",
                    json.dumps({"state": "stopped"}), now))

    report = worker.supervisor_status(root)
    assert report["state"] == "healthy"
    assert report["diagnoses"] == []


def test_supervisor_does_not_call_a_slow_live_worker_stuck(tmp_path):
    root = tmp_path / "repo"
    db_path = _init_workspace(root)
    workspace_id = worker._identity(root)
    marker = worker._pid_marker(os.getpid())
    now = worker._now()
    with sqlite3.connect(db_path) as db:
        db.execute("INSERT INTO managed_workers VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (workspace_id, "worker-live", str(db_path), "run-live", str(root), workspace_id,
                    os.getpid(), marker, now, now, now))
        db.execute("INSERT INTO managed_worker_runs VALUES(?,?,?,?,?,?)",
                   ("run-live", workspace_id, "digest", "running", now, now))
        db.execute("INSERT INTO worker_commands(workspace_id,command_id,kind,payload_json,state,created_at) "
                   "VALUES(?,?,?,?,?,?)", (workspace_id, "cmd-live", "start", "{}", "running", now))
    report = worker.supervisor_status(root)
    assert report["state"] == "healthy"
    assert report["diagnoses"] == []


def test_supervisor_reconciles_live_apl_run_before_reporting_stale_queue(tmp_path):
    root = tmp_path / "repo"
    db_path = _init_workspace(root)
    from agentflow.apl import SQLiteAuthorizedExecutionStore
    SQLiteAuthorizedExecutionStore(str(db_path))
    from agentflow.apl.persistence import SQLiteCycleStore
    SQLiteCycleStore(db_path)
    workspace_id = worker._identity(root)
    now = worker._now()
    operation_id = "op-inflight-start"
    run_id = "apl-run-inflight-start"
    contract_id = "contract-inflight-start"
    marker = worker._pid_marker(os.getpid())
    with sqlite3.connect(db_path) as db:
        db.execute("INSERT INTO apl_cycles VALUES(?,?,?,?)",
                   ("cycle-inflight", 1, 1, "{}"))
        db.execute("INSERT INTO apl_local_execution_contracts VALUES(?,?,?,?,?,?,?)",
                   (contract_id, operation_id, "cycle-inflight", "{}", "digest",
                    "active", now))
        db.execute(
            "INSERT INTO apl_authorized_runs(run_id,cycle_id,grant_id,binding_json,binding_digest,"
            "plan_json,plan_digest,status,started_at,reason,owner_pid,owner_marker) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (run_id, "cycle-inflight", contract_id, "{}", "binding", "{}", "plan",
             "running", now, "", os.getpid(), marker))
        db.execute("INSERT INTO managed_workers VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (workspace_id, "worker-inflight", str(db_path), operation_id,
                    str(root), workspace_id, os.getpid(), marker, now, now, now))
        db.execute("INSERT INTO managed_worker_runs VALUES(?,?,?,?,?,?)",
                   (operation_id, workspace_id, "start-digest", "queued", now, now))
        db.execute("INSERT INTO worker_commands(workspace_id,command_id,kind,payload_json,state,result_json,created_at) "
                   "VALUES(?,?,?,?,?,?,?)",
                   (workspace_id, "cmd-inflight", "start",
                    json.dumps({"operation_id": operation_id}), "queued",
                    json.dumps({"recovery_attempts": 1}), "2020-01-01T00:00:00+00:00"))

    assert worker._reconcile_active_run_mapping(root, "worker-inflight") == run_id
    status = worker.inspect(root)
    assert status["run"]["run_id"] == run_id
    assert status["run"]["apl"]["status"] == "running"
    assert status["supervisor"]["state"] == "healthy"
    with sqlite3.connect(db_path) as db:
        command_state, command_result = db.execute(
            "SELECT state,result_json FROM worker_commands WHERE command_id='cmd-inflight'").fetchone()
        managed_state = db.execute(
            "SELECT state FROM managed_worker_runs WHERE run_id=?", (run_id,)).fetchone()[0]
    assert command_state == "running"
    assert json.loads(command_result)["recovery_attempts"] == 1
    assert managed_state == "running"


def test_supervisor_limits_are_configurable_and_validated(monkeypatch):
    monkeypatch.setenv("AGENTFLOW_SUPERVISOR_MONITOR_SECONDS", "2")
    monkeypatch.setenv("AGENTFLOW_SUPERVISOR_RECOVERY_ATTEMPTS", "2")
    limits = worker.SupervisorLimits.from_environment()
    assert limits.monitor_seconds == 2
    assert limits.recovery_attempts == 2
    monkeypatch.setenv("AGENTFLOW_SUPERVISOR_HEARTBEAT_SECONDS", "bad")
    with pytest.raises(worker.WorkerError, match="worker_supervisor_limit_invalid"):
        worker.SupervisorLimits.from_environment()


@pytest.mark.parametrize(("delta", "expected"), [(-1, "grant_expired"), (120, "grant_expiring")])
def test_watchdog_detects_expiring_and_expired_grants(tmp_path, monkeypatch, delta, expected):
    root = tmp_path / "repo"
    db_path = _init_workspace(root)
    from agentflow.apl import SQLiteAuthorizedExecutionStore
    SQLiteAuthorizedExecutionStore(str(db_path))
    now = datetime.now(timezone.utc)
    expiry = (now + timedelta(seconds=delta)).isoformat()
    binding = {"expires_at": expiry, "executor_id": "codex", "executor_version": "1.2.3"}
    with sqlite3.connect(db_path) as db:
        db.execute("INSERT INTO apl_authorized_runs(run_id,cycle_id,grant_id,binding_json,binding_digest,"
                   "plan_json,plan_digest,status,started_at,reason) VALUES(?,?,?,?,?,?,?,?,?,?)",
                   ("watch-grant-run", "cycle", "grant", json.dumps(binding), "binding", "{}",
                    "plan", "running", now.isoformat(), ""))
    monkeypatch.setattr(worker, "_cli_version_drift", lambda *_: None)
    report = worker.supervisor_status(root, run_id="watch-grant-run", now=now)
    assert expected in {item["kind"] for item in report["diagnoses"]}


def test_watchdog_detects_cli_version_drift_on_pinned_run(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    db_path = _init_workspace(root)
    from agentflow.apl import SQLiteAuthorizedExecutionStore
    SQLiteAuthorizedExecutionStore(str(db_path))
    now = datetime.now(timezone.utc)
    binding = {"expires_at": (now + timedelta(hours=1)).isoformat(),
               "executor_id": "codex", "executor_version": "1.2.3"}
    with sqlite3.connect(db_path) as db:
        db.execute("INSERT INTO apl_authorized_runs(run_id,cycle_id,grant_id,binding_json,binding_digest,"
                   "plan_json,plan_digest,status,started_at,reason) VALUES(?,?,?,?,?,?,?,?,?,?)",
                   ("watch-drift-run", "cycle", "grant", json.dumps(binding), "binding", "{}",
                    "plan", "running", now.isoformat(), ""))
    monkeypatch.setattr(worker, "_cli_version_drift", lambda *_: "executor_version_drift")
    report = worker.supervisor_status(root, run_id="watch-drift-run", now=now)
    diagnosis = next(item for item in report["diagnoses"] if item["kind"] == "cli_version_drift")
    assert diagnosis["role"] == "executor"
    assert diagnosis["executor_id"] == "codex"
    assert report["state"] == "blocked"


def test_recovery_preserves_ifr_intervention_instead_of_replaying(tmp_path):
    root = tmp_path / "repo"
    db_path = _init_workspace(root)
    from agentflow.apl import SQLiteAuthorizedExecutionStore
    SQLiteAuthorizedExecutionStore(str(db_path))
    workspace_id = worker._identity(root)
    now = worker._now()
    with sqlite3.connect(db_path) as db:
        db.execute("INSERT INTO managed_workers VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (workspace_id, "worker-new", str(db_path), "run-blocked", str(root), workspace_id,
                    os.getpid(), worker._pid_marker(os.getpid()), now, now, now))
        db.execute("INSERT INTO managed_worker_runs VALUES(?,?,?,?,?,?)",
                   ("run-blocked", workspace_id, "digest", "running", now, now))
        db.execute("INSERT INTO apl_authorized_runs(run_id,cycle_id,grant_id,binding_json,binding_digest,plan_json,plan_digest,status,started_at,reason) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?)",
                   ("run-blocked", "cycle-blocked", "grant-blocked", "{}", "binding", "{}", "plan",
                    "blocked", now, "ifr_intervention_required"))
        db.execute("INSERT INTO worker_commands(workspace_id,command_id,kind,payload_json,state,created_at) "
                   "VALUES(?,?,?,?,?,?)", (workspace_id, "cmd-blocked", "resume",
                   json.dumps({"run_id": "run-blocked", "root": str(root)}), "running", now))
        db.execute("INSERT INTO apl_authorized_run_events(run_id,job_id,event_type,payload_json,occurred_at) "
                   "VALUES(?,?,?,?,?)", ("run-blocked", "plan-command", "ifr.escalated",
                   json.dumps({"decision": {"reason_code": "evaluation_inconclusive_requires_evidence"},
                               "diagnosis": {"failure_code": "evidence_evaluation_inconclusive",
                                             "effect_state": "effects_possible"}}), now))
    worker._recover_interrupted_commands(root, "worker-new")
    with sqlite3.connect(db_path) as db:
        state, result = db.execute("SELECT state,result_json FROM worker_commands WHERE command_id='cmd-blocked'").fetchone()
    assert state == "failed"
    assert json.loads(result)["reason"] == "ifr_intervention_required_preserved"
    report = worker.supervisor_status(root, run_id="run-blocked")
    finding = next(item for item in report["diagnoses"]
                   if item["kind"] == "ifr_intervention_required")
    assert finding["job_id"] == "plan-command"
    assert finding["reason_code"] == "evaluation_inconclusive_requires_evidence"
    assert finding["effect_state"] == "effects_possible"


def test_recovery_does_not_interrupt_a_live_inference(tmp_path):
    root = tmp_path / "repo"
    db_path = _init_workspace(root)
    from agentflow.apl import SQLiteAuthorizedExecutionStore
    SQLiteAuthorizedExecutionStore(str(db_path))
    workspace_id = worker._identity(root)
    now = worker._now()
    with sqlite3.connect(db_path) as db:
        db.execute("INSERT INTO managed_workers VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (workspace_id, "worker-new", str(db_path), "run-live", str(root), workspace_id,
                    os.getpid(), worker._pid_marker(os.getpid()), now, now, now))
        db.execute("INSERT INTO apl_authorized_runs(run_id,cycle_id,grant_id,binding_json,binding_digest,plan_json,plan_digest,status,started_at,reason,owner_pid,owner_marker) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                   ("run-live", "cycle-live", "grant-live", "{}", "binding", "{}", "plan",
                    "running", now, "", os.getpid(), worker._pid_marker(os.getpid())))
        db.execute("INSERT INTO worker_commands(workspace_id,command_id,kind,payload_json,state,created_at) "
                   "VALUES(?,?,?,?,?,?)", (workspace_id, "cmd-resume", "resume",
                   json.dumps({"run_id": "run-live", "root": str(root)}), "running", now))
    worker._recover_interrupted_commands(root, "worker-new")
    with sqlite3.connect(db_path) as db:
        state = db.execute("SELECT state FROM worker_commands WHERE command_id='cmd-resume'").fetchone()[0]
    assert state == "running"


def test_recovery_requeues_idempotent_cancel(tmp_path):
    root = tmp_path / "repo"
    db_path = _init_workspace(root)
    from agentflow.apl import SQLiteAuthorizedExecutionStore
    SQLiteAuthorizedExecutionStore(str(db_path))
    workspace_id = worker._identity(root)
    now = worker._now()
    with sqlite3.connect(db_path) as db:
        db.execute("INSERT INTO managed_workers VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (workspace_id, "worker-new", str(db_path), "run-cancel", str(root), workspace_id,
                    os.getpid(), worker._pid_marker(os.getpid()), now, now, now))
        db.execute("INSERT INTO apl_authorized_runs(run_id,cycle_id,grant_id,binding_json,binding_digest,plan_json,plan_digest,status,started_at,reason) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?)",
                   ("run-cancel", "cycle-cancel", "grant-cancel", "{}", "binding", "{}", "plan",
                    "running", now, ""))
        db.execute("INSERT INTO worker_commands(workspace_id,command_id,kind,payload_json,state,created_at) "
                   "VALUES(?,?,?,?,?,?)", (workspace_id, "cmd-cancel", "cancel",
                   json.dumps({"run_id": "run-cancel", "root": str(root)}), "running", now))
    worker._recover_interrupted_commands(root, "worker-new")
    with sqlite3.connect(db_path) as db:
        state, result = db.execute("SELECT state,result_json FROM worker_commands WHERE command_id='cmd-cancel'").fetchone()
    assert state == "queued"
    assert json.loads(result)["recovery_attempts"] == 1


def test_recovery_stops_after_attempt_limit(tmp_path):
    root = tmp_path / "repo"
    db_path = _init_workspace(root)
    from agentflow.apl import SQLiteAuthorizedExecutionStore
    SQLiteAuthorizedExecutionStore(str(db_path))
    workspace_id = worker._identity(root)
    now = worker._now()
    with sqlite3.connect(db_path) as db:
        db.execute("INSERT INTO managed_workers VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (workspace_id, "worker-new", str(db_path), "run-cancel", str(root), workspace_id,
                    os.getpid(), worker._pid_marker(os.getpid()), now, now, now))
        db.execute("INSERT INTO apl_authorized_runs(run_id,cycle_id,grant_id,binding_json,binding_digest,plan_json,plan_digest,status,started_at,reason) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?)",
                   ("run-cancel", "cycle-cancel", "grant-cancel", "{}", "binding", "{}", "plan",
                    "running", now, ""))
        db.execute("INSERT INTO worker_commands(workspace_id,command_id,kind,payload_json,state,result_json,created_at) "
                   "VALUES(?,?,?,?,?,?,?)", (workspace_id, "cmd-cancel", "cancel",
                   json.dumps({"run_id": "run-cancel", "root": str(root)}), "running",
                   json.dumps({"recovery_attempts": 3}), now))
    worker._recover_interrupted_commands(root, "worker-new")
    with sqlite3.connect(db_path) as db:
        state, result = db.execute("SELECT state,result_json FROM worker_commands WHERE command_id='cmd-cancel'").fetchone()
    assert state == "failed"
    assert json.loads(result)["reason"] == "recovery_attempt_limit_exhausted"


def test_worker_launch_idempotency_and_survives_client_exit(tmp_path):
    root = tmp_path / "repo"
    db_path = _init_workspace(root)
    op_id = "op-e2e-1"
    argv = ["start", "Echo hello", "--path", str(root), "--operation-id", op_id, "--managed"]

    first = worker.launch(root, argv, operation_id=op_id)
    assert first["detached"] is True
    assert first["run_id"] == op_id
    worker_id = first["worker_id"]
    assert worker_id.startswith("af-worker-")

    # Idempotent re-launch with same operation_id reuses the run without duplicating
    second = worker.launch(root, argv, operation_id=op_id)
    assert second["reused"] is True
    assert second["run_id"] == op_id

    status = worker.inspect(root, op_id)
    assert status is not None
    assert status["active"] is True
    assert status["worker_id"] == worker_id
    assert status["state_db"] == str(db_path)
    assert status["mapped_run_id"] == op_id

    # Mark the synthetic queued operation terminal before requesting idle shutdown.
    with sqlite3.connect(db_path) as db:
        db.execute("UPDATE managed_worker_runs SET state='completed' WHERE run_id=?", (op_id,))
        db.execute("UPDATE worker_commands SET state='completed' WHERE kind='start' AND workspace_id=?",
                   (worker._identity(root),))
    # Normal fixture cleanup uses the same fenced shutdown command as production.
    worker.request_stop(root)
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        current = worker.inspect(root)
        if current is None or not current["active"]:
            break
        time.sleep(0.05)
    assert current is None or not current["active"]


def test_worker_recovery_requeues_only_proven_safe_interrupted_start(tmp_path):
    root = tmp_path / "recovery-repo"
    db_path = _init_workspace(root)
    from agentflow.apl import SQLiteAuthorizedExecutionStore
    SQLiteAuthorizedExecutionStore(str(db_path))
    workspace_id = worker._identity(root)
    operation_id = "interrupted-safe-start"
    command_id = "interrupted-safe-command"
    now = worker._now()
    with sqlite3.connect(db_path) as db:
        db.execute("INSERT INTO managed_workers VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (workspace_id, "dead-worker", str(db_path), operation_id, str(root),
                    workspace_id, 99999999, "dead-marker", now, now, now))
        db.execute("INSERT INTO managed_worker_runs VALUES(?,?,?,?,?,?)",
                   (operation_id, workspace_id, "start-digest", "running", now, now))
        db.execute("INSERT INTO worker_commands(workspace_id,command_id,kind,payload_json,state,result_json,created_at) "
                   "VALUES(?,?,?,?,?,?,?)",
                   (workspace_id, command_id, "start", json.dumps({"operation_id": operation_id,
                    "root": str(root), "workspace_id": workspace_id,
                    "start_digest": "start-digest"}), "running", "{}", now))
    worker._recover_interrupted_commands(root, "replacement-worker")
    with sqlite3.connect(db_path) as db:
        state, result = db.execute("SELECT state,result_json FROM worker_commands WHERE command_id=?",
                                   (command_id,)).fetchone()
        managed = db.execute("SELECT state FROM managed_worker_runs WHERE run_id=?",
                             (operation_id,)).fetchone()[0]
    assert state == "queued"
    assert json.loads(result)["recovery_attempts"] == 1
    assert managed == "running"


def test_worker_recovery_replays_paused_boundary_resume_without_completed_task_dispatch(
        tmp_path):
    """A detached replacement Worker resumes APL only from a proven task boundary."""
    from dataclasses import replace
    from test_apl_authorized_execution import _grant, _snapshot
    from agentflow.apl.authorized_execution import SQLiteAuthorizedExecutionStore
    from agentflow.apl.failure_recovery import QualityResult
    from agentflow.apl.contracts import ExecutionOutcome
    from agentflow.apl.persistence import SQLiteCycleStore
    from agentflow.state.sqlite import now as state_now

    root = tmp_path / "paused-resume-recovery"
    db_path = _init_workspace(root)
    workspace_id = worker._identity(root)
    snapshot = _snapshot()
    grant = replace(_grant(snapshot), workspace_id=workspace_id,
                    workspace_path=str(root.resolve()),
                    workspace_identity_digest="sha256:" + "a" * 64)
    cycles = SQLiteCycleStore(str(db_path))
    cycles.create(snapshot)
    runs = SQLiteAuthorizedExecutionStore(str(db_path))
    run_id = runs.create(cycle_id=snapshot.cycle_id, grant=grant, snapshot=snapshot)

    # Persist a genuinely completed first checkpoint before pausing the run.
    first = snapshot.jobs[0]
    checkpoint_time = state_now()
    reservation = runs.reserve_next(run_id, first, grant=grant, now=checkpoint_time)
    runs.mark_running(run_id, first.job_id, now=checkpoint_time)
    accepted = ExecutionOutcome("succeeded", "first task accepted",
        ({"passed": True, "checkpoint": "first"},), progress_key=reservation["operation_id"])
    runs.record_outcome(run_id, first.job_id, accepted, validated=True,
        elapsed_seconds=0.01, now=checkpoint_time, quality_result=QualityResult.PASS,
        budget_currency=grant.budget_policy.currency)
    runs.finish(run_id, status="blocked", reason="paused_at_task_boundary", now=checkpoint_time)

    now = worker._now()
    command_id = "interrupted-resume-command"
    request = {"root": str(root.resolve()), "run_id": run_id}
    with sqlite3.connect(db_path) as db:
        db.execute("INSERT INTO managed_workers VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (workspace_id, "dead-paused-worker", str(db_path), run_id, str(root.resolve()),
             workspace_id, 99999999, "dead-marker", now, now, now))
        db.execute("INSERT INTO managed_worker_runs VALUES(?,?,?,?,?,?)",
            (run_id, workspace_id, runs.load(run_id)["binding_digest"], "running", now, now))
        db.execute("INSERT INTO worker_commands(workspace_id,command_id,kind,payload_json,state,result_json,created_at) "
                   "VALUES(?,?,?,?,?,?,?)",
            (workspace_id, command_id, "resume", json.dumps(request), "running", "{}", now))

    fixture_dir = root / ".agentflow" / "paused-resume-fixture"
    fixture_dir.mkdir()
    profile = fixture_dir / "profile"
    for directory in (profile, fixture_dir / "appdata", fixture_dir / "localappdata"):
        directory.mkdir(exist_ok=True)
    import pickle
    (fixture_dir / "apl-fixture.pkl").write_bytes(pickle.dumps((snapshot, grant)))
    (fixture_dir / "sitecustomize.py").write_text(
        "import os, pickle, sys\n"
        "if os.environ.get('AGENTFLOW_PAUSED_RESUME_FIXTURE') == '1':\n"
        " import agentflow.cli as cli\n"
        " _original_main = cli.main\n"
        " def _fixture_main(argv=None):\n"
        "  args = list(sys.argv[1:] if argv is None else argv)\n"
        "  if len(args) >= 4 and args[:2] == ['apl', 'run-resume']:\n"
        "   from test_apl_authorized_execution import EvidenceValidator, GrantResolver, SyntheticExecutor\n"
        "   from agentflow.apl.authorized_execution import AuthorizedExecutionController, SQLiteAuthorizedExecutionStore\n"
        "   from agentflow.apl.persistence import SQLiteCycleStore\n"
        "   root = os.path.abspath(args[args.index('--path') + 1])\n"
        "   run_id = args[args.index('--run-id') + 1]\n"
        "   db_path = os.path.join(root, '.agentflow', 'state.sqlite3')\n"
        "   snapshot, grant = pickle.loads(open(os.environ['AGENTFLOW_PAUSED_RESUME_FIXTURE_DATA'], 'rb').read())\n"
        "   cycles = SQLiteCycleStore(str(db_path))\n"
        "   runs = SQLiteAuthorizedExecutionStore(str(db_path), initialize=False)\n"
        "   runner = AuthorizedExecutionController(cycle_store=cycles, execution_store=runs, grant_resolver=GrantResolver(grant), executor=SyntheticExecutor(), evidence_validator=EvidenceValidator())\n"
        "   result = runner.resume(run_id)\n"
        "   return 0 if result['status'] == 'completed' else 1\n"
        "  return _original_main(args)\n"
        " cli.main = _fixture_main\n", encoding="utf-8")
    env = os.environ.copy()
    env.update({
        "PYTHONPATH": os.pathsep.join((str(fixture_dir),
            str(Path(__file__).resolve().parents[1] / "src"),
            str(Path(__file__).resolve().parent))),
        "AGENTFLOW_PAUSED_RESUME_FIXTURE": "1",
        "AGENTFLOW_PAUSED_RESUME_FIXTURE_DATA": str(fixture_dir / "apl-fixture.pkl"),
        "HOME": str(profile), "USERPROFILE": str(profile),
        "APPDATA": str(fixture_dir / "appdata"),
        "LOCALAPPDATA": str(fixture_dir / "localappdata"),
    })
    for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GOOGLE_API_KEY",
                "GEMINI_API_KEY", "GOOGLE_APPLICATION_CREDENTIALS", "AZURE_OPENAI_API_KEY"):
        env.pop(key, None)

    process = subprocess.Popen([sys.executable, "-m", "agentflow.worker", "serve",
                                str(root), "replacement-paused-worker"],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, env=env)
    try:
        deadline = time.monotonic() + 60
        command_state = None
        while time.monotonic() < deadline:
            with sqlite3.connect(db_path) as db:
                row = db.execute("SELECT state,result_json FROM worker_commands WHERE command_id=?",
                                 (command_id,)).fetchone()
            if row and row[0] in {"completed", "failed"}:
                command_state = row[0]
                break
            if process.poll() is not None:
                break
            time.sleep(0.1)
        assert command_state == "completed", row
        assert process.poll() is None
    finally:
        status = worker.inspect(root)
        if status and status["active"]:
            worker.request_stop(root)
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            process.terminate()
            process.wait(timeout=5)
        assert process.returncode == 0

    state = runs.load(run_id)
    assert state["status"] == "completed"
    assert [(task["job_id"], task["status"], task["attempts"])
            for task in state["tasks"]] == [("first", "completed", 1), ("second", "completed", 1)]
    assert [task["job_id"] for task in state["tasks"] if task["attempts"] > 0] == ["first", "second"]
    assert all(task["attempts"] == 1 for task in state["tasks"])
    with sqlite3.connect(db_path) as db:
        command, result_json = db.execute(
            "SELECT state,result_json FROM worker_commands WHERE command_id=?",
            (command_id,)).fetchone()
        recovered_events = db.execute(
            "SELECT COUNT(*) FROM live_execution_events WHERE event_type=? AND run_id=?",
            ("worker_command_requeued_after_interruption", run_id)).fetchone()[0]
    assert command == "completed"
    assert json.loads(result_json)["exit_code"] == 0
    assert recovered_events == 1


def test_replacement_worker_recovers_safe_interrupted_start_and_dispatches_once(tmp_path):
    from test_execution_roles import workspace as role_workspace, proposed as role_plan
    from test_apl_initial_planning import create_context
    from agentflow.apl.authorized_execution import SQLiteAuthorizedExecutionStore

    root = role_workspace(tmp_path)
    db_path = _init_workspace(root)
    SQLiteAuthorizedExecutionStore(str(db_path))
    objective = "Recover a safe interrupted synthetic operation"
    plan = role_plan(create_context(root, objective))
    operation_id = "recovery-e2e-operation"
    command_id = "recovery-e2e-command"
    workspace_id = worker._identity(root)
    start_digest = __import__("hashlib").sha256(
        json.dumps({"root": str(root.resolve()), "operation_id": operation_id},
                   sort_keys=True).encode()).hexdigest()
    argv = ["start", objective, "--path", str(root), "--operation-id", operation_id,
            "--orchestrator-agent", "antigravity", "--executor-agent", "gemini",
            "--reviewer-agent", "antigravity"]
    now = worker._now()
    request = {"root": str(root.resolve()), "argv": argv, "operation_id": operation_id,
               "workspace_id": workspace_id, "start_digest": start_digest}
    with sqlite3.connect(db_path) as db:
        db.execute("INSERT INTO managed_workers VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (workspace_id, "dead-test-worker", str(db_path), operation_id,
                    str(root.resolve()), workspace_id, 99999999, "dead-marker", now, now, now))
        db.execute("INSERT INTO managed_worker_runs VALUES(?,?,?,?,?,?)",
                   (operation_id, workspace_id, start_digest, "running", now, now))
        db.execute("INSERT INTO worker_commands(workspace_id,command_id,kind,payload_json,state,result_json,created_at) "
                   "VALUES(?,?,?,?,?,?,?)",
                   (workspace_id, command_id, "start", json.dumps(request), "running", "{}", now))

    fixture_dir = root / ".agentflow" / "worker-recovery-fixture"
    fixture_dir.mkdir()
    profile = fixture_dir / "profile"
    for directory in (profile, fixture_dir / "appdata", fixture_dir / "localappdata",
                      fixture_dir / "codex-home"):
        directory.mkdir(exist_ok=True)
    sitecustomize = fixture_dir / "sitecustomize.py"
    sitecustomize.write_text(
        "import json, os, sys\n"
        "if os.environ.get('AGENTFLOW_SYNTHETIC_WORKER_RECOVERY') == '1':\n"
        " import agentflow.agents.factory as factory\n"
        " sys.path.insert(0, os.environ['AGENTFLOW_SYNTHETIC_TESTS'])\n"
        " from test_execution_roles import fake_registry\n"
        " factory.create_registry = lambda: fake_registry(\n"
        "  json.loads(os.environ['AGENTFLOW_SYNTHETIC_PLAN']), [])\n",
        encoding="utf-8")
    env = os.environ.copy()
    env.update({
        "PYTHONPATH": os.pathsep.join((str(fixture_dir),
            str(Path(__file__).resolve().parents[1] / "src"),
            str(Path(__file__).resolve().parent))),
        "AGENTFLOW_SYNTHETIC_WORKER_RECOVERY": "1",
        "AGENTFLOW_SYNTHETIC_TESTS": str(Path(__file__).resolve().parent),
        "AGENTFLOW_SYNTHETIC_PLAN": json.dumps(plan),
        "HOME": str(profile), "USERPROFILE": str(profile),
        "APPDATA": str(fixture_dir / "appdata"),
        "LOCALAPPDATA": str(fixture_dir / "localappdata"),
        "CODEX_HOME": str(fixture_dir / "codex-home"),
    })
    for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GOOGLE_API_KEY",
                "GEMINI_API_KEY", "GOOGLE_APPLICATION_CREDENTIALS",
                "AZURE_OPENAI_API_KEY"):
        env.pop(key, None)

    process = subprocess.Popen([sys.executable, "-m", "agentflow.worker", "serve",
                                str(root), "replacement-test-worker"],
                               stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, env=env)
    try:
        deadline = time.monotonic() + 60
        command_state = "running"
        while time.monotonic() < deadline:
            with sqlite3.connect(db_path) as db:
                row = db.execute("SELECT state,result_json FROM worker_commands WHERE command_id=?",
                                 (command_id,)).fetchone()
            if row and row[0] in {"completed", "failed"}:
                command_state = row[0]
                break
            if process.poll() is not None:
                break
            time.sleep(0.1)
        assert command_state == "completed", row
        assert process.poll() is None
        run = SQLiteAuthorizedExecutionStore(str(db_path), initialize=False).run_for_contract(
            SQLiteAuthorizedExecutionStore(str(db_path), initialize=False)
            .local_contract_for_operation(operation_id)[0].contract_id)
        assert run["status"] == "completed"
        assert all(task["status"] == "completed" and task["attempts"] == 1
                   for task in run["tasks"])
        with sqlite3.connect(db_path) as db:
            starts = db.execute("SELECT COUNT(*) FROM worker_commands WHERE workspace_id=? AND kind='start'",
                                (workspace_id,)).fetchone()[0]
            requeues = db.execute("SELECT COUNT(*) FROM live_execution_events WHERE event_type=? AND run_id=?",
                                  ("worker_command_requeued_after_interruption", operation_id)).fetchone()[0]
        assert starts == 1
        assert requeues == 1
    finally:
        status = worker.inspect(root)
        if status and status["active"]:
            worker.request_stop(root)
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            process.terminate()
            process.wait(timeout=5)
        assert process.returncode == 0


def test_worker_launch_initializes_operational_state_on_fresh_workspace(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from agentflow.runtime.local import LocalRuntime

    root = tmp_path / "fresh-repo"
    root.mkdir()
    (root / ".agentflow").mkdir()
    operation_id = "first-managed-operation"
    spawn_options = {}

    def start_worker(command, **_options):
        spawn_options.update(_options)
        worker_id = command[-1]
        worker._record_worker(root, worker._identity(root), worker_id,
                              os.getpid(), worker._pid_marker(os.getpid()))
        return SimpleNamespace(pid=os.getpid(), poll=lambda: None)

    monkeypatch.setattr(worker.subprocess, "Popen", start_worker)
    monkeypatch.setattr(worker, "_pid_alive", lambda *_args: True)

    result = worker.launch(
        root,
        ["run", "first request", "--path", str(root), "--operation-id", operation_id],
        operation_id=operation_id,
    )

    db_path = root / ".agentflow" / "state.sqlite3"
    assert db_path.is_file()
    assert result["state"] == "queued"
    if os.name == "nt":
        expected = (worker.subprocess.DETACHED_PROCESS
                    | worker.subprocess.CREATE_NEW_PROCESS_GROUP
                    | worker.subprocess.CREATE_BREAKAWAY_FROM_JOB)
        assert spawn_options["creationflags"] & expected == expected
    with sqlite3.connect(db_path) as db:
        state = db.execute(
            "SELECT state FROM managed_worker_runs WHERE run_id=?", (operation_id,)
        ).fetchone()[0]
    assert state == "queued"


def test_managed_resume_launch_deduplicates_queued_start_command(tmp_path, monkeypatch):
    root = tmp_path / "resume-repo"
    db_path = _init_workspace(root)
    workspace_id = worker._identity(root)
    now = worker._now()
    with sqlite3.connect(db_path) as db:
        db.execute("INSERT INTO managed_workers VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                   (workspace_id, "resume-worker", str(db_path), "run-resume", str(root),
                    workspace_id, os.getpid(), worker._pid_marker(os.getpid()), now, now, now))
        db.execute("INSERT INTO managed_worker_runs VALUES(?,?,?,?,?,?)",
                   ("run-resume", workspace_id, "stable-digest", "blocked", now, now))
    argv = ["apl", "run-resume", "--path", str(root), "--run-id", "run-resume"]
    first = worker.launch(root, argv, operation_id="run-resume")
    second = worker.launch(root, argv, operation_id="run-resume")
    assert first["state"] == "queued"
    assert second["reused"] is True
    with sqlite3.connect(db_path) as db:
        commands = db.execute(
            "SELECT COUNT(*) FROM worker_commands WHERE kind='start' AND state='queued'"
        ).fetchone()[0]
    assert commands == 1


def test_managed_resume_adopts_integrity_checked_apl_run_without_worker_mapping(tmp_path, monkeypatch):
    from dataclasses import replace
    from types import SimpleNamespace
    from test_apl_authorized_execution import _grant, _snapshot
    from agentflow.apl.authorized_execution import SQLiteAuthorizedExecutionStore

    root = tmp_path / "legacy-apl-repo"
    db_path = _init_workspace(root)
    workspace_id = worker._identity(root)
    snapshot = _snapshot()
    grant = replace(_grant(snapshot), workspace_id=workspace_id,
                    workspace_path=str(root.resolve()),
                    workspace_identity_digest="sha256:" + "e" * 64)
    run_id = SQLiteAuthorizedExecutionStore(str(db_path)).create(
        cycle_id=snapshot.cycle_id, grant=grant, snapshot=snapshot)
    from agentflow.runtime.local import LocalRuntime  # load annotations before stubbing Popen

    def start_worker(command, **_options):
        worker_id = command[-1]
        worker._record_worker(root, workspace_id, worker_id, os.getpid(),
                              worker._pid_marker(os.getpid()))
        return SimpleNamespace(pid=os.getpid(), poll=lambda: None)

    monkeypatch.setattr(worker.subprocess, "Popen", start_worker)
    result = worker.launch(root, ["apl", "run-resume", "--path", str(root),
                                  "--run-id", run_id], operation_id=run_id)
    assert result["run_id"] == run_id
    with sqlite3.connect(db_path) as db:
        mapped = db.execute("SELECT start_digest,state FROM managed_worker_runs WHERE run_id=?",
                            (run_id,)).fetchone()
        command = db.execute("SELECT state,payload_json FROM worker_commands WHERE kind='start'").fetchone()
    expected_digest = SQLiteAuthorizedExecutionStore(str(db_path), initialize=False).load(run_id)["binding_digest"]
    assert mapped == (expected_digest, "queued")
    assert command[0] == "queued"
    assert json.loads(command[1])["operation_id"] == run_id


def test_managed_start_initializes_apl_schema_before_contract_lookup(tmp_path, monkeypatch):
    from types import SimpleNamespace

    root = tmp_path / "fresh-repo"
    state_dir = root / ".agentflow"
    state_dir.mkdir(parents=True)
    db_path = state_dir / "state.sqlite3"
    _init_workspace(root)
    operation_id = "first-start-operation"
    request = {
        "root": str(root),
        "operation_id": operation_id,
        "argv": ["run", "first request", "--operation-id", operation_id],
        "workspace_id": worker._identity(root),
        "start_digest": "stable-start-digest",
    }
    command_id = "start-command"
    with sqlite3.connect(db_path) as db:
        db.execute(
            "INSERT INTO worker_commands(workspace_id,command_id,kind,payload_json,state,created_at) "
            "VALUES(?,?,?,?,?,?)",
            (request["workspace_id"], command_id, "start", json.dumps(request), "running", worker._now()),
        )
    monkeypatch.setattr(worker.subprocess, "Popen", lambda *_args, **_kwargs: SimpleNamespace(wait=lambda: 2))

    worker._run_managed_command(db_path, command_id, "start", request)

    with sqlite3.connect(db_path) as db:
        tables = {row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        state = db.execute("SELECT state FROM worker_commands WHERE command_id=?", (command_id,)).fetchone()[0]
    assert {"apl_authorized_runs", "apl_local_execution_contracts"} <= tables
    assert state == "completed"


def _pause_fixture(root: Path, run_id: str, status: str, task_status: str) -> Path:
    db_path = _init_workspace(root)
    from agentflow.apl import SQLiteAuthorizedExecutionStore
    SQLiteAuthorizedExecutionStore(str(db_path))
    workspace_id = worker._identity(root)
    now = worker._now()
    with sqlite3.connect(db_path) as db:
        db.execute(
            "INSERT INTO apl_authorized_runs(run_id,cycle_id,grant_id,binding_json,binding_digest,"
            "plan_json,plan_digest,status,started_at,reason) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (run_id, "cycle-" + run_id, "grant-" + run_id, "{}", "binding", "{}", "plan",
             status, now, ""),
        )
        db.execute(
            "INSERT INTO apl_authorized_run_tasks(run_id,job_id,status,operation_id,updated_at) "
            "VALUES(?,?,?,?,?)", (run_id, "task", task_status, "op-" + run_id, now),
        )
        db.execute(
            "INSERT INTO worker_commands(workspace_id,command_id,kind,payload_json,state,created_at) "
            "VALUES(?,?,?,?,?,?)",
            (workspace_id, "pause-" + run_id, "pause",
             json.dumps({"root": str(root), "run_id": run_id}), "running", now),
        )
    return db_path


def test_pause_waits_for_task_boundary_then_pauses(tmp_path):
    root = tmp_path / "repo"
    run_id = "running-pause"
    db_path = _pause_fixture(root, run_id, "running", "running")

    assert worker._process_pause_command(db_path, worker._identity(root), "pause-" + run_id, run_id) is False
    with sqlite3.connect(db_path) as db:
        db.execute("UPDATE apl_authorized_run_tasks SET status='completed' WHERE run_id=?", (run_id,))

    assert worker._process_pause_command(db_path, worker._identity(root), "pause-" + run_id, run_id) is True
    with sqlite3.connect(db_path) as db:
        run = db.execute("SELECT status,reason FROM apl_authorized_runs WHERE run_id=?", (run_id,)).fetchone()
        command = db.execute("SELECT state,result_json FROM worker_commands WHERE command_id=?",
                             ("pause-" + run_id,)).fetchone()
    assert run == ("blocked", "paused_at_task_boundary")
    assert command[0] == "completed"
    assert json.loads(command[1])["paused"] is True


def test_late_pause_of_terminal_run_finishes_as_noop(tmp_path):
    root = tmp_path / "repo"
    run_id = "completed-pause"
    db_path = _pause_fixture(root, run_id, "completed", "completed")

    assert worker._process_pause_command(db_path, worker._identity(root), "pause-" + run_id, run_id) is True
    with sqlite3.connect(db_path) as db:
        run = db.execute("SELECT status,reason FROM apl_authorized_runs WHERE run_id=?", (run_id,)).fetchone()
        command = db.execute("SELECT state,result_json FROM worker_commands WHERE command_id=?",
                             ("pause-" + run_id,)).fetchone()
    assert run == ("completed", "")
    assert command[0] == "completed"
    assert json.loads(command[1]) == {"paused": False, "reason": "run_terminal", "run_status": "completed"}


def test_mcp_stdio_handoff_between_two_clients(tmp_path):
    from test_execution_roles import workspace as synthetic_workspace
    from test_apl_initial_planning import proposed as synthetic_plan
    from agentflow.apl.authorized_execution import SQLiteAuthorizedExecutionStore

    objective = "Implement a synthetic MCP handoff feature"
    root = synthetic_workspace(tmp_path)
    _init_workspace(root)
    fixture_plan = synthetic_plan(None)
    fixture_plan["tasks"].extend([
        {"id": "integration", "title": "Exercise integration behavior",
         "description": "Run a dependent integration check.",
         "depends_on": ["verification"], "paths": ["tests"],
         "acceptance_criteria": [{"id": "integration-check", "description": "Integration check passes."}],
         "artifact_checks": [{"criterion_id": "integration-check", "path": "tests/test_requested.py", "kind": "exists", "expected": ""}]},
        {"id": "final-review", "title": "Confirm final result",
         "description": "Validate the integrated result.",
         "depends_on": ["integration"], "paths": ["src", "tests"],
         "acceptance_criteria": [{"id": "final-check", "description": "Final acceptance evidence exists."}],
         "artifact_checks": [{"criterion_id": "final-check", "path": "tests/test_requested.py", "kind": "exists", "expected": ""}]},
    ])
    fixture_dir = root / ".agentflow" / "synthetic-python"
    fixture_dir.mkdir(parents=True)
    tests_dir = Path(__file__).resolve().parent
    source_dir = Path(__file__).resolve().parents[1] / "src"
    sitecustomize = fixture_dir / "sitecustomize.py"
    sitecustomize.write_text(
        "import os, sys\n"
        "if (os.environ.get('AGENTFLOW_SYNTHETIC_MCP_TEST') == '1'\n"
        " and ((os.environ.get('AGENTFLOW_MANAGED_OPERATION') and sys.argv[0] == '-c')\n"
        "      or sys.argv[0].replace('\\\\', '/').endswith('/agentflow/worker.py'))):\n"
        " import agentflow.agents.factory as factory\n"
        " def synthetic_registry():\n"
        "  sys.path.insert(0, os.environ['AGENTFLOW_SYNTHETIC_TESTS'])\n"
        "  from pathlib import Path\n"
        "  from test_execution_roles import fake_registry\n"
        "  from agentflow.apl.initial_planning import create_context\n"
        "  root = Path(os.environ['AGENTFLOW_SYNTHETIC_WORKSPACE'])\n"
        "  context = create_context(root, os.environ['AGENTFLOW_SYNTHETIC_OBJECTIVE'])\n"
        "  from json import loads\n"
        "  plan_data = loads(os.environ['AGENTFLOW_SYNTHETIC_PLAN'])\n"
        "  return fake_registry(plan_data, [])\n"
        " factory.create_registry = synthetic_registry\n",
        encoding="utf-8",
    )
    env = os.environ.copy()
    profile = fixture_dir / "profile"
    for directory in (profile, fixture_dir / "appdata", fixture_dir / "localappdata",
                      fixture_dir / "codex-home"):
        directory.mkdir(exist_ok=True)
    env.update({
        "PYTHONPATH": os.pathsep.join((str(fixture_dir), str(source_dir), str(tests_dir))),
        # Git Review's provider CLI receives only the isolated worker PATH.
        # Expose the fixture's Python executable explicitly so the reviewer
        # can run commands inside its operational workspace.
        "PATH": os.pathsep.join((str(Path(sys.executable).parent), os.environ.get("PATH", ""))),
        "AGENTFLOW_SYNTHETIC_MCP_TEST": "1",
        "AGENTFLOW_SYNTHETIC_TESTS": str(tests_dir),
        "AGENTFLOW_SYNTHETIC_WORKSPACE": str(root),
        "AGENTFLOW_SYNTHETIC_OBJECTIVE": objective,
        "AGENTFLOW_SYNTHETIC_PLAN": json.dumps(fixture_plan),
        "HOME": str(profile), "USERPROFILE": str(profile),
        "APPDATA": str(fixture_dir / "appdata"),
        "LOCALAPPDATA": str(fixture_dir / "localappdata"),
        "CODEX_HOME": str(fixture_dir / "codex-home"),
    })
    # The process tree is test-owned and uses only local synthetic adapters.
    for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "GOOGLE_API_KEY",
                "GEMINI_API_KEY", "GOOGLE_APPLICATION_CREDENTIALS",
                "AZURE_OPENAI_API_KEY"):
        env.pop(key, None)

    server = [sys.executable, "-c", "import sys; from agentflow.cli import main; raise SystemExit(main(sys.argv[1:]))",
              "mcp", "--path", str(root)]
    worker_pid = None
    c1 = subprocess.Popen(server, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=env)
    try:
        init_res = _mcp_rpc(c1, 1, "initialize", {})
        assert init_res["result"]["serverInfo"]["name"] == "agentflow"
        tools_res = _mcp_rpc(c1, 2, "tools/list", {})
        tool_names = {t["name"] for t in tools_res["result"]["tools"]}
        assert {"agentflow_start", "agentflow_status", "agentflow_pause",
                "agentflow_resume", "agentflow_cancel", "agentflow_agents",
                "agentflow_configure", "agentflow_tasks", "agentflow_results",
                "agentflow_review", "agentflow_metrics", "agentflow_context"} <= tool_names
        start_res = _mcp_rpc(c1, 3, "tools/call", {
            "name": "agentflow_start",
            "arguments": {"objective": objective, "operation_id": "mcp-op-1",
                          "orchestrator_agent": "antigravity",
                          "executor_agent": "gemini", "reviewer_agent": "antigravity"},
        })
        assert "error" not in start_res, start_res
        start_data = start_res["result"]["structuredContent"]
        assert start_data["detached"] is True
        worker_pid = worker.inspect(root, "mcp-op-1")["pid"]
        # SSH is owned by this fixture, authenticates with an ephemeral key, and
        # reads the same persisted Worker state before closing the SSH session.
        with _start_isolated_ssh_server(fixture_dir, env["USERNAME"]) as (ssh, port, key, known_hosts):
            remote = "cmd /c " + subprocess.list2cmdline([
                sys.executable, "-m", "agentflow", "worker", "status", "--path", str(root)])
            ssh_status = subprocess.run([
                ssh, "-p", str(port), "-i", str(key), "-o", "IdentitiesOnly=yes",
                "-o", "StrictHostKeyChecking=accept-new", "-o", f"UserKnownHostsFile={known_hosts}",
                "-o", "BatchMode=yes", "-o", "ConnectTimeout=4",
                f"{env['USERNAME']}@127.0.0.1", remote],
                env=env, capture_output=True, text=True, timeout=12)
            assert ssh_status.returncode == 0, ssh_status.stderr
            ssh_observation = json.loads(ssh_status.stdout)
            assert ssh_observation["active"] is True
            assert ssh_observation["pid"] == worker_pid
    finally:
        if c1.stdin:
            c1.stdin.close()
        c1.wait(timeout=5)

    # Client 1 exits normally; its worker continues the authorized APL run.
    c2 = subprocess.Popen(server, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, env=env)
    try:
        _mcp_rpc(c2, 1, "initialize", {})
        run_id = None
        status_data = None
        deadline = time.monotonic() + 60
        request_id = 2
        while time.monotonic() < deadline:
            status_res = _mcp_rpc(c2, request_id, "tools/call", {
                "name": "agentflow_status",
                "arguments": {"operation_id": "mcp-op-1"},
            })
            request_id += 1
            status_data = status_res["result"]["structuredContent"]
            current_run = (status_data.get("run") or {}).get("run_id")
            apl = (status_data.get("run") or {}).get("apl") or {}
            if current_run and current_run != "mcp-op-1" and apl.get("status") in {
                    "completed", "blocked", "failed", "cancelled"}:
                run_id = current_run
                break
            time.sleep(0.1)
        assert run_id is not None, status_data
        assert status_data["active"] is True
        assert status_data["pid"] == worker_pid
        assert status_data["run"]["run_id"] == run_id
        assert status_data["run"]["apl"]["status"] == "completed"

        apl_store = SQLiteAuthorizedExecutionStore(str(root / ".agentflow" / "state.sqlite3"),
                                                   initialize=False)
        persisted = apl_store.load(run_id)
        contract, contract_state = apl_store.load_local_contract(persisted["grant_id"])
        assert contract_state == "completed"
        assert contract.authorization.authorization_mode == "local_execution_contract"
        assert set(contract.authorization.allowed_operations) == {
            f"job:{task['job_id']}" for task in persisted["tasks"]}
        before_attempts = sum(task["attempts"] for task in persisted["tasks"])
        assert before_attempts == len(persisted["tasks"])

        tasks_res = _mcp_rpc(c2, request_id, "tools/call", {
            "name": "agentflow_tasks", "arguments": {"run_id": run_id},
        })
        mcp_tasks = tasks_res["result"]["structuredContent"]
        assert mcp_tasks["run_id"] == run_id
        assert len(persisted["tasks"]) == 4
        assert [task["status"] for task in mcp_tasks["tasks"]] == ["completed"] * 4
        assert sum(task["attempts"] for task in mcp_tasks["tasks"]) == before_attempts
        after = apl_store.load(run_id)
        assert sum(task["attempts"] for task in after["tasks"]) == before_attempts
        workspace_id = worker._identity(root)
        with sqlite3.connect(root / ".agentflow" / "state.sqlite3") as db:
            starts = db.execute("SELECT COUNT(*) FROM worker_commands "
                                "WHERE workspace_id=? AND kind='start'", (workspace_id,)).fetchone()[0]
        assert starts == 1

        cli_status = subprocess.run(
            [sys.executable, "-c",
             "import sys; from agentflow.cli import main; raise SystemExit(main(sys.argv[1:]))",
             "apl", "run-status", "--path", str(root), "--run-id", run_id],
            cwd=root, env=env, capture_output=True, text=True, timeout=15)
        assert cli_status.returncode == 0, cli_status.stderr
        cli_run = json.loads(cli_status.stdout)
        assert cli_run["run_id"] == run_id
        assert cli_run["status"] == "completed"
        assert [task["status"] for task in cli_run["tasks"]] == ["completed"] * 4
        assert cli_run["attempts"] == before_attempts
    finally:
        if c2.stdin:
            c2.stdin.close()
        c2.wait(timeout=5)
        if worker_pid is not None:
            stop_deadline = time.monotonic() + 10
            while True:
                try:
                    stop = worker.request_stop(root)
                    break
                except worker.WorkerError as exc:
                    if (str(exc) != "worker_shutdown_requires_idle_run_and_queue"
                            or time.monotonic() >= stop_deadline):
                        raise
                    time.sleep(0.05)
            assert stop["state"] == "shutdown_queued"
            stop_deadline = time.monotonic() + 5
            while time.monotonic() < stop_deadline:
                stopped = worker.inspect(root)
                if stopped is None or not stopped["active"]:
                    break
                time.sleep(0.05)
            assert stopped is None or not stopped["active"]


def test_watchdog_queues_one_resume_for_recoverable_missing_artifact_gate(tmp_path, monkeypatch):
    monkeypatch.setattr(worker, "_cli_version_drift", lambda *_: None)
    from agentflow.apl import (ExecutionLimits, FinancialBudgetMode, FinancialBudgetPolicy,
        JobProposal, SQLiteAuthorizedExecutionStore, TaskExecutionLimits,
        VerifiedExecutionGrant)
    from agentflow.apl.contracts import CycleSnapshot, ExecutionOutcome, APLState
    from agentflow.apl.failure_recovery import QualityResult
    from agentflow.apl.authorized_execution import _utc_now
    from agentflow.planning import digest

    root = tmp_path / "repo"
    db_path = _init_workspace(root)
    snapshot = CycleSnapshot("watch-cycle", "test gate recovery", ("tests",), APLState.READY,
        (JobProposal("test", "add actual test", (), ("tests",), ("criterion-test",)),), (), 0, 0,
        plan_digest="sha256:" + "a" * 64, plan_revision_id="watch-revision")
    grant = VerifiedExecutionGrant(
        grant_id="watch-grant", request_digest="sha256:" + "b" * 64,
        proposal_id="watch-cycle", approved_plan_digest=snapshot.plan_digest, revision=1,
        plan_revision_id=snapshot.plan_revision_id, accepted_plan_digest=snapshot.plan_digest,
        workspace_id="watch-workspace", workspace_path=str(root.resolve()),
        workspace_identity_digest="sha256:" + "c" * 64, allowed_operations=("job:test",),
        authorized_scope=("tests",), expires_at="2099-01-01T00:00:00+00:00",
        limits=ExecutionLimits(max_jobs=1, max_attempts_per_job=2, max_seconds=60,
                               max_estimated_budget=1), state="approved", operator_identity="test",
        executor_id="codex", executor_version="test", task_limits_by_job=(
            ("test", TaskExecutionLimits(2, 60, 1)),),
        budget_policy=FinancialBudgetPolicy(FinancialBudgetMode.ESTIMATED_COST_ACCEPTED, 1, "USD"))
    apl = SQLiteAuthorizedExecutionStore(str(db_path))
    run_id = apl.create(cycle_id=snapshot.cycle_id, grant=grant, snapshot=snapshot)
    now = _utc_now()
    reservation = apl.reserve_next(run_id, snapshot.jobs[0], grant=grant, now=now)
    apl.mark_running(run_id, "test", now=now)
    outcome = ExecutionOutcome("succeeded", "test gate failed", (
        {"kind": "git_review", "operation_id": reservation["operation_id"], "state": "FAILED"},
        {"kind": "acceptance_evaluation", "gate_receipts": [{"status": "fail",
            "failure_diagnostic": {"kind": "artifact_check_failed", "effects": [
                {"effect_status": "missing", "path": "tests/test_expected.py"}]}}]},))
    apl.record_outcome(run_id, "test", outcome, validated=False, elapsed_seconds=1,
                       now=now, quality_result=QualityResult.FAIL, budget_currency="USD")
    apl.escalate_ifr(run_id, "test", task_state="failed", now=now,
        summary={"diagnosis": {"effect_state": "effects_possible"}, "decision": {"retry": False}})
    workspace_id = "watch-workspace"
    identity = worker._identity(root)
    with sqlite3.connect(db_path) as db:
        db.execute("INSERT INTO managed_workers VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (workspace_id, "watch-worker", str(db_path), run_id, str(root), identity,
             None, "", now, now, now))
        db.execute("INSERT INTO managed_worker_runs VALUES(?,?,?,?,?,?)",
            (run_id, workspace_id, digest({"run_id": run_id}), "blocked", now, now))
    worker._queue_recoverable_gate_ifr(root, "watch-worker", db_path)
    worker._queue_recoverable_gate_ifr(root, "watch-worker", db_path)
    with sqlite3.connect(db_path) as db:
        queued = db.execute("SELECT kind,state,payload_json FROM worker_commands").fetchall()
    assert len(queued) == 1
    assert queued[0][:2] == ("resume", "queued")
    assert json.loads(queued[0][2])["run_id"] == run_id


def _insert_expired_local_contract_candidate(root, *, apl_status="blocked",
                                             reason="local_execution_contract_expired",
                                             managed_state="blocked", contract_state="active",
                                             task_state="ready", cancelled=False, expires_at=None):
    db_path = _init_workspace(root)
    from agentflow.apl import SQLiteAuthorizedExecutionStore
    SQLiteAuthorizedExecutionStore(str(db_path))
    workspace_id = worker._identity(root)
    now = worker._now()
    binding = {"expires_at": (expires_at or datetime.now(timezone.utc) - timedelta(seconds=1)).isoformat(),
               "executor_id": "codex", "executor_version": "1.2.3",
               "authorized_scope": ["tests"], "limits": {"max_jobs": 2},
               "task_limits_by_job": [["task", {"max_attempts": 2}]]}
    with sqlite3.connect(db_path) as db:
        db.execute("INSERT INTO managed_workers VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (workspace_id, "expiry-worker", str(db_path), "expiry-run", str(root.resolve()),
             workspace_id, None, "", now, now, now))
        db.execute("INSERT INTO managed_worker_runs VALUES(?,?,?,?,?,?)",
            ("expiry-run", workspace_id, "start-digest", managed_state, now, now))
        db.execute("INSERT INTO apl_local_execution_contracts VALUES(?,?,?,?,?,?,?)",
            ("expiry-contract", "original-op", "expiry-cycle", "{}", "digest",
             contract_state, now))
        db.execute("INSERT INTO apl_authorized_runs(run_id,cycle_id,grant_id,binding_json,binding_digest,plan_json,plan_digest,status,started_at,reason) "
                   "VALUES(?,?,?,?,?,?,?,?,?,?)",
            ("expiry-run", "expiry-cycle", "expiry-contract", json.dumps(binding), "binding",
             "{}", "plan", apl_status, now, reason))
        db.execute("INSERT INTO apl_authorized_run_tasks(run_id,job_id,status,operation_id,updated_at) "
                   "VALUES(?,?,?,?,?)", ("expiry-run", "task", task_state, "task-op", now))
        if cancelled:
            db.execute("INSERT INTO apl_authorized_run_events(run_id,event_type,payload_json,occurred_at) "
                       "VALUES(?,?,?,?)", ("expiry-run", "run.cancel_requested", "{}", now))
    return db_path, binding


def test_watchdog_automatically_queues_expiry_continuation_once_without_changing_authorization(
        tmp_path, monkeypatch):
    root = tmp_path / "expiry-auto"
    db_path, binding = _insert_expired_local_contract_candidate(root)
    monkeypatch.setattr(worker, "_cli_version_drift", lambda *_: None)

    worker._queue_expired_contract_continuity(root, "expiry-worker", db_path)
    worker._queue_expired_contract_continuity(root, "expiry-worker", db_path)
    with sqlite3.connect(db_path) as db:
        commands = db.execute("SELECT command_id,kind,state,payload_json FROM worker_commands").fetchall()
        persisted_binding = json.loads(db.execute(
            "SELECT binding_json FROM apl_authorized_runs WHERE run_id='expiry-run'").fetchone()[0])
    assert len(commands) == 1
    command_id, kind, state, payload = commands[0]
    assert command_id == "expiry-continuity-" + __import__("hashlib").sha256(
        b"expiry-run").hexdigest()[:40]
    assert (kind, state) == ("resume", "queued")
    assert json.loads(payload)["run_id"] == "expiry-run"
    assert persisted_binding == binding


@pytest.mark.parametrize("candidate", [
    {"apl_status": "blocked", "reason": "ifr_intervention_required"},
    {"apl_status": "cancelled", "managed_state": "cancelled"},
    {"apl_status": "blocked", "reason": "paused_at_task_boundary", "managed_state": "paused"},
    {"cancelled": True},
    {"contract_state": "revoked"},
    {"task_state": "unknown"},
    {"task_state": "failed"},
])
def test_watchdog_preserves_paused_cancelled_revoked_and_ambiguous_expiry_runs(
        tmp_path, monkeypatch, candidate):
    root = tmp_path / ("expiry-block-" + str(len(list(tmp_path.iterdir()))))
    db_path, _ = _insert_expired_local_contract_candidate(root, **candidate)
    monkeypatch.setattr(worker, "_cli_version_drift", lambda *_: None)
    worker._queue_expired_contract_continuity(root, "expiry-worker", db_path)
    with sqlite3.connect(db_path) as db:
        assert db.execute("SELECT COUNT(*) FROM worker_commands").fetchone()[0] == 0


def test_watchdog_queues_expiry_continuity_for_confirmed_version_drift(tmp_path, monkeypatch):
    root = tmp_path / "expiry-drift"
    db_path, _ = _insert_expired_local_contract_candidate(root)
    monkeypatch.setattr(worker, "_cli_version_drift", lambda *_: "executor_version_drift")
    worker._queue_expired_contract_continuity(root, "expiry-worker", db_path)
    with sqlite3.connect(db_path) as db:
        assert db.execute("SELECT COUNT(*) FROM worker_commands").fetchone()[0] == 1


def test_watchdog_queues_near_expiry_continuity_at_safe_task_boundary(tmp_path, monkeypatch):
    root = tmp_path / "near-expiry-boundary"
    db_path, _ = _insert_expired_local_contract_candidate(
        root, task_state="running",
        expires_at=datetime.now(timezone.utc) + timedelta(seconds=120))
    monkeypatch.setenv("AGENTFLOW_GRANT_CONTINUITY_WINDOW_SECONDS", "300")
    monkeypatch.setattr(worker, "_cli_version_drift", lambda *_: None)

    worker._queue_expired_contract_continuity(root, "expiry-worker", db_path)
    with sqlite3.connect(db_path) as db:
        queued = db.execute("SELECT kind,state FROM worker_commands").fetchall()
        contracts = db.execute("SELECT COUNT(*) FROM apl_local_execution_contracts").fetchone()[0]
    assert queued == [("resume", "queued")]
    assert contracts == 1


def test_watchdog_queues_version_drift_continuity_at_safe_task_boundary(tmp_path, monkeypatch):
    root = tmp_path / "version-drift-boundary"
    db_path, _ = _insert_expired_local_contract_candidate(
        root, task_state="running",
        expires_at=datetime.now(timezone.utc) + timedelta(hours=1))
    monkeypatch.setattr(worker, "_cli_version_drift", lambda *_: "executor_version_drift")

    worker._queue_expired_contract_continuity(root, "expiry-worker", db_path)
    worker._queue_expired_contract_continuity(root, "expiry-worker", db_path)
    with sqlite3.connect(db_path) as db:
        queued = db.execute("SELECT command_id,kind,state FROM worker_commands").fetchall()
        contracts = db.execute("SELECT COUNT(*) FROM apl_local_execution_contracts").fetchone()[0]
    assert len(queued) == 1
    assert queued[0][1:] == ("resume", "queued")
    assert contracts == 1


def test_worker_resume_queue_fences_duplicate_requests(tmp_path, monkeypatch):
    root = tmp_path / "resume-fence"
    db_path = _init_workspace(root)
    workspace_id = worker._identity(root)
    now = worker._now()
    with sqlite3.connect(db_path) as db:
        db.execute("INSERT INTO managed_workers VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (workspace_id, "resume-worker", str(db_path), "resume-run", str(root.resolve()),
             workspace_id, None, "", now, now, now))
        db.execute("INSERT INTO managed_worker_runs VALUES(?,?,?,?,?,?)",
            ("resume-run", workspace_id, "digest", "blocked", now, now))
    monkeypatch.setattr(worker, "inspect", lambda *_a, **_k: {
        "active": True, "run": {"apl": {"status": "blocked"}, "state": "blocked"}})
    first = worker.command(root, "resume", "resume-run")
    second = worker.command(root, "resume", "resume-run")
    assert first["state"] == second["state"] == "resume_queued"
    assert second.get("reused") is True
    with sqlite3.connect(db_path) as db:
        count = db.execute("SELECT COUNT(*) FROM worker_commands WHERE kind='resume' AND state='queued'").fetchone()[0]
    assert count == 1
