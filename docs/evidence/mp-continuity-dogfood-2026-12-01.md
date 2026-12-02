# Evidência Operacional — Continuidade Multiprovedor e Reidratação (2026-12-01)

## 1. Run 1 — Transferência recusada conservadoramente (`dogfood-mp`)

- **Workspace descartável**: `scratch/dogfood-mp` (repositório Git inicializado + `agentflow init`).
- **Configuração global**: `scratch/dogfood-global.toml` (`[model_routing] enabled = true, max_attempts = 2, authorized_alternatives = [["google-antigravity", "gemini-4-hydrogen-low"]]`).
- **Falha simulada**: `AGENTFLOW_FAULT_INJECT=codex-planner-quota-once` (hook de simulação apenas para dogfood; marcador `fault-inject-codex-planner-quota.marker` gravado em `.agentflow/runs/`).
- **Descoberta real observada**:
  - `antigravity` 1.5.21 (`status=available`, 20 modelos listados, `authentication=unknown`, `limitations=["authentication_not_confirmed"]`).
  - `codex` 0.172.0 (`status=available`, `authentication=authenticated`, `model_listing=unsupported`).
- **Resultado observado**:
  - `request_id`: `855c25355140660ad594046ae1dd6e5d` em `.agentflow/state.sqlite3`.
  - Chamada `initial_plan` (`sha256:ad13e8ebefff1aaee0b0b5cc45bdb3d07912cbe28c604dc95867d823183c573f`) permaneceu pendente sem resultado.
  - Nenhum evento `ORCHESTRATOR_TRANSFERRED` foi emitido; nenhum despacho duplicado ocorreu.
  - CLI encerrou com erro `orchestrator_provider_rate_limited`.
- **Causa real da recusa**:
  - `codex → antigravity`: `agy.exe` (1.5.21) não possui subcomando `auth` ou `status` (`agy --help`), mantendo `authentication="unknown"` e `inference_ready=False`.
  - `antigravity → codex`: `codex` possui `model_listing="unsupported"`, não expondo par `(provider, model)` observado para `transfer_on_quota`.
- **Limitações registradas**:
  - `antigravity` não possui sinal verificável de quota/rate-limit nem probe determinístico de autenticação.
  - `plan_initial` não recebe o prefixo de recuperação (apenas `inspect_plan` e `observe_result`).

## 2. Run 2 — Worker gerenciado, reabertura e MCP (`dogfood-mp2`, Etapa E)

- **Comando**: `agentflow start --managed --operation-id dogfood-mp2-op1 --path ... --orchestrator-agent codex --executor-agent antigravity --executor-provider google-antigravity --executor-model gemini-4-hydrogen-low --reviewer-agent same ...`
- **Resultado observado**:
  - Host CLI saiu com código 0 e enfileirou `run_id="dogfood-mp2-op1"`, `worker_id="af-worker-d45bcce60d86436690c3f71d19bb2e65"`, `pid=3780`.
  - `agentflow worker status` subsequente reportou `active=false`, `kind="worker_process_missing"` (o worker destacado não permaneceu ativo neste ensaio).
  - Reabertura com `echo "q" | agentflow` não reconectou ao run anterior e enfileirou novo run `tui-c90c406e66f24f12ac9bcd9837ab9749` (também `worker_process_missing`).
  - `agentflow mcp` respondeu ao JSON-RPC `tools/call` (`agentflow_worker_status`) com erro `-32000` sem `initialize` prévio.
  - Desconexão SSH real: pendente (ambiente sem servidor SSH local).

## 3. Benchmark AF-ACA-01 (medição em bytes, sem tokenizador oficial)

- **Request**: `855c25355140660ad594046ae1dd6e5d` (`dogfood-mp`).
- **Contexto reidratado (`rehydrate_orchestrator_context` JSON)**: **4.744 bytes**.
- **Dump completo do journal de papéis (`role_requests` + `role_calls` + `role_request_events`)**: **17.769 bytes** (redução de ~73,3% em bytes).
- **Estabilidade de prefixo (`build_prompt_envelope`)**: duas chamadas consecutivas com `dynamic_delta` distinto (`{"step": 1}` vs `{"step": 2}`) produziram o mesmo `prefix_digest`: `sha256:fda9d06b32383cbb52880a97fbcfc5b871b6a4dda8b411e10bd5f17be599ab68`.

