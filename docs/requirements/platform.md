# Especificação: plataforma e execução

## Objetivo e fronteiras

AgentFlow é um produto local independente, com CLI, planejamento, runtime e
persistência operacional. APL coordena estados, dependências, checkpoints,
recovery, limites e autorização de operações. Orquestrador decompõe e replaneja;
workers executam e produzem evidências; revisores/adversariais analisam de forma
independente. Adaptadores de provider permanecem substituíveis.

O estado do plano Markdown, a fila executável e a persistência SQLite são
conceitos distintos:

- `docs/implementation-plan.md` resume o roadmap de produto; especificações são
  versionadas em `docs/requirements/`.
- `.agentflow/spec.toml` e `tasks.toml` continuam contratos de projeto existentes
  quando usados. A fila `TASKS.json` é outra entrada suportada por `agentflow
  run/start`. Eles não são gravados neste checkout atualmente.
- APL/SQLite guarda execução, tarefas, tentativas, grants, eventos, checkpoints
  e evidências operacionais. `WorkerPool` mantém fila concorrente no seu banco.
  Esses dados não são substituídos por Markdown nem manualmente duplicados no
  backlog do produto.

## Requisitos aprovados

### P0 — execução persistente e reconexão universal (AF-PLT-04)

**Estado: IN_PROGRESS.** APL/SQLite é a autoridade única da execução. O Worker,
os comandos existentes e a fila operacional são reutilizados; interfaces são
clientes que podem anexar/desanexar sem se tornarem donas do run. Executar
`agentflow` dentro do projeto detecta o workspace Git, localiza execuções
recuperáveis/ativas e, sem execução aberta, permite iniciar novo trabalho. Uma
execução aberta é reconectada automaticamente quando não há ambiguidade; havendo
mais de uma, a sessão apresenta uma seleção numerada por status/atividade, sem
exigir que a pessoa memorize IDs. Retomada sempre passa pelos validadores APL/IFR
e reconcilia tarefas/efeitos antes de qualquer novo despacho. `unknown`, efeitos
possíveis, pausa explícita, cancelamento e bloqueio não elegível continuam
bloqueados; a interface nunca reescreve SQLite nem presume ausência de efeito.

O Worker deve sobreviver à sessão hospedeira e ser reiniciável a partir do estado
persistido. A reconexão incrementa cursores do `LiveEventBus`/LEC sem perder ou
duplicar eventos. Codex, Antigravity, OpenCode, AgentFlow CLI/TUI e MCP consultam
e controlam o mesmo run APL; identidade de executor/modelo, autorização,
checkpoint e outcomes continuam fixados no estado original. Fallback de modelo
somente usa alternativas configuradas/autorizadas; cota esgotada ou provider
indisponível não autoriza troca silenciosa nem repetição de efeito incerto.

#### Aceitação e evidências necessárias

1. **P0-01** Iniciar por Codex, fechar a sessão hospedeira e comprovar que Worker/run
   seguem persistidos; reabrir `agentflow` no workspace conecta ao mesmo run.
2. **P0-02** Desconectar um cliente SSH não interrompe execução controlada pelo Worker;
   reconectar localiza a mesma identidade APL.
3. **P0-03** Invocar somente `agentflow` no diretório do projeto detecta workspace, lista
   runs abertos quando necessário e reanexa sem prompt/ID quando há um candidato
   inequívoco.
4. **P0-04** Acompanhar e controlar a mesma execução por pelo menos um adapter externo
   adicional (OpenCode ou Antigravity) e por MCP, preservando os mesmos eventos,
   tarefas e run ID.
5. **P0-05** Simular indisponibilidade do processo orquestrador e transferir o controle
   pelo estado/Worker existentes sem duplicar tarefas nem trocar bindings.
6. **P0-06** Reiniciar Worker e demonstrar continuação sem perda de alterações; efeitos
   em andamento são reconciliados por APL/IFR antes de despacho.
7. **P0-07** Concluir a execução com o mesmo run ID, evidências e checkpoints persistidos.

