"""Conservative MCP stdio dispatch through an ACR task session."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Any

from .capability_router import CapabilitySession, MCPBeforeCallError, MCPAfterCallError, _mcp_exchange


class UnknownMCPOutcome(RuntimeError):
    """The server may have executed the tool; automatic replay is unsafe."""

    outcome_unknown = True


def _digest(value: Any) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _validate_arguments(schema: dict, arguments: dict) -> None:
    if not isinstance(arguments, dict) or schema.get("type", "object") != "object":
        raise ValueError("mcp_arguments_schema_unsupported")
    if set(schema) - {"type", "properties", "required", "additionalProperties", "description", "title"}:
        raise ValueError("mcp_arguments_schema_unsupported")
    properties = schema.get("properties", {})
    required = schema.get("required", [])
    if not isinstance(properties, dict) or not isinstance(required, list):
        raise ValueError("mcp_arguments_schema_invalid")
    if any(key not in arguments for key in required):
        raise ValueError("mcp_required_argument_missing")
    if schema.get("additionalProperties") is False and any(key not in properties for key in arguments):
        raise ValueError("mcp_unexpected_argument")
    types = {"string": str, "integer": int, "number": (int, float), "boolean": bool,
             "object": dict, "array": list}
    for key, value in arguments.items():
        descriptor = properties.get(key, {})
        if isinstance(descriptor, dict) and set(descriptor) - {"type", "description", "title"}:
            raise ValueError("mcp_argument_schema_unsupported")
        expected = descriptor.get("type") if isinstance(descriptor, dict) else None
        if expected is not None:
            if expected not in types:
                raise ValueError("mcp_argument_type_unsupported")
            if (not isinstance(value, types[expected]) or
                    (expected in {"integer", "number"} and isinstance(value, bool))):
                raise ValueError("mcp_argument_type_invalid")


class MCPCallJournal:
    """Append-only intent/result checkpoint in the operational SQLite database."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS acr_mcp_call_events(
                seq INTEGER PRIMARY KEY AUTOINCREMENT, operation_id TEXT NOT NULL,
                run_id TEXT NOT NULL, task_id TEXT NOT NULL, agent_id TEXT NOT NULL,
                server TEXT NOT NULL, tool TEXT NOT NULL, arguments_digest TEXT NOT NULL,
                state TEXT NOT NULL CHECK(state IN ('PENDING','RUNNING','SUCCEEDED','FAILED','UNKNOWN_OUTCOME')),
                result_digest TEXT NOT NULL DEFAULT '', reason TEXT NOT NULL DEFAULT '', created_at TEXT NOT NULL)""")
            db.execute("CREATE INDEX IF NOT EXISTS idx_acr_mcp_call_operation ON acr_mcp_call_events(operation_id,seq)")
            db.execute("""CREATE TRIGGER IF NOT EXISTS acr_mcp_call_no_update BEFORE UPDATE ON acr_mcp_call_events
                          BEGIN SELECT RAISE(ABORT,'ACR MCP calls are append-only'); END""")
            db.execute("""CREATE TRIGGER IF NOT EXISTS acr_mcp_call_no_delete BEFORE DELETE ON acr_mcp_call_events
                          BEGIN SELECT RAISE(ABORT,'ACR MCP calls are append-only'); END""")

    def state(self, operation_id: str) -> dict | None:
        with closing(sqlite3.connect(self.path)) as db:
            db.row_factory = sqlite3.Row
            first = db.execute("SELECT * FROM acr_mcp_call_events WHERE operation_id=? ORDER BY seq LIMIT 1", (operation_id,)).fetchone()
            last = db.execute("SELECT * FROM acr_mcp_call_events WHERE operation_id=? ORDER BY seq DESC LIMIT 1", (operation_id,)).fetchone()
        if first is None:
            return None
        return {"identity": dict(first), "state": last["state"], "result_digest": last["result_digest"]}

    def append(self, identity: dict, state: str, *, result_digest: str = "", reason: str = "") -> None:
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            db.execute("PRAGMA busy_timeout=10000")
            db.execute("INSERT INTO acr_mcp_call_events(operation_id,run_id,task_id,agent_id,server,tool,arguments_digest,state,result_digest,reason,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                       (identity["operation_id"], identity["run_id"], identity["task_id"], identity["agent_id"],
                        identity["server"], identity["tool"], identity["arguments_digest"], state,
                        result_digest, reason, datetime.now(timezone.utc).isoformat()))
            db.commit()

    def claim(self, identity: dict) -> None:
        """Atomically reserve one operation identity before any tool request is sent."""
        with closing(sqlite3.connect(self.path, timeout=10)) as db:
            db.row_factory = sqlite3.Row
            db.execute("PRAGMA busy_timeout=10000")
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute("SELECT * FROM acr_mcp_call_events WHERE operation_id=? ORDER BY seq LIMIT 1",
                               (identity["operation_id"],)).fetchone()
            if prior is not None:
                if any(prior[key] != value for key, value in identity.items()):
                    raise PermissionError("mcp_operation_identity_conflict")
                last = db.execute("SELECT state FROM acr_mcp_call_events WHERE operation_id=? ORDER BY seq DESC LIMIT 1",
                                  (identity["operation_id"],)).fetchone()[0]
                if last == "RUNNING":
                    db.execute("INSERT INTO acr_mcp_call_events(operation_id,run_id,task_id,agent_id,server,tool,arguments_digest,state,reason,created_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
                               (identity["operation_id"], identity["run_id"], identity["task_id"],
                                identity["agent_id"], identity["server"], identity["tool"],
                                identity["arguments_digest"], "UNKNOWN_OUTCOME", "duplicate_while_running",
                                datetime.now(timezone.utc).isoformat()))
                    db.commit()
                raise UnknownMCPOutcome("mcp_operation_already_dispatched")
            for state in ("PENDING", "RUNNING"):
                db.execute("INSERT INTO acr_mcp_call_events(operation_id,run_id,task_id,agent_id,server,tool,arguments_digest,state,created_at) VALUES(?,?,?,?,?,?,?,?,?)",
                           (identity["operation_id"], identity["run_id"], identity["task_id"],
                            identity["agent_id"], identity["server"], identity["tool"],
                            identity["arguments_digest"], state, datetime.now(timezone.utc).isoformat()))
            db.commit()


class MCPToolDispatcher:
    def __init__(self, journal: MCPCallJournal) -> None:
        self.journal = journal

    def call(self, session: CapabilitySession, capability_id: str, arguments: dict,
             *, operation_id: str, timeout_seconds: float = 30) -> dict:
        if not operation_id or timeout_seconds <= 0:
            raise ValueError("invalid_mcp_call")
        catalog = session.router.refresh()
        entry = catalog._catalog.get(capability_id)
        if entry is None or entry.kind != "mcp_tool":
            raise PermissionError("mcp_tool_not_available")
        schema = catalog._mcp_schemas.get((entry.provider, entry.purpose), {})
        _validate_arguments(schema, arguments)
        identity = {"operation_id": operation_id, "run_id": session.run_id,
                    "task_id": session.task_id, "agent_id": session.agent_id,
                    "server": entry.provider, "tool": entry.purpose,
                    "arguments_digest": _digest(arguments)}

        def dispatch() -> dict:
            command = catalog._mcp_commands.get(entry.provider)
            if not command:
                raise RuntimeError("mcp_server_command_missing")
            try:
                self.journal.claim(identity)
            except UnknownMCPOutcome:
                session.event_bus.emit(session.run_id, "mcp_call_replay_blocked", task_id=session.task_id,
                                       payload={"operation_id": operation_id, "agent": session.agent_id})
                raise
            session.event_bus.emit(session.run_id, "mcp_call_started", task_id=session.task_id,
                                   payload={"operation_id": operation_id, "agent": session.agent_id,
                                            "server": entry.provider, "tool": entry.purpose})
            try:
                _, response = _mcp_exchange(command, timeout=timeout_seconds,
                                            tool=entry.purpose, arguments=arguments)
            except MCPBeforeCallError as exc:
                self.journal.append(identity, "FAILED", reason="before_dispatch:" + str(exc))
                session.event_bus.emit(session.run_id, "mcp_call_failed", task_id=session.task_id,
                                       payload={"operation_id": operation_id, "agent": session.agent_id,
                                                "reason": "before_dispatch"})
                raise RuntimeError("mcp_call_not_dispatched") from exc
            except MCPAfterCallError as exc:
                self.journal.append(identity, "UNKNOWN_OUTCOME", reason=type(exc).__name__)
                session.event_bus.emit(session.run_id, "mcp_call_unknown", task_id=session.task_id,
                                       payload={"operation_id": operation_id, "agent": session.agent_id})
                raise UnknownMCPOutcome("mcp_outcome_unknown") from exc
            if "error" in response or response.get("result", {}).get("isError") is True:
                self.journal.append(identity, "FAILED", reason="server_reported_error")
                session.event_bus.emit(session.run_id, "mcp_call_failed", task_id=session.task_id,
                                       payload={"operation_id": operation_id, "agent": session.agent_id})
                raise RuntimeError("mcp_tool_failed")
            value = response.get("result")
            if not isinstance(value, dict):
                self.journal.append(identity, "UNKNOWN_OUTCOME", reason="invalid_result")
                raise UnknownMCPOutcome("mcp_outcome_unknown")
            self.journal.append(identity, "SUCCEEDED", result_digest=_digest(value))
            session.event_bus.emit(session.run_id, "mcp_call_succeeded", task_id=session.task_id,
                                   payload={"operation_id": operation_id, "agent": session.agent_id,
                                            "result_digest": _digest(value)})
            try:
                still_authorized = session.authorization_check(capability_id)
            except Exception:
                still_authorized = False
            if capability_id in session.revoked or not still_authorized:
                session.event_bus.emit(session.run_id, "mcp_call_completed_after_revocation",
                                       task_id=session.task_id,
                                       payload={"operation_id": operation_id, "agent": session.agent_id})
            return value

        return session.use(capability_id, dispatch)
