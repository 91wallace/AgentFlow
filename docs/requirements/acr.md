# Especificação: AgentFlow Capability Router (ACR)

## Fronteira

ACR descobre e seleciona capacidades para uma tarefa; APL continua sendo a
autoridade operacional. Seleção em prompt/lista não é isolamento. A verificação
de autorização ocorre no ponto de uso controlado pelo AgentFlow.

## Requisitos e aceite

- Catalogar agentes, ferramentas, skills, servidores/ferramentas MCP e fontes
  externas configuradas com origem, disponibilidade, versão, requisitos,
  restrições e compatibilidade. Distinguir declarada, descoberta, verificada,
  selecionada, autorizada e efetivamente utilizável.
- Descobrir MCP por `initialize` e `tools/list`; não executar comandos durante
  descoberta. Respeitar schema anunciado. Não presumir cancelamento, idempotência
  ou reconciliação do servidor.
- Selecionar capacidades mínimas requeridas pela tarefa. Revalidar APL e sessão
  antes de despacho. Revogação barra novos usos; não afirma cancelar chamadas que
  já começaram.
- Journal SQLite e `LiveEventBus` registram operação/correlação, ferramenta,
  estado, resultado/digest e decisão de recovery sem copiar segredo ou argumentos
  sensíveis.
- Timeout após envio fica `UNKNOWN_OUTCOME`; não repetir automaticamente ação
  possivelmente executada sem idempotência ou reconciliação comprovada.
- Solicitação dinâmica é reavaliada sob escopo já permitido. Solicitações fora
  do escopo não ampliam autoridade.
- Ferramentas internas de CLIs opacos que o AgentFlow não consegue restringir
  são declaradas como limitação, nunca como isolamento efetivo.

## Integrações e evidências

Implementação: `capability_router.py`, `capability_mcp.py`,
`AutonomousRuntime`, `mcp_server.py`, `GlobalConfig` e APL authority. Testes:
`test_capability_router.py`, `test_capability_mcp.py`. Estado rastreável em
[AF-ACR-01/02](index.md#requisitos-e-rastreabilidade). Não há autenticação
própria do ACR para CLI/MCP stdio locais.

## Ciclo operacional de uma capacidade

1. Descoberta cria descritor com ID, origem, versão quando fornecida, estado de
   disponibilidade, compatibilidade, restrições e evidência. Declaração de
   configuração não é prova de disponibilidade.
2. A tarefa/perfil informa necessidade. O router escolhe somente capacidades
   compatíveis e suficientes; a seleção é decisão rastreável, não grant.
3. A sessão de tarefa verifica escopo permitido. Em uso controlado, reavalia
   disponibilidade e chama autorização APL no ponto de despacho; revogação barra
   nova chamada.
4. Para MCP, argumentos precisam obedecer ao schema anunciado. Resultado só é
   concluído quando a resposta recebida sustenta isso; timeout após envio pode
   deixar `UNKNOWN_OUTCOME`.

Estados “declarada”, “descoberta”, “verificada”, “selecionada”, “autorizada” e
“utilizável” respondem a perguntas distintas. Uma ferramenta aparecer no prompt,
catálogo ou sessão não prova capacidade de isolamento do provider. Para tool
MCP despachada pelo AgentFlow, APL pode ser revalidado pelo próprio dispatcher;
tools internas de CLIs opacos permanecem limitação explicitamente observada.

## Falhas, retry e eventos

Servidor indisponível na descoberta não vira ferramenta disponível. Falha antes
do envio pode ser reportada sem efeito iniciado; timeout/perda depois do envio
exige consultar journal e evidências. Só repetir operação com efeito colateral
quando idempotência ou reconciliação for comprovada e a política permitir; caso
contrário manter estado incerto e bloquear a repetição daquela operação. Não
presumir suporte a cancelamento.

Decisão/uso é correlacionado ao run, tarefa e agente pelos eventos existentes e
journal SQLite, sem persistir credenciais nem argumentos sensíveis desnecessários.
Atualização do catálogo afeta disponibilidade futura; não apaga proveniência de
uma execução histórica nem promete interromper chamada já em curso.

## Cenários e evidência

`test_capability_router.py` cobre catálogo, disponibilidade e seleção;
`test_capability_mcp.py` cobre handshake/listagem, despacho/schema, APL,
revogação e resultado ambíguo. Os casos devem distinguir negado por escopo,
indisponível, não selecionado e desconhecido após envio. Ver critérios de
AF-ACR-01/02 no [índice](index.md#requisitos-e-rastreabilidade); não inferir
isolamento das ferramentas provider-internal a partir desses testes.
# Capacidades CCG e seleção contextual (AF-CCG-08)

O adaptador CCG declara ao catálogo ACR capacidades nativas somente de leitura
com identificadores `agentflow:ccg:*`. A seleção atual operacionaliza
`agentflow:ccg:context` na tarefa/perfil; o runtime exige uma sessão ACR válida e
revalida o APL através dela antes de consultar. A entrada no catálogo não concede
permissão. O teste de negação confirma que o runner não recebe contexto quando
essa autorização falta. As outras consultas CCG ainda não têm seleção dinâmica
por tarefa comprovada.

