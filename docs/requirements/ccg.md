# Especificação: Code Context Graph incorporado

## Arquitetura e limites

CCG Core independente, Apache-2.0, sem imports AgentFlow, banco SQLite próprio,
API pública versionada e Integration Layer em adaptadores. CCG é opcional e a
indisponibilidade não impede runtime/CLI/MCP convencionais. O repositório
original permanece intacto. CCG não implementa ACP/ASD dentro do core.

## Roadmap AF-CCG

| ID | Entrega e critério objetivo | Dependências | Estado |
| --- | --- | --- | --- |
| AF-CCG-01 | Core/API/licença/migrações incorporados, independente e testável | Nenhuma | VERIFIED |
| AF-CCG-02 | Indexação por hashes e persistência SQLite dedicada | 01 | VERIFIED |
| AF-CCG-03 | Símbolos, imports/dependências, contexto seletivo com referências | 02 | VERIFIED |
| AF-CCG-04 | Contexto acessível ao runtime/worker, falha graciosa, CLI/MCP existentes | 03, OBS | VERIFIED |
| AF-CCG-05 | Detectar edição não commitada, atualizar incrementalmente e consultar geração nova | 04 | VERIFIED |
| AF-CCG-06 | Impacto estrutural confirmado com evidências/limites claros | 03 | VERIFIED |
| AF-CCG-07 | Git-Aware Review recebe impacto/contexto sem substituir gates | 05, 06, Git Review | VERIFIED — primeira fatia |
| AF-CCG-08 | ACR/ASE pedem consultas mínimas por tarefa/perfil e obedecem autorização existente | 03, ACR, ASE | VERIFIED — cinco consultas runtime selecionáveis com capacidade ACR/APL correspondente, contexto ASE e teste de negação |
| AF-CCG-09 | ACP/ASD carregam referências/deltas com versões corretas | 03, ACP, ASD | VERIFIED — consulta CCG autorizada usa ACP+ASD, valida referência/digest/versão e preserva fallback completo; `test_ccg_integration.py`. |
| AF-CCG-10 | Suporte multilíngue avançado sustentado por parsers e testes | 02, 06 | PLANNED |
| AF-CCG-11 | Eventos/health/métricas/diagnósticos CCG observáveis e persistidos | 04, Observabilidade | IMPLEMENTED — parcial |
| AF-CCG-12 | Benchmark, otimização e consolidação sem regressão de integridade | 01–11 | PLANNED |

## Interface e evidências

Core em `src/agentflow/ccg_core/`; adaptador `ccg_integration.py`; comandos
`agentflow graph`; ferramentas `graph_search`, `graph_context`, `graph_impact`,
`graph_status` no MCP existente. DB `.agentflow/codegraph/graph.db` e mapa
derivado na mesma pasta. Testes de integração: `test_ccg_integration.py` e
`test_code_review_flow.py`; suite original CCG é executada no checkout original,
que permanece limpo.

O parser suporta subconjuntos estáticos Python/JavaScript/TypeScript. Imports
não resolvidos permanecem desconhecidos; impacto atual é one-hop confirmado, não
transitivo. A integração do runtime foi provada por runner local de teste sobre
workspace Git temporário; isso não equivale a inferência externa real.

## AF-CCG-08 — primeira fatia em andamento

`CodeGraphService.capabilities()` declara ao ACR cinco consultas nativas somente
de leitura. `agentflow_capabilities` as inclui no catálogo. O runtime compõe o
perfil ASE e usa competências/conhecimentos como consultas seletivas; só
acrescenta contexto quando tarefa/perfil requisita `agentflow:ccg:context` (ou
`use_code_graph`) na sessão ACR. Essa sessão revalida APL antes da consulta. O
runner e o `SharedContextRegistry` recebem o contexto referenciado. Eventos
registram refresh e recuperação. Sem router ACR configurado, o comportamento
opcional local anterior permanece.

Testes focados em 2026-11-25: `test_ccg_integration.py`,
`test_capability_router.py`, `test_capability_mcp.py`,
`test_specialist_engine.py`, `test_specialist_memory.py` e
`test_p1_autonomous_execution.py`: **33 aprovados**. Cobrem consulta por
competências ASE, catálogo MCP e permissão/negação APL antes do dispatch. Falta
provar seleção mínima de `graph_search`, dependências, impacto e status por
necessidade da tarefa. Não houve inferência externa.

## Contratos de consulta e consistência

CCG Core recebe workspace e store SQLite próprios; API pública versionada
retorna geração e referências que identificam os nós usados. Atualização compara
conteúdo local, sem exigir commit Git. Uma consulta deve refletir geração coerente:
alteração/remoção atualiza entidades obsoletas e relações afetadas. Falha de
refresh não deve apresentar índice parcial silenciosamente como atual.

`search`, `context`, `dependencies`, `impact` e `status` são consultas distintas.
Contexto é limitado e referenciado, não o grafo inteiro. Import não resolvido
permanece desconhecido. Impacto confirmado é one-hop; não apresentar como
transitivo nem declarar testes afetados sem evidência.

Na integração AgentFlow, indisponibilidade do CCG permite fluxo convencional com
falha observável. Consulta contextual que passe pelo ACR exige capacidade na
sessão e revalidação APL; catálogo/seleção não concedem permissão. MCP reutiliza
servidor existente e consulta a API pública, não tabelas internas.

## Cenários de uso e aceite

- Indexar workspace e buscar símbolo com referência estável.
- Editar/remover arquivo sem commit, atualizar incrementalmente e consultar
  geração nova após reinicialização.
- Resolver import conhecido e manter desconhecido como tal; expor impacto
  one-hop com escopo declarado.
- Fornecer contexto seletivo ao worker; com CCG ausente, manter execução normal.
- Negar contexto ACR não selecionado/não autorizado antes de entregá-lo.

Testes citados na matriz sustentam somente os cenários que executam. Parser
estático cobre subconjuntos documentados; linguagem/framework sem evidência não
é suporte presumido.

## Atualização de dependências e seleção por tarefa — 2026-11-25

O prompt complementar não altera IDs nem critérios AF-CCG-08/09. Ele esclarece
que as dependências são separáveis: a fatia ACP de AF-CCG-09 pode avançar com
AF-COM-01; a conclusão do critério combinado ACP/ASD continua condicionada a
AF-COM-02. AF-CCG-08 agora aceita `code_graph_operation` explícita (`search`,
`context`, `dependencies`, `impact`, `status`) e exige a capacidade ACR
correspondente quando o router está configurado. Resultados ACP são publicados
no `SharedContextRegistry` e carregados por `ContextReference`; o uso passa por
`CapabilitySession`/revalidação APL. Testes em `test_ccg_integration.py`
verificam seleção autorizada das cinco operações pelo runtime, negação antes do
dispatch, contexto ASE e referência ACP resolvível. Integração ACP+ASD está
descrita abaixo.

## Consulta CCG ACP+ASD versionada — 2026-11-25

`CodeGraphService.encode_task_query_with_asd` transporta consulta CCG autorizada
por ACP v1 e ASD versionado, referenciando snapshot no `SharedContextRegistry`.
O decoder exige referência/versão/digest compatíveis e retorna o ACP integral se
dicionário, termo ou referência faltar. `test_ccg_acp_asd_query_roundtrip_and_complete_fallback`
cobre resolução e fallback. AF-CCG-09 está concluído para essa integração. Não
houve inferência externa.
