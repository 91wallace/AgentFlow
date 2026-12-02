## Checkpoint Model Gateway — 2026-11-30

### Dogfood de integração concluído — run `apl-run-513a1f9f404449e8ab5553e08f72da9f`

- O run executou e concluiu os três marcos (`integrate-gateway-boundaries`,
  `verify-gateway-integration`, `record-gateway-checkpoint`), uma tentativa por
  tarefa; tempo APL acumulado: **781,51 s**; custo estimado APL reportado: 0,00
  (não representa custo do provider); recuperação IFR nesta execução: nenhuma.
- Gate focado final: `tests/test_gateway_config_runtime.py`,
  `tests/test_preserve_adapters_authorization.py`, `tests/test_global_config.py`
  e `tests/test_inference_gateway.py`: **21 passed em 2,69 s**, exit 0.
  `agentflow check --profile quick`: **passed em 7,96 s**, incluindo config,
  compileall e 10 testes arquiteturais (7,01 s), exit 0.
- Uma execução focalizada anterior falhou em um teste novo: o evento de
  inferência terminava, porém o resultado não seguia o contrato legado de
  payload/outcome do runner (`failed` em vez da resposta tipada). A integração
  foi corrigida para preservar o contrato existente; a repetição focada passou.
  Essa falha foi regressão da integração desta tarefa. As validações finais não
  registraram falha ambiental; o supervisor reportou worker persistente antigo
  sem heartbeat, independente do processo Codex despachado, e o run concluiu.
- Recibo Codex desta execução: **3.686.881 tokens de entrada** (3.586.944 em
  cache), **11.931 de saída**, 0 reasoning. São métricas de uso da CLI, não
  tokens ou custo de inferência do Model Gateway. `OPENAI_API_KEY_PRESENT=False`;
  nenhuma inferência real de provider foi exercitada.
- A tarefa documental do run `apl-run-090df61f44284f29975bddb8abdc73b0` teve
  gate planejado para dois nomes de teste específicos que não existiam; o agente
  executor chamou `pytest -q --tb=short` sem escopo após interpretar a orientação
  geral anterior de rodar testes disponíveis. Portanto, a suíte completa foi
  iniciada pela escolha do executor, não pelo gate documental gerado. O run
  terminou `unknown` após **1.052,32 s**, sem saída final de pytest, resumo,
  lista de falhas ou exit code persistido. O stdout registra progresso sem
  falhas por volta de 25%, uma falha observada por volta de 37% e falhas
  adicionais perto de 47%, sem IDs/tracebacks do pytest; registro bruto:
  `.agentflow/runs/apl-attempt-fe757ed85a31525303277e97bb39e452/stdout.log`.
  As falhas parciais relatadas não
  podem ser classificadas com evidência acessível como regressões, preexistentes
  ou ambientais; não as ignorei nem inferi aprovação. O run permanece
  preservado/bloqueado e não foi retomado. A instrução local foi atualizada para
  testes proporcionais e validação documental sem suíte geral automática.
- Os requisitos universais foram registrados após o término desse run, sem
  alterar seu plano: AF-GW-02 e AF-ACA-01 permanecem **PLANNED**. Ver
  [Gateway](requirements/gateway.md), [Comunicação/ACA](requirements/communication.md)
  e [registro canônico](requirements/index.md).
- A atualização documental alterou a expectativa do teste de especificação que
  ainda descrevia o estado anterior sem integração. As asserções foram alinhadas
  ao estado funcional e passaram a cobrir os requisitos AF-GW-02/AF-ACA-01;
  `tests/test_gateway_specification.py`: **2 passed em 0,10 s**, exit 0. Saída
  persistente em `docs/evidence/universal-model-access-spec-focused-2026-11-30.log`.

- Registro de execução e evidência funcional — 2026-11-30

- Gate final desta tarefa, `py -3.13 -m pytest -q
  tests/test_blocked_run_preserved.py tests/test_checkpoint_measured_results.py`:
  **2 passed in 0.15s** (tempo externo medido: 0,89 s; exit code 0). Os dois
  testes também são gates funcionais solicitados para AF-GW-01.
- Execuções focadas anteriores preservadas: provider/especificação 11 passed
  in 0.81s; integração runtime/configuração 21 passed; configuração,
  autorização e limites 9 passed; `agentflow check --profile quick` passou com
  10 testes arquiteturais. Há execuções iniciais falhas dos novos testes por
  ausência de registros e uma correção de expectativa textual; não são falhas
  do produto.
- Uso informado no handoff da implementação: 1.267.089 tokens de entrada
  (1.208.448 em cache), 9.982 saída e 0 reasoning. Tokens desta execução
  documental e custo provider não foram disponibilizados.
- Run bloqueado preservado: `apl-run-090df61f44284f29975bddb8abdc73b0` não foi
  retomado, repetido nem reconstruído. Estado histórico inconclusivo após
  1052,32 s; relatos parciais de falhas sem saída final/exit code permanecem
  sem classificação. Provider real não foi chamado; evidência é sintética.
- Limitações e outros resultados de falha/recuperação estão detalhados em
  `docs/requirements/gateway.md`; Executor Nativo e tokenizador PT-BR adiados.

- AF-GW-01 integra configuração global e runtime/dispatcher: seção opcional
  `[inference_gateway]` declara provider/modelo/endpoint/nome de variável de
  credencial/timeout; `SubagentDispatcher` monta o provider na borda e o runtime
  só chama em tarefas opt-in, sob `CapabilitySession` ACR/APL revalidada.
  Resultado tipado fica no payload do runner existente; tool calls não executam.
  CLI adapters não foram alterados. Implementação em
  `src/agentflow/agents/gateway.py`, com
  contratos substituíveis e provider OpenAI-compatible via `urllib`; segredo
  somente pela variável de ambiente configurada, SSE/usage condicionais,
  classes de falha, timeout/cancelamento e tool calls estruturadas sem execução
  no gateway nem bypass ACR/APL. Exports públicos em `agentflow.agents`.
  Dependências conceituais:
  APL/runtime/dispatch (AF-PLT-03), eventos/recibos existentes (AF-OBS-01/02),
  capacidades ACR (AF-ACR-01) e dispatcher/perfis ASE (AF-ASE-01). O provider
  integração local coberta sinteticamente, sem provider real.
- Evidência real consultada: `model-gateway-agentflow-dogfood-2026-11-30.log`,
  `model-gateway-agentflow-dogfood-retry-2026-11-30.log` e
  `model-gateway-agentflow-run-2026-11-30.log` registram Codex CLI 0.172.0,
  mas as tentativas falharam/bloquearam com código 2 antes de comprovar contratos
  (`initial_plan_repair_exhausted` ou `orchestrator_decision_required`). Elas
  não chamaram nem homologaram provider real. Testes locais sintéticos em
  `tests/test_inference_gateway.py` cobrem contratos, HTTP falso, segredo,
  usage, streaming, falhas, timeout, cancelamento, truncamento e tool calls.
- Tarefa `verify-gateway-integration`: `tests/test_focused_gateway_evidence.py`
  verifica configuração, factory, runtime/correlação, contrato de tool proposal
  e negação ACR/APL; `tests/test_provider_call_limits.py` verifica que o
  transporte só é alcançado com credencial, sempre via fake, e que segredo não
  aparece em saída/erros. `py -3.13 -m pytest -q
  tests/test_focused_gateway_evidence.py tests/test_provider_call_limits.py`:
  **9 passed**. `OPENAI_API_KEY` ausente (checagem somente de presença); nenhuma
  chamada real foi feita. Evidência sintética e diretamente relacionada.
- Testes desta tarefa: `tests/test_blocked_run_preserved.py` e
  `tests/test_checkpoint_measured_results.py`; execução final a registrar abaixo.
- Tokens reportados na implementação anterior: 1.267.089 entrada (1.208.448
  cache), 9.982 saída, 0 reasoning; custo do provider não informado. São dados
  do handoff, não telemetria desta execução local.
- Run `apl-run-090df61f44284f29975bddb8abdc73b0` continua bloqueado e preservado;
  testes de preservação consultam documentação/recibo sem executar operações APL.
- As tentativas históricas inconclusivas e suas falhas/recuperações permanecem
  registradas em `docs/requirements/gateway.md`; inferência real não exercitada.
- Validação da fatia de integração: `py -3.13 -m pytest -q
  tests/test_gateway_config_runtime.py tests/test_preserve_adapters_authorization.py
  tests/test_global_config.py tests/test_inference_gateway.py` — 21 passed;
  `agentflow check --profile quick` — passed (config, compileall e 10 testes
  arquiteturais). Testes sintéticos, sem inferência real.
  Executor Nativo independente de CLIs e tokenizador especializado PT-BR
  permanecem adiados para fatias próprias. Nenhum provider real foi invocado.
## Checkpoint autonomia adaptativa e telemetria — 2026-11-30

- AF-PLT-02 agora passa ao planejador inicial um recorte limitado do inventário,
  README/instruções e referências canônicas relacionadas ao objetivo. Busca CCG
  somente quando o índice já está disponível; não força indexação. Tecnologias
  não reconhecidas continuam permitidas com inventário seguro/caminho válido.
  O prompt proporcional e a resolução de ambiguidade de baixo risco também foram
  adicionados por uma execução real Codex abaixo.
- Gate textual opt-in `contains_casefolded` usa Unicode casefold; `contains`
  continua comparação UTF-8 literal. O recovery focalizado reconhece ambos, sem
  ampliar recuperação de falha genérica. Testes de `UTF-8`/`utf-8`, texto UTF-8
  inválido e recuperação passaram.
- AF-OBS-02 lê eventos APL/recibos existentes, mede contagens Codex validadas,
  segundos APL por tarefa, espera reservada, janela paralela, tentativas e
  decisões de recuperação. `/metrics` e MCP `agentflow_agent_metrics` expõem os
  dados; inferência, recuperação de contexto, revisão, validação e overhead sem
  fonte temporal específica aparecem indisponíveis. Custo `0.0` no APL é
  estimativa de orçamento, não custo provider.
- Dogfood real Codex CLI 0.172.0: run
  `apl-run-cde0ee24712b4c0a90f7b8f59799d586` / ciclo
  `93a698f80c593210ce9df94a34fc5dcb`. O primeiro task alterou
  `src/agentflow/apl/codex_planner.py` e reportou execução Codex concluída, mas
  o gate independente falhou por exigir substring em
  `src/agentflow/apl/initial_planning.py`, embora a orientação pertença a
  `codex_planner.py`. Diagnóstico persistido é `acceptance_criteria_failed`,
  `effects_possible`; não usei decisão IFR nem alterei SQLite. O run permanece
  `blocked` e os dois tasks posteriores permanecem `ready`; não é sucesso APL.
  O prompt foi reforçado para exigir que expected textual prove o próprio
  critério e que o alvo seja o arquivo fonte/teste da mudança; regressão de
  prompt cobre essa orientação.
- Métricas lidas do recibo/run persistidos: 108.928 s acumulados na contabilização
  APL da tentativa; 108.579 s de janela observada entre início/fim; espera
  reservada 0.362 s; 1 tentativa, zero recuperação autorizada observada, 1 turno
  Codex conhecido (contagem parcial porque duas tarefas não iniciaram); tokens
  427,179 entrada, 362,496 em cache, 2,108 saída, 142 reasoning, 0 cache-write.
  Modelo/provider específico, custos provider, inferência isolada e tempos de
  revisão/validação não estão disponíveis no recibo. Valor de custo APL 0.0 não
  prova custo monetário zero.
- Testes focalizados finais: 11 testes selecionados passaram em 2.90 s; o módulo
  `test_apl_codex_planner.py` passou 12 testes em 3.20 s. O teste sintético de
  métricas APL/run paralelo passou. `compileall` das fontes tocadas passou. Uma
  execução focalizada mais ampla observou 84 pass e um teste falhou por
  expectativa antiga omitindo `details` do diagnóstico; atualizei a expectativa
  e o teste isolado passou depois. `agentflow check --profile quick` passou com
  configuração, compileall e 10 testes de fronteira arquitetural (7.774 s);
  `git diff --check` terminou com código 0, emitindo apenas avisos de conversão
  LF/CRLF já presentes. WSL não está instalado neste Windows; cancelamento real
  durante inferência e resize dinâmico não foram exercitados neste checkpoint.
- Model Gateway nativo, execução sem CLIs externas, tokenizador especializado
  PT-BR, otimização de contexto e expansão de providers continuam planejados,
  não bloqueantes. Não foram feitos commits, pushes ou merges.

## Checkpoint estabilização operacional — 2026-11-30

- O comando global `agentflow` já estava disponível como instalação editável em
  `C:\Users\criarte\AppData\Local\Programs\Python\Python313\Scripts\agentflow.exe`.
  Invocado de `$env:TEMP`, respondeu `agentflow 0.1.0`; não reinstalei nem criei
  conflito de ambiente. O entrypoint sem argumentos continua usando o mesmo
  runtime APL/Worker e sessões de teste ocorreram fora do diretório do projeto.
- Corrigido UTF-8 da sessão TTY Windows: quando stdin/stdout/stderr são console,
  ajusta code pages para 65001 e reconfigura streams Python; streams redirecionadas
  não são alteradas. Testes focados cobrem console ativo, redirecionamento e
  plataforma não Windows. Smoke `cmd.exe` com `/help` e `/exit` exibiu acentos
  corretamente. Resize dinâmico não foi exercitado por falta de harness terminal.
- Corrigida inicialização de workspace recém-inicializado: `worker.launch` prepara
  o schema operacional compartilhado ausente e o início gerenciado inicializa
  o schema APL existente antes de consultar contratos. Testes
  `test_worker_launch_initializes_operational_state_on_fresh_workspace` e
  `test_managed_start_initializes_apl_schema_before_contract_lookup` cobrem os
  casos; nenhum banco ou fila paralela foi criado.
- Corrigido o race de `/pause` quando o run termina antes do polling: a solicitação
  tardia termina como no-op sem deixar comando enfileirado indefinidamente; pausa
  durante tarefa continua sendo aplicada na fronteira. Retomada segura de
  `blocked/paused_at_task_boundary` agora valida que não há tarefa reservada,
  em execução ou `unknown`, owner ativo ou cancelamento, e registra
  `run.resumed` pelo store APL.
- Validação operacional real: no workspace isolado
  `C:\Users\criarte\AppData\Local\Temp\agentflow-ops-verified-20261130-012726`,
  o run `apl-run-26a3c8a3d3554101aa6e056369990902` retomou a segunda subtarefa
  `test-display-name`, preservando `add-display-name` concluída; ambas finalizaram
  com uma tentativa cada e digests
  `sha256:5081b289761bdfeb25614913530bcd8edbc30e137f322e495d7cfc86bda788d8` e
  `sha256:b351fdd4ba9abbd825a5521a347c8a0ca11b4c46c7aa120a16b851f366d13f5d`.
  Estado final APL `completed`, dispatch desabilitado e supervisor `healthy`;
  nenhum estado foi alterado diretamente no SQLite. A execução ocorreu com Codex
  CLI 0.172.0, seleção `cli-default`, sem provider/model explícitos.
- Já havia evidência real separada de nova solicitação após conclusão, `/status`,
  `/tasks`, encerramento e reabertura com reconstrução da sessão/runs no checkpoint
  AF-CLI-01. Nesta retomada, uma solicitação adicional foi aceita pelo TUI, mas o
  planejador a bloqueou por contexto/especificação insuficientes antes de criar
  run APL; esse diagnóstico permanece registrado, sem repetição automática.
- Métrica observável para o run retomado: APL acumulou `consumed_seconds=48.4601566`
  para duas tentativas/tarefas, incluindo o tempo já consumido antes da pausa.
  O tempo de planejamento, inferências separadas, revisão, validação, tokens e
  chamadas totais do modelo não estão disponíveis de forma confiável nos recibos
  desse run. `consumed_estimated_cost=0.0` é campo estimado, não prova custo zero.
  Não atribuir os 48.46 s a inferência pura.
- O dogfood anterior do projeto AgentFlow executou Codex real e produziu mudanças
  localizadas em snapshot, mas bloqueou no gate por comparação case-sensitive entre
  `UTF-8` e `utf-8`; seus recibos e efeitos possíveis permanecem preservados e não
  foram declarados reconciliados. Os testes de suporte agora passaram, mas isso
  não muda retroativamente o run nem comprova seu gate. A execução recente com
  `hello.py` em fixture isolada também não equivale a dogfood do código AgentFlow.
- Testes focados de estabilização: `pytest -q tests/test_interactive_session.py
  tests/test_worker_and_mcp.py::test_pause_waits_for_task_boundary_then_pauses
  tests/test_worker_and_mcp.py::test_late_pause_of_terminal_run_finishes_as_noop
  tests/test_worker_and_mcp.py::test_worker_launch_initializes_operational_state_on_fresh_workspace
  tests/test_worker_and_mcp.py::test_managed_start_initializes_apl_schema_before_contract_lookup
  tests/test_apl_authorized_execution.py::test_paused_at_task_boundary_run_resumes_without_replaying_completed_tasks`
  — **16 passed**. Linux/WSL não estava disponível neste host. Cancelamento real
  durante inferência e matriz de resize ainda não foram verificados; testes
  sintéticos não substituem esses ensaios. Runs históricos com `effects_possible`
  foram preservados, sem declaração de reconciliação.
- Model Gateway nativo, execução independente de CLIs externas, tokenizador
  especializado em português brasileiro, otimização de contexto e expansão de
  providers seguem no planejamento como trabalho futuro não bloqueante.
- Nenhum commit, push ou merge foi realizado.

# Evolução autônoma — inventário e progresso

## Checkpoint AF-CLI-01 — 2026-11-30

- `agentflow` sem argumentos agora abre uma sessão interativa no workspace Git,
  carrega configuração global e descobre executores disponíveis. Texto livre é
  encaminhado ao `agentflow run --managed` pelo Worker/APL existentes, com
  seleção normal de executor; `/help`, `/model`, `/config`, `/agents`, `/status`,
  `/tasks`, `/resume`, `/pause`, `/cancel` e `/exit` usam a CLI/serviços
  existentes. Model Gateway e tokenizer pt-BR continuam planejados e não
  bloqueiam esta entrega.
- O acompanhamento incremental consome a projeção LEC/LiveEventBus sem inferência
  para atualizar o painel. O snapshot consulta APL/SQLite e reconstrói o run mais
  recente na reabertura. A saída é append-only para evitar redraw/flicker; a
  sessão simples não depende de biblioteca TUI.
- Corrigidos dois bloqueios encontrados ao exercitar o runtime: o wrapper de
  `run` gerenciado não acessava mais `args.apl_command` inexistente; e a entrada
  `run` não é identificada falsamente como invocada pelo Codex. A sombra local de
  `datetime` que causava `UnboundLocalError` em intervenção também foi removida.
  Configuração de modelo reviewer agora roteia pelos campos existentes de
  configuração global. Nível de raciocínio e permissões por papel não são
  oferecidos porque o schema/contratos atuais não os suportam.
- Evidência real de terminal e provider no Windows, workspace isolado
  `C:\Users\criarte\AppData\Local\Temp\agentflow-cli-smoke-1796004614925-833296`:
  `agentflow` iniciou o prompt; a solicitação em linguagem natural gerou o run
  `apl-run-444ca6774a3e4297a9c4ba4fb3aa5ab1` (operação
  `tui-876fa1b7c0ba4d1ebd6f99e64fb8a7a2`), executada pelo Codex CLI 0.172.0 via
  seleção `cli-default`. O LEC mostrou execução e conclusão (1/1), gate passou,
  uma tentativa, 33,94 s e digest
  `sha256:644bc315cab34974129d2cce0a3bba9dfa25fd87dad016655f978894ce667d65`.
  `tiny.py` contém o docstring solicitado e preserva o corpo da função. `/status`,
  `/tasks`, `/exit` funcionaram; nova invocação reconstruiu mesmo run, digest e
  estado concluído. Este é teste real local, não validação de outros providers.
- Dois ensaios reais anteriores no workspace scratch e uma tentativa real no
  workspace do produto falharam em gates; permanecem com seus recibos e possíveis
  efeitos. Em particular, `apl-run-bf55a77e13e54e0e89d157eb0cea7974` e o run
  bloqueado desta implementação `apl-run-58b9f07536fc465fb7ba9fd3ff0ac79e` não
  foram descartados nem marcados como sucesso. A nova execução independente
  funcionou no workspace isolado; isso não reconcilia efeitos externos dos runs
  históricos. O teste terminal final no workspace também abriu o prompt e exibiu
  `/help`; a codificação Windows sob `cmd.exe` exibiu caracteres acentuados com
  mojibake no code page atual, embora os comandos e a interação tenham
  funcionado.
