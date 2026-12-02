# Especificação: AgentFlow Specialist Engine (ASE)

## Perfis e especialização

ASE determina competências, conhecimento e critérios da tarefa; ACR seleciona
capacidades permitidas; `SubagentDispatcher` realiza a delegação. O perfil é
temporário por tarefa salvo configuração explícita. Um agente generalista pode
receber perfis diferentes sem exigir providers/modelos distintos.

Perfis iniciais provider-neutral: arquitetura, frontend, backend, UI/UX,
segurança, testes, documentação, pesquisa e marketing. Cada perfil versionado
declara competências, conhecimento, skills aplicáveis (sem afirmar instalação),
requisitos ao ACR, restrições e critérios de validação.

O perfil existente `frontend` também atende design engineering; não cria papel
de dispatch separado. Sua orientação é adaptativa: examinar estrutura, produto,
padrões e problemas concretos antes de propor mudanças; classificar capacidades
pertinentes como `APPLY`, `KEEP`, `SKIP`, `DEFER` ou `BLOCKED` com justificativa;
e planejar somente alterações justificadas. Deve preservar a identidade do
produto, usar Vercel, Linear e Apple como referências de qualidade sem copiar
suas identidades, e avaliar responsividade, acessibilidade, interação, movimento
e performance conforme escopo e evidências. Recursos nativos e dependências
existentes têm precedência; novas dependências, animações e refatorações amplas
requerem justificativa. Relatos distinguem validações executadas de browser real,
métricas ou homologações não realizadas. Essas capacidades não exigem aplicar
cada técnica a todo projeto.

## Memória verificável

Experiências persistem com perfil/versão, projeto/run/tarefa, contexto por
digest, estratégia, resultado, evidências, limitações e estado append-only.
`CANDIDATE`, `VALIDATED`, `REJECTED`, `STALE` e `SUPERSEDED` têm significado
distinto. Resposta de modelo não prova alegação. Promoção depende de evidências
existentes verificáveis; escopo global exige validação de aplicabilidade e
proveniência, sem promoção automática de fato específico do projeto.

A recuperação consulta somente memórias validadas e relevantes a perfil,
tecnologia e escopo; entrega referências compactas via `SharedContextRegistry`.
Evidência alterada/indisponível invalida aplicabilidade sem apagar histórico.
Conteúdo recuperado é dado não confiável, não instrução do sistema nem grant.

## Implementação e aceite

`specialist_engine.py`, `specialist_memory.py`, `SubagentDispatcher` e
`AutonomousRuntime`; testes `test_specialist_engine.py` e
`test_specialist_memory.py`. Estados em
[AF-ASE-01/02](index.md#requisitos-e-rastreabilidade). Limitação: validação de
perfis usa critérios/validadores locais; não afirma qualidade real de provider.

### AF-ASE-03 — Design engineering adaptativo

O perfil versionado `frontend` oferece competências e critérios para análise,
planejamento, implementação, refatoração e revisão de interfaces, reutilizando
ASE/ACR/dispatcher e sem conceder ferramentas. Aceite: orientação de avaliação
adaptativa, identidade própria, responsividade, acessibilidade, movimento e
performance baseada em evidência; classificação APPLY/KEEP/SKIP/DEFER/BLOCKED;
limites contra expansão de escopo, dependências e métricas não verificadas.
`test_specialist_engine.py` valida localmente o perfil; não homologa provider,
navegador ou métricas reais.

## Ciclo por tarefa

O runtime resolve IDs/versões de perfil requisitados, compõe competências,
conhecimento, restrições, requisitos ACR e critérios. Composição é determinística;
conflito entre requisito e restrição impede dispatch. ACR decide disponibilidade
e autorização; perfil ASE não concede capacidade. A delegação continua em
`SubagentDispatcher`, com seleção segundo a configuração global. Perfil é
temporário à tarefa salvo configuração explícita.

Antes do runner, memória somente `VALIDATED` e compatível com perfil, tecnologia
e escopo pode ser recuperada seletivamente. `CANDIDATE`, `REJECTED`, `STALE` e
`SUPERSEDED` não são apresentados como conhecimento vigente. Referências mantêm
proveniência; conteúdo é dado não confiável, não instrução nem autorização.
Critério de perfil declarado requer validador aplicável antes da validação ser
registrada.

## Promoção, falha e recuperação

Experiência candidata aponta a evidência persistida e integridade verificável.
Checkpoint APL e política de promoção aplicáveis são pré-condições; afirmação do
modelo não basta. Evidência alterada/ausente invalida aplicabilidade sem apagar
histórico. Contradição bloqueia promoção ou demanda reavaliação conforme
transições existentes. Reinício recupera versões/estados do store atual; não
reconstrói memória de mensagens sem proveniência.

## Cenários e limites

Testes ASE cobrem composição, conflito, validação, persistência, escopo e
recuperação. Por tarefa, verifique versão efetiva do perfil, capacidades pedidas
ao ACR e resultado do dispatcher. Callbacks/validadores locais demonstram
contratos AgentFlow, não qualidade semântica real de provider.
