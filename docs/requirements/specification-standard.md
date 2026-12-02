# Padrão de qualidade para especificações

Este documento é a diretriz canônica e o template reutilizável para requisitos
de produto no AgentFlow. O [índice de requisitos](index.md) localiza cada
especificação e mantém IDs/estado; ADRs guardam decisões; o plano mestre resume
objetivo e ordem; checkpoints guardam evidências datadas. Este padrão não cria
uma nova fila, ferramenta, pipeline ou fonte concorrente.

## Princípios

1. **Autossuficiência:** um agente competente sem acesso à conversa original
   deve compreender objetivo, fronteiras, regras, dependências, fluxo e aceite
   usando a especificação e suas referências.
2. **Intenção preservada:** não omitir exceções, restrições, preferências,
   aprovações ou comportamentos aprovados ao resumir/reorganizar.
3. **Proveniência explícita:** distinguir requisito aprovado, decisão ADR,
   comportamento observado, recomendação, hipótese, proposta pendente e
   limitação. Código observado não vira requisito automaticamente.
4. **Verificabilidade:** cada comportamento relevante aponta para critérios de
   aceitação e cenários de teste; evidências citam artefatos acessíveis.
5. **Fronteiras claras:** documentar responsabilidades, autoridade, contratos,
   dependências obrigatórias/opcionais e o que fica fora do escopo.
6. **Precisão adaptativa:** profundidade acompanha complexidade, criticidade,
   impacto, risco, dependências e manutenção. Seção irrelevante pode ser omitida
   com justificativa curta; não preencher formulário por volume.
7. **Sem invenção:** lacuna histórica ou técnica não resolvida é registrada como
   pendente, sem completar por inferência. Sugestões não se tornam decisões sem
   aprovação.
8. **Contexto seletivo:** especificações retêm o conhecimento completo, mas
   tarefas consultam o índice, documento afetado e referências necessárias;
   economia de contexto não justifica perda semântica.

## Revisão qualitativa

Antes de considerar uma especificação pronta para orientar implementação,
verifique e corrija o que for possível a partir de evidências:

- **Clareza e precisão:** termos, atores, condições, estados e resultados são
  compreensíveis e não permitem leituras funcionalmente incompatíveis?
- **Completude proporcional:** faltam pré/pós-condições, fluxos alternativos,
  exceções, limites, restrições ou responsabilidade de algum componente?
- **Consistência e viabilidade:** há conflito com outro requisito, ADR, contrato
  público, arquitetura vigente ou limitação comprovada?
- **Verificabilidade:** aceite define observações objetivas; teste não é descrito
  como evidência já executada?
- **Rastreabilidade:** IDs estáveis ligam requisitos a ADRs, módulos, testes,
  dependências e evidências disponíveis?
- **Autossuficiência:** o agente consegue trabalhar sem informação essencial da
  conversa? Referências existem e apontam ao trecho/fonte canônica?
- **Preservação:** nenhuma intenção aprovada foi removida, enfraquecida ou
  convertida em recomendação sem registro?

Essa é uma disciplina editorial dos agentes, não um novo gate ou validador
automatizado.

## Template adaptativo

Copie somente os títulos relevantes. Mantenha IDs existentes; crie IDs estáveis
apenas para requisitos/aceites que necessitem rastreabilidade.

```markdown
# Especificação: <nome>

## Identificação e estado
- ID(s): <IDs do índice>
- Versão/revisão: <se houver contrato versionado>
- Estado: PLANNED | IN_PROGRESS | IMPLEMENTED | VERIFIED | BLOCKED
- Fontes/decisões: <requisitos aprovados, ADRs e referências>

## Objetivo e justificativa
<Problema, usuários/componentes afetados, resultado e razão. Distinguir fato
comprovado de motivação declarada.>

## Princípios e fronteiras
<Responsabilidades; incluído/excluído; autoridade e invariantes; dependências
obrigatórias/opcionais. Referenciar arquitetura existente, não redesenhá-la.>

## Requisitos funcionais
### RF-<ID> — <verbo + resultado>
**Quando/condições:** ...
**Responsável:** ...
**Comportamento e resultado observável:** ...
**Restrições/negações:** ...
**Exceções/recuperação:** ...
**Aceite:** ...
**Teste/evidência:** <planejado ou executado; citar caminho>

## Qualidades e restrições
<Segurança, compatibilidade, desempenho, confiabilidade, privacidade, custos,
limites de recursos; somente quando houver requisito/fundamento.>

## Componentes, fluxo e contratos
<Sequência de ponta a ponta, decisões/estados, APIs/eventos/dados, invariantes,
pré/pós-condições, proprietário de cada operação. Use diagrama se reduzir
ambiguidade; não repetir especificações adjacentes.>

## Configuração, persistência e observabilidade
<Defaults/limites existentes ou aprovados; dados retidos, checkpoint/retomada;
eventos/métricas necessários e fonte verificável. Omitir se irrelevante.>

## Cenários de uso e teste
<Caminho normal, limites, falhas, cancelamento/reinício, autorização negada,
compatibilidade e regressão relevante. Declarar quais são sintéticos.>

## Critérios de aceitação
- [ ] <Condição observável ligada a RF/ADR.>

## Implementação e dependências
<Só para itens planejados/em andamento: fatias incrementais, componentes
reaproveitados, ordem e dependências. Não criar roadmap paralelo.>

## Limitações, hipóteses e decisões pendentes
<Fato não comprovado, fonte ausente, risco, hipótese ou proposta identificados
como tais; responsável/condição para resolução se conhecido.>

## Mapa de evidências
| Requisito/aceite | Código | Teste | Evidência/resultado | Estado |
| ... | ... | ... | ... | ... |
```