- Validação local final: `pytest -q tests/test_interactive_session.py
  tests/test_worker_and_mcp.py` — **38 passed**; `agentflow check --profile quick`
  — **passed**, incluindo compileall e arquitetura (**10 passed**). Testes são
  sintéticos salvo o smoke Codex descrito acima. Linux e ações reais de pausa,
  cancelamento e retomada de execução ativa não foram exercitados; `/resume`
  encaminha ao serviço existente e a persistência/reconstrução após encerramento
  foi verificada. Nenhum commit foi criado.

## Checkpoint AF-LEC-01 — 2026-11-29

- Os recibos do run `apl-run-bf55a77e13e54e0e89d157eb0cea7974` confirmam a causa:
  a inspeção recebeu gate de exit 70 executando pytest global, interrompido após
  cerca de 9m43s. O subprocesso de validação atuou em snapshot; o executor
  reportou sucesso e os comandos observados eram leituras. Como pytest foi
  interrompido em cerca de 32%, sem isolamento de efeitos externos, não é seguro
  afirmar ausência de efeitos. O run e seus recibos permanecem intactos em
  `blocked`/`failed`, com efeitos possíveis. Seu gate imutável também impede
  retomada conforme a política corrigida. Não alterei estado SQLite para sucesso.
- Gates novos selecionam testes por tarefa e inspeção/documentação não recebem
  suíte global por padrão. O executor de gates distingue timeout total e
  ausência observável de progresso, registra identidade/encerramento e preserva
  efeitos como desconhecidos. A avaliação encaminha timeout ao IFR como
  inconclusivo. CLI `apl intervention` expõe recibos; `intervention-resolve`
  anexa decisão/evidências sem mutação de estado. Recovery automático existente
  continua restrito a provas focadas verificadas.
- LEC deriva tarefas, plano, atividade APL, eventos LiveEventBus e processos do
  estado persistido. CLI `apl checklist` oferece snapshot/watch incremental sem
  limpar o terminal; MCP disponibiliza `agentflow_checklist`. `agentflow run
  "..."` continua sendo a entrada de linguagem natural; leitura do painel não
  chama IA. Perfil frontend v2 e AF-ASE-03 foram preservados.
- Testes focados Windows: `pytest -q tests/test_objective_gate.py
  tests/test_observability_v2.py tests/test_apl_initial_planning.py
  tests/test_apl_authorized_execution.py tests/test_worker_and_mcp.py` —
  **125 passed**. Cobrem timeout sem progresso/efeito desconhecido, inspeção sem
  pytest global, projeção/reconstrução APL, cursor/eventos, MCP, paralelo e
  recovery IFR restrito preexistente. São testes locais/sintéticos.
- Teste de terminal Windows: `.venv/Scripts/agentflow.exe apl checklist --path .
  --run-id apl-run-bf55a77e13e54e0e89d157eb0cea7974` e `apl intervention`
  consultaram estado/recibos sem mudar a decisão histórica. `agentflow check
  --profile quick`: **passed** (config, compileall, arquitetura: 10 passed).
  Linux, provider real, retomada com efeitos indeterminados e reconciliação
  externa por operador não foram exercitados; o CCG local não tinha índice.

### Delimitação documental da fatia CLI/TUI mínima — 2026-11-29

- A especificação canônica `requirements/lec.md` agora identifica LEC-MIN-01 a
  05: consulta read-only por run ID, watch incremental por cursor, inspeção e
  resolução IFR append-only, preservação histórica e prova local estruturada.
  A visualização não despacha agentes nem inicia retry; APL/SQLite continuam
  autoridade única e `unknown`/efeitos possíveis seguem conservadores.
- Esta atualização delimita a fatia para acompanhamento e intervenção humana;
  não amplia o comportamento implementado nem autoriza TUI contínua ou novos
  mecanismos operacionais. O registro AF-LEC-01 em `requirements/index.md`
  continua `IMPLEMENTED`, com evidência sintética anteriormente registrada.
- O run `apl-run-bf55a77e13e54e0e89d157eb0cea7974`, seus recibos, decisão e estado
  `blocked`/`failed` permanecem inalterados. Evidências anteriores do checkpoint
  permanecem históricas; esta atualização documental não é uma nova execução de
  testes nem validação operacional.

## Checkpoint AF-ASE-03 — 2026-11-29

- Atualizado o perfil ASE `frontend` existente de v1 para v2, com orientações
  adaptativas de diagnóstico, identidade visual própria, responsividade,
  acessibilidade, interação, movimento e performance baseada em evidência.
  Continua usando `development`, compõe com `ui_ux` e não concede capacidades
  ACR; não foi criado agente ou subsistema adicional.
- A classificação APPLY/KEEP/SKIP/DEFER/BLOCKED e a seleção localizada de
  mudanças foram adicionadas como critérios do perfil. A specification ASE e o
  registro AF-ASE-03 foram sincronizados; sem dependências ou ferramentas novas.
- `pytest -q tests/test_specialist_engine.py`: **4 passed**. Isso verifica perfil
  e composição local/sinteticamente; browser real, acessibilidade automatizada,
  métricas de performance e provider real não foram exercitados.

## Checkpoint Init/Plan/Start e Plan Builder — 2026-11-28

- AF-APB-01 registra o fluxo aprovado: `init` mantém configuração existente;
  Plan Builder captura e persiste o plano e permite retomar/editar; Start exige
  confirmação explícita, inclusive após retomada. Plano salvo ou retomado não é
  consentimento para execução. Adoção global Codex/Antigravity continua usando
  backup e runtime compartilhado independente do workspace, conforme
  `requirements/apb.md`.
- A cobertura sintética atual inclui `test_focused_vertical_slice.py`,
  `test_init_plan_start.py`, `test_apl_initial_planning.py` e
  `test_codex_skill_integration.py`. Os checkpoints APB anteriores reportaram
  44 testes focados e `agentflow check --profile quick` aprovados; esta entrada
  não reutiliza esses números como resultado de validação nova.
- Nenhuma homologação de CLI/provider real é declarada. Estado canônico e
  critérios permanecem em `docs/requirements/index.md` e
  `docs/requirements/apb.md`.

## Continuidade EGM e Codex CLI — 2026-11-25

- Reconciliação: o estado anterior havia atribuído AF-EGM-09 a fronteiras de
  escrita, divergindo da associação aprovada ACP/ASD. O ID foi restaurado para
  ACP/ASD em EGM; sua integração permanece PLANNED. As fronteiras de escrita
  ficam documentadas como controles cruzados do ciclo AF-EGM-07/ADR 0026: o
  reviewer usa snapshots em workspace temporário e a publicação ocorre pelo
  executor/APL. Isto não prova confinamento OS nem ferramentas internas do
  provider. A especificação histórica integral continua ausente do checkout;
  nenhum critério adicional foi inventado.
- AF-EGM-02 e AF-EGM-03 agora são VERIFIED no contrato local, com evidência em
  `test_egm_review.py` e `test_handoff.py`; callbacks/adaptadores simulados não
  provam inferência real. AF-EGM-01 permanece IN_PROGRESS até prova de sessão
  independente no adapter/provider e limite da memória opaca. AF-EGM-07 mantém
  VERIFIED conforme o checkpoint operacional abaixo; a regressão ampliada foi
  reexecutada: **53 passed** em 230,08 s nos testes `test_code_review_flow.py`,
  `test_egm_review.py`, `test_codex_adapter.py`, `test_apl_codex_execution.py`
  e `test_agent_selection.py`. Inclui o ciclo vertical, finding recorrente,
  ausência de progresso, limites de correções/chamadas/payload, interrupção após
  publicação e retomada conservadora sem redispatch. Tudo local/simulado, sem
  provider real.
- Contrato Codex 0.172.0 instalado: help local anuncia `exec --ephemeral`,
  `--json`, stdin `-`, `-C`, `--strict-config`, `--output-schema` e opções de
  aprovação/sandbox. O adapter usa `--ask-for-approval never exec
  --strict-config --json -C <workspace> [--ephemeral] -`; não usa
  `exec resume`, `--last` nem `--output-schema`. Parser exige JSONL com
  `turn.completed`; o parser de mensagem estruturada procura
  `item.completed/agent_message`. Contrato de eventos/resultado de 0.172.0,
  execução efêmera, identidade distinta, falhas/cancelamento e end-to-end não
  foram exercitados por invocação real. `codex login status` confirmou login,
  mas o adapter bloqueia a versão fora de `TESTED_VERSIONS`; não se usou
  `allow_unverified_version` nem se alterou a allowlist. Portanto nenhuma
  execução real foi declarada e a compatibilidade 0.172.0 permanece pendente.
- Controle de permissões: o adapter rejeita aprovação `on-request` no fluxo
  headless e não passa `--sandbox` nem substitui configuração nativa. Isso
  preserva a configuração Codex existente, mas não comprova qual sandbox é
  efetivo; o receipt registra `effective_sandbox=unknown`. Execução real EGM
  aguarda a homologação da versão sob a política vigente. Não houve alteração
  de configuração global nem de arquivos do projeto via provider.
- AF-EGM-08 permanece PLANNED (artefatos conceito/especificação); AF-EGM-09
  PLANNED (envelope ACP + referência ASD em handoff/review EGM; ACP/ASD/CCG
  existentes não satisfazem integração EGM); AF-EGM-10 PLANNED (contexto CCG/
  SharedContext opcional ainda não consumido pelo reviewer EGM); AF-EGM-11
  PLANNED (comparação design/código inexistente); AF-EGM-12 PLANNED (avaliação
  de compatibilidade; tokens/custo/contexto só serão medidos com instrumentos
  confiáveis). Requisitos e critérios atualizados em `requirements/index.md`
  e `requirements/egm.md`; plano mestre sincronizado.

## EGM nativo — primeira fatia, em andamento — 2026-11-25

- A referência local `docs/requirements/egm.md` não existia no checkout nem em
  seu histórico. Persisti a lacuna e uma decomposição provisória AF-EGM-01..12
  baseada apenas na solicitação e nas fontes EGM oficiais; reconciliar quando a
  especificação integral estiver disponível. Isso não substitui sua fonte.
- A matriz compara `planning.handoff`, `SubagentDispatcher`, revisão Git-Aware,
  contextos seletivos e gates APL. Ajustei o dispatcher para resolver o agente
  adversarial configurado; a fatia exige reviewer habilitado e independente.
- Implementados pacote Goldfish artifact-only, validação de schema/digest/fontes,
  evidência ancorada na linha exata, API em `AutonomousRuntime` e eventos
  sanitizados no `LiveEventBus`. Não se alega isolamento interno de provider;
  teste usa callback local, sem inferência real. Correção/aceitação ficam nos
  executores e gates existentes.
- Revisão Goldfish independente encontrou e ajudou a corrigir aceitação de
  campos extras com digest recalculado e evidência por substring. Testes após a
  correção: **16 pass** em EGM/handoff/dispatcher; regressão Git Review,
  handoff, papéis e dispatcher **55 pass**. AF-EGM-01..03 permanecem IN_PROGRESS;
  pipeline multiestágio e outros requisitos 04..12 ainda PLANNED.
- AF-CCG-08 permanece IN_PROGRESS e segue em trilha independente. CCG é fonte
  contextual opcional, não dependência da primeira entrega EGM.
- Checkpoint geral após a fatia EGM: **959 passed, 1 skipped, 0 failed** em
  633,84 s. Depois do fim da coleta da suíte, o teste adicional de configuração
  adversarial não independente foi executado junto aos alvos EGM/handoff/
  dispatcher: **17 passed**. A regressão Git Review/handoff/papéis registrou
  **55 passed**. Links locais e `git diff --check` passaram; checkout original
  CCG sem alterações.

## Continuidade AF-CCG-08 — 2026-11-25

- Primeira fatia ACR/ASE: catálogo inclui capacidades CCG somente de leitura;
  runtime compõe perfil ASE, recupera contexto com consultas de competência e
  exige `agentflow:ccg:context` na sessão ACR, revalidada pelo APL antes da
  consulta. Contexto também chega ao `SharedContextRegistry` e runner; eventos
  registram refresh e recuperação.
- Testes focados: **33 passed** em seis módulos CCG/ACR/ASE/runtime. Cobrem
  contexto por perfil, catálogo MCP e negação APL antes da delegação. Seleção de
  search/dependencies/impact/status por tarefa e suíte geral após esta alteração
  ainda pendem; AF-CCG-08 permanece IN_PROGRESS.
- Decisões persistidas em ADR 0028 (clientes locais sem autenticação própria) e
  ADR 0029 (CCG nativo modular). Próxima tarefa: oferecer seleção da sessão ACR
  por tarefa para consultas estruturais CCG além de contexto.
- Validação final deste checkpoint: suíte geral AgentFlow **954 passed, 1
  skipped, 0 failed** em 630,95 s; os seis grupos focados registraram **33
  passed**; `git diff --check` sem erros e checker de links locais sem ausências.
  Checkout original CCG permaneceu sem alterações. Próximo: fazer o runtime
  consumir operações CCG selecionadas pela tarefa (search/context/dependencies/
  impact/status) pela sessão ACR/APL e registrar seus resultados no LiveEventBus.

## Consolidação da fonte persistente de requisitos — 2026-11-25

- Inventário: existem `implementation-plan.md`, `architecture.md`, `functional-status.md`,
  o histórico `autonomous-platform-progress.md`, ADRs 0001–0026, SDD/TOML loader,
  fila `TASKS.json` e persistência APL/SQLite/WorkerPool no código. Não existem
  `spec.toml`, `tasks.toml` nem `TASKS.json` ativos na raiz deste checkout;
  `.agentflow` local tem configuração e pastas de evidência/decisão, sem banco
  operacional de execução. Os mecanismos continuam suportados para projetos.
- O plano mestre foi resumido e o plano funcional longo arquivado sem apagar
  conteúdo. `docs/requirements/index.md` agora mantém IDs/estado/dependências e
  referências a testes; especificações modulares contêm contratos por sistema.
- ADR 0027 define fontes canônicas e fluxo obrigatório para requisitos novos;
  `AGENTS.md` exige rastreabilidade, evidências e atualização de checkpoints.
  Prompt histórico integral não está disponível no checkout, portanto conteúdo
  ausente foi registrado como lacuna, não reconstruído por inferência.
- Estados atuais estão no registro mestre; este documento permanece ledger de
  checkpoints. A suíte geral mais recente no código anterior à consolidação foi
  **952 passed, 1 skipped**; consolidação documental não alterou código.
- Continuidade: AF-CCG-01..07 foram verificados na entrega anterior; próximo item
  é AF-CCG-08 (integração ACR/ASE), seguindo critérios em
  `docs/requirements/ccg.md`.

## Incorporação nativa CCG — AF-CCG-01 a AF-CCG-06 — 2026-11-25

- Inventário confirmou CCG Apache-2.0 na revisão
  `b5c7d70963d2e7018c4cd650ba71812fa758a49f`; core composto por contratos/schema,
  descoberta, analyzers, armazenamento, indexador, consultas e migrações SQLite
  v1–v4. Sem dependências transitivas além da biblioteca padrão. Parser estático
  Python/JavaScript/TypeScript; CLI e servidor MCP originais são transportes e
  não dependências do core. Checkout original sem alterações.
- AF-CCG-01..05 entregues em `src/agentflow/ccg_core` e `ccg_integration.py`.
  Core não importa AgentFlow, possui schema/migrações no pacote e usa SQLite
  separado `.agentflow/codegraph/graph.db`; API pública versionada 1.0.
- `AutonomousRuntime` refresca incrementalmente antes de recuperar contexto,
  envia referências limitadas no payload do runner, publica delta no
  `SharedContextRegistry` e eventos no `LiveEventBus`. CLI oferece `graph
  index/status/search/context/impact`; MCP oferece
  `graph_search/context/impact/status` no servidor existente. CCG opcional.
- Prova ponta a ponta: projeto temporário inicializado pelo AgentFlow, indexação,
  consulta de símbolo/import, contexto recebido pelo worker, arquivo alterado sem
  commit, `parsed_files=1` na atualização e busca posterior do símbolo novo.
  Testes focados iniciais: **2 passed**. Suíte original CCG: **83 unittest
  tests passed** no checkout original. Suíte geral AgentFlow segue em validação
  final neste checkpoint.
- AF-CCG-06 concluído: consulta one-hop confirmou o arquivo consumidor/importador
  de um módulo alterado. AF-CCG-07 primeira fatia concluída: `ReviewedJobExecutor`
  inclui esses impactos no pacote do revisor após refresh; teste percorreu o
  fluxo CLI com adaptadores simulados. Erro/ausência do CCG é dado explícito e
  não bloqueia revisão.
- Validação: suíte geral AgentFlow **952 passed, 1 skipped** em 623,67 s;
  integração CCG/Git-Aware Review focada **4 passed**. CCG original: **83
  unittest tests passed**. `git diff
  --check` sem erros. Checkout CCG original manteve `git status` limpo.
- Próximo: AF-CCG-08, consultas ACR/ASE contextuais sobre o core único. Depois,
  AF-CCG-09 integrações ACP/ASD sem dependência de protocolo no core. A suíte
  usa runner/adaptadores locais controlados; não constitui inferência real nem
  homologação de provider.

## Checkpoint ASE/ACP — 2026-11-25

- `specialist_memory.py` persiste candidatos e transições de conhecimento no
  SQLite operacional; somente checkpoint APL íntegro e política identificada
  promovem alegações específicas. Origem, perfil/versão, projeto/run/tarefa,
  contexto por digest, estratégia, resultado, tecnologia, limitações e evidência
  ficam vinculados. Promover entre projetos exige testemunha APL independente.
- Versões anteriores são substituídas sem apagar histórico; contradição bloqueia
  promoção; evidência indisponível ou alterada marca `STALE`. Recuperação seletiva
  injeta referências compactas no `SharedContextRegistry` e no runner da tarefa.
  Candidatos e experiências obsoletas não são oferecidos como conhecimento.
- Perfis iniciais agora têm conhecimento contextual e critério de qualidade por
  especialidade. `AutonomousRuntime` exige validador para critérios declarados;
  composição conflitante de capacidades é recusada. O mesmo agente pode receber
  especializações temporárias distintas via `SubagentDispatcher` existente.
- ACP v1 iniciou com mensagens internas tipadas/versionadas, bytes determinísticos,
  digest, fallback completo, referências de contexto por SHA-256 e escopo. Não
  altera MCP JSON-RPC nem afirma economia de tokens sem medição.
- Testes focados ASE/ACP/arquitetura: **27 passed**; concorrência da memória:
  **13 passed** na rodada específica. Suíte geral final: **948 passed,
  1 skipped** (610,79 s, nenhuma falha).
- Ajuste posterior: o runtime só recupera memória quando dispõe do store APL
  para revalidar evidências; sem ele, registra indisponibilidade e entrega zero
  referências. Rodada focada final ASE/ACP/runtime/arquitetura: **28 passed**.
- Próximas tarefas ACP: negociação interna de versão, integração pontual no
  runtime e medição de custo/latência antes de transmitir forma compacta.

## Checkpoint ACR/ASE — 2026-11-25

- `capability_mcp.py` executa MCP stdio configurado com negociação em ordem,
  schema de argumentos suportado, sessão ACR e revalidação APL antes do envio.
  Ferramenta fora da sessão, revogada, indisponível ou sem autorização é negada.
- Journal append-only `acr_mcp_call_events` no SQLite operacional registra
  `PENDING`, `RUNNING`, `SUCCEEDED`, `FAILED` ou `UNKNOWN_OUTCOME`, identidade,
  digest de argumentos/resultado e motivo, sem payload sensível. `LiveEventBus`
  registra início, falha, êxito, incerteza e replay bloqueado. Mesmo ID de
  operação não é executado duas vezes; timeout após envio permanece incerto.
- Não há garantia de exatamente uma execução fornecida por MCP genérico.
  Sem prova de idempotência/reconciliação, não se repete chamada ambígua.
  Ferramentas internas de CLIs sem restrição verificável permanecem fora do
  isolamento efetivo do ACR.
- ASE inicial em `specialist_engine.py`: nove perfis versionados e neutros em
  relação ao provedor, composição dinâmica e requisitos passados ao ACR;
  `AutonomousRuntime` usa o `SubagentDispatcher` anterior.
