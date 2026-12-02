from __future__ import annotations

import hashlib
import json

import pytest
from agentflow.autonomous_runtime import AutonomousRuntime
from agentflow.global_config import GlobalConfig, RoleModelConfig
from agentflow.review.egm import (StructuredGoldfishInvoker, build_goldfish_packet,
                                  to_code_review_response)


def _config(*, enabled=True):
    return GlobalConfig(adversarial_enabled=enabled,
                        adversarial=RoleModelConfig(agent="claude-code"))


def _handoff():
    return {"ok": True, "files": ["docs/designs/cache.md", "src/cache.py"],
            "exports": ["Cache"], "decisions": ["Use bounded local cache"],
            "verified": ["Design and implementation references are included"],
            "next_notes": ["Review failure and eviction behavior"], "blocker": None}


def test_goldfish_review_uses_structured_handoff_fresh_packet_and_existing_dispatcher(tmp_path):
    runtime = AutonomousRuntime(tmp_path, "egm-run", config=_config())
    artifacts = {"docs/designs/cache.md": "# Cache\nEviction is unspecified.\n",
                 "src/cache.py": "class Cache:\n    pass\n"}
    packet = build_goldfish_packet(_handoff(), artifacts)
    seen = []

    def reviewer(selected, isolated_packet):
        seen.append((selected.agent, isolated_packet))
        assert isolated_packet["context_mode"] == "goldfish_artifact_only"
        assert "conversation_history" not in isolated_packet
        assert "full_transcript" not in isolated_packet
        assert set(isolated_packet["handoff"]) == {"files", "exports"}
        assert isolated_packet["sources"]["src/cache.py"]["text"] == artifacts["src/cache.py"]
        return {"schema_version": 1, "packet_sha256": isolated_packet["packet_sha256"],
                "state": "CHANGES_REQUIRED", "findings": [{
                    "id": "missing-eviction-policy", "path": "docs/designs/cache.md",
                    "line": 2, "severity": "high", "evidence": "Eviction is unspecified.",
                    "description": "The design does not define behavior when capacity is reached.",
                    "impact": "Capacity exhaustion has undefined behavior.",
                    "suggestion": "Specify the eviction policy and its acceptance criteria.",
                    "confidence": 0.96,
                    "resolution_condition": "The specification names an eviction policy and a capacity-bound acceptance check."}]}

    result = runtime.review_goldfish("cache-design-review", _handoff(), artifacts, reviewer)
    assert result.reviewer == "claude-code"
    assert result.report["state"] == "CHANGES_REQUIRED"
    assert result.report["findings"][0]["grounding"] == "artifact_line_verified"
    assert result.isolation_evidence["status"] == "unverified"
    assert len(seen) == 3
    assert [packet["review_stage"] for _, packet in seen] == ["requirements", "design", "implementation"]
    assert len(runtime.dispatcher.records) == 3
    # The operational review path carries each staged packet through ACP/ASD,
    # with the complete packet retained as a digest-bound shared-context value.
    egm_deltas = [item for item in runtime.context.get_deltas()
                  if item["key"].startswith("egm:cache-design-review")]
    assert len(egm_deltas) == 3
    assert all(item["value"]["context_mode"] == "goldfish_artifact_only"
               for item in egm_deltas)
    assert runtime.dispatcher.records[0].role == "adversarial"
    event = runtime.events.fetch_all("egm-run")[-1]
    assert event["event_type"] == "egm_goldfish_review_completed"
    assert event["payload"]["finding_count"] == 1
    assert event["payload"]["report"]["findings"][0]["resolution_condition"]
    assert event["payload"]["report"]["findings"][0]["review_sources"] == [
        "requirements", "design", "implementation"]


def test_goldfish_risk_classification_expands_stages_for_sensitive_paths():
    packet = build_goldfish_packet(
        {**_handoff(), "files": ["src/security/auth.py"]},
        {"src/security/auth.py": "def authorize():\n    return False\n"},
        task_id="authorization-review")
    assert packet["risk_classification"]["risk"] == "high"
    assert packet["risk_classification"]["source"] == "deterministic_rule"
    assert packet["risk_classification"]["stages"] == [
        "requirements", "design", "implementation", "security", "validation"]


