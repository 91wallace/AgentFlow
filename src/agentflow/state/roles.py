"""Role metadata in the existing operational database; no task queue here."""

import json
import sqlite3
import time
from contextlib import closing
from dataclasses import asdict, replace

from agentflow.agents.roles import ExecutionRoles
from agentflow.planning import canonical, digest

from .contracts import ConflictError, IntegrityError
from .sqlite import SQLiteStore, now


class RoleConfigurationStore(SQLiteStore):
    def __init__(self, path):
        super().__init__(path, execution=True, git=True, validation=True,
                         agent_models=True, sdd=True, roles=True)

    def request(self, request_id, input_data):
        encoded, fingerprint = canonical(input_data), digest(input_data)
        with self.transaction() as db:
            prior = db.execute("SELECT input_digest,input_json FROM role_requests WHERE request_id=?",
                               (request_id,)).fetchone()
            if prior is not None:
                if prior != (fingerprint, encoded):
                    raise ConflictError("role_request_binding_conflict")
            else:
                db.execute("INSERT INTO role_requests VALUES(?,?,?,?)", (request_id, encoded, fingerprint, now()))
                self._event(db, request_id, "AWAITING_CONFIGURATION", {})
        return self.configuration(request_id)

    @staticmethod
    def _event(db, request_id, kind, data):
        db.execute("INSERT INTO role_request_events(request_id,kind,payload_json,created_at) VALUES(?,?,?,?)",
                   (request_id, kind, canonical(data), now()))

    def record_inventory(self, request_id, reports):
        with self.transaction() as db:
            self._event(db, request_id, "DISCOVERY", reports)

    def draft_selections(self, request_id):
        selected = {}
        for encoded, in self.db.execute(
                "SELECT payload_json FROM role_request_events WHERE request_id=? AND kind='ROLE_SELECTED' ORDER BY event_id",
                (request_id,)):
            value = json.loads(encoded)
            selected[value["role"]] = value["binding"]
        return selected

    def save_draft(self, request_id, role, binding):
        from dataclasses import asdict
        with self.transaction() as db:
            if db.execute("SELECT 1 FROM role_configurations WHERE request_id=?", (request_id,)).fetchone():
                raise ConflictError("role_configuration_immutable")
            self._event(db, request_id, "ROLE_SELECTED", {"role": role, "binding": asdict(binding)})

    def configure(self, request_id, roles):
        encoded, fingerprint = canonical(roles.to_mapping()), digest(roles.to_mapping())
        with self.transaction() as db:
            prior = db.execute("SELECT snapshot_json,snapshot_digest FROM role_configurations WHERE request_id=?",
                               (request_id,)).fetchone()
            if prior is not None:
                if prior != (encoded, fingerprint):
                    raise ConflictError("role_configuration_immutable")
            else:
                db.execute("INSERT INTO role_configurations VALUES(?,?,?,?)", (request_id, encoded, fingerprint, now()))
                self._event(db, request_id, "CONFIGURED", {"roles_digest": fingerprint})
        return roles

    def configuration(self, request_id):
        row = self.db.execute("SELECT snapshot_json,snapshot_digest FROM role_configurations WHERE request_id=?",
                              (request_id,)).fetchone()
        if row is None:
            return None
        try:
            data = json.loads(row[0])
            if canonical(data) != row[0] or digest(data) != row[1]:
                raise ValueError("role digest mismatch")
            return ExecutionRoles.from_mapping(data)
        except (ValueError, TypeError, KeyError) as exc:
            raise IntegrityError("role_configuration_corrupt") from exc

    def input_data(self, request_id):
        row = self.db.execute("SELECT input_json,input_digest FROM role_requests WHERE request_id=?", (request_id,)).fetchone()
        if row is None:
            raise IntegrityError("role_request_missing")
        value = json.loads(row[0])
        if canonical(value) != row[0] or digest(value) != row[1]:
            raise IntegrityError("role_request_corrupt")
        return value

    def bind_cycle(self, request_id, cycle_id):
        with self.transaction() as db:
            rows = db.execute("SELECT cycle_id,request_id FROM role_cycle_bindings WHERE cycle_id=? OR request_id=?",
                              (cycle_id, request_id)).fetchall()
            if rows and rows != [(cycle_id, request_id)]:
                raise ConflictError("role_cycle_binding_conflict")
            db.execute("INSERT OR IGNORE INTO role_cycle_bindings VALUES(?,?)", (cycle_id, request_id))

    def for_cycle(self, cycle_id):
        row = self.db.execute("SELECT request_id FROM role_cycle_bindings WHERE cycle_id=?", (cycle_id,)).fetchone()
        return (row[0], self.effective_configuration(row[0])) if row else None

    def orchestrator_state(self, request_id):
        roles = self.configuration(request_id)
        if roles is None:
            raise IntegrityError("role_configuration_missing")
        generation, binding = self._active_orchestrator(self.db, request_id, roles)
        return generation, binding

    @staticmethod
    def _active_orchestrator(db, request_id, roles):
        generation, binding = 0, roles.orchestrator
        for encoded, in db.execute(
                "SELECT payload_json FROM role_request_events WHERE request_id=? AND kind='ORCHESTRATOR_TRANSFERRED' ORDER BY event_id",
                (request_id,)):
            event = json.loads(encoded)
            if canonical(event) != encoded or event.get("generation") != generation + 1:
                raise IntegrityError("orchestrator_transfer_history_corrupt")
            if event.get("source_binding_digest") != digest(asdict(binding)):
                raise IntegrityError("orchestrator_transfer_source_binding_corrupt")
            binding = ExecutionRoles.from_mapping({**roles.to_mapping(), "orchestrator": event["target_binding"]}).orchestrator
            if digest(asdict(binding)) != event.get("target_binding_digest"):
                raise IntegrityError("orchestrator_transfer_binding_corrupt")
            generation += 1
        return generation, binding

    def effective_configuration(self, request_id):
        roles = self.configuration(request_id)
        if roles is None:
            return None
        _generation, binding = self._active_orchestrator(self.db, request_id, roles)
        return replace(roles, orchestrator=binding)

    def transfer_orchestrator(self, request_id, target_binding, *, expected_generation,
                              source_call_id, diagnosis, recovery_decision, context_digest):
        from agentflow.agents.roles import RoleBinding
        if not isinstance(target_binding, RoleBinding) or not (
                isinstance(context_digest, str) and len(context_digest) == 71
                and context_digest.startswith("sha256:")
                and all(char in "0123456789abcdef" for char in context_digest[7:])):
            raise ConflictError("orchestrator_transfer_contract_invalid")
        decision = recovery_decision
        try:
            safe_decision = (decision["retry"] is True and decision["safe"] is True
                and decision["authorized"] is True
                and decision["strategy_id"] == target_binding.agent_id
                and decision["effect_state"] in {"no_effect_proven", "reconciled_safe"})
        except (KeyError, TypeError):
            safe_decision = False
        if not safe_decision:
            raise ConflictError("orchestrator_transfer_recovery_not_safe")
        with self.transaction() as db:
            config_row = db.execute("SELECT snapshot_json,snapshot_digest FROM role_configurations WHERE request_id=?",
                                    (request_id,)).fetchone()
            if config_row is None:
                raise IntegrityError("role_configuration_missing")
            roles_data = json.loads(config_row[0])
            if canonical(roles_data) != config_row[0] or digest(roles_data) != config_row[1]:
                raise IntegrityError("role_configuration_corrupt")
            roles = ExecutionRoles.from_mapping(roles_data)
            generation, active = self._active_orchestrator(db, request_id, roles)
            if generation != expected_generation:
                raise ConflictError("orchestrator_binding_fenced")
            input_row = db.execute("SELECT input_json,input_digest FROM role_requests WHERE request_id=?",
                                   (request_id,)).fetchone()
            request_input = json.loads(input_row[0]) if input_row else None
            if request_input is None or canonical(request_input) != input_row[0] or digest(request_input) != input_row[1]:
                raise IntegrityError("role_request_corrupt")
            transfer_policy = request_input.get("orchestrator_transfer_policy", {})
            max_attempts = transfer_policy.get("max_attempts", 1)
            alternatives = {tuple(pair) for pair in transfer_policy.get("authorized_alternatives", ())
                            if type(pair) in (list, tuple) and len(pair) == 2}
            target_pair = (target_binding.provider, target_binding.model)
            policy_digest = transfer_policy.get("policy_digest", "")
            if (transfer_policy.get("enabled") is not True or type(max_attempts) is not int
                    or generation + 1 >= max_attempts or target_pair not in alternatives
                    or target_binding.selection_authority != "authorized_alternative"
                    or target_binding.selection_policy_digest != policy_digest):
                raise ConflictError("orchestrator_transfer_selection_not_authorized")
            call = db.execute("SELECT kind FROM role_calls WHERE call_id=? AND request_id=?",
                              (source_call_id, request_id)).fetchone()
            call_input = db.execute("SELECT input_json FROM role_calls WHERE call_id=?", (source_call_id,)).fetchone()
            result = db.execute("SELECT 1 FROM role_call_results WHERE call_id=?", (source_call_id,)).fetchone()
            if call is None or result is not None:
                raise ConflictError("orchestrator_transfer_failure_call_not_pending")
            try:
                source_input = json.loads(call_input[0]) if call_input else None
            except (ValueError, TypeError) as exc:
                raise IntegrityError("orchestrator_call_input_corrupt") from exc
            if not source_input or source_input.get("authority_generation") != expected_generation:
                raise ConflictError("orchestrator_transfer_failure_generation_mismatch")
            pending = []
            resolved = {json.loads(row[0]).get("source_call_id") for row in db.execute(
                "SELECT payload_json FROM role_request_events WHERE request_id=? AND kind='ORCHESTRATOR_TRANSFERRED'",
                (request_id,))}
            for call_id, encoded in db.execute(
                    "SELECT c.call_id,c.input_json FROM role_calls c LEFT JOIN role_call_results r USING(call_id) "
                    "WHERE c.request_id=? AND r.call_id IS NULL", (request_id,)):
                try:
                    payload = json.loads(encoded)
                except ValueError as exc:
                    raise IntegrityError("orchestrator_call_input_corrupt") from exc
                if "authority_generation" in payload and call_id not in resolved:
                    pending.append(call_id)
            if set(pending) != {source_call_id}:
                raise ConflictError("orchestrator_transfer_other_call_unreconciled")
            data = {"generation": generation + 1, "source_binding_digest": digest(asdict(active)),
                    "target_binding": asdict(target_binding), "target_binding_digest": digest(asdict(target_binding)),
                    "source_call_id": source_call_id, "source_call_kind": call[0],
                    "failure_signature": diagnosis["failure_signature"],
                    "failure_effect_state": decision["effect_state"],
                    "failure_evidence_refs": list(diagnosis["evidence_refs"]),
                    "recovery_decision": decision, "policy_digest": policy_digest,
                    "context_digest": context_digest}
            self._event(db, request_id, "ORCHESTRATOR_TRANSFERRED", data)
        return generation + 1

    def _verify_orchestrator_generation(self, db, request_id, authority_generation):
        if authority_generation is None:
            return
        config_row = db.execute("SELECT snapshot_json,snapshot_digest FROM role_configurations WHERE request_id=?",
                                (request_id,)).fetchone()
        if config_row is None:
            raise IntegrityError("role_configuration_missing")
        roles_data = json.loads(config_row[0])
        if canonical(roles_data) != config_row[0] or digest(roles_data) != config_row[1]:
            raise IntegrityError("role_configuration_corrupt")
        roles = ExecutionRoles.from_mapping(roles_data)
        current_generation, _binding = self._active_orchestrator(db, request_id, roles)
        if authority_generation != current_generation:
            raise ConflictError("orchestrator_binding_fenced")

    def call(self, request_id, kind, input_data, invoke, *, on_claimed=None, authority_generation=None):
        stored_input = ({**input_data, "authority_generation": authority_generation}
                        if authority_generation is not None else input_data)
        fingerprint = digest(stored_input)
        call_id = digest({"request_id": request_id, "kind": kind, "input_digest": fingerprint})
        with self.transaction() as db:
            self._verify_orchestrator_generation(db, request_id, authority_generation)
            prior = db.execute("SELECT result_json,result_digest FROM role_call_results WHERE call_id=?", (call_id,)).fetchone()
            if prior is not None:
                result = json.loads(prior[0])
                if canonical(result) != prior[0] or digest(result) != prior[1]:
                    raise IntegrityError("orchestrator_result_corrupt")
                return result
            if db.execute("SELECT 1 FROM role_calls WHERE call_id=?", (call_id,)).fetchone():
                raise ConflictError("orchestrator_call_unknown_or_running: automatic replay forbidden")
            db.execute("INSERT INTO role_calls VALUES(?,?,?,?,?,?)",
                       (call_id, request_id, kind, fingerprint, canonical(stored_input), now()))
        # Intent is durable BEFORE calling a model. Ambiguous interrupted calls
        # remain claimed; no lease expiry silently reissues them.
        started = time.monotonic()
        if on_claimed is not None:
            on_claimed(call_id)
        try:
            result = invoke()
        except Exception as exc:
            try:
                exc.agentflow_call_id = call_id
            except Exception:
                pass
            raise
        encoded = canonical(result)
        with self.transaction() as db:
            self._verify_orchestrator_generation(db, request_id, authority_generation)
            db.execute("INSERT INTO role_call_results VALUES(?,?,?,?,?)",
                       (call_id, encoded, digest(result), max(0.0, time.monotonic() - started), now()))
        return result