## 4. Run 3 — Transferência efetiva Codex → Antigravity após correção de `LocalRuntime` (`dogfood-mp5`)

- **Causa raiz de `READINESS: []` em `dogfood-mp3`/`mp4`**: `LocalRuntime(state_path)` recebia o arquivo SQLite em vez do diretório `state_path.parent / "runs"`, e `probe_operational_readiness()` não inicializava repositório Git no diretório temporário exigido por `AntigravityAdapter.prepare()`.
- **Resultado observado em `scratch/dogfood-mp5` (`request_id=753fbf3257021341127995c05ed61f72`)**:
  - `operational_readiness`: `('antigravity', 'google-antigravity', 'gemini-4-hydrogen-low', 'ready')` (probe real bem-sucedido).
  - `role_request_events`: `ORCHESTRATOR_TRANSFERRED` emitido após quota simulada do `codex` (`AGENTFLOW_FAULT_INJECT=codex-planner-quota-once`).
  - `role_calls`: `initial_plan` (gen 0, Codex) → transferência → `initial_plan` (gen 1, Antigravity real) → `initial_plan_validation_attempt_1..4`.
  - O run encerrou com `initial_plan_repair_exhausted:initial_plan_task_add-greet_validation_evidence_missing:greet-function,greet-tests` (resultado do modelo substituto na validação do plano, sem despacho duplicado).

## 5. Run 4 — Ciclo completo até execução, revisão e bloqueio IFR preservado (`dogfood-mp8`)

- **Correções aplicadas**:
  - `src/agentflow/apl/codex_planner.py`: adicionado `repair_hint` acionável para `_validation_evidence_missing:` indicando cobertura por `artifact_checks` ou check configurado.
  - `src/agentflow/context_rehydration.py`: corrigida consulta SQL em `_apl_task_summary()` (`t.job_id, t.status` em `apl_authorized_run_tasks`).
  - `scratch/dogfood-mp8` inicializado com `pyproject.toml` (`[tool.pytest.ini_options] testpaths = ["tests"]`).
- **Resultado observado**:
  - `operational_readiness`: `('antigravity', 'google-antigravity', 'gemini-4-hydrogen-low', 'ready')`.
  - `ORCHESTRATOR_TRANSFERRED` (Codex → Antigravity, gen 1) após quota simulada do `codex`.
  - Correlação integral verificada: `request_id=b2281d2e015e7d3e595ec55ba80832d8` ↔ `cycle_id=95f0582bc1cd75ba3418ab813cabed49` ↔ `run_id=apl-run-f12665d8a45f4b47b39f0dc0c022667e`.
  - `initial_plan` aprovado pelo substituto Antigravity (após 1 reparação), `provided_plan` (`inspect_plan`) aprovado, tarefa `add-greet-module` executada pelo executor Antigravity e `result_decision` (`observe_result`) avaliada.
  - O run encerrou `blocked` (`reason='ifr_intervention_required'`, `orchestrator_decision_required; task outcome preserved`), com estado e evidências preservados sem despacho duplicado.

## 6. Investigação `dogfood-mp8` e Run 5 (`dogfood-mp9`)

- **Causa raiz do bloqueio em `dogfood-mp8`**:
  - `result_decision` (`antigravity`) e IFR funcionaram corretamente: `RESULT_DECISION` retornou `BLOCK` porque a revisão Git levantou `ValueError:review_ambiguous_authorship` (`src/agentflow/apl/code_review.py:272`), levando o IFR a classificar `INCONCLUSIVE` / `effects_possible` (`evaluation_inconclusive_requires_evidence`) e preservar o resultado sem retry. `HEAD` permaneceu em `7d25e21 init`.
- **Resultado observado em `scratch/dogfood-mp9`**:
  - `operational_readiness`: `('antigravity', 'google-antigravity', 'gemini-4-hydrogen-low', 'ready')`.
  - `ORCHESTRATOR_TRANSFERRED` (Codex → Antigravity, gen 1) após quota simulada do `codex`.
  - Correlação verificada: `request_id=649f519721fef450ea3605b0518b0981` ↔ `cycle_id=da089247217e98ae7cc7e7dcc8ab20eb` ↔ `run_id=apl-run-28321848f8a14b90a8c8aaa0e5722808`.
  - `RESULT_DECISION` retornou `BLOCK` por `ValueError:review_context_unavailable`, preservando `status='blocked'`, `reason='ifr_intervention_required'` sem despacho duplicado.

