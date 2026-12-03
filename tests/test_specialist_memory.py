from __future__ import annotations

from dataclasses import asdict
from datetime import datetime, timezone
from concurrent.futures import ThreadPoolExecutor
import sqlite3

from agentflow.apl.authorized_execution import RecoveryLimits, SQLiteAuthorizedExecutionStore
from agentflow.apl.execution_identity import canonical_json, sha256_digest
from agentflow.autonomous_runtime import AutonomousRuntime
from agentflow.global_config import GlobalConfig
from agentflow.observability import LiveEventBus
from agentflow.specialist_engine import initial_profiles
from agentflow.specialist_memory import SpecialistMemory


def _completed_store(path, *, run_id="run-m", project_path=None):
    store = SQLiteAuthorizedExecutionStore(str(path))
    project_path = project_path or (path.parent.parent if path.parent.name == ".agentflow" else path.parent)
    binding = canonical_json({"authorized_scope": ["read"], "allowed_operations": ["job:t"],
                              "expires_at": datetime.now(timezone.utc).isoformat(),
                              "workspace_path": str(project_path.resolve())})
    plan = canonical_json([])
    limits = canonical_json(asdict(RecoveryLimits()))
    evidence = {"gate": "passed"}
    outcome = canonical_json({"status": "succeeded", "evidence": evidence})
    with sqlite3.connect(path) as db:
        db.execute("INSERT INTO apl_authorized_runs(run_id,cycle_id,grant_id,binding_json,binding_digest,plan_json,plan_digest,recovery_limits_json,recovery_limits_digest,status,started_at) VALUES(?,?,?,?,?,?,?,?,?,'completed',?)",
                   (run_id, "cycle", "grant-" + run_id, binding, sha256_digest(binding), plan,
                    sha256_digest(plan), limits, sha256_digest(limits), datetime.now(timezone.utc).isoformat()))
        db.execute("INSERT INTO apl_authorized_run_tasks(run_id,job_id,status,operation_id,outcome_json,evidence_digest,updated_at) VALUES(?,?,?,?,?,?,?)",
                   (run_id, "t", "completed", "op-" + run_id, outcome,
                    sha256_digest(canonical_json(evidence)), datetime.now(timezone.utc).isoformat()))
    return store


def _validated(memory, experience_id, store, *, version=1):
    return memory.validate(experience_id, version=version, apl_store=store,
                           claim_validator=lambda claim, outcome: outcome["evidence"]["gate"] == "passed",
                           validation_policy_id="gate-passed-v1")


def test_candidate_promotion_restart_scope_and_invalidation(tmp_path):
    path = tmp_path / "state.sqlite3"
    bus = LiveEventBus(path)
    memory = SpecialistMemory(path, event_bus=bus)
    key = dict(profile_id="frontend", profile_version=1, project_id=str(tmp_path.resolve()),
               run_id="run-m", task_id="t", problem="render issue",
               context_digest="sha256:" + "a" * 64, strategy="use layout grid",
               result="render passed", technology="react", scope="project")
    experience_id, version = memory.record_candidate(**key)
    assert memory.record_candidate(**key) == (experience_id, version)
    assert memory.state(experience_id) == "CANDIDATE"
    assert memory.relevant(profile_ids=("frontend",), project_id=str(tmp_path.resolve()), run_id="run-m",
                           technology="react") == []
    store = _completed_store(path)
    assert memory.validate(experience_id, apl_store=store) is False
    assert _validated(memory, experience_id, store)
    assert memory.state(experience_id) == "VALIDATED"
    restarted = SpecialistMemory(path)
    refs = restarted.relevant(profile_ids=("frontend",), project_id=str(tmp_path.resolve()),
                              run_id="another-run", technology="react")
    assert refs[0]["evidence"]["operation_id"] == "op-run-m"
    assert restarted.relevant(profile_ids=("frontend",), project_id=str(tmp_path / "other"),
                              run_id="run-m", technology="react") == []
    restarted.transition(experience_id, 1, "STALE", "dependency_changed")
    assert restarted.relevant(profile_ids=("frontend",), project_id=str(tmp_path.resolve()),
                              run_id="run-m", technology="react") == []
    assert {event["event_type"] for event in bus.fetch_all("run-m")} >= {
        "specialist_experience_candidate", "specialist_experience_validated"}


