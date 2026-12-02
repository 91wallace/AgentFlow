# ADR 0028: Sem autenticação própria para clientes locais

Status: **aceito** — 2026-11-25

## Decisão

CLI local e clientes MCP stdio locais operam sob as permissões da conta do
sistema operacional. AgentFlow não implementa login, OAuth, token de sessão,
chave de cliente ou identidade MCP como requisito de acesso. Clientes na mesma
conta do sistema operacional não são isolados entre si por AgentFlow.

APL continua aplicando políticas operacionais a agentes, tarefas, ferramentas e
operações no ponto de execução. Ausência de identidade de cliente não concede
autorizações operacionais. Esta decisão não altera requisitos de consentimento
ou aprovação separados, documentados nas ADRs que os definem.

## Consequências

- Consultas locais acessíveis à conta podem ser feitas sem credenciais AgentFlow.
- Não alegar isolamento por cliente na mesma conta do sistema operacional.
- Manter validação de escopo, limites e autorização APL para operações.

