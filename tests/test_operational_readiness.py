"""Focused tests for OperationalReadinessStore, TTL, invalidation, and cli-default scoping."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from agentflow.agents.readiness import (
    OperationalReadinessRecord,
    OperationalReadinessStore,
    normalize_model_id,
    probe_operational_readiness,
)


def test_readiness_ttl_and_invalidation(tmp_path: Path):
    db_path = tmp_path / "state.sqlite3"
    store = OperationalReadinessStore(db_path)
    now = datetime(2026, 12, 1, 15, 0, 0, tzinfo=timezone.utc)
    store.record(
        OperationalReadinessRecord(
            adapter_id="antigravity",
            adapter_version="1.5.21",
            provider_id="google-antigravity",
            requested_model="gemini-4-hydrogen-low",
            effective_model="gemini-4-hydrogen-low",
            profile_digest="sha256:p1",
            execution_mode="inference_only",
            observed_at=now.isoformat(),
            ttl_seconds=300,
            status="ready",
            receipt_ref="sha256:" + "a" * 64,
        )
    )
    assert store.latest_valid("antigravity", "1.5.21", "google-antigravity", "gemini-4-hydrogen-low", "sha256:p1", now=now + timedelta(seconds=100)) is not None
    # Expired after 301s
    assert store.latest_valid("antigravity", "1.5.21", "google-antigravity", "gemini-4-hydrogen-low", "sha256:p1", now=now + timedelta(seconds=301)) is None
    # Version or profile mismatch invalidated
    assert store.latest_valid("antigravity", "1.5.22", "google-antigravity", "gemini-4-hydrogen-low", "sha256:p1", now=now) is None
    assert store.latest_valid("antigravity", "1.5.21", "google-antigravity", "gemini-4-hydrogen-low", "sha256:p2", now=now) is None
    # Explicit invalidation (e.g. rate_limited)
    store.invalidate("antigravity", "google-antigravity", reason="rate_limited")
    assert store.latest_valid("antigravity", "1.5.21", "google-antigravity", "gemini-4-hydrogen-low", "sha256:p1", now=now) is None


def test_cli_default_normalization_and_scoping(tmp_path: Path):
    assert normalize_model_id("native-default") == "cli-default"
    assert normalize_model_id("") == "cli-default"
    assert normalize_model_id(None) == "cli-default"

    db_path = tmp_path / "state.sqlite3"
    store = OperationalReadinessStore(db_path)
    now = datetime.now(timezone.utc)
    store.record(
        OperationalReadinessRecord(
            adapter_id="codex",
            adapter_version="0.172.0",
            provider_id="openai",
            requested_model="native-default",
            effective_model="cli-default",
            profile_digest="",
            execution_mode="inference_only",
            observed_at=now.isoformat(),
            ttl_seconds=300,
            status="ready",
            receipt_ref="sha256:" + "b" * 64,
        )
    )
    assert store.latest_valid("codex", "0.172.0", "openai", "cli-default", "", now=now) is not None
    # cli-default does NOT prove other models
    assert store.latest_valid("codex", "0.172.0", "openai", "gpt-5", "", now=now) is None


def test_probe_operational_readiness_records_controlled_inference(tmp_path: Path):
    db_path = tmp_path / "state.sqlite3"
    store = OperationalReadinessStore(db_path)

    class FakeAdapter:
        adapter_id = "antigravity"

        def prepare(self, req):
            return SimpleNamespace(request=req)

    class FakeRuntime:
        def run(self, spec, op_id, policy, on_id, cancel):
            return SimpleNamespace(status="process_succeeded")

    rec = probe_operational_readiness(
        FakeAdapter(),
        FakeRuntime(),
        store,
        adapter_version="1.5.21",
        provider_id="google-antigravity",
        requested_model="gemini-4-hydrogen-low",
    )
    assert rec is not None
    assert rec.status == "ready"
    assert rec.demonstrated_capabilities == ("inference_only",)
    assert store.latest_valid("antigravity", "1.5.21", "google-antigravity", "gemini-4-hydrogen-low") is not None


def test_probe_operational_readiness_with_local_runtime_directory_records_failed_status(tmp_path: Path):
    from agentflow.runtime.local import LocalRuntime

    db_path = tmp_path / "state.sqlite3"
    store = OperationalReadinessStore(db_path)
    runtime = LocalRuntime(tmp_path / "runs")

    class FailingRuntime:
        def run(self, spec, op_id, policy, on_id, cancel):
            return SimpleNamespace(status="process_failed")

    class MinimalAdapter:
        adapter_id = "antigravity"

        def prepare(self, req):
            return SimpleNamespace(request=req)

    rec = probe_operational_readiness(
        MinimalAdapter(),
        FailingRuntime(),
        store,
        adapter_version="1.5.21",
        provider_id="google-antigravity",
        requested_model="gemini-4-hydrogen-low",
        timeout_seconds=10,
    )
    assert rec is None
    assert store.latest_valid("antigravity", "1.5.21", "google-antigravity", "gemini-4-hydrogen-low") is None