def test_egm_context_is_role_scoped_minimal_authorized_and_falls_back(tmp_path):
    from agentflow.capability_router import CapabilityRouter
    from agentflow.ccg_integration import CodeGraphService

    project = tmp_path / "egm-context"
    project.mkdir()
    (project / "architecture.py").write_text(
        "def architecture_boundary():\n    return True\n", encoding="utf-8")
    graph = CodeGraphService(project)
    graph.index()
    router = CapabilityRouter.discover([], additional_capabilities=graph.capabilities())
    config = GlobalConfig(
        orchestrator=RoleModelConfig(agent="antigravity"),
        worker_default=RoleModelConfig(agent="codex"),
        adversarial_enabled=True, adversarial=RoleModelConfig(agent="claude-code"))
    runtime = AutonomousRuntime(
        project, "egm-context-run", config=config, code_graph=graph,
        capability_router=router, authorized_scope=("agentflow:ccg:search",),
        capability_authorization=lambda _task, _agent, cap: cap == "agentflow:ccg:search")
    task = {"title": "architecture_boundary", "private_interpretation": "do-not-forward"}
    context = runtime.retrieve_egm_context("goldfish", "review-architecture", task,
                                          operation="search")
    assert context["role"] == "goldfish"
    assert context["operation"] == "search"
    assert "private_interpretation" not in str(context)
    request = next(event for event in runtime.poll_events()
                   if event["event_type"] == "capability_request")
    assert request["payload"]["agent"] == "claude-code"
    assert request["payload"]["capability_id"] == "agentflow:ccg:search"
    denied = runtime.retrieve_egm_context("goldfish", "review-denied", task,
                                          operation="impact")
    assert denied is None
    unavailable = AutonomousRuntime(project, "egm-no-ccg", config=config)
    assert unavailable.retrieve_egm_context("elephant", "spec", task) is None
    elephant = runtime.retrieve_egm_context("elephant", "spec", task, operation="search")
    assert elephant["role"] == "elephant"
    elephant_request = [event for event in runtime.poll_events()
                        if event["event_type"] == "capability_request"][-1]
    assert elephant_request["payload"]["agent"] == "antigravity"


def test_egm_packet_acp_asd_roundtrip_and_full_fallback(tmp_path):
    from agentflow.review.egm import decode_egm_packet, encode_egm_packet
    from agentflow.semantic_dictionary import SemanticDictionaryRegistry
    from agentflow.shared_context import SharedContextRegistry

    project = tmp_path / "egm-acp"
    project.mkdir()
    database = project / ".agentflow" / "state.sqlite3"
    context = SharedContextRegistry(database, "project-egm", "run-egm")
    dictionaries = SemanticDictionaryRegistry(database)
    dictionaries.update("project", {"cache": "cache design"}, scope_id="project-egm")
    packet = build_goldfish_packet(
        _handoff(), {"docs/designs/cache.md": "# Cache\ncache design\n",
                     "src/cache.py": "class Cache:\n    pass\n"})
    dictionaries.update("project", {"digest": packet["packet_sha256"]},
                        scope_id="project-egm")
    encoded = encode_egm_packet(packet, context_registry=context, dictionaries=dictionaries,
                                task_id="review-cache", operation_id="op-review",
                                authorization_ref="apl:grant")
    restored, fallback = decode_egm_packet(encoded, context_registry=context,
                                           dictionaries=dictionaries)
    assert restored == packet
    assert encoded.compacted
    assert not fallback
    unavailable = SemanticDictionaryRegistry(project / "other.sqlite3")
    restored, fallback = decode_egm_packet(encoded, context_registry=context,
                                           dictionaries=unavailable)
    assert restored == packet
    assert fallback


def test_operational_goldfish_review_uses_full_acp_fallback_when_asd_is_unavailable(tmp_path):
    runtime = AutonomousRuntime(tmp_path, "egm-acp-fallback", config=_config())
    # A missing semantic dictionary is a normal full-envelope path; the role
    # still receives the exact packet and must not receive private history.
    artifacts = {"docs/designs/cache.md": "# Cache\n",
                 "src/cache.py": "class Cache:\n    pass\n"}
    packets = []

    def reviewer(_selected, packet):
        packets.append(packet)
        return {"schema_version": 1, "packet_sha256": packet["packet_sha256"],
                "state": "APPROVED", "findings": []}

    result = runtime.review_goldfish("fallback-review", _handoff(), artifacts, reviewer)
    assert result.report["state"] == "APPROVED"
    assert len(packets) == len(packets[0]["risk_classification"]["stages"])
    assert all(packet["sources"] == packets[0]["sources"] for packet in packets)