### Orientação de preenchimento

- **Identificação:** usar IDs do índice; o estado canônico permanece no índice,
  não copiar uma segunda tabela de status independente para este documento.
- **Objetivo/justificativa:** descrever necessidade e resultado sem inserir
  implementação suposta.
- **Requisitos:** usar termos normativos de forma consistente. Cada requisito
  explica quando se aplica, quem age, resultado e restrições; decompor quando
  critérios diferentes exigem resultados independentes.
- **Arquitetura/fluxo/contratos:** registrar apenas contratos atuais ou
  aprovados. Marcar proposta futura como proposta, sem apresentá-la como API
  existente.
- **Falhas/segurança:** explicitar o que é seguro repetir, negar, preservar ou
  retomar. Não alegar isolamento que configuração/prompt não imponha efetivamente.
- **Métricas/otimização:** nomear fonte, unidade, janela e distinção entre medido,
  estimado e desconhecido; omitir indicadores sem fundamento.
- **Testes/aceite:** escrever cenários esperados. Um teste planejado não é
  evidência de execução; teste simulado não homologa provider real.
- **Implementação:** apontar reuso e ordem; não duplicar o plano mestre/backlog.
- **Referências:** preferir links relativos verificáveis e trechos/IDs. Não
  carregar a especificação inteira em tarefas simples.

## Aplicação pelos fluxos existentes

Esta diretriz é consultada sob demanda, não anexada a toda execução. Agentes que
trabalham no repositório AgentFlow devem seguir o `AGENTS.md`; quando a tarefa
envolver requisitos, planejamento ou revisão documental, consultar o
[índice](index.md) e apenas as especificações/ADRs relacionadas. O agente que
planeja deve incluir a atualização ou criação da especificação como entrega
explícita quando ela fizer parte do objetivo, com escopo, referências e critérios
de aceite nos campos de tarefa já existentes. Não reproduzir todos os detalhes
da especificação em `spec.toml`, `tasks.toml`, `TASKS.json` ou handoffs.

Workers recebem a instrução, o escopo, os critérios e o handoff das dependências
diretas; quem emite um handoff deve apontar documentos, IDs de requisito,
decisões e restrições relevantes. O agente destinatário verifica essas fontes
antes de implementar. Ao revisar uma especificação, usar a revisão existente se
ela fizer parte do fluxo e for adequada, avaliando clareza, completude
proporcional, precisão, consistência, intenção preservada, verificabilidade e
autossuficiência. Isso orienta o trabalho; não adiciona gate obrigatório nem
pressupõe que o runtime carregue documentos automaticamente.

Em projeto gerenciado, respeitar `AGENTS.md`, instruções, índice e convenções do
próprio projeto. Não impor a estrutura nem os documentos do AgentFlow. Aplicar
este padrão quando o usuário solicitar ou o projeto já o adotar, incluindo a
referência à diretriz na tarefa pertinente, sem ampliar o contexto de workers
sem relação com requisitos ou documentação. A descoberta de instruções depende
do executor e da superfície usados; uma referência em arquivo não prova que
todo provider a recebeu.

## Exemplo de requisito superficial e refinado

**Insuficiente:** “O sistema recupera tarefas interrompidas automaticamente.”
Não identifica qual interrupção, qual estado é autoridade, prevenção de duplicata,
tratamento de checkpoint, preservação de dados ou evidência de sucesso.

**Refinado (exemplo metodológico, não requisito novo):**

> **RF-EXEMPLO — recuperar execução incompleta com segurança.** Após reinício,
> o controlador consulta os estados persistidos para localizar tarefas não
> terminais. Antes de despachar, verifica se a tentativa/lease ativa ainda é
> válida; se for, não inicia uma duplicata. Se houver checkpoint íntegro,
> retoma segundo o contrato existente e preserva alterações do usuário. Se o
> checkpoint estiver ausente ou inconsistente, registra o impedimento e aplica
> apenas a recuperação já prevista; não presume conclusão nem repete efeito
> colateral de resultado desconhecido. **Aceite:** teste de reinício recupera
> tarefa incompleta; tentativa ativa não duplica; checkpoint inválido não é
> usado; alterações prévias permanecem; decisão de recovery tem evidência
> persistida. Este exemplo não acrescenta requisito funcional ao AgentFlow.

## Lacunas conhecidas na documentação do produto

- O arquivo EGM integral originalmente referido não foi encontrado no checkout
  nem no histórico inspecionado. `egm.md` identifica sua matriz/roadmap como
  provisórios; não afirmar recuperação do conteúdo ausente.
- Conversas históricas completas não estão armazenadas no repositório. Usar ADRs,
  planos arquivados, código/testes e solicitações disponíveis, atribuindo a cada
  fonte apenas o que ela comprova.
- Lacunas por subsistema, como escopo parcial do parser CCG, consultas ACR ainda
  pendentes e ASD não implementado, permanecem descritas nas especificações
  correspondentes e no índice.
