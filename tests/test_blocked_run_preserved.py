from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_prior_gateway_run_remains_documented_as_blocked_without_retry():
    checkpoint = (ROOT / "docs/autonomous-platform-progress.md").read_text(encoding="utf-8")
    specification = (ROOT / "docs/requirements/gateway.md").read_text(encoding="utf-8")
    retry_receipt = (
        ROOT / "docs/evidence/model-gateway-agentflow-dogfood-retry-2026-11-30.log"
    ).read_text(encoding="utf-8")

    run_id = "apl-run-090df61f44284f29975bddb8abdc73b0"
    assert run_id in checkpoint
    assert "permanece bloqueado" in checkpoint
    assert "não foi retomado" in checkpoint
    assert run_id in retry_receipt
    assert '"dispatch_started": false' in retry_receipt
    assert "Run bloqueado preservado" in specification