Os cenários de SSH, CLI hospedeira, provider/cota, reinício do sistema e
adapters externos exigem evidência operacional específica; teste unitário ou
worker sintético não os homologa. A primeira fatia local cobre descoberta
read-only de runs abertos, seleção numerada sem ID, attach à execução ativa e
pedido de retomada pelo caminho APL/IFR; Ctrl+C desanexa sem cancelar e despachos
de retomada pendentes são deduplicados pelo identificador do run. Um run APL
sem mapeamento anterior do Worker pode ser adotado apenas após verificar a
integridade do estado persistido e a identidade/caminho exatos do workspace.
Esta fatia não homologa SSH, CLI externa, transferência de orquestrador nem
reboot.
Ensaio Windows operacional em 2026-12-01 confirmou que o Worker destacado
permanece fora do Windows Job Object e executa após saída exit 0 da CLI
hospedeira; MCP consultou o mesmo run/LEC. A tarefa desse run ficou bloqueada no
gate por testes planejados inexistentes. A reabertura TUI apresentou seleção,
mas não completou attach; não houve SSH, reinício nem conclusão aceita. O recibo
detalhado e limites estão em
`docs/evidence/persistent-reconnection-operational-2026-12-01.md`. Restante
permanece IN_PROGRESS até cada critério possuir recibo acessível.

### Continuidade de grants locais

Na continuidade por expiracao, APL emite um grant sucessor imutavel somente
apos revalidar o objetivo e plano por digest, workspace e identidade, escopo
exato, grafo de tarefas, politica financeira e limites iguais ou menores.
Tarefas completas e evidencias confirmadas sao reconciliadas sem repeticao.
Uma mudanca confirmada de versao da mesma CLI configurada pode ser vinculada
ao sucessor; troca de agente, identidade indisponivel ou ambigua, grant
revogado, cancelamento, pausa, BLOCK ou efeito desconhecido permanecem
bloqueados. O watchdog usa a fila existente e o gatilho de sucessao continua
sendo o bloqueio exato por expiracao, para nao clonar um dispatch ativo.
Validacao sintetica nao homologa providers reais.

- Init é idempotente e não substitui configuração existente; doctor é somente
  leitura; Docker é opcional.
- Seleção respeita agente explícito, integração chamadora, padrão de projeto e
  padrão nativo. Não adivinhar identidade pelo processo pai nem substituir
  silenciosamente agente/provider/modelo não autorizado.
- APL conserva IDs/digests canônicos, estado transacional, dependências,
  idempotência, quotas, cancelamento, fencing, checkpoints e recuperação
  conservadora de resultado desconhecido.
- Objetivos do mesmo projeto compartilham SQLite, mas cada plano/ciclo/run mantém
  o seu snapshot imutável e a identidade das tarefas no escopo APL. A fila
  legada `ExecutionStore` continua protegendo as identidades do seu plano
  corrente; iniciar outro objetivo não importa nem remove tarefas dessa fila.
  Execuções APL ativas do mesmo workspace são recusadas quando suas raízes de
  escrita se sobrepõem (incluindo relação pai/filho); escopos independentes
  podem avançar em ciclos distintos. Runs bloqueados e seus recibos permanecem
  preservados e consultáveis. Testes: `test_codex_skill_integration.py`,
  `test_apl_authorized_execution.py` e `test_phase5_schema.py`.
- Worker independente e MCP stdio persistem execução e retomada. Reconectar um
  cliente não encerra o worker.
- Em workspace recém-inicializado, o início gerenciado prepara os schemas
  operacionais SQLite e APL ausentes por meio dos inicializadores existentes;
  execução subsequente reutiliza o mesmo banco compartilhado. Cobertura focada:
  `test_worker_launch_initializes_operational_state_on_fresh_workspace` e
  `test_managed_start_initializes_apl_schema_before_contract_lookup`.