## 7. Correções MP8/MP9 e Run 6 (`dogfood-mp10`)

- **Correções aplicadas**:
  - `src/agentflow/runtime/local.py`: adicionado `"SYSTEMDRIVE"` à lista `inherited` no ambiente Windows para evitar criação de diretório literal `%SystemDrive%/` por `agy.exe` (causa de `review_ambiguous_authorship` em `dogfood-mp8`).
  - `src/agentflow/apl/code_review.py`: `requested` passado a `build_packet()` agora é filtrado para `available_requested = {p for p in requested if p in after["files"]}` (evitando `review_context_unavailable` quando o revisor solicita caminho inexistente em `INCOMPLETE`).
- **Resultado observado em `scratch/dogfood-mp10`**:
  - `operational_readiness`: `('antigravity', 'google-antigravity', 'gemini-4-hydrogen-low', 'ready')`.
  - `ORCHESTRATOR_TRANSFERRED` (Codex → Antigravity, gen 1) após quota simulada do `codex`.
  - `initial_plan` aprovado, e `provided_plan` (`inspect_plan`) retornou `orchestrator_blocked_plan` pelo próprio modelo substituto `gemini-4-hydrogen-low`.

## 8. Run 7 (`dogfood-mp11`) — Git-Aware Review íntegro após `unavailable_requested`

- **Correção aplicada**:
  - `src/agentflow/review/context.py`: `build_packet()` classifica caminhos ausentes em `after["files"]` em `unavailable_requested` (`deleted` vs `not_found`), preservando `review_context_unavailable` apenas para arquivos ilegíveis/binários (`text is None`).
- **Resultado observado em `scratch/dogfood-mp11`**:
  - `operational_readiness`: `('antigravity', 'google-antigravity', 'gemini-4-hydrogen-low', 'ready')`.
  - `ORCHESTRATOR_TRANSFERRED` (Codex → Antigravity, gen 1) após quota simulada do `codex`.
  - Correlação verificada: `request_id=b8c43cfdca4f9704d237722ac05c50c3` ↔ `cycle_id=0b8cad658d13a194a2df6396a1fc6019` ↔ `run_id=apl-run-37305df4b76a4a209f27baa5d9cb20ed`.
  - Sem erros de `review_ambiguous_authorship` ou `review_context_unavailable`.
  - O gate `python-pytest` executou e retornou `exit_code 4`; `RESULT_DECISION` retornou `BLOCK` preservando `status='blocked'`, `reason='ifr_intervention_required'` sem despacho duplicado.

## 9. Causa raiz `exit_code 4` (MP11) e Run 8 (`dogfood-mp12`)

- **Causa raiz de `exit_code 4` em `dogfood-mp11`**: `Out-File -Encoding utf8` do PowerShell 5.1 gravou BOM UTF-8 (`\xef\xbb\xbf`) em `pyproject.toml`, rejeitado pelo `pytest` (`ERROR: pyproject.toml: Invalid statement (at line 1, column 1)`).
- **Melhoria**: adicionado `classify_pytest_exit_code()` em `src/agentflow/validation/runtime.py` diferenciando `passed` (0), `test_failed` (1), `interrupted` (2), `internal_error` (3), `usage_or_config_error` (4) e `no_tests_collected` (5).
- **Resultado observado em `scratch/dogfood-mp12` (UTF-8 sem BOM)**:
  - `operational_readiness`: `('antigravity', 'google-antigravity', 'gemini-4-hydrogen-low', 'ready')`.
  - `ORCHESTRATOR_TRANSFERRED` (Codex → Antigravity, gen 1) após quota simulada do `codex`.
  - Correlação verificada: `request_id=c4d11d13dc0bb5a38db8a92d5137604f` ↔ `cycle_id=d19e9afdf896336256d8cf6babee9203` ↔ `run_id=apl-run-39eefeb27ab8469cb76b9bdc1842b6a1`.
  - `RESULT_DECISION` retornou `BLOCK` legítimo (`src/greet.py` ausente), preservando `status='blocked'`, `reason='ifr_intervention_required'` sem despacho duplicado e sem `exit_code 4`.
