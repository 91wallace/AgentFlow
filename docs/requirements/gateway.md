# Especificação: gateway de inferência

## Identidade e estado

- **Especificação:** AF-GW-01, primeira fatia do Model Gateway.
- **Estado:** VERIFIED localmente para contratos, provider HTTP inicial e
  integração global opt-in nos limites existentes de dispatcher/runtime.
  Cobertura sintética não executa inferência real nem homologa provider.
- **Objetivo:** oferecer uma interface substituível para inferência remota,
  integrada ao runtime e à configuração global existentes, preservando os
  limites de autorização, observabilidade e recuperação do AgentFlow.

## Dependências e módulos

- **AF-PLT-03** fornece runtime, dispatch, cancelamento, timeouts e outcomes APL;
  chamadas permanecem vinculadas ao ciclo/tarefa e aos gates independentes.
- **AF-OBS-01/02** fornece eventos e métricas/recibos existentes; o gateway não
  cria outro journal ou sistema de métricas.
- `agents` contém contratos/adapters substituíveis; `global_config` contém
  seleção global; `SubagentDispatcher` e `FallbackExecutor` compõem a chamada
  nos pontos atuais. Factories/adapters concretos são montados nas bordas; o
  núcleo depende apenas dos contratos e dispatcher existente.
- `apl` mantém coordenação, limites e autorização. Integração externa não pode
  contorná-los. Montagem do provider concreto fica na borda.
- `pyproject.toml` mantém dependências opcionais de provider fora das
  dependências básicas quando a biblioteca padrão for suficiente.

## Contratos

O contrato de request é imutável e tipado: mensagens/prompt, provider e modelo
quando selecionados, opções declaradas, timeout/cancelamento, correlação e
requisitos de capacidade já autorizados. A configuração persistida pode conter
nome de variável de ambiente, endpoint permitido e parâmetros não secretos;
jamais o valor da credencial. Credenciais são lidas na borda do provider e
redigidas de exceções, logs, eventos e recibos.

O stream emite eventos ordenados de texto/estado e termina com estado terminal
tipado; interrupção, timeout, cancelamento e truncamento são distinguíveis.
Resultado final informa conclusão, motivo de parada e usage apenas quando
fornecido, com unidade e proveniência. Capacidades não suportadas e campos
ausentes ficam explícitos/desconhecidos: não há equivalência presumida entre
providers nem estimativa apresentada como contagem real.

Tool calls são dados não confiáveis estruturados (ID/correlação, nome e
argumentos validados), retornados ao chamador. O gateway não interpreta texto
como ferramenta nem executa chamadas: eventual despacho exige ACR e revalidação
APL existentes; ausência/negação de capacidade interrompe sem efeito.

O contrato do provider é substituível e testável sem importar implementações
concretas no núcleo. Adapters traduzem request, stream, usage e erros nativos
para os contratos comuns, identificam capacidades suportadas e respeitam
cancelamento/timeout do chamador. O dispatcher existente seleciona e chama a
implementação; não se cria um dispatcher paralelo.

## Requisitos verificáveis

