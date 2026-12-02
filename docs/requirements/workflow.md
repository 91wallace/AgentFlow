# Fluxo de persistência de requisitos

## Fontes canônicas

1. Decisões aprovadas: ADRs em `docs/decisions/`.
2. Requisitos e estado rastreável: `docs/requirements/index.md`.
3. Contratos detalhados: especificações modulares ao lado do índice.
4. Ordem e resumo do produto: `docs/implementation-plan.md`.
5. Evidência/checkpoint histórico: `docs/autonomous-platform-progress.md` e
   arquivos de testes/implementação citados.
6. `docs/functional-status.md` é resumo derivado do registro, não estado
   independente.

`AGENTS.md` torna esse fluxo obrigatório. Prompt pode autorizar ou instruir o
trabalho, mas só se torna requisito persistente ao ser reconciliado e registrado.
Não afirmar acesso a conversas históricas que não estejam disponíveis no repo ou
na sessão. Referência ausente é uma lacuna, não conteúdo presumido.

## Trabalho novo

Registrar ID estável, requisito, dependências, aceite verificável, estado,
módulos e testes antes/de forma incremental durante o código. Reutilizar owners
e contratos existentes; não criar outro autorizador, queue, dispatcher,
observability bus ou banco sem ADR. Executar testes focados e integrar no
checkpoint geral relevante; atualizar implementação, estado e evidência após a
execução. Se escopo não estiver aprovado, manter PLANNED; não converter código
existente em “VERIFIED” sem testes/evidências disponíveis.

Fila e persistência operacional permanecem nas interfaces existentes: `.agentflow`
spec/tasks para projetos que as usam, `TASKS.json` para o backlog de execução
compatível, APL/SQLite para tarefas e operações duráveis. O registro de produto
não duplica uma fila executável, nem a fila em runtime vira fonte de requisito.

## Qualidade e manutenção das especificações

Use o [padrão e template](specification-standard.md) proporcionalmente a risco e
complexidade; omita seções irrelevantes em vez de preenchê-las artificialmente.
Para mudança significativa, preserve requisitos não afetados, indique origem e
estado das afirmações, ajuste IDs/aceite/dependências e registre lacunas sem
inventar história. Código, ADR, teste e plano são fontes distintas; nenhum
substitui automaticamente os demais.

Atualização documental não muda status de implementação por si só. Após mudança
de código, estado/evidência só avançam com validação acessível. Especificações
detalhadas permanecem nos módulos existentes; índice localiza e mantém estado,
plano mestre resume e checkpoint é histórico operacional.
