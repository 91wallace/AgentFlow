# ADR 0027: Requisitos persistentes do produto e rastreabilidade

Status: **aceito** — 2026-11-25

## Contexto

O plano, progresso, estado funcional, ADRs, SDD por projeto e filas operacionais
coexistem, mas estados históricos repetidos e instruções de conversas podem ser
confundidos com requisitos atuais. O repositório não contém registro integral de
prompts históricos. É necessário persistir requisitos aprovados sem recriar o
planejador nem confundir backlog de produto com tarefas executáveis.

## Decisão

1. `docs/implementation-plan.md` é o plano mestre conciso: objetivo, arquitetura,
   prioridade, dependências gerais e links; não mantém uma segunda matriz de
   status.
2. `docs/requirements/index.md` é o registro canônico de requisitos e backlog de
   produto, incluindo ID estável, estado, dependências e evidências. Especificações
   em `docs/requirements/*.md` contêm critérios e contratos por subsistema.
3. ADRs em `docs/decisions/` continuam fonte de decisões arquiteturais.
   `docs/architecture.md` descreve fronteiras e detalhes de arquitetura.
4. `docs/autonomous-platform-progress.md` é histórico append-only de checkpoints
   e resultados operacionais. `docs/functional-status.md` é resumo derivado do
   registro canônico; não cria um status independente.
5. `.agentflow/spec.toml`, `tasks.toml`, `TASKS.json` e filas SQLite são mantidos
   como mecanismos existentes de definição/execução por projeto. Nenhum é criado
   ou reativado neste checkout pela decisão; a tabela de requisitos não é uma
   fila de runtime.
6. Nova funcionalidade só deixa de ser instrução temporária após registro
   persistente, critérios verificáveis, dependências, implementação/testes e
   checkpoint. `VERIFIED` requer evidência acessível; código ou relato antigo
   sozinho não basta.
7. Conteúdo integral de conversas antigas não acessível no repositório/sessão é
   marcado como lacuna. Não se afirma recuperação nem incorporação de material
   ausente.

## Consequências e compatibilidade

O plano detalhado anterior foi preservado em `docs/implementation-plan-history.md`
para manter referências históricas; o snapshot funcional anterior também foi
arquivado. Links para anchors históricos apontam ao arquivo de histórico. Isso
não altera contratos TOML, digests, banco operacional, APL, configuração global
ou estados de projeto.

As diretrizes aprovadas de AgentFlow independente do Orqen, ausência de
autenticação própria de cliente CLI/MCP stdio local e preservação de controle
operacional APL permanecem aplicáveis. Esta ADR não relaxa outros requisitos de
aprovação/consentimento estabelecidos em ADRs próprios.

## Aceite

- Plano mestre conciso com links para registro e especificações.
- Registro com IDs, estados, dependências, critérios/evidências e lacunas.
- Implementação, decisão, estado e histórico têm locais canônicos distintos.
- `AGENTS.md` exige atualização persistente do requisito e checkpoint.
- Links históricos e documentos atuais continuam acessíveis.
