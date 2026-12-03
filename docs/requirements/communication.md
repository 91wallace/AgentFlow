# Especificação: ACP, ASD, comunicação e roteamento

## ACP

ACP é protocolo interno de mensagens tipadas/versionadas. Preserva IDs de
projeto/run/tarefa/operação, autorização, evidências e correlação. Codificação
determinística usa integridade/digest e referências a contexto compartilhado.
Versão/tipo não negociados, payload desconhecido ou inválido acionam fallback
completo ou rejeição explícita; nunca interpretação compacta insegura. ACP não
substitui MCP JSON-RPC público.

O codec v1 existe em `compact_protocol.py`, com testes de round-trip, integridade
e referências. Integração operacional ampla ao runtime, negociação adaptativa e
medição de benefício não são consideradas concluídas.

## ASD

ASD fornece dicionários semânticos versionados por escopo. Requisito aprovado: dicionários
semânticos versionados por escopo global/projeto/execução/especialidade,
resolução/herança determinística, conflitos explícitos, atualização incremental,
invalidação e recuperação de termo desconhecido. Mensagens que dependam de ASD
devem identificar a versão/digest dos dicionários e fazer fallback completo se
incompatíveis. ASD vive em adaptadores/contratos, não no CCG Core.

## Communication Optimizer

O otimizador atual é reutilizável e tem teste no runtime, mas Communication
Optimizer 2.0 ainda precisa integrar ACP/ASD/SharedContextRegistry e medir tokens
reais quando houver tokenizer confiável, custo de encode/decode, latência,
reuso, falhas e custo por tarefa concluída. Estimativas precisam ser marcadas;
nenhuma mensagem perde semântica necessária só para reduzir tamanho.

## Adaptive Context Architecture (AF-ACA-01 — IN_PROGRESS)

ACA adapta contexto às capacidades efetivamente anunciadas e confirmadas do
provider/modalidade selecionada. É uma composição dos mecanismos existentes de
integridade, SharedContext/ACP, ASD, memória especializada ASE, recuperação CCG,
otimizador de comunicação e observabilidade; esta especificação não cria um
runtime, fila, dispatcher ou subsistema de memória paralelo.

### Requisitos verificáveis

| ID | Requisito e critério de aceite | Evidência requerida |
| --- | --- | --- |
| AF-ACA-01.1 | Context Integrity preserva identidade, versão, digest, correlação, autorização e proveniência nos recortes, referências e reidratação. Referência ausente, expirada, inválida ou incompatível causa recuperação/fallback explícito ou bloqueio; não há reconstrução silenciosa. | Testes de digest, versão, referência, isolamento de run e fallback integral. |
| AF-ACA-01.2 | Prompt Cache só é selecionado quando a capacidade e semântica do cache daquele provider/CLI/runtime forem confirmadas. A telemetria distingue cache informado pelo provider de estimativa local; modalidade sem suporte não recebe cache simulado. | Testes com suporte, ausência e capacidade desconhecida; usage/cache desconhecido permanece ausente. |
| AF-ACA-01.3 | Memória hierárquica reutiliza escopos/versionamento existentes (global, projeto, execução, especialidade e contexto compartilhado), respeitando autorização e política de retenção. Recuperação seletiva retorna fonte, escopo e versão verificáveis. | Testes de resolução, isolamento, autorização, invalidação e recuperação seletiva. |
| AF-ACA-01.4 | Context Rehydration recompõe somente referências necessárias e ainda verificáveis para o papel/tarefa corrente; ausência ou incompatibilidade degrada para conteúdo integral disponível ou bloqueia, sem inventar contexto. | Testes de digest/linhas/escopo e referências ausentes, com resultado explícito. |
| AF-ACA-01.5 | Context Optimizer pode deduplicar, compactar ou priorizar conteúdo apenas quando preserva semântica e integridade; decisões e custo/latência/tokens ficam mensuráveis. Otimização PT-BR é complementar e nunca substitui contagem oficial de tokens do provider. | Comparação de contexto original/otimizado, teste de equivalência e benchmark reproduzível por modalidade; estimativas identificadas como tais. |
| AF-ACA-01.6 | ACA adapta os mecanismos às capacidades reais de CLI Provider, API Provider e Local Runtime Provider. Sessão, cache, streaming, tokenização e orçamento sem suporte confirmado permanecem indisponíveis/desconhecidos. | Testes de capability negotiation e fallback por modalidade/provider, incluindo capacidade desconhecida. |

### Evidência de integração local (2026-12-02)

`JournaledOrchestrator` passa o prefixo estável digest-bound ao executor nativo;
`NativeGatewayExecutor` serializa o mesmo prefixo canônico na mensagem system.
Um cache hint só é enviado quando o adapter declara a capability
provider-specific correspondente; o atual `OpenAICompatibleProvider` não a
declara, portanto não recebe `prompt_cache_key`. O executor CLI inference-only
também não recebe hint. A
telemetria de usage diferencia input/output, cached input e cache-write somente
quando o provider os reporta. Testes fake verificam payload e opção, não cache
efetivo nem economia de tokens do provider. O benchmark reproduzível local é em
bytes (1.153 → 353; 800 bytes/69,4%). O dogfood MP17c persistiu no APL contagens Antigravity de input/output/total/thinking/cache-read; elas medem chamadas do provider, não economia atribuível ao optimizer. Economia de tokens pareada e cache hit confirmado continuam desconhecidos. Implementação seletiva ainda não fornece negociação de
capabilities para toda combinação de modalidades; AF-ACA-01 permanece
IN_PROGRESS.

