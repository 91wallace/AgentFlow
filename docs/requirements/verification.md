# Especificação: verificação determinística local

## Identificação e estado

- ID: AF-VER-01
- Estado: VERIFIED localmente (2026-11-26)
- Dependências: AF-PLT-03, AF-PLT-05, AF-OBS-01, AF-EGM-07
- Fontes: solicitação aprovada de Verificação Determinística; arquitetura vigente;
  CI em `.github/workflows/ci.yml`; testes `tests/architecture_audit.py` e
  `tests/test_architecture_boundary.py`.

## Objetivo e fronteiras

Oferecer uma entrada local única para executar verificações determinísticas
proporcionais à mudança, produzir resultado estruturado e encaminhar evidência
objetiva aos gates de aceitação e à revisão EGM. APL continua sendo autoridade
para autorização, estado e recovery; Git Review continua atribuindo autoria e
revisando mudanças; Goldfish continua fazendo análise independente.

Esta capacidade não impõe provider, dependência de lint/typecheck ausente, inferência
remota ou uma nova fila, journal, sistema de revisão ou mecanismo de operação.
Comentários potencialmente provisórios continuam sendo julgados pelo contexto,
sem bloqueio genérico por palavra-chave.

## Inventário de regras observadas

| Regra | Origem | Verificador | Situação e lacuna | Impacto de implantação |
| --- | --- | --- | --- | --- |
| Python 3.11+ e metadados TOML | `pyproject.toml` | `agentflow check`, `sys.executable` e validadores APL | A configuração é verificada pelo intérprete ativo; no Windows `py -3.13` só é opção se launcher/versão forem confirmados | Falha de sintaxe/import ou alias sem interpretador |
| Dependências arquiteturais e fronteiras | `tests/architecture_audit.py`, baseline `tests/architecture_baseline.json`, AGENTS | `tests/test_architecture_boundary.py` | AST detecta ciclos, imports concretos, I/O em contratos, crypto local e aliases dinâmicos; baseline contém dívida conhecida; diagnóstico anterior não mostrava linha | Dependências invertidas, ciclos ou acesso a I/O fora da fronteira |
| Contratos APL, recuperação e autoria | ADR 0026, `platform.md`, APL e GitChangeTracker | testes de fluxo e gates existentes | Reutilizados; inferência real e efeitos externos ambíguos não são provados por teste sintético | Retry duplicado, autoria não demonstrada, conclusão sem critério |
| Testes de produto | pytest em `pyproject.toml` e CI | pytest | CI executa a suíte completa; checkout não tinha comando local unificado | Regressão local ou incompatibilidade Windows/Linux |
| Empacotamento e entrypoint CLI | workflow CI | wheel isolado, editable install e smoke `--version`/`audit --help` | Coberto no CI, mas não como perfil local único | Distribuição ou CLI quebrada |
| Regras operacionais e autorização humana | `AGENTS.md`, grants APL, configuração de gates | revisão contextual + validação APL | Parte é intencionalmente normativa e não deve virar bloqueio estilístico global | Alteração não autorizada ou perda de evidência/estado |
| Lint, formatador e typecheck externos | configuração da stack | nenhum configurado no checkout | Ruff, ESLint/TypeScript e Clippy não são dependências presentes; não adicionar por preferência | Sem impacto conhecido; configuração futura exigirá requisito próprio |

## Requisitos funcionais

### AF-VER-01.1 — Comando local proporcional

`agentflow check` executa o perfil `standard`; `--profile quick` executa compilação
Python e o teste AST de fronteiras; `standard` agrega contratos de arquitetura,
EGM, APL, gate de artefatos, recibos/sessões Codex, verificação de saída, CCG/ACP/ASD,
handoff e recuperação; `full` executa a suíte pytest toda
e smoke CLI `--help`/`--version`. Nenhum perfil inicia inferência real.

`--fail-fast` interrompe após o primeiro check não aprovado. Cada check retorna
status, comando, código de saída, duração e cauda limitada de stdout/stderr em um
objeto JSON versionado. Saída indisponível por erro de processo é `inconclusive`
e não conta como sucesso. Cada subprocesso tem limite de uma hora; timeout mata
somente aquele check e resulta em `inconclusive`, sem retry automático. O status
global é `failed` se algum check falhar, `inconclusive` se faltar resultado
confiável, e `passed` apenas quando todos os checks do perfil passam.
Comandos pytest usam `-ra`; quando a saída contém o sumário do pytest, o objeto
por etapa e o total incluem testes executados/aprovados/falhos/ignorados,
`xfailed`/`xpassed` e motivos de skip observados. Valores não inferíveis ficam
ausentes em vez de serem estimados. Duração, comando, exit code e caudas de
evidência permanecem ligados a cada etapa. Verificações não executadas não são
incluídas como aprovadas; fail-fast mantém o status global não aprovado.