- Testes focados ACR/ASE/Worker/MCP/arquitetura: **35 passed**. Suíte geral
  final: **938 passed, 1 skipped** (627,26 s, nenhuma falha). Próxima tarefa ASE: memória validada por evidências e
  composição de restrições/validações por execução.
  Após proteger o fechamento do stdin de servidor encerrado, rodada focada
  ACR/ASE/Worker/MCP/arquitetura: **30 passed**.

## Decisão local e transição para ACR

A decisão do proprietário remove autenticação própria de CLI/MCP stdio. Clientes
da mesma conta do sistema operacional compartilham acesso aos dados locais; não
há isolamento entre eles. APL continua autorizando ações de execução. O bloqueio
de identidade MCP do checkpoint anterior foi revogado. Observabilidade 2.0 passa
à validação final dos requisitos funcionais; em seguida começa o catálogo ACR.

### Checkpoint validado

Observabilidade 2.0 concluída para o contrato local: eventos, heartbeat, estado,
narrativa, correlação APL/revisão, métricas medidas, retenção e reconexão.
Suíte geral antes do ACR: **922 passed, 1 skipped**; testes focados atuais
de observabilidade, Worker/MCP, arquitetura e ACR: **21 passed**.
Suíte geral durante o ACR: **925 passed, 1 skipped** (613,98 s, nenhuma falha).
O teste de roundtrip da configuração foi acrescentado após a coleta dessa
suíte e passou na rodada focada posterior (**28 passed** com ACR, configuração,
observabilidade, Worker/MCP e arquitetura).

ACR iniciou `capability_router.py`: catálogo de agentes da descoberta existente,
skills explicitamente apontadas e MCP/ferramentas externas declarados. Entradas
declaradas sem sondagem permanecem `unknown`. Seleção filtra disponibilidade,
compatibilidade e escopo, mas não concede autorização; APL/adaptador continua
responsável no ponto de uso. MCP expõe `agentflow_capabilities`.
`select_for_task` registra decisão consultiva no `LiveEventBus`, preservando
`authorized=False`. Próxima tarefa: fontes configuradas, requisitos por tarefa
e integração com o ponto efetivo de execução APL/adaptadores.

Fonte configurada adicionada: `preferences.skill_paths`, `mcp_servers` e
`external_tools` no `GlobalConfig` são persistidas em TOML e alimentam
`agentflow_capabilities`. Skills só ficam disponíveis quando o `SKILL.md`
explicitamente indicado existe; MCP/ferramentas apenas declarados continuam
`unknown`. Teste de roundtrip da configuração aprovado. Próxima tarefa:
verificação operacional dessas fontes e integração de seleção à execução.

### ACR — sessão operacional parcial

`CapabilityRouter.refresh` verifica SKILL.md e executáveis locais sem rodar
ações de ferramenta. Servidores MCP configurados permanecem `unknown` porque
os nomes atuais não carregam comando/transporte para negociação. `CapabilitySession`
revalida seleção, escopo e autorização fornecida pela composição no momento da
ação controlada; suporta solicitação dinâmica, revogação e detecção de remoção.
`AutonomousRuntime` injeta a sessão no runner de tarefas com requisitos e nega
quando não há verificador. Eventos de pedido, negação, revogação e indisponibilidade
usam `LiveEventBus`. Testes focados Worker/MCP/runtime/arquitetura/ACR:
**25 passed**. Ferramentas internas de CLIs sem interface de restrição continuam
fora do isolamento efetivo do AgentFlow. Integração com store APL real e
negociação MCP ainda pendentes; ACR e ASE não estão concluídos.

`APLCapabilityAuthority` foi acrescentado depois: lê o store APL existente a
cada uso, rejeitando execução/tarefa bloqueada, operação ausente, expiração,
escopo excedido ou executor divergente. `AutonomousRuntime` compõe essa
autoridade quando recebe o store. Teste com SQLite APL passou, incluindo
revogação entre duas chamadas de ferramenta. Negociação MCP segue pendente.

Negociação MCP stdio explícita foi implementada depois: comando local em
`preferences.mcp_commands`, `initialize` e `tools/list` com timeout, sem chamada
de ferramenta. `refresh()` invalida ferramentas removidas. Servidores sem
comando permanecem desconhecidos. Testes focados de ACR/configuração/MCP/
arquitetura: **28 passed**. Invocação MCP por tarefas e restrição de ferramentas
internas de CLIs permanecem pendentes.

Suíte geral no checkpoint atual: **930 passed, 1 skipped** (612,35 s,
nenhuma falha). ACR continua parcial; próximo trabalho é despachar ferramentas
MCP por sessão controlada com verificação APL no uso e recuperar falhas sem
repetição insegura. ASE aguarda conclusão operacional do ACR.

## Histórico: Observabilidade 2.0 — primeira fatia (2026-11-24)

## Histórico: Observabilidade 2.0 — continuação

### Checkpoint de correlação e métricas

- `correlations()` vincula eventos a operações APL, digest de evidência e eventos de revisão pelos journals existentes, sem copiar payloads. `agentflow_observation` inclui esses vínculos.
- `metrics()` expõe contadores derivados por agente; tokens e custo medidos permanecem nulos sem medição confiável. MCP acrescenta `agentflow_agent_metrics`.
- Testes focados e arquiteturais: **18 passed**. Suíte geral: **922 passed, 1 skipped** (613,00 s, nenhuma falha).
- **Registro histórico substituído pela decisão local acima:** o incremento foi considerado parcial enquanto se exigia autenticação MCP. Esse requisito foi removido; não há isolamento entre clientes da mesma conta.

- `LiveEventBus` agora oferece retenção configurável por execução, limpeza incremental de prefixo, sequência estável, `first_available_seq` e `cursor_expired`. Eventos terminais, revisão e recuperação bloqueiam a remoção do prefixo para preservar evidência; por isso o limite é uma meta, não teto rígido.
- O WorkerPool atualiza heartbeat durante tarefas longas em thread própria, independente de cliente MCP. Consultas derivam saúde `active`, `late`, `disconnected` ou `ended` do heartbeat persistido, sem alterar estado de tarefa após um único atraso.
- `state()` combina eventos com tabelas WorkerPool/Worker Independente. `narrative()` só apresenta marcos conhecidos e inclui a sequência de evidência. MCP acrescenta `agentflow_observation`; `agentflow_events` mantém eventos íntegros para evitar perda por deduplicação.
- Testes focados de retenção, cursor, papéis, narrativa, reinício e heartbeat: 12 aprovados junto com Worker/MCP. Suíte completa: **921 passed, 1 skipped** (612,95 s, sem falhas).
- Limites: eventos de APL/revisão que não são emitidos no `LiveEventBus` não aparecem como narrativa; estado de papéis sem evento suficiente fica desconhecido. A retenção não remove eventos essenciais. Próxima tarefa: correlação completa com journals APL e política de acesso em consultas de observabilidade antes de declarar o incremento concluído ou avançar ao ACR.

O `LiveEventBus` existente ganhou página por cursor (`next_seq`, `has_more`)
e validação de limites; MCP expõe os metadados sem mudar o formato dos eventos.
O cursor aponta para a última sequência entregue, inclusive após reinício.
Heartbeats operacionais, retenção com detecção de lacunas, estado multiagente,
correlação, métricas e narrativas verificáveis permanecem pendentes.

Solicitação de referência: evolução A–M recebida em 2026-11-23. Este documento
registra entregas verificáveis e trabalho restante. A plataforma completa ainda
não está implementada. As restrições históricas de fases não impedem a evolução
solicitada; as invariantes de integridade e compatibilidade continuam vigentes.

> [!NOTE]
> Para o inventário funcional consolidado das 20 áreas, classificação e
> prioridades atuais, consulte [functional-status.md](functional-status.md).

## Consolidação 2026-11-24 — Integração Operacional Ponta a Ponta (P1)

- `AutonomousRuntime` (`src/agentflow/autonomous_runtime.py`) integra `WorkerPool`, `SubagentDispatcher`, `execute_with_fallback`, `LiveEventBus`, `CommunicationOptimizer` e `SharedContextRegistry`.
- `worker.py` emite eventos estruturados no `LiveEventBus` durante execução de comandos gerenciados.
- `mcp_server.py` expõe `agentflow_events` (com `CommunicationOptimizer` e cursor `since_seq`) e `agentflow_context_deltas` (com cursor `since_version`).
- Validado com `tests/test_p1_autonomous_execution.py` (**5 passed**) e `tests/test_end_to_end_p1_integration.py` (**1 passed**) usando executores simulados e subprocessos locais.
- Suíte completa (`pytest -q --tb=short`): **918 passed, 1 skipped** (0 falhas).
- Verificação de CLIs reais (`agentflow agents`): `antigravity` (`agy.exe` `1.5.16`) detectado com `autenticação=unknown` e `modelos=unsupported`; `codex`, `claude-code`, `gemini` e `opencode` `unavailable`. Inferência real com modelos externos permanece pendente de autenticação/homologação.

## Consolidação 2026-11-24 — Integração da Configuração Global no `start`

- Identificado e corrigido gap P0: `agentflow start` (`role_mode` em `src/agentflow/cli.py`)
  agora carrega `load_global_config()` e aplica `orchestrator`, `worker_default`
  e `adversarial` quando não há flags explícitas na CLI, preservando a
  imutabilidade de operações já configuradas no SQLite.
- Validado com `pytest -q tests/test_global_config.py` (**6 passed**).

## Incremento E–G — revisão Git e primeiro ciclo de correção

Referência: [ADR 0026](decisions/0026-git-aware-review-and-corrections.md).
Os incrementos anteriores permanecem disponíveis. Não houve commit/push,
instalação de dependências, alteração do protótipo ou regeneração do baseline
de dívida arquitetural.

### Comportamento entregue

- Baseline por tarefa com HEAD/ref, identidade do repositório, hash bruto do
  índice, entradas staged e hashes/conteúdo do working tree e untracked.
  Capturas duplicadas verificam estabilidade. Diffs identificam adição,
  modificação, remoção e renomeação exata, separando working tree e índice.
- Lease reutiliza o lock Git existente. Alterações preexistentes no escopo
  bloqueiam o executor antes de qualquer implementação. Arquivos já aprovados
  da mesma execução podem ser reutilizados com identidade exata. Alterações
  fora do escopo, concorrentes ou sem autoria segura bloqueiam correções.
  Arquivos ignorados pelo Git dentro do escopo também bloqueiam: sua preimagem
  não está na baseline normal. Caches operacionais conhecidos são excluídos.
- Contexto incremental inclui diffs, símbolos Python alterados, imports locais,
  contratos, testes pertinentes, critérios e resultados de gates. O revisor pode
  pedir arquivos adicionais em até duas expansões; limites não cortam evidência
  silenciosamente. Não depende de Codex nem de Code Context Graph.
- O revisor selecionado usa o adaptador/runtime existente em sessão própria.
  Respostas v1 têm estados `APPROVED`, `CORRECTIONS_REQUIRED`, `BLOCKED`,
  `INCOMPLETE` e `FAILED`. Findings exigem ID, caminho, linhas, severidade,
  citação verificável, descrição, impacto, sugestão, confiança e resolução.
  O Core gera ID estável e rejeita âncoras inventadas. Âncora válida prova
  proveniência do trecho, não a correção semântica de toda conclusão do modelo.
- O executor escolhido recebe findings e devolve edições JSON com hashes
  anteriores. Só arquivos existentes atribuíveis à tarefa e citados em findings
  podem ser corrigidos automaticamente. Publicação verifica estado integral,
  preimagens e autorização; preserva índice/refs. Em seguida executa gates e
  revisão nova. Aprovação sem gates independentes aprovados não conclui tarefa.
- Pendências, motivos, findings e recibos voltam ao observador/orquestrador
  existente. Limites controlam correções, chamadas, tempo, payload local e
  ausência de progresso, também respeitando duração/tentativas do grant.

### Configuração, persistência e recuperação

Novos pedidos por papéis usam revisão automática por tarefa. A escolha do
revisor já persistida é reutilizada; não há nova seleção nem aprovação humana
entre correções. A política integra a identidade do pedido/contrato.

```shell
agentflow start "Implementar objetivo" --orchestrator-agent antigravity --executor-agent gemini --reviewer-agent same --review-max-corrections 2
agentflow start "Outro objetivo" --review-mode off
agentflow apl run-status --path caminho/do/projeto --run-id ID
agentflow review-status --path caminho/do/projeto --operation-id ID-DA-TAREFA
agentflow apl run-resume --path caminho/do/projeto --run-id ID
```

Outras flags: `--review-max-calls`, `--review-max-seconds`,
`--review-max-payload-bytes` e `--review-no-progress-limit`. Pedidos v8 sem
política de revisão mantêm IDs, digest e comportamento na retomada. Não se
ativa revisão retroativamente. Mudança do código do motor invalida a retomada
de um contrato que fixou outra implementação; o histórico fica preservado.

Migração aditiva v9 no SQLite existente, backup-first e transacional, persiste
sessões/eventos append-only ligados ao run/ciclo/job/operação oficiais, baseline,
papéis, contexto, fingerprints, findings, publicações, gates, uso e resolução.
Intenção e resultado de chamadas/publicação usam o journal idempotente anterior.
Não há nova fila nem outra máquina de estados para tarefas.

Cache de aprovação exige operação, estado atual, contexto, política, agentes e
implementação exatos. Dependências capturadas entram no fingerprint; mudanças
invalidam conservadoramente. Resultado durável não gera outra inferência.
Após crash com intenção sem resultado ou publicação não confirmada, retomada
preserva `unknown`, sem repetir executor ou aplicar correção novamente.
`review-status` é somente leitura e mostra chamadas pendentes. Reconciliação
automática de todas as fases incompletas ainda não foi implementada.

### Evidências e limites operacionais

O teste ponta a ponta usa CLIs simulados em subprocessos reais do LocalRuntime,
Git e SQLite reais e gates pytest de um projeto sintético: Antigravity planeja,
Gemini executa, Claude Code encontra o problema, Gemini devolve correção,
gates e nova revisão aprovam e Antigravity recebe o resultado. Repetição não
gera novas chamadas. Isto valida o protocolo e a integração, não homologa
inferência real de nenhum fornecedor.

Diagnóstico somente leitura em 2026-11-23: Codex 0.171.0 respondeu ao status de
login, mas não está nas versões homologadas pelo adaptador existente;
Antigravity 1.5.15 está acessível e anuncia flags headless, porém autenticação
permanece desconhecida por falta de interface suportada de verificação.
Gemini, Claude Code e OpenCode não foram encontrados. **Inferência real não
foi realizada**: não havia combinação com autenticação e suporte operacional
confirmados; as recusas de versão e os limites de autorização foram preservados.

Limitações deliberadas: lease cooperativo não é isolamento de filesystem;
processos externos podem escrever sem respeitá-lo. Publicação é atômica por
arquivo, não por conjunto/SQLite/Git. Janelas incertas bloqueiam sem rollback.
Arquivos binários, grandes, sensíveis conhecidos, links, submódulos e conflitos
exigem tratamento fora deste corretor. Renomeação com conteúdo alterado é
representada por remoção/adição. Correção de índice e restauração de removidos
não são automáticas. Contexto de outras linguagens é textual/local.
Sondagens usam a configuração restrita do provedor Git existente. Normalização
CRLF/LF dependente apenas de configuração global pode aparecer como alteração
preexistente; o motor bloqueia sem reescrever arquivos ou editar configuração.
Os repositórios sintéticos fixam `core.autocrlf=false` localmente para tornar
essa condição explícita e os resultados reproduzíveis.
Chamadas/bytes/segundos são métricas locais; não equivalem a tokens medidos ou
teto financeiro do provedor. Modos marco/sob demanda/adaptativo, reconciliação
de unknown, métricas verificáveis de tokens e homologação operacional controlada
são próximas prioridades. Worker independente, MCP e Communication Optimizer
não foram antecipados.

Validação em Windows/Python 3.13: rodada focada com **66 aprovados**, em
361,04 segundos; teste adicional de confidencialidade staged com **1 aprovado**.
Os dois testes adicionais de fonte ignorada passaram; a verificação final de
proteções/publicação e ponta a ponta terminou com **19 aprovados**, em 66,80s.
Comandos reproduzíveis:

```shell
.venv/Scripts/python.exe -m pytest -q tests/test_code_review_flow.py tests/test_git_change_tracker.py tests/test_execution_roles.py tests/test_architecture_boundary.py tests/test_phase5_schema.py --tb=short
.venv/Scripts/python.exe -m pytest -q
.venv/Scripts/python.exe -m pytest -q tests/test_git_change_tracker.py tests/test_code_review_flow.py::test_real_runtime_end_to_end_review_correct_gates_re_review_and_orchestrator
```

Suíte geral final: **902 aprovados e 1 ignorado**, em **758,56 segundos**
(12min38s), sem falhas. A primeira rodada ampla também passou, com 900 aprovados
e 1 ignorado, antes dos dois novos testes de fonte ignorada. O auditor preserva
zero ciclos e as dez exceções anteriores; `tests/architecture_baseline.json` e
o protótipo não foram alterados. `git diff --check` passou. A proteção final
de publicação reutiliza também a política canônica de caminhos do provedor
existente; sua rodada focada acima inclui esse último ajuste.

## Incremento B — registro da entrega anterior

Referência: [ADR 0025](decisions/0025-execution-roles-and-delegation.md).
O primeiro incremento foi preservado. `agentflow start` descobre agentes e exige
orquestrador, executor e revisor antes de inferência. Em TTY há perguntas; sem
TTY há flags ou estado persistido `AWAITING_CONFIGURATION`, com opções em JSON.
O revisor sugere `same`, com a mesma seleção do orquestrador. Flags de papéis
em `run` também ativam o fluxo; o `run` legado permanece compatível.

Escolhas completas/parciais ficam no SQLite existente, com migração aditiva v8,
backup e rollback. Persistem agente/versão/API/executável, capacidades declaradas,
modelo pedido, disponibilidade e fonte. A configuração completa é imutável e
integra o digest da política do contrato local. Retomada não pergunta respostas
já registradas nem troca agentes/modelos; revalida as identidades. O manifesto
antigo de executor continua compatível.

O orquestrador selecionado usa o planejador existente, produz tarefas tipadas e
recebe o plano executável. O controlador APL anterior delega ao executor,
coleta recibos/handoffs e executa gates independentes. O resultado persistido e
as evidências voltam ao orquestrador antes da próxima tarefa. Decisões versionadas
`CONTINUE`/`BLOCK` são validadas e registradas; não dispensam gates nem ampliam
autorização. Mesmo agente em vários papéis usa processos headless separados.
Nesta entrega anterior, o revisor era apenas configurado; o incremento E–G
acima passa a executar a revisão incremental.

Padrão nativo é permitido sem atestação completa. Modelos manuais suportados podem
ficar `configured-unverified`; observação desconhecida é aceita nesse novo
caminho, divergência conhecida bloqueia. Gemini aceita modelo explícito com
provider `native`, sem alegar fornecedor efetivo. A API legada conserva a recusa
anterior. Codex conserva suas versões/limitações anteriores. Catálogo anunciado
ou configuração não comprovam acesso nem homologação real.

```shell
# Perguntas em TTY; espera persistida sem TTY:
agentflow start "Implementar o objetivo"

# Exemplo com CLIs instalados e acessíveis:
agentflow start "Implementar o objetivo" --orchestrator-agent antigravity --executor-agent gemini --reviewer-agent same --operation-id exemplo-b

# Configurar sem inferência, depois continuar com a mesma entrada/chave:
agentflow start "Implementar o objetivo" --orchestrator-agent antigravity --executor-agent gemini --configure-only --operation-id exemplo-b

# Modelo Gemini pedido explicitamente, sem alegar provider efetivo:
agentflow start "Outro objetivo" --orchestrator-agent antigravity --executor-agent gemini --executor-provider native --executor-model ID-DO-MODELO

agentflow apl run-status --path caminho/do/projeto --run-id ID
agentflow apl run-resume --path caminho/do/projeto --run-id ID
```

`--tasks-file`/`--plan-dir` continuam disponíveis. Sem objetivo, `start` usa
`TASKS.json` e o marco ativo. Repetir entrada/chave reutiliza a configuração;
outra entrada com a mesma chave é conflito. `run-status` mostra os papéis e
`orchestrator_seconds` nos ciclos configurados.

Intents são persistidos antes da inferência. Resultados confirmados são
reaproveitados; intents sem resultado permanecem ambíguos e não são reemitidos
automaticamente. Uma interrupção entre checkpoint e decisão não reexecuta a
tarefa. Versão/capacidade alterada ou decisão inválida bloqueia, preservando
evidências. A reconciliação de intents ambíguos ainda não tem liberação automática.