def test_goldfish_fanout_uses_distinct_invokers_and_persists_synthesis(tmp_path):
    runtime = AutonomousRuntime(tmp_path, "egm-fanout", config=_config())
    created = []

    class Client:
        def __init__(self, number):
            self.last_session_evidence = {
                "status": "verified_local_controls", "mechanism": "codex_exec_ephemeral",
                "session_identity_sha256": "sha256:" + format(number, "064x"), "resume_used": False,
            }

        def invoke_structured(self, prompt, task):
            review_packet = json.loads(prompt.split("\n", 1)[1])
            return {"schema_version": 1, "packet_sha256": review_packet["packet_sha256"],
                    "state": "APPROVED", "findings": []}

    def factory(_selected):
        client = Client(len(created) + 1)
        created.append(client)
        return client

    result = runtime.review_goldfish_fanout(
        "two-reviewers", _handoff(),
        {"docs/designs/cache.md": "# Cache\n", "src/cache.py": "class Cache:\n    pass\n"},
        (StructuredGoldfishInvoker(factory), StructuredGoldfishInvoker(factory)))
    assert result.report["state"] == "APPROVED"
    assert len(created) == 2 and len(runtime.dispatcher.records) == 2
    assert result.isolation_evidence["status"] == "verified_local_controls"
    final_event = runtime.events.fetch_all("egm-fanout")[-1]
    assert final_event["payload"]["reviewers"] == ["reviewer-1", "reviewer-2"]
    assert final_event["payload"]["report"] == result.report


def test_goldfish_findings_adapt_to_git_review_resolution_contract():
    packet = build_goldfish_packet(_handoff(), {
        "docs/designs/cache.md": "# Cache\nEviction is unspecified.\n",
        "src/cache.py": "class Cache:\n    pass\n"})
    report = {"schema_version": 1, "packet_sha256": packet["packet_sha256"],
              "state": "CHANGES_REQUIRED", "findings": [{
                  "id": "eviction", "path": "docs/designs/cache.md", "line": 2,
                  "severity": "high", "evidence": "Eviction is unspecified.",
                  "description": "The design leaves eviction behavior undefined.",
                  "impact": "Capacity exhaustion has no defined outcome.",
                  "suggestion": "Specify an eviction strategy.", "confidence": 0.95,
                  "resolution_condition": "Acceptance criteria define behavior at capacity."}, {
                  "id": "unsafe-cache", "path": "src/cache.py", "line": 1,
                  "severity": "critical", "evidence": "class Cache:",
                  "description": "Cache implementation has no authorization boundary.",
                  "impact": "Sensitive entries could be exposed.",
                  "suggestion": "Enforce the caller scope.", "confidence": 0.91,
                  "resolution_condition": "A test proves cross-scope reads are rejected."}]}
    from agentflow.review.contracts import validate_review
    converted = to_code_review_response(report, packet)
    adapted = validate_review(converted, {"context": packet["sources"],
                                         "changes": [{"path": path} for path in packet["sources"]]})
    finding = next(item for item in adapted["findings"] if item["reported_id"] == "eviction")
    assert finding["grounding"] == "source_anchor_verified"
    assert finding["resolution_condition"] == "Acceptance criteria define behavior at capacity."
    assert adapted["state"] == "CORRECTIONS_REQUIRED"
    assert [item["reported_id"] for item in adapted["findings"]] == ["unsafe-cache", "eviction"]