### AF-VER-01.2 — Regras arquiteturais localizáveis

Reutilizar o auditor AST e o baseline existente. Cada violação inclui um ID de
regra estável, caminho relativo e linha de origem; imports dinâmicos não
resolvidos também informam localização quando há chamada detectável. As regras
não podem ampliar o baseline para silenciar falha. Alterações/novas regras devem
ter teste negativo e teste positivo ou de exceção justificada.

Regras existentes e correções recomendadas:

| ID | Causa objetiva | Correção recomendada | Severidade | Exceção |
| --- | --- | --- | --- | --- |
| `package-cycle` | ciclo novo entre componentes Python | inverter dependência ou extrair protocolo permitido | error | decisão arquitetural explícita e baseline revisado conforme regra local |
| `local-to-advanced` | camada local importa approval/security/teg | injetar protocolo ou mover montagem para borda | error | somente fronteira autorizada pelo auditor/baseline |
| `local-crypto` | criptografia importada fora da camada avançada | usar serviço de segurança pela interface permitida | error | decisão arquitetural explícita |
| `concrete-agent` | core/APL depende de adaptador/provider concreto | depender de protocolo e montar na borda | error | nenhuma implícita |
| `concrete-state` | core usa implementação de estado concreta fora da lista pura | depender do contrato de estado | error | contrato puro listado em AST e baseline |
| `agent-facade-import` | core/APL importa facade concreta de agentes | usar registro/protocolo explícito | error | nenhuma implícita |
| `wildcard-import` | import `*` em coordenador/contrato | nomear símbolos usados | error | nenhuma implícita |
| `contract-to-implementation` | contrato importa implementação interna/I/O | mover dependência para consumidor ou protocolo | error | nenhuma implícita |
| `contract-io` | contrato importa SQLite, subprocesso ou crypto | mover efeito para adaptador/serviço | error | nenhuma implícita |
| `AFV-COMMENT-001` | comentário em código de produção combina TODO/FIXME/HACK/WORKAROUND com indicação explícita de temporariedade/remoção | confirmar condição/owner ou registrar racional durável | info, nunca bloqueia | notas atuais de compatibilidade podem permanecer; documentação e testes não são varridos |

O aviso de comentário usa tokens COMMENT do tokenizer Python, informa caminho e
linha e ignora strings/docstrings, documentação e testes. Não procura palavras
isoladas nem transforma opinião estilística em falha de gate.

### AF-VER-01.2a — Predicados de artefato com semântica explícita

Predicados textuais declaram se a comparação é literal ou insensível a caixa.
`contains` continua exigindo a substring UTF-8 exata, preservando verificações
sensíveis a caixa de código, identificadores e contratos. `contains_casefolded`
é uma opção explícita para texto onde a caixa não altera o significado, como
nomes de encoding; compara o texto UTF-8 decodificado com `casefold()` em ambos
os lados, sem normalizar espaços, pontuação ou conteúdo. Ambos exigem `expected`
não vazio e falham com diagnóstico de artefato se o arquivo não decodificar como
UTF-8. Recuperação continua restrita a prova explícita de critério ausente e às
políticas IFR existentes; predicado novo não torna falha genérica recuperável.

### AF-VER-01.3 — Evidência de efeito sem sucesso presumido

O ciclo Git Review registra separadamente `execution_status` e o estado da
verificação determinística dos critérios declarados. `confirmed` exige gates
PASS vinculados ao snapshot atual; `missing` exige evidência explícita de um
artefato/propriedade esperada ausente; gate FAIL genérico, comando falho ou
resultado sem diagnóstico específico é `inconclusive` quanto à presença do
efeito. O gate objetivo emite diagnóstico limitado e sem conteúdo para falha de
comando ou artefato; o APL só promove ausência explícita a `missing`. Digest do
recibo e diagnóstico ficam no ReviewJournal existente e podem ser enviados ao
Goldfish como evidência objetiva. Isso não classifica todo efeito arbitrário,
não substitui autoria Git e não autoriza retry. Estado operacional desconhecido
permanece sujeito ao recovery conservador.

