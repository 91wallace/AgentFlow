"""Run focused pytest checks against a partial, isolated APL snapshot."""

from __future__ import annotations

import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    if not args:
        raise SystemExit("usage: agentflow_snapshot_pytest.py SNAPSHOT [pytest arguments...]")
    snapshot = Path(args.pop(0)).resolve(strict=True)
    source = snapshot / "src"
    if not (source / "agentflow" / "__init__.py").is_file():
        raise SystemExit("snapshot AgentFlow package is missing")
    sys.path.insert(0, str(source))
    import agentflow

    snapshot_package = (source / "agentflow").resolve()
    for entry in tuple(sys.path[1:]):
        if not entry:
            continue
        dependency_package = (Path(entry) / "agentflow").resolve()
        if (dependency_package != snapshot_package and dependency_package.is_dir()
                and (dependency_package / "cli.py").is_file()):
            # The objective snapshot includes only authorized files. Keep the
            # changed module in the snapshot, and resolve unchanged package
            # dependencies from the editable checkout without granting writes.
            agentflow.__path__.append(str(dependency_package))
    import pytest

    return int(pytest.main(["--rootdir", str(snapshot), *args]))


if __name__ == "__main__":
    raise SystemExit(main())
