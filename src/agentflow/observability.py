"""Live Execution Observability (K): structured events, heartbeats, and reconnectable cursors."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
from datetime import timedelta
from typing import Any


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _connect(db_path: Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(db_path, timeout=10, isolation_level=None)
    conn.execute("PRAGMA busy_timeout=10000")
    conn.row_factory = sqlite3.Row
    return conn


EVENT_SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS live_execution_events(
        seq INTEGER PRIMARY KEY AUTOINCREMENT,
        run_id TEXT NOT NULL,
        event_type TEXT NOT NULL,
        worker_id TEXT NOT NULL DEFAULT '',
        task_id TEXT NOT NULL DEFAULT '',
        payload_json TEXT NOT NULL DEFAULT '{}',
        created_at TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_live_events_run_seq ON live_execution_events(run_id, seq)",
    """CREATE TABLE IF NOT EXISTS live_event_retention(
        run_id TEXT PRIMARY KEY, expired_through INTEGER NOT NULL DEFAULT 0
    )""",
    """CREATE TABLE IF NOT EXISTS provider_availability_observations(
        scope_type TEXT NOT NULL CHECK(scope_type IN ('provider','executor')),
        scope_id TEXT NOT NULL, status TEXT NOT NULL, failure_class TEXT NOT NULL,
        observed_at TEXT NOT NULL, cooldown_until TEXT,
        PRIMARY KEY(scope_type,scope_id)
    )""",
)

_TERMINAL = {"task_completed", "task_failed", "run_completed", "worker_command_start_completed"}


def _table_exists(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (name,)).fetchone() is not None


def _health(last: str, status: str, *, late_seconds: float = 30, disconnected_seconds: float = 90) -> str:
    if status in {"completed", "failed", "cancelled", "stopped"}:
        return "ended"
    try:
        age = (datetime.now(timezone.utc) - datetime.fromisoformat(last)).total_seconds()
    except (ValueError, TypeError):
        return "unknown"
    if age > disconnected_seconds:
        return "disconnected"
    if age > late_seconds:
        return "late"
    return "active"


class LiveEventBus:
    """Append-only SQLite event stream supporting incremental polling and reconnect recovery."""

    def __init__(self, db_path: Path, *, max_events_per_run: int | None = None) -> None:
        self.db_path = Path(db_path)
        if max_events_per_run is not None and max_events_per_run < 1:
            raise ValueError("max_events_per_run must be positive")
        self.max_events_per_run = max_events_per_run
        with closing(_connect(self.db_path)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                for stmt in EVENT_SCHEMA:
                    conn.execute(stmt)
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def emit(
        self,
        run_id: str,
        event_type: str,
        *,
        worker_id: str = "",
        task_id: str = "",
        payload: dict[str, Any] | None = None,
    ) -> int:
        now = _now_iso()
        with closing(_connect(self.db_path)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                cur = conn.execute(
                    """
                    INSERT INTO live_execution_events(run_id, event_type, worker_id, task_id, payload_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (run_id, event_type, worker_id, task_id, json.dumps(payload or {}), now),
                )
                seq = int(cur.lastrowid)
                conn.execute("COMMIT")
                if self.max_events_per_run is not None:
                    self.prune(run_id, max_events=self.max_events_per_run)
                return seq
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def observe_provider_failure(self, candidate, failure_class: str, cooldown_seconds: float) -> None:
        """Persist observed health in the existing operational SQLite database.

        Quota limits are scoped to the provider when the binding exposes one;
        other failures stay scoped to the exact executor/model binding.
        """
        if failure_class not in {"quota", "infrastructure", "timeout"}:
            return
        if type(cooldown_seconds) not in (int, float) or cooldown_seconds < 0:
            raise ValueError("cooldown duration must be nonnegative")
        observed = datetime.now(timezone.utc)
        provider_scope = str(candidate.provider or candidate.agent)
        if failure_class == "quota":
            scope_type, scope_id = "provider", provider_scope
        else:
            scope_type = "executor"
            scope_id = "\0".join((candidate.agent, candidate.provider, candidate.model))
        until = (observed + timedelta(seconds=cooldown_seconds)).isoformat()
        status = "rate_limited" if failure_class == "quota" else "unavailable"
        with closing(_connect(self.db_path)) as conn:
            conn.execute("""INSERT INTO provider_availability_observations
                (scope_type,scope_id,status,failure_class,observed_at,cooldown_until)
                VALUES(?,?,?,?,?,?) ON CONFLICT(scope_type,scope_id) DO UPDATE SET
                status=excluded.status,failure_class=excluded.failure_class,
                observed_at=excluded.observed_at,cooldown_until=excluded.cooldown_until""",
                (scope_type, scope_id, status, failure_class, observed.isoformat(), until))

    def provider_cooldown_active(self, candidate) -> bool:
        now = datetime.now(timezone.utc).isoformat()
        provider_scope = str(candidate.provider or candidate.agent)
        executor_scope = "\0".join((candidate.agent, candidate.provider, candidate.model))
        with closing(_connect(self.db_path)) as conn:
            row = conn.execute("""SELECT 1 FROM provider_availability_observations
                WHERE ((scope_type='provider' AND scope_id=?) OR
                       (scope_type='executor' AND scope_id=?))
                  AND cooldown_until>? LIMIT 1""",
                (provider_scope, executor_scope, now)).fetchone()
        return row is not None

    def fetch_events(self, run_id: str, *, since_seq: int = 0, limit: int = 100) -> list[dict[str, Any]]:
        if since_seq < 0 or limit < 1 or limit > 1000:
            raise ValueError("since_seq must be nonnegative and limit must be between 1 and 1000")
        with closing(_connect(self.db_path)) as conn:
            rows = conn.execute(
                """
                SELECT seq, run_id, event_type, worker_id, task_id, payload_json, created_at
                FROM live_execution_events
                WHERE run_id=? AND seq > ?
                ORDER BY seq ASC
                LIMIT ?
                """,
                (run_id, since_seq, limit),
            ).fetchall()
        return [
            {
                "seq": r["seq"],
                "run_id": r["run_id"],
                "event_type": r["event_type"],
                "worker_id": r["worker_id"],
                "task_id": r["task_id"],
                "payload": json.loads(r["payload_json"]),
                "created_at": r["created_at"],
            }
            for r in rows
        ]

    def checklist(self, run_id: str, *, since_seq: int = 0,
                  since_apl_event_id: int = 0, limit: int = 100) -> dict[str, Any]:
        """Build a reconnectable LEC view from authoritative APL rows and event journals."""
        from .apl import SQLiteAuthorizedExecutionStore
        state = SQLiteAuthorizedExecutionStore(str(self.db_path), initialize=False).load(run_id)
        try:
            plan = json.loads(state["plan_json"])
        except (TypeError, ValueError):
            plan = {}
        try:
            binding = json.loads(state["binding_json"])
        except (TypeError, ValueError):
            binding = {}
        plan_jobs = plan if isinstance(plan, list) else plan.get("jobs", ())
        event_page = self.fetch_page(run_id, since_seq=since_seq, limit=limit)
        events = self.fetch_all(run_id)
        live = {event["task_id"]: event for event in events if event["task_id"]}
        tasks = []
        processes = []
        running_count = sum(row["status"] == "running" for row in state["tasks"])
        for row in state["tasks"]:
            job_id = row["job_id"]
            node = next((item for item in plan_jobs
                         if item.get("job_id") == job_id or item.get("id") == job_id), {})
            event = live.get(job_id, {})
            payload = event.get("payload", {})
            status = row["status"]
            mapped = {"pending": "pending", "ready": "pending", "reserved": "pending",
                      "retryable": "recovery", "running": "running",
                      "completed": "completed", "failed": "failed", "paused": "paused",
                      "blocked": "blocked", "cancelled": "cancelled", "unknown": "recovery"}.get(status, status)
            tasks.append({"id": job_id, "title": node.get("title") or node.get("goal") or job_id,
                          "parent_id": node.get("parent_id"), "depends_on": node.get("depends_on", []),
                          "status": mapped, "agent": payload.get("agent") or event.get("worker_id")
                          or binding.get("executor_id") or None,
                          "parallel": status == "running" and running_count > 1,
                          "attempts": row["attempts"],
                          "evidence_digest": row["evidence_digest"]})
            if row.get("process_identity_json"):
                try:
                    identity = json.loads(row["process_identity_json"])
                except (TypeError, ValueError):
                    identity = {"recorded": True}
                try:
                    from .apl.authorized_execution import _process_matches
                    active = (isinstance(identity, dict) and type(identity.get("pid")) is int
                              and _process_matches(identity["pid"],
                                                   str(identity.get("started_at", ""))))
                except (ImportError, OSError, ValueError):
                    active = False
                processes.append({"task_id": job_id, "identity": identity,
                                  "state": "active" if active and status == "running" else "stopped"})
        for event in events:
            identity = event["payload"].get("process_identity")
            if identity:
                processes.append({"task_id": event["task_id"], "identity": identity,
                                  "state": event["payload"].get("process_state", event["event_type"])})
        completed = sum(item["status"] == "completed" for item in tasks)
        activities = [{"seq": event["seq"], "task_id": event["task_id"],
                       "type": event["event_type"], "agent": event["worker_id"],
                       "at": event["created_at"], "source": "live"}
                      for event in event_page["events"]]
        apl_events = [event for event in state["events"]
                      if event["event_id"] > since_apl_event_id]
        activities.extend({"seq": event["event_id"], "task_id": event["job_id"],
                           "type": event["event_type"], "agent": None,
                           "at": event["occurred_at"], "source": "apl"}
                          for event in apl_events[-20:])
        activities = activities[-40:]
        return {"run_id": run_id, "status": state["status"],
                "completed": completed, "total": len(tasks), "tasks": tasks,
                "activities": activities, "processes": processes,
                "next_apl_event_id": (apl_events[-1]["event_id"] if apl_events
                                       else since_apl_event_id),
                "next_seq": event_page["next_seq"], "has_more": event_page["has_more"],
                "cursor_expired": event_page["cursor_expired"]}

    def fetch_page(self, run_id: str, *, since_seq: int = 0, limit: int = 100) -> dict[str, Any]:
        """Read one stable cursor page, including a lookahead in the same snapshot."""
        if since_seq < 0 or limit < 1 or limit > 1000:
            raise ValueError("since_seq must be nonnegative and limit must be between 1 and 1000")
        with closing(_connect(self.db_path)) as conn:
            conn.execute("BEGIN")
            expired = conn.execute("SELECT expired_through FROM live_event_retention WHERE run_id=?", (run_id,)).fetchone()
            first = conn.execute("SELECT MIN(seq) FROM live_execution_events WHERE run_id=?", (run_id,)).fetchone()[0]
            if expired and since_seq < expired[0] and since_seq != 0:
                conn.execute("COMMIT")
                return {"run_id": run_id, "events": [], "next_seq": since_seq, "has_more": False,
                        "cursor_expired": True, "first_available_seq": first}
            rows = conn.execute("SELECT seq,run_id,event_type,worker_id,task_id,payload_json,created_at "
                                "FROM live_execution_events WHERE run_id=? AND seq>? ORDER BY seq LIMIT ?",
                                (run_id, since_seq, limit + 1)).fetchall()
            conn.execute("COMMIT")
        rows = [{"seq": r["seq"], "run_id": r["run_id"], "event_type": r["event_type"],
                 "worker_id": r["worker_id"], "task_id": r["task_id"],
                 "payload": json.loads(r["payload_json"]), "created_at": r["created_at"]} for r in rows]
        page = rows[:limit]
        return {"run_id": run_id, "events": page,
                "next_seq": page[-1]["seq"] if page else since_seq,
                "has_more": len(rows) > limit, "cursor_expired": bool(expired and since_seq == 0 and expired[0]),
                "first_available_seq": first}

    def prune(self, run_id: str, *, max_events: int, batch_size: int = 100) -> int:
        """Bound display history; retain terminal evidence and never renumber cursors."""
        if max_events < 1 or batch_size < 1 or batch_size > 1000:
            raise ValueError("invalid retention limits")
        with closing(_connect(self.db_path)) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                count = conn.execute("SELECT COUNT(*) FROM live_execution_events WHERE run_id=?", (run_id,)).fetchone()[0]
                excess = max(0, count - max_events)
                if not excess:
                    conn.execute("COMMIT")
                    return 0
                # Only a contiguous prefix may be removed: a cursor cannot skip retained evidence.
                rows = conn.execute("SELECT seq,event_type FROM live_execution_events WHERE run_id=? ORDER BY seq LIMIT ?",
                                    (run_id, min(excess, batch_size))).fetchall()
                removable = []
                for row in rows:
                    if row["event_type"] in _TERMINAL or "review" in row["event_type"] or "recovery" in row["event_type"]:
                        break
                    removable.append(row["seq"])
                if removable:
                    conn.execute("DELETE FROM live_execution_events WHERE run_id=? AND seq<=?", (run_id, removable[-1]))
                    conn.execute("INSERT INTO live_event_retention(run_id,expired_through) VALUES(?,?) "
                                 "ON CONFLICT(run_id) DO UPDATE SET expired_through=MAX(expired_through,excluded.expired_through)",
                                 (run_id, removable[-1]))
                conn.execute("COMMIT")
                return len(removable)
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def state(self, run_id: str) -> dict[str, Any]:
        """Project current roles from durable events and existing worker tables."""
        agents: dict[str, dict[str, Any]] = {}
        with closing(_connect(self.db_path)) as conn:
            rows = conn.execute("SELECT seq,event_type,worker_id,task_id,payload_json,created_at FROM live_execution_events "
                                "WHERE run_id=? ORDER BY seq", (run_id,)).fetchall()
            for row in rows:
                payload = json.loads(row["payload_json"])
                role = payload.get("role") or ("reviewer" if "review" in row["event_type"] else "worker")
                agent_id = str(payload.get("agent") or row["worker_id"] or role)
                key = f"{role}:{agent_id}:{row['task_id']}"
                current = agents.setdefault(key, {"agent_id": agent_id, "role": role, "task_id": row["task_id"],
                                                  "run_id": run_id, "state": "unknown", "last_activity": None,
                                                  "progress": None, "failures": 0, "attempts": 0})
                current["last_activity"] = row["created_at"]
                current["source_seq"] = row["seq"]
                kind = row["event_type"]
                if kind in {"task_started", "subagent_dispatched", "worker_command_start_started"}:
                    current["state"] = "active"
                    current["attempts"] += 1
                elif kind in {"task_failed", "worker_command_start_failed"}:
                    current["state"] = "failed"
                    current["failures"] += 1
                elif kind in {"task_completed", "run_completed"}:
                    current["state"] = "completed" if payload.get("essential") else "unknown"
                elif kind == "fallback_applied":
                    current["state"] = "fallback"
                if "progress" in payload:
                    current["progress"] = payload["progress"]
            if _table_exists(conn, "worker_pool_tasks"):
                for row in conn.execute("SELECT task_id,worker_id,state,attempt,heartbeat_at,updated_at,error "
                                        "FROM worker_pool_tasks WHERE run_id=?", (run_id,)):
                    key = f"worker:{row['worker_id']}:{row['task_id']}"
                    current = agents.setdefault(key, {"agent_id": row["worker_id"], "role": "worker",
                                                  "task_id": row["task_id"], "run_id": run_id, "progress": None})
                    current.update(state=row["state"], last_activity=row["heartbeat_at"] or row["updated_at"],
                                   attempts=row["attempt"], failures=int(row["state"] == "failed"),
                                   error=row["error"] or None)
                    current["health"] = _health(current["last_activity"], row["state"])
            if _table_exists(conn, "managed_workers") and _table_exists(conn, "managed_worker_runs"):
                for row in conn.execute("SELECT w.worker_id,w.heartbeat_at,r.state FROM managed_workers w "
                                        "JOIN managed_worker_runs r USING(workspace_id) WHERE r.run_id=?", (run_id,)):
                    key = f"worker:{row['worker_id']}:"
                    agents[key] = {"agent_id": row["worker_id"], "role": "worker", "task_id": "",
                                   "run_id": run_id, "state": row["state"], "last_activity": row["heartbeat_at"],
                                   "health": _health(row["heartbeat_at"], row["state"]), "progress": None,
                                   "failures": 0, "attempts": 0}
        return {"run_id": run_id, "agents": list(agents.values())}

    def narrative(self, run_id: str, *, since_seq: int = 0, limit: int = 100) -> dict[str, Any]:
        page = self.fetch_page(run_id, since_seq=since_seq, limit=limit)
        labels = {"task_started": "Worker iniciou a tarefa", "subagent_dispatched": "Subagente recebeu delegação",
                  "task_failed": "Tarefa falhou", "fallback_applied": "Fallback acionado",
                  "task_completed": "Tarefa concluída com evidência", "run_started": "Execução iniciada"}
        page["narratives"] = [{"seq": event["seq"], "run_id": run_id, "task_id": event["task_id"],
                               "text": labels[event["event_type"]], "evidence_seq": event["seq"]}
                              for event in page["events"] if event["event_type"] in labels
                              and (event["event_type"] != "task_completed" or event["payload"].get("essential"))]
        return page

    def correlations(self, run_id: str) -> dict[str, Any]:
        """Read existing authoritative journals without copying their payloads."""
        tasks: list[dict[str, Any]] = []
        reviews: list[dict[str, Any]] = []
        apl_events: list[dict[str, Any]] = []
        with closing(_connect(self.db_path)) as conn:
            if _table_exists(conn, "apl_authorized_run_tasks"):
                tasks = [dict(row) for row in conn.execute(
                    "SELECT job_id,operation_id,status,attempts,evidence_digest,updated_at "
                    "FROM apl_authorized_run_tasks WHERE run_id=? ORDER BY job_id", (run_id,))]
            if _table_exists(conn, "apl_authorized_run_events"):
                apl_events = [dict(row) for row in conn.execute(
                    "SELECT event_id,job_id,event_type,occurred_at,event_digest "
                    "FROM apl_authorized_run_events WHERE run_id=? ORDER BY event_id", (run_id,))]
            if _table_exists(conn, "review_sessions"):
                reviews = [dict(row) for row in conn.execute(
                    "SELECT s.operation_id,s.job_id,s.attempt_id,e.event_id,e.event_key,e.state,e.created_at "
                    "FROM review_sessions s LEFT JOIN review_events e USING(operation_id) "
                    "WHERE s.run_id=? ORDER BY s.operation_id,e.event_id", (run_id,))]
        by_job = {task["job_id"]: task for task in tasks}
        return {"run_id": run_id, "tasks": tasks, "apl_events": apl_events, "reviews": reviews,
                "event_links": [{"seq": event["seq"], "job_id": event["task_id"],
                                 "operation_id": by_job.get(event["task_id"], {}).get("operation_id"),
                                 "evidence_digest": by_job.get(event["task_id"], {}).get("evidence_digest")}
                                for event in self.fetch_all(run_id)]}

    def fetch_all(self, run_id: str) -> list[dict[str, Any]]:
        events: list[dict[str, Any]] = []
        cursor = 0
        while True:
            page = self.fetch_page(run_id, since_seq=cursor, limit=1000)
            events.extend(page["events"])
            if not page["has_more"]:
                return events
            cursor = page["next_seq"]

    def metrics(self, run_id: str) -> dict[str, Any]:
        """Report measured APL/receipt metrics; absent provider fields remain unavailable."""
        agents = self.state(run_id)["agents"]
        by_agent: dict[str, dict[str, Any]] = {}
        for agent in agents:
            key = agent["agent_id"]
            item = by_agent.setdefault(key, {"agent_id": key, "tasks_assigned": 0,
                                             "tasks_completed": 0, "tasks_failed": 0,
                                             "attempts": 0, "fallbacks": 0,
                                             "tokens_measured": None, "cost_measured": None})
            if agent["task_id"]:
                item["tasks_assigned"] += 1
                item["tasks_completed"] += int(agent["state"] == "completed")
                item["tasks_failed"] += int(agent["state"] == "failed")
                item["attempts"] += agent.get("attempts", 0)
        for event in self.fetch_all(run_id):
            if event["event_type"] == "fallback_applied":
                key = event["payload"].get("agent") or event["worker_id"]
                item = by_agent.setdefault(key, {"agent_id": key, "tasks_assigned": 0,
                                                 "tasks_completed": 0, "tasks_failed": 0,
                                                 "attempts": 0, "fallbacks": 0,
                                                 "tokens_measured": None, "cost_measured": None})
                item["fallbacks"] += 1
        apl = self._apl_metrics(run_id)
        apl.setdefault("agent_metrics", [])
        return {"run_id": run_id, "agents": list(by_agent.values()), **apl}

    def _apl_metrics(self, run_id: str) -> dict[str, Any]:
        """Read APL receipts and event timestamps without mutating operational state."""
        uri = self.db_path.resolve().as_uri() + "?mode=ro"
        try:
            with closing(sqlite3.connect(uri, uri=True, timeout=5)) as conn:
                conn.row_factory = sqlite3.Row
                tables = {row[0] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'")}
                if not {"apl_authorized_runs", "apl_authorized_run_tasks"} <= tables:
                    return {"task_metrics": [], "planning_seconds": None,
                            "planning_state": "unavailable", "execution_seconds_sum": None,
                            "execution_state": "unavailable", "parallel_wall_seconds": None,
                            "model_usage": [], "cost": None, "cost_state": "unavailable",
                            "phase_durations": {key: None for key in (
                                "context_retrieval", "inference", "review", "validation",
                                "runtime_overhead")}, "wait_seconds": None,
                            "wait_state": "unavailable", "model_call_count": None,
                            "attempt_count": None, "recovery_count": None}
                run = conn.execute(
                    "SELECT cycle_id,started_at FROM apl_authorized_runs WHERE run_id=?", (run_id,)
                ).fetchone()
                if run is None:
                    return {"task_metrics": [], "planning_seconds": None,
                            "planning_state": "unavailable", "execution_seconds_sum": None,
                            "execution_state": "unavailable", "parallel_wall_seconds": None,
                            "model_usage": [], "cost": None, "cost_state": "unavailable",
                            "phase_durations": {key: None for key in (
                                "context_retrieval", "inference", "review", "validation",
                                "runtime_overhead")}, "wait_seconds": None,
                            "wait_state": "unavailable", "model_call_count": None,
                            "attempt_count": None, "recovery_count": None}
                tasks = list(conn.execute(
                    "SELECT job_id,status,attempts,consumed_seconds,consumed_budget,outcome_json "
                    "FROM apl_authorized_run_tasks WHERE run_id=? ORDER BY job_id", (run_id,)))
                event_rows = (list(conn.execute(
                    "SELECT job_id,event_type,occurred_at,payload_json FROM apl_authorized_run_events "
                    "WHERE run_id=? ORDER BY event_id", (run_id,)))
                    if "apl_authorized_run_events" in tables else [])
                planner_rows = (list(conn.execute(
                    "SELECT status,occurred_at FROM apl_planner_events WHERE cycle_id=? ORDER BY event_id",
                    (run["cycle_id"],))) if "apl_planner_events" in tables else [])
        except (sqlite3.Error, OSError, ValueError):
            return {"task_metrics": [], "planning_seconds": None,
                    "planning_state": "unavailable", "execution_seconds_sum": None,
                    "execution_state": "unavailable", "parallel_wall_seconds": None,
                    "model_usage": [], "cost": None, "cost_state": "unavailable",
                    "phase_durations": {key: None for key in (
                        "context_retrieval", "inference", "review", "validation",
                        "runtime_overhead")}, "wait_seconds": None,
                    "wait_state": "unavailable", "model_call_count": None,
                    "attempt_count": None, "recovery_count": None}

        def duration(start: str | None, end: str | None) -> float | None:
            try:
                left, right = datetime.fromisoformat(start), datetime.fromisoformat(end)
                return max(0.0, (right - left).total_seconds())
            except (TypeError, ValueError):
                return None

        planner_start = next((row["occurred_at"] for row in planner_rows
                              if row["status"] == "started"), None)
        planner_end = next((row["occurred_at"] for row in reversed(planner_rows)
                            if row["status"] in {"succeeded", "failed"}), None)
        planning_seconds = duration(planner_start, planner_end)
        by_task_events: dict[str, list[sqlite3.Row]] = {}
        for event in event_rows:
            if event["job_id"]:
                by_task_events.setdefault(event["job_id"], []).append(event)
        task_metrics = []
        usage_by_model: dict[tuple[str, str, str], dict[str, int]] = {}
        starts, ends = [], []
        execution_sum = 0.0
        cost_estimated = 0.0
        wait_sum = 0.0
        wait_count = 0
        model_call_count = 0
        model_call_count_available = True
        attempt_count = sum(int(row["attempts"] or 0) for row in tasks)
        recovery_count = 0
        for event in event_rows:
            if event["event_type"] != "ifr.retry_decision":
                continue
            try:
                decision = json.loads(event["payload_json"] or "{}")
            except (ValueError, TypeError):
                continue
            recovery_count += int(decision.get("retry") is True or decision.get("authorized") is True)
        model_call_receipts = 0
        for row in tasks:
            consumed = max(0.0, float(row["consumed_seconds"] or 0.0))
            execution_sum += consumed
            events = by_task_events.get(row["job_id"], [])
            start = next((event["occurred_at"] for event in events
                          if event["event_type"] == "task.process_started"), None)
            reserved = next((event["occurred_at"] for event in events
                             if event["event_type"] == "task.reserved"), None)
            wait = duration(reserved, start)
            if wait is not None:
                wait_sum += wait
                wait_count += 1
            end = next((event["occurred_at"] for event in reversed(events)
                        if event["event_type"] in {"task.completed", "task.failed", "task.unknown"}), None)
            span = duration(start, end)
            if start and end and span is not None:
                starts.append(start)
                ends.append(end)
            receipt = None
            if row["outcome_json"]:
                try:
                    outcome = json.loads(row["outcome_json"])
                    receipt = next((item for item in outcome.get("evidence", [])
                                    if item.get("kind") in {"codex_process_receipt", "agent_process_receipt"}), None)
                except (ValueError, TypeError, AttributeError):
                    receipt = None
            event_types = ((receipt or {}).get("invocation") or {}).get("event_types")
            if isinstance(event_types, list) and all(isinstance(item, str) for item in event_types):
                model_call_receipts += 1
                model_call_count += sum(item == "turn.completed" for item in event_types)
            else:
                model_call_count_available = False
            usage = ((receipt or {}).get("invocation") or {}).get("token_usage")
            agent = (receipt or {}).get("agent_id")
            model = (receipt or {}).get("model_id")
            provider = (receipt or {}).get("provider_id")
            if isinstance(usage, dict) and isinstance(agent, str):
                key = (agent, provider if isinstance(provider, str) else "unavailable",
                       model if isinstance(model, str) else "unavailable")
                aggregate = usage_by_model.setdefault(key, {name: 0 for name in usage})
                if all(type(value) is int and value >= 0 for value in usage.values()):
                    for name, value in usage.items():
                        aggregate[name] = aggregate.get(name, 0) + value
            task_metrics.append({"task_id": row["job_id"], "status": row["status"],
                                 "attempts": int(row["attempts"] or 0),
                                 "execution_seconds": consumed,
                                 "task_span_seconds": span,
                                 "task_span_state": "measured" if span is not None else "unavailable",
                                 "agent_id": agent, "provider_id": provider, "model_id": model,
                                 "token_usage": usage,
                                 "token_usage_state": "measured" if isinstance(usage, dict) else "unavailable"})
            cost_estimated += max(0.0, float(row["consumed_budget"] or 0.0))
        wall = duration(min(starts) if starts else None, max(ends) if ends else None)
        return {"task_metrics": task_metrics,
                "planning_seconds": planning_seconds,
                "planning_state": "measured" if planning_seconds is not None else "unavailable",
                "execution_seconds_sum": execution_sum,
                "execution_state": "measured_from_APL_quota_accounting",
                "parallel_wall_seconds": wall,
                "parallel_wall_state": "measured" if wall is not None else "unavailable",
                "model_usage": [{"agent_id": key[0], "provider_id": key[1],
                                 "model_id": key[2], "token_usage": value,
                                 "token_usage_state": "measured"}
                                for key, value in sorted(usage_by_model.items())],
                "cost": cost_estimated,
                "cost_state": "estimated_APL_budget_not_provider_cost",
                "phase_durations": {key: None for key in (
                    "context_retrieval", "inference", "review", "validation",
                    "runtime_overhead")},
                "wait_seconds": wait_sum if wait_count else None,
                "wait_state": "measured" if wait_count else "unavailable",
                "model_call_count": model_call_count if model_call_receipts else None,
                "model_call_count_state": ("measured_from_Codex_turn_events" if model_call_count_available
                    else "partial_from_available_Codex_receipts" if model_call_receipts else "unavailable"),
                "attempt_count": attempt_count,
                "recovery_count": recovery_count,
                "agent_metrics": self._agent_task_metrics(task_metrics)}

    @staticmethod
    def _agent_task_metrics(task_metrics: list[dict[str, Any]]) -> list[dict[str, Any]]:
        by_agent: dict[str, dict[str, Any]] = {}
        for task in task_metrics:
            agent = task.get("agent_id")
            if not isinstance(agent, str) or not agent:
                continue
            item = by_agent.setdefault(agent, {"agent_id": agent, "tasks": 0,
                                               "attempts": 0, "tasks_completed": 0,
                                               "tasks_failed": 0, "token_usage": None})
            item["tasks"] += 1
            item["attempts"] += task["attempts"]
            item["tasks_completed"] += int(task["status"] == "completed")
            item["tasks_failed"] += int(task["status"] == "failed")
            usage = task.get("token_usage")
            if isinstance(usage, dict) and all(type(value) is int and value >= 0
                                               for value in usage.values()):
                aggregate = item.setdefault("_usage", {})
                for name, value in usage.items():
                    aggregate[name] = aggregate.get(name, 0) + value
        for item in by_agent.values():
            item["token_usage"] = item.pop("_usage", None)
            item["token_usage_state"] = "measured" if item["token_usage"] is not None else "unavailable"
        return list(by_agent.values())