O teste ponta a ponta comprova planejamento, duas delegações, gates reais,
retorno ao orquestrador, cache e retomada com subprocessos locais reais que
simulam protocolos de agentes. Há cenários de mesmo agente em papéis diferentes,
bloqueio sem segunda delegação, gates falhos apesar de `CONTINUE`, concorrência,
modelos não atestados, migração/rollback e configuração parcial. Isso não homologa
inferência real. Nenhuma instalação, commit ou push no projeto foi realizado.

Validação final em Windows/Python 3.13: **869 aprovados e 1 ignorado**, em
408,47 segundos. A rodada focada de papéis/seleção/controlador/arquitetura passou
com **103 testes**; os contratos de descoberta/Gemini e demais regressões também
integram a suíte geral. São 20 casos novos de papéis, incluindo parametrizações.
O baseline permanece com dez exceções e zero ciclos; o protótipo legado não foi
alterado. `git diff --check` e os links locais da documentação passaram.

Reprodução da validação:

```shell
.venv/Scripts/python.exe -m pytest -q tests/test_execution_roles.py
.venv/Scripts/python.exe -m pytest -q
```

## Inventário do primeiro incremento e componentes reutilizáveis

O inventário estático cobre todos os módulos de `src/agentflow`, seus imports,
classes, funções, constantes de schemas e documentação. Na captura deste
incremento: 110 módulos Python e 81 documentos Markdown em `docs`. A inspeção
dos fluxos públicos e de suas suítes identifica os pontos abaixo. Inventário
estático não comprova comportamento de integrações reais nem auditoria semântica
exaustiva de todas as combinações de execução.

| Área | Implementação existente a reutilizar | Integração / lacuna |
| --- | --- | --- |
| Composição e CLI | `cli`, `config`, `agents.factory`, `init`, `environment.doctor` | Manter CLI histórica; acrescentar controles de execução com contratos comuns às futuras ferramentas MCP. |
| Agentes | `AgentAdapter`, `LifecycleAgentAdapter`, `ProcessSpec`, `AgentAvailability`, `AgentCapabilities`, `AgentRegistry` | Descoberta agregada adicionada; seleção de papéis ainda pendente. |
| Modelos | `ModelDescriptor`, `ProviderDescriptor`, `ModelSelectionRequest`, observações por tentativa | Reutilizar proveniência e disponibilidade; configuração não prova acesso. |
| Planejamento | `planning.loader`, `task_source`, `task_queue`, `master_plan`, `apl.initial_planning`, `codex_planner` | DAG, marcos e leitura por SHA já existem; separar escolha de planejador/orquestrador e executor. |
| Coordenação | `apl.controller`, `supervised`, `authorized_execution` | Estender APL; preservar identidades canônicas, quotas, fencing e limites. Não criar segundo coordenador em `core`. |
| Processos | `runtime.local`, `windows_job` e contratos de processo | Reutilizar stdin em thread, watchdog, cancelamento, identidade e logs. Sessão nativa e processo independente durável são requisitos diferentes. |
| Persistência | `state.sqlite`, `execution`, `git`, `validation`, `sdd`, `budgets`; stores APL no mesmo SQLite | Usar migrações compatíveis para novos papéis/revisões/métricas. Este incremento não altera schema ou transações. |
| Escolha atual | `execution_selection` e snapshots/observações SQLite por tentativa | O manifesto de executor é imutável e vinculado ao ciclo. Migrar/ampliar por execução sem inventar uma segunda fonte de autoridade. |
| Git | `GitLocalProvider`, `WorkspaceLock`, `GitCoordinator`, `GitStateStore` | Reutilizar worktrees, locks, staging isolado e reconciliação. Falta baseline de revisão HEAD+índice+working tree e atribuição conservadora dos deltas. |
| Aceite | `validation.scheduler`, snapshots, validators e `PlanGateAcceptanceVerifier` | Gates independentes já existem. Aprovação semântica do revisor não os substitui. |
| Recuperação | `apl.failure_recovery`, controller, estado de operações Git e processos | Reutilizar `unknown`, recuperação sem replay cego e limites por assinatura de falha. Correção de finding não equivale automaticamente a retry sem efeito. |
| Autorização avançada | `approval`, `security`, `teg`, `recovery` | Preservar contratos avançados opcionais. Broker/TEG não é servidor MCP e não deve virar pré-requisito de job local. |
| Contexto | Plano Mestre por digest/linhas, handoffs de dependências diretas, snapshots canônicos | Reutilizar referências; ainda faltam registries compartilhados, deltas e comparação por tokenizador. |
| Custos | Políticas de budget e roteamento em `agents.routing*`, `state.budgets`, limites APL | Separar estimativa de custo real e de hard cap do provider; faltam métricas completas do ciclo. |
| Legado | `autonomous-development-runner/` | Preservado integralmente; sem migração implícita. |

O auditor continua encontrando zero ciclos entre pacotes e as mesmas dez
exceções arquiteturais revisadas. A classificação de adaptadores concretos foi
ampliada para incluir Gemini; nenhuma exceção foi acrescentada ao baseline.

## Progresso por fase

| Fase | Estado verificável | Próxima saída necessária |
| --- | --- | --- |
| A | Inventário transversal e pontos de integração registrados; ADR 0024 | Continuar inspeção semântica específica antes de cada mudança de contrato. |
| B | Descoberta, três papéis, respostas parciais, SQLite v8, retomada e `AWAITING_CONFIGURATION` implementados | Ampliar sondagens suportadas de autenticação/catálogos e seleção de múltiplos executores. |
| C | Orquestrador selecionado planeja e decide sobre resultados delegados no APL existente | Replanejamento estratégico automático e escaladas mais amplas. |
| D | Gemini integrado, padrão nativo e modelo manual não atestado no novo fluxo | Sessões nativas recuperáveis e distribuição segura entre múltiplos executores. |
| E | Baselines HEAD/índice/working tree/untracked, diffs, renomeação exata, ambiguidade e fingerprint integrados ao APL | Ampliar suporte conservador a arquivos grandes/binários e reconciliação de conflitos, sem sobrescrever conteúdo alheio. |
| F | Contexto incremental, revisor selecionado, findings ancorados e estados persistidos no SQLite v9 | Ampliar análise de dependências de outras linguagens e homologação operacional. |
| G | Correção por hash, gates, nova revisão, limites, ausência de progresso e pendências ao orquestrador | Reconciliação segura de fases incompletas e consumo verificável por provedor. |
| H | Cache restrito à operação e identidades de conteúdo/contexto/contratos/configuração | Cache seletivo mais eficiente e integração semântica opcional. |
| I | Identidades de processos e recuperação existentes | Worker gerenciado independente, exclusão de instâncias e continuidade após desconexão. |
| J | Pendente | Servidor MCP stdio com protocolo e ferramentas de controle, usando o worker durável. |
| K | Handoffs e leitura seletiva existentes | Registries/dicionários/deltas, validação semântica e comparação de tokens por ciclo. |
| L | Políticas determinísticas de roteamento e budgets existentes | Aplicação por papel com disponibilidade verificada e sem troca silenciosa de seleção. |
| M | Suíte automatizada existente preservada e ampliada | Testes dos novos fluxos completos, concorrência, crash/restart e benchmarks mensuráveis. |

A descoberta é automática em `start` e no fluxo de papéis de `run`. A precedência
histórica de executor no `run` legado continua compatível e não representa
seleção de orquestrador.
Não há ferramentas MCP ou serviço autônomo independente disponíveis só por
existir o inventário. Revisão automática depende do fluxo de papéis configurado
com a política da ADR 0026.

## Uso entregue

```shell
agentflow agents --path caminho/do/projeto
agentflow agents --path caminho/do/projeto --format json
agentflow run --agent gemini "objetivo"
```

`agents` funciona sem repositório inicializado e não escreve configuração ou
estado AgentFlow. Só consulta versões dos adaptadores instalados. Adicionar um
adaptador confiável ao `AgentRegistry` permite inventariá-lo sem modificar o
serviço de descoberta. Não há carregamento automático de plugins externos.

O relatório distingue executável/versão, capacidades declaradas, autenticação
desconhecida, catálogo não suportado e modelo configurado. Os built-ins ainda
não enumeram modelos nesse fluxo. Um hook opcional `discover_models` deve usar
um mecanismo suportado e devolver `ModelDescriptor` com fonte e timestamp;
erros ou dados inválidos ficam inconclusivos, sem catálogo fabricado.

Gemini usa stdin não interativo e `stream-json`, sem mudar permissões, sandbox,
trust ou autenticação nativos. Denials e erros permanecem falhas; limites e
cancelamento pertencem ao runtime existente. Sem configuração manual, vale a
seleção nativa; aliases de `init.model` não são tratados como modelo efetivo
congelado. Só estatísticas que nomeiem um único modelo produzem uma observação
de modelo. Provider continua desconhecido. A fábrica legada recusa seleção
manual sem atestação; o novo fluxo de papéis admite modelo com provider `native`
e observação desconhecida explicitamente registrada, mantendo a recusa de
divergências e de seleção de provider que o CLI não suporta.

## Validação e continuidade

O checkpoint de progresso é este documento junto aos fontes e testes no working
tree; nenhum commit ou push é criado. A suíte anterior terminou com 815 testes
aprovados e 1 ignorado. A validação ampla deste incremento terminou com **848
aprovados e 1 ignorado**, em 376,96 segundos, no Windows/Python 3.13. Após o ajuste
final que permite recuperação de falhas de ferramenta na mesma sessão, os **44
testes focados** de descoberta/Gemini/arquitetura passaram novamente. O teste novo
de recuperação de ferramenta pertence a essa rodada focada. `git diff --check`
passou. A sondagem real somente de versões encontrou Antigravity 1.5.15 e Codex
0.171.0; este último permaneceu não homologado pelas regras existentes. Gemini,
Claude Code e OpenCode não foram encontrados no PATH. Testes simulados não
homologam agentes reais. Não foram iniciados
inferência real, Docker, instalações de dependências ou projetos de terceiros.

PRD/A–M permanece como escopo geral, sem antecipar essas implementações neste incremento.

## Checkpoint de recuperação (Worker Independente + MCP)

Recuperação iniciada em 2026-11-23 após interrupção do Codex CLI durante a implementação do Worker Independente + Servidor MCP.

### Inventário encontrado
- Arquivos modificados: `README.md`, `docs/architecture.md`, `docs/implementation-plan.md`, `src/agentflow/agents/factory.py`, `src/agentflow/apl/authorized_execution.py`, `src/agentflow/apl/codex_planner.py`, `src/agentflow/apl/contracts.py`, `src/agentflow/cli.py`, `src/agentflow/config.py`, `src/agentflow/environment/doctor.py`, `src/agentflow/state/audit.py`, `src/agentflow/state/inspection.py`, `src/agentflow/state/sqlite.py`, `tests/architecture_audit.py`, `tests/test_phase5_schema.py`.
- Arquivos untracked relevantes ao incremento atual: `src/agentflow/worker.py`, `src/agentflow/state/worker_schema.py`, `src/agentflow/mcp_server.py`.
- Verificação inicial: `tests/test_phase5_schema.py` apresentou 1 falha (`test_v4_reader_rejects_future_database_version_without_mutation`: `assert 11 == 10`).

### Lacunas e inconsistências identificadas na inspeção inicial
1. `managed_workers.state_db` concatenava `str(path) + "\0" + run_id` em vez de armazenar apenas o caminho do banco e usar coluna dedicada para o run ativo.
2. `worker.py` executava `main(args)` sincronamente no loop `_serve`, impedindo heartbeat e processamento de comandos `pause`/`cancel` durante execuções ativas.
3. `worker.py` acessava `status["run"]["apl"]` sem tratar runs ainda em `queued` (sem registro APL) e usava `sqlite3.connect(path)` sem `busy_timeout` em pontos do `_serve`.
4. `worker.launch` mantinha `BEGIN IMMEDIATE` aberto durante o spawn do subprocesso, causando deadlock de escrita no SQLite (`worker_start_timeout`).
5. `cli.py` tinha erro de indentação na linha 809 (`if args.apl_command == "run":`).
6. Faltavam testes ponta a ponta de worker independente + servidor MCP stdio com múltiplos clientes.

## Entrega Worker Independente + Servidor MCP (continuidade)

### Alterações realizadas
- `src/agentflow/state/worker_schema.py`: adicionada coluna dedicada `active_run_id TEXT` em `managed_workers` e restrição `CHECK` de estados válidos em `managed_worker_runs.state`.
- `src/agentflow/worker.py`:
  - Removida a concatenação `\0` em `managed_workers.state_db`; `state_db` guarda apenas o caminho do banco e `active_run_id` guarda o run ativo.
  - Liberada a transação `BEGIN IMMEDIATE` antes de iniciar o subprocesso em `launch()`, eliminando o deadlock no SQLite.
  - `_serve()` agora executa `start` e `resume` em `threading.Thread` para manter o loop principal ativo atualizando `heartbeat_at` e processando `pause`/`cancel`.
  - `_connect(path)` (com `busy_timeout=10000`) padronizado em todo o `_serve()`, e `inspect()`/`command()` tratam graciosamente runs ainda sem registro em `apl_authorized_runs`.
- `src/agentflow/cli.py`: corrigida a indentação em `if args.apl_command == "run":`.
- `tests/test_phase5_schema.py`: corrigida asserção de versão futura (`11` preservado sem mutação).
- `tests/test_worker_and_mcp.py`: adicionados testes reais com subprocessos para schema, idempotência de `worker.launch`, sobrevivência do worker após encerramento do cliente e handoff entre dois clientes MCP stdio distintos.

### Validação da Task-93 e limitações de ambiente
- `pytest -q tests/test_apl_security_boundary.py tests/test_architecture_boundary.py tests/test_worker_and_mcp.py`: **21 passed**.
- `pytest -q` (suíte completa): **905 passed, 1 skipped**, com 1 falha isolada de ambiente em `tests/test_codex_skill_integration.py::test_objective_run_persists_cycle_and_delegates_to_existing_apl_runner` (`Codex CLI não encontrado` no PATH).
- Sondagem real de agentes (`agentflow agents --format json`): `antigravity` 1.5.15 disponível com autenticação desconhecida; `codex`, `claude`, `gemini` e `opencode` ausentes no PATH. Inferência real não realizada.
- Próximo incremento pendente no plano: **Live Execution Observability** e **Communication Optimizer** (itens K/L da tabela A–M).

## Configuração Global de Agentes e Modelos (`init` + `config`)

- [global_config.py](../src/agentflow/global_config.py): persistência global atômica em TOML (`%APPDATA%\AgentFlow\config.toml` no Windows; `${XDG_CONFIG_HOME:-~/.config}/agentflow/config.toml` no Linux), com suporte a orquestrador, worker padrão, limite de concorrência, política de distribuição, subagentes especializados, agentes adversariais, fallback e preferências, rejeição de segredos em texto puro e migração v0 -> v1.
- [cli.py](../src/agentflow/cli.py): `agentflow init` detecta configuração global existente (oferecendo manter ou alterar em modo interativo, e reutilizando automaticamente com `--non-interactive` / `--keep-global`); adicionado `agentflow config` (`show`, `set`, `check`, `reset`, `wizard`).
- [test_global_config.py](../tests/test_global_config.py): **5 passed**; combinado com `test_apl_security_boundary.py` e `test_architecture_boundary.py`: **22 passed** em 20,71s.

## Complemento de execução CCG/EGM/ACP/ASD — 2026-11-25

- Reconciliados `docs/requirements/ccg.md`, `egm.md`, `communication.md` e
  `index.md` com o complemento do roadmap sem alterar IDs ou critérios
  AF-CCG/AF-EGM/AF-COM. A ordem topológica agora permite AF-CCG-08, AF-EGM-01..03,
  ASD e transporte ACP de CCG em paralelo; somente ACP+ASD completo depende de
  AF-COM-02.
- `ccg_integration.py` e `autonomous_runtime.py`: consulta CCG selecionável por
  tarefa (`search`, `context`, `dependencies`, `impact`, `status`), com capacidade
  específica ACR e revalidação APL quando sessão existe. CCG pode codificar
  resultado selecionado como ACP v1 com `ContextReference` para
  `SharedContextRegistry`; resolução verifica escopo/digest. Não foi exercitada
  inferência externa.
- `semantic_dictionary.py`: base ASD versionada por escopo, digest determinístico,
  herança, conflito explícito/override e fallback para termo/digest ausente.
  Persistência e recuperação operacional, integração ACP+ASD e invalidação
  entre escopos continuam pendentes; AF-COM-02 permanece IN_PROGRESS.
- `review/egm.py`: Goldfish recebe somente paths/exports e snapshots de artefatos
  com digest; não recebe conclusões/handoff interpretativo do executor. O teste
  de marcador grava texto sintético em contexto privado e referência de memória,
  recria runtime no mesmo run e verifica ausência no callback/pacote/handoff.
  Isso comprova filtro do AgentFlow e recuperação local, não uma sessão limpa ou
  memória oculta em provider; AF-EGM-01..03 permanecem IN_PROGRESS.
- Testes focados finais: **19 passed** (`test_egm_review.py`,
  `test_semantic_dictionary.py`, `test_ccg_integration.py`,
  `test_compact_protocol.py`). Suíte completa: **965 passed, 1 skipped** em
  **630,67 s**. Nenhum agente/provider real foi invocado.
- Não há instrumento de tokenizer/custo integrado nesta fatia; economia de
  tokens não foi medida nem estimada.

## Checkpoint funcional EGM/ASD e CCG — 2026-11-25

### Entregue e estado

- AF-COM-02: `SemanticDictionaryRegistry` agora persiste versões imutáveis no
  SQLite operacional, por escopo/ID, com digest canônico, ponteiro ativo
  recuperável, herança/conflitos/override, consulta por digest e detecção de
  corrupção. ACP+ASD mantém fallback ACP completo diante de versão, termo,
  contexto ou reconstrução semântica indisponível. `AutonomousRuntime` monta o
  registro na base operacional existente.
- AF-CCG-08: busca/contexto/dependências/impacto/status agora têm teste runtime
  selecionável por tarefa; capacidade específica ACR/APL é revalidada e a
  consulta autorizada chega ao worker. Teste inclui as cinco operações e a
  suíte adjacente já cobre negação antes do dispatch. AF-CCG-08 está
  `VERIFIED` localmente.
- AF-CCG-09: consulta autorizada CCG pode ser transportada por ACP+ASD e
  referência SharedContext; sucesso/fallback estão cobertos de ponta a ponta por
  `test_ccg_acp_asd_query_roundtrip_and_complete_fallback`. AF-CCG-09 está
  `VERIFIED` para a integração exercitada. AF-CCG-08 também está `VERIFIED`
  localmente, com consultas runtime para as cinco operações e cobertura de
  autorização/negação.
- AF-EGM-04..06: relatórios estruturados persistidos em LiveEventBus, classificação
  adaptativa selecionando estágios/rubricas, findings com severidade/confiança/
  evidência/impacto/sugestão/condição objetiva e fan-out/fan-in determinístico.
  Verificados por callbacks locais simulados. AF-EGM-07 permanece `IN_PROGRESS`:
  `to_code_review_response` mapeia para o contrato Git Review existente, mas a
  chamada ainda não está ligada ao ciclo automático de correção/gates.
- AF-EGM-01..03 seguem `IN_PROGRESS`. Codex solicita sessão `--ephemeral`; Claude
  usa `--no-session-persistence`; os adaptadores não usam resume e registram
  somente hash de identidade, mecanismo/escopo e evidência de controles locais.
  Isso não prova ausência de memória interna opaca do provider. Provedores sem
  evidência ficam `unverified`.

### Validação executada

- Foco EGM/ASD/CCG/ACP/Code Review/adaptadores: **62 passed** em 189,49 s —
  `test_ccg_integration.py`, `test_egm_review.py`, `test_semantic_dictionary.py`,
  `test_compact_protocol.py`, `test_codex_adapter.py`,
  `test_apl_codex_planner.py`, `test_code_review_flow.py`.
- Regressão de handoff/runtime/recuperação/ASE/arquitetura: **91 passed** em
  15,73 s — `test_handoff.py`, `test_p1_autonomous_execution.py`,
  `test_state_recovery.py`, `test_apl_authorized_execution.py`,
  `test_specialist_engine.py`, `test_specialist_memory.py`,
  `test_architecture_boundary.py`.
