# Plano mestre de implementação

Atualizado em 2026-12-01. Esta é a visão concisa do produto; requisitos e estados
canônicos vivem no [registro mestre](requirements/index.md) e nas
[especificações modulares](requirements/index.md). O padrão documental fica em
[specification-standard.md](requirements/specification-standard.md).

## Objetivo

Desenvolver AgentFlow, um orquestrador local e independente de providers, capaz
de planejar, delegar, executar, observar, revisar e recuperar projetos com
integridade de estado e permissões operacionais verificáveis.

## Arquitetura

- **Core/APL:** estado, tarefas, dependências, limites, autorização operacional,
  checkpoints, recovery e persistência SQLite.
- **Orquestrador:** interpretação, decomposição, atribuição, replanejamento e
  consolidação.
- **Workers/executores:** implementação e evidências por adaptadores configurados.
- **Revisores:** análise independente e correção Git-Aware sob escopo e gates.
- **ACR/ASE:** capacidades e permissões efetivas; especialização e memória
  verificável, respectivamente.
- **ACP/ASD e comunicação:** contratos internos compactos/semânticos e otimização
  mensurada; MCP JSON-RPC público não é substituído.
- **CCG Core:** subsistema opcional e independente, com API pública e adaptadores
  AgentFlow; indisponibilidade não bloqueia execução normal.
- **EGM:** isolamento cognitivo, handoffs estruturados e revisão adversarial de
  artefatos por extensões dos contratos existentes; não cria outro orquestrador
  ou sistema Git Review.
- **Verificação:** `agentflow check` combina os verificadores existentes por
  custo e fornece evidência de gates sem converter saída de processo em efeito
  confirmado; ver [requisito AF-VER-01](requirements/verification.md).

Detalhes e limites: [arquitetura](architecture.md), [plataforma](requirements/platform.md),
[observabilidade](requirements/observability.md), [ACR](requirements/acr.md),
[ASE](requirements/ase.md), [comunicação](requirements/communication.md),
[CCG](requirements/ccg.md) e [EGM](requirements/egm.md).

## Estado e prioridade

- **IN_PROGRESS — Master Development Mission AF-MDM-01..08:** execução
  sequencial com critérios canônicos em
  [requisitos da missão](requirements/master-development-mission.md). O ciclo
  gerenciado `master-mission-2026-12-02` usa o Worker persistente. Maturidade e
  evidências são atualizadas por entrega; o plano sequencial legado de seis
  etapas não reduz o escopo atual de oito entregas.

- **P0 IN_PROGRESS — AF-PLT-04:** execução independente da interface, fonte
  persistente APL/SQLite, reconexão automática por workspace e recuperação
  conservadora por IFR. Reutiliza Worker/Watchdog, LEC/LiveEventBus, MCP e
  bindings atuais; primeira fatia implementa descoberta read-only, seleção
  numerada quando há vários runs, attach a Worker/owner ativo, retomada delegada
  a APL/IFR quando ambos estão inativos, detach sem cancelamento e deduplicação
  da retomada pendente. Ensaio Windows confirmou Worker fora do Job Object após
  saída da CLI e consulta do mesmo run por MCP; a tarefa real bloqueou no gate por
  testes planejados inexistentes. SSH e attach CLI reaberta não estão homologados.
  Ver evidências no checkpoint 2026-12-01 e [Plataforma](requirements/platform.md).

- **VERIFIED localmente — AF-CLI-01:** sessão terminal `agentflow` sem argumentos,
  solicitações APL gerenciadas, LEC incremental e comandos de controle; estado e
  evidências canônicos em [requisitos](requirements/index.md) e no checkpoint
  2026-11-30. Smoke real Windows/Codex concluído em workspace isolado.

- **IMPLEMENTED — AF-LEC-01:** checklist state-derived no APL/LiveEventBus,
  CLI/MCP, inspeção IFR e gates/timeout proporcionais. Critérios em
  [LEC](requirements/lec.md); evidência no checkpoint 2026-11-29.

- **AF-ASE-03:** atualização incremental do perfil frontend existente para
  design engineering adaptativo; estado e evidências ficam no registro
  canônico. Browser e provider reais não são presumidos.

