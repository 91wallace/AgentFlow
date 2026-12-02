# ADR 0031 — Transferência segura do binding de orquestrador no mesmo run

Status: aceito — 2026-12-01

## Decisão

O snapshot de papéis permanece imutável. Uma transferência autorizada do
orquestrador é registrada como evento append-only na tabela de eventos já
existente da requisição. O evento liga geração, digest do binding de origem e
destino, chamada de origem, decisão IFR, evidências, digest da policy e digest
do contexto. A configuração efetiva do ciclo é derivada do snapshot e desses
eventos; não há novo run, fila, store ou sistema de autorização.

Cada chamada do orquestrador inclui a geração de autoridade na intenção
durável. A transação SQLite compara a geração antes de registrar a chamada; uma
instância antiga é recusada. A transferência exige alternativa explicitamente
autorizada na policy persistida, tentativa restante e prova IFR de ausência de
efeito ou reconciliação segura. A execução de tarefa continua subordinada a
APL/ACR e suas autorizações existentes. Tarefas executoras saudáveis não são
revogadas pela troca de orquestrador.

Uma intenção de chamada sem resultado continua ambígua e impede transferência
automática. O primeiro suporte de quota normaliza somente sinais explícitos do
Codex planner em modo de inferência sem ferramentas. Outros erros pós-spawn,
efeitos desconhecidos e disponibilidade de alternativas não comprovada ficam
para retomada/reconciliação; não são tratados como autorização.

## Verificação e limites

Testes determinísticos exercitam Codex→Antigravity sob quota simulada, mesmo
request/run, resultado preservado, ausência de redispatch duplicado, fencing de
geração antiga (no despacho e na publicação de resultados) e recuperação via
journal com `rehydrate_orchestrator_context` + `build_prompt_envelope`.
Inferências reais Codex e Antigravity atravessaram Model Gateway +
`LocalRuntime`; elas não simulam quota. Evidências datadas ficam no checkpoint
AF-GW-02 e em `docs/evidence/mp-continuity-dogfood-2026-12-01.md`. Este ADR não
declara implementação de memória hierárquica completa, otimizador contextual
PT-BR ou retry seguro de tarefas com efeitos desconhecidos.
