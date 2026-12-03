"""Focused tests for Adaptive Test Intelligence (ATI)."""

from pathlib import Path

from agentflow.validation.ati import AdaptiveTestIntelligence, _scope_digest


def test_ati_selects_impacted_tests_and_widens_conservatively(tmp_path: Path):
    ati = AdaptiveTestIntelligence(tmp_path / "state.sqlite3")
    candidates = ["tests/test_greet.py", "tests/test_auth.py", "tests/test_cache.py"]

    assert ati.select_tests(["src/greet.py"], candidates) == ["tests/test_greet.py"]
    # Shared config change widens conservatively to all tests
    assert ati.select_tests(["pyproject.toml"], candidates) == sorted(candidates)
    # Explicit uncertainty widens conservatively
    assert ati.select_tests(["src/greet.py"], candidates, uncertain=True) == sorted(candidates)


def test_ati_reuses_valid_cached_result_and_invalidates_on_file_change(tmp_path: Path):
    ws = tmp_path / "ws"
    ws.mkdir()
    src = ws / "greet.py"
    src.write_text("def greet(): return 'hi'\n", encoding="utf-8")

    ati = AdaptiveTestIntelligence(tmp_path / "state.sqlite3")
    d1 = _scope_digest(["greet.py"], ws)
    ati.record_result(d1, "tests/test_greet.py", "passed", 0)
    assert ati.valid_cached_result(d1, "tests/test_greet.py") is not None

    # Modify file -> scope digest changes -> invalidated
    src.write_text("def greet(): return 'hello'\n", encoding="utf-8")
    d2 = _scope_digest(["greet.py"], ws)
    assert d2 != d1
    assert ati.valid_cached_result(d2, "tests/test_greet.py") is None


def test_ati_selects_transitive_dependents_and_widens_without_complete_graph(tmp_path: Path):
    ati = AdaptiveTestIntelligence(tmp_path / "state.sqlite3")
    candidates = ["tests/test_api.py", "tests/test_ui.py", "tests/test_other.py"]
    graph = {
        "src/api.py": ["src/model.py"],
        "tests/test_api.py": ["src/api.py"],
        "tests/test_ui.py": ["src/ui.py"],
        "tests/test_other.py": ["src/unrelated.py"],
    }
    # Change to model reaches api.py and its test through reverse dependency edges.
    assert ati.select_tests(["src/model.py"], candidates, dependencies=graph) == [
        "tests/test_api.py"]
    # An uncertain graph must include every candidate.
    assert ati.select_tests(["src/model.py"], candidates, uncertain=True,
                            dependencies=graph) == sorted(candidates)
    # No confirmed dependency path also widens instead of returning an empty set.
    assert ati.select_tests(["src/new_module.py"], candidates, dependencies=graph) == sorted(candidates)


def test_ati_evidence_is_bound_to_source_test_and_provenance(tmp_path: Path):
    ati = AdaptiveTestIntelligence(tmp_path / "state.sqlite3")
    root = tmp_path / "workspace"
    root.mkdir()
    source = root / "src.py"
    test = root / "test_src.py"
    source.write_text("value = 1\n", encoding="utf-8")
    test.write_text("assert True\n", encoding="utf-8")
    source_v1 = _scope_digest(["src.py"], root)
    test_v1 = _scope_digest(["test_src.py"], root)
    ati.record_result("sha256:snapshot-1", "tests/test_src.py", "passed", 0,
                      source_digest=source_v1, test_digest=test_v1,
                      provenance={"command": "pytest tests/test_src.py", "version": "9.2"})
    cached = ati.valid_cached_result("sha256:snapshot-1", "tests/test_src.py",
                                     source_digest=source_v1, test_digest=test_v1)
    assert cached is not None
    assert cached["provenance"] == {"command": "pytest tests/test_src.py", "version": "9.2"}
    source.write_text("value = 2\n", encoding="utf-8")
    source_v2 = _scope_digest(["src.py"], root)
    assert source_v2 != source_v1
    assert ati.valid_cached_result("sha256:snapshot-2", "tests/test_src.py",
                                   source_digest=source_v2, test_digest=test_v1) is None
    assert len(ati.invalidated_evidence("tests/test_src.py", source_digest=source_v2,
                                        test_digest=test_v1)) == 1