- Após essa rodada, nova cobertura das cinco operações runtime CCG passou (**1
  teste parametrizado**) e regressão ACP/ASD/CCG passou (**16 passed** em
  4,36 s). Regressões EGM após inclusão de rubricas por estágio: **11 passed**
  em 1,47 s. Compilação `py -3.13 -m compileall -q src/agentflow` e
  `git diff --check` concluídos sem erro.
- Codex CLI local detectado em `0.172.0`, fora das versões testadas pelo
  adaptador. Execução real foi recusada pela política da ferramenta; não foi
  contornada. Portanto, não houve inferência/homologação real de provider.
- Sem tokenizer confiável integrado, economia de tokens não foi medida.
  Fallback mantém o envelope completo para preservar semântica; payload de
  referência é uma capacidade de transporte, não alegação de redução de bytes.

Nenhum commit, push ou merge foi criado. O working tree preexistente foi
preservado; mudanças deste checkpoint permanecem nele.

## Checkpoint AF-EGM-07 operacional — 2026-11-25

- `GoldfishGitReviewClient` foi ligado como adaptador do cliente de análise do
  `ReviewedJobExecutor`. Mantém os limites, triagem, deduplicação, classificação,
  ownership, executor de correção, revalidação APL, gates e publicação existentes.
  Não foi criado motor, fila ou persistência paralela.
- Relatórios Goldfish brutos, respostas e decisões de triagem ficam em eventos
  do ReviewJournal existente com chaves idempotentes; riscos residuais também
  ficam persistidos. LiveEventBus permanece observabilidade sujeita a pruning,
  não fonte de durabilidade/recuperação.
- A revisão inicial recebe somente snapshots selecionados, sem conclusões do
  executor nem findings prévios. Após uma correção publicada, revisão focalizada
  recebe apenas findings Goldfish anteriores. Execução com resultado externo
  desconhecido não é repetida na retomada.
- Testes focados desta entrega: **6 passed** em 57,64 s para ciclo vertical,
  recorrência/risco residual, interrupção após publicação (com e sem Goldfish),
  conversão estruturada e política de versão Codex. São adaptadores/subprocessos
  sintéticos; não houve inferência real de modelo.
- Regressão ampliada: **119 testes passaram**; duas parametrizações de teste
  antigo falharam apenas porque esperavam a classificação `no_progress` antes da
  nova classificação de recorrência. A asserção foi atualizada para aceitar
  ambos os limites e as duas parametrizações passaram em execução isolada; o
  cenário E2E também passou novamente após adicionar a asserção de ausência do
  caminho absoluto do projeto. Compilação e `git diff --check` passaram.
- O teste ponta a ponta preserva conteúdos e estados staged, unstaged e
  untracked preexistentes enquanto executa correção autorizada; Goldfish usa
  workspaces temporários distintos que são descartados ao final. Isso comprova
  caminhos locais e não prova isolamento do sistema operacional/provedor.
- Codex CLI 0.172.0 anuncia localmente `--ephemeral`, JSONL e `--output-schema`,
  com `exec resume` explícito. As release notes oficiais registram que `exec
  resume` passa a restaurar permissões de sandbox, diretório de trabalho e raízes
  do workspace salvos. Esse caminho não é usado pelo EGM efêmero, mas eventos e
  saída estruturada não foram exercitados com execução real. A versão permanece
  fora da allowlist testada, sem alteração de política.
- AF-EGM-07 passa a `VERIFIED` localmente; AF-EGM-01..03 continuam em andamento
  quanto à homologação de adaptadores reais e garantias internas opacas. AF-EGM-09
  avançou a `IMPLEMENTED` no limite AgentFlow: o prompt não contém caminho
  absoluto do projeto, o cliente usa workspace temporário separado e correções
  são publicadas pelo executor/APL. Não é `VERIFIED`, pois workspace temporário
  não equivale a confinamento do processo nem controla ferramentas internas do
  provider. AF-CCG-08/09 e AF-COM-02 permanecem inalterados.
- O checkout não contém `docs/requirements/git-review.md` nem `apl.md`; a
  rastreabilidade remete aos contratos existentes na ADR 0026, `platform.md` e
  módulos APL, sem inventar especificações ausentes.

## Checkpoint certificação Codex e integrações EGM — 2026-11-25

- Codex CLI 0.172.0 foi certificado em fixture descartável, sem alterar configuração/permissões globais. Foram observados stdin em `exec --ephemeral --json -`, JSONL (thread/turn/item), retorno estruturado, duas identidades de thread distintas, erro de schema e cancelamento do processo após `thread.started`; uma execução adicional passou pelo CodexCLIPlannerAdapter/LocalRuntime. A allowlist permanece ativa e agora inclui explicitamente 0.172.0. `exec resume` não foi usado. Cancelamento foi exercitado no processo; recuperação por sessão não é suportada pelo adaptador e continua conservadora no APL.
- Evidências sanitizadas: `docs/evidence/codex-cli-0.172.0/`; paths de fixtures e IDs brutos de thread foram removidos/substituídos por hashes.
- Tentativa real EGM: Elephant produziu especificação/tarefas válidas; ciclo/run persistidos e uma tarefa real despachada. Git Review foi bloqueado por `review_ambiguous_authorship`; APL retornou `evidence_evaluation_inconclusive`, `effects_possible` e bloqueou retry. Leitura read-only do ReviewJournal mostra baseline HEAD/index estável, arquivo de config preexistente, mudança `src/retry_policy.py` marcada `executor_candidate` e três arquivos novos fora do escopo marcados `ambiguous`; estes últimos são o gatilho observável, mas seu autor externo não é provado. Não houve Goldfish, finding, correção, gates ou ReviewJournal além de executor_result/snapshot/final. Evidências sanitizadas incluem `provenance-reconciliation.json`. A execução ambígua não foi retomada/repetida e não é um ciclo EGM concluído.
- AF-EGM-08/10 avançam parcialmente: runtime oferece consulta EGM mínima por papel sobre qualquer uma das cinco operações CCG, com sessão ACR, checagem APL, eventos e fallback. GoldfishGitReviewClient recebe callback independente e não recebe context object do autor/executor. Falta ligar contexto de arquitetura ao autor de especificações e executar ciclo completo.
- AF-EGM-09 avança parcialmente: funções EGM ACP/ASD codificam/reconstroem pacote com versão, autorização, referências/digests, integridade e fallback completo. Ainda falta conectar ao transporte de handoff do ciclo; não marcar VERIFIED.
- AF-EGM-11 permanece PLANNED: comparação de design com código depende de artefato de especificação AF-EGM-08 e evidências CCG. AF-EGM-12 permanece PLANNED: medições de qualidade/custo/contexto dependem do ciclo real e instrumentação confiável; não inventar métricas.
- Validação desta retomada: `pytest -q tests/test_egm_review.py tests/test_ccg_integration.py tests/test_codex_adapter.py` — **35 passed**; compileall e `git diff --check` sem erros. Regressão ampliada EGM-07 após as mudanças: `pytest -q tests/test_code_review_flow.py tests/test_egm_review.py tests/test_codex_adapter.py tests/test_apl_codex_execution.py tests/test_agent_selection.py` — **56 passed** em 227,91 s.

## Checkpoint proveniência e reconciliação Git Review — 2026-11-25

- Inspecionei a fixture anterior somente para leitura: HEAD `7f624680f7c24bba3c1514cc62b09e09a8356673` e digest do índice `sha256:5a6a0f971b6135f7ea805b3cf5ac9743774ff3638eadc9f849c47b252fce6aec` permaneceram estáveis; não havia mudanças staged. O baseline tinha `isolated-global-config.toml` untracked e inalterado, fora do escopo.
- O vínculo APL/Git Review está comprovado pelos IDs persistidos run `apl-run-12c0ff98e2594179b537d31a371144a0`, task `implement-retry-policy`, operation `apl-op-f1bc61b8dce727f569883d6515cd9cb1` e attempt `apl-attempt-ed3590b6feea94f1dd91ed6535c3e931`; o workspace root identity e digest do baseline também estão no ReviewJournal. Processo Codex terminou com exit 0 e receipt associado à operation.
- `snapshot-0` marca `src/retry_policy.py` como `executor_candidate`, preimage `sha256:357918bad56b2acaeb1dbfa317aae009719cddd54b2b48830046bba2c795deab` e postimage `sha256:841f5a26864ec8d520bfa3a377c81d5d7f3f7047f934eb6a8870f82cba893041`. Isso permite associar o diff scoped à tentativa, mas não transforma a tentativa em aprovada.
- O mesmo snapshot registra três arquivos novos fora do scope sob `%SystemDrive%/ProgramData/Microsoft/Windows/Caches`, todos `ambiguous`. Eles são o gatilho direto observável de `review_ambiguous_authorship`; quem os criou não está provado. O HEAD/índice não mudou. Journal contém apenas `executor_result`, `snapshot-0` e `final`; zero chamadas do modelo reviewer, gates ou publicação. APL marcou `evidence_evaluation_inconclusive`/`effects_possible` e negou retry. Nenhum reset/clean/replay foi feito.
- Inventário e digests sanitizados estão em `docs/evidence/egm-real-run/provenance-reconciliation.json`. ADR 0026 e `platform.md` já exigem exatamente a classificação conservadora usada; não alterei APL nem relaxei atribuição.
- Adicionei regressões para autoria candidata scoped coexistindo com arquivo externo ambíguo, bloqueio real no fluxo e cadeia de proveniência run/task/operation/baseline/receipt/snapshot. `tests/test_code_review_flow.py`: **21 passed**. Regressão ampliada: **58 passed** em `test_code_review_flow.py`, `test_egm_review.py`, `test_codex_adapter.py`, `test_apl_codex_execution.py`, `test_agent_selection.py`; arquitetura **10 passed**; compileall e `git diff --check` sem erros.
- Duas sondagens diretas reais Codex 0.172.0 `workspace-write` em novas fixtures não criaram o marker pedido nem qualquer alteração Git, apesar de código 0 e `turn.completed`; relatórios hash-only em `sandbox-diagnostic*.json`. Isso é inconclusivo e não demonstra resolução do comportamento de escrita nem origem dos artefatos anteriores. Não iniciei novo EGM E2E porque o problema de efeitos externos sem proveniência ainda não foi corrigido; a execução APL inconclusiva não foi repetida.
- Estado dos marcos permanece: Codex 0.172.0 certificado; AF-EGM-07 verificado localmente; AF-EGM-01/03 ainda sem ciclo Goldfish real; AF-EGM-08/09 em progresso parcial; AF-EGM-10..12 conforme dependências. Nenhuma execução real EGM concluída.
## Checkpoint AF-VER-01 e reconciliação JSONL EGM — 2026-11-26

- Stack revisada: Python 3.11+, pytest, TOML e CI Windows/Linux. Não há Ruff,
  TypeScript/ESLint ou Rust/Clippy configurados; nenhum linter/dependência novo
  foi imposto. Reutilizei `tests/architecture_audit.py`, o baseline ratcheted,
  pytest/CI, os gates APL, o GitChangeTracker e ReviewJournal. O inventário,
  severidades, causas, recomendações e exceções estão em
  `docs/requirements/verification.md`.
- AF-VER-01 entrega `agentflow check` com perfis quick/standard/full, JSON
  estruturado, fail-fast e limite de 3600s por subprocesso; timeout/erro de
  inicialização é inconclusivo e não há retry. O verificador arquitetural mantém
  IDs existentes e agora informa caminho/linha. `AFV-COMMENT-001` sinaliza apenas
  notas Python de produção com marcador e intenção temporal/removal explícita;
  é `info`, sem bloqueio, e ignora strings, testes e documentação. Nenhum Ruff ou
  bloqueio estilístico foi introduzido.
- Os gates antes do Goldfish registram `execution_status` separado de
  `effect_verification` (`confirmed`/`missing`/`inconclusive`), com escopo,
  digest e recibos no evento de gates do ReviewJournal já existente. O mesmo
  resumo objetivo chega ao pacote de revisão; não transporta histórico ou
  interpretação privada do executor e não substitui autoria Git/APL.
- `docs/feature-map.json` foi criado porque não havia catálogo operacional
  equivalente. Seus vínculos de requisitos, comandos/testes e evidências têm
  teste de existência. `AGENTS.md`, plano, status derivado, plataforma e requisito
  AF-VER-01 foram sincronizados.
- Validação: `agentflow check --profile quick --fail-fast` **passou** (10 testes
  de fronteira; 12,46s); `standard` **passou** (122 testes focados em 251,02s);
  `full` **passou** com suíte completa e smoke `--help`/`--version` (692,38s;
  a captura resumida indica ao menos um skip, mas não preservou sua contagem ou motivo).
  Regressão isolada do Git Review: **21 passed** em 243,31s. Após pequenas
  adições finais de localização de regra/scanner informativo/timeout/classificação de status, `test_verification_command.py`
  e `test_architecture_boundary.py`: **18 passed**. Compilação e `git diff
  --check` passaram. Evidências sanitizadas em
  `docs/evidence/deterministic-verification/`.
- Reconciliação read-only da execução EGM anterior: o JSONL de 11 eventos e o
  receipt vinculados ao attempt mostram PowerShell gravando e lendo
  `MAX_RETRIES = 3`. O mesmo comando tentou `python -c`, que terminou com código
  1 porque o alias da Microsoft Store não encontrou interpretador; Codex pai
  terminou com código 0. Assim, processo concluído não significa teste Python
  aprovado. O arquivo scoped tem digest e candidate attribution no snapshot, mas
  os três arquivos externos seguem `ambiguous`; origem, cwd/sandbox efetivo não
  são provados integralmente. ReviewJournal não contém chamadas de Goldfish,
  gates ou publicação. APL segue bloqueado/inconclusivo e retry não autorizado.
  Não houve repetição da operação, limpeza/reset, nem mudança de política. Ver
  `docs/evidence/egm-real-run/executor-jsonl-reconciliation.json`.
- Os dois probes workspace-write anteriores também foram reconciliados em modo
  somente leitura: ambos têm returncode 0, nenhum arquivo/diff e hashes de
  stdout/stderr, mas os payloads JSONL/types internos, cwd e sandbox efetivo não
  foram preservados. A causa dos probes permanece indeterminada; não atribuir a
  falha ao alias Python do attempt nem a uma permissão específica. Ver
  `docs/evidence/egm-real-run/sandbox-probe-reconciliation.json`.
- AF-EGM-01/08/09 e o restante do roadmap EGM/CCG/ACP/ASD mantêm estados
  canônicos anteriores; nenhum E2E real novo foi iniciado enquanto a atribuição
  conservadora permanece bloqueada. Codex 0.172.0 permanece certificado; não foi
  recertificado.
- Working tree preservado; nenhuma operação Git destrutiva ou commit/push/merge.

## Checkpoint de efeitos reais e tentativas EGM — 2026-11-26

- AF-VER-01 mantém `VERIFIED localmente`. `_effect_verification` agora só usa
  `missing` quando o gate objetivo emite diagnóstico explícito de artefato ou
  propriedade esperada ausente. Falha genérica de teste/gate e processo com
  resultado ambíguo permanecem `inconclusive`; stdout/exit code não são prova
  isolada do efeito. Diagnósticos têm schema mínimo, caminhos relativos e nenhum
  conteúdo de artefato. O JSONL bruto não é copiado ao ReviewJournal.
- Execuções APL por Codex solicitam `exec --ephemeral`. Recibos do executor
  guardam operation ID, cwd canônico, escopo, perfil, sandbox apenas se atestado,
  tipos de evento/item, rótulos/status de tool call sem comando bruto, e
  identidade de sessão em SHA-256 quando observável.
  Prompt de tarefa orienta uso de `sys.executable` ou executável validado; o
  launcher `py -3.13` só deve ser usado após disponibilidade confirmada.
- `agentflow check` mantém quick/standard/full e adiciona contagens de testes
  extraídas do resumo real do pytest com `-ra`: tests_run, passed, failed,
  skipped, error, xfailed, xpassed, skip reasons, duração/comando/exit por etapa.
  `standard` passou: 165 testes reportados (10 arquitetura + 155 contratos), zero
  falhas/skips, 265,053 s. Evidência final em
  `docs/evidence/deterministic-verification/standard-2026-11-26-final.json`; a
  captura anterior de 133 testes foi preservada separadamente.
- Regressão ampliada focada passou: 87 testes em 249,32 s cobrindo
  `test_objective_gate.py`, execução/orquestração Codex, handoff, verificação,
  EGM, Git Review e fronteiras arquiteturais.
- Probe real Codex 0.172.0: primeira execução criou o arquivo, mas o conteúdo
  teve LF final inesperado (efeito presente, critério de conteúdo ausente); nova
  operação distinta pediu LF e confirmou existência, 31 bytes, digest,
  atribuição no Git e `turn.completed`/`file_change`. Sandbox efetivo desconhecido.
  Evidências em `docs/evidence/real-effect-verification/`.
- EGM real: quatro operation IDs novos usaram Elephant Codex 0.172. Dois planos
  falharam validação local; dois foram explicitamente bloqueados pelo Elephant
  por escopo inconsistente e por pedido de adiar um defeito conhecido. Último
  estágio: especificação criada, decisão Elephant `BLOCK`; nenhum ciclo/run APL,
  executor, Goldfish, finding, correção, gates ou revisão focalizada. Decisões e
  hashes de sessão em `docs/evidence/egm-real-run/real-egm-attempts-2026-11-26.json`.
  A tentativa antiga `review_ambiguous_authorship` permanece intacta.
- Correção operacional: o harness inicial de escrita criou commits de baseline
  apenas dentro das duas fixtures temporárias, em desacordo com a restrição
  explícita. SHAs e aviso estão nos JSONs dos probes. O checkout AgentFlow não
  recebeu commit/push/merge; nenhuma operação Git destrutiva foi realizada. As
  fixtures e as execuções inconclusivas foram preservadas; não foram limpas.
- AF-EGM-08/09 continuam `IN_PROGRESS`; codecs, seleção CCG e autorização
  existentes permanecem no estado anterior e ainda não integram o handoff EGM
  ponta a ponta. Nenhum marco teve critério redefinido.

## Checkpoint continuidade EGM — 2026-11-26

- Revisão das quatro tentativas em `docs/evidence/egm-real-run/real-egm-attempts-2026-11-26.json`:
  (1) o plano selecionou path fora de `allowed_scope_paths`; (2) o ID de tarefa
  violou o schema local (`[a-z][a-z0-9-]{0,47}`), não há evidência que indique
  defeito no parser; (3) Elephant bloqueou corretamente porque `pyproject.toml`
  estava excluído pelo objetivo; (4) Elephant bloqueou corretamente a intenção
  explícita de deixar um defeito conhecido para depois. Não foram encontrados
  registros brutos de payload para atribuir causas mais específicas às duas
  respostas rejeitadas. Não forçar aprovação nem alterar os registros.
- Defeito corrigido: `AutonomousRuntime.retrieve_egm_context("elephant", ...)`
  escolhia `worker_default`; agora usa o papel `orchestrator`. Regressão
  `test_egm_context_is_role_scoped_minimal_authorized_and_falls_back` confirma
  agente Elephant e Goldfish diferentes, com autorização APL/ACR.
- AF-EGM-09 passou de `IN_PROGRESS` para `VERIFIED localmente`: o caminho
  operacional `GoldfishReview` agora transporta cada pacote de revisão via
  ACP/ASD, verificando referência e digest antes do dispatch; fallback integral
  é preservado se ASD não puder compactar. `pytest -q tests/test_egm_review.py`
  — **14 passed**; suite focada anterior EGM/CCG/ASD/ACP — **30 passed** antes
  da regressão adicional. Isso valida contrato local com invocadores simulados,
  não inferência do provider.
- A demonstração real completa não foi iniciada: descoberta AgentFlow observou
  Codex 0.172.0 e Antigravity 1.5.18 disponíveis, mas `claude-code` (revisor
  Goldfish configurado nas tentativas) indisponível; Gemini/OpenCode também
  indisponíveis. Não foi instalado provider, nem substituído Goldfish por mock
  ou por outro agente. Logo sem IDs de nova execução, receipts, finding,
  correção ou efeitos E2E; AF-EGM-08 permanece `IN_PROGRESS`, e não declarar
  AF-EGM-01/03/07 ou o ciclo EGM real concluídos por esta sessão.
- Validação final proporcional: `.venv/Scripts/agentflow.exe check --profile
  quick` **passed** (config, compile, architecture: 10 passed, zero falhas ou
  skips), registrado em `docs/evidence/deterministic-verification/quick-egm-2026-11-26.json`.
  A chamada inicial com `--json` foi rejeitada por opção não suportada e não
  executou check; a chamada correta subsequente passou. Nenhuma execução
  completa de pytest, instalação, commit, push, merge ou limpeza de fixture.