- O worker independente supervisiona sua fila e runs APL a cada 5 segundos,
  publica mudanças de saúde no `LiveEventBus` e expõe estado/diagnóstico/ação
  seguinte em `agentflow_status` e `apl run-status`. Os limites iniciais são
  configuráveis por `AGENTFLOW_SUPERVISOR_*`: despacho READY 15 s, heartbeat
  30 s, investigação 60 s, ausência de progresso 180 s e no máximo três
  recuperações de comando. Heartbeat atrasado sozinho não encerra processos.
  Após reinício, comandos interrompidos só são recolocados na fila quando a
  operação é idempotente e o estado APL permite; cancelamento IFR e efeitos
  desconhecidos permanecem bloqueados. O supervisor chama
  `recover_unfinished()` já existente para reconhecer owners mortos e nunca
  repete automaticamente tarefas com efeito incerto. Isso não reinicia um
  processo watchdog morto pelo próprio sistema operacional: uma chamada
  subsequente a `launch` detecta e substitui o worker, preservando a fila.
  Na janela entre o comando `start` gerenciado e a persistência do run APL, o
  worker não executa recovery sobre o comando que está prestes a despachar.
  Quando o run já existe, a reconciliação usa seu owner APL para sincronizar
  estado/ID no registro gerenciado; uma fila antiga não é diagnosticada como
  parada se o owner efetivo ainda está vivo. `worker status` sem ID consulta o
  run ativo. O fim do processo interlocutor não encerra esse worker; um worker
  ativo sem comando significa apenas que ele continua aguardando a fila, não que
  o run APL esteja em execução. Para um IFR bloqueado cujo resultado do executor
  foi bem-sucedido mas o gate determinístico aponta artefato ausente, o supervisor
  pode enfileirar uma única solicitação `resume` com ID estável na fila existente.
  O resume APL exige prova do ReviewJournal: Goldfish aprovou, não houve publicação,
  fingerprint continua igual, grant permanece válido e há tentativa disponível.
  Só então reconcilia efeitos e despacha instrução de correção para o critério
  pendente. BLOCK, gate falho genérico, efeitos desconhecidos, cancelamento,
  conflito ou falta de autorização continuam bloqueados. Testes:
  `test_supervisor_reconciles_live_apl_run_before_reporting_stale_queue`,
  `test_watchdog_queues_one_resume_for_recoverable_missing_artifact_gate`,
  `test_watchdog_automatically_queues_expiry_continuation_once_without_changing_authorization`,
  `test_watchdog_preserves_paused_cancelled_revoked_and_ambiguous_expiry_runs`,
  `test_watchdog_keeps_version_drift_as_expiry_continuation_blocker`,
  `test_ifr_reopens_only_unpublished_missing_artifact_for_focused_attempt` e
  `test_focused_gate_recovery_requires_approved_unpublished_missing_artifact`.
  Para contratos locais, o supervisor enfileira um único `resume` apenas quando
  o run está bloqueado pelo motivo exato `local_execution_contract_expired`, o
  contrato original permanece ativo, a expiração é confirmada, não há estados
  de tarefa falhos/desconhecidos/em voo, eventos de cancelamento/revogação ou
  drift da versão vinculada. O comando usa a fila existente; `apl run-resume`
  chama `continue_expired` somente quando `resume` retorna o erro exato de
  expiração e reutiliza a identidade `continuity:<run_id>`. Essa chamada
  revalida objetivo, bindings, escopo, limites e política financeira pelo
  contrato APL existente. Os testes do supervisor são sintéticos e demonstram
  elegibilidade/enfileiramento; não homologam provider real nem provam a
  execução de efeitos externos.
