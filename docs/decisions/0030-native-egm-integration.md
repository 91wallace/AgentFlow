# ADR 0030: Integração nativa da filosofia EGM

Status: **aceito** — 2026-11-25

## Decisão

Integrar progressivamente ao AgentFlow isolamento cognitivo entre autor e
revisor, handoffs estruturados e revisão Goldfish baseada em artefatos e fontes
verificáveis. A integração estende `planning.handoff`, `SubagentDispatcher`,
Git-Aware Review, APL e LiveEventBus. Não cria segundo orquestrador, fila,
executor, journal operacional ou serviço de autorização. Não copia código/plugin
e não impõe provider/harness.

O Goldfish recebe somente o pacote aprovado de artefatos, sem histórico
conversacional do Elephant. Reviewer Goldfish deve estar configurado como
adversarial independente. Relatórios são consultivos: não concedem permissões,
não alteram arquivos e não substituem gates APL/testes. O executor autorizado
existente continua responsável por correções e publicação.

CCG é fonte contextual opcional. Sua indisponibilidade não bloqueia os primeiros
marcos EGM, nem AF-EGM bloqueia AF-CCG-08.

## Fonte e lacuna

A referência oficial é `google/elephant-goldfish-model`, Apache-2.0 e não
oficialmente suportada como produto Google. O checkout atual não continha o
arquivo local `docs/requirements/egm.md` citado na solicitação. O roadmap
AF-EGM-01..12 em `docs/requirements/egm.md` registra escopo provisório baseado
somente na solicitação acessível e na documentação oficial; deve ser
reconciliado com o documento integral quando disponibilizado.