- **VERIFIED localmente:** AF-APB-01 ? skills Codex/Antigravity cover Init,
  Plan/APB and Start consent; global adoption backs up prior files and uses a
  workspace-independent runtime. Synthetic tests only, with no real CLI
  certification; see [requirement](requirements/apb.md).

- **VERIFIED localmente:** AF-VER-01 — `agentflow check` quick/standard/full,
  regras arquiteturais com localização e evidência de efeito separada do status
  do processo; perfis exercitados sem inferência real.
- **VERIFIED com testes locais:** fundação/execução, Observabilidade 2.0, ACR
  controlado, perfis e memória ASE, codec ACP v1 e AF-CCG-01..07. Testes com
  adaptadores locais não homologam inferência real.
- **VERIFIED localmente:** AF-CCG-08 — as cinco consultas selecionáveis por
  tarefa chegam ao worker sob capacidade ACR/APL específica; testes incluem
  negação. AF-CCG-09 está VERIFIED para consulta CCG ACP+ASD com fallback.
- **IN_PROGRESS:** AF-EGM-01 — isolamento de payload coberto localmente; a
  certificação Codex 0.172 confirmou invocações efêmeras com identidades
  distintas, mas não prova ausência de memória interna do provider. AF-EGM-02/03
  estão VERIFIED no contrato local com testes acessíveis; AF-EGM-04..06 foram
  verificados com callbacks locais; AF-EGM-07 está VERIFIED localmente no ciclo
  automático Git Review/APL com correção, gates, revisão focalizada e recovery
  simulados. Não há provider real homologado.
- **VERIFIED localmente:** AF-COM-02 (ASD persistido/versionado com recuperação e
  integração ACP+ASD); sem benchmark ou alegação de economia de tokens.
- **IN_PROGRESS:** AF-EGM-08 (contexto EGM via CCG/ACR/ASE) e AF-EGM-09
  (ACP/ASD integrado aos handoffs EGM). **PLANNED:** Communication Optimizer
  2.0, roteamento inteligente e AF-EGM-10..12.
- **VERIFIED localmente — AF-GW-01:** provider OpenAI-compatible por contrato
  substituível, configuração global opcional, integração opt-in ao dispatcher e
  runtime sob ACR/APL, tool calls não executadas e adapters CLI preservados.
  Testes sintéticos focados e `agentflow check --profile quick` passaram; API
  real não foi exercitada. **IN_PROGRESS — AF-GW-02:** Antigravity listou 21
  modelos observados, entrou no ACR e concluiu uma inferência real headless em
  plan/sandbox; Codex reportou login via comando oficial sem inferir acesso a
  inferência; OpenCode ausente é isolado. Cache seletivo, APIs/runtimes locais,
  failover e transferência de orquestrador seguem pendentes. **PLANNED — AF-ACA-01:**
  adaptar integridade, cache, memória, reidratação e otimização de contexto às
  capacidades observadas, reutilizando os mecanismos existentes. O Executor Nativo
  independente de CLI e o tokenizador PT-BR permanecem etapas futuras; `artifact_check`
  fica fora desta fatia concluída.
  Ver
  [Gateway](requirements/gateway.md), [comunicação/ACA](requirements/communication.md)
  e checkpoints datados.
- AF-PLT-02 mantém-se IMPLEMENTED; planejamento inicial agora fornece contrato
  autoritativo ao Elephant, reserva IDs históricos, recupera referências
  relevantes sem indexar CCG automaticamente e orienta decomposição proporcional
  com resolução de ambiguidades de baixo risco. O dogfood Codex implementou o
  prompt, mas seu gate gerado apontou arquivo incorreto e o run está preservado
  como bloqueado; não declarar entrega autônoma completa até corrigir esse
  alinhamento de critério. AF-OBS-02 adiciona métricas derivadas de APL/recibos;
  Gateway inicial está verificado localmente, enquanto acesso universal e ACA
  continuam planejados. Ver
  [especificação da plataforma](requirements/platform.md), [gateway](requirements/gateway.md)
  e checkpoint datado.