- Git-Aware Review preserva alterações prévias, usa baseline e scope explícitos,
  valida findings e correções, limita ciclos e não conclui sem gates/evidências.
  No inventário de arquivos não rastreados, repositórios Git aninhados são
  registrados como caminhos opacos e não são lidos como arquivos regulares. Um
  task cujo scope se sobreponha ao repositório aninhado é bloqueado; scopes
  disjuntos podem continuar sem alterar nem ocultar esse artefato.
  O ReviewJournal liga cada operation ID a run/cycle/task/attempt, binding e
  digest do baseline; snapshots guardam identidade do root/worktree, HEAD/ref,
  índice, estado de arquivos e diffs com hashes antes/depois; o receipt do
  processo relaciona executor/attempt/operation e digests stdout/stderr. Só
  mudanças dentro do scope, ausentes do dirty baseline e sem mudança concorrente
  de root/HEAD/índice podem ser candidatas a autoria do executor. Arquivos
  preexistentes, fora de scope, staged por terceiro ou mudanças simultâneas
  mantêm atribuição ambígua e bloqueiam a revisão. Isso não prova qual processo
  escreveu arquivo externo ao workspace. Na retomada de workspace isolado, o
  baseline é reidratado do snapshot imutável do ReviewJournal sem limpar/copiar
  alterações por cima. Rebase só é permitido com identidade Git/índice estáveis
  e preimages dos caminhos de publicação inalterados; metadados legados sem
  identidade suficiente falham fechados. Testes:
  `test_operational_workspace_restores_review_baseline_without_recopying_candidate_changes`
  e `test_operational_workspace_rebases_only_disjoint_source_changes_on_restore`.
- Execuções Codex sob APL solicitam sessão efêmera (`exec --ephemeral`) e
  acrescentam ao recibo existente operation ID, cwd canônico, escopo autorizado,
  perfil solicitado, sandbox apenas se observado, tipos de eventos/itens JSONL,
  chamadas de ferramentas por rótulo/status e hash da identidade de sessão quando
  fornecida. Conteúdo conversacional e IDs
  brutos não são copiados ao recibo. Ausência de evento/identidade é `unverified`,
  não evidência de bloqueio. Isso não demonstra isolamento interno do provider.
- Testes com executores simulados comprovam contratos locais, não disponibilidade
  ou comportamento de inferência real.

## Acesso e autorização

CLI e clientes MCP stdio locais operam nas permissões da conta do sistema
operacional; AgentFlow não implementa login, OAuth, token de sessão ou identidade
própria para esses clientes. Clientes da mesma conta não são isolados entre si.
Isso não remove APL: operações, ferramentas e escopos continuam autorizados e
revalidados no ponto de execução. Aprovação de mudanças/execuções prevista em
ADRs específicos é uma decisão distinta de autenticação de cliente; não
reinterpretar nem dispensar essas políticas sem decisão própria.

## Componentes de referência e aceite

Implementações atuais: `src/agentflow/cli.py`, `apl/`, `worker.py`,
`worker_pool.py`, `autonomous_runtime.py`, `state/`, `apl/code_review.py` e
`review/`. Ver os testes vinculados a AF-PLT-01..06 no
[registro mestre](index.md). Módulos novos dependem de contratos/protocolos; a
composição de implementações permanece na borda.

## Fluxos e invariantes verificáveis

- **Planejamento inicial do APL:** o contrato produzido pelo AgentFlow é a
  referência única enviada ao Elephant, com campos obrigatórios, enumerações,
  limites, raízes `allowed_scope_paths` exatas e IDs históricos reservados.
  O inventário de arquivos seguros e os caminhos autorizáveis são pré-condições
  distintas da identificação de tecnologias: se existirem arquivos seguros e
  caminhos autorizáveis, tecnologias desconhecidas podem prosseguir sem que o
  planejador invente ou presuma uma stack; ele deve usar o inventário e os
  caminhos disponíveis para propor o plano e a validação cabível. Se o
  inventário não contiver nenhum arquivo seguro, o planejamento bloqueia antes
  de solicitar o plano ao Elephant. Não se deduz que inventário vazio seja
  ambiente novo autorizável.
  `tasks[].paths` seleciona somente raízes autorizadas; arquivos específicos
  ficam em `artifact_checks.path`. IDs operacionais inválidos ou já usados em
  planos aceitos podem ser normalizados deterministicamente, preservando
  dependências e referências inequívocas; decisões BLOCK e intenção/escopo não
  são reescritos. Valores fixos de `expected` seguem o tipo do artefato. Erros
  estruturais ou de escopo recebem até três reparações, com rejeições registradas
  por digest/diagnóstico no RoleCallJournal, sem salvar a resposta privada.
  Repetição, falta de progresso ou esgotamento bloqueiam o planejamento; testes
  em `test_apl_initial_planning.py`, `test_apl_codex_planner.py` e
  `test_execution_roles.py` verificam essas fronteiras.
  Os cenários de tecnologias desconhecidas com arquivos seguros/caminhos
  autorizáveis e de inventário vazio bloqueado são cobertos em
  `test_apl_initial_planning.py` (testes locais sintéticos; não homologam
  inferência ou CLI de provider real).

