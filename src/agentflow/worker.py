"""Detached APL execution process and its persistent SQLite control plane."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timedelta, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
import time
import uuid
from dataclasses import dataclass


class WorkerError(RuntimeError):
    pass


@dataclass(frozen=True)
class SupervisorLimits:
    """Deterministic liveness limits; no provider calls are made by supervision."""

    monitor_seconds: float = 5
    ready_dispatch_seconds: float = 15
    heartbeat_seconds: float = 30
    investigate_seconds: float = 60
    no_progress_seconds: float = 180
    recovery_attempts: int = 3

    @classmethod
    def from_environment(cls):
        names = {
            "monitor_seconds": "AGENTFLOW_SUPERVISOR_MONITOR_SECONDS",
            "ready_dispatch_seconds": "AGENTFLOW_SUPERVISOR_READY_SECONDS",
            "heartbeat_seconds": "AGENTFLOW_SUPERVISOR_HEARTBEAT_SECONDS",
            "investigate_seconds": "AGENTFLOW_SUPERVISOR_INVESTIGATE_SECONDS",
            "no_progress_seconds": "AGENTFLOW_SUPERVISOR_NO_PROGRESS_SECONDS",
            "recovery_attempts": "AGENTFLOW_SUPERVISOR_RECOVERY_ATTEMPTS",
        }
        values = {}
        for field, name in names.items():
            raw = os.environ.get(name)
            if raw is not None:
                try:
                    values[field] = int(raw) if field == "recovery_attempts" else float(raw)
                except ValueError as exc:
                    raise WorkerError("worker_supervisor_limit_invalid:" + field) from exc
        return cls(**values)

    def __post_init__(self):
        if any(value <= 0 for value in (
                self.monitor_seconds, self.ready_dispatch_seconds,
                self.heartbeat_seconds, self.investigate_seconds,
                self.no_progress_seconds)) or self.recovery_attempts < 0:
            raise ValueError("worker_supervisor_limits_invalid")


def _age(value, now=None):
    if not value:
        return None
    try:
        current = now or datetime.now(timezone.utc)
        return max(0.0, (current - datetime.fromisoformat(value)).total_seconds())
    except (TypeError, ValueError):
        return None


def _cli_version_drift(executor_id, expected_version):
    """Return a safe drift marker when the pinned CLI cannot be confirmed current."""
    if not executor_id or not expected_version:
        return "executor_identity_missing"
    try:
        from .agents.factory import create_registry
        observed = create_registry().resolve(executor_id).discover()
    except Exception:
        return "executor_probe_failed"
    if observed.status != "available" or not observed.version:
        return "executor_version_unsupported"
    return None if observed.version == expected_version else "executor_version_drift"


def supervisor_status(root, *, run_id=None, limits=None, now=None):
    """Project liveness and persisted blockers from existing SQLite state."""
    limits = limits or SupervisorLimits.from_environment()
    path = _db(root)
    if not path.is_file():
        return {"state": "uninitialized", "diagnoses": [], "next_action": "initialize workspace"}
    diagnoses = []
    with closing(_connect(path)) as db:
        has_managed_workers = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='managed_workers'").fetchone()
        worker = db.execute(
            "SELECT worker_id,pid,process_marker,heartbeat_at FROM managed_workers WHERE workspace_id=?",
            (_identity(root),)).fetchone() if has_managed_workers else None
        if worker:
            heartbeat_age = _age(worker[3], now)
            process_alive = _pid_alive(worker[1], worker[2])
            # PID zero is the durable marker written by the fenced, normal
            # shutdown command. Only a recorded nonzero PID that has vanished
            # indicates an interrupted Worker that needs recovery.
            if worker[1]:
                if not process_alive:
                    diagnoses.append({"kind": "worker_process_missing", "worker_id": worker[0],
                                      "heartbeat_age_seconds": heartbeat_age,
                                      "recovery": "launch will safely replace the stale worker and retain queued commands"})
                elif heartbeat_age is not None and heartbeat_age > limits.heartbeat_seconds:
                    diagnoses.append({"kind": "heartbeat_late", "worker_id": worker[0],
                                      "heartbeat_age_seconds": heartbeat_age,
                                      "recovery": "observe; a delayed heartbeat alone does not prove worker failure"})
        has_commands = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='worker_commands'").fetchone()
        has_authorized_runs = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='apl_authorized_runs'").fetchone()
        if has_authorized_runs:
            active_runs = db.execute(
                "SELECT run_id,binding_json,status FROM apl_authorized_runs "
                "WHERE status IN ('ready','running','blocked')" +
                (" AND run_id=?" if run_id else ""), (run_id,) if run_id else ()).fetchall()
            current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
            for active_run_id, raw_binding, run_status in active_runs:
                try:
                    binding = json.loads(raw_binding)
                    if "expires_at" not in binding:
                        continue
                    expiry = datetime.fromisoformat(binding["expires_at"].replace("Z", "+00:00"))
                    if expiry.tzinfo is None:
                        raise ValueError("naive expiry")
                    remaining = (expiry.astimezone(timezone.utc) - current).total_seconds()
                    if remaining <= 0:
                        diagnoses.append({"kind": "grant_expired", "run_id": active_run_id,
                                          "recovery": "revalidate or renew authority before dispatch"})
                    elif remaining <= 300:
                        diagnoses.append({"kind": "grant_expiring", "run_id": active_run_id,
                                          "seconds_remaining": int(remaining),
                                          "recovery": "revalidate authority before dispatch"})
                    drift = _cli_version_drift(binding.get("executor_id", ""),
                                               binding.get("executor_version", ""))
                    if drift:
                        diagnoses.append({"kind": "cli_version_drift", "run_id": active_run_id,
                                          "executor_id": binding.get("executor_id", ""),
                                          "reason": drift, "role": "executor",
                                          "recovery": "preserve run binding; configure an authorized fallback or resolve drift"})
                except (KeyError, TypeError, ValueError):
                    diagnoses.append({"kind": "grant_binding_invalid", "run_id": active_run_id,
                                      "recovery": "preserve block and inspect authoritative grant"})
        queued = db.execute(
            "SELECT command_id,kind,created_at,payload_json FROM worker_commands "
            "WHERE workspace_id=? AND state='queued'",
            (_identity(root),)).fetchall() if has_commands else ()
        for command_id, kind, created_at, payload_json in queued:
            # A start wrapper may still be active after its APL run was persisted.
            # Do not report its stale queue row as stalled while the durable owner lives.
            try:
                request = json.loads(payload_json)
            except (TypeError, ValueError):
                request = {}
            operation_id = request.get("operation_id", "")
            if kind == "start" and operation_id and has_authorized_runs:
                active_run = db.execute(
                    "SELECT r.owner_pid,r.owner_marker FROM apl_authorized_runs r "
                    "JOIN apl_local_execution_contracts c ON c.contract_id=r.grant_id "
                    "WHERE c.operation_id=? AND r.status IN ('ready','running') "
                    "ORDER BY r.started_at DESC LIMIT 1", (operation_id,)).fetchone()
                if active_run and _pid_alive(active_run[0], active_run[1]):
                    continue
            age = _age(created_at, now)
            if age is not None and age > limits.ready_dispatch_seconds:
                diagnoses.append({"kind": "command_ready_without_dispatch", "command_id": command_id,
                                  "command": kind, "age_seconds": age,
                                  "recovery": "independent worker queue poll"})
        has_run_events = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='apl_authorized_run_events'").fetchone()
        selected_run = run_id
        if selected_run is None and has_managed_workers and has_authorized_runs:
            active = db.execute("SELECT active_run_id FROM managed_workers WHERE workspace_id=?",
                                (_identity(root),)).fetchone()
            if active and active[0]:
                selected_run = active[0]
        last_activity = ("COALESCE((SELECT MAX(e.occurred_at) FROM apl_authorized_run_events e "
                         "WHERE e.run_id=apl_authorized_runs.run_id),started_at)"
                         if has_run_events else "started_at")
        blocked_query = (f"SELECT run_id,cycle_id,reason,{last_activity} FROM apl_authorized_runs "
                         "WHERE status='blocked' AND reason NOT IN ('paused_at_task_boundary','cancelled')")
        params = ()
        if selected_run and has_authorized_runs:
            blocked_query += " AND run_id=?"
            params = (selected_run,)
        elif has_authorized_runs:
            # Status without a selected/current run reports live operational
            # conditions, not every historical IFR block in the workspace.
            blocked_query += " AND 1=0"
        blocked = db.execute(blocked_query + " ORDER BY started_at DESC LIMIT 10", params
                             ).fetchall() if has_authorized_runs else ()
        if selected_run and has_commands:
            managed = db.execute("SELECT state,updated_at FROM managed_worker_runs WHERE run_id=?",
                                 (selected_run,)).fetchone()
            if managed and managed[0] in {"failed", "blocked", "unknown"}:
                diagnoses.append({"kind": "managed_run_stopped", "run_id": selected_run,
                                  "state": managed[0], "age_seconds": _age(managed[1], now),
                                  "recovery": "inspect the persisted command diagnostic and APL state"})
        for run_id, cycle_id, reason, updated_at in blocked:
            if reason == "ifr_intervention_required":
                intervention = {}
                if has_run_events:
                    row = db.execute("SELECT job_id,payload_json FROM apl_authorized_run_events "
                                     "WHERE run_id=? AND event_type='ifr.escalated' "
                                     "ORDER BY event_id DESC LIMIT 1", (run_id,)).fetchone()
                    if row:
                        try:
                            event = json.loads(row[1])
                            intervention = {
                                "job_id": row[0] or "",
                                "reason_code": event.get("decision", {}).get("reason_code", ""),
                                "failure_code": event.get("diagnosis", {}).get("failure_code", ""),
                                "effect_state": event.get("diagnosis", {}).get("effect_state", "unknown"),
                            }
                        except (TypeError, ValueError):
                            pass
                diagnoses.append({"kind": "ifr_intervention_required", "run_id": run_id,
                                  "cycle_id": cycle_id, "reason": reason,
                                  "age_seconds": _age(updated_at, now),
                                  **intervention,
                                  "recovery": "preserve block; resolve the persisted IFR intervention before resume"})
    state = "blocked" if any(item["kind"] in {"ifr_intervention_required", "grant_expired",
                                                  "cli_version_drift", "grant_binding_invalid"}
                              for item in diagnoses) else (
        "attention_required" if diagnoses else "healthy")
    next_action = ("resolve IFR intervention for blocked run" if state == "blocked" else
                   "inspect diagnoses and queued worker commands" if diagnoses else
                   "continue monitoring")
    return {"state": state, "diagnoses": diagnoses, "next_action": next_action,
            "limits": {"monitor_seconds": limits.monitor_seconds,
                       "ready_dispatch_seconds": limits.ready_dispatch_seconds,
                       "heartbeat_seconds": limits.heartbeat_seconds,
                       "investigate_seconds": limits.investigate_seconds,
                       "no_progress_seconds": limits.no_progress_seconds,
                       "recovery_attempts": limits.recovery_attempts}}


def _supervise(root, worker_id, limits=None, *, active_command_id=""):
    """Emit changed health diagnoses to the existing live event stream."""
    path = _db(root)
    _reconcile_active_run_mapping(root, worker_id)
    _reconcile_completed_worker_commands(root, worker_id)
    _recover_interrupted_commands(root, worker_id,
                                  exclude_command_ids=((active_command_id,) if active_command_id else ()))
    try:
        from .apl import SQLiteAuthorizedExecutionStore
        execution = SQLiteAuthorizedExecutionStore(str(path), initialize=False)
        recovered = execution.recover_unfinished(now=_now())
        if recovered:
            from .observability import LiveEventBus
            LiveEventBus(path).emit("workspace", "supervisor_execution_owner_recovered",
                                    worker_id=worker_id,
                                    payload={"recovered_task_refs": list(recovered),
                                             "automatic_replay": False,
                                             "next_action": "review IFR and reconcile unknown effects"})
    except (ImportError, sqlite3.Error):
        pass
    report = supervisor_status(root, limits=limits)
    _queue_expired_contract_continuity(root, worker_id, path)
    _queue_recoverable_gate_ifr(root, worker_id, path)
    from .observability import LiveEventBus
    bus = LiveEventBus(path)
    for diagnosis in report["diagnoses"]:
        run_id = diagnosis.get("run_id") or diagnosis.get("command_id") or "workspace"
        event_type = "supervisor_" + diagnosis["kind"]
        payload = {key: value for key, value in diagnosis.items()
                   if key not in {"kind", "age_seconds", "heartbeat_age_seconds"}}
        with closing(_connect(path)) as db:
            prior = db.execute(
                "SELECT payload_json FROM live_execution_events WHERE run_id=? AND event_type=? "
                "ORDER BY seq DESC LIMIT 1", (run_id, event_type)).fetchone()
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        if not prior or prior[0] != encoded:
            bus.emit(run_id, event_type, worker_id=worker_id, payload=payload)
    return report


def _queue_expired_contract_continuity(root, worker_id, database_path):
    """Queue one durable APL resume for an expiring or drifted local grant.

    The CLI's resume path performs authoritative objective, binding, limit,
    current-agent, revocation and effect checks before invoking continue_expired.
    Detection is proactive; APL performs the authoritative revalidation and only
    creates a successor after the predecessor is quiescent at a task boundary.
    """
    now = datetime.now(timezone.utc)
    with closing(_connect(database_path)) as db:
        candidates = db.execute(
            "SELECT r.run_id,r.workspace_id,r.state,a.cycle_id,a.grant_id,a.binding_json,a.reason "
            "FROM managed_worker_runs r JOIN apl_authorized_runs a ON a.run_id=r.run_id "
            "JOIN apl_local_execution_contracts c ON c.contract_id=a.grant_id "
            "WHERE a.status IN ('blocked','ready','running') "
            "AND r.state IN ('blocked','queued','running') AND c.state='active'").fetchall()
        for run_id, workspace_id, managed_state, cycle_id, contract_id, binding_json, reason in candidates:
            try:
                binding = json.loads(binding_json)
                expiry = datetime.fromisoformat(binding["expires_at"].replace("Z", "+00:00"))
                if expiry.tzinfo is None:
                    continue
                drift = _cli_version_drift(binding.get("executor_id", ""),
                                           binding.get("executor_version", ""))
                # A confirmed version change can be renewed under the same
                # configured agent; missing/unavailable identity remains blocked.
                if drift and drift != "executor_version_drift":
                    continue
                try:
                    window = max(0, int(os.environ.get("AGENTFLOW_GRANT_CONTINUITY_WINDOW_SECONDS", "300")))
                except ValueError:
                    window = 300
                if expiry > now + timedelta(seconds=window) and drift != "executor_version_drift":
                    continue
                if (managed_state in {"paused", "cancelled", "pause_requested", "cancel_requested"}
                        or (managed_state == "blocked" and reason != "local_execution_contract_expired"
                            and drift != "executor_version_drift")):
                    continue
                # Successor construction rejects failed/unknown/in-flight effects;
                # refuse queueing those states before asking the CLI to revalidate.
                states = {row[0] for row in db.execute(
                    "SELECT status FROM apl_authorized_run_tasks WHERE run_id=?", (run_id,))}
                if not states or states.intersection({"failed", "unknown"}):
                    continue
                unsafe_event = db.execute(
                    "SELECT 1 FROM apl_authorized_run_events WHERE run_id=? AND event_type IN "
                    "('run.cancel_requested','run.revocation_cancel_requested') LIMIT 1",
                    (run_id,)).fetchone()
                if unsafe_event:
                    continue
                # Exact-expiry resume is idempotent at both queue and APL levels.
                command_id = "expiry-continuity-" + hashlib.sha256(run_id.encode()).hexdigest()[:40]
                payload = json.dumps({"root": str(Path(root).resolve()), "run_id": run_id},
                                     sort_keys=True, separators=(",", ":"))
                inserted = db.execute(
                    "INSERT OR IGNORE INTO worker_commands(workspace_id,command_id,kind,payload_json,state,created_at) "
                    "VALUES(?,?, 'resume', ?, 'queued', ?)",
                    (workspace_id, command_id, payload, _now())).rowcount
                if inserted:
                    from .observability import LiveEventBus
                    LiveEventBus(database_path).emit(run_id, "supervisor_expiry_continuity_queued",
                        worker_id=worker_id, payload={"command_id": command_id,
                        "contract_id": contract_id, "cycle_id": cycle_id,
                        "operation_id": "continuity:" + run_id,
                        "next_action": "APL revalidates original authorization and immutable bindings"})
            except (KeyError, TypeError, ValueError, sqlite3.Error):
                continue


def _queue_recoverable_gate_ifr(root, worker_id, database_path):
    """Use the existing worker command queue to ask APL to prove and resume a narrow gate failure.

    The CLI/APL resume path performs the full ReviewJournal, authorization,
    fingerprint, attempt-limit and effect-reconciliation checks. This detector
    only enqueues the idempotent request; it never changes APL state itself.
    """
    with closing(_connect(database_path)) as db:
        candidates = db.execute(
            "SELECT r.run_id,r.workspace_id,r.state,a.status,a.reason,a.binding_json,t.job_id,t.attempts,t.outcome_json "
            "FROM managed_worker_runs r JOIN apl_authorized_runs a ON a.run_id=r.run_id "
            "JOIN apl_authorized_run_tasks t ON t.run_id=a.run_id "
            "WHERE a.status='blocked' AND a.reason='ifr_intervention_required' "
            "AND r.state='blocked' AND t.status='failed' AND t.outcome_json IS NOT NULL").fetchall()
        for run_id, workspace_id, managed_state, status, reason, binding_json, job_id, attempts, raw_outcome in candidates:
            try:
                outcome = json.loads(raw_outcome)
                binding = json.loads(binding_json)
                expiry = datetime.fromisoformat(binding["expires_at"].replace("Z", "+00:00"))
                if (expiry.tzinfo is None or (expiry - datetime.now(timezone.utc)).total_seconds() <= 300
                        or _cli_version_drift(binding.get("executor_id", ""),
                                              binding.get("executor_version", ""))):
                    continue
                grant_limits = binding.get("limits", {})
                task_limits = {item[0]: item[1] for item in binding.get("task_limits_by_job", ())}
                max_attempts = min(grant_limits.get("max_attempts_per_job", 0),
                                   task_limits.get(job_id, {}).get("max_attempts", 0))
                receipts = [item for item in outcome.get("evidence", ())
                            if item.get("kind") == "git_review"]
                evaluations = [item for item in outcome.get("evidence", ())
                               if item.get("kind") == "acceptance_evaluation"]
                missing_gate = any(gate.get("failure_diagnostic", {}).get("kind") == "artifact_check_failed"
                    and any(effect.get("effect_status") == "missing"
                            for effect in gate.get("failure_diagnostic", {}).get("effects", ()))
                    for evaluation in evaluations for gate in evaluation.get("gate_receipts", ()))
                if (attempts >= max_attempts or outcome.get("status") != "succeeded"
                        or len(receipts) != 1 or not missing_gate):
                    continue
                with closing(_connect(database_path)) as check:
                    cancelled = check.execute(
                        "SELECT 1 FROM apl_authorized_run_events WHERE run_id=? "
                        "AND event_type IN ('run.cancel_requested','run.revocation_cancel_requested') LIMIT 1",
                        (run_id,)).fetchone()
                    if cancelled:
                        continue
                    fingerprint = hashlib.sha256((run_id + job_id + raw_outcome).encode()).hexdigest()
                    command_id = "ifr-gate-" + fingerprint[:48]
                    payload = json.dumps({"root": str(Path(root).resolve()), "run_id": run_id},
                                         sort_keys=True, separators=(",", ":"))
                    inserted = check.execute(
                        "INSERT OR IGNORE INTO worker_commands(workspace_id,command_id,kind,payload_json,state,created_at) "
                        "VALUES(?,?, 'resume', ?, 'queued', ?)",
                        (workspace_id, command_id, payload, _now())).rowcount
                if inserted:
                    from .observability import LiveEventBus
                    LiveEventBus(database_path).emit(run_id, "supervisor_ifr_gate_recovery_queued",
                        worker_id=worker_id, payload={"job_id": job_id,
                        "reason": "deterministic_missing_artifact_gate",
                        "command_id": command_id, "attempts_used": attempts,
                        "attempt_limit": max_attempts,
                        "next_action": "APL validates effects and authorization before focused correction"})
            except (KeyError, TypeError, ValueError, sqlite3.Error):
                continue


def _reconcile_completed_worker_commands(root, worker_id):
    """Reconcile wrapper state when CLI returned before creating an APL run."""
    path, workspace_id = _db(root), _identity(root)
    from .observability import LiveEventBus
    bus = LiveEventBus(path)
    with closing(_connect(path)) as db:
        rows = db.execute(
            "SELECT command_id,payload_json,result_json FROM worker_commands "
            "WHERE workspace_id=? AND kind='start' AND state='completed' "
            "ORDER BY created_at", (workspace_id,)).fetchall()
    for command_id, encoded, result_encoded in rows:
        request = json.loads(encoded)
        result = json.loads(result_encoded) if result_encoded else {}
        operation_id = request.get("operation_id", "")
        if not operation_id:
            continue
        with closing(_connect(path)) as db:
            runs = db.execute("SELECT status,run_id FROM apl_authorized_runs WHERE grant_id IN "
                              "(SELECT contract_id FROM apl_local_execution_contracts WHERE operation_id=?)",
                              (operation_id,)).fetchall()
            if runs:
                state = "completed" if all(item[0] == "completed" for item in runs) else (
                    "blocked" if any(item[0] == "blocked" for item in runs) else
                    "cancelled" if all(item[0] == "cancelled" for item in runs) else "failed")
                target_id = runs[0][1]
            else:
                state = "completed" if result.get("exit_code") == 0 else "failed"
                target_id = operation_id
            existing = db.execute("SELECT state FROM managed_worker_runs WHERE run_id=? AND workspace_id=?",
                                  (target_id, workspace_id)).fetchone()
            if existing is None:
                continue
            if existing[0] in {"queued", "running"} or existing[0] != state:
                db.execute("UPDATE managed_worker_runs SET state=?,updated_at=? WHERE run_id=?",
                           (state, _now(), target_id))
        bus.emit(target_id, "supervisor_managed_run_reconciled", worker_id=worker_id,
                 payload={"command_id": command_id, "state": state,
                          "exit_code": result.get("exit_code"),
                          "diagnostic": result.get("diagnostic", {}),
                          "stdout_sha256": result.get("stdout_sha256", ""),
                          "stderr_sha256": result.get("stderr_sha256", "")})


def _reconcile_active_run_mapping(root, worker_id=""):
    """Keep worker status aligned with the APL run created by its start command."""
    path, workspace_id = _db(root), _identity(root)
    with closing(_connect(path)) as db:
        active = db.execute("SELECT active_run_id FROM managed_workers WHERE workspace_id=?",
                            (workspace_id,)).fetchone()
        if not active or not active[0]:
            return None
        operation_id = active[0]
        run = db.execute(
            "SELECT r.run_id,r.status,r.owner_pid,r.owner_marker,c.operation_id "
            "FROM apl_authorized_runs r LEFT JOIN apl_local_execution_contracts c "
            "ON c.contract_id=r.grant_id WHERE r.run_id=?", (operation_id,)).fetchone()
        if not run:
            run = db.execute(
                "SELECT r.run_id,r.status,r.owner_pid,r.owner_marker,c.operation_id "
                "FROM apl_authorized_runs r JOIN apl_local_execution_contracts c "
                "ON c.contract_id=r.grant_id WHERE c.operation_id=? "
                "ORDER BY r.started_at DESC LIMIT 1", (operation_id,)).fetchone()
        if not run:
            return None
        actual_run_id = run[0]
        operation_id = run[4] or operation_id
        if actual_run_id != operation_id:
            db.execute("UPDATE managed_worker_runs SET run_id=?,updated_at=? WHERE run_id=? AND workspace_id=?",
                       (actual_run_id, _now(), operation_id, workspace_id))
            db.execute("UPDATE managed_workers SET active_run_id=? WHERE workspace_id=? AND active_run_id=?",
                       (actual_run_id, workspace_id, operation_id))
        managed_state = {"ready": "queued", "running": "running", "blocked": "blocked",
                         "completed": "completed", "cancelled": "cancelled"}.get(run[1])
        if managed_state:
            db.execute("UPDATE managed_worker_runs SET state=?,updated_at=? "
                       "WHERE run_id=? AND workspace_id=? AND state NOT IN ('pause_requested','cancel_requested')",
                       (managed_state, _now(), actual_run_id, workspace_id))
        if run[1] in {"ready", "running"} and _pid_alive(run[2], run[3]):
            rows = db.execute("SELECT command_id,payload_json,result_json FROM worker_commands "
                              "WHERE workspace_id=? AND kind='start' AND state='queued'",
                              (workspace_id,)).fetchall()
            for command_id, payload_json, result_json in rows:
                try:
                    request = json.loads(payload_json)
                except (TypeError, ValueError):
                    continue
                if request.get("operation_id") != operation_id:
                    continue
                # Preserve the recovery trace but reflect the live owner in the queue.
                db.execute("UPDATE worker_commands SET state='running',result_json=? "
                           "WHERE command_id=? AND state='queued'",
                           (result_json, command_id))
    from .observability import LiveEventBus
    if actual_run_id != active[0]:
        LiveEventBus(path).emit(actual_run_id, "supervisor_run_mapping_reconciled", worker_id=worker_id,
                                payload={"operation_id": operation_id, "run_id": actual_run_id,
                                         "apl_status": run[1]})
    return actual_run_id


def _now():
    return datetime.now(timezone.utc).isoformat()


def _db(root):
    return Path(root).resolve() / ".agentflow" / "state.sqlite3"


def _identity(root):
    path = Path(root).resolve(strict=True)
    info = path.stat()
    return hashlib.sha256(f"{os.path.normcase(str(path))}\0{info.st_dev}:{info.st_ino}".encode()).hexdigest()


def _connect(path):
    db = sqlite3.connect(path, timeout=10, isolation_level=None)
    db.execute("PRAGMA busy_timeout=10000")
    return db


def _pid_alive(pid, marker):
    if not pid or not marker:
        return False
    try:
        if os.name == "nt":
            import ctypes
            from ctypes import wintypes
            class FILETIME(ctypes.Structure):
                _fields_ = [("low", wintypes.DWORD), ("high", wintypes.DWORD)]
            api = ctypes.WinDLL("kernel32", use_last_error=True)
            api.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            api.OpenProcess.restype = wintypes.HANDLE
            api.GetProcessTimes.argtypes = [wintypes.HANDLE, *([ctypes.POINTER(FILETIME)] * 4)]
            api.GetProcessTimes.restype = wintypes.BOOL
            api.CloseHandle.argtypes = [wintypes.HANDLE]
            api.CloseHandle.restype = wintypes.BOOL
            handle = api.OpenProcess(0x1000, False, pid)
            if not handle:
                return False
            try:
                values = [FILETIME() for _ in range(4)]
                if not api.GetProcessTimes(handle, *(ctypes.byref(value) for value in values)):
                    return False
                actual_marker = str((values[0].high << 32) | values[0].low)
                return actual_marker == marker
            finally:
                api.CloseHandle(handle)
        os.kill(pid, 0)
        from .runtime.local import LocalRuntime
        from .agents import ProcessIdentity
        actual_marker = LocalRuntime._linux_marker(pid)
        identity = ProcessIdentity(pid, str(Path(f"/proc/{pid}/exe").resolve()), str(pid), actual_marker, actual_marker)
        return actual_marker == marker and LocalRuntime.identity_matches(identity)
    except (OSError, ValueError, ImportError):
        return False


def _worker_marker():
    executable = sys.executable
    return hashlib.sha256(os.path.normcase(str(Path(executable).resolve())).encode()).hexdigest()


def _pid_marker(pid):
    if os.name == "nt":
        import ctypes
        from ctypes import wintypes
        class FILETIME(ctypes.Structure):
            _fields_ = [("low", wintypes.DWORD), ("high", wintypes.DWORD)]
        api = ctypes.WinDLL("kernel32", use_last_error=True)
        handle = api.OpenProcess(0x1000, False, pid)
        if not handle:
            return ""
        try:
            values = [FILETIME() for _ in range(4)]
            if not api.GetProcessTimes(handle, *(ctypes.byref(value) for value in values)):
                return ""
            return str((values[0].high << 32) | values[0].low)
        finally:
            api.CloseHandle(handle)
    from .runtime.local import LocalRuntime
    return LocalRuntime._linux_marker(pid)


def _ensure_schema(path):
    from .state.sqlite import SQLiteStore
    with SQLiteStore(path, execution=True, git=True, validation=True, agent_models=True,
                     sdd=True, roles=True, review=True, workers=True):
        pass


def _record_worker(root, workspace_id, worker_id, pid, marker):
    path = _db(root)
    _ensure_schema(path)
    identity = _identity(root)
    now = _now()
    process_marker = _pid_marker(pid)
    with _connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute("SELECT worker_id,root_path,root_identity,pid,process_marker FROM managed_workers WHERE workspace_id=?", (workspace_id,)).fetchone()
        if existing and existing[1:3] != (str(Path(root).resolve()), identity):
            db.rollback()
            raise WorkerError("worker_workspace_identity_conflict")
        if (existing and _pid_alive(existing[3], existing[4])
                and (existing[0] != worker_id or existing[3] != pid)):
            db.rollback()
            raise WorkerError("worker_already_running:" + existing[0])
        run = db.execute("SELECT run_id FROM managed_worker_runs WHERE workspace_id=? ORDER BY created_at DESC LIMIT 1", (workspace_id,)).fetchone()
        active_run_id = run[0] if run else None
        db.execute("INSERT INTO managed_workers(workspace_id,worker_id,state_db,active_run_id,root_path,root_identity,pid,process_marker,started_at,heartbeat_at,updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(workspace_id) DO UPDATE SET worker_id=excluded.worker_id,state_db=excluded.state_db,active_run_id=COALESCE(managed_workers.active_run_id,excluded.active_run_id),pid=excluded.pid,process_marker=excluded.process_marker,heartbeat_at=excluded.heartbeat_at,updated_at=excluded.updated_at",
                   (workspace_id, worker_id, str(path), active_run_id, str(Path(root).resolve()), identity, pid, process_marker, now, now, now))
        db.commit()


def _attach_run(root, workspace_id, run_id, start_digest):
    path = _db(root)
    now = _now()
    with _connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        worker = db.execute("SELECT 1 FROM managed_workers WHERE workspace_id=?", (workspace_id,)).fetchone()
        if not worker:
            db.rollback()
            raise WorkerError("worker_missing")
        prior = db.execute("SELECT workspace_id,start_digest FROM managed_worker_runs WHERE run_id=?", (run_id,)).fetchone()
        if prior and prior != (workspace_id, start_digest):
            db.rollback()
            raise WorkerError("worker_run_idempotency_conflict")
        db.execute("INSERT OR IGNORE INTO managed_worker_runs VALUES(?,?,?,?,?,?)",
                   (run_id, workspace_id, start_digest, "queued", now, now))
        db.execute("UPDATE managed_workers SET state_db=?,active_run_id=? WHERE workspace_id=?",
                   (str(path), run_id, workspace_id))
        db.commit()


def launch(root: Path, argv: list[str], *, operation_id: str):
    root = Path(root).resolve(strict=True)
    if not operation_id or len(operation_id) > 256:
        raise WorkerError("worker_operation_id_invalid")
    path = _db(root)
    workspace_id = _identity(root)
    identity_operation = next((argv[index + 1] for index, value in enumerate(argv[:-1])
                               if value == "--operation-id"), None)
    resume_run = next((argv[index + 1] for index, value in enumerate(argv[:-1]) if value == "--run-id"), None)
    if identity_operation != operation_id and not resume_run:
        raise WorkerError("managed_operation_id_mismatch")
    if not path.is_file():
        if resume_run:
            raise WorkerError("managed_resume_requires_existing_run")
        # A first interactive/managed run can follow `agentflow init`, which
        # intentionally creates configuration but no operational database.
        # Initialize the existing shared schema before the Worker attaches.
        _ensure_schema(path)
    target_id = resume_run or operation_id
    resume_binding = None
    if resume_run:
        with closing(_connect(path)) as db:
            prior = db.execute("SELECT start_digest FROM managed_worker_runs WHERE run_id=? AND workspace_id=?", (resume_run, workspace_id)).fetchone()
        if prior:
            start_digest = prior[0]
        else:
            # Adopt legacy APL runs only after their persisted binding matches
            # this exact workspace. Recovery itself remains an APL/IFR decision.
            try:
                from .apl.authorized_execution import SQLiteAuthorizedExecutionStore
                apl_run = SQLiteAuthorizedExecutionStore(str(path), initialize=False).load(resume_run)
                resume_binding = json.loads(apl_run["binding_json"])
            except Exception as exc:
                raise WorkerError("managed_resume_requires_existing_run") from exc
            if (apl_run.get("status") not in {"ready", "running"}
                    or Path(resume_binding.get("workspace_path", "")).resolve() != root
                    or resume_binding.get("workspace_id") != workspace_id):
                raise WorkerError("managed_resume_workspace_binding_mismatch")
            start_digest = apl_run["binding_digest"]
    else:
        start_digest = hashlib.sha256(json.dumps({"root": str(root), "operation_id": operation_id}, sort_keys=True).encode()).hexdigest()
    with closing(_connect(path)) as db:
        db.execute("BEGIN IMMEDIATE")
        prior = db.execute("SELECT start_digest,state FROM managed_worker_runs WHERE run_id=?", (target_id,)).fetchone()
        if prior and prior[0] != start_digest:
            db.rollback()
            raise WorkerError("worker_run_idempotency_conflict")
        if prior and not resume_run:
            worker = db.execute("SELECT worker_id FROM managed_workers WHERE workspace_id=?", (workspace_id,)).fetchone()
            db.rollback()
            return {"worker_id": worker[0] if worker else "", "workspace_id": workspace_id,
                    "run_id": target_id, "state": prior[1], "detached": True, "reused": True}
        row = db.execute("SELECT worker_id,pid,process_marker,root_path,root_identity FROM managed_workers WHERE workspace_id=?", (workspace_id,)).fetchone()
        if row and row[3:] != (str(root), workspace_id):
            db.rollback()
            raise WorkerError("worker_workspace_identity_conflict")
        if row and _pid_alive(row[1], row[2]):
            worker_id = row[0]
            db.rollback()
        else:
            db.rollback()
            worker_id = "af-worker-" + uuid.uuid4().hex
            command = [sys.executable, "-m", "agentflow.worker", "serve", str(root), worker_id]
            err_dir = root / ".agentflow" / "runs"
            err_dir.mkdir(parents=True, exist_ok=True)
            with open(err_dir / f"{worker_id}.err.log", "a", encoding="utf-8") as err_handle:
                options = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL,
                           "stderr": err_handle, "close_fds": True}
                if os.name == "nt":
                    options["creationflags"] = (
                        subprocess.DETACHED_PROCESS
                        | subprocess.CREATE_NEW_PROCESS_GROUP
                        | subprocess.CREATE_BREAKAWAY_FROM_JOB
                    )
                else:
                    options["start_new_session"] = True
                process = subprocess.Popen(command, **options)
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                with closing(_connect(path)) as check:
                    attached = check.execute("SELECT worker_id,pid,process_marker FROM managed_workers WHERE workspace_id=?", (workspace_id,)).fetchone()
                if attached and attached[0] == worker_id and _pid_alive(attached[1], attached[2]):
                    break
                time.sleep(0.05)
            else:
                db.rollback()
                if process.poll() is not None:
                    raise WorkerError("worker_start_failed")
                raise WorkerError("worker_start_timeout")
    payload = json.dumps({"root": str(root), "argv": argv, "operation_id": operation_id,
                          "workspace_id": workspace_id, "start_digest": start_digest}, separators=(",", ":"))
    try:
        with _connect(path) as db:
            db.execute("BEGIN IMMEDIATE")
            if resume_run:
                pending = db.execute(
                    "SELECT command_id,payload_json FROM worker_commands "
                    "WHERE workspace_id=? AND kind='start' AND state IN ('queued','running') "
                    "ORDER BY created_at",
                    (workspace_id,),
                ).fetchall()
                duplicate = next((row for row in pending
                                  if json.loads(row[1]).get("operation_id") == operation_id), None)
                if duplicate:
                    db.rollback()
                    return {"worker_id": worker_id, "workspace_id": workspace_id,
                            "run_id": target_id, "state": "queued", "detached": True,
                            "reused": True, "command_id": duplicate[0]}
                updated = db.execute("UPDATE managed_worker_runs SET state='queued',updated_at=? WHERE run_id=? AND workspace_id=?",
                                     (_now(), target_id, workspace_id)).rowcount
                if updated != 1:
                    if resume_binding is None:
                        raise WorkerError("managed_resume_requires_existing_run")
                    db.execute("INSERT INTO managed_worker_runs VALUES(?,?,?,?,?,?)",
                               (target_id, workspace_id, start_digest, "queued", _now(), _now()))
            else:
                db.execute("INSERT INTO managed_worker_runs VALUES(?,?,?,?,?,?)",
                           (target_id, workspace_id, start_digest, "queued", _now(), _now()))
            db.execute("INSERT INTO worker_commands(workspace_id,command_id,kind,payload_json,state,created_at) VALUES(?,?,?,?,?,?)",
                       (workspace_id, uuid.uuid4().hex, "start", payload, "queued", _now()))
            db.execute("UPDATE managed_workers SET state_db=?,active_run_id=? WHERE workspace_id=?",
                       (str(path), target_id, workspace_id))
            db.commit()
    except sqlite3.OperationalError as exc:
        # Command queue is part of the same migration and this transaction.
        raise WorkerError("worker_command_store_unavailable") from exc
    return {"worker_id": worker_id, "workspace_id": workspace_id, "run_id": target_id,
            "state": "queued", "detached": True}


def inspect(root, run_id=None):
    path = _db(root)
    if not path.is_file():
        return None
    with closing(_connect(path)) as db:
        worker = db.execute("SELECT worker_id,pid,process_marker,heartbeat_at,root_identity,state_db,active_run_id FROM managed_workers WHERE workspace_id=?", (_identity(root),)).fetchone()
        if not worker:
            return None
        if run_id or worker[6]:
            run_id = run_id or worker[6]
            row = db.execute("SELECT r.run_id,r.state,r.start_digest,r.created_at,r.updated_at,w.workspace_id FROM managed_worker_runs r JOIN managed_workers w USING(workspace_id) WHERE r.run_id=? AND w.workspace_id=?", (run_id, _identity(root))).fetchone()
            if row is None:
                # A start operation is remapped to its durable APL run once the
                # local contract exists; status remains addressable by its key.
                command_row = db.execute(
                    "SELECT payload_json FROM worker_commands WHERE workspace_id=? AND kind='start' "
                    "ORDER BY created_at DESC", (_identity(root),)).fetchall()
                operation = next((json.loads(item[0]) for item in command_row
                                  if json.loads(item[0]).get("operation_id") == run_id), None)
                if operation:
                    contract = db.execute("SELECT contract_id FROM apl_local_execution_contracts "
                                          "WHERE operation_id=?", (run_id,)).fetchone()
                    apl_run = (db.execute("SELECT run_id FROM apl_authorized_runs WHERE grant_id IN "
                                          "(SELECT contract_id FROM apl_local_execution_contracts WHERE operation_id=?)",
                                          (run_id,)).fetchone() if contract else None)
                    if apl_run:
                        row = db.execute("SELECT r.run_id,r.state,r.start_digest,r.created_at,r.updated_at,w.workspace_id "
                                         "FROM managed_worker_runs r JOIN managed_workers w USING(workspace_id) "
                                         "WHERE r.run_id=? AND w.workspace_id=?",
                                         (apl_run[0], _identity(root))).fetchone()
            if row is None:
                return None
            # A start operation key is remapped to the immutable APL run ID
            # above. Read its APL projection using that same resolved identity.
            run_id = row[0]
            run = {"run_id": row[0], "state": row[1], "start_digest": row[2], "created_at": row[3], "updated_at": row[4]}
            try:
                apl = db.execute("SELECT status,reason,jobs_started,attempts,consumed_seconds FROM apl_authorized_runs WHERE run_id=?", (run_id,)).fetchone()
                if apl:
                    run["apl"] = dict(zip(("status", "reason", "jobs_started", "attempts", "consumed_seconds"), apl))
            except sqlite3.OperationalError:
                pass
        else:
            run = None
        base, mapped_run = worker[5], worker[6]
        active = _pid_alive(worker[1], worker[2])
        if not active:
            try:
                from .runtime.local import LocalRuntime
                from .agents import ProcessIdentity
                marker = LocalRuntime._linux_marker(worker[1]) if os.name != "nt" else ""
                child = ProcessIdentity(worker[1], "", str(worker[1]), marker, marker)
                if marker and LocalRuntime.identity_matches(child):
                    LocalRuntime.cancel_orphan(child)
            except Exception:
                pass
        result = {"worker_id": worker[0], "pid": worker[1], "active": active,
                "heartbeat_at": worker[3], "workspace_id": _identity(root), "run": run,
                "mapped_run_id": mapped_run or None, "state_db": base}
        result["supervisor"] = supervisor_status(root, run_id=(run.get("run_id") if run else run_id))
        return result


def command(root, kind, run_id=None):
    root = Path(root).resolve(strict=True)
    path, workspace_id = _db(root), _identity(root)
    if kind not in {"pause", "resume", "cancel"}:
        raise WorkerError("worker_command_invalid")
    status = inspect(root, run_id)
    if status is None or status["run"] is None:
        raise WorkerError("worker_run_not_found")
    if not status["active"]:
        raise WorkerError("worker_not_active; explicit safe restart required")
    run = status["run"].get("apl")
    apl_status = run["status"] if run else status["run"]["state"]
    if kind == "pause":
        if apl_status != "running":
            return {"run_id": run_id, "state": "not_running", "apl_status": apl_status}
        payload = json.dumps({"root": str(root), "run_id": run_id}, separators=(",", ":"))
        with _connect(path) as db:
            db.execute("UPDATE managed_worker_runs SET state='pause_requested',updated_at=? WHERE run_id=?", (_now(), run_id))
            db.execute("INSERT INTO worker_commands(workspace_id,command_id,kind,payload_json,state,created_at) VALUES(?,?,?,?,?,?)",
                       (workspace_id, uuid.uuid4().hex, "pause", payload, "queued", _now()))
        return {"run_id": run_id, "state": "pause_queued"}
    if kind == "resume":
        if apl_status == "running":
            return {"run_id": run_id, "state": "already_running"}
        payload = json.dumps({"root": str(root), "run_id": run_id}, separators=(",", ":"))
        with _connect(path) as db:
            db.execute("BEGIN IMMEDIATE")
            pending = db.execute(
                "SELECT command_id FROM worker_commands WHERE workspace_id=? AND kind='resume' "
                "AND state IN ('queued','running') AND json_extract(payload_json,'$.run_id')=? LIMIT 1",
                (workspace_id, run_id)).fetchone()
            if pending:
                db.commit()
                return {"run_id": run_id, "state": "resume_queued", "command_id": pending[0],
                        "reused": True}
            db.execute("UPDATE managed_worker_runs SET state='queued',updated_at=? WHERE run_id=?", (_now(), run_id))
            db.execute("INSERT INTO worker_commands(workspace_id,command_id,kind,payload_json,state,created_at) VALUES(?,?,?,?,?,?)",
                       (workspace_id, uuid.uuid4().hex, "resume", payload, "queued", _now()))
            db.commit()
        return {"run_id": run_id, "state": "resume_queued"}
    payload = json.dumps({"root": str(root), "run_id": run_id}, separators=(",", ":"))
    with _connect(path) as db:
        db.execute("UPDATE managed_worker_runs SET state='cancel_requested',updated_at=? WHERE run_id=?", (_now(), run_id))
        db.execute("INSERT INTO worker_commands(workspace_id,command_id,kind,payload_json,state,created_at) VALUES(?,?,?,?,?,?)",
                   (workspace_id, uuid.uuid4().hex, "cancel", payload, "queued", _now()))
    return {"run_id": run_id, "state": "cancel_queued"}


def request_stop(root):
    """Queue an orderly Worker exit only after its run and command queues are idle."""
    root = Path(root).resolve(strict=True)
    path, workspace_id = _db(root), _identity(root)
    status = inspect(root)
    if status is None or not status["active"]:
        return {"state": "not_running"}
    with _connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        worker = db.execute("SELECT worker_id,pid,process_marker FROM managed_workers "
                            "WHERE workspace_id=?", (workspace_id,)).fetchone()
        if not worker or worker[1] != status["pid"] or not _pid_alive(worker[1], worker[2]):
            db.rollback()
            raise WorkerError("worker_identity_changed")
        queued = db.execute("SELECT command_id FROM worker_commands WHERE workspace_id=? "
                            "AND kind='shutdown' AND state IN ('queued','running') "
                            "LIMIT 1", (workspace_id,)).fetchone()
        if queued:
            db.commit()
            return {"worker_id": worker[0], "state": "shutdown_queued", "reused": True}
        pending = db.execute("SELECT kind FROM worker_commands WHERE workspace_id=? "
                             "AND state IN ('queued','running')", (workspace_id,)).fetchone()
        active_run = db.execute("SELECT state FROM managed_worker_runs WHERE workspace_id=? "
                                "AND state IN ('queued','running','pause_requested','cancel_requested') "
                                "LIMIT 1", (workspace_id,)).fetchone()
        if pending or active_run:
            db.rollback()
            raise WorkerError("worker_shutdown_requires_idle_run_and_queue")
        command_id = uuid.uuid4().hex
        payload = json.dumps({"root": str(root), "workspace_id": workspace_id,
                              "worker_id": worker[0], "pid": worker[1],
                              "process_marker": worker[2]}, separators=(",", ":"))
        db.execute("INSERT INTO worker_commands(workspace_id,command_id,kind,payload_json,state,created_at) "
                   "VALUES(?,?,?,?,?,?)", (workspace_id, command_id, "shutdown", payload,
                                            "queued", _now()))
        db.commit()
    return {"worker_id": worker[0], "state": "shutdown_queued", "command_id": command_id}


def _process_shutdown_command(path, workspace_id, command_id, request):
    """Fence shutdown to the idle worker instance that received the request."""
    with _connect(path) as db:
        db.execute("BEGIN IMMEDIATE")
        worker = db.execute("SELECT worker_id,pid,process_marker FROM managed_workers "
                            "WHERE workspace_id=?", (workspace_id,)).fetchone()
        pending = db.execute("SELECT command_id FROM worker_commands WHERE workspace_id=? "
                             "AND state IN ('queued','running') AND command_id!=? LIMIT 1",
                             (workspace_id, command_id)).fetchone()
        active_run = db.execute("SELECT run_id FROM managed_worker_runs WHERE workspace_id=? "
                                "AND state IN ('queued','running','pause_requested','cancel_requested') "
                                "LIMIT 1", (workspace_id,)).fetchone()
        current_marker = _pid_marker(os.getpid())
        valid_owner = (worker is not None and worker ==
                       (request.get("worker_id"), os.getpid(), current_marker)
                       and request.get("pid") == os.getpid()
                       and request.get("process_marker") == current_marker)
        if not valid_owner or pending or active_run:
            reason = ("worker_shutdown_owner_mismatch" if not valid_owner else
                      "worker_shutdown_pending_command" if pending else
                      "worker_shutdown_active_run")
            db.execute("UPDATE worker_commands SET state='failed',result_json=? WHERE command_id=? "
                       "AND state='running'", (json.dumps({"error": reason}),
                                                command_id))
            db.commit()
            return False
        now = _now()
        db.execute("UPDATE worker_commands SET state='completed',result_json=? WHERE command_id=? "
                   "AND state='running'", (json.dumps({"state": "stopped"}), command_id))
        db.execute("UPDATE managed_workers SET pid=0,process_marker=NULL,heartbeat_at=?,updated_at=? "
                   "WHERE workspace_id=? AND worker_id=? AND pid=?",
                   (now, now, workspace_id, worker[0], os.getpid()))
        db.commit()
    try:
        from .observability import LiveEventBus
        LiveEventBus(path).emit("workspace", "worker_stopped", worker_id=worker[0],
                                payload={"command_id": command_id, "state": "stopped"})
    except Exception:
        pass
    return True


def _run_managed_command(path, command_id, kind, request):
    from .observability import LiveEventBus
    bus = LiveEventBus(path)
    event_run_id = request.get("run_id") or request.get("operation_id") or command_id
    bus.emit(event_run_id, f"worker_command_{kind}_started", payload={"command_id": command_id})
    try:
        if kind == "start":
            from .apl import SQLiteAuthorizedExecutionStore
            # The first managed request may be the first APL operation after
            # `agentflow init`; create the existing APL tables before looking
            # up an idempotent contract or recording a child failure.
            store = SQLiteAuthorizedExecutionStore(str(path))
            start_operation = request["operation_id"]
            local = store.local_contract_for_operation(start_operation)
            run = store.run_for_contract(local[0].contract_id) if local else None
            if run:
                with closing(_connect(path)) as db:
                    db.execute("UPDATE managed_worker_runs SET run_id=?,state='running',updated_at=? WHERE run_id=?",
                               (run["run_id"], _now(), start_operation))
                    db.execute("UPDATE managed_workers SET active_run_id=? WHERE workspace_id=? AND active_run_id=?",
                               (run["run_id"], request["workspace_id"], start_operation))
            args = request["argv"]
        elif kind == "resume":
            args = ["apl", "run-resume", "--path", request["root"], "--run-id", request["run_id"]]
        else:
            args = ["apl", "run-cancel", "--path", request["root"], "--run-id", request["run_id"]]
        env = os.environ.copy()
        if kind == "start":
            env["AGENTFLOW_MANAGED_OPERATION"] = request["operation_id"]
        elif kind == "resume":
            env["AGENTFLOW_MANAGED_OPERATION"] = "resume:" + request["run_id"]
        with tempfile.TemporaryFile() as stdout_file, tempfile.TemporaryFile() as stderr_file:
            process = subprocess.Popen(
                [sys.executable, "-c", "import sys; from agentflow.cli import main; raise SystemExit(main(sys.argv[1:]))", *args],
                env=env, stdout=stdout_file, stderr=stderr_file)
            result = process.wait()
            stdout_digest, stdout_tail = _digest_output(stdout_file)
            stderr_digest, stderr_tail = _digest_output(stderr_file)
        diagnostic = _safe_cli_diagnostic(stdout_tail, stderr_tail)
        state = "completed" if result == 0 else "failed"
        if kind == "start":
            with closing(_connect(path)) as db:
                runs = db.execute("SELECT run_id,status FROM apl_authorized_runs WHERE grant_id IN (SELECT contract_id FROM apl_local_execution_contracts WHERE operation_id=?)", (request["operation_id"],)).fetchall()
                for run_id, apl_state in runs:
                    managed_state = "completed" if apl_state == "completed" else "cancelled" if apl_state == "cancelled" else state
                    db.execute("UPDATE managed_worker_runs SET state=?,updated_at=? WHERE run_id=? AND start_digest=?", (managed_state, _now(), run_id, request["start_digest"]))
                if not runs:
                    db.execute("UPDATE managed_worker_runs SET state=?,updated_at=? WHERE run_id=? AND start_digest=?",
                               (state, _now(), request["operation_id"], request["start_digest"]))
        else:
            with closing(_connect(path)) as db:
                apl = db.execute("SELECT status,reason FROM apl_authorized_runs WHERE run_id=?", (request["run_id"],)).fetchone()
                managed_state = "paused" if apl and apl[0] == "blocked" and apl[1] == "paused_at_task_boundary" else "completed" if apl and apl[0] == "completed" else "cancelled" if apl and apl[0] == "cancelled" else state
                db.execute("UPDATE managed_worker_runs SET state=?,updated_at=? WHERE run_id=?", (managed_state, _now(), request["run_id"]))
    except BaseException as exc:
        state = "unknown" if isinstance(exc, KeyboardInterrupt) else "failed"
        error = type(exc).__name__
        with closing(_connect(path)) as db:
            if kind == "start":
                runs = db.execute("SELECT run_id FROM apl_authorized_runs WHERE grant_id IN (SELECT contract_id FROM apl_local_execution_contracts WHERE operation_id=?)", (request.get("operation_id", ""),)).fetchall()
                for (run_id,) in runs:
                    db.execute("UPDATE managed_worker_runs SET state=?,updated_at=? WHERE run_id=?", (state, _now(), run_id))
            else:
                db.execute("UPDATE managed_worker_runs SET state=?,updated_at=? WHERE run_id=?", (state, _now(), request.get("run_id", "")))
            db.execute("UPDATE worker_commands SET state='failed',result_json=? WHERE command_id=?", (json.dumps({"error": error}), command_id))
    else:
        with closing(_connect(path)) as db:
            result_data = {"exit_code": result, "stdout_sha256": stdout_digest,
                           "stderr_sha256": stderr_digest, "diagnostic": diagnostic}
            db.execute("UPDATE worker_commands SET state='completed',result_json=? WHERE command_id=?",
                       (json.dumps(result_data, sort_keys=True, separators=(",", ":")), command_id))
        bus.emit(event_run_id, f"worker_command_{kind}_completed", payload=result_data)


def _digest_output(stream, *, tail_bytes=65536):
    digest = hashlib.sha256()
    stream.seek(0)
    tail = b""
    while True:
        chunk = stream.read(65536)
        if not chunk:
            break
        digest.update(chunk)
        tail = (tail + chunk)[-tail_bytes:]
    return "sha256:" + digest.hexdigest(), tail.decode("utf-8", errors="replace")


def _safe_cli_diagnostic(output, stderr=""):
    """Retain only short machine identifiers; never persist child output text."""
    import re
    safe = {}
    allowed = {"event", "status", "state", "decision", "reason_code", "run_id", "cycle_id"}
    for line in reversed(output.splitlines()):
        try:
            item = json.loads(line)
        except (TypeError, ValueError):
            continue
        if type(item) is not dict:
            continue
        for key in allowed:
            value = item.get(key)
            if isinstance(value, str) and len(value) <= 128 and re.fullmatch(r"[A-Za-z0-9_.:-]+", value):
                safe[key] = value
        if safe:
            break
    if not safe:
        for line in reversed(stderr.splitlines()):
            match = re.match(r"\s*(?:Erro|Error):\s*([A-Za-z0-9_.:-]{3,128})", line)
            if match:
                safe["error_code"] = match.group(1)
                break
    return safe


def _recover_interrupted_commands(root, worker_id, *, max_attempts=3, exclude_command_ids=()):
    """Recover only commands whose replay is idempotent and whose APL state permits it."""
    root = Path(root).resolve(strict=True)
    path, workspace_id = _db(root), _identity(root)
    from .observability import LiveEventBus
    bus = LiveEventBus(path)
    with closing(_connect(path)) as db:
        rows = db.execute(
            "SELECT command_id,kind,payload_json,result_json FROM worker_commands "
            "WHERE workspace_id=? AND state='running' ORDER BY created_at", (workspace_id,)).fetchall()
    for command_id, kind, encoded, prior_result in rows:
        if command_id in exclude_command_ids:
            continue
        request = json.loads(encoded)
        prior = json.loads(prior_result) if prior_result else {}
        attempts = int(prior.get("recovery_attempts", 0))
        safe = False
        reason = "interrupted_command_effect_unresolved"
        run_id = request.get("run_id", "")
        apl = None
        if run_id and kind != "cancel":
            with closing(_connect(path)) as db:
                owner = db.execute("SELECT owner_pid,owner_marker FROM apl_authorized_runs "
                                   "WHERE run_id=? AND status IN ('ready','running')", (run_id,)).fetchone()
            if owner and _pid_alive(owner[0], owner[1]):
                # A client/worker restart must not interrupt a still-live inference.
                continue
        if kind == "start":
            from .apl import SQLiteAuthorizedExecutionStore
            store = SQLiteAuthorizedExecutionStore(str(path), initialize=False)
            local = store.local_contract_for_operation(request.get("operation_id", ""))
            run = store.run_for_contract(local[0].contract_id) if local else None
            if run is None:
                safe, reason = True, "start_interrupted_before_run_persisted"
            else:
                run_id = run["run_id"]
                apl = store.status(run_id)
                with closing(_connect(path)) as db:
                    owner = db.execute("SELECT owner_pid,owner_marker FROM apl_authorized_runs "
                                       "WHERE run_id=?", (run_id,)).fetchone()
                if owner and _pid_alive(owner[0], owner[1]):
                    continue
                if apl.get("status") in {"completed", "cancelled"}:
                    terminal = apl["status"]
                    with closing(_connect(path)) as db:
                        db.execute("UPDATE worker_commands SET state='completed',result_json=? "
                                   "WHERE command_id=? AND state='running'",
                                   (json.dumps({"recovered_terminal_state": terminal}), command_id))
                        db.execute("UPDATE managed_worker_runs SET state=?,updated_at=? WHERE run_id=?",
                                   (terminal, _now(), run_id))
                    bus.emit(run_id, "worker_command_terminal_reconciled", worker_id=worker_id,
                             payload={"command_id": command_id, "state": terminal})
                    continue
                else:
                    store.recover_unfinished(now=_now())
                    apl = store.status(run_id)
                    reason = "run_effect_unknown_preserved_for_ifr"
        else:
            with closing(_connect(path)) as db:
                apl = db.execute("SELECT status,reason FROM apl_authorized_runs WHERE run_id=?", (run_id,)).fetchone()
            if kind == "cancel" and apl and apl[0] not in {"completed", "cancelled"}:
                safe, reason = True, "idempotent_cancel_interrupted"
            elif kind == "pause" and apl and apl[0] == "running":
                safe, reason = True, "pause_interrupted_at_task_boundary"
            elif kind == "resume" and apl and apl[0] == "blocked" and apl[1] == "paused_at_task_boundary":
                safe, reason = True, "resume_interrupted_without_active_task"
            elif kind == "resume" and apl and apl[0] == "ready":
                with closing(_connect(path)) as db:
                    task_states = {item[0] for item in db.execute(
                        "SELECT status FROM apl_authorized_run_tasks WHERE run_id=?", (run_id,))}
                if not task_states.intersection({"reserved", "running", "unknown"}):
                    safe, reason = True, "resume_ready_run_without_inflight_effect"
            elif apl and apl[0] == "blocked" and apl[1] == "ifr_intervention_required":
                reason = "ifr_intervention_required_preserved"
        if safe and attempts < max_attempts:
            attempts += 1
            result = json.dumps({"recovery_attempts": attempts, "recovery_reason": reason},
                                sort_keys=True, separators=(",", ":"))
            with closing(_connect(path)) as db:
                db.execute("UPDATE worker_commands SET state='queued',result_json=? "
                           "WHERE command_id=? AND state='running'", (result, command_id))
            bus.emit(run_id or request.get("operation_id", command_id), "worker_command_requeued_after_interruption",
                     worker_id=worker_id, payload={"command_id": command_id, "kind": kind,
                                                   "attempt": attempts, "reason": reason})
        else:
            if safe and attempts >= max_attempts:
                reason = "recovery_attempt_limit_exhausted"
            result = json.dumps({"recovery_attempts": attempts, "reason": reason},
                                sort_keys=True, separators=(",", ":"))
            with closing(_connect(path)) as db:
                db.execute("UPDATE worker_commands SET state='failed',result_json=? "
                           "WHERE command_id=? AND state='running'", (result, command_id))
                if run_id:
                    db.execute("UPDATE managed_worker_runs SET state='blocked',updated_at=? "
                               "WHERE run_id=? AND state IN ('running','queued')", (_now(), run_id))
            bus.emit(run_id or request.get("operation_id", command_id), "worker_command_recovery_blocked",
                     worker_id=worker_id, payload={"command_id": command_id, "kind": kind,
                                                   "reason": reason, "manual_action": reason.endswith("preserved") or "unknown" in reason})


def _process_pause_command(path, workspace_id, command_id, run_id):
    """Pause at a task boundary, or finish a late request without spinning."""
    with closing(_connect(path)) as db:
        db.execute("BEGIN IMMEDIATE")
        run = db.execute(
            "SELECT status,reason FROM apl_authorized_runs WHERE run_id=?", (run_id,)
        ).fetchone()
        if run is None:
            result = {"paused": False, "reason": "run_not_found"}
        elif run[0] == "running":
            tasks = db.execute(
                "SELECT status FROM apl_authorized_run_tasks WHERE run_id=?", (run_id,)
            ).fetchall()
            if any(item[0] in {"reserved", "running"} for item in tasks):
                db.execute("UPDATE worker_commands SET state='queued' WHERE command_id=?", (command_id,))
                db.commit()
                return False
            db.execute(
                "UPDATE apl_authorized_runs SET status='blocked',reason='paused_at_task_boundary',"
                "owner_pid=NULL,owner_marker=NULL WHERE run_id=?", (run_id,)
            )
            db.execute("UPDATE managed_worker_runs SET state='paused',updated_at=? WHERE run_id=?",
                       (_now(), run_id))
            result = {"paused": True, "reason": "paused_at_task_boundary"}
        else:
            paused = run[0] == "blocked" and run[1] == "paused_at_task_boundary"
            if run[0] in {"completed", "cancelled"}:
                db.execute("UPDATE managed_worker_runs SET state=?,updated_at=? WHERE run_id=?",
                           (run[0], _now(), run_id))
            result = {"paused": paused, "reason": "already_paused" if paused else "run_terminal",
                      "run_status": run[0]}
        db.execute("UPDATE worker_commands SET state='completed',result_json=? WHERE command_id=?",
                   (json.dumps(result, sort_keys=True, separators=(",", ":")), command_id))
        db.commit()
    from .observability import LiveEventBus
    LiveEventBus(path).emit(run_id, "worker_command_pause_completed", payload=result)
    return True


def _serve(root, worker_id):
    import threading
    root = Path(root).resolve(strict=True)
    workspace_id = _identity(root)
    _record_worker(root, workspace_id, worker_id, os.getpid(), _worker_marker())
    path = _db(root)
    _recover_interrupted_commands(root, worker_id)
    active_thread = None
    active_command_id = ""
    limits = SupervisorLimits.from_environment()
    last_supervision = 0.0
    while True:
        if active_thread is not None and not active_thread.is_alive():
            active_thread = None
            active_command_id = ""
        with _connect(path) as db:
            now = _now()
            db.execute("UPDATE managed_workers SET heartbeat_at=?,updated_at=? WHERE workspace_id=? AND worker_id=? AND pid=?",
                       (now, now, workspace_id, worker_id, os.getpid()))
            if active_thread is None:
                row = db.execute("SELECT command_id,kind,payload_json FROM worker_commands WHERE workspace_id=? AND state='queued' ORDER BY created_at,command_id LIMIT 1", (workspace_id,)).fetchone()
            else:
                row = db.execute("SELECT command_id,kind,payload_json FROM worker_commands WHERE workspace_id=? AND state='queued' AND kind IN ('pause','cancel') ORDER BY created_at,command_id LIMIT 1", (workspace_id,)).fetchone()
            if row:
                command_id, kind, payload = row
                changed = db.execute("UPDATE worker_commands SET state='running' WHERE command_id=? AND state='queued'", (command_id,)).rowcount
                if not changed:
                    row = None
        # Do not recover the row between marking it running and starting its thread.
        if row is None and time.monotonic() - last_supervision >= limits.monitor_seconds:
            try:
                _supervise(root, worker_id, limits, active_command_id=active_command_id)
            except Exception as exc:
                # Supervision is best effort and must never stall task processing;
                # its failure is still visible through the existing event stream.
                try:
                    from .observability import LiveEventBus
                    LiveEventBus(path).emit("workspace", "supervisor_tick_failed",
                                            worker_id=worker_id,
                                            payload={"error_type": type(exc).__name__})
                except Exception:
                    pass
            last_supervision = time.monotonic()
        if row:
            request = json.loads(payload)
            if kind == "pause":
                if not _process_pause_command(path, workspace_id, command_id, request["run_id"]):
                    time.sleep(0.2)
                continue
            if kind == "shutdown":
                if _process_shutdown_command(path, workspace_id, command_id, request):
                    return
                continue
            if kind == "cancel":
                _run_managed_command(path, command_id, kind, request)
                continue
            active_thread = threading.Thread(target=_run_managed_command, args=(path, command_id, kind, request), daemon=True)
            active_thread.start()
            active_command_id = command_id
            continue
        time.sleep(0.15)


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser(prog="agentflow.worker")
    sub = parser.add_subparsers(dest="command", required=True)
    serve = sub.add_parser("serve")
    serve.add_argument("root", type=Path)
    serve.add_argument("worker_id")
    args = parser.parse_args(argv)
    _serve(args.root, args.worker_id)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
