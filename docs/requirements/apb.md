# Adoção global APB para Codex e Antigravity

## Identificação e estado

- ID: AF-APB-01
- Estado canônico: `docs/requirements/index.md`
- Fontes: aprovações `apb-agent-adoption` e Init/Plan/Start; contratos de Init/APL em
  `platform.md`; instaladores em `src/agentflow/codex_skill.py`.

## Objetivo e fronteiras

Disponibilizar instruções de workflow para Codex CLI e Antigravity e permitir
adoção global que continue funcionando fora do checkout de origem. Reutiliza o
instalador e runtime global existentes. Não edita configuração dos CLIs nem
homologa inferência real.

## Fluxo visível ao usuário

1. **Init** (`agentflow init --path <workspace>`) prepara a configuração local
   de forma repetível e não destrutiva. Init não interpreta o pedido do usuário
   como objetivo e não inicia execução.
2. **Plan / APB** (`agentflow plan --direct --path <workspace>`) captura o
   objetivo, limites, aceite e decisões em `plan.md`, com estado recuperável em
   `.agentflow-plan-state.json`. O usuário pode revisar, continuar, editar,
   adicionar ou substituir um plano; antes de substituir, o plano existente é
   preservado em backup.
3. **Start** é uma escolha explícita após o plano ser gravado. Salvar, revisar ou
   continuar um plano não autoriza execução. Somente uma resposta afirmativa ao
   prompt de início pode chamar `agentflow run` para o objetivo capturado. Uma
   recusa deixa o plano persistido e não chama o executor.
4. **APB em adoção global** é orientado pelas Skills do Codex e Antigravity.
   Instalação global exige opção explícita; adoção de diretório existente faz
   backup em `~/.agentflow/backups`. Ambas as Skills apontam para o runtime
   compartilhado em `~/.agentflow/runtime`, independente do checkout e do cwd.
   Nenhuma configuração privada dos CLIs é editada. Adoção disponibiliza o
   workflow globalmente, mas não transforma o plano salvo em consentimento de
   Start.

## Requisitos e aceite

### AF-APB-01a — orientar o workflow

Skills dos dois CLIs devem descrever `init`, planejamento direto pelo APB,
revisão/edição do plano persistido, distinção entre salvar plano e consentir
Start, execução e recuperação/retomada conforme comandos existentes.

**Aceite:** teste verifica a presença das orientações nas duas skills instaladas.
Testes sintéticos integrados também percorrem Init, captura/recuperação do plano
e a fronteira de Start, verificando que sem confirmação a callback de execução
não é chamada.

O fluxo local Init/Plan/Start também é coberto como fatia vertical: `init` não
destrutivo preserva a configuração do projeto; Plan Builder grava objetivo,
limites, aceite e decisões em `plan.md` e estado recuperável; recusa de Start
preserva o plano sem chamar execução; retomar o plano pede confirmação outra
vez. A confirmação só alcança o callback de execução depois da persistência.
Esses testes são sintéticos e não homologam CLI/provider real.

### AF-APB-01b — adotar instalação global preservando dados

Instaladores globais podem adotar diretórios de skill existentes somente com
opção explícita; conteúdo substituído é copiado para backup sob
`~/.agentflow/backups`. Manifestos identificam arquivos gerenciados e artefatos
externos. A skill global referencia runtime sob `~/.agentflow/runtime`, fora do
workspace e compartilhável entre Codex e Antigravity.

**Aceite:** testes verificam backup preservado e execução do launcher em cwd
fora do checkout. Atualização de conteúdo gerenciado alterado pelo usuário é
recusada; instalação não edita configuração privada do CLI.

## Módulos e evidências

- `src/agentflow/integrations/codex_skill/SKILL.md`: texto fonte comum com
  substituição da interface chamadora.
- `src/agentflow/codex_skill.py`: backup, manifesto, pacote e launcher global.
- `pyproject.toml`: inclui a skill fonte nos dados do pacote instalado.
- Testes sintéticos: `tests/test_codex_skill_integration.py`.
- Testes da fatia Init/Plan/Start: `tests/test_focused_vertical_slice.py`,
  `tests/test_init_plan_start.py` e `tests/test_apl_initial_planning.py`.

## Limitação

Launcher/runtime demonstrados por subprocesso local não comprovam autenticação,
disponibilidade ou comportamento real dos CLIs/providers.

## Checkpoint de implementação

Estado local: **VERIFIED** para os critérios sintéticos descritos acima. O
checkpoint de 2026-11-28 registra snapshots anteriores de testes focados e
`agentflow check --profile quick`; eles não substituem a validação datada no
progresso operacional. A cobertura atual inclui
`test_focused_vertical_slice.py`, `test_init_plan_start.py`,
`test_apl_initial_planning.py` e `test_codex_skill_integration.py`.
Verificação local não certifica inferência real.
