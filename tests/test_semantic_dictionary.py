from __future__ import annotations

import sqlite3

import pytest

from agentflow.compact_protocol import (ACPMessage, decode_with_asd, encode_with_asd)
from agentflow.semantic_dictionary import SemanticDictionaryRegistry
from agentflow.shared_context import SharedContextRegistry


def test_asd_scope_inheritance_conflict_and_version_recovery(tmp_path):
    database = tmp_path / "state.sqlite3"
    registry = SemanticDictionaryRegistry(database)
    global_v1 = registry.update("global", {"ctx": "shared context"})
    project_v1 = registry.update("project", {"graph": "code graph"},
                                 scope_id="project-a", parent_scope="global")
    assert registry.resolve("project", "ctx", scope_id="project-a") == "shared context"
    assert registry.resolve("project", "graph", scope_id="project-a",
                            expected_digest=project_v1.digest) == "code graph"
    assert registry.resolve("project", "graph", scope_id="project-a",
                            expected_digest=global_v1.digest) is None
    with pytest.raises(ValueError, match="asd_term_conflict"):
        registry.update("project", {"ctx": "other"}, scope_id="project-a",
                        parent_scope="global")
    project_v2 = registry.update("project", {"ctx": "conversation context"},
                                 scope_id="project-a", parent_scope="global", overrides=("ctx",))
    assert project_v2.version == 2
    assert project_v2.digest != project_v1.digest

    recovered = SemanticDictionaryRegistry(database)
    assert recovered.active("project", "project-a") == project_v2
    assert recovered.get("project", project_v1.digest, "project-a") == project_v1
    assert recovered.resolve("project", "graph", scope_id="project-a",
                             expected_digest=project_v1.digest) == "code graph"


def test_asd_integrity_failure_detects_database_corruption(tmp_path):
    database = tmp_path / "state.sqlite3"
    registry = SemanticDictionaryRegistry(database)
    version = registry.update("run", {"ev": "evidence"}, scope_id="run-1")
    with sqlite3.connect(database) as db:
        db.execute("DROP TRIGGER asd_dictionary_versions_no_update")
        db.execute("UPDATE asd_dictionary_versions SET terms_json='{}' WHERE digest=?", (version.digest,))
    with pytest.raises(ValueError, match="asd_dictionary_integrity_failure"):
        SemanticDictionaryRegistry(database).active("run", "run-1")


def test_asd_unknown_term_or_digest_returns_fallback_signal(tmp_path):
    registry = SemanticDictionaryRegistry(tmp_path / "state.sqlite3")
    registry.update("run", {"ev": "evidence"}, scope_id="run-1")
    assert registry.resolve("run", "unknown", scope_id="run-1") is None
    assert registry.resolve("run", "ev", scope_id="run-1", expected_digest="sha256:stale") is None


def test_asd_integrates_with_acp_v1_and_falls_back_completely(tmp_path):
    database = tmp_path / "state.sqlite3"
    dictionaries = SemanticDictionaryRegistry(database)
    dictionary = dictionaries.update("project", {"ctx": "shared context"}, scope_id="project-a")
    shared = SharedContextRegistry(database, "project-a", "run-a")
    message = ACPMessage(1, "task", "run-a", "task-a", "op-a", "apl:grant",
                         ("evidence-a",), (), {"instruction": "shared context", "literal": 7})
    encoded = encode_with_asd(message, dictionaries=dictionaries, context_registry=shared,
                              scope="project", scope_id="project-a",
                              semantic_fields=(("instruction",),))
    assert encoded.compacted and encoded.semantic_digest == dictionary.digest
    recovered_registry = SemanticDictionaryRegistry(database)
    recovered_context = SharedContextRegistry(database, "project-a", "run-a")
    decoded, used_fallback = decode_with_asd(encoded, dictionaries=recovered_registry,
                                             context_registry=recovered_context)
    assert not used_fallback and decoded == message

    missing_registry = SemanticDictionaryRegistry(tmp_path / "other.sqlite3")
    fallback, used_fallback = decode_with_asd(encoded, dictionaries=missing_registry,
                                               context_registry=recovered_context)
    assert used_fallback and fallback == message


def test_asd_unknown_source_term_sends_complete_acp_message(tmp_path):
    database = tmp_path / "state.sqlite3"
    dictionaries = SemanticDictionaryRegistry(database)
    dictionaries.update("project", {"ctx": "known phrase"}, scope_id="project-a")
    shared = SharedContextRegistry(database, "project-a", "run-a")
    message = ACPMessage(1, "task", "run-a", "task-a", "op-a", "grant", (), (),
                         {"instruction": "unknown phrase"})
    encoded = encode_with_asd(message, dictionaries=dictionaries, context_registry=shared,
                              scope="project", scope_id="project-a",
                              semantic_fields=(("instruction",),))
    assert not encoded.compacted
    assert encoded.primary == encoded.full_fallback
    decoded, used_fallback = decode_with_asd(encoded, dictionaries=dictionaries,
                                             context_registry=shared)
    assert used_fallback and decoded == message