## Checkpoint estabilidade do planejamento operacional — 2026-11-26

- `initial_plan_contract` agora fornece ao Elephant os campos realmente
  obrigatórios, enums de artifact check, raízes de escopo exatas e IDs
  históricos reservados. Normalização determinística corrige somente IDs
  internos inválidos/colidentes e valores fixos de `expected`; dependências e
  referências a critérios acompanham mapeamentos inequívocos. Caminhos e
  intenção não são ampliados. O carregamento de planos antigos tinha um bug:
  tratava o retorno de `load_plan()` como tupla, engolia a exceção e não detectava
  colisões históricas; corrigido.
- `plan_initial` permite até três reparações, registra tentativas rejeitadas no
  RoleCallJournal por digest/diagnóstico/correções sem persistir resposta bruta,
  e termina em resposta repetida, erro sem progresso ou limite. Decisão
  `BLOCK` continua sendo bloqueio. A reparação também cobre o plano final após
  leitura progressiva do plano mestre e JSON estruturalmente inválido.
- O IFR de `apl-run-ef992896424a46bfac342f4e2af23fca` foi causado por
  `acceptance_criteria_failed`: o gate pytest falhou com 173 falhas, 829 passes,
  1 skip. A primeira falha rastreável é `FileNotFoundError [WinError 2]` ao
  executar `git` nos testes dentro do ambiente hermético Windows sem `PATH`;
  gate terminou inelegível para validação estruturada, artefatos inconclusivos,
  e IFR decidiu `failure_not_recoverable`/sem retry. O runtime Windows agora
  fornece somente o diretório do `git.exe` resolvido, sem herdar o PATH inteiro;
  a regressão cobre a fronteira e a invocação real.
- Testes finais focados: `test_apl_initial_planning.py`,
  `test_apl_codex_planner.py`, `test_execution_roles.py`,
  `test_phase5_runtime.py`, `test_state_import.py` — **62 passed**. `agentflow
  check --profile quick` — **passed**, com 10 testes arquiteturais, compile e
  configuração. Após adicionar o caso de campo estrutural malformado, a fatia
  afetada (`test_apl_initial_planning.py`, `test_apl_codex_planner.py`,
  `test_phase5_runtime.py`, teste de persistência do RoleCallJournal) passou
  **39 testes** incluindo JSON malformado e falta de progresso; `check quick` foi repetido e
  salvo em JSON. Nenhum commit, push, merge ou instalação.
- Execução real simples em fixture isolada: role request
  `e47ff478ccd4ff1895b5a65121957d0d`, cycle
  `81e2fe0ba3f8d1c2e21ff912ec633800`, run
  `apl-run-0ab8fbeada5d488785fd269fdbeff5b3`. Codex planejou e despachou dois
  jobs, ambos completados com receipt APL, critério `PASS` e artefato
  `verified_by_acceptance_gates`. Consumo de tokens não foi fornecido pelo CLI;
  APL registrou 51,52 s e custo estimado 0. Evidências estruturadas:
  [resumo da estabilidade operacional](evidence/operational-planning-stability/summary-2026-11-26.json).
- Tentativa de retomar Init/Plan/Start/APB pelo runtime: Elephant retornou plano
  válido após rejeitar o vínculo de critério `requirements-checkpoint`; a
  normalização mudou `focused-tests` para `add-focused-vertical-slice-tests`
  preservando dependências; `provided_plan` retornou `CONTINUE`. Antes de criar
  cycle/dispatch, `SQLiteStore.import_plan` rejeitou a remoção das identidades
  persistidas `documentation`, `focused-tests`, `installer`. O bloqueio protege
  a fila corrente. Não renomeei nem apaguei IDs históricos e não retomei o job
  antigo de instalação sob a restrição de não instalar. A continuação do APB
  precisa partir desse plano persistido preservando os três IDs, ou de uma
  operação autorizada de isolamento/reconciliação da fila; não há worker ativo.
  O plano aceito permanece em
  `.agentflow/objective-plans/7aa72df0d0e402d21007c8deb3f2214e/` (digest de
  tarefas `sha256:acfa6acb561eb9156ae54124b14116b87bc44bd17d0c7cdd3deabe94171170f8`);
  não foi criado ciclo/dispatch para ele.

## Checkpoint — isolamento de objetivos e retomada APB — 2026-11-26

- `SQLiteStore.import_plan` era usado antes da criação de ciclos APL tanto no
  `run/start` por objetivo quanto em `apl start`. Essa fila legado é única por
  projeto e mantém IDs históricos deliberadamente; ela não é o armazenamento de
  múltiplos objetivos. Removi somente a importação nesses dois caminhos APL. Cada
  objetivo segue persistido no snapshot do ciclo, revisão imutável do plano,
  binding/run e tarefas `(run_id, job_id)` no SQLite compartilhado. A fila legado
  e `documentation`, `focused-tests` e `installer` foram preservados.
- `SQLiteAuthorizedExecutionStore.create` agora serializa, sob `BEGIN IMMEDIATE`,
  a recusa de caminhos de escrita pai/filho sobrepostos entre runs ativos do mesmo
  workspace. `claim_run` revalida o binding contra outros runs ativos. Escopos
  disjuntos permanecem concorrentes. A verificação não altera estados bloqueados,
  completos nem evidências históricas.
- O APL anterior (`apl-run-ef992896424a46bfac342f4e2af23fca`, ciclo
  `bcf30c2f006481ec20fbc4b66b282c70`) continua bloqueado e consultável; seu job
  `installer` não foi retomado.
- O plano APB persistido em
  `.agentflow/objective-plans/7aa72df0d0e402d21007c8deb3f2214e/` foi carregado sem
  regeneração. Elephant já o havia autorizado com `CONTINUE`, digest de tarefas
  `sha256:acfa6acb561eb9156ae54124b14116b87bc44bd17d0c7cdd3deabe94171170f8`.
  Papéis configurados no novo start: Elephant/Codex, Executor/Codex,
  revisor/Antigravity.
- Primeira tentativa APL: ciclo `ee1a2e20321edd5c51e053eb8c4f2fc4`, run
  `apl-run-6bea27234d59432c93faf2da9d363270`; Git Review bloqueou `init-setup`
  por `.egg-info` de build ignorado no escopo. Corrigi a classificação de
  diretórios `*.egg-info` como metadados operacionais e acrescentei regressão;
  código-fonte ignorado continua bloqueando.
- Segunda tentativa: ciclo `3e1a4fa6060fd1acf9fa6eb94786a757`, run
  `apl-run-f2d3a5ff405c4218a3b91954a34b62ee`. O Git Review detectou arquivos
  modificados previamente por manutenção direta dentro do escopo amplo `src`,
  `tests` e `pyproject.toml`, e bloqueou antes de invocar o CLI Codex. O recibo
  preservou as mudanças e o IFR agora classifica o resultado explícito
  “no executor dispatched” como `no_effect_proven` / `review_preflight_blocked`.
  A decisão Elephant foi `BLOCK`, preservada. Não foi criado outro run para
  repetir os mesmos efeitos e não foi desativado Git Review.
- Evidência sanitizada dos IDs, estados, findings de validação, binding e limite
  de tokens: [objective isolation continuation](evidence/objective-isolation/continuation-2026-11-26.json).
- Testes focados da implementação: **94 passed** em
  `test_apl_authorized_execution.py`, `test_apl_plan_grant_bridge.py`,
  `test_phase5_schema.py`, `test_codex_skill_integration.py` e
  `test_git_change_tracker.py`. `agentflow check --profile quick` passou:
  configuração, compile e 10 testes arquiteturais, zero falhas/skips. JSON em
  `docs/evidence/objective-isolation/agentflow-check-quick.json`.
- A continuação de Init/Plan/Start/APB permanece bloqueada por uma precondição
  legítima de proveniência: o diff de manutenção já existe antes do run e não
  pertence a uma execução APL anterior. O mecanismo atual não consegue provar
  autoria isolada ao editar esse mesmo escopo. Não é seguro contornar isso com
  `review-mode off`, commit temporário ou atribuição retroativa de propriedade.

## Checkpoint — watchdog do worker independente — 2026-11-28

- `src/agentflow/worker.py` agora supervisiona a fila e os runs APL no processo
  independente existente, sem inferência. O ciclo de observação padrão é 5 s;
  limites configuráveis via `AGENTFLOW_SUPERVISOR_*` incluem READY 15 s,
  heartbeat 30 s, investigação 60 s, inatividade 180 s e três retries de
  comando. `agentflow_status` (MCP) e `apl run-status` expõem diagnóstico,
  limites e próxima ação; alterações são publicadas no `LiveEventBus` sem
  duplicar eventos idênticos.
- Na retomada após crash, o worker reavalia comandos `running`. Só reapresenta
  operações idempotentes em estados permitidos, limita tentativas, reconcilia
  comandos cuja execução APL já terminou e conserva IFR/efeitos desconhecidos.
  A rotina chama `recover_unfinished()` existente, que confirma a ausência do
  owner antes de marcar tarefas incertas; processos vivos seguem sem
  interrupção. O mecanismo não faz replay de uma tarefa com efeito possível.
- Cobertura focada em `tests/test_worker_and_mcp.py` e
  `tests/test_observability_v2.py`: READY sem dispatch, processo worker ausente,
  inferência viva longa, limites configuráveis, comando de cancelamento
  idempotente, preservação de intervenção IFR, retry esgotado e worker MCP
  independente. Última execução focada junto a
  `test_local_execution_cli_status_and_cancel_use_persisted_contract`: **16
  passed**.
- Diagnóstico real de `apl-run-db612ece83c24c12a8158645fa236f8b` / cycle
  `bc7a7dca5a7cdedf35bfe1faa38f7bb2`: `plan-command` terminou gate inconclusivo
  (`tests/test_init_plan_start.py` não existia na revisão executada), IFR
  `evaluation_inconclusive_requires_evidence`, efeito `effects_possible` e
  estado `blocked`. `apl run-resume` foi efetivamente executado e recusado por
  `local_execution_contract_expired`. O run/cycle e evidências permanecem
  intactos; não há retry seguro sob o contrato expirado. Corrigi o gate do plano
  derivado para testar `tests/test_direct_plan.py` e acrescentei os findings
  reais ao escopo de `plan-command`; o plano original e o run bloqueado foram
  preservados. Uma nova execução pelo mesmo objetivo é necessária, mas ainda
  não foi iniciada neste checkpoint.


### Continuidade do watchdog e run APB — 2026-11-28 (atualização)

- O worker independente continuou vivo após a conclusão do comando, conforme o
  desenho de fila persistente. Isso não significava que o APL ainda avançava:
  `apl-run-85c7f5af2ece4bf39d66cbda5f84099c` passou de `running` para `blocked`
  às 03:42:58 UTC. O worker 2684/9124 segue aguardando comandos; não há tarefa
  APL em execução.
- Evidência do ciclo `continuity-27acef1b2d2541158328`: Elephant produziu e o
  ciclo validou plano; `plan-command` foi dispatchado ao Codex (attempt
  `apl-attempt-f3d6bc4b3c335d2ee1d1264a80406a3f`, processo 7664, exit code 0).
  Goldfish/Antigravity iniciou análise independente (81,20 s) e aprovou sem
  findings; sua decisão final foi `BLOCK` porque o gate determinístico falhou.
  O gate reportou `plan-source-readonly` ausente em
  `tests/test_direct_planning.py` (exit 1); por isso a qualidade APL foi
  `INCONCLUSIVE`, IFR persistiu `effects_possible` e não houve publicação.
  Consumo de tokens não foi disponibilizado nos recibos; custo observado é
  indisponível, não zero comprovado.
- O supervisor reportou o IFR com `job_id`, reason/failure code e estado do
  efeito. A reconciliação corrigida sincroniza o estado gerenciado para
  `blocked` e evita confundir comando start antigo com fila parada enquanto o
  owner APL existe. Em `worker status`, `active=true` significa processo do
  worker disponível para fila, não execução APL ativa; o run segue `blocked`.
- Teste focalizado atualizado: **19 passed** em
  `test_worker_and_mcp.py`, `test_observability_v2.py` e o teste CLI de status/
  cancelamento APL. `agentflow check --profile standard` também passou: 173
  testes (163 contratos e 10 arquitetura), zero falhas/erros/skips, 334,93 s;
  recibo em `docs/evidence/continuity-supervisor/agentflow-check-standard-2026-11-28.json`.
  AF-PLT-04 permanece `IN_PROGRESS` até demonstrar retomada real; o IFR e o
  histórico deste run foram preservados.

### IFR de gate determinístico e tentativa de retomada — 2026-11-28

- Correção factual do diagnóstico anterior: o teste de leitura somente não
  estava ausente. `tests/test_direct_planning.py` já continha
  `test_direct_planning_leaves_application_source_readonly`, com hash antes/depois
  da execução; o gate exigia o identificador literal
  `test_direct_plan_does_not_edit_application_source`. Logo, a falha objetiva é
  incompatibilidade do nome esperado pelo contrato de artefato, não ausência do
  comportamento testado. O workspace operacional e evidências históricas foram
  preservados sem edição.
- Implementado no IFR: apenas um outcome `succeeded` com gate de artefato ausente,
  análise Goldfish `APPROVED`, nenhuma publicação, fingerprint e escopo ainda
  iguais, caminho autorizado, grant revalidado e quota/tentativa restante pode
  reabrir `failed -> retryable` / `blocked -> ready`. O segundo dispatch recebe
  instrução focalizada; sessão ReviewJournal recebe chave própria pela tentativa,
  evitando replay do resultado terminal. Rejeições não convertem BLOCK ou
  `unknown` em aprovação.
- O Watchdog usa `worker_commands` existente e ID determinístico para enfileirar
  um único `resume` quando a falha objetiva é detectada. A prova completa continua
  no caminho APL; a fila não altera estado nem contorna autorização.
- Workspaces isolados agora reidratam baseline do ReviewJournal sem limpar
  alterações. Rebasing aceita mudanças disjuntas somente com identidade Git e
  índice estáveis e preimage de cada caminho que será publicado igual ao snapshot;
  metadados antigos sem identidade de origem suficiente continuam fail-closed.
- Testes focados passaram: 60 testes em APL, recuperação do ReviewJournal,
  workspace isolado e correção Goldfish; mais 2 testes Watchdog; e o teste
  integrado `test_real_runtime_end_to_end_review_correct_gates_re_review_and_orchestrator`
  passou após corrigir a passagem do número da tentativa sem alterar o contrato
  dos executores subjacentes.
- Revalidação final após a checagem de expiração: 4 testes focados passaram;
  `agentflow check --profile quick` passou (configuração, compileall e 10 testes
  de arquitetura, sem skips/falhas), recibo em
  `docs/evidence/continuity-supervisor/agentflow-check-quick-ifr-2026-11-28.json`.
- Retomada operacional do run atual foi tentada pelo comando real
  `agentflow apl run-resume --path . --run-id
  apl-run-85c7f5af2ece4bf39d66cbda5f84099c --invoker-agent codex`. O CLI recusou
  antes de qualquer dispatch com `role_agent_identity_changed:reviewer`: o role
  imutável registra Antigravity 1.5.18, mas o executável disponível reporta
  1.5.19. Não substituí o role nem relaxei a validação de retomada. Também foi
  confirmado que o snapshot legado não contém identidade Git de origem necessária
  para rebase seguro após mudanças na raiz; o novo formato já persiste essa
  identidade, mas a execução histórica segue fail-closed.
- O run permanece `blocked`, tentativa 1/2, sem nova execução ou publicação. A
  grant local também expirou em `2026-11-28T04:38:39.958961Z` (observação em
  `11:43:05 UTC`); o runtime não o renova automaticamente. A intervenção necessária
  é emitir uma nova autorização local com bindings atualmente disponíveis; isso
  não atualiza nem reescreve o run histórico. Evidência sanitizada:
  `docs/evidence/continuity-supervisor/ifr-gate-recovery-2026-11-28.json`.


### Continuidade do instalador de skills Codex/Antigravity — 2026-11-28

- AF-APB-01 concluido localmente: skills documentam Init, Plan/APB,
  consentimento explicito para Start e execucao. Testes cobrem backup global
  durante adocao e launcher com cwd fora do workspace. Evidencia sintetica;
  nenhum CLI/provider real foi iniciado. Criterios em `requirements/apb.md`.
  Validacao focada: **44 passed** (`test_codex_skill_integration.py`,
  `test_apl_initial_planning.py`, `test_init_plan_start.py`); `agentflow check
  --profile quick` passou (configuracao, compileall e 10 testes arquiteturais).
- Corrigido `install_codex_skill`: a instalação/adopção workspace não resolve mais
  `Path.home()` e grava backups sob `<workspace>/.agentflow/backups`; a resolução
  da home ocorre somente nos caminhos globais. Adicionado teste de regressão
  `test_workspace_skill_install_and_adoption_do_not_require_os_home`.
- Prova focada no checkout: 14 testes passaram. A mesma seleção foi executada pelo
  runner contra o workspace APL persistido
  `.agentflow/operational-workspaces/c2698496ba198fbc95fd3a85b896cd9c/workspace`:
  14 passaram. `agentflow check --profile quick` passou (configuração, compileall,
  10 testes arquiteturais). Recibos sanitizados em
  `docs/evidence/skill-integration/continuation-2026-11-28.json`.
- No run `apl-run-861a06214a194107bcf617b050e60901`, gate e revisão persistidos
  estão PASS/APPROVED, porém o próprio handoff foi gravado com `ok=false` e afirma
  que o smoke de snapshot não passou; por isso o estado terminal continua
  `blocked/orchestrator_decision_required`. A prova snapshot acima confirma os
  testes, mas não reescreve a decisão histórica. `run-resume` não despachou: com o
  binding Antigravity original retornou `goldfish_reviewer_binding_mismatch`; após
  restaurar temporariamente o binding Codex histórico retornou
  `local_execution_contract_binding_changed:cycle_state`. Histórico preservado.
- A configuração global foi restaurada ao original: orquestrador/Executor Codex,
  Goldfish Antigravity. AF-PLT-02 permanece IMPLEMENTED; esta evidência não altera
  o estado dos requisitos Init/Plan/Start/APB nem declara o EGM concluído.

### Validação do checkpoint Init/Plan/Start/APB — 2026-11-28

- Reconciliado o requisito AF-APB-01 com a fatia Init/Plan/Start aprovada e a
  adoção global. `docs/requirements/apb.md` contém os comportamentos e critérios;
  `docs/requirements/index.md` permanece a fonte do estado canônico. A entrada
  inicial deste arquivo registra o escopo e não reutiliza resultados passados.
- `pytest -q tests/test_local_entrypoint.py tests/test_init_plan_start.py`:
  **23 passed, 3 failed**. As três falhas são em casos de backlog de
  `test_local_entrypoint.py`, todos retornando `nested_agentflow_orchestration_blocked`;
  não são critérios dos testes Init/Plan/Start. A execução combinada não prova
  integralmente AF-PLT-01. Os testes são locais/sintéticos e não homologam CLI ou
  provider real.
- `.venv/Scripts/agentflow.exe check --profile quick`: **passed**; config,
  compileall e arquitetura (10 passed, sem falhas ou skips). O JSON estruturado
  foi emitido pelo comando; nenhuma evidência foi escrita em arquivo.
- O gate de artefato anterior apontava para `docs/apl-mvp-progress.md`, arquivo
  legado ignorado. O checkpoint aplicável é este arquivo canônico rastreado; não
  foi recriado histórico nem alterado o status VERIFIED dos critérios sintéticos
  já cobertos. Nenhum provider real foi iniciado.

### Checkpoint: vínculo de evidências funcionais — 2026-11-30

- `ValidationCheck` aceita `criterion_ids` opcional; `to_mapping()` inclui os
  IDs quando declarados e mantém o payload legado sem o campo. O planejador
  associa checks de teste focados aos critérios e os propaga no JSON/base64 do
  comando já existente. O gate rejeita checks não associados a critérios, aceita
  associação compartilhada e combina checks com `artifact_checks` sem exigir
  correspondência de arquivo para toda evidência funcional.
- Execução focalizada inicial recuperada da sessão 48921: **76 passed, 1 failed**
  (exit 1 em 363.03 s). A falha revelou que o fixture normalizado tinha `criteria`
  e não `acceptance_criteria`; seleção atualizada. Validação final da integração
  focalizada, salva em `docs/evidence/artifact-check-integration-focused-2026-11-30-final.log`:
  **53 passed, exit 0**. Regressão recuperada após falha real: 25 passed, exit 0,
  em `docs/evidence/artifact-check-integration-recovery-2026-11-30.log`.