- **Planejamento adaptativo por objetivo (AF-PLT-02):** a solicitação em
  linguagem natural é complementada por referências relevantes do inventário e
  trechos limitados dos requisitos/README locais. O CCG só contribui quando seu
  índice já existe; o planejamento inicial não força uma indexação. O prompt
  ajusta a decomposição à complexidade, resolve ambiguidades de baixo risco por
  convenções/contexto disponíveis e segue para implementação quando suficiente.
  Checks textuais devem provar a própria aceitação, usar expected relacionado ao
  critério e apontar para fonte/teste da mudança; rótulos genéricos ou módulos
  vizinhos semelhantes não comprovam o efeito.
  A recuperação atual não consulta automaticamente Goldfish/ASE nessa fase;
  esses mecanismos seguem nos pontos existentes em que são úteis. Testes
  focalizados cobrem o comportamento em `tests/test_apl_initial_planning.py` e
  `tests/test_apl_codex_planner.py`. Um dogfood Codex adicionou orientação ao
  prompt, mas permaneceu bloqueado porque o plano gerado apontou um check de
  texto para `initial_planning.py` enquanto o arquivo alterado foi
  `codex_planner.py`; esse run permanece bloqueado e intacto.

- **Inicialização/configuração:** `init` pode ser repetido; antes de gravar,
  detecta arquivos existentes e não os substitui. `doctor` apenas consulta.
  Configuração global e configuração de projeto mantêm seus escopos distintos.
- **Execução:** objetivo/especificação e tarefas alimentam APL; APL mantém estado
  e dependências; runtime/WorkerPool despacha somente tarefas liberadas e coleta
  resultados/evidências. O orquestrador pode replanejar dentro do contrato e não
  substitui a autoridade APL. A fila de compatibilidade por projeto não é
  registro de todos os objetivos: ciclos e runs APL já fornecem o isolamento e
  a persistência necessários. Antes de criar run, o SQLite serializa a detecção
  de escopos ativos conflitantes com `BEGIN IMMEDIATE`; no claim o binding é
  revalidado contra execuções concorrentes. Marcadores de capacidade (`network:`)
  e pseudoescopos `task:` não são caminhos de escrita.
- **Retomada:** estado e checkpoints persistidos determinam o que está pendente.
  Uma execução em estado incerto não é presumida concluída nem repetida se puder
  duplicar efeitos; usar o mecanismo de recovery existente e registrar a decisão.
- **Revisão:** Git-Aware Review compara baseline e alterações atribuíveis,
  preserva mudanças anteriores, limita correções e exige gates independentes.
  Finding ou declaração do agente não substitui evidência/gate.
  Uma publicação de correção registra preimage e fingerprint; interrupção após
  publicação ou resultado externo desconhecido não autoriza replay automático.

## Contratos, falhas e evidência

Entradas de planejamento (`.agentflow/spec.toml`/`tasks.toml` e `TASKS.json`)
são formatos suportados, não simultaneamente obrigatórios. A fila e journals
SQLite são estado de execução; Markdown/índice são memória do produto. IDs,
digests, leases/fencing e contratos de recuperação existentes devem ser
preservados; esta especificação não redefine schemas ou transações.