def test_unverified_claim_cannot_be_promoted(tmp_path):
    path = tmp_path / "state.sqlite3"
    memory = SpecialistMemory(path)
    experience_id, _ = memory.record_candidate(
        profile_id="testing", profile_version=1, project_id="p", run_id="missing", task_id="t",
        problem="test", context_digest="sha256:" + "b" * 64,
        strategy="run tests", result="passed")
    class MissingStore:
        def load(self, run_id):
            raise KeyError(run_id)
    assert memory.validate(experience_id, apl_store=MissingStore()) is False
    assert memory.state(experience_id) == "CANDIDATE"


def test_runtime_receives_only_relevant_memory_refs(tmp_path):
    path = tmp_path / ".agentflow" / "state.sqlite3"
    path.parent.mkdir()
    store = _completed_store(path)
    memory = SpecialistMemory(path)
    experience_id, _ = memory.record_candidate(
        profile_id="frontend", profile_version=1, project_id=str(tmp_path.resolve()),
        run_id="run-m", task_id="t", problem="layout", context_digest="sha256:" + "c" * 64,
        strategy="grid", result="passed", scope="project")
    assert _validated(memory, experience_id, store)
    runtime = AutonomousRuntime(tmp_path, "run-new", config=GlobalConfig(),
                                specialist_engine=initial_profiles(), specialist_memory=memory,
                                apl_store=store,
                                specialist_validator=lambda specialization, task, result: result == "ok")
    seen = []
    def runner(model, task, key):
        seen.extend(task["memory_refs"])
        return "ok"
    result = runtime.execute_tasks([{"task_id": "frontend-task", "payload": {
        "specialist_profiles": ["frontend"], "technology": "react"}}], runner)
    assert result["frontend-task"] == "completed"
    assert seen[0]["experience_id"] == experience_id
    assert runtime.context.get_deltas()[0]["key"] == "specialist:frontend-task"


def test_runtime_composes_recovered_ase_memory_ccg_and_shared_context(tmp_path):
    from agentflow.capability_router import CapabilityRouter
    from agentflow.ccg_integration import CodeGraphService
    from agentflow.specialist_engine import SpecialistEngine, SpecialistProfile

    root = tmp_path / "project"
    root.mkdir()
    (root / "api.py").write_text("def api_contract():\n    return True\n", encoding="utf-8")
    path = root / ".agentflow" / "state.sqlite3"
    path.parent.mkdir()
    apl_store = _completed_store(path, project_path=root)
    previous_memory = SpecialistMemory(path)
    experience_id, _ = previous_memory.record_candidate(
        profile_id="api-review", profile_version=1, project_id=str(root.resolve()),
        run_id="run-m", task_id="t", problem="API contract review",
        context_digest="sha256:" + "9" * 64, strategy="inspect api_contract",
        result="contract review passed", technology="python", scope="project")
    assert _validated(previous_memory, experience_id, apl_store)

    # A fresh memory instance models a later runtime session reading the same SQLite store.
    memory = SpecialistMemory(path, evidence_store=apl_store)
    graph = CodeGraphService(root)
    graph.index()
    router = CapabilityRouter.discover([], additional_capabilities=graph.capabilities())
    engine = SpecialistEngine([SpecialistProfile(
        "api-review", 1, "code_analysis", ("api_contract",),
        required_capabilities=("agentflow:ccg:context",))])
    runtime = AutonomousRuntime(
        root, "run-current", project_id=str(root.resolve()), config=GlobalConfig(),
        specialist_engine=engine, specialist_memory=memory,
        capability_router=router, capability_authorization=lambda *_: True, code_graph=graph)
    observed = {}

    def runner(_model, task, _key):
        observed.update(task)
        return "reviewed"

    result = runtime.execute_tasks([{
        "task_id": "review-api", "title": "Review API contract",
        "specialist_profiles": ["api-review"], "technology": "python",
    }], runner)

    assert result["review-api"] == "completed"
    assert observed["memory_refs"][0]["experience_id"] == experience_id
    graph_context = observed["payload"]["code_graph_context"]
    assert "api_contract" in graph_context["queries"]
    assert any(node["path"] == "api.py" for node in graph_context["nodes"])
    deltas = {item["key"]: item["value"] for item in runtime.context.get_deltas()}
    assert deltas["specialist:review-api"]["references"][0]["experience_id"] == experience_id
    assert "api_contract" in deltas["codegraph:review-api"]["queries"]
    assert any(event["payload"].get("authorized") is True for event in runtime.poll_events()
               if event["event_type"] == "capability_request")

    other_project = tmp_path / "other-project"
    other_project.mkdir()
    other_runtime = AutonomousRuntime(
        other_project, "run-other", project_id=str(other_project.resolve()), config=GlobalConfig(),
        specialist_engine=engine, specialist_memory=memory,
        capability_router=router, capability_authorization=lambda *_: True)
    other_seen = {}
    assert other_runtime.execute_tasks([{
        "task_id": "review-other", "specialist_profiles": ["api-review"], "technology": "python",
    }], lambda _model, task, _key: other_seen.update(task) or "reviewed")["review-other"] == "completed"
    assert other_seen["memory_refs"] == []