def roles_for_cycle(path, cycle_id):
    """Inspect role metadata without migrating legacy databases."""
    if not path.is_file():
        return None
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='role_cycle_bindings'").fetchone():
            return None
        row = db.execute("SELECT b.request_id,c.snapshot_json,c.snapshot_digest FROM role_cycle_bindings b "
                         "JOIN role_configurations c USING(request_id) WHERE b.cycle_id=?", (cycle_id,)).fetchone()
        if not row:
            return None
        data = json.loads(row[1])
        if canonical(data) != row[1] or digest(data) != row[2]:
            raise IntegrityError("role_configuration_corrupt")
        roles = ExecutionRoles.from_mapping(data)
        _generation, binding = RoleConfigurationStore._active_orchestrator(db, row[0], roles)
        return row[0], replace(roles, orchestrator=binding)


def request_input(path, request_id):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        row = db.execute("SELECT input_json,input_digest FROM role_requests WHERE request_id=?", (request_id,)).fetchone()
        if not row:
            raise IntegrityError("role_request_missing")
        data = json.loads(row[0])
        if canonical(data) != row[0] or digest(data) != row[1]:
            raise IntegrityError("role_request_corrupt")
        return data


class RoleCallJournal:
    """Short-lived connections around calls, including after a client restart."""

    def __init__(self, path):
        self.path = path

    def call(self, *args, **kwargs):
        with RoleConfigurationStore(self.path) as store:
            return store.call(*args, **kwargs)

    def orchestrator_state(self, request_id):
        with RoleConfigurationStore(self.path) as store:
            return store.orchestrator_state(request_id)

    def transfer_orchestrator(self, *args, **kwargs):
        with RoleConfigurationStore(self.path) as store:
            return store.transfer_orchestrator(*args, **kwargs)

    def effective_configuration(self, request_id):
        with RoleConfigurationStore(self.path) as store:
            return store.effective_configuration(request_id)

    def completed_decision_seconds(self, request_id):
        with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            return db.execute(
                "SELECT COALESCE(SUM(r.duration_seconds),0) FROM role_call_results r "
                "JOIN role_calls c USING(call_id) WHERE c.request_id=? AND c.kind='result_decision'",
                (request_id,)).fetchone()[0]

    def usage(self, request_id, prefix):
        with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            row = db.execute(
                "SELECT COUNT(*),COALESCE(SUM(LENGTH(CAST(c.input_json AS BLOB))+"
                "COALESCE(LENGTH(CAST(r.result_json AS BLOB)),0)),0),COALESCE(SUM(r.duration_seconds),0) "
                "FROM role_calls c LEFT JOIN role_call_results r USING(call_id) "
                "WHERE c.request_id=? AND substr(c.kind,1,?)=?", (request_id, len(prefix), prefix)).fetchone()
            return {"calls": row[0], "payload_bytes": row[1], "seconds": row[2]}

    def completed_call(self, request_id, kind, input_data, *, authority_generation=None):
        """Read an exact completed call without claiming or invoking it again."""
        stored_input = ({"authority_generation": authority_generation, **input_data}
                        if authority_generation is not None else input_data)
        fingerprint = digest(stored_input)
        call_id = digest({"request_id": request_id, "kind": kind,
                          "input_digest": fingerprint})
        with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            row = db.execute(
                "SELECT c.input_digest,c.input_json,r.result_json,r.result_digest "
                "FROM role_calls c LEFT JOIN role_call_results r USING(call_id) "
                "WHERE c.call_id=? AND c.request_id=? AND c.kind=?",
                (call_id, request_id, kind)).fetchone()
        if row is None:
            return None
        if row[0] != fingerprint or canonical(stored_input) != row[1]:
            raise IntegrityError("orchestrator_call_input_corrupt")
        if row[2] is None:
            return None
        result = json.loads(row[2])
        if canonical(result) != row[2] or digest(result) != row[3]:
            raise IntegrityError("orchestrator_result_corrupt")
        return result

    def completed_call_for_input(self, kind, input_data):
        """Reuse a prior decision only when its complete structured input matches."""
        fingerprint = digest(input_data)
        with closing(sqlite3.connect(self.path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            rows = db.execute(
                "SELECT c.request_id,c.input_json,r.result_json,r.result_digest "
                "FROM role_calls c JOIN role_call_results r USING(call_id) "
                "WHERE c.kind=? AND c.input_digest=? ORDER BY c.created_at,c.request_id",
                (kind, fingerprint)).fetchall()
        results = []
        for request_id, encoded_input, encoded_result, result_digest in rows:
            if encoded_input != canonical(input_data):
                raise IntegrityError("orchestrator_call_input_corrupt")
            result = json.loads(encoded_result)
            if canonical(result) != encoded_result or digest(result) != result_digest:
                raise IntegrityError("orchestrator_result_corrupt")
            results.append((request_id, result))
        if not results:
            return None
        fingerprints = {digest(result) for _, result in results}
        if len(fingerprints) != 1:
            raise IntegrityError("orchestrator_prior_decision_conflict")
        return results[0]
