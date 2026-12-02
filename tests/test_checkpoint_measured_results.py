from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_gateway_state_and_canonical_checkpoint_record_measured_results():
    index = (ROOT / "docs/requirements/index.md").read_text(encoding="utf-8")
    specification = (ROOT / "docs/requirements/gateway.md").read_text(encoding="utf-8")
    checkpoint = (ROOT / "docs/autonomous-platform-progress.md").read_text(encoding="utf-8")

    assert "| AF-GW-01 |" in index
    assert "tests/test_blocked_run_preserved.py" in index
    assert "tests/test_checkpoint_measured_results.py" in index
    assert "2 passed" in specification
    assert "2 passed" in checkpoint
    assert "token" in specification.casefold()
    assert "Limitações:" in specification
    assert "11 passed" in checkpoint
    assert "23 passed" in checkpoint
    assert "Run bloqueado preservado" in checkpoint