def test_git_review_adapter_sends_only_changed_artifacts_to_goldfish(tmp_path):
    from agentflow.review.egm import GoldfishGitReviewClient

    runtime = AutonomousRuntime(tmp_path, "egm-delta-only", config=_config())
    seen = []

    class Client:
        last_session_evidence = {"status": "unverified", "reason": "test"}

        def invoke_structured(self, prompt, task):
            packet = json.loads(prompt.split("\n", 1)[1])
            seen.append(packet)
            return {"schema_version": 1, "packet_sha256": packet["packet_sha256"],
                    "state": "APPROVED", "findings": []}

    review_packet = {
        "task": {"id": "focused-task"},
        "changes": [{"path": "src/changed.py", "after": {"text": "changed = True\n"},
                      "diff": "@@ -1 +1 @@\n-old = True\n+changed = True",
                      "surface": "working", "attribution": "executor_candidate"}],
        "context": {"src/changed.py": {"text": "changed = True\n"},
                    "src/related.py": {"text": "unrelated = True\n"}},
    }
    client = GoldfishGitReviewClient(Client(), runtime.dispatcher)
    compact_prompt = client.build_review_prompt(review_packet, "Review request\n")
    response = client.invoke_structured(compact_prompt, "goldfish-review")
    assert response["state"] == "APPROVED"
    assert len(seen) == 1
    assert set(seen[0]["sources"]) == {"src/changed.py"}
    assert "unrelated" not in json.dumps(seen[0])
    assert seen[0]["context"]["git_delta"] == [{
        "path": "src/changed.py", "diff": "@@ -1 +1 @@\n-old = True\n+changed = True",
        "surface": "working", "attribution": "executor_candidate"}]
    assert "src/related.py" not in compact_prompt


def test_goldfish_handoff_fails_closed_on_missing_or_unsafe_artifacts():
    with pytest.raises(ValueError, match="egm_handoff_artifact_missing"):
        build_goldfish_packet(_handoff(), {})
    unsafe = {**_handoff(), "files": ["../secret.txt"]}
    with pytest.raises(ValueError, match="egm_handoff_artifact_paths_invalid"):
        build_goldfish_packet(unsafe, {"../secret.txt": "secret"})


