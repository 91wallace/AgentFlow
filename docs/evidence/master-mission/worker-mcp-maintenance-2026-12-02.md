# Worker / MCP Maintenance Evidence Receipt (2026-12-02)

## Scope

Managed maintenance verification receipt for:
1. Nested-Git-repository snapshot failure and opaque-path fail-closed fix.
2. `KeyboardInterrupt` recovery fix.
3. Focused regression test results.
4. Current provider homologation limits.

## 1. Nested-Git-Repository Snapshot Failure & Opaque-Path Fail-Closed Fix

- **Failure mode**: `git ls-files --others --exclude-standard -z` can report an untracked nested Git repository directory. Attempting to snapshot it as a regular file in `GitChangeTracker._capture()` fails because it is a directory with its own `.git` metadata rather than a tracked or untracked file.
- **Fix (`src/agentflow/git/change_tracker.py`)**:
  - `GitChangeTracker._capture()` inspects untracked entries; directories containing `.git` (directory or file) are recorded in `opaque_repositories` (sorted) and excluded from `files`, while untracked directories without `.git` fail closed with `GitConflict("review_untracked_directory_not_repository")`.
  - `GitChangeTracker.check_scope()` raises `GitConflict("review_nested_repository_in_task_scope")` if any non-`network:`/`task:` scope item overlaps with a nested repository path.
  - `GitChangeTracker.changes()` fails closed with `GitConflict("review_nested_repository_inventory_changed")` if `opaque_repositories` changes between `before` and `after`, and `GitConflict("review_nested_repository_in_task_scope")` if any opaque repository overlaps with `scope`.

## 2. KeyboardInterrupt Recovery Fix

- **Fix (`src/agentflow/worker.py`)**: In managed worker command execution (`except BaseException as exc`), `KeyboardInterrupt` is classified as `state = "unknown"` (rather than `"failed"`) when updating `managed_worker_runs`, while `worker_commands` records `state='failed'` with `{"error": "KeyboardInterrupt"}`.
- **APL effect-unknown invariant (`src/agentflow/apl/authorized_execution.py` / `tests/test_apl_authorized_execution.py`)**: An interrupted execution marks the task `unknown` and the run `blocked` before releasing the run, preventing blind automatic retry on `resume()`.

## 3. Observed Focused Test Results

Executed with `.venv\Scripts\python.exe` (Python 3.13.17, pytest 9.2.0) after setting `PATHEXT` to include `.EXE` in the shell session:

```text
.venv\Scripts\python.exe -m pytest tests/test_git_change_tracker.py::test_untracked_nested_repository_is_opaque_and_blocks_overlapping_scope tests/test_apl_authorized_execution.py::test_operator_interrupt_marks_effect_unknown_before_releasing_run -v
```

- `tests/test_git_change_tracker.py::test_untracked_nested_repository_is_opaque_and_blocks_overlapping_scope`: **PASSED**
- `tests/test_apl_authorized_execution.py::test_operator_interrupt_marks_effect_unknown_before_releasing_run`: **PASSED**
- Summary: **2 passed in 3.40s**.

## 4. Current Provider Homologation Limits

- The focused regression tests above run against local temporary Git repositories and an in-process `InterruptedExecutor` (`SyntheticExecutor` subclass); they do not exercise live provider inference.
- Per `docs/evidence/gw02-direct-cli-smoke-2026-12-01.md` and `docs/evidence/gw02-gateway-cli-real-2026-12-01.md`, prior real CLI checks (`Codex 0.172.0` and `Antigravity 1.5.21`) were inference-only (read-only sandbox / plan mode, tools prohibited or refused, native default auth without explicit model selection or `OPENAI_API_KEY`).
- Autonomous tool dispatch, real provider quota exhaustion/failover (validated only with deterministic simulated signals), and OpenCode / Claude Code CLI homologation remain outside the scope of this receipt.
