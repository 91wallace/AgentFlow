from __future__ import annotations

from agentflow.autonomous_runtime import AutonomousRuntime
from agentflow.global_config import GlobalConfig
from agentflow.specialist_engine import SpecialistProfile, initial_profiles


def test_initial_profiles_and_dynamic_composition():
    engine = initial_profiles()
    composition = engine.compose(["frontend", "ui_ux"])
    assert composition.profiles == (("frontend", 2), ("ui_ux", 1))
    assert composition.dispatch_role == "development"
    assert "frontend development" in composition.competencies
    assert engine.profile("marketing").version == 1
    frontend = engine.profile("frontend")
    assert "classify relevant capabilities APPLY, KEEP, SKIP, DEFER, or BLOCKED with concrete rationale" in frontend.validation
    assert "no_visual_identity_copying" in frontend.restrictions
    assert engine.profile("security").dispatch_role == "code_analysis"


def test_runtime_uses_existing_dispatcher_for_specializations(tmp_path):
    runtime = AutonomousRuntime(tmp_path, "run-ase", config=GlobalConfig(),
                                specialist_engine=initial_profiles(),
                                specialist_validator=lambda specialization, task, result: result == "ok")
    seen = []

    def runner(model, task, key):
        seen.append((model.agent, task["specialization"].profiles))
        return "ok"

    result = runtime.execute_tasks([
        {"task_id": "frontend", "payload": {"specialist_profiles": ["frontend", "ui_ux"]}},
        {"task_id": "backend", "payload": {"specialist_profiles": ["backend"]}},
    ], runner)
    assert result == {"frontend": "completed", "backend": "completed"}
    assert {item[0] for item in seen} == {"codex"}
    assert len(runtime.dispatcher.records) == 2
    assert len([event for event in runtime.events.fetch_all("run-ase")
                if event["event_type"] == "specialist_assigned"]) == 2


def test_profile_capabilities_are_requirements_not_grants():
    profile = SpecialistProfile("frontend", 1, "development", ("frontend",),
                                required_capabilities=("skill:react",))
    assert profile.required_capabilities == ("skill:react",)


def test_conflicting_capability_and_missing_validation_fail_closed(tmp_path):
    from agentflow.specialist_engine import SpecialistEngine
    engine = SpecialistEngine([
        SpecialistProfile("one", 1, "development", ("one",), required_capabilities=("tool:x",)),
        SpecialistProfile("two", 1, "development", ("two",), restrictions=("deny:tool:x",)),
    ])
    try:
        engine.compose(["one", "two"])
    except ValueError as exc:
        assert str(exc) == "specialist_capability_conflict"
    else:
        raise AssertionError("conflicting profiles were composed")
    runtime = AutonomousRuntime(tmp_path, "run-validation", config=GlobalConfig(),
                                specialist_engine=initial_profiles())
    state = runtime.execute_tasks([{"task_id": "docs", "payload": {
        "specialist_profiles": ["documentation"]}}], lambda model, task, key: "ok")
    assert state["docs"] == "failed"
