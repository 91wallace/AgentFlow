# AgentFlow EGM — requisitos e matriz de aderência

## Disponibilidade da especificação local

Na revisão de 2026-11-25, `docs/requirements/egm.md` não existia no checkout
nem em seu histórico Git. A solicitação atual referencia uma especificação
canônica aprovada e aponta que AF-EGM-09 corresponde a ACP/ASD; essa associação
foi restaurada abaixo sem inferir critérios adicionais da especificação
histórica ausente. O restante da matriz deve ser conferido contra o documento
integral quando disponibilizado. A lacuna permanece explícita.

## Referência oficial e adaptação

O [README oficial](https://github.com/google/elephant-goldfish-model), o
[guia de workflow](https://github.com/google/elephant-goldfish-model/blob/main/docs/getting_started.md),
a [arquitetura](https://github.com/google/elephant-goldfish-model/blob/main/docs/designs/architecture.md)
e o [protocolo de revisão](https://github.com/google/elephant-goldfish-model/blob/main/docs/designs/review.md)
descrevem o Elephant como agente com contexto amplo que produz artefatos de
especificação, e Goldfish como revisores em contexto novo que analisam o artefato
e suas fontes. O guia descreve handoffs/artefatos, revisão em cinco estágios,
relatórios e checagem de drift; a arquitetura oficial distingue skills, personas,
standards e documentação viva. AgentFlow implementa essa filosofia por seus
contratos internos, perfis e dispatcher existentes; não importa código/plugin
nem impõe harness/provider. A revisão local é consultiva e não substitui gates
APL, testes ou julgamento humano. A documentação oficial informa licença Apache
2.0 e que o projeto não é um produto oficialmente suportado pelo Google.

## Matriz de aderência observada

| Capacidade EGM | Estado no AgentFlow | Evidência / lacuna |
| --- | --- | --- |
| Delegação para papel adversarial configurado | **Parcial; correção aplicada** | `GlobalConfig.adversarial` e flag já existiam. `SubagentDispatcher` antes escolhia `worker_default`; agora resolve o agente adversarial configurado. `test_egm_review.py` e `test_p1_autonomous_execution.py`. |
| Handoff estruturado entre tarefas | **Implementado como base reutilizável** | `planning.handoff` valida JSON e limita contexto às dependências diretas. EGM usa esse contrato, sem novo formato persistido. |
| Revisão Git-Aware independente | **Implementado, não equivale ao Goldfish de especificações** | `ReviewedJobExecutor` registra snapshots/digests, findings ancorados, correções limitadas e gates; utiliza revisor configurado. Ver `test_code_review_flow.py`. |
| Goldfish com artefatos e fontes explícitas, sem histórico conversacional | **Primeira fatia implementada** | `review/egm.py` cria pacote versionado/digested apenas do handoff e snapshots listados; `AutonomousRuntime.review_goldfish` despacha pelo papel adversarial e valida achados contra linhas. Não prova isolamento interno de providers/harnesses. |
| Contexto de revisão limitado e evidências verificáveis | **Parcial/implementado na fatia** | Pacote não aceita campo de conversa; caminho/arquivo e citação são verificados. A revisão Git já tem contexto seletivo, digest e validação de evidências. |
| Revisão em várias etapas/múltiplos perfis Goldfish e síntese | **Implementado localmente** | Classificação de risco seleciona rubricas/estágios; fan-out limitado e síntese determinística. Testes sintéticos não homologam sessões externas. |
| Brainstorm, draft, resolução interativa e artefatos de design | **Ausente** | Não há fluxo de autoria de especificações EGM, relatório persistente de revisão ou ferramenta de resolução. |
| Bootstrap de documentação e relatório de drift | **Ausente** | CCG local indexa estrutura/relações; não compara especificações vivas contra implementação. CCG é opcional e não dependência de EGM-01..03. |
| Autoridade, implementação e aceitação | **Compatível com controle existente** | APL/gates continuam soberanos. Revisão Goldfish não concede grants, modifica arquivos nem aceita uma execução. Gates de feedback humano do plugin não são impostos em toda execução local. |

### Evidência operacional da tentativa real inconclusiva — 2026-11-26

Inspeção somente de leitura do JSONL persistido e do estado na fixture confirmou
que um comando PowerShell escreveu e leu `MAX_RETRIES = 3` no arquivo scoped.
O mesmo comando terminou com exit code 1 porque `python -c` encontrou o alias da
Microsoft Store sem interpretador. O processo Codex pai retornou exit 0; esse
receipt não comprova o teste Python. A prova sanitizada de eventos/IDs e hashes
está em `docs/evidence/egm-real-run/executor-jsonl-reconciliation.json`. O
ReviewJournal continuou bloqueado por arquivos externos de autoria ambígua,
sem chamadas Goldfish, gates ou publicação. A origem dos arquivos externos, cwd
efetivo e sandbox aplicado não são integralmente atestados pelos receipts
persistidos. Nenhuma operação foi repetida e nenhuma proteção foi relaxada.

Dois probes reais distintos Codex 0.172.0 em fixtures frescas, usando
`workspace-write` solicitado pelo harness e `SystemDrive=C:`, retornaram 0 sem
arquivo pedido nem mudanças Git. Os registros retidos contêm somente tipos de
evento de topo e hashes, sem payloads JSONL, tipos dos itens, cwd ou atestado de
permissão efetiva; portanto não permitem determinar se uma ferramenta foi
chamada nem localizar a causa. O erro do alias Python no attempt anterior não é
explicação comprovada para esses probes. Evidência e limites:
`docs/evidence/egm-real-run/sandbox-probe-reconciliation.json`.

## Roadmap provisório AF-EGM-01..12

Os estados abaixo descrevem somente o escopo disponível no checkout; critérios
serão reconciliados com a especificação local integral quando recebida.

| ID | Entrega e aceite provisório | Dependências | Estado |
| --- | --- | --- | --- |
| AF-EGM-01 | Isolamento cognitivo: pacote Goldfish contém handoff e artefatos permitidos, com digest, sem histórico da conversa | AF-PLT-04, AF-ASE-01 | IN_PROGRESS |
| AF-EGM-02 | Handoff estruturado validado e restrito a fontes diretas por `planning.handoff`; pacote saneado, fontes/digests validados | AF-PLT-03 | VERIFIED localmente — `test_egm_review.py`, `test_handoff.py` |
| AF-EGM-03 | Revisão Goldfish via reviewer adversarial independente do `SubagentDispatcher`; achados citam linhas verificáveis e eventos de revisão são observáveis | AF-EGM-01, AF-EGM-02, AF-PLT-05 | VERIFIED localmente — `test_egm_review.py`; adaptadores simulados, sem homologação de provider |
| AF-EGM-04 | Relatórios de revisão persistentes, vinculados a digest/versionamento do artefato | AF-EGM-03, AF-OBS-01 | VERIFIED localmente — eventos persistentes LiveEventBus e teste sintético |
| AF-EGM-05 | Rubricas e estágios de revisão composicionais sem criar outro Git Review | AF-EGM-03 | VERIFIED localmente — risco adaptativo seleciona rubricas/estágios e prompt aplica foco por estágio |
| AF-EGM-06 | Síntese/deduplicação de achados de múltiplos revisores isolados | AF-EGM-05, AF-ASE-01 | VERIFIED de contrato local — fan-out, deduplicação e proveniência determinísticas; callbacks simulados |
| AF-EGM-07 | Triage/resolução dos achados reutiliza correção e validação Git-Aware/APL | AF-EGM-03, AF-PLT-05 | VERIFIED localmente — integração vertical exercitada em `test_code_review_flow.py`; não homologa provider real |
| AF-EGM-08 | Artefatos de conceito/especificação com proveniência, referências e handoff para implementação; contexto Elephant e Goldfish via CCG/ACR/ASE, autorizado e independente | AF-EGM-02, AF-PLT-02, AF-CCG-03, AF-ACR-02, AF-ASE-01 | IN_PROGRESS — recuperação CCG role-scoped usa ACR/APL e agora mapeia Elephant ao `orchestrator` configurado (antes usava incorretamente `worker_default`). Goldfish segue contexto independente. Ainda falta conectar recuperação arquitetural à autoria da especificação e demonstrar o fluxo com provider real. `test_egm_review.py`. |
| AF-EGM-09 | Comunicação EGM via envelope ACP tipado/versionado e referência ASD com versão/digest; incompatibilidade usa fallback integral ou rejeição explícita | AF-EGM-04, AF-COM-01, AF-COM-02 | VERIFIED localmente — `GoldfishReview` agora codifica e resolve cada pacote/stage por ACP+SharedContext antes do dispatch; envelope mantém autorização, operação, digests de fontes e referência de contexto. ASD seleciona compactação quando possível; falha/ausência conserva envelope ACP integral. Testes: transporte operacional, fallback ASD e round-trip/referências em `test_egm_review.py`, `test_compact_protocol.py`, `test_semantic_dictionary.py`. A validação usa adaptadores sintéticos; provider Goldfish real indisponível no host. |
| AF-EGM-10 | Seleção de contexto via CCG/SharedContextRegistry sem depender da disponibilidade do CCG | AF-EGM-01, AF-CCG-03, AF-COM-01 | PLANNED |
| AF-EGM-11 | Drift entre artefatos de design e código com evidências e limitação explícita | AF-EGM-08, AF-CCG-03, AF-CCG-05 | PLANNED |
| AF-EGM-12 | Compatibilidade com executores configurados, métricas e regressão de qualidade | AF-EGM-04..11, AF-OBS-01 | PLANNED |

## Primeira fatia técnica

Implementação em `src/agentflow/review/egm.py`; exposição pelo método
`AutonomousRuntime.review_goldfish`; seleção do executor adversarial pelo
`SubagentDispatcher`; handoff existente em `planning/handoff.py`; eventos via
`LiveEventBus`. `tests/test_egm_review.py` testa o fluxo com callback executor
local: contrato EGM/handoff/dispatcher **17 testes focados aprovados**;
regressão Git Review, handoff, dispatcher e papéis **55 aprovados**; suite geral
**959 passed, 1 skipped** em 2026-11-25. Isso
valida contrato/dispatch AgentFlow, não chamada real de provider nem garantias
internas de isolamento de harness externo. O reviewer
Goldfish só opera quando configuração local declara revisor adversarial
habilitado e independente. CCG e AF-CCG-08 avançam em paralelo; EGM-01..03 não
dependem da conclusão do CCG.

## Complemento de execução — 2026-11-25

Os IDs e critérios AF-EGM-01..03 permanecem inalterados. O pacote para Goldfish
agora remove `decisions`, `verified`, `next_notes` e `blocker` do handoff do
executor, mantendo caminhos/exports e snapshots exatos dos artefatos com seus
digests. Isso evita transmitir avaliações antecipadas e preserva evidência
objetiva. O teste `test_private_executor_marker_is_absent_from_goldfish_channels_and_recovered_session`
grava marcador sintético no contexto privado e referência de memória, recria o
runtime com o mesmo run (recuperação), despacha revisão e verifica que o
marcador não chega ao pacote/callback nem ao handoff. O marcador continua
presente no armazenamento privado, como esperado. Testes callback provam a
fronteira e as entradas do AgentFlow; não provam sessão nova no harness nem
ausência de memória interna opaca de provider. Como a sessão efetiva é externa
ao contrato do dispatcher, isolamento de sessão ainda não está comprovado e
AF-EGM-01/03 continuam `IN_PROGRESS`.

## Sessões, rubricas e resolução — 2026-11-25

### Certificação Codex CLI 0.172.0 — 2026-11-25

O CLI 0.172.0 passou certificação controlada e foi incluído explicitamente na
allowlist `TESTED_VERSIONS` do adaptador. Evidências persistidas em
`docs/evidence/codex-cli-0.172.0/` registram execuções reais de
`codex exec --ephemeral --json -` com stdin, eventos JSONL, conclusão e
retorno estruturado parseado; duas identidades `thread.started` distintas;
falha de schema; cancelamento do processo após início; e uma chamada real pelo
`CodexCLIPlannerAdapter`/LocalRuntime. Testes de regressão do adaptador:
`tests/test_codex_adapter.py` (13 passed); regressão focada ampliada:
56 passed em `test_code_review_flow.py`, `test_egm_review.py`,
`test_codex_adapter.py`, `test_apl_codex_execution.py` e
`test_agent_selection.py`.

As invocações de certificação usaram overrides sandbox por chamada na fixture;
nenhuma permissão ou configuração global foi alterada. O adaptador mantém a
configuração nativa do CLI em produção. O contrato AgentFlow declara
tracking/cancelamento/recuperação de sessão não suportados; cancelamento
observado é encerramento local do processo e recovery permanece responsabilidade
do APL/estado. Não foi chamado `exec resume`, portanto sua mudança de contrato
não afeta esse caminho efêmero. Identidade distinta e ausência de nonce anterior
no segundo resultado são evidência observável de invocações, não prova sobre
memória interna opaca do provider.

### Estado da tentativa EGM real — 2026-11-25

O Elephant real produziu e APL validou especificação/tarefas com digests,
registradas em `docs/evidence/egm-real-run/specification.json`. Houve dispatch
real de uma tarefa do executor. APL registrou `evidence_evaluation_inconclusive`,
`quality_result=INCONCLUSIVE` e `effect_state=effects_possible`, bloqueando retry
automático por não haver evidência segura de resultado. O evento Git Review
subjacente ficou `BLOCKED` com `review_ambiguous_authorship`. A reconciliação
somente leitura encontrou baseline HEAD/index estáveis e um arquivo untracked
preexistente (`isolated-global-config.toml`) fora do escopo. Esse arquivo não
mudou e não causou o bloqueio. O snapshot marcou `src/retry_policy.py` como
`executor_candidate` e três arquivos novos em
`%SystemDrive%/ProgramData/Microsoft/Windows/Caches` como `ambiguous` por estarem
fora do scope APL. Esses arquivos são o gatilho observável; seu autor não é
comprovado. Não houve staging, commit ou publicação. O ReviewJournal contém
somente `executor_result`, `snapshot-0` e `final`; zero chamadas do modelo
revisor, zero gates e zero publicações. Não há finding, correção ou aprovação
atribuível a essa tentativa. Evidência em
`docs/evidence/egm-real-run/run.json`. O cenário precisa ser refeito com fixture
limpa e causa da avaliação inconclusiva resolvida antes de declarar ciclo EGM
real completo. A tentativa ambígua não foi retomada nem repetida.

O relatório de reconciliação com IDs, timestamps, baseline/workspace identity,
digests de arquivos e eventos APL/ReviewJournal está em
`docs/evidence/egm-real-run/provenance-reconciliation.json`. O candidato de
código pode ser associado à operação Codex por escopo, preimage/digest e receipt
de processo, mas a operação inteira permanece inconclusiva: não houve gates nem
revisão Goldfish, e não se autoriza reaproveitar esse efeito como execução
aprovada.

Duas chamadas reais independentes `workspace-write` do CLI 0.172.0 em fixtures
novas terminaram com código 0 e eventos `turn.completed`, mas não criaram o
arquivo solicitado e não deixaram arquivos Git alterados. Evidências resumidas
e sanitizadas estão em `sandbox-diagnostic.json` e
`sandbox-diagnostic-write-check.json`. Essas sondagens não comprovam que escrita
foi autorizada nem identificam a origem dos três artefatos da tentativa APL;
portanto não são uma correção nem um EGM E2E.

### Integrações AF-EGM-08/09 — 2026-11-25

AF-EGM-08 avançou para IN_PROGRESS. `AutonomousRuntime.retrieve_egm_context`
seleciona uma única operação CCG entre as cinco já fornecidas, resolve o agente
do papel Elephant/Goldfish, revalida capability via `CapabilitySession` e
callback APL, emite eventos e degrada para sem contexto quando CCG/autoridade/
resultado não está disponível. `GoldfishGitReviewClient` aceita callback de
contexto Goldfish independente e reconstrói/digesta o pacote antes do dispatch;
não encaminha o objeto context do Git Review, que pode conter conteúdo do
executor/Elephant. Teste `test_egm_context_is_role_scoped_minimal_authorized_and_falls_back`
exercita seleção, papel, negação e fallback.

AF-EGM-09 avançou para IN_PROGRESS com `encode_egm_packet`/
`decode_egm_packet`: ACP leva IDs, autorização, evidências e referência de
contexto versionada/digested; ASD só substitui campo textual explicitamente
selecionado e mantém envelope integral. Digest/referência são revalidados na
reconstrução. `test_egm_packet_acp_asd_roundtrip_and_full_fallback` cobre
compactação autorizada e fallback quando dicionário não pode ser resolvido.
Estas funções ainda precisam ser conectadas ao transporte real do handoff EGM;
não se declara AF-EGM-09 concluído. Nenhuma economia de tokens foi inferida.

### Reconciliação de IDs — 2026-11-25

AF-EGM-01 permanece `IN_PROGRESS` por falta de evidência de sessão real nova e
limites de memória interna do provider. AF-EGM-02 e AF-EGM-03 estão verificados
no contrato AgentFlow com testes locais; isso não equivale a homologação de
provider. As fronteiras de escrita que constavam incorretamente como AF-EGM-09
são controles transversais exercitados no AF-EGM-07/ADR 0026: Goldfish recebe
workspace temporário sem caminho absoluto e a publicação é feita pelo executor
sob APL. Esses testes não provam confinamento OS ou ferramentas internas do
provider. AF-EGM-09 permanece separado e pendente para ACP/ASD em EGM.

O adaptador Codex solicita `exec --ephemeral` e não usa resume; o adaptador
Claude Code usa `--no-session-persistence` e não usa resume. `SubagentDispatcher`
registra somente hash da identidade, mecanismo, escopo e indicador de resume;
identificadores brutos não são persistidos. `verified_local_controls` significa
controles observáveis na invocação CLI, não ausência de memória interna opaca do
provider. Adaptador sem evidência explícita fica `unverified`. Os testes de
adaptador são simulados.

AF-EGM-04..06 usam LiveEventBus, classificação existente de risco e dispatcher.
Achados exigem severidade, confiança, evidência literal, impacto, sugestão e
condição objetiva de resolução. Estágios possuem rubricas explícitas no prompt;
fan-out deduplica deterministicamente preservando proveniência. `to_code_review_response`
converte o relatório para o contrato Git Review existente, mas ainda não é
invocado automaticamente pelo ciclo de correção/gates; estado e limites
atualizados de AF-EGM-07 estão no registro mestre.

**Snapshot histórico anterior à certificação de 2026-11-25:** o marcador de
vazamento abrange contexto privado/memória especializada, pacote,
handoff e recuperação AgentFlow. Não demonstra que memória interna opaca do
provider não reintroduza conteúdo. Codex CLI foi encontrado em versão não
homologada pelo adaptador; a tentativa real foi recusada pela política da
ferramenta e não foi contornada. Essa descrição do Codex não homologado foi
superada pela certificação em “Sessões, rubricas e resolução” acima. A fixture
EGM real permanece incompleta, conforme o estado atualizado abaixo.

## Integração operacional AF-EGM-07 — 2026-11-25

`GoldfishGitReviewClient` compõe Goldfish como chamada de análise do
`ReviewedJobExecutor`; não cria outro motor, fila ou journal. A chamada Goldfish
recebe snapshots selecionados do pacote Git Review, sem o prompt interpretativo
do revisor Git nem conclusões do executor. A primeira revisão não recebe
findings anteriores. Após publicação de correção, somente findings Goldfish
anteriores são incluídos na revisão focalizada.

Findings são revalidados e convertidos para o schema Git Review preservando ID
reportado, severidade, confiança, localização, evidência e condição objetiva de
resolução. O pipeline Git Review existente conserva triagem, deduplicação,
classificação, priorização e ownership; APL é revalidado antes da correção e da
publicação; gates independentes e revisão focalizada rodam após cada correção.
Limites existentes de chamadas, tentativas, tempo, payload e correções seguem
ativos. Sem progresso, recorrência e limite atingido deixam risco residual
persistido e encerram conservadoramente o ciclo.

O ReviewJournal persiste relatório Goldfish bruto, resposta validada, triagem,
correção, gates e risco residual por eventos idempotentes; uma execução
interrompida com resultado externo desconhecido não é repetida automaticamente.
LiveEventBus distribui observabilidade, mas sua retenção/pruning impede tratá-lo
como o registro autoritativo de recuperação. O teste ponta a ponta simulado
exercita revisão, correção, gates, foco subsequente, recorrência, arquivos
staged/unstaged/untracked preexistentes e journal após interrupção. Esse teste
não é inferência real de provider.

O Goldfish usa o adaptador existente em invocação `isolated_review`, com
workspace Git temporário descartável, sessão não retomada e hash de identidade
de sessão quando o adapter fornece evidência. Isso comprova a composição e os
controles locais observáveis; não prova isolamento do sistema operacional nem
ausência de memória interna opaca do provider. Adaptadores sem evidência
verificável permanecem `unverified`.

O ciclo EGM real completo continua pendente. Uma tentativa controlada chegou à
persistência de ciclo/run e despachou uma tarefa, mas a avaliação retornou
inconclusiva e o APL bloqueou retry conservadoramente diante de efeitos
possíveis. Evidência diagnóstica sanitizada em
`docs/evidence/egm-real-run/run.json`; não é registrada como fluxo EGM
concluído. A fixture é descartável e não é repositório de produção.

### Sondagem de escrita e nova tentativa EGM — 2026-11-26

Codex CLI 0.172.0 executou duas operações efêmeras em fixtures novas. Na
primeira, criou o arquivo solicitado, mas acrescentou LF apesar do pedido sem
newline: existência confirmada, 31 bytes observados contra 30 esperados,
conteúdo rejeitado e aceitação `missing`; ver
`docs/evidence/real-effect-verification/write-probe-run.json`. Uma segunda
operação distinta pediu explicitamente o LF final. O arquivo externo foi
verificado por bytes, digest SHA-256, tamanho e `git status`: todos corresponderam,
e apenas `probe-result.txt` surgiu após a operação. Eventos `file_change`,
`turn.completed`, código de saída e hash da identidade efêmera foram observados;
ver `docs/evidence/real-effect-verification/write-probe-confirmed.json`. O
sandbox efetivo permaneceu desconhecido; esses resultados não provam isolamento
interno do provider.

Após a sondagem bem-sucedida, o fluxo foi iniciado pela CLI `start` com Elephant,
Executor e reviewer Codex configurados somente por um arquivo temporário de
AgentFlow para habilitar Goldfish, sem alteração global de configuração ou das
permissões do Codex. Quatro IDs de operação distintos preservam quatro
resultados: duas primeiras chamadas Elephant produziram planos rejeitados pela
validação local (escopo/ID); a terceira recebeu `BLOCK` do Elephant por
inconsistência entre objetivo e `pyproject.toml` adicionado pelo gate; a quarta
recebeu `BLOCK` explícito porque o plano pedia deixar um defeito conhecido para
uma etapa futura. Evidência detalhada, razões, hashes de sessões e limites em
`docs/evidence/egm-real-run/real-egm-attempts-2026-11-26.json`. As duas decisões
`BLOCK` foram preservadas. Nenhuma tentativa repetiu uma intenção desconhecida;
os runs seguintes tiveram operation IDs novos. Nenhum ciclo/run APL, dispatch
Executor, Goldfish, finding, correção, gate, revisão focalizada ou conclusão foi
alcançado. AF-EGM-01..09 mantêm os estados canônicos anteriores; esta evidência
não verifica o ciclo EGM.

**Nota operacional:** por erro no harness inicial da sondagem, cada uma das duas
fixtures de escrita recebeu um commit local de baseline, contrariando a
restrição de não realizar commits. Esses commits ficaram apenas nos diretórios
temporários registrados nos JSONs acima; o checkout AgentFlow não recebeu
commit, push ou merge. As fixtures permanecem preservadas e não foram limpas ou
alteradas depois das verificações. Nenhuma operação Git destrutiva adicional
foi realizada.

## Revalidação AF-EGM-07 e contrato Codex 0.172.0 — 2026-11-25

**Snapshot histórico de 2026-11-25, antes da certificação:** os resultados
sintéticos de AF-EGM-07 (53 testes) continuam válidos. A tabela e as conclusões
abaixo sobre Codex 0.172.0 fora da allowlist registram somente o estado daquela
data e foram supersedidas pela seção “Certificação Codex CLI 0.172.0” acima e
pelos checkpoints posteriores em `docs/autonomous-platform-progress.md`.
0.172.0 está certificada para os contratos de invocação testados; isso não
equivale a um ciclo EGM real.

Regressão ampliada após as duas correções de parametrização: **53 passed** em
230,08 s nos módulos `test_code_review_flow.py`, `test_egm_review.py`,
`test_codex_adapter.py`, `test_apl_codex_execution.py` e
`test_agent_selection.py`. A cobertura do ciclo AF-EGM-07 inclui recorrência,
ausência de progresso, limites de chamadas/correções/payload, interrupção após
publicação, persistência do resultado desconhecido e retomada sem redispatch.
São subprocessos/callbacks simulados, não inferência real.

| Contrato | Evidência em 0.172.0 / adapter | Resultado da validação |
| --- | --- | --- |
| Inicialização efêmera | Help anuncia `exec --ephemeral`; adapter adiciona flag em `isolated_review` e nunca usa `resume`/`--last`. | Superfície declarada compatível; sem spawn real porque allowlist bloqueia. |
| Eventos e streaming | Help anuncia `--json`; adapter lê JSONL e requer `turn.completed`; extração estruturada procura `item.completed` com `agent_message`. | Sequência/formato emitidos por 0.172.0 não foram testados. |
| Identidade de sessão | `--ephemeral` evita persistência local; adapter declara tracking/cancelamento/recovery de sessão como não suportados. Sem identidade atestada pelo adapter, evidência EGM fica `unverified`. | Independência entre sessões não comprovada. |
| Retorno estruturado | CLI anuncia `--output-schema`, mas o adapter não usa essa opção; parsing valida JSONL/conclusão e o cliente valida conteúdo estruturado depois. | Contrato de retorno real 0.172.0 não foi exercitado. |
| Cancelamento e recuperação | Runtime AgentFlow é dono de cancelamento por processo e recuperação persistida; resultados incertos não fazem retry automático. | Contrato de processo coberto sinteticamente; comportamento real 0.172.0 desconhecido. |
| Isolamento de contexto | `-C <workspace>`, stdin e `--ephemeral`; pacote EGM inclui somente fontes/snapshots selecionados. | Payload coberto em testes simulados; sem prova real do provider, filesystem/OS ou memória opaca. |
| Falhas | Código retorna falhas de processo; JSONL/eventos inválidos ou falta de `turn.completed` geram erro fechado. | Lógica coberta nos testes do adapter, não exercitada contra 0.172.0 real. |
| Permissões | Help anuncia aprovação e sandbox. Adapter exige `approval=never`, rejeita `on-request`, não passa `--sandbox` e preserva configuração Codex existente; sandbox efetivo permanece `unknown`. | Sandbox efetivo não provado; política de versão preservada. |

`codex login status` retornou `Logged in using ChatGPT`. Isso confirma credencial
disponível, não valida execução. A mudança de `codex exec resume` não é usada
nem participa da invocação observada (`codex exec ... --ephemeral -`); ela não
foi usada como motivo isolado para rejeitar compatibilidade. Ainda assim,
0.172.0 não foi adicionada à allowlist porque eventos, retorno,
cancelamento/falha e isolamento não passaram por execução real controlada. A
homologação EGM real fica bloqueada por essa proteção até validação desses
contratos sem bypass.