| ID | Requisito e critério de aceite | Teste requerido na implementação |
| --- | --- | --- |
| AF-GW-01.1 | Inferência unificada: uma solicitação e um resultado tipados permitem ao chamador usar mais de um provider sem lógica específica de provider; campos sem suporte são explícitos e não inventados. | Testes de contrato com dois adapters fake e validação de capacidades/campos opcionais. |
| AF-GW-01.2 | Provider inicial: a primeira implementação selecionada é OpenAI-compatible via HTTP, com endpoint, modelo, protocolo e capacidades explicitamente configurados; opções incompatíveis falham com erro tipado. Credenciais não são parte do TOML e não se adiciona dependência de runtime sem necessidade demonstrada. | Transporte local falso para sucesso, incompatibilidade, resposta inválida e erro HTTP/protocolo; dependências opcionais revisadas no `pyproject.toml`. |
| AF-GW-01.3 | Credenciais: o adapter lê credencial de variável de ambiente nomeada/configurada, nunca recebe seu valor em configuração persistida, argumentos de CLI, logs, eventos ou recibos; ausência resulta em erro de autenticação identificável sem expor segredo. URL/headers são validados e redigidos. | Testes com ambiente isolado, configuração serializada e captura de logs/eventos/erros. |
| AF-GW-01.4 | Streaming: chunks ordenados são emitidos incrementalmente; fim normal, interrupção/cancelamento e stream truncado são estados distintos. O adapter não declara conclusão antes do evento terminal válido do protocolo escolhido. | Testes de sequência, término, cancelamento e stream truncado com transporte falso. |
| AF-GW-01.5 | Usage: tokens de entrada/saída e demais contagens são propagados apenas quando fornecidos pelo provider, com proveniência e unidade identificadas; estimativas não são apresentadas como contagem provider. | Testes com usage presente, ausente e parcial, conferindo recibo/métricas existentes. |
| AF-GW-01.6 | Falhas: indisponibilidade, autenticação, quota/rate limit, timeout, protocolo/resposta inválida, cancelamento e resultado ambíguo preservam classes distintas. Cancelamento propaga-se ao transporte quando suportado; caso contrário o resultado é desconhecido. Retry/fallback só ocorre segundo política existente e nunca repete automaticamente resultado incerto. | Testes de mapeamento, timeout, cancelamento cooperativo/não suportado e ausência de retry para resultado ambíguo. |
| AF-GW-01.7 | Tool calls: conteúdo solicitado pelo modelo é dado não confiável e permanece proposta estruturada sem execução no gateway. Nenhuma ferramenta é executada por parsing direto nem há bypass ACR/APL; eventual despacho passa pelo dispatcher/capacidade ACR e autorização APL existentes, com validação de argumentos e correlação. Capacidade ausente ou negação impede efeito. | Testes de emissão estruturada sem efeito, despacho autorizado e negação/argumento inválido sem efeito. |
| AF-GW-01.8 | Integração: gateway usa a seleção global e o dispatcher/runtime atuais, propaga correlação e observabilidade existentes e não altera a seleção local de agentes CLI nem o caminho de adaptadores existente. Configuração sem provider selecionado segue defaults permitidos, sem troca silenciosa. | Testes de configuração global, dispatch, evento/recibo e regressão de seleção/fallback. |
| AF-GW-01.9 | Extensão: novo provider pode ser registrado por contrato/factory na borda, declarado com capacidades e exercitado via fake; o núcleo não importa adapter concreto. | Teste de arquitetura/import e teste de registro de um adapter fake independente. |

## Segurança, limites e exclusões

O provider remoto recebe apenas o payload autorizado pelo chamador; segredos,
conteúdo de credencial e headers sensíveis não entram em observabilidade. Tool
calls não ampliam grants. Limite de contexto, política financeira, cancelamento,
recovery e gates continuam sob contratos APL. Uso/custo ausente ou desconhecido
permanece desconhecido; estimate não é teto financeiro imposto pelo provider.
Teste sintético comprova somente o contrato local, não disponibilidade,
segurança interna ou qualidade de inferência do provider real.

Esta fatia cobre o contrato unificado, o provider inicial e integração segura.
Executor Nativo independente de CLIs, tokenizador especializado em português
brasileiro, otimização de contexto e `artifact_check` ficam fora dela. Não se
redefine ACP/ASD, roteamento inteligente AF-ROUTE-01, schemas operacionais,
transações, fallback global ou semântica dos adaptadores CLI existentes.

## Evidência e testes

Evidência observada em 2026-11-30: `tests/test_gateway_specification.py` valida a
rastreabilidade e limites documentais. `agentflow.agents.gateway` fornece
contratos imutáveis, provider `OpenAICompatibleProvider` via biblioteca padrão,
SSE, usage provider quando enviado e falhas tipadas. `tests/test_inference_gateway.py`
cobre transporte falso, credencial ausente/redação, respostas, usage parcial,
tool calls estruturadas sem despacho, truncamento, timeout, cancelamento e
resultado ambíguo. Esses testes são sintéticos e não homologam provider real.
As tentativas Codex em
`docs/evidence/model-gateway-agentflow-dogfood-2026-11-30.log`,
`model-gateway-agentflow-dogfood-retry-2026-11-30.log` e
`model-gateway-agentflow-run-2026-11-30.log` não validaram gateway: terminaram
com `initial_plan_repair_exhausted` ou `orchestrator_decision_required`, código
2, antes de comprovar contratos. Provider real, endpoint, credenciais, streaming
e usage não foram exercitados; disponibilidade/versão do CLI Codex observadas
não são evidência de chamada ao provider.

