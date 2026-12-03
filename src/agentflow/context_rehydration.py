"""Selective context rehydration for orchestrator and model substitution."""

from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
import sqlite3
from typing import Any

from .prompt_cache import HierarchicalMemory, PersistentHierarchicalMemory
from .shared_context import SharedContextRegistry
from .state.roles import RoleConfigurationStore, digest, request_input


def workspace_project_id(workspace_root: Path | str) -> str:
    """Use the existing canonical workspace path as its isolated memory project ID."""
    return str(Path(workspace_root).resolve(strict=True))


def _latest_shared_context(db_path: Path, project_id: str | None, run_id: str | None) -> dict[str, Any]:
    if not project_id or not run_id or not db_path.is_file():
        return {}
    registry = SharedContextRegistry(db_path, project_id, run_id)
    latest: dict[str, Any] = {}
    for delta in registry.get_deltas(0):
        latest[delta["key"]] = delta["value"]
    return latest


def _bound_cycle_id(db_path: Path, request_id: str) -> str | None:
    if not db_path.is_file():
        return None
    try:
        with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            table = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='role_cycle_bindings'"
            ).fetchone()
            if not table:
                return None
            row = db.execute("SELECT cycle_id FROM role_cycle_bindings WHERE request_id=?",
                             (request_id,)).fetchone()
            return row[0] if row else None
    except sqlite3.Error:
        return None


def _role_journal_summary(db_path: Path, request_id: str, max_completed: int) -> dict[str, Any]:
    completed: list[dict[str, Any]] = []
    pending: list[dict[str, Any]] = []
    transfers: list[dict[str, Any]] = []
    if not db_path.is_file():
        return {"completed": completed, "pending": pending, "transfers": transfers}
    with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute(
            "SELECT c.call_id, c.kind, c.input_json, r.result_json "
            "FROM role_calls c LEFT JOIN role_call_results r USING(call_id) "
            "WHERE c.request_id=? ORDER BY c.rowid",
            (request_id,),
        ).fetchall()
        for call_id, kind, input_json, result_json in rows:
            entry = {"call_id": call_id, "kind": kind}
            if result_json is not None:
                entry["result"] = json.loads(result_json)
                completed.append(entry)
            else:
                entry["input"] = json.loads(input_json)
                pending.append(entry)
        for (encoded,) in db.execute(
            "SELECT payload_json FROM role_request_events "
            "WHERE request_id=? AND kind='ORCHESTRATOR_TRANSFERRED' ORDER BY event_id",
            (request_id,),
        ):
            transfers.append(json.loads(encoded))
    return {
        "completed": completed,
        "pending": pending,
        "transfers": transfers,
    }


def _apl_task_summary(db_path: Path, request_id: str) -> dict[str, list[dict[str, Any]]]:
    """Recover canonical APL task states (completed, pending, active) if bound to a cycle."""
    summary: dict[str, list[dict[str, Any]]] = {"completed": [], "pending": [], "active": []}
    if not db_path.is_file():
        return summary
    with closing(sqlite3.connect(db_path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        has_bindings = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='role_cycle_bindings'"
        ).fetchone()
        if not has_bindings:
            return summary
        row = db.execute(
            "SELECT cycle_id FROM role_cycle_bindings WHERE request_id=?",
            (request_id,),
        ).fetchone()
        if not row:
            return summary
        cycle_id = row[0]
        has_tasks = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='apl_authorized_run_tasks'"
        ).fetchone()
        if not has_tasks:
            return summary
        for job_id, status in db.execute(
            "SELECT t.job_id, t.status "
            "FROM apl_authorized_run_tasks t "
            "JOIN apl_authorized_runs r USING(run_id) "
            "WHERE r.cycle_id=? ORDER BY t.rowid",
            (cycle_id,),
        ):
            item = {"task_id": job_id, "status": status}
            if status in {"completed", "passed", "done"}:
                summary["completed"].append(item)
            elif status in {"running", "in_progress", "active"}:
                summary["active"].append(item)
            else:
                # Conservative: unknown, failed, or pending are not treated as completed.
                summary["pending"].append(item)
    return summary