Recibos Codex em execuções APL registram operation ID, perfil solicitado,
diretório canônico, escopo autorizado, sandbox somente quando observável,
tipos de eventos/itens JSONL e identidade de sessão por SHA-256 quando presente.
IDs brutos de sessão e conteúdo conversacional não entram no recibo. Ausência de
identidade/eventos não prova bloqueio: a verificação fica `unverified` ou
`inconclusive`. Codex em APL solicita `exec --ephemeral`; executor, Elephant e
Goldfish usam invocações distintas. Isso prova apenas os controles locais
observáveis, não a memória interna opaca do provider.

### AF-VER-01.4 — Mapa operacional e smoke sem provider

`docs/feature-map.json` relaciona funcionalidades já disponíveis a IDs de
requisito, verificações e evidências. Os smoke checks padrão são CLI/configuração
local, sem mutação destrutiva, chamadas externas, inferência ou screenshots para
componentes backend/CLI.

### AF-VER-01.5 — Evidência incremental ATI em snapshot APL

O objective gate pode ser executado a partir de um snapshot temporário que não
contém `.agentflow`. Para persistir ATI sem enfraquecer o snapshot, o APL fornece
ao módulo `agentflow.validation.objective_gate` o caminho do `state.sqlite3`
canônico do workspace. O receiver valida o nome/localização do banco e recusa
symlinks. ATI seleciona conservadoramente por dependências conhecidas, reusa
somente resultado PASS com identidade exata de source/test/check, registra
proveniência e invalida quando uma dependência muda. Gaps no grafo ampliam a
seleção; gates obrigatórios continuam selecionados explicitamente. Provas:
`tests/test_objective_gate.py::test_objective_gate_persists_ati_in_workspace_database_outside_snapshot`
e `tests/test_apl_codex_execution.py::test_plan_gate_acceptance_verifier_requires_independent_gate_and_persists_evidence`.

Maturidade permanece L3 até benchmark operacional comparar gates executados,
reusados e invalidados em checkpoints consecutivos de desenvolvimento.

## Fluxo de integração

```text
Executor → snapshot/proveniência Git → gates APL determinísticos
         → efeito + recibos persistidos → Goldfish independente
         → Git Review/APL → correção autorizada → gates e revisão focalizada
```

Os gates recebem snapshot/receipt conforme seus contratos. Ao Goldfish são
enviados somente critérios e evidências verificáveis, nunca raciocínio privado,
histórico completo ou conclusões do executor. Um gate só confirma o escopo dos
critérios que executou.

## Critérios de aceitação e evidências

- [x] O CLI oferece três perfis estáveis, JSON estruturado, fail-fast e nenhuma
  chamada real de provider.
- [x] Auditoria arquitetural informa ID estável e caminho/linha sem enfraquecer
  o baseline.
- [x] PASS confirma critérios do snapshot; ausência de artefato só é `missing`
  com diagnóstico explícito; falha genérica permanece `inconclusive`. Processo e
  efeito ficam separados e persistidos no ReviewJournal existente.
- [x] Feature map cobre as funções operacionais reais e referências verificáveis.
- [x] Testes locais pertinentes e diff check passam; provider real não é requisito
  de verificação desta funcionalidade.

## Componentes e testes

Implementação: `src/agentflow/verification.py`, `src/agentflow/cli.py`,
`src/agentflow/validation/objective_gate.py`, `src/agentflow/apl/codex_execution.py`,
`src/agentflow/apl/code_review.py`, `src/agentflow/planning/prompts.py` e
`tests/architecture_audit.py`. Evidência:
`tests/test_verification_command.py`, `tests/test_architecture_boundary.py`,
`tests/test_code_review_flow.py`, `tests/test_objective_gate.py`,
`tests/test_apl_codex_execution.py`, `tests/test_apl_codex_planner.py` e
`.github/workflows/ci.yml`. O relatório `standard-2026-11-26-final.json` registra
165 testes observados (10 de arquitetura e 155 contratos), zero skips/falhas e
comando, exit code e duração por etapa. As provas de provider estão separadas em
`docs/evidence/real-effect-verification/`; elas não são parte do `agentflow check`.
Os testes do perfil são locais/sintéticos. O perfil full ficou disponível e foi
executado anteriormente sem inferência.

## Limitações

A AST não prova comportamento dinâmico completo. Os testes locais não homologam
providers nem demonstram confinamento do sistema operacional. A tentativa EGM
documentada em `docs/evidence/egm-real-run/run.json` permanece bloqueada por
atribuição Git ambígua; a sondagem JSONL associada confirmou que o arquivo
solicitado foi criado e lido, mas a validação Python falhou porque `python`
resolvia para o alias da Microsoft Store. A origem dos arquivos externos
ambíguos continua desconhecida; nada neste requisito altera APL ou Git Review
para aceitá-los.

