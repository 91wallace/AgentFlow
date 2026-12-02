# Requisito: sessão interativa CLI/TUI

## Identificação e estado

- ID: AF-CLI-01
- Estado: `docs/requirements/index.md`
- Dependências: AF-PLT-01, AF-PLT-03, AF-OBS-01, AF-APB-01, AF-LEC-01.
- Fontes: solicitação operacional de CLI/TUI de 2026-11-30; arquitetura
  existente descrita em `docs/architecture.md` e contratos de execução APL.

## Objetivo e fronteiras

Invocar `agentflow` sem argumentos abre uma sessão terminal no workspace Git
atual. Solicitações em texto livre entram no mesmo planejamento/executor APL
usado por `agentflow run`, através do Worker persistente já existente para
permitir controles durante a execução; estado e recuperação continuam nos
journals SQLite existentes. A sessão consulta o LEC persistido e não introduz
fila, orquestrador, memória de sessão ou canal de inferência próprio. CLI com
argumentos, clientes Codex/Antigravity, scripts e MCP continuam disponíveis.

## Requisitos funcionais

### RF-CLI-01 — Entrada e configuração

Na entrada sem argumentos, o cliente resolve o workspace Git atual, lê a
configuração global e descobre executores pelos serviços existentes. Configuração
global ausente usa os defaults do AgentFlow; o cliente oferece comandos para
configurar agente e modelo por papel usando o arquivo global já suportado.
Seleção de executor por solicitação continua automática pela política de
seleção existente, sem inferir a identidade do invocador pelo processo pai.
Capacidades de raciocínio e permissões só são expostas se
existirem no modelo/configuração e contratos APL presentes; não se criam novos
grants nem políticas de sandbox pela TUI.

Ao iniciar uma execução gerenciada em workspace recém-inicializado, o Worker
prepara o schema operacional SQLite compartilhado e o schema APL existente
quando ausentes. Isso não cria uma segunda base ou fila e mantém `init`
repetível em workspaces sem execução prévia.

### RF-CLI-02 — Solicitação, acompanhamento e comandos

Texto livre é encaminhado como `agentflow run --managed` pelo mesmo runtime e
Worker. Ao persistir o run, a sessão exibe o Live Execution Checklist e
atualizações derivadas de `LiveEventBus`/APL por cursor, sem limpar a tela nem
chamar IA para obter progresso. Identificador de run e progresso são
reconstruídos do APL após nova invocação. `/help`, `/model`, `/config`, `/agents`, `/status`, `/tasks`,
`/resume`, `/pause`, `/cancel` e `/exit` reutilizam serviços/comandos CLI
existentes. Comandos de controle identificam explicitamente o run selecionado;
run histórico sem relação não impede início de execução nova.

### RF-CLI-03 — Compatibilidade e validação

A sessão não exige dependência de TUI, mantém fluxo não interativo e usa
comportamento padrão de teclado/terminal disponível no sistema. Encerramento e
falhas não reescrevem estado operacional; cancelamento, pausa e retomada usam
APIs APL existentes. Validação distingue testes sintéticos de execução real de
provider e registra limites por plataforma.

## Critérios de aceite

- `agentflow` sem argumentos abre o prompt e `/exit` o encerra sem criar run.
- Uma frase em linguagem natural inicia um run APL via CLI existente e o
  checklist reflete o estado persistido em execução e conclusão/falha.
- `/status`, `/tasks`, `/resume`, `/pause` e `/cancel` apontam para IDs de run
  persistidos sem editar SQLite diretamente.
- Configuração/modelos são lidos e salvos pela configuração global existente;
  nenhuma escolha de executor por tarefa é obrigatória.
- Testes focados cobrem roteamento de comandos e projeção incremental. Teste
  real em terminal valida uma tarefa pequena via provider quando disponível;
  testes sintéticos isolados não são homologação de provider.

## Limitações conhecidas

Configuração global existente não define nível de raciocínio nem política de
permissões de CLI por papel; estes não serão simulados como opções suportadas.
TUI usa saída terminal incremental simples, sem biblioteca gráfica ou redesenho
de tela. Gateway de modelos e tokenizador pt-BR permanecem planejamento futuro.
No Windows, a sessão interativa configura os code pages do console para UTF-8
somente quando as streams são TTY; streams redirecionadas permanecem intocadas.
Redimensionamento e cancelamento sob inferência ativa ainda não foram validados
operacionalmente neste checkpoint.