- AF-PLT-03 usa `cycle_id`/`run_id` existentes para objetivos independentes e
  recusa execuções ativas com sobreposição de caminhos de escrita. A fila legada
  conserva suas identidades. Retomar APB pelo runtime requer baseline Git sem
  alterações preexistentes no escopo; Git-Aware Review bloqueou a execução
  atual antes do agente alterar arquivos, preservando o estado. Ver checkpoint
  operacional datado.

Ordem canônica, IDs, dependências, critérios, caminhos de código e testes:
[registro mestre de requisitos](requirements/index.md). A tabela nesse registro
é o backlog de produto; não duplicar estado aqui.

## Dependências principais

```text
APL/runtime/Observabilidade → ACR → ASE
ACP codec → CCG ACP ─────────────────────────┐
ASD versionado ──────────────────────────────┴→ CCG ACP+ASD (AF-CCG-09)
ACP codec + ASD → Communication Optimizer 2.0
ACR + ASE + Observabilidade → Intelligent Agent Routing
CCG-01 → CCG-02 → CCG-03 → CCG-06 → CCG-07
CCG-03 → CCG-05 → CCG-07
CCG-03 + ACR + ASE → CCG-08
CCG-03 + ACP + ASD → CCG-09
EGM-03 → EGM-04
EGM-03 → EGM-05 → EGM-06
EGM-03 + Git Review → EGM-07
EGM-04 + ACP + ASD → EGM-09
EGM-02 + PLT-02 → EGM-08 → EGM-11
EGM-01 + CCG-03 + ACP → EGM-10
EGM-04..11 → EGM-12
```

AF-CCG-08, AF-EGM-01..07 e ASD avançam em trilhas independentes após suas bases
locais. CCG+ACP avança com AF-COM-01; CCG+ASD requer AF-COM-02 e está verificado
para a consulta coberta. CCG-10..12 avançam quando seus dados/medidas forem
necessários e não bloqueiam integrações independentes. Dependências completas
ficam nos roadmaps modulares [CCG](requirements/ccg.md) e
[comunicação](requirements/communication.md).
EGM-01..03 reutilizam handoff, `SubagentDispatcher`, Git-Aware Review e APL;
contexto CCG é opcional e não bloqueia a primeira entrega. Ver
[roadmap EGM](requirements/egm.md) e [registro](requirements/index.md).

## Invariantes

- Sem dependência ou integração Orqen; sem imposição de provider.
- CLI e MCP stdio locais não têm autenticação própria; APL continua controlando
  operações, capacidades, escopos e limites.
- Não sobrescrever configuração/estado do usuário, não fazer commit/push/merge e
  não executar Git destrutivo sem instrução explícita.
- Reutilizar persistência, dispatchers, APL, WorkerPool e observabilidade já
  existentes; não duplicar subsistemas.
- Nenhum retry inseguro de resultado incerto; não declarar sucesso sem evidência.
- Preservar compatibilidade Windows/Linux e diferenciar testes sintéticos de
  execução real de provider.

## Continuidade operacional

Os itens em andamento seguem a ordem topológica acima: AF-CCG-08, AF-EGM-01..03,
AF-COM-02 e a fatia ACP de AF-CCG-09 podem progredir sem bloqueio global.
Cada trabalho novo registra requisito, aceite, dependências e testes no
[fluxo de persistência](requirements/workflow.md),
implementa incrementalmente e atualiza status/evidências no registro. APL,
`TASKS.json`, `.agentflow/spec.toml`/`tasks.toml` permanecem mecanismos de
execução de projeto; não substituem requisitos do produto.

O plano detalhado histórico foi preservado em
[implementation-plan-history.md](implementation-plan-history.md). ADRs ativos e
históricos permanecem em [decisions/](decisions/); decisões novas seguem
[ADR 0027](decisions/0027-persistent-product-requirements.md), [ADR 0028](decisions/0028-local-client-authentication.md),
[ADR 0029](decisions/0029-native-code-context-graph.md) e
[ADR 0030](decisions/0030-native-egm-integration.md). O índice de decisões
está em [decisions.md](requirements/decisions.md).
