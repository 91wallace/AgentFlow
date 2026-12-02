# ADR 0029: Incorporar Code Context Graph como subsistema nativo

Status: **aceito** — 2026-11-25

## Decisão

Incorporar CCG no mesmo repositório em arquitetura modular, mantendo seu Core
sem imports AgentFlow, API pública versionada e Integration Layer separado. O
Core possui SQLite próprio e permanece opcional e distribuível separadamente.
O checkout original CCG é fonte de reaproveitamento e permanece intacto durante
a incorporação.

AgentFlow depende da API/adaptadores, não de detalhes internos do Core. Se CCG
estiver desativado ou indisponível, o fluxo convencional continua. CLI e MCP
usam interfaces já existentes. ACR/APL continuam controlando o uso operacional
das ferramentas; CCG não é mecanismo de autorização.

## Roadmap

AF-CCG-01 a AF-CCG-12 são os IDs canônicos no registro
`docs/requirements/index.md` e na especificação `docs/requirements/ccg.md`.
Implementação atual e limitações são mantidas nesses arquivos; esta ADR registra
a fronteira arquitetural, não declara etapas concluídas.

