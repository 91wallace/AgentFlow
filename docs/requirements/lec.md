# Especificação: Live Execution Checklist (LEC)

## Identificação e objetivo

- ID: AF-LEC-01
- Estado canônico: `docs/requirements/index.md`
- Fontes: pedido de 2026-11-29; [Observabilidade](observability.md),
  [Plataforma/APL](platform.md), [APB](apb.md) e ADRs de execução/recovery.

LEC projeta tarefas e atividade de uma execução APL em uma visão terminal e MCP
que reconstrói o progresso após reconexão. APL e SQLite continuam sendo a única
autoridade de tarefa/execução; `LiveEventBus` fornece deltas com cursor. Não há
fila, agente, estado operacional ou atualização por inferência novos.

## Requisitos e aceite

### RF-LEC-01 — Projeção do checklist

A consulta por `run_id` combina tarefas/estados/checkpoints APL com dependências
do plano e eventos persistidos. Expõe total e concluídas, hierarquia quando
declarada, dependências, execução paralela, agente responsável quando conhecido,
atividade recente e processos somente conforme a identidade/estado persistidos.
Estados apresentados são pendente, execução, conclusão, falha, recuperação,
pausa, bloqueio e cancelamento; dado ausente permanece desconhecido. Histórico
deriva eventos e recibos existentes, sem conteúdo de prompt, segredos ou tokens.

**Aceite:** testes verificam projeção coerente com SQLite/APL, plano alterado,
paralelismo, falha/recuperação/retomada e cursor incremental; não inventar
progresso ou identidade de processo.

### RF-LEC-02 — CLI e MCP

CLI disponibiliza uma visão resumida e modo watch que imprime somente deltas,
sem limpar/redesenhar o terminal. `agentflow run <pedido>` permanece o início
por linguagem natural já existente; run-id fornece acompanhamento/retomada. MCP
expõe a mesma projeção e cursor pelo servidor existente. Consultas não iniciam
inferência nem alteram estado APL.

**Aceite:** testes de CLI/MCP verificam tarefas/contagem/eventos e retomada de
cursor; subprocesso terminal local confirma saída legível quando disponível.

## Recuperação IFR e gates proporcionais

Falha de gate é classificada a partir do recibo real do processo: código de saída,
limite expirado, atividade observada, identidade/encerramento e diagnóstico
estruturado. Processo/gate timeout não vira falha de qualidade genérica. Efeitos
não provados permanecem possíveis/unknown. Inspeção deve mostrar causa, recibos,
processos e evidências; resolução append-only deve distinguir reconciliação
automática segura, decisão humana e permanência bloqueada. Só retry após prova
compatível com o efeito e a política/limites persistidos; não editar SQLite fora
do store, não marcar sucesso manualmente.

Validações de objetivo são por tarefa: asserções de artefato sempre cobrem o
aceite; comandos de teste são selecionados por alvos explícitos ou dependências
focais disponíveis. Inspeção e documentação usam somente asserções pertinentes.
Suite abrangente é uma tarefa/gate explícita quando justificada, nunca um default
repetido em toda etapa. Timeout é configurável e distinto de ausência de
progresso; limite máximo continua finito.

## Fatia operacional mínima CLI/TUI

O escopo operacional mínimo desta especificação é uma superfície terminal de
consulta e intervenção humana sobre um `run_id` já existente. Inclui snapshot do
checklist, acompanhamento incremental por cursor, inspeção dos recibos IFR e
registro append-only de uma decisão explícita. Não inclui TUI interativa
contínua, edição de tarefas, retry, cancelamento ou retomada automatizados,
criação de fila/estado paralelo, nem despacho de agente pela visualização.
Operações adicionais permanecem nos comandos APL existentes e sujeitos aos
seus contratos próprios; ampliar esta superfície exige requisitos e aceite
específicos.

### Critérios verificáveis

- **LEC-MIN-01 — Consulta:** para `run_id` existente, snapshot apresenta estados
  e contagens derivados de APL/SQLite, distinguindo informação ausente de
  progresso conhecido; não grava estado.
- **LEC-MIN-02 — Watch:** retoma do cursor persistido, apresenta somente eventos
  novos e não limpa/redesenha o terminal; reconexão não duplica nem inventa
  eventos.
- **LEC-MIN-03 — Intervenção:** inspeção apresenta recibos e classificação de
  efeitos; resolução apenas anexa decisão/evidências, sem alterar estado de
  tarefa/run, declarar sucesso ou disparar retry.
- **LEC-MIN-04 — Histórico:** `apl-run-bf55a77e13e54e0e89d157eb0cea7974` e
  seus recibos permanecem bloqueados/históricos. Evidências de novas consultas
  ou testes são registradas separadamente e não reescrevem a decisão anterior.
- **LEC-MIN-05 — Prova:** testes locais cobrem projeção, cursor/reconexão,
  saída terminal legível e resolução append-only sem mutação operacional; o
  comando de validação gera evidência estruturada. Testes sintéticos não
  homologam CLI/provider real nem reconciliam efeitos externos.

### Invariantes e evidências esperadas

APL/SQLite continuam autoridade única; eventos e decisões IFR são append-only;
`unknown` e efeitos possíveis permanecem conservadores; consulta não chama IA;
run ID é seletor, não credencial; gates independentes não são substituídos por
aprovação humana ou apresentação TUI. Esperam-se recibos do run histórico
preservados, testes focados de projeção/watch/intervenção, saída estruturada de
`agentflow check --profile quick` e registro datado do ambiente e limitações.
Não se exige nem se afirma retomada segura do run histórico.

## Módulos, testes e limites

Reuso: `apl.authorized_execution`, `apl.codex_execution`,
`apl.initial_planning`, `validation.objective_gate`, `validation.runtime`,
`observability.LiveEventBus`, CLI e MCP. Testes focados em
`test_apl_authorized_execution.py`, `test_apl_initial_planning.py`,
`test_objective_gate.py`, `test_observability_v2.py` e novos testes LEC/CLI/MCP.
Testes sintéticos locais não homologam provider real nem provam isolamento OS.
O run histórico bloqueado não é retomável com segurança: seu gate imutável era
global, a suíte parcial não reconcilia efeitos colaterais e os recibos não provam
ausência de efeitos externos. Ele foi preservado; decisões IFR CLI são
append-only e não falsificam sucesso nem substituem os reconciliadores restritos.