def rehydrate_orchestrator_context(
    state_path: Path,
    request_id: str,
    *,
    project_id: str | None = None,
    run_id: str | None = None,
    max_completed_tasks: int = 10,
) -> dict[str, Any]:
    """Reconstruct selective, bounded context for a substitute orchestrator or model."""
    state_path = Path(state_path)
    req_input = request_input(state_path, request_id)
    project_id = project_id or req_input.get("project_id")
    if project_id is not None and (type(project_id) is not str or not project_id.strip()):
        raise ValueError("rehydrated_context_project_id_invalid")
    run_id = run_id or _bound_cycle_id(state_path, request_id)
    with RoleConfigurationStore(state_path) as store:
        generation, binding = store.orchestrator_state(request_id)
        effective_roles = store.effective_configuration(request_id)

    journal = _role_journal_summary(state_path, request_id, max_completed_tasks)
    apl_tasks = _apl_task_summary(state_path, request_id)
    shared = _latest_shared_context(state_path, project_id, run_id)
    memory_query = json.dumps({
        "objective": req_input.get("objective", ""),
        "mandatory_instructions": req_input.get("mandatory_instructions", ()),
        "requirements": req_input.get("requirements", ()),
        "acceptance_criteria": req_input.get("acceptance_criteria", ()),
        "plan": req_input.get("plan", {}),
        "tasks": req_input.get("active_tasks", ()),
        "changes": req_input.get("changes", ()),
    }, ensure_ascii=False, sort_keys=True)
    durable_memory = (
        PersistentHierarchicalMemory(state_path, project_id).query_relevant(
            memory_query, tier="durable", limit=8)
        if project_id and state_path.is_file()
        else []
    )

    raw_completed = apl_tasks["completed"] if apl_tasks["completed"] else journal["completed"]
    memory = HierarchicalMemory(
        mandatory_instructions=tuple(req_input.get("mandatory_instructions", ())),
        max_working_items=max(1, max_completed_tasks) if max_completed_tasks > 0 else 1,
    )
    for idx, item in enumerate(raw_completed):
        item_id = item.get("task_id") or item.get("call_id") or f"task-{idx}"
        memory.push_working(item_id, item)
    completed_tasks = [entry["value"] for entry in memory.working] if max_completed_tasks > 0 else []
    completed_older_ids = [
        {
            "id": key,
            "status": val.get("status") or val.get("kind") or "completed",
        }
        for key, val in memory.session.items()
    ]
    pending_tasks = apl_tasks["pending"] if (apl_tasks["pending"] or apl_tasks["completed"] or apl_tasks["active"]) else journal["pending"]
    active_tasks = apl_tasks["active"] if apl_tasks["active"] else list(req_input.get("active_tasks", ()))

    payload: dict[str, Any] = {
        "schema_version": 1,
        "request_id": request_id,
        "project_id": project_id,
        "run_id": run_id,
        "generation": generation,
        "orchestrator_binding": {
            "agent_id": binding.agent_id,
            "provider": binding.provider,
            "model": binding.model,
            "selection_authority": binding.selection_authority,
        },
        "objective": req_input.get("objective", ""),
        "mandatory_instructions": list(memory.mandatory_instructions),
        "requirements": list(req_input.get("requirements", ())),
        "plan": req_input.get("plan", {}),
        "acceptance_criteria": list(req_input.get("acceptance_criteria", ())),
        "tasks": {
            "completed": completed_tasks,
            "completed_older_ids": completed_older_ids,
            "pending": pending_tasks,
            "active": active_tasks,
        },
        "prior_decisions": journal["transfers"],
        "changes": list(req_input.get("changes", ())),
        "evidence_and_checkpoints": list(req_input.get("evidence_refs", ())),
        "authorizations": {
            "effective_roles": effective_roles.to_mapping() if effective_roles else {},
            "transfer_policy": req_input.get("orchestrator_transfer_policy", {}),
        },
        "shared_context": shared,
        "durable_memory": durable_memory,
    }
    payload["context_digest"] = digest(payload)
    return payload
