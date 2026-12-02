# Especificação: Live Execution Observability 2.0

## Responsabilidades

`LiveEventBus` e a persistência operacional existentes são a fonte de eventos.
Observabilidade consulta fatos de runtime/journals; não cria autoridade nem um
estado paralelo. Eventos devem ter cursor/paginação estável, sobreviver à
reconexão/reinicialização quando necessários, e narrativas apontam para seus
eventos/evidências de origem.

## Requisitos e aceite

- Persistir eventos de execução, tentativa/falha/fallback/recuperação, revisão,
  operação APL, correlação e evidências sem credenciais ou prompts sensíveis.
- Manter heartbeats por worker/tarefa com última atividade e estado derivado;
  atraso isolado não prova morte. Persistir health após reinicialização.
- Derivar estados e métricas por agente/projeto/execução dos journals e eventos
  existentes, sem contadores redundantes. Tokens/custos desconhecidos permanecem
  desconhecidos ou estimados com origem explícita.
- Reter histórico com limpeza incremental, preservando recuperação; cursores
  expirados e primeiro evento disponível são explícitos. Paginação informa
  `next_seq` e `has_more` e não apresenta lacuna como histórico íntegro.
- Narrativas só afirmam o que eventos sustentam; conclusão exige evidência.
- CLI/MCP reutilizam contratos atuais, validam limites e funcionam com clientes
  locais sem autenticação própria. APL rege ações, não a leitura local por cliente.
- Observabilidade não bloqueia processamento de tarefas.

## Verificação atual

Código em `src/agentflow/observability.py` e exposição MCP em `mcp_server.py`.
Evidências acessíveis: `tests/test_observability_v2.py`,
`tests/test_worker_and_mcp.py`, `tests/test_p1_autonomous_execution.py`.
Estado/critério granular está em [AF-OBS-01](index.md#requisitos-e-rastreabilidade).

## Consulta e interpretação

### AF-OBS-02 — Métricas por run, tarefa e executor

`LiveEventBus.metrics(run_id)` e o MCP `agentflow_agent_metrics` derivam métricas
dos eventos APL, resultados persistidos e recibos Codex sanitizados. A TUI
oferece `/metrics [run-id]`. O relatório distingue soma de execução por tarefa
da janela de parede (que pode sobrepor tarefas paralelas), contabiliza espera
reservada, tentativas, turnos Codex e tokens observados. Tokens só são medidos
quando o recibo contém contagens inteiras não negativas do evento final do
provider. Custo APL é estimativa do orçamento registrado, não custo efetivo do
provider. Inferência, recuperação de contexto, revisão, validação e overhead
permanecem indisponíveis até haver fonte temporal específica; não são estimados
por subtração nem gerados com chamadas extras de modelo. Ausência parcial não
bloqueia execução.

O teste sintético `test_apl_metrics_aggregate_receipt_usage_and_parallel_wall_span`
verifica planejamento, espera, uso de recibo e sobreposição de tarefas; não
homologa todo provider nem dados financeiros.

Uma consulta identifica execução/projeto segundo o contrato MCP/CLI existente,
aplica limites de página e retorna sequência/cursor. O cliente retoma a partir do
último cursor confirmado; se a retenção já removeu esse ponto, a resposta deve
indicar expiração e o primeiro evento disponível, sem apresentar o restante como
histórico completo. `next_seq` e `has_more` descrevem continuação de forma
consistente. Reconexão do cliente não reinicia nem cancela Worker persistente.

Estados multiagente são projeções dos eventos/journals persistidos, incluindo
papel, tarefa, última atividade e falhas conhecidas. Heartbeat atrasado isolado
não prova encerramento; “desconectado”, “atrasado” e “encerrado” não são
intercambiáveis. Tokens/custos não medidos permanecem desconhecidos ou marcados
como estimativa com origem. Narrativas precisam apontar para IDs/sequências de
eventos e evidência; sem evento de conclusão válido, mostrar estado parcial ou
desconhecido.

## Falhas e preservação

Erro de escrita/consulta não pode bloquear execução da tarefa. A persistência
existente continua fonte de recuperação; retenção pode limpar somente eventos
dispensáveis, nunca evidências/checkpoints necessários à recuperação ou auditoria.
Falha parcial de métrica não apaga eventos. Carga malformada, cursor fora da
janela ou limite inválido deve retornar erro/estado explícito nos contratos
existentes. Não adicionar autenticação de cliente local nem inferir isolamento
entre processos sob a mesma conta do SO.

## Cenários de aceite associados

Ver `tests/test_observability_v2.py`, `tests/test_worker_and_mcp.py` e
`tests/test_p1_autonomous_execution.py` para paginação/retenção, heartbeat,
eventos/narrativas, MCP e reconexão/recovery. Esses testes são a evidência
disponível; não significam telemetria de provider real nem isolamento entre
clientes da mesma conta.
