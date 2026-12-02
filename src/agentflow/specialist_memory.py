"""Evidence-gated specialist experience records in the operational SQLite store."""

from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Any, Callable


def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _digest(value: Any) -> str:
    return "sha256:" + hashlib.sha256(_canonical(value).encode("utf-8")).hexdigest()


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


class SpecialistMemory:
    """Stores compact claims; only verified APL completions can promote them."""

    def __init__(self, db_path: Path, *, event_bus: object | None = None,
                 evidence_store: object | None = None) -> None:
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.event_bus = event_bus
        self.evidence_store = evidence_store
        with closing(sqlite3.connect(self.db_path)) as db:
            db.execute("""CREATE TABLE IF NOT EXISTS ase_experiences(
                experience_id TEXT NOT NULL, version INTEGER NOT NULL,
                profile_id TEXT NOT NULL, profile_version INTEGER NOT NULL,
                scope TEXT NOT NULL CHECK(scope IN ('run','project','specialty','global')),
                project_id TEXT NOT NULL, run_id TEXT NOT NULL, task_id TEXT NOT NULL,
                problem TEXT NOT NULL, context_digest TEXT NOT NULL,
                strategy TEXT NOT NULL, result TEXT NOT NULL,
                technology TEXT NOT NULL DEFAULT '', limitations TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL, PRIMARY KEY(experience_id,version))""")
            db.execute("""CREATE TABLE IF NOT EXISTS ase_experience_events(
                seq INTEGER PRIMARY KEY AUTOINCREMENT, experience_id TEXT NOT NULL,
                version INTEGER NOT NULL, state TEXT NOT NULL CHECK(state IN
                    ('CANDIDATE','VALIDATED','REJECTED','STALE','SUPERSEDED')),
                evidence_json TEXT NOT NULL DEFAULT '{}', reason TEXT NOT NULL DEFAULT '',
                scope_override TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                FOREIGN KEY(experience_id,version) REFERENCES ase_experiences(experience_id,version))""")
            db.execute("CREATE INDEX IF NOT EXISTS idx_ase_experience_state ON ase_experience_events(experience_id,version,seq)")
            if "scope_override" not in {row[1] for row in db.execute("PRAGMA table_info(ase_experience_events)")}:
                db.execute("ALTER TABLE ase_experience_events ADD COLUMN scope_override TEXT NOT NULL DEFAULT ''")
            for verb in ("UPDATE", "DELETE"):
                db.execute(f"CREATE TRIGGER IF NOT EXISTS ase_experience_no_{verb.lower()} BEFORE {verb} ON ase_experience_events BEGIN SELECT RAISE(ABORT,'ASE events are append-only'); END")

    def _emit(self, run_id: str, task_id: str, kind: str, experience_id: str, version: int) -> None:
        if self.event_bus is not None:
            self.event_bus.emit(run_id, kind, task_id=task_id,
                                payload={"experience_id": experience_id, "version": version})

    def record_candidate(self, *, profile_id: str, profile_version: int,
                         project_id: str, run_id: str, task_id: str, problem: str,
                         context_digest: str, strategy: str, result: str,
                         technology: str = "", limitations: str = "",
                         scope: str = "run", version: int = 1) -> tuple[str, int]:
        if (not all((profile_id, project_id, run_id, task_id, problem, strategy, result))
                or profile_version < 1 or version < 1 or scope not in {"run", "project", "specialty", "global"}
                or not context_digest.startswith("sha256:")
                or any(len(value) > 1000 for value in (problem, strategy, result, limitations))):
            raise ValueError("invalid_specialist_experience")
        if scope in {"specialty", "global"}:
            raise ValueError("cross_project_promotion_requires_separate_validation")
        experience_id = "ase-" + _digest((profile_id, project_id, problem.strip().lower(),
                                           strategy.strip().lower(), context_digest))[-32:]
        values = (experience_id, version, profile_id, profile_version, scope, project_id,
                  run_id, task_id, problem, context_digest, strategy, result, technology,
                  limitations, _now())
        with closing(sqlite3.connect(self.db_path, timeout=10)) as db:
            db.execute("PRAGMA busy_timeout=10000")
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute("SELECT profile_id,profile_version,scope,project_id,run_id,task_id,problem,context_digest,strategy,result,technology,limitations FROM ase_experiences WHERE experience_id=? AND version=?",
                               (experience_id, version)).fetchone()
            if prior is not None:
                if prior != values[2:-1]:
                    raise ValueError("experience_identity_conflict")
                return experience_id, version
            db.execute("INSERT INTO ase_experiences VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", values)
            db.execute("INSERT INTO ase_experience_events(experience_id,version,state,created_at) VALUES(?,?,'CANDIDATE',?)",
                       (experience_id, version, _now()))
            db.commit()
        self._emit(run_id, task_id, "specialist_experience_candidate", experience_id, version)
        return experience_id, version

    def state(self, experience_id: str, version: int = 1) -> str:
        with closing(sqlite3.connect(self.db_path)) as db:
            row = db.execute("SELECT state FROM ase_experience_events WHERE experience_id=? AND version=? ORDER BY seq DESC LIMIT 1",
                             (experience_id, version)).fetchone()
        if row is None:
            raise KeyError(experience_id)
        return row[0]

    def validate(self, experience_id: str, *, version: int = 1, apl_store: object,
                 claim_validator: Callable[[dict, dict], bool] | None = None,
                 validation_policy_id: str = "") -> bool:
        with closing(sqlite3.connect(self.db_path, timeout=10)) as db:
            row = db.execute("SELECT run_id,task_id,scope,profile_id,project_id,problem,context_digest,result FROM ase_experiences WHERE experience_id=? AND version=?",
                             (experience_id, version)).fetchone()
        if row is None:
            raise KeyError(experience_id)
        run_id, task_id, scope, profile_id, project_id, problem, context_digest, result = row
        if self.state(experience_id, version) != "CANDIDATE":
            return False
        with closing(sqlite3.connect(self.db_path)) as db:
            contradiction = db.execute("""SELECT x.experience_id FROM ase_experiences x
                JOIN ase_experience_events e ON e.experience_id=x.experience_id AND e.version=x.version
                WHERE x.profile_id=? AND x.project_id=? AND x.problem=? AND x.context_digest=?
                  AND x.result<>? AND x.experience_id<>?
                  AND e.seq=(SELECT MAX(z.seq) FROM ase_experience_events z WHERE z.experience_id=x.experience_id AND z.version=x.version)
                  AND e.state='VALIDATED' LIMIT 1""",
                (profile_id, project_id, problem, context_digest, result, experience_id)).fetchone()
        if contradiction is not None:
            self._emit(run_id, task_id, "specialist_experience_conflict", experience_id, version)
            return False
        try:
            state = apl_store.load(run_id)
            binding = json.loads(state["binding_json"])
            task = next(item for item in state["tasks"] if item["job_id"] == task_id)
            outcome = json.loads(task["outcome_json"])
            valid = (task["status"] == "completed" and bool(task["evidence_digest"])
                     and bool(task["outcome_json"])
                     and Path(binding["workspace_path"]).resolve() == Path(project_id).resolve())
            if valid:
                if claim_validator is None:
                    valid = result == "task_completed" and outcome.get("status") == "succeeded"
                else:
                    valid = bool(validation_policy_id and claim_validator(
                        {"profile_id": profile_id, "problem": problem, "result": result,
                         "context_digest": context_digest}, outcome))
        except (KeyError, ValueError, StopIteration, TypeError):
            valid = False
        if not valid:
            return False
        evidence = {"kind": "apl_completed_task", "run_id": run_id, "task_id": task_id,
                    "operation_id": task["operation_id"], "evidence_digest": task["evidence_digest"],
                    "validation_policy_id": validation_policy_id or "apl_task_completion_v1"}
        with closing(sqlite3.connect(self.db_path, timeout=10)) as db:
            db.execute("BEGIN IMMEDIATE")
            latest = db.execute("SELECT state FROM ase_experience_events WHERE experience_id=? AND version=? ORDER BY seq DESC LIMIT 1",
                                (experience_id, version)).fetchone()[0]
            if latest != "CANDIDATE":
                return False
            db.execute("INSERT INTO ase_experience_events(experience_id,version,state,evidence_json,reason,created_at) VALUES(?,?,'VALIDATED',?,'apl_checkpoint_verified',?)",
                       (experience_id, version, _canonical(evidence), _now()))
            prior_versions = db.execute("""SELECT x.version FROM ase_experiences x
                WHERE x.experience_id=? AND x.version<? AND
                (SELECT e.state FROM ase_experience_events e WHERE e.experience_id=x.experience_id
                 AND e.version=x.version ORDER BY e.seq DESC LIMIT 1)='VALIDATED'""",
                (experience_id, version)).fetchall()
            for (prior_version,) in prior_versions:
                db.execute("INSERT INTO ase_experience_events(experience_id,version,state,reason,created_at) VALUES(?,?,'SUPERSEDED',?,?)",
                           (experience_id, prior_version, f"version:{version}", _now()))
            db.commit()
        self._emit(run_id, task_id, "specialist_experience_validated", experience_id, version)
        return True

    def refresh_validity(self, apl_store: object) -> int:
        """Mark validated experiences stale when their authoritative evidence changes."""
        with closing(sqlite3.connect(self.db_path)) as db:
            rows = db.execute("""SELECT x.experience_id,x.version,x.run_id,x.task_id,e.evidence_json
                FROM ase_experiences x JOIN ase_experience_events e
                ON e.experience_id=x.experience_id AND e.version=x.version
                WHERE e.seq=(SELECT MAX(z.seq) FROM ase_experience_events z
                             WHERE z.experience_id=x.experience_id AND z.version=x.version)
                  AND e.state='VALIDATED'""").fetchall()
        stale = 0
        for experience_id, version, run_id, task_id, evidence_json in rows:
            try:
                task = next(item for item in apl_store.load(run_id)["tasks"] if item["job_id"] == task_id)
                prior = json.loads(evidence_json)
                valid = task["status"] == "completed" and task["evidence_digest"] == prior["evidence_digest"]
                if valid and "applicability" in prior:
                    witness = prior["applicability"]
                    witness_task = next(item for item in apl_store.load(witness["run_id"])["tasks"]
                                        if item["job_id"] == witness["task_id"])
                    valid = (witness_task["status"] == "completed"
                             and witness_task["evidence_digest"] == witness["evidence_digest"])
            except Exception:
                # An unreadable or corrupt authoritative checkpoint cannot support reuse.
                valid = False
            if not valid and self.state(experience_id, version) == "VALIDATED":
                self.transition(experience_id, version, "STALE", "evidence_unavailable_or_changed")
                stale += 1
        return stale

    def promote_scope(self, experience_id: str, *, version: int = 1,
                      target_scope: str, evidence_run_id: str, evidence_task_id: str,
                      apl_store: object, applicability_check: Callable[[dict, dict], bool],
                      policy_id: str) -> bool:
        """Expand reuse only with independent APL evidence and a named policy."""
        if target_scope not in {"specialty", "global"} or not policy_id:
            raise ValueError("invalid_cross_project_promotion")
        with closing(sqlite3.connect(self.db_path)) as db:
            row = db.execute("SELECT profile_id,project_id,run_id,task_id,problem,result FROM ase_experiences WHERE experience_id=? AND version=?",
                             (experience_id, version)).fetchone()
            prior = db.execute("SELECT evidence_json FROM ase_experience_events WHERE experience_id=? AND version=? ORDER BY seq DESC LIMIT 1",
                               (experience_id, version)).fetchone()
        if row is None:
            raise KeyError(experience_id)
        if self.state(experience_id, version) != "VALIDATED" or prior is None:
            return False
        profile_id, project_id, run_id, task_id, problem, result = row
        try:
            witness = apl_store.load(evidence_run_id)
            binding = json.loads(witness["binding_json"])
            task = next(item for item in witness["tasks"] if item["job_id"] == evidence_task_id)
            outcome = json.loads(task["outcome_json"])
            valid = (task["status"] == "completed" and bool(task["evidence_digest"])
                     and Path(binding["workspace_path"]).resolve() != Path(project_id).resolve()
                     and applicability_check({"profile_id": profile_id, "problem": problem,
                                              "result": result}, outcome))
        except (KeyError, ValueError, StopIteration, TypeError):
            valid = False
        if not valid:
            self._emit(run_id, task_id, "specialist_scope_promotion_denied", experience_id, version)
            return False
        evidence = json.loads(prior[0])
        evidence["applicability"] = {"run_id": evidence_run_id, "task_id": evidence_task_id,
                                     "evidence_digest": task["evidence_digest"], "policy_id": policy_id}
        with closing(sqlite3.connect(self.db_path, timeout=10)) as db:
            db.execute("BEGIN IMMEDIATE")
            latest = db.execute("SELECT state FROM ase_experience_events WHERE experience_id=? AND version=? ORDER BY seq DESC LIMIT 1",
                                (experience_id, version)).fetchone()[0]
            if latest != "VALIDATED":
                return False
            db.execute("INSERT INTO ase_experience_events(experience_id,version,state,evidence_json,reason,scope_override,created_at) VALUES(?,?,'VALIDATED',?,?,?,?)",
                       (experience_id, version, _canonical(evidence), "cross_project_applicability:" + policy_id,
                        target_scope, _now()))
            db.commit()
        self._emit(run_id, task_id, "specialist_scope_promoted", experience_id, version)
        return True

    def transition(self, experience_id: str, version: int, state: str, reason: str) -> None:
        if state not in {"REJECTED", "STALE", "SUPERSEDED"} or not reason:
            raise ValueError("invalid_experience_transition")
        with closing(sqlite3.connect(self.db_path, timeout=10)) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT run_id,task_id FROM ase_experiences WHERE experience_id=? AND version=?",
                             (experience_id, version)).fetchone()
            if row is None:
                raise KeyError(experience_id)
            db.execute("INSERT INTO ase_experience_events(experience_id,version,state,reason,created_at) VALUES(?,?,?,?,?)",
                       (experience_id, version, state, reason, _now()))
            db.commit()
        self._emit(row[0], row[1], "specialist_experience_" + state.lower(), experience_id, version)

    def relevant(self, *, profile_ids: tuple[str, ...], project_id: str,
                 run_id: str, technology: str = "", limit: int = 5) -> list[dict[str, Any]]:
        if self.evidence_store is not None:
            self.refresh_validity(self.evidence_store)
        if not 1 <= limit <= 20:
            raise ValueError("invalid_memory_limit")
        if not profile_ids:
            return []
        placeholders = ",".join("?" for _ in profile_ids)
        with closing(sqlite3.connect(self.db_path)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute(f"""SELECT x.experience_id,x.version,x.profile_id,x.profile_version,
                x.problem,x.technology,x.context_digest,
                COALESCE(NULLIF(e.scope_override,''),x.scope) AS effective_scope,e.evidence_json
                FROM ase_experiences x JOIN ase_experience_events e
                  ON e.experience_id=x.experience_id AND e.version=x.version
                WHERE x.profile_id IN ({placeholders}) AND
                  (e.scope_override IN ('specialty','global') OR
                   (x.project_id=? AND (x.scope='project' OR (x.scope='run' AND x.run_id=?))))
                  AND (x.technology='' OR x.technology=?)
                  AND e.seq=(SELECT MAX(z.seq) FROM ase_experience_events z
                             WHERE z.experience_id=x.experience_id AND z.version=x.version)
                  AND e.state='VALIDATED' ORDER BY e.seq DESC LIMIT ?""",
                (*profile_ids, project_id, run_id, technology, limit)).fetchall()
        return [{"experience_id": row["experience_id"], "version": row["version"],
                 "profile_id": row["profile_id"], "profile_version": row["profile_version"],
                 "problem": row["problem"], "context_digest": row["context_digest"],
                 "scope": row["effective_scope"], "evidence": json.loads(row["evidence_json"])} for row in rows]