Dependências: AF-GW-02, AF-COM-01/02/03, AF-CCG-03/04, AF-ASE-02, AF-ACR-01/02
e AF-OBS-01/02. Implementar incrementalmente sobre contratos existentes e
apenas após as dependências correspondentes; o catálogo de requisitos não
declara funcionalidades ACA já implementadas. Otimização não reduz contexto
crítico para cumprir limites; limites, permissão e recovery continuam sob APL.

## Intelligent Agent Routing

Seleção atual usa configuração global, papéis/adaptadores e fallback existente.
Roteamento adaptativo por desempenho, disponibilidade, risco, custo/latência
medidos e budget é requisito futuro. Deve respeitar allowlist e preferências
globais e nunca trocar provider/modelo silenciosamente. Reutilizar
`FallbackExecutor`, ACR, ASE e observabilidade; não criar dispatcher paralelo.

## Estados e evidências

`test_compact_protocol.py` valida ACP codec. ASD está persistido em tabelas
append-only `asd_dictionary_versions` e `asd_active_dictionaries`, usando o
SQLite operacional fornecido pelo runtime; escopos global/projeto/run/especialty
recebem IDs concretos e o ponteiro ativo pode ser recuperado após reinício.
Cada mensagem ASD carrega snapshot de escopo/versão/digest/parent digest e uma
referência verificável no `SharedContextRegistry`. Decodificação exige versão e
termo exatos; incompatibilidade, corrupção, referência indisponível ou termo
desconhecido retorna a mensagem ACP integral preservada em `full_fallback`.
Conflitos de herança falham explicitamente e versões antigas continuam
resolvíveis pelo digest. Evidência local: `test_semantic_dictionary.py`,
`test_compact_protocol.py` e `test_ccg_integration.py`, incluindo consulta CCG
autorizada→ACP+ASD→resolução/fallback. Estes testes são locais e não homologam
providers externos. Não existe benchmark comparativo: economia de tokens não foi
medida. O estado e dependências estão em
[AF-COM-01..03 e AF-ROUTE-01](index.md#requisitos-e-rastreabilidade).

## Contratos e modos de falha

ACP é protocolo interno entre componentes/agentes, não substituto do MCP
JSON-RPC. Envelope preserva IDs de correlação/autorização, tipo/versão,
referências e evidências. Codec é determinístico; digest divergente, versão não
suportada, payload incompatível ou referência indisponível leva a fallback
integral ou rejeição explícita, nunca decodificação aproximada.

ASD é um dicionário versionado por escopo implementado em `semantic_dictionary.py`.
Herança, sobrescrita e conflitos são determinísticos; termo/digest incompatível
não muda significado silenciosamente. Mensagens ACP que usam ASD transportam
referência ao snapshot exato e preservam fallback integral. Este contrato não
significa que o Optimizer 2.0 ou a economia de tokens estejam implementados.

Optimizer só seleciona compactação/cache/delta se preservar semântica, integridade
e versões e se medições justificarem custo/latência. Não omitir evidência ou
contexto crítico para reduzir tokens. Diferenciar tokenização medida de
estimativa; ausência de tokenizer confiável não é medição.

Roteamento futuro respeita agentes/modelos configurados e autorizados. Custo,
qualidade ou disponibilidade desconhecidos permanecem desconhecidos; provider
não muda silenciosamente. Reutilizar `FallbackExecutor`, ACR, ASE e observabilidade
sem criar outro dispatcher.

## Cenários de aceitação

ACP atual: `test_compact_protocol.py` cobre round-trip, digest e referências.
ASD cobre persistência/recovery, integridade adulterada, versões antigas,
herança/conflito, termo desconhecido e fallback total; o fluxo CCG ACP+ASD é
testado em `test_ccg_integration.py`. Falhas de reconstrução semântica mantêm o
envelope completo. Optimizer ainda requer equivalência semântica e benchmark
comparável; routing requer decisão rastreável e fallback autorizado. Esses
itens permanecem pendentes.

## Estado de integração AF-ACA-01 (2026-12-02)

- **Integrado localmente**: `rehydrate_orchestrator_context()` + verificação de integridade (`rehydrated_context_corrupt`) + `build_prompt_envelope()` em `JournaledOrchestrator` (`inspect_plan`, `observe_result`) e `HierarchicalMemory` para tarefas concluídas; prefixo estável acompanha o request Native Gateway e a chave de cache correspondente.
- **Parcial**: Adaptive Context Optimizer tem benchmark reproduzível de bytes, não tokens; cache hint só é emitido com capability provider-specific declarada, e nenhum cache hit foi confirmado. Negociação integral por modalidade, tokenizadores oficiais e otimização PT-BR além da compactação/benchmark disponível permanecem pendentes. `agentflow apl run --native-executor` compõe o gateway API no APL com ferramentas limitadas por grant/scope e prefixo estável; testes de composição CLI/APL, ferramenta, Git Review e gate independente passaram em fixture sintética, sem inferência API externa.
- Evidência e medição em bytes em `docs/evidence/mp-continuity-dogfood-2026-12-01.md`. `AF-ACA-01` permanece `IN_PROGRESS`.