Integração mínima atual: `[inference_gateway]` na configuração global seleciona
explicitamente `openai_compatible`, modelo, endpoint, nome da variável de
credencial e timeout; o valor secreto permanece somente no ambiente. O
`SubagentDispatcher` monta o provider na borda. Tarefas runtime opt-in usam a
capacidade `agentflow:inference`, exigida via `CapabilitySession` e revalidada
imediatamente antes da chamada. O resultado tipado é anexado ao payload do
runner existente; tool calls continuam propostas sem execução automática. CLI
adapters permanecem os mesmos. `tests/test_gateway_config_runtime.py` e
`tests/test_preserve_adapters_authorization.py` cobrem a integração sintética.
AF-GW-01.8 está verificado localmente nessa fronteira, não por inferência real.
O dogfood APL `apl-run-513a1f9f404449e8ab5553e08f72da9f` concluiu os três
marcos: os quatro arquivos focados passaram (21 testes em 2,69 s) e
`agentflow check --profile quick` passou (7,96 s, incluindo 10 testes de
arquitetura). A primeira execução focalizada encontrou incompatibilidade no
payload/outcome legado do runner; foi corrigida e revalidada. Homologação de
inferência real exige tarefa que a autorize explicitamente; `OPENAI_API_KEY`
estava ausente e nenhum provider real foi chamado.
Executor Nativo independente de CLIs e tokenizador especializado PT-BR seguem
adiados para requisitos/fatias próprias.

## AF-GW-02 — acesso universal a modelos (aprovado; IN_PROGRESS)

O gateway evolui sem substituir os adapters existentes e sem tornar API paga ou
provider específico obrigatório. A interface comum deve acomodar três
modalidades distintas: **CLI Provider**, **API Provider** e **Local Runtime
Provider**. Diferenças e capacidades nativas ficam nos adapters; o runtime
consome os contratos comuns e preserva informação de proveniência e suporte.

### Requisitos verificáveis

| ID | Requisito e critério de aceite | Evidência requerida |
| --- | --- | --- |
| AF-GW-02.1 | Descoberta incremental reutiliza ACR e as sondagens/cache existentes para executáveis no `PATH`, CLIs instaladas, versões/capacidades, autenticação consultável, modelos e runtimes locais. Invalidação é seletiva; disponibilidade não confirmada permanece desconhecida. Endpoints remotos só entram quando autorizados/configurados. | Testes de descoberta/cache/invalidação e catálogo com estados available/unavailable/unknown, sem inferir modelos. |
| AF-GW-02.2 | CLI Provider preserva Codex CLI, Claude Code, Gemini CLI, Antigravity e demais adapters existentes quando a interface suportar automação. Execução não interativa, seleção de modelo, streaming, formato estruturado, sessão, cache, telemetria, timeout, cancelamento, controle de processo, cwd, recovery e autorização são capacidades declaradas por versão; não se presume suporte. CLI autenticado usa autenticação nativa sem exigir chave API para inferência CLI. | Testes de contrato por capacidade e regressões dos adapters; homologação real separada por ferramenta. Codex e Antigravity Gateway real: `evidence/gw02-gateway-cli-real-2026-12-01.md`. |
| AF-GW-02.3 | CLI de inferência simples é distinguida de agente externo que pode chamar ferramentas ou alterar arquivos. Gateway CLI inference-only não aceita ferramentas; execução autônoma permanece no runtime AgentFlow, subordinada a escopos, autorização e gates. Saída CLI não comprova efeito. | Testes de despacho/negação APL/ACR, outcomes ambíguos e evidência de efeito; Gateway real Codex/Antigravity inference-only. |
| AF-GW-02.4 | Local Runtime Provider pode integrar Ollama, LM Studio, llama.cpp, vLLM e runtimes compatíveis; catálogo reflete modelos, contexto e capacidades observadas. Modo offline só é oferecido quando dependências, modelo e transporte requeridos estão disponíveis localmente. | Testes com endpoints/runtimes simulados e sondagens locais; teste operacional identifica exatamente o runtime/modelo observado. |
| AF-GW-02.5 | Model Capability Registry unifica provider/modelo efetivamente observado, modalidade, versão, capacidade, limitação, disponibilidade, contexto, streaming, tools, cache, sessão e requisito de autenticação, reutilizando ACR e catálogo existente. Declaração não concede permissão de uso. | Testes de catálogo, proveniência, estado desconhecido e separação capability/authorization. |
| AF-GW-02.6 | Configuração global e CLI/TUI selecionam provider/modelo por orquestrador, executor, revisor, especialista, subagente e agente adversarial; modalidades podem coexistir no fluxo. Roteamento de executor é opt-in: modelo nativo CLI pode usar autenticação nativa observada; seleção cross-provider/modelo requer `authorized_alternatives` e inventário fresco. Decisão e assignment são persistidos no SharedContext/LiveEventBus do mesmo run. | Testes de round-trip, resolução, frescor, allowlist, native-default autenticado, persistência de contexto e bloqueio sem autorização; gates APL permanecem independentes. Runtime sintético valida decisão persistida e substituição de executor. |
| AF-GW-02.7 | Autenticação usa somente mecanismo oficialmente suportado por cada ferramenta/provider. O AgentFlow não extrai credenciais privadas, contorna login nem chama endpoints não autorizados; segredo nunca entra em config persistida, log, evento, recibo ou checkpoint. | Testes de redação/segurança e validação por documentação oficial da integração implementada. |
| AF-GW-02.8 | Falha de provider é classificada somente por evidência observada. Quota/rate limit explícito pode persistir cooldown no escopo de conta/provider conhecido; cooldown não autoriza outro provider. Reconsulta disponibilidade/inventário antes de despacho. Executor pós-spawn só pode ser substituído após reconciliação IFR/Git-Aware Review que prove ausência de efeito ou segurança da repetição; efeito desconhecido permanece sem redistribuição. | Testes determinísticos de limite simulado, escopo compartilhado, cooldown após reinício e fail-closed para efeito desconhecido. Falhas genéricas pós-spawn e reconciliação automática completa permanecem não implementadas. |
| AF-GW-02.9 | Transferência de orquestrador ocorre no mesmo request/run com binding alternativo previamente autorizado, policy persistida, decisão IFR segura, contexto referenciado/digested e fencing transacional de geração. Snapshot original de papéis é imutável e transferência é append-only. Intenção sem resultado impede transferência; tarefas executoras saudáveis continuam sob autorizações existentes. | Testes de quota simulada Codex→Antigravity, resultado/checkpoint preservado, ausência de redispatch, recuperação de journal e fencing; ADR 0031. Quotas reais não são consumidas. |

