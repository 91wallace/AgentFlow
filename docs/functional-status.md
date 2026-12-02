# Estado funcional consolidado

Este arquivo é um resumo derivado. A tabela canônica de estados, critérios,
dependências, código e testes fica no [registro mestre de requisitos](requirements/index.md).

## Resumo atual — 2026-12-01

| Área | Estado | Limite principal |
| --- | --- | --- |
| CLI, execução local, APL, workers/MCP, recovery e Git Review | VERIFIED | Testes locais/simulados não provam comportamento de providers reais. |
| Execução persistente AF-PLT-04 | IN_PROGRESS — primeira fatia local verificada | Reconexão read-only por workspace, seleção de runs, attach/detach e retomada APL/IFR cobertos por testes focados; SSH, CLI externa, failover operacional e reboot ainda sem homologação. |
| Live Execution Observability 2.0 | VERIFIED | Persistência e consultas locais cobertas por testes. |
| ACR | VERIFIED | Ferramentas MCP controladas passam por APL; ferramentas internas opacas não têm isolamento comprovado. |
| ASE | VERIFIED | Perfis versionados e memória baseada em evidências; validação externa de qualidade não alegada. |
| ACP | VERIFIED — codec v1 | Integração operacional ampla e negociação continuam pendentes. |
| ASD AF-COM-02 | VERIFIED | Persistência append-only/recuperação, integridade, digest, herança/conflitos e fallback ACP+ASD cobertos em testes locais; nenhuma economia de tokens foi medida. |
| Communication Optimizer 2.0, roteamento inteligente | PLANNED | Ver especificação de comunicação. |
| Model Gateway AF-GW-01 | VERIFIED localmente | Provider OpenAI-compatible, configuração global/runtime opt-in e autorização ACR/APL cobertos por testes sintéticos; sem inferência real. |
| Universal Model Access AF-GW-02 | IN_PROGRESS | Antigravity `agy models` listagem observada e inferência real headless; Codex login status observado sem inferir acesso; OpenCode ausente isolado; ACR e vínculo de modelo por papel cobertos em testes. Cache process-local (300 s) com invalidação por adapter. Runtime/API, failover e transferência de orquestrador pendentes. |
| Adaptive Context Architecture AF-ACA-01 | PLANNED | Integridade, cache, memória, reidratação e otimização adaptativos registrados em `requirements/communication.md`; sem implementação presumida. |
| CCG AF-CCG-01..07 | VERIFIED | Core opcional, primeira integração vertical e impacto one-hop no Git Review. |
| CCG AF-CCG-08 | VERIFIED localmente | Cinco consultas selecionáveis por tarefa chegam ao worker sob capacidade ACR/APL específica; testes incluem negação. |
| CCG AF-CCG-09 | VERIFIED | Consulta autorizada CCG atravessa ACP+ASD, resolve referência versionada e tem fallback integral. |
| CCG AF-CCG-10..12 | PLANNED | Dependências e aceite estão no roadmap CCG. |
| EGM AF-EGM-01 | IN_PROGRESS | Pacote saneado, invocações Codex efêmeras e escrita real verificada em fixture; o EGM foi bloqueado pelo Elephant antes de Executor/Goldfish; memória provider opaca não comprovada. |
| EGM AF-EGM-02..03 | VERIFIED localmente | Handoff, reviewer adversarial configurado, evidência ancorada e eventos cobertos por `test_egm_review.py` e `test_handoff.py`; adaptadores simulados. |
| EGM AF-EGM-04..06 | VERIFIED localmente | Relatórios persistentes, classificação/estágios com rubricas e síntese fan-out/fan-in; callbacks simulados não homologam provider. |
| EGM AF-EGM-07 | VERIFIED localmente | Goldfish participa do ciclo Git Review/APL de correção, gates, revisão focalizada, recorrência e recuperação; testes usam adaptadores simulados. |
| EGM AF-EGM-08..09 | IN_PROGRESS | Contexto EGM CCG/ACR/ASE e transporte ACP/ASD integrado ao handoff continuam incompletos. |
| EGM AF-EGM-10..12 | PLANNED | Contexto SharedContext, drift e avaliação de compatibilidade seguem pendentes conforme dependências canônicas. |
| Verificação AF-VER-01 | VERIFIED localmente | Quick/standard/full passaram anteriormente; standard atualizado passou em 2026-11-26 com 165 testes reportados e JSON de duração/contagens; ausência exige diagnóstico explícito e falha genérica não é `missing`. |

Codex CLI 0.172.0 foi certificado e incluído na allowlist conforme evidências em
`docs/evidence/codex-cli-0.172.0/`. A tentativa antiga `review_ambiguous_authorship`
permanece preservada e não foi repetida. Uma nova sondagem Codex efêmera confirmou
arquivo, bytes, digest e atribuição isolada; o primeiro probe (sem newline
esperado) registrou divergência de conteúdo. Quatro novas tentativas de início EGM
pararam antes do dispatch: duas na validação local de plano e duas por decisão
`BLOCK` do Elephant. Não houve Executor, Goldfish, finding, correção, gates ou
conclusão EGM real. Evidências em `docs/evidence/real-effect-verification/` e
`docs/evidence/egm-real-run/real-egm-attempts-2026-11-26.json`. O sandbox efetivo e
a memória interna provider seguem desconhecidos; ainda não houve validação Linux.
O harness inicial das duas sondagens de escrita criou commits de baseline apenas
nas fixtures temporárias, contra a instrução; o checkout AgentFlow não recebeu
commit/push/merge e as fixtures foram preservadas. Nenhuma economia de tokens foi
medida: não há tokenizer confiável integrado a esta fatia.

Histórico anterior preservado em
[functional-status-history.md](functional-status-history.md). Eventos e
checkpoints datados ficam em [autonomous-platform-progress.md](autonomous-platform-progress.md).
