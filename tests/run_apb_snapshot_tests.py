"""Run APB focused tests against the candidate source snapshot."""
from pathlib import Path
import importlib.util
import sys

import agentflow
import pytest


def main() -> int:
    snapshot_package = (Path(__file__).resolve().parents[1] / "src" / "agentflow").resolve()
    candidate_module = snapshot_package / "direct_planning.py"
    if not candidate_module.is_file():
        raise SystemExit(f"candidate module is missing: {candidate_module}")
    agentflow.__path__.insert(0, str(snapshot_package))
    # Bind the candidate explicitly so a previously imported/installed module
    # cannot satisfy the tests by accident.
    module_name = "agentflow.direct_planning"
    spec = importlib.util.spec_from_file_location(module_name, candidate_module)
    if spec is None or spec.loader is None:
        raise SystemExit("could not create candidate direct_planning module spec")
    direct_planning = importlib.util.module_from_spec(spec)
    sys.modules[module_name] = direct_planning
    spec.loader.exec_module(direct_planning)
    if Path(direct_planning.__file__).resolve() != candidate_module:
        raise SystemExit("direct_planning did not load from the candidate snapshot")
    tests = Path(__file__).resolve().parent
    return int(pytest.main([str(tests / "test_direct_planning.py"),
                            str(tests / "test_init_plan_start.py")]))


if __name__ == "__main__":
    raise SystemExit(main())