def test_versions_conflict_and_evidence_invalidation(tmp_path):
    path = tmp_path / "state.sqlite3"
    store = _completed_store(path)
    bus = LiveEventBus(path)
    memory = SpecialistMemory(path, event_bus=bus)
    base = dict(profile_id="backend", profile_version=1, project_id=str(tmp_path.resolve()), run_id="run-m",
                task_id="t", problem="race", context_digest="sha256:" + "d" * 64,
                strategy="lock", result="resolved", scope="project")
    experience_id, _ = memory.record_candidate(**base)
    assert _validated(memory, experience_id, store)
    assert memory.record_candidate(**base, version=2) == (experience_id, 2)
    assert _validated(memory, experience_id, store, version=2)
    assert memory.state(experience_id, 1) == "SUPERSEDED"
    conflict_id, _ = memory.record_candidate(**{**base, "strategy": "no lock", "result": "unresolved"})
    assert not _validated(memory, conflict_id, store)
    assert memory.state(conflict_id) == "CANDIDATE"
    class MissingStore:
        def load(self, run_id):
            raise KeyError(run_id)
    restarted = SpecialistMemory(path, evidence_store=MissingStore())
    assert restarted.relevant(profile_ids=("backend",), project_id=str(tmp_path.resolve()), run_id="run-m") == []
    assert restarted.state(experience_id, 2) == "STALE"
    assert any(event["event_type"] == "specialist_experience_conflict" for event in bus.fetch_all("run-m"))


def test_cross_project_promotion_requires_independent_verified_witness(tmp_path):
    path = tmp_path / "state.sqlite3"
    store = _completed_store(path)
    memory = SpecialistMemory(path)
    experience_id, _ = memory.record_candidate(
        profile_id="research", profile_version=1, project_id=str(tmp_path.resolve()),
        run_id="run-m", task_id="t", problem="method", context_digest="sha256:" + "e" * 64,
        strategy="compare sources", result="validated", scope="project")
    assert _validated(memory, experience_id, store)
    assert memory.promote_scope(experience_id, target_scope="global", evidence_run_id="run-m",
                                evidence_task_id="t", apl_store=store,
                                applicability_check=lambda claim, outcome: True,
                                policy_id="cross-project-v1") is False
    _completed_store(path, run_id="witness", project_path=tmp_path / "other")
    assert memory.promote_scope(experience_id, target_scope="global", evidence_run_id="witness",
                                evidence_task_id="t", apl_store=store,
                                applicability_check=lambda claim, outcome: outcome["evidence"]["gate"] == "passed",
                                policy_id="cross-project-v1")
    refs = memory.relevant(profile_ids=("research",), project_id="third-project", run_id="elsewhere")
    assert refs[0]["scope"] == "global"
    with sqlite3.connect(path) as db:
        db.execute("UPDATE apl_authorized_run_tasks SET status='failed' WHERE run_id='witness'")
    assert memory.refresh_validity(store) == 1
    assert memory.relevant(profile_ids=("research",), project_id="third-project", run_id="elsewhere") == []


def test_concurrent_candidate_recording_is_idempotent(tmp_path):
    memory = SpecialistMemory(tmp_path / "state.sqlite3")
    fields = dict(profile_id="testing", profile_version=1, project_id=str(tmp_path),
                  run_id="r", task_id="t", problem="flaky test",
                  context_digest="sha256:" + "f" * 64,
                  strategy="isolate state", result="task_completed")
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(lambda _: memory.record_candidate(**fields), range(8)))
    assert len(set(results)) == 1
    with sqlite3.connect(tmp_path / "state.sqlite3") as db:
        assert db.execute("SELECT COUNT(*) FROM ase_experiences").fetchone()[0] == 1
        assert db.execute("SELECT COUNT(*) FROM ase_experience_events").fetchone()[0] == 1