- Run isolado `apl-run-7788734b75ff47e8aa64f68c0ebeb642` e ciclo
  `b58c0bbbdb4a3e01e9082056601cffd6` foram criados manualmente pelo CLI com Codex.
  O planejamento escolheu dois critérios sem `artifact_checks`, mas não incluiu
  check funcional; o gate rejeitou `objective_evidence_required`, IFR preservou
  o run como bloqueado. A evidência/diagnóstico foi registrada em
  `docs/evidence/artifact-check-real-run-2026-11-30.log` e no workspace temporário
  indicado por `docs/evidence/artifact-check-isolated-workspace.txt`. Não houve
  replay nem recuperação deste run. Após corrigir a seleção para o caso de
  critério único e escopo de testes explícito, testes focados passaram; execução
  real bem-sucedida pós-correção ainda pendente.
- Limitação/backlog: validar um novo run real bem-sucedido com dois critérios
  funcionais ligados a testes nomeados distintamente e confirmar IFR em ausência
  explícita sem alterar runs históricos. Não se declara provider homologado nem
  AF-PLT-02 VERIFIED por esta tentativa real bloqueada.

### Complemento — cobertura multi-critério e execução isolada — 2026-11-30

- Validação inicial agora calcula cobertura por `artifact_checks.criterion_id` e
  `ValidationCheck.criterion_ids`; critérios descobertos sem método local causam
  erro estrutural durante validação do plano, antes do despacho, habilitando o
  reparo limitado já existente no planejador.
- Seleção funcional limita pytest a testes em escopo e associa IDs por termos
  específicos de critério/teste; uma verificação compartilhada cobre múltiplos
  critérios somente quando os caminhos selecionados correspondem a cada um.
  Checks sem vínculo não são tratados como evidência. Artefatos permanecem
  opcionais e aceitos para seus critérios, inclusive em planos legados.
- Regressão de dois critérios (`status-result`, `export-result`) e demais testes
  focalizados passaram: **26 passed**, exit code 0, registrado em
  `docs/evidence/artifact-check-multicriteria-focused-2026-11-30-final.log`.
- Tarefa real independente em cópia isolada, run
  `apl-run-bd7e47b697d045c78ef4ca7ab19bb251`, ciclo
  `96cc305719847e9c85cfd1c8fbc97f36`: uma tarefa `status-export-tests`, executor
  Codex 0.172.0, uma tentativa, concluída; `agentflow run` exit code 0. Log
  completo: `docs/evidence/artifact-check-multicriteria-real-run-2026-11-30.log`.
  A tarefa validou testes funcionais sem `artifact_checks`. A cópia temporária e
  seu caminho constam em `artifact-check-multicriteria-workspace.txt`.
- O run bloqueado anterior permanece intacto e não foi retomado. Sem alegação de
  homologação geral de providers. O marcador `.agentflow/direct-codex` segue ativo.

### Dogfood Model Gateway: run documental bloqueado — 2026-11-30

- Run `apl-run-090df61f44284f29975bddb8abdc73b0`, ciclo
  `b532c439f692bb5ac67f00b4fcd34703`, foi iniciado manualmente pelo AgentFlow
  para validar a capacidade de planejar e implementar funcionalidade nova. O
  plano gerou três tarefas; `documentar-contratos-gateway` foi a única iniciada.
- Evidências terminadas antes da falha: `tests/test_gateway_specification.py`
  passou **2 testes**; `agentflow check --profile quick` passou configuração,
  compile e arquitetura (**10 testes**); `git diff --check` passou. A
  especificação AF-GW-01 foi criada em `docs/requirements/gateway.md` e o plano
  recebeu escopo inicial. O conteúdo é visível no working tree.
- O executor executou `py -3.13 -m pytest -q --tb=short` após declarar que as
  instruções gerais locais pediam a suíte completa. O processo reportou
  informalmente falhas enquanto avançava (37%, depois ~47%), mas a sessão
  encerrou sem saída final, lista de testes, exit code ou recibo de pytest. O run
  persistiu estado `unknown` / `executor_reported_unknown` após **1052.32 s**;
  tentativa 1, custo estimado APL 0.0, orquestração 4.77 s. Tokens, custo do
  provider e contagem final de falhas não foram disponibilizados nos recibos.
- Não é possível classificar os relatos parciais como regressões, preexistentes
  ou ambientais sem identidade/saída dos casos. O resultado é inconclusivo; não
  se declara a suíte completa aprovada nem falha confirmada. Nenhuma retomada,
  retry ou duplicação foi feita. Runs e estado desconhecido permanecem intactos.
- Causa do excesso de validação: o agente executor interpretou “execute os
  testes disponíveis” em `AGENTS.md` como pytest integral, apesar de a tarefa ser
  documental e dos gates focados/quick já aprovados. A instrução foi estreitada
  para exigir seleção proporcional; suíte completa fica reservada a pedidos
  explícitos ou mudanças transversais justificadas.
- Bloqueio de continuidade: APL impede avanço para tarefas dependentes enquanto
  o outcome da tarefa atual está `unknown`; não há reconciliação segura suficiente
  para emitir `effects-reconciled-safe`. A intervenção é preservada e o run não
  foi retomado. A integração nativa ainda não foi iniciada.

### Atualização operacional do run gateway documental — 2026-11-30

- O diagnóstico APL confirma `executor_reported_unknown`, `effect_state=unknown`,
  `recoverability=not_recoverable`, `process_reason=idle_timeout`, status
  `timed_out/unknown` e `turn_completed=false`. A última chamada do Codex iniciou
  pytest completo em modo quiet e não devolveu saída final antes do limite de
  inatividade. O percentual de falhas comunicado pelo agente não veio acompanhado
  de identificadores/relatório; essas falhas ficam sem classificação, não como
  regressões confirmadas nem como dívida preexistente.
- Artefatos documentais permanecem visíveis: `docs/requirements/gateway.md`,
  entrada AF-GW-01, atualização do plano e `tests/test_gateway_specification.py`.
  Provas anteriores ao idle timeout: teste documental 2/2 e `check quick` 10/10.
  O processo principal totalizou 1052,32 s, tentativa 1; tokens/custo provider não
  foram reportados. O full pytest não tem tempo/exit code final observável.
- Causa operacional confirmada para a suíte indiscriminada: instrução ambígua em
  `AGENTS.md` (“execute os testes disponíveis”), interpretada pelo executor como
  suíte completa em tarefa documental. A instrução agora exige seleção
  proporcional, reservando suíte completa a pedido explícito ou necessidade
  transversal. Não se altera o run desconhecido nem se autoriza retry implícito.
- A tarefa documental está materialmente presente e o seu teste focalizado passou,
  mas o APL não a marcou completa; run `apl-run-090df61f44284f29975bddb8abdc73b0`
  permanece bloqueado e histórico preservado. Para continuidade, uma execução
  posterior deve usar AF-GW-01 como especificação existente e não repetir a etapa
  documental; a primeira execução não comprova provider, runtime ou chamada API.

### Continuidade do Model Gateway: provider sintético e seleção de testes futuros — 2026-11-30

- Run `apl-run-ed8b6ff3556e438d901217c87082b9df`, ciclo
  `4e4e47079a5df151684a7816ab9e9a20`, implementou `src/agentflow/agents/gateway.py`,
  exports em `agents/__init__.py` e `tests/test_inference_gateway.py`. O handoff
  registrou 11 testes focados e `check quick` aprovado, com uso recebido de
  1.267.089 tokens de entrada (1.208.448 em cache), 9.982 de saída e 0 reasoning;
  custo provider não informado. O gate APL rejeitou porque esperava
  `tests/test_provider-contracts.py`, inexistente; o teste funcional criado foi
  `tests/test_inference_gateway.py`. Pytest não encontrou testes no caminho
  planejado. Run preservado como `blocked`, sem retry.
- Reexecução focalizada direta pelo Codex: `tests/test_inference_gateway.py` e
  `tests/test_gateway_specification.py`: **11 passed**, 0,81 s, exit code 0 em
  `docs/evidence/model-gateway-provider-focused-2026-11-30.log`. `OPENAI_API_KEY`
  ausente (presença apenas consultada; nenhum valor inspecionado), portanto não
  houve chamada API real.
- Corrigido o handoff de novos testes planejados: `plan_toml_documents` agora
  inclui no texto da tarefa o caminho por critério para testes futuros derivados
  dos comandos pytest selecionados. Regressão multi-critério passou: 1 passed,
  exit code 0, log `docs/evidence/future-test-handoff-2026-11-30.log`.
- A tarefa de integração runtime/configuração ainda não foi iniciada. A próxima
  execução deve reutilizar provider/testes existentes e trabalhar somente essa
  integração; não retomar runs com estado incerto nem repetir a etapa provider.

### AF-PLT-04 P0 — reconexão por workspace, primeira fatia — 2026-12-01

- Formalizados AF-PLT-04 e critérios **P0-01..07** em
  `docs/requirements/platform.md`, com dependências/rastreabilidade em
  `docs/requirements/index.md` e prioridade no plano mestre. O requisito fica
  `IN_PROGRESS`; SSH, CLI externa/MCP, failover operacional e reboot ainda
  precisam de recibos específicos.
- `agentflow` sem argumentos continua detectando o workspace Git. Agora consulta
  somente runs `ready`/`running` no SQLite do workspace; reconecta diretamente
  quando há um candidato, mostra seleção numerada quando há vários e permite
  escolher novo trabalho sem apresentar IDs como requisito. O attach consome o
  checklist/cursor LEC existente. Ctrl+C desanexa e não chama `run-cancel`;
  `/cancel` permanece controle explícito.
- Quando não há Worker ativo nem processo APL dono vivo, a sessão delega
  `run-resume --managed` ao Worker/APL/IFR existente. APL continua decidindo se
  a retomada é segura e reconciliando outcomes; não há replay direto de tarefas
  `unknown`. Run APL sem registro antigo de Worker só é adotado após validar
  integridade do estado, binding e caminho/identidade do workspace. `worker.launch`
  reutiliza despacho pendente para o mesmo run ID.
- Teste focalizado persistido em
  `docs/evidence/persistent-reconnection-focused-2026-12-01.log`: **53 passed**,
  13,85 s, exit code 0. Inclui seleção, attach, retomada delegada, adoção segura
  de run sem mapeamento prévio, detach sem
  cancelamento, filtro read-only dos estados abertos e deduplicação. `agentflow
  check --profile quick`: **passed**, 10 testes de arquitetura, 8,067 s; resultado
  estruturado e exit code 0 em
  `docs/evidence/persistent-reconnection-check-quick-2026-12-01.jsonl`; compile
  e configuração também passaram. Essa evidência é local/sintética, não prova
  desconexão SSH, CLI hospedeira encerrada, adapter externo, transferência real
  do orquestrador, restart de sistema nem conclusão de um run operacional.
- Tempo do pytest focalizado: 13,85 s; quick check: 8,067 s. Tokens e custo não
  são reportados por esses testes. Nenhum run de produto foi iniciado ou alterado
  nesta validação; históricos permanecem preservados.

### AF-PLT-04 — continuidade operacional e início AF-GW-02 — 2026-12-01

- Ensaio Windows real em workspace isolado: saída da CLI hospedeira exit 0;
  Worker PID 6920 ficou fora do Windows Job Object da sessão e executou uma
  única tarefa Codex após o host sair. Mesmo run
  `apl-run-680f970f65df4844817a7bc6f83c532a`, job iniciado 1, tentativa 1.
  MCP em sessão distinta consultou run, tarefas, checklist/eventos e recibos com
  exit 0. Não houve duplicidade de dispatch.
- O aceite real **não** passou: gate pytest exit 4 porque o plano gerou caminhos
  de três testes futuros que a tarefa limitada a README não criou. APL/IFR
  preservou `blocked`, `acceptance_criteria_failed` e `effects_possible`; sem
  retry/retomada. Codex consumiu 19,4587 s e registrou 69.761 tokens de entrada
  (57.344 cache), 466 saída e 0 reasoning; custo indisponível. Worker controlado
  foi encerrado só após bloqueio, sem remover DB, run, eventos, recibos ou
  alterações.
- A sessão bare `agentflow` reaberta mostrou seleção de candidatos, mas a entrada
  de teste não concluiu attach. Regressões validam correlação operação→run e
  transferência do cursor. SSH, attach pós-encerramento, reinício e conclusão
  aceita continuam sem comprovação; AF-PLT-04 permanece IN_PROGRESS. Detalhes:
  [ensaio AF-PLT-04](evidence/persistent-reconnection-operational-2026-12-01.md).
- AF-GW-02 avançou a `IN_PROGRESS`: descoberta isolada por adapter, probe
  `codex login status` (autenticação não é acesso inferencial), parser do
  inventário `agy models` incluindo linhas tab-separadas e catálogo ACR de modelos
  observados; vínculo de modelo observado usa o binding de papel existente.
  Cache process-local de 300 s para inventário, invalidável seletivamente por
  adapter; versão/disponibilidade/autenticação permanecem frescas. Regressão
  comprova cache hit e invalidação. `agentflow agents --format json` observou
  Antigravity 1.5.21/21 modelos,
  Codex 0.172.0 autenticado com listagem não suportada, e OpenCode ausente sem
  afetar os demais. Inferência Antigravity headless real em plan/sandbox terminou
  `SUCCESS` em 7,913 s: 14.715 entrada, 11 saída, 0 reasoning, 0 cache reportado.
  Nenhum evento de ferramenta apareceu. Log em
  `evidence/universal-model-discovery-antigravity-inference-2026-12-01.log`.
- Corrigidos registro duplicado de modelos no ACR, falso positivo “Not logged
  in”, isolamento de falhas por adapter e parser tabular de `agy models`.
  Regressões incluem CLI ausente, falhas individuais, catálogo sem duplicidade,
  cache seletivo, auth sem inferência e seleção por papel. Suíte focalizada:
  **82 passed**, 14,39 s,
  exit 0; quick check: **passed**, 10 testes arquiteturais, 7,928 s, exit 0. Saídas completas
  em `evidence/universal-model-discovery-focused-2026-12-01.log` e
  `evidence/universal-model-discovery-check-quick-2026-12-01.jsonl`.
- Próximas dependências AF-GW-02: cache/invalidação seletiva, adapter OpenCode
  quando instalado, APIs/runtimes locais, monitoramento ativo de limites,
  fallback executável somente entre bindings autorizados e transferência segura
  do orquestrador preservando identidade APL. Nenhuma está implementada;
  `ModelRoutingPolicy` continua sem executor.

### AF-GW-02 — roteamento executável inicial — 2026-12-01

- `ModelRoutingPolicy` agora é consumida pelo `AutonomousRuntime` quando a tabela
  global `[model_routing]` é explicitamente habilitada. Candidatos vêm de nova
  descoberta por adapter; o executor exige modelo `available` observado nos
  últimos 300 s, versão atual e par provider/model em
  `authorized_alternatives`. A seleção é limitada ao Antigravity, único adapter
  com inventário provider oficialmente observado; Codex permanece utilizável
  com seleção nativa, mas modelo manual
  não pode ser verificado por seu adapter. OpenCode continua opcional.
- O runtime emite `model_routing_selected` com digest/policy, allowlist,
  adapter, modelo, origem e run/task correlacionados, ou `model_routing_blocked`.
  O binding escolhido passa pelo Worker, adapters e gates APL existentes. A
  allowlist é declaração de autorização para seleção, sem substituir grants de
  capacidade ACR/APL nem comprovar efeitos. Inferência AF-GW Gateway permanece
  caminho tipado separado; propostas de tools não são executadas.
- Testes focados: `py -3.13 -m pytest -q tests/test_model_routing_policy.py
  tests/test_phase7_sdd.py tests/test_universal_model_discovery.py
  tests/test_gateway_config_runtime.py tests/test_global_config.py` — **44
  passed**, 6,06 s. Incluem catálogo stale, allowlist ausente e inventário
  Antigravity autorizado. Não executado `agentflow check`; sem ensaio de runtime
  real nesta fatia. Nenhuma quota/provider real foi exercitada.
- Failover/cooldown/quota, reconciliação de efeitos e substituição no mesmo run,
  transferência segura de orquestrador, OpenCode operacional e runtimes API/
  locais continuam pendentes. Nenhum run operacional anterior foi retomado,
  alterado ou reclassificado; checkpoint anterior AF-PLT-04 preservado.

### AF-GW-02 — continuidade de roteamento e validação — 2026-12-01

- Descoberta mantém inventário por adapter/executável/versão e raízes de perfil
  (`HOME`, `USERPROFILE`, `APPDATA`, `LOCALAPPDATA`, `XDG_CONFIG_HOME`,
  `CODEX_HOME`, `GEMINI_CLI_HOME`, `ANTIGRAVITY_HOME`), com TTL 300 s e
  invalidação seletiva. Versão, disponibilidade e auth são sondadas novamente;
  aliases nativos não fingem identificar o modelo. Parser `agy models` agora
  ignora linha de progresso `Fetching`.
- `ModelRoutingPolicy` global opt-in aceita CLIs autenticadas no default nativo
  e modelos explicitamente allowlisted com inventário recente. Assignment e
  decisão/classificação/policy digest são gravados em SharedContext e
  LiveEventBus no run atual. Snapshot separa seleção autorizada de execução
  autorizada; ACR/APL conservam autorização de capacidades/efeitos. Binding
  nativo registra `native_authenticated_cli`; binding cross-model registra
  `authorized_alternative`.
- Fallback em modo pré-spawn só avança após `SpawnFailure` (confirmação que
  nenhum processo foi criado) e apenas para candidato autorizado. Erros após
  spawn não são repetidos. Classificação de quota/rate limit utiliza somente
  sinais reportados; cooldown curto permanece em memória, portanto reinício
  perde cooldown. Reconciliação automática de efeitos `unknown`, invalidação de
  catálogo causada por falha para todos os adapters e transferência de
  orquestrador/reidratação completa continuam pendentes.
- Smokes reais diretos através de Codex 0.172.0 e Antigravity 1.5.21 +
  `LocalRuntime` concluíram com exit 0 e `AGENTFLOW_DIRECT_ADAPTER_OK`; prompts
  proibiram ferramentas/escritas e usaram sessão efêmera/plan. Recibo:
  `docs/evidence/gw02-direct-cli-smoke-2026-12-01.md` e logs em
  `docs/evidence/gw02-direct-{codex,antigravity}/`. Não selecionaram modelo
  explícito e, isoladamente, não passaram pelo Model Gateway. A validação
  Gateway real posterior está registrada na seção abaixo. Nenhum limite real
  de quota foi exercitado.
- Gate focal final: 72 passed em 2,36 s, abrangendo roteamento, discovery,
  adapters, fallback, APL, gateway sintético, Codex/Antigravity e policy; veja
  comandos/testes nos registros da sessão local. `agentflow check --profile
  quick`: passed, configuração + compile + arquitetura (10 passed em 7,12 s),
  JSONL em `docs/evidence/af-gw02-agentflow-check-quick-2026-12-01.jsonl`.
  Primeiro check detectou dependência cíclica nova de `agents.factory` para
  `runtime.local`; exceção `SpawnFailure` foi movida para `process_errors.py`,
  sem regenerar baseline, e o check repetido passou.
- Suíte integral `py -3.13 -m pytest -q` foi iniciada, mostrou falhas e chegou
  a ~36% antes de ficar mais de 90 s sem progresso com processos CLI ativos;
  pytest foi interrompido sem resumo final. Execução ampliada posterior (inclui
  testes diretamente afetados + local entrypoint) terminou: 91 passed, 1
  failed. A falha isolada e reproduzida é
  `test_next_cli_prints_only_the_next_task_without_redundant_criteria`: a saída
  de `apl next` continha duas ocorrências de `behavior-tests`; corrigido neste
  checkpoint e revalidado abaixo. O subconjunto anterior de roteamento/adapters/
  gateway/ACL executou 72 testes e passou.
- Não foram alterados runs bloqueados nem seus critérios; nenhum commit, push ou
  merge foi feito. AF-GW-02 continua IN_PROGRESS por pendências de failover de
  executor pós-spawn, APIs/runtimes locais e reidratação completa. AF-ACA-01
  começou em fatia limitada de integridade/reidratação para transferência; as
  demais dependências e capacidades permanecem pendentes.

### AF-GW-02 — Gateway CLI, failover e transferência — 2026-12-01

