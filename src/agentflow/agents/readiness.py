"""Operational readiness evidence based on real, bounded inference."""

from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from hashlib import sha256
import json
from pathlib import Path
import sqlite3
from typing import Any


DEFAULT_READINESS_TTL_SECONDS = 300


def normalize_model_id(model_id: str | None) -> str:
    """Unify native-default and cli-default semantics."""
    text = (model_id or "").strip()
    if not text or text == "native-default":
        return "cli-default"
    return text


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _parse_iso(ts: str) -> datetime:
    dt = datetime.fromisoformat(ts)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt


@dataclass(frozen=True)
class OperationalReadinessRecord:
    adapter_id: str
    adapter_version: str
    provider_id: str
    requested_model: str
    effective_model: str
    profile_digest: str
    execution_mode: str
    observed_at: str
    ttl_seconds: int
    status: str
    receipt_ref: str
    demonstrated_capabilities: tuple[str, ...] = ("inference_only",)


class OperationalReadinessStore:
    """SQLite-backed store for operational readiness evidence."""

    def __init__(self, db_path: Path) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute(
                    """
                    CREATE TABLE IF NOT EXISTS operational_readiness(
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        adapter_id TEXT NOT NULL,
                        adapter_version TEXT NOT NULL,
                        provider_id TEXT NOT NULL,
                        requested_model TEXT NOT NULL,
                        effective_model TEXT NOT NULL,
                        profile_digest TEXT NOT NULL,
                        execution_mode TEXT NOT NULL,
                        observed_at TEXT NOT NULL,
                        ttl_seconds INTEGER NOT NULL,
                        status TEXT NOT NULL,
                        receipt_ref TEXT NOT NULL,
                        capabilities_json TEXT NOT NULL
                    )
                    """
                )
                db.execute(
                    "CREATE INDEX IF NOT EXISTS idx_readiness_lookup "
                    "ON operational_readiness(adapter_id, provider_id, requested_model, id)"
                )
                db.execute("COMMIT")
            except Exception:
                db.execute("ROLLBACK")
                raise

    def _connect(self) -> sqlite3.Connection:
        conn = sqlite3.connect(self.db_path, timeout=10, isolation_level=None)
        conn.execute("PRAGMA busy_timeout=10000")
        return conn

    def record(self, entry: OperationalReadinessRecord) -> None:
        req_model = normalize_model_id(entry.requested_model)
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                db.execute(
                    """
                    INSERT INTO operational_readiness(
                        adapter_id, adapter_version, provider_id, requested_model,
                        effective_model, profile_digest, execution_mode, observed_at,
                        ttl_seconds, status, receipt_ref, capabilities_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        entry.adapter_id,
                        entry.adapter_version,
                        entry.provider_id,
                        req_model,
                        entry.effective_model,
                        entry.profile_digest,
                        entry.execution_mode,
                        entry.observed_at,
                        int(entry.ttl_seconds),
                        entry.status,
                        entry.receipt_ref,
                        json.dumps(list(entry.demonstrated_capabilities), ensure_ascii=False),
                    ),
                )
                db.execute("COMMIT")
            except Exception:
                db.execute("ROLLBACK")
                raise

    def latest_valid(
        self,
        adapter_id: str,
        adapter_version: str,
        provider_id: str,
        requested_model: str,
        profile_digest: str = "",
        *,
        now: datetime | None = None,
    ) -> OperationalReadinessRecord | None:
        req_model = normalize_model_id(requested_model)
        current = now or datetime.now(timezone.utc)
        with closing(self._connect()) as db:
            row = db.execute(
                """
                SELECT adapter_id, adapter_version, provider_id, requested_model,
                       effective_model, profile_digest, execution_mode, observed_at,
                       ttl_seconds, status, receipt_ref, capabilities_json
                FROM operational_readiness
                WHERE adapter_id=? AND provider_id=? AND requested_model=?
                ORDER BY id DESC LIMIT 1
                """,
                (adapter_id, provider_id, req_model),
            ).fetchone()
        if not row:
            return None
        rec = OperationalReadinessRecord(
            adapter_id=row[0],
            adapter_version=row[1],
            provider_id=row[2],
            requested_model=row[3],
            effective_model=row[4],
            profile_digest=row[5],
            execution_mode=row[6],
            observed_at=row[7],
            ttl_seconds=int(row[8]),
            status=row[9],
            receipt_ref=row[10],
            demonstrated_capabilities=tuple(json.loads(row[11])),
        )
        if rec.status != "ready":
            return None
        if rec.adapter_version != adapter_version or rec.profile_digest != profile_digest:
            return None
        age = (current - _parse_iso(rec.observed_at)).total_seconds()
        if age < 0 or age > rec.ttl_seconds:
            return None
        return rec

    def invalidate(self, adapter_id: str, provider_id: str | None = None, reason: str = "invalidated") -> None:
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            try:
                if provider_id is None:
                    db.execute(
                        "UPDATE operational_readiness SET status=? WHERE adapter_id=? AND status='ready'",
                        (reason, adapter_id),
                    )
                else:
                    db.execute(
                        "UPDATE operational_readiness SET status=? WHERE adapter_id=? AND provider_id=? AND status='ready'",
                        (reason, adapter_id, provider_id),
                    )
                db.execute("COMMIT")
            except Exception:
                db.execute("ROLLBACK")
                raise


def probe_operational_readiness(
    adapter: Any,
    runtime: Any,
    store: OperationalReadinessStore,
    *,
    adapter_version: str,
    provider_id: str,
    requested_model: str,
    profile_digest: str = "",
    ttl_seconds: int = DEFAULT_READINESS_TTL_SECONDS,
    timeout_seconds: int = 30,
) -> OperationalReadinessRecord | None:
    """Run one controlled, tool-less, read-only inference probe and record readiness."""
    import subprocess
    import tempfile
    from threading import Event
    from uuid import uuid4
    from .contracts import ExecutionPolicy, ExecutionRequest

    req_model = normalize_model_id(requested_model)
    prompt = "Reply with OK."
    digest_hex = sha256(prompt.encode("utf-8")).hexdigest()
    with tempfile.TemporaryDirectory(prefix="agentflow-readiness-probe-") as workdir:
        subprocess.run(["git", "init", "--quiet", "--no-template", workdir], check=True, capture_output=True, timeout=10)
        request = ExecutionRequest(
            "readiness-probe",
            "readiness-probe",
            1,
            digest_hex,
            "probe-" + uuid4().hex[:12],
            Path(workdir),
            prompt,
            ExecutionPolicy(timeout_seconds=timeout_seconds, log_limit_bytes=16384),
            session_mode="inference_only",
        )
        spec = adapter.prepare(request)
        result = runtime.run(
            spec,
            request.operation_id,
            ExecutionPolicy(timeout_seconds=timeout_seconds, log_limit_bytes=16384),
            lambda _identity: None,
            Event(),
        )
        receipt = "sha256:" + sha256(
            f"{adapter.adapter_id}\0{provider_id}\0{req_model}\0{result.status}".encode("utf-8")
        ).hexdigest()
        status = "ready" if result.status == "process_succeeded" else "failed"
        rec = OperationalReadinessRecord(
            adapter_id=adapter.adapter_id,
            adapter_version=adapter_version,
            provider_id=provider_id,
            requested_model=req_model,
            effective_model=req_model,
            profile_digest=profile_digest,
            execution_mode="inference_only",
            observed_at=_now_iso(),
            ttl_seconds=ttl_seconds,
            status=status,
            receipt_ref=receipt,
            demonstrated_capabilities=("inference_only",),
        )
        store.record(rec)
        return rec if status == "ready" else None