### Dependências, limites e sequência

AF-GW-02 depende de AF-GW-01, AF-PLT-03, AF-OBS-01/02 e AF-ACR-01/02. A
implementação avança por adapters e capacidades realmente disponíveis,
preservando seleção/fallback e autorização atuais. A primeira fatia em andamento
faz descoberta isolada por adapter, expõe inventário oficial `agy models` no ACR
e permite vincular um modelo observado a um papel existente. Inventários têm
cache process-local de 300 segundos, chaveado por adapter/executável/versão e
invalidável por adapter; versão, disponibilidade e autenticação são reconsultadas.
`codex login status` somente informa autenticação consultável; não prova
disponibilidade de inferência.
No ambiente de validação, `agy` 1.5.21 listou 21 modelos e concluiu uma inferência
headless em modo plan/sandbox; Codex 0.172.0 confirmou login mas não oferece
inventário de modelos por este adapter. OpenCode está ausente e permanece
indisponível sem impedir a descoberta das demais ferramentas.

O cache process-local de 300 segundos particiona inventários também por raízes
de perfil/configuração do usuário, além de adapter, executável e versão; sua
invalidação seletiva permanece disponível. OpenCode é sondado como indisponível
sem bloquear os demais. `model_routing` global é opt-in e classifica a tarefa
por papel, complexidade, risco, critérios e caminhos. Defaults nativos de CLIs
com versão disponível e autenticação observada são candidatos sem alegar uma
identidade de modelo específica. Seleção cross-provider/modelo exige autorização
configurada e inventário observado/fresco. Eventos persistem classificação,
digest de policy e decisão; SharedContext grava o assignment no mesmo run. O
snapshot separa `selection_authorized` de `execution_authorized=false`; novos
snapshots não aceitam `dispatch_allowed`. ACR/APL continuam decidindo efeitos.

O fallback do executor de tarefas permanece pré-spawn quando não há resultado
de reconciliação. Disponibilidade por provider e cooldown explícito de quota são
persistidos no LiveEventBus SQLite, compartilhando o escopo de quota por
provider quando a conta específica não é conhecida. Transferência de
orquestrador para chamada de inferência requer erro de quota Codex explicitamente
reconhecido, modo sem ferramentas, intent sem resultado, IFR `NO_EFFECT_PROVEN`,
alternativa na policy persistida e geração exclusiva. Transferências ficam como
eventos append-only no journal de papéis e o binding efetivo é recuperável no
mesmo ciclo. Não se repete tarefa concluída.

Permanecem pendentes reconciliação automatizada de efeitos desconhecidos,
failover de executor pós-spawn, cobertura de quota para todos adapters,
transferência com reidratação completa além do payload de decisão journalado,
API/local runtimes e roteamento OpenCode após instalação e probe. Inferência
real pelo Model Gateway foi comprovada para Codex e Antigravity pela evidência
vinculada acima; não prova execução autônoma com ferramentas. Nenhuma quota
real foi consumida. Ver checkpoint datado em
`docs/autonomous-platform-progress.md`.