def test_goldfish_rejects_unstructured_conversation_context_and_tampered_packet(tmp_path):
    from agentflow.review.egm import GoldfishReview

    runtime = AutonomousRuntime(tmp_path, "egm-tamper", config=_config())
    packet = build_goldfish_packet(_handoff(), {"docs/designs/cache.md": "# Design\n",
                                               "src/cache.py": "class Cache:\n    pass\n"})
    packet["conversation_history"] = "must never reach reviewer"
    body = {key: value for key, value in packet.items() if key != "packet_sha256"}
    packet["packet_sha256"] = hashlib.sha256(json.dumps(
        body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
    with pytest.raises(ValueError, match="egm_goldfish_packet_schema_invalid"):
        GoldfishReview(runtime.dispatcher, runtime.events, runtime.run_id).review(
            "bad-packet", packet,
            lambda selected, value: pytest.fail("review should not dispatch"))


def test_goldfish_rejects_uninformative_substring_as_evidence(tmp_path):
    runtime = AutonomousRuntime(tmp_path, "egm-grounding", config=_config())
    artifacts = {"docs/designs/cache.md": "# Cache\nEviction is unspecified.\n",
                 "src/cache.py": "class Cache:\n    pass\n"}

    def reviewer(selected, packet):
        return {"schema_version": 1, "packet_sha256": packet["packet_sha256"],
                "state": "CHANGES_REQUIRED", "findings": [{
                    "id": "vague", "path": "docs/designs/cache.md", "line": 2,
                    "severity": "medium", "evidence": "unspecified",
                    "description": "Vague evidence", "impact": "Review cannot be grounded.",
                    "suggestion": "Cite the exact line.", "confidence": 0.9,
                    "resolution_condition": "Evidence equals the exact source line."}]}

    with pytest.raises(ValueError, match="egm_goldfish_finding_not_grounded"):
        runtime.review_goldfish("vague-evidence", _handoff(), artifacts, reviewer)


def test_goldfish_dispatch_requires_existing_adversarial_configuration(tmp_path):
    runtime = AutonomousRuntime(tmp_path, "egm-disabled", config=_config(enabled=False))
    with pytest.raises(RuntimeError, match="egm_independent_adversarial_reviewer_required"):
        runtime.review_goldfish("disabled", _handoff(), {
            "docs/designs/cache.md": "# Design\n", "src/cache.py": "class Cache:\n    pass\n"},
            lambda selected, packet: {})


def test_goldfish_requires_independent_reviewer_configuration(tmp_path):
    config = _config()
    config.adversarial_independent = False
    runtime = AutonomousRuntime(tmp_path, "egm-not-independent", config=config)
    with pytest.raises(RuntimeError, match="egm_independent_adversarial_reviewer_required"):
        runtime.review_goldfish("not-independent", _handoff(), {
            "docs/designs/cache.md": "# Design\n", "src/cache.py": "class Cache:\n    pass\n"},
            lambda selected, packet: {})


def test_private_executor_marker_is_absent_from_goldfish_channels_and_recovered_session(tmp_path):
    marker = "PRIVATE-ELEPHANT-HISTORY-7f92"
    runtime = AutonomousRuntime(tmp_path, "egm-private", config=_config())
    # These stores model private executor conversation, specialized memory, and
    # shared context persisted before a crash. None is a Goldfish input source.
    runtime.context.put_delta("executor_private_history", {"text": marker})
    runtime.context.put_delta("specialist:private", {"references": [{"text": marker}]})
    recovered = AutonomousRuntime(tmp_path, "egm-private", config=_config())
    handoff = _handoff()
    handoff["next_notes"] = ["Review eviction behavior"]
    packet_seen = []

    def reviewer(selected, packet):
        packet_seen.append(packet)
        wire = json.dumps(packet, sort_keys=True)
        assert marker not in wire
        return {"schema_version": 1, "packet_sha256": packet["packet_sha256"],
                "state": "APPROVED", "findings": []}

    recovered.review_goldfish("cache-private-marker", handoff,
                              {"docs/designs/cache.md": "# Cache\n",
                               "src/cache.py": "class Cache:\n    pass\n"}, reviewer)
    assert len(packet_seen) == 3
    assert marker in json.dumps(recovered.context.get_deltas(), sort_keys=True)
    assert marker not in json.dumps(handoff, sort_keys=True)


def test_structured_goldfish_invoker_uses_new_client_and_records_only_hashed_identity(tmp_path):
    runtime = AutonomousRuntime(tmp_path, "egm-session-audit", config=_config())
    created = []

    class Client:
        def __init__(self, number):
            self.number = number
            self.last_session_evidence = {
                "status": "verified_local_controls", "mechanism": "codex_exec_ephemeral",
                "session_identity_sha256": "sha256:" + str(number).zfill(64),
                "resume_used": False, "scope": "CLI invocation only",
                "sensitive_raw_session_id": "must-not-be-recorded",
            }

        def invoke_structured(self, prompt, task):
            assert "PRIVATE" not in prompt
            assert task == "goldfish-review"
            review_packet = json.loads(prompt.split("\n", 1)[1])
            return {"schema_version": 1, "packet_sha256": review_packet["packet_sha256"],
                    "state": "APPROVED", "findings": []}

    def factory(_selected):
        client = Client(len(created) + 1)
        created.append(client)
        return client

    invoker = StructuredGoldfishInvoker(factory)
    artifacts = {"docs/designs/cache.md": "# Cache\n", "src/cache.py": "class Cache:\n    pass\n"}
    packet = build_goldfish_packet(_handoff(), artifacts)
    first = runtime.review_goldfish("review-one", _handoff(), artifacts, invoker)
    second = runtime.review_goldfish("review-two", _handoff(), artifacts, invoker)
    assert len(created) == 6 and len({id(client) for client in created}) == 6
    assert first.isolation_evidence["status"] == "verified_local_controls"
    assert set(first.isolation_evidence["session_identity_sha256s"]).isdisjoint(
        second.isolation_evidence["session_identity_sha256s"])
    serialized_events = json.dumps(runtime.events.fetch_all("egm-session-audit"), sort_keys=True)
    assert "must-not-be-recorded" not in serialized_events


def test_structured_goldfish_invoker_normalizes_provider_enum_casing():
    prompts = []

    class Client:
        last_session_evidence = {"status": "unverified", "reason": "test"}

        def invoke_structured(self, prompt, task):
            prompts.append(prompt)
            assert task == "goldfish-review"
            review_packet = json.loads(prompt.split("\n", 1)[1])
            return {"schema_version": 1, "packet_sha256": review_packet["packet_sha256"],
                    "state": "changes_required", "findings": [{"raw": "unchanged"}]}

    packet = build_goldfish_packet(_handoff(), {
        "docs/designs/cache.md": "# Cache\n", "src/cache.py": "VALUE = 1\n"})
    report = StructuredGoldfishInvoker(lambda _selected: Client())(None, packet)
    assert report["state"] == "CHANGES_REQUIRED"
    assert report["findings"] == [{"raw": "unchanged"}]
    assert "Return raw JSON only" in prompts[0]
    assert "APPROVED, CHANGES_REQUIRED, or INCOMPLETE" in prompts[0]
    assert "Do not return BLOCKED" in prompts[0]
    assert "exactly one complete source line" in prompts[0]