Falha de adapter/provider pode ser indisponibilidade, resultado de qualidade,
resultado operacional desconhecido ou bloqueio de autorização; não colapsar
esses estados em “falhou” sem evidência. Cancelamento e limite de tentativas
seguem o grant/policy existente. Sem provider/config selecionado, usar apenas o
default permitido pela configuração vigente, sem troca silenciosa.

`agentflow check` oferece verificações locais `quick`, `standard` e `full`, sem
inferência real. A execução do processo e a confirmação do efeito são dimensões
separadas: nos gates de revisão, critérios PASS/FAIL/INCONCLUSIVE geram estado
`confirmed`/`missing`/`inconclusive` e digest de recibos no evento existente do
ReviewJournal. Isso confirma somente os critérios efetivamente executados; não
infere efeitos arbitrários nem muda atribuição/recovery. Ver [AF-VER-01](verification.md).

### Proveniência Git Review — evidência de regressão

`ReviewJournal.begin` associa baseline digest, binding, cycle/run/job/attempt e
operation ID; `executor_result` persiste receipts do processo; snapshots
append-only guardam fingerprint, identidade Git/workspace e mudanças por path
com preimage/postimage e atribuição; publicação registra fingerprint e
preimages; `final` guarda gates e resolução. O evento de snapshot não autoriza
por si só a operação: qualquer mudança ambígua bloqueia antes de gates/análise.

`tests/test_code_review_flow.py` cobre workspace limpo e source atribuível
(`test_real_runtime_end_to_end_review_correct_gates_re_review_and_orchestrator`,
`test_in_scope_executor_candidate_does_not_hide_out_of_scope_ambiguous_files`),
arquivos user staged/unstaged/untracked, writer concorrente, arquivo novo fora
do scope bloqueando a revisão, publicação interrompida, resultado desconhecido
e retomada sem redispatch. A evidência real reconciliada desta tentativa mostra
que um arquivo scoped pode ser candidato enquanto alterações externas no mesmo
snapshot bloqueiam conservadoramente o conjunto; ver
`docs/evidence/egm-real-run/provenance-reconciliation.json`.

## Mapa de teste

O índice vincula AF-PLT-01..06 a testes existentes. Em particular, `test_local_entrypoint.py`
e `test_global_config.py` cobrem fronteira de init/config; `test_planning.py`,
`test_phase5_planning.py` e `test_task_queue.py` cobrem planejamento; APL/recovery
e testes de schema cobrem persistência; `test_worker_and_mcp.py` e
`test_p1_autonomous_execution.py` cobrem worker/MCP/runtime; `test_code_review_flow.py`
cobre revisão. Execução sintética valida contrato local; não demonstra inferência
real, isolamento de processo nem comportamento não testado de provider.

## Lacunas

Esta visão agrupa requisitos de várias fases e não pretende substituir contratos
específicos das ADRs de persistência, consentimento, papéis e Git. Onde houver
conflito, seguir o ADR aplicável e registrar o vínculo no requisito; não inferir
semântica ausente de resumos históricos.

## Evidência funcional vinculada a critérios

`ValidationCheck.criterion_ids` é opcional e seus IDs são propagados pelo
planejamento inicial até o payload do gate objetivo. Checks legados sem esse
campo continuam desserializáveis/serializáveis na forma anterior; não comprovam
critérios individualmente quando não há `artifact_check`. Quando existem testes
focados no escopo, o planejador os seleciona e associa aos critérios pelos
termos do critério/teste; para tarefa de critério único, usa testes disponíveis
sob as raízes declaradas pela tarefa. O gate só declara evidência funcional para
IDs explicitamente associados, pode associar um check a vários critérios e
rejeita critérios sem check vinculado ou artifact check aprovado. `artifact_check`
permanece opcional e preserva sua validação e diagnóstico IFR de ausência.

Cobertura focalizada: `tests/test_objective_gate.py` e
`tests/test_apl_initial_planning.py`. Compatibilidade de checks legados e
recuperação continuam no mesmo gate/APL/IFR, sem novo gate ou subsistema.