Verificação focada adicional em 2026-11-30: `tests/test_focused_gateway_evidence.py`
exercita roundtrip da configuração global, montagem do provider na borda,
integração sintética runtime/request/correlação, negação de autorização e
propostas estruturadas de tool call. `tests/test_provider_call_limits.py`
prova uso de transporte falso, ausência de transporte sem credencial e redação
de segredo em erros. Os dois arquivos passaram com `py -3.13 -m pytest -q
tests/test_focused_gateway_evidence.py tests/test_provider_call_limits.py`
(9 passed). `OPENAI_API_KEY` estava ausente; nenhum provider real foi chamado.

Em 2026-12-01, a inferência real Antigravity disponível foi executada diretamente
pelo adapter CLI em modo plan/sandbox e concluiu com SUCCESS/usage. Isso não
comprova passagem pelo Model Gateway. Neste checkout não há configuração
`[inference_gateway]` nem variável `OPENAI_API_KEY` neste processo; nenhum
endpoint/segredo foi buscado em outros escopos e não houve chamada Gateway real.
Esse critério permanece pendente de endpoint/credencial explicitamente
configurados. Não se substituiu por API paga nem se alegou que CLI de agente seja
inferência Gateway.

### Checkpoint de resultados medidos — 2026-11-30

Estado AF-GW-01: `VERIFIED localmente` para a implementação sintética nos
limites descritos acima. Os testes funcionais desta tarefa verificam que o run
documental `apl-run-090df61f44284f29975bddb8abdc73b0` continua registrado como
bloqueado, sem retomada/retry/reconstrução, e que este checkpoint contém os
resultados medidos. Gate focado: `py -3.13 -m pytest -q
tests/test_blocked_run_preserved.py tests/test_checkpoint_measured_results.py`
— 2 passed in 0,15 s (tempo externo medido 0,89 s; exit code 0).
Primeira execução: 2
falharam porque ainda faltavam esta seção e a referência dos testes no índice;
após registrá-los, o gate foi repetido.

Resultados acumulados da implementação, sem substituir recibos anteriores:
`tests/test_gateway_specification.py` 2 passed; provider e especificação
11 passed em 0,81 s (`model-gateway-provider-focused-2026-11-30.log`);
config/runtime/autorização e limites 9 passed (`test_focused_gateway_evidence.py`
e `test_provider_call_limits.py`); fatia de integração 21 passed em quatro
arquivos, além de `agentflow check --profile quick` aprovado com 10 testes
arquiteturais. O uso informado na implementação foi 1.267.089 tokens de entrada
(1.208.448 em cache), 9.982 de saída e 0 reasoning; custo do provider não
informado. Este total não é telemetria medida por esta execução local.

O run documental inicial permanece preservado e bloqueado. Seu executor terminou
com estado `unknown` após 1052,32 s; falhas parciais relatadas não tinham lista
final, saída de pytest nem exit code, logo seguem sem classificação. Runs de
continuidade posteriores também preservam os resultados nos recibos próprios;
incluem um run bloqueado por caminho de teste planejado incorreto, seguido de
execução sintética direta aprovada, e uma tentativa de integração de run que
terminou `orchestrator_blocked_plan` (código 2). Esses resultados não foram
apagados nem reinterpretados. `OPENAI_API_KEY` estava ausente; não houve chamada
real a provider. As evidências funcionais são testes sintéticos locais e não
homologam endpoint, disponibilidade, credencial, qualidade ou comportamento
interno do provider. Executor Nativo independente de CLI e tokenizador PT-BR
continuam adiados.

Run bloqueado preservado: `apl-run-090df61f44284f29975bddb8abdc73b0` foi
consultado apenas em registros existentes; não foi retomado, repetido ou
reconstruído durante esta tarefa.

Limitações: os recibos não informam uso de tokens desta tarefa documental nem
tempo final da suíte completa anterior; por isso nenhum desses valores foi
estimado. O tempo medido do gate focado final consta no checkpoint canônico.

## Limitações de descoberta e transferência automática (2026-12-01)

- `antigravity` (`agy.exe` 1.5.21) não possui subcomando `auth` ou `status` (`agy --help`); permanece com `authentication="unknown"` (`inference_ready=False`).
- `codex` (0.172.0) possui `model_listing="unsupported"`, não expondo par `(provider, model)` observado para `transfer_on_quota`.
- Sem sinal verificável de quota/rate-limit no adapter `antigravity` até o momento.
- Evidência operacional registrada em `docs/evidence/mp-continuity-dogfood-2026-12-01.md`. `AF-GW-02` permanece `IN_PROGRESS`.
