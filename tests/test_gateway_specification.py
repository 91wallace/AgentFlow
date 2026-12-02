from pathlib import Path


ROOT = Path(__file__).parents[1]


def test_gateway_specification_is_traceable_and_keeps_first_slice_boundaries():
    spec = (ROOT / "docs/requirements/gateway.md").read_text(encoding="utf-8")
    index = (ROOT / "docs/requirements/index.md").read_text(encoding="utf-8")
    plan = (ROOT / "docs/implementation-plan.md").read_text(encoding="utf-8")

    for criterion in ("AF-GW-01." + str(i) for i in range(1, 10)):
        assert criterion in spec
    assert "| AF-GW-01 |" in index
    assert "[Gateway](gateway.md)" in index
    assert "Executor Nativo" in plan
    assert "tokenizador PT-BR" in plan
    assert "`artifact_check`" in plan
    assert "VERIFIED localmente para contratos, provider HTTP inicial e" in spec
    assert "integração global opt-in" in spec
    assert "não executa inferência real nem homologa provider" in spec
    assert "tests/test_inference_gateway.py" in spec
    assert "## AF-GW-02 — acesso universal a modelos (aprovado; IN_PROGRESS)" in spec
    assert "CLI Provider" in spec and "Local Runtime Provider" in spec
    assert "AF-GW-02" in index and "IN_PROGRESS" in index
    assert "AF-ACA-01" in index and "PLANNED" in index
    assert "Adaptive Context Architecture" in (ROOT / "docs/requirements/communication.md").read_text(encoding="utf-8")


def test_gateway_specification_declares_security_and_extension_contracts():
    spec = (ROOT / "docs/requirements/gateway.md").read_text(encoding="utf-8")
    assert "Tool calls" in spec
    assert "ACR" in spec and "APL" in spec
    assert "Extensão" in spec
    assert "Streaming" in spec
    assert "Usage" in spec
    assert "timeout" in spec.lower()
    assert "sem execução" in spec
    assert "bypass ACR/APL" in spec