- O provider unificado aceita inferência por adapters CLI existentes Codex e
  Antigravity via `LocalRuntime`; usa autenticação nativa, não exige
  `OPENAI_API_KEY`, e rejeita tools/stream/opções não suportadas. Execução
  autônoma continua distinta e permanece sob runtime/APL/ACR. Inferências reais
  Codex 0.172.0 e Antigravity 1.5.21 passaram pelo Model Gateway: evidência e
  recibos em [Gateway CLI real](evidence/gw02-gateway-cli-real-2026-12-01.md).
  OpenCode ausente permanece não bloqueante.
- Roteamento runtime tem prova sintética integrada de persistência de decisão,
  assignment e troca efetiva de executor no mesmo run. Cooldown explícito de
  quota e disponibilidade observada persistem no LiveEventBus SQLite; limites
  compartilhados são agrupados por provider quando conta individual não é
  observável. Ensaio simulado valida Codex→Antigravity sem consumir quota real.
- Planner suporta transferência restrita após quota Codex explicitamente
  reportada em modo inference-only. IFR comprova `NO_EFFECT_PROVEN`, policy
  persistida permite destino, intenção falha não tem resultado e geração
  transacional cerca instâncias obsoletas. O journal append-only mantém o
  snapshot original e deriva binding ativo. Testes preservam resultado de tarefa
  concluída, decisão, contexto/digest e impedem redispatch duplicado. Decisão:
  [ADR 0031](decisions/0031-safe-orchestrator-transfer.md).
- Ainda não há failover pós-spawn de tarefas executoras: sem reconciliação IFR /
  Git-Aware Review com prova segura, a operação não é redistribuída. Falhas
  genéricas e quota dos outros adapters não acionam transferência. Reidratação
  completa de plano/requisitos/checkpoints ao novo provider, API/local runtime,
  OpenCode instalado e invalidação completa do catálogo por falha permanecem
  pendentes.
- `apl next` tinha falha reproduzível: texto da tarefa incluía o caminho de
  teste futuro e repetia o mesmo critério da seção de aceite. Corrigido o
  duplicado e evitada geração de testes pytest para tarefas exclusivamente
  documentais; critérios e gates não foram alterados retroativamente. Testes
  focalizados agora cobrem o caso. Testes determinísticos usam CLIs simuladas e
  são distintos dos dois ensaios Gateway reais. Busca na suíte não encontrou
  testes pytest de providers reais sem limite; subprocessos de worker existentes
  têm timeout/cleanup. As inferências reais foram limitadas a uma requisição por
  CLI.
- Primeira fatia AF-ACA-01 em andamento: identidade e entrada da chamada são
  preservadas no journal e a autoridade tem geração cercada; a transferência
  não reidrata ainda todo o contexto necessário ao novo provider. Prompt Cache,
  memória hierárquica e otimização contextual seguem pendentes. AF-GW-02
  permanece IN_PROGRESS pelas dependências acima.
- Validação final desta implementação: seleção focada inicial resultou em 114
  passed e 1 falha de fixture (banco roles isolado sem `apl_cycles`); o teste foi
  corrigido para consultar configuração efetiva sem criar binding de ciclo.
  Regressões focadas pós-correção: 3 passed em 2,26 s; teste `apl next` incluído
  no conjunto amplo passou, assim como 114 outros testes. `agentflow check
  --profile quick` passou: config, compile e arquitetura (10 passed, 7,16 s).
  Uma execução anterior do quick check detectou ciclos introduzidos por tipos
  IFR no store; contratos serializados foram movidos para a fronteira da CLI e
  o check repetido passou sem editar o baseline.


## Checkpoint Continuidade Multiprovedor (Etapa A + Etapa B) — 2026-12-01

- **Etapa A (Revisão focalizada da transferência — ADR 0031)**:
  - Corrigido fencing de publicação de resultados em `src/agentflow/state/roles.py` (`RoleConfigurationStore.call()` agora revalida `authority_generation == current_generation` via `_verify_orchestrator_generation` dentro da transação SQLite antes de inserir em `role_call_results`).
  - Corrigida proteção contra sobrescrita de `authority_generation` pelo payload (`{**input_data, "authority_generation": authority_generation}`).
- **Etapa B (Context Rehydration — AF-ACA-01)**:
  - Implementado `src/agentflow/context_rehydration.py` (`rehydrate_orchestrator_context`) com recuperação seletiva de objetivo, instruções obrigatórias, requisitos, plano, critérios de aceitação, tarefas canônicas APL (`apl_authorized_run_tasks` via `role_cycle_bindings`, com fallback conservador ao `RoleConfigurationStore`), decisões/transferências (`ORCHESTRATOR_TRANSFERRED`), `SharedContextRegistry` deduplicado e `context_digest` canônico.
  - Integrado em `src/agentflow/cli.py` (`_role_planner` e `transfer_on_quota`) e `src/agentflow/apl/role_orchestration.py` (`JournaledOrchestrator.rehydrated_context`).
- **Validação executada**:
  - `py -3.13 -m pytest -q tests/test_context_rehydration.py`: **3 passed in 0.91s** (inclui recuperação completa, rejeição de request ausente, fencing de publicação mid-call e proteção contra spoof de `authority_generation`).
  - `py -3.13 -m agentflow.cli check --profile quick`: **exit 0**.
  - Dogfood multiprovedor completo (Etapa D) e reconciliação pós-spawn ampliada (Etapa C) permanecem como próximos passos.

## Checkpoint Pós-Spawn, Dogfood Controlado e AF-ACA-01 — 2026-12-01

- **Etapa C (Failover pós-spawn e reconciliação — implementado, ainda não integrado ao runtime)**:
  - Implementado `src/agentflow/apl/post_spawn_reconciliation.py` (`classify_effect_state`, `reconcile_post_spawn_failure`) integrando IFR (`IntelligentFailureRecoveryPolicy`, `EffectState.NO_EFFECT_PROVEN` / `RECONCILED_SAFE` / `UNKNOWN`), preservação de alterações em escopo e entrega de `rehydrated_context` ao substituto autorizado.
  - Ausência de alterações Git sem prova de ausência de efeitos externos é classificada conservadoramente como `EffectState.UNKNOWN` (sem retry automático).
- **Etapa D (Teste determinístico sintético — não homologação operacional)**:
  - Validado em `tests/test_post_spawn_reconciliation.py` (`test_controlled_multiprovider_dogfood_codex_to_antigravity_preserves_run_and_completed_tasks`): transferência sintética Codex → Antigravity após quota simulada, preservando o mesmo `request_id`, tarefas concluídas, `binding_generation == 1` e contexto reidratado.
- **AF-ACA-01 (Prompt Cache Optimization e Memória Hierárquica — implementado, ainda não integrado ao runtime)**:
  - Implementado `src/agentflow/prompt_cache.py` (`build_prompt_envelope`, `cache_hints_for_provider`, `HierarchicalMemory`) com prefixo determinístico (`prefix_digest`), hints adaptativos por provedor e preservação integral de `mandatory_instructions`.
- **Validação executada**:
  - `py -3.13 -m pytest -q tests/test_prompt_cache.py tests/test_post_spawn_reconciliation.py tests/test_context_rehydration.py`: **9 passed in 1.29s**.
  - `py -3.13 -m agentflow.cli check --profile quick`: **exit 0**.

## Checkpoint Integração, Configuração `[roles]` e Ensaio Operacional — 2026-12-01

- **Implementado e integrado ao runtime**:
  - `src/agentflow/apl/role_orchestration.py`: `JournaledOrchestrator._recovery_prefix()` valida integridade (`rehydrated_context_corrupt`), serializa via `prompt_cache.build_prompt_envelope()` e injeta o contexto reidratado nos prompts de `inspect_plan` e `observe_result` (`plan_initial` não recebe o prefixo nesta fatia); `recovery_context_digest` é incluído na entrada journalada após transferência.
  - `src/agentflow/context_rehydration.py`: `HierarchicalMemory` preserva `max_completed_tasks` recentes completos e move anteriores para `tasks.completed_older_ids`.
  - `src/agentflow/cli.py`: `transfer_on_quota` reutiliza `reconcile_post_spawn_failure()`; adicionada seção opcional `[roles]` em `src/agentflow/global_config.py` e subcomando `agentflow roles`.
  - `src/agentflow/apl/codex_planner.py`: hook de simulação `AGENTFLOW_FAULT_INJECT=codex-planner-quota-once` (apenas para dogfood operacional, com marcador em `.agentflow/runs/`).
- **Homologação operacional parcial (não concluída por lacunas reais de descoberta/worker)**:
  - Ver `docs/evidence/mp-continuity-dogfood-2026-12-01.md`: transferência automática `codex → antigravity` recusada conservadoramente (`agy` 1.5.21 sem subcomando `auth`/`status` → `authentication=unknown`; `codex` com `model_listing=unsupported`). `AF-GW-02`, `AF-PLT-04` e `AF-ACA-01` permanecem `IN_PROGRESS`.
  - Benchmark em bytes (sem tokenizador oficial): `4.744` bytes (reidratado) vs `17.769` bytes (dump completo do journal); `prefix_digest` estável entre chamadas.
- **Validação focada executada**:
  - `py -3.13 -m pytest -q tests/test_execution_roles.py tests/test_runtime_routing_failover.py tests/test_apl_authorized_execution.py`: **89 passed in 168.66s**.
  - `py -3.13 -m pytest -q tests/test_context_rehydration.py tests/test_post_spawn_reconciliation.py tests/test_prompt_cache.py tests/test_global_config.py`: **18 passed in 7.25s** (e `6 passed in 2.49s` em `tests/test_context_rehydration.py` após hook).
  - `agentflow check --profile quick`: **passed** (10 testes arquiteturais).

## Checkpoint Operational Readiness e Worker Persistence — 2026-12-01

- **Operational Readiness (Opção B + A)**:
  - Implementado `src/agentflow/agents/readiness.py` (`OperationalReadinessRecord`, `OperationalReadinessStore`, `normalize_model_id`, `probe_operational_readiness`) com tabela `operational_readiness`, TTL padrão de 300s, invalidação por versão/perfil/rate-limit, escopo estrito de `cli-default` (unificado com `native-default`) e preservação de `authentication="unknown"`.
  - Integrado em `src/agentflow/cli.py` (`transfer_on_quota`) e `src/agentflow/apl/role_orchestration.py` (`plan_initial` recebe `recovery_context_digest` e `recovery_prefix` quando `rehydrated_context` está presente).
  - `tests/test_operational_readiness.py`: **3 passed in 0.36s**.
- **Worker Persistence (`worker.py`)**:
  - `launch()` em `src/agentflow/worker.py` passou a gravar `stderr` em `.agentflow/runs/<worker_id>.err.log`.
  - Ensaio em `scratch/dogfood-mp2` (`dogfood-mp2-op2`) confirmou worker ativo (`active=true`, `pid=8052`, heartbeat atualizado).
- **Dogfood `scratch/dogfood-mp3`**:
  - `transfer_on_quota` foi alcançado após quota simulada do `codex`, mas `operational_readiness` permaneceu vazio (`READINESS: []`) e o run bloqueou conservadoramente com `orchestrator_provider_rate_limited` (sem despacho duplicado).

## Checkpoint Transferência Efetiva Codex → Antigravity (`dogfood-mp5`) — 2026-12-01

- **Causa raiz corrigida**: `src/agentflow/cli.py` passou `LocalRuntime(state_path.parent / "runs")` e `LiveEventBus` diagnóstico em rejeições; `src/agentflow/agents/readiness.py` passou a inicializar `git init` no diretório temporário de `probe_operational_readiness()`.
- **Evidência `scratch/dogfood-mp5`** (`docs/evidence/mp-continuity-dogfood-2026-12-01.md`):
  - `operational_readiness` registrou `antigravity` / `google-antigravity` / `gemini-4-hydrogen-low` como `ready` via inferência real.
  - `ORCHESTRATOR_TRANSFERRED` ocorreu (Codex → Antigravity, geração 1) no mesmo `request_id=753fbf3257021341127995c05ed61f72`, e o planner substituto Antigravity executou inferência real até `initial_plan_repair_exhausted`.
- **Validação final**:
  - `py -3.13 -m pytest -q tests/test_operational_readiness.py tests/test_context_rehydration.py tests/test_post_spawn_reconciliation.py tests/test_prompt_cache.py tests/test_global_config.py`: **23 passed**.
  - `agentflow check --profile quick`: **passed** (10 testes arquiteturais).

## Checkpoint Ciclo Integral Multiprovedor (`dogfood-mp8`) — 2026-12-01

- **Correções**:
  - `src/agentflow/apl/codex_planner.py`: hint acionável de `artifact_checks` em `_validation_evidence_missing:`.
  - `src/agentflow/context_rehydration.py`: corrigida coluna `t.job_id` em `_apl_task_summary()`.
- **Evidência `scratch/dogfood-mp8`** (`docs/evidence/mp-continuity-dogfood-2026-12-01.md`):
  - Transferência Codex → Antigravity (gen 1), `initial_plan` aprovado, `provided_plan` aprovado, execução `add-greet-module` e `result_decision` executados com inferências reais Antigravity.
  - Correlação `request_id=b2281d2e015e7d3e595ec55ba80832d8` ↔ `cycle_id=95f0582bc1cd75ba3418ab813cabed49` ↔ `run_id=apl-run-f12665d8a45f4b47b39f0dc0c022667e` (`status='blocked'`, `reason='ifr_intervention_required'`).
- **Validação final**:
  - `py -3.13 -m pytest -q tests/test_operational_readiness.py tests/test_context_rehydration.py tests/test_post_spawn_reconciliation.py tests/test_prompt_cache.py tests/test_global_config.py`: **24 passed**.
  - `agentflow check --profile quick`: **passed** (10 testes arquiteturais).

## Checkpoint Investigação `dogfood-mp8` e `dogfood-mp9` — 2026-12-01

- **Causa raiz `dogfood-mp8`**: `RESULT_DECISION` e IFR funcionaram corretamente; `code_review.py` levantou `ValueError:review_ambiguous_authorship` e o IFR preservou `blocked` (`evaluation_inconclusive_requires_evidence`).
- **Evidência `scratch/dogfood-mp9`** (`docs/evidence/mp-continuity-dogfood-2026-12-01.md`):
  - `operational_readiness` (`ready`), `ORCHESTRATOR_TRANSFERRED` (Codex → Antigravity, gen 1), correlação `request_id=649f519721fef450ea3605b0518b0981` ↔ `cycle_id=da089247217e98ae7cc7e7dcc8ab20eb` ↔ `run_id=apl-run-28321848f8a14b90a8c8aaa0e5722808`, encerrando `blocked` por `ValueError:review_context_unavailable`.
- **Validação final**:
  - `py -3.13 -m pytest -q tests/test_operational_readiness.py tests/test_context_rehydration.py tests/test_post_spawn_reconciliation.py tests/test_prompt_cache.py tests/test_global_config.py`: **24 passed**.
  - `agentflow check --profile quick`: **passed**.

## Checkpoint Correções Git-Aware Review (`SYSTEMDRIVE` + `code_review.py`) — 2026-12-01

- **Correções**:
  - `src/agentflow/runtime/local.py`: `"SYSTEMDRIVE"` preservado no ambiente Windows (`inherited`).
  - `src/agentflow/apl/code_review.py`: `requested` filtrado para caminhos presentes em `after["files"]` antes de `build_packet()`.
- **Evidência `scratch/dogfood-mp10`** (`docs/evidence/mp-continuity-dogfood-2026-12-01.md`):
  - `operational_readiness` (`ready`), `ORCHESTRATOR_TRANSFERRED` (Codex → Antigravity, gen 1), `initial_plan` aprovado e `provided_plan` encerrado com `orchestrator_blocked_plan`.
- **Validação final**:
  - `py -3.13 -m pytest -q tests/test_operational_readiness.py tests/test_context_rehydration.py tests/test_post_spawn_reconciliation.py tests/test_prompt_cache.py tests/test_global_config.py`: **25 passed**.
  - `agentflow check --profile quick`: **passed**.

## Checkpoint Integridade Git-Aware Review e `dogfood-mp11` — 2026-12-01

- **Correção**: `src/agentflow/review/context.py` (`build_packet`) agora classifica caminhos ausentes em `unavailable_requested` (`deleted` vs `not_found`) e mantém `review_context_unavailable` para arquivos ilegíveis/binários.
- **Validação determinística (`task-583`)**:
  - `py -3.13 -m pytest -q tests/test_code_review_flow.py tests/test_operational_readiness.py tests/test_context_rehydration.py tests/test_post_spawn_reconciliation.py tests/test_prompt_cache.py tests/test_global_config.py`: **51 passed in 534.07s**.
  - `agentflow check --profile quick`: **passed** (10 testes arquiteturais).
- **Evidência `scratch/dogfood-mp11`** (`docs/evidence/mp-continuity-dogfood-2026-12-01.md`):
  - `operational_readiness` (`ready`), `ORCHESTRATOR_TRANSFERRED` (Codex → Antigravity, gen 1), correlação `request_id=b8c43cfdca4f9704d237722ac05c50c3` ↔ `cycle_id=0b8cad658d13a194a2df6396a1fc6019` ↔ `run_id=apl-run-37305df4b76a4a209f27baa5d9cb20ed`, sem erros de revisão Git, encerrando `blocked` no gate `python-pytest` (`exit_code 4`).

## Checkpoint `classify_pytest_exit_code` e `dogfood-mp12` — 2026-12-01

- **Causa raiz `dogfood-mp11`**: BOM UTF-8 em `pyproject.toml` causou `pytest exit_code 4` (`usage_or_config_error`). Adicionado `classify_pytest_exit_code()` em `src/agentflow/validation/runtime.py`.
- **Evidência `scratch/dogfood-mp12`** (`docs/evidence/mp-continuity-dogfood-2026-12-01.md`):
  - `operational_readiness` (`ready`), `ORCHESTRATOR_TRANSFERRED` (Codex → Antigravity, gen 1), correlação `request_id=c4d11d13dc0bb5a38db8a92d5137604f` ↔ `cycle_id=d19e9afdf896336256d8cf6babee9203` ↔ `run_id=apl-run-39eefeb27ab8469cb76b9bdc1842b6a1`, encerrando `blocked` por `src/greet.py` ausente (sem `exit_code 4`).
- **Validação final**:
  - `py -3.13 -m pytest -q tests/test_operational_readiness.py tests/test_context_rehydration.py tests/test_post_spawn_reconciliation.py tests/test_prompt_cache.py tests/test_global_config.py`: **26 passed**.
  - `agentflow check --profile quick`: **passed** (10 testes arquiteturais).

## Checkpoint Classificação IFR, Prompt Cache Metrics e Orçamento Contextual — 2026-12-01

- **Validação & IFR**: adicionado `classify_validation_failure()` em `src/agentflow/apl/post_spawn_reconciliation.py` consumindo `classify_pytest_exit_code()` para distinguir `config_or_infra` vs `implementation` vs `unknown`.
- **AF-ACA-01**: adicionados `PromptCacheMetrics` (rastreamento determinístico de hits/misses por `prefix_digest`) e `optimize_context_budget()` (compactação progressiva preservando `mandatory_instructions` e `acceptance_criteria`) em `src/agentflow/prompt_cache.py`.
- **Validação final**:
  - `py -3.13 -m pytest -q tests/test_operational_readiness.py tests/test_context_rehydration.py tests/test_post_spawn_reconciliation.py tests/test_prompt_cache.py tests/test_global_config.py`: **30 passed**.
  - `agentflow check --profile quick`: **passed** (10 testes arquiteturais).

## Checkpoint Versionado `0586571` e Integração `PromptCacheMetrics` — 2026-12-02

- **Checkpoint versionado de referência**: commit `0586571` na branch `feat/intelligent-model-routing-phase-7` (`git diff-tree --no-commit-id --name-only -r 0586571` auditado: zero arquivos `.sqlite3`, `.db`, `.agentflow`, `SystemDrive`, `.env`, `secret`, `credential`, `__pycache__` ou `.pyc`).
- **Integração AF-ACA-01**: `JournaledOrchestrator._recovery_prefix()` em `src/agentflow/apl/role_orchestration.py` agora aplica `optimize_context_budget(..., max_bytes=self.max_recovery_bytes)` e registra `PromptCacheMetrics` (`prefix_hits`/`prefix_misses`).
- **Validação final**:
  - `py -3.13 -m pytest -q tests/test_operational_readiness.py tests/test_context_rehydration.py tests/test_post_spawn_reconciliation.py tests/test_prompt_cache.py tests/test_global_config.py`: **31 passed**.
  - `agentflow check --profile quick`: **passed** (10 testes arquiteturais).
