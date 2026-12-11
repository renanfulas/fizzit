<!--
ARQUIVO: plano preparatório da F1 (construção e observação do copiloto), no formato C.O.R.D.A.

TIPO DE DOCUMENTO:
- decomposição proposta de trabalho futuro, dependências, aceites e gates da F1
- não é cartão de tarefa, não autoriza implementação e não substitui o issue de sincronia

AUTORIDADE:
- detalha a divisão por fase e os critérios do piloto para a F1, sem substituí-los
- subordinado a docs/decisoes.md, docs/arquitetura/README.md e docs/plano.md

DOCUMENTOS PAIS:
- [divisao-por-fase.md](divisao-por-fase.md)
- [criterios-piloto.md](criterios-piloto.md)
- [protocolo.md](protocolo.md)
- [../plano.md](../plano.md)
- [../MAPA.md](../MAPA.md)

QUANDO USAR:
- para preparar cartões e issues de F1 depois de liberadas as dependências
- para não misturar construção da F1a com observação da F1b

STATUS:
- proposta de planejamento, sem ID de tarefa e sem pacote executável
- conferida contra main em 2026-12-11, commit 2f7b32d
-->

# C.O.R.D.A. · F1 — copiloto

## C · Contexto

A F1 tem duas etapas distintas: construir e estabilizar o copiloto (F1a), depois observá-lo em uso
supervisionado (F1b). O roadmap prevê a F1a depois da F0 e pelo menos 14 dias de observação na F1b.
O calendário é referência; aprovação depende de evidência, amostra representativa, qualidade e
limites econômicos registrados antes da observação.

Na `main` consultada para esta proposta, F1 ainda não está liberada: o issue de sincronia [#16](https://github.com/renanfulas/fizzit/issues/16)
mantém gates da F0 em aberto, e `contracts/` ainda não publica `Catalog` nem `Availability`. Portanto
este documento organiza trabalho futuro, mas não cria cartões executáveis nem permite iniciar código.

Há divergência de status nas fontes: a seção de estado Claude da divisão por fase ainda descreve
C0.4d/C0.6 como aguardando merge; o corpo vigente do issue #16 registra ambas integradas, com
ressalvas e gates antes da ligação no `bootstrap/`. O registro canônico
[`estado-tarefas.yaml`](estado-tarefas.yaml) marca C0.4d concluída, mas ainda não registra C0.6.
Cabe ao integrador reconciliar esses registros com as evidências; este plano não declara a F0
concluída nem trata integração de código como liberação operacional.

## O · Objetivo

Ao fim da F1a, disponibilizar um copiloto supervisionado que propõe IDs e intenções a partir de
catálogo e disponibilidade publicados, sem inventar preço, horário, estoque, prazo ou política. O
servidor e o kernel continuam responsáveis por compor informação comercial, validar a proposta e
decidir qualquer ação.

Na F1, as sugestões ficam em **nota privada no inbox**, para revisão do atendente, conforme a
divisão por fase. O atendente decide o que enviar ao consumidor. O copiloto não envia respostas
automaticamente nem antecipa o fluxo de pedido/Pix da F2. Publicar a nota é efeito externo pela outbox,
fora das tools do modelo, e depende de contrato que expresse a saída privada: o
[`ChannelTransport` v1](../../contracts/canal.py) atual só descreve envio ao contato e não oferece
essa operação. A nota não confirma pedido nem autoriza ação comercial: essa autorização continua
dependente da confirmação da revisão vigente no kernel.

Ao fim da F1b, registrar se a versão observada atende aos critérios de qualidade e valor definidos
antes do início, com amostra representativa, baseline comparável, custos e responsáveis. Uma janela
de 14 dias sem amostra suficiente não aprova o gate.

## R · Riscos e dependências

1. **Contrato ausente ou instável.** Sync e pack não podem inventar modelos de domínio. A equipe
   Claude publica `Catalog`, `Availability` e as portas necessárias; a equipe Codex só começa os
   consumidores depois de contrato versionado, exemplo, fake, testes de contrato e changelog em
   `main`.
2. **F0 incompleta.** Todo item que dependa de gate operacional, sandbox, isolamento, autorização ou
   observabilidade permanece bloqueado até a evidência e o registro no issue #16.
3. **Preço ou política gerados pelo modelo.** O modelo só devolve IDs e intenções. Texto e valores
   exibidos vêm do servidor após consulta e validação; proposta inválida ou desatualizada não produz
   efeito.
4. **Publicação parcial do catálogo.** Uma carga inválida não substitui a versão publicada. A
   publicação precisa ser atômica e registrar versão/origem suficientes para revalidar consultas.
5. **Medição enviesada ou insuficiente.** Unidade de comparação, holdout, baseline, amostra mínima,
   responsáveis e limites econômicos ficam registrados antes de começar a F1b. Nenhum número é
   inventado para completar o plano.
6. **Dado pessoal em prompts, evals ou métricas.** Casos e fixtures são fictícios; eventos e traces
   seguem classes de dados e regras de privacidade. Conteúdo de conversa não é coletado por padrão.
7. **Expansão de escopo.** API genérica, canais adicionais, pagamento, despacho, aprendizado e pack
   clínica não são requisitos de aceite da F1.
8. **Saída privada sem contrato.** O ensaio local de nota com `private=true` no
   [spike Chatwoot](../spikes/chatwoot.md) não publica uma porta nem comprova isolamento no piloto.
   Claude deve definir o contrato e o tratamento
   das sugestões sob controle humano, conforme as ADR-54 e ADR-58; Codex implementa o adaptador após
   a publicação. Não presumir suporte no `ChannelTransport` v1, recriar `HumanInbox` (ADR-96) ou
   classificar a sugestão como transacional para contornar handoff. Compatibilidade não resolvida
   bloqueia a integração das notas e a observação, sem exceção decidida por este plano.

## D · Direção

### Limites de arquitetura

- O agente recebe Protocols de consulta injetados; não importa conectores, packs ou fachadas que
  escrevam. Chamadas de modelo ficam fora das transações; a aplicação revalida versões e estado.
- O pack declara capacidades e schemas; não identifica tenant nem contém `if tenant`.
- O conector de planilha lê e valida a entrada pelo contrato; não conhece o pack nem grava no core.
  A publicação do catálogo é responsabilidade do core, ligado ao conector pelo `bootstrap/`.
  Preço e estoque da mesma carga são gravados na mesma transação, conforme as ADR-64 e ADR-80.
- A confirmação continua no kernel e segue as ADRs vigentes. Nenhuma tool do modelo tem efeito.
- Toda alteração de comportamento recebe caso de eval; todo código novo tem testes e documentação
  no mesmo PR.

### Ordem proposta

1. Fechar os gates da F0 em `main` e registrar evidências e commit de liberação no issue #16.
2. Depois de aprovada a decomposição, preparar os cartões produtores dos contratos e das decisões
   da F1. Cada produtor só executa com suas próprias dependências e contexto liberados (ADR-93).
3. A equipe Claude publica e submete à revisão cruzada `Catalog`/`Availability` e as portas da F1,
   incluindo a saída privada e a definição do catálogo concreto de tools, ainda aberto na seção 7 do guia.
4. Preparar os cartões consumidores com IDs, donos, aceites e dependências do produtor declaradas.
   Só executar cada consumidor após a publicação das suas dependências e geração completa do contexto;
   trabalho independente pode seguir em paralelo conforme pastas e dependências, não só por equipe.
5. Integrar catálogo, agente, contexto e notas privadas do copiloto; estabilizar e versionar a candidata.
6. Registrar protocolo, baseline, limites e responsáveis da F1b antes de liberar a observação.
7. Iniciar os 14 dias supervisionados depois da versão estável; estender se a amostra for insuficiente.
8. Fechar o gate com evidências, custos, pendências e decisão explícita no issue de sincronia.

### Fora de execução neste plano

- Não criar IDs de tarefa ou issues antes de dividir e aprovar os cartões.
- Não implementar o contrato, agente, pack, sync ou métricas por este documento.
- Não abrir tráfego de cliente nem habilitar efeitos reais.
- Não iniciar F2–F6 nem criar decisões de arquitetura antecipadas sem bloqueio ou evidência nova.

## A · Ações propostas para a F1a

Os nomes abaixo são pacotes de planejamento, não IDs de cartão. Após aprovação futura, cada pacote
poderá ser detalhado em cartões. Publicar contratos também exige cartão produtor e contexto liberado;
os consumidores aguardam essa publicação. Criar cartão não libera execução: cada tarefa exige suas
dependências publicadas e o pacote `contexto.py <ID>` completo e sem bloqueio. Nada disso é criado aqui.

| Pacote proposto | Dono primário | Dependências de liberação | Aceite proposto |
| --- | --- | --- | --- |
| Contratos de catálogo, disponibilidade, proposta e saída privada | Claude · contratos/core | Gates aplicáveis da F0 e decisões vigentes; revisão cruzada Codex | Protocols/modelos versionados, exemplos e fakes; escopo por conta/loja e visibilidade privada explícitos; tratamento de sugestão sob controle humano compatível com ADR-54 e ADR-58; changelog e casos de contrato publicados antes dos consumidores; formato da porta privada definido pelo produtor, sem presumir suporte no v1 |
| Catálogo e publicação de dado operacional | Claude · core/bootstrap | `Catalog`/`Availability` e portas publicadas; cartão/contexto completos | Publicação atômica de preço e estoque pelo core; lote inválido preserva a versão anterior; schema, versão, autor, auditoria e volta conforme as ADR-64 e ADR-80 |
| Pack restaurante v0 | Codex · packs | Contratos publicados; cartão/contexto completos | Schemas e capacidades sem regra de tenant; intenções referenciam IDs válidos; preço, horário, política e disponibilidade nunca são fonte do modelo |
| Importação e sync de catálogo por planilha | Codex · conectores | Contrato `Catalog` e porta de carga publicados; origem/formato acordados; publicação pelo core antes do ensaio integrado; cartão/contexto completos | Linhas e arquivo validados e entregues pelo contrato, sem importar core/pack; integração demonstra preservação da versão anterior em lote inválido; sem rede nos testes de contrato |
| Adaptador de saída privada no inbox | Codex · conector Chatwoot; Claude · ligação no core/bootstrap | Contrato de saída privada e controle humano resolvidos; cartão/contexto completos por dono | Nota visível só a atendente autorizado da conta/loja; nunca enviada ao consumidor nem exposta a outro tenant; holdout sem sugestão; casos de contrato sem rede e ensaio de visibilidade no piloto; chave estável e reconciliação antes de repetir após timeout |
| Evals do copiloto e do pack | Claude · `evals/core/`; Codex · `evals/packs/` | Comportamento e schemas definidos; dados fictícios; cartão/contexto completos de cada dono | Casos para pedido ambíguo, item inexistente/esgotado, dado ausente, tentativa de inventar preço/prazo/política, instrução maliciosa e handoff; falha bloqueia a liberação |
| Agente, contexto, tools e aplicação da proposta | Claude · core/bootstrap | Contratos e catálogo concreto de tools publicados; F0 e ADR-86, ADR-88 e ADR-89 satisfeitas | Nota privada para revisão humana, sem envio automático ao consumidor; tools tipadas, limitadas e somente leitura; modelo fora das transações; IDs, versões e autorização revalidados; proposta inválida/obsoleta não grava operação; falha/teto leva ao modo sem LLM ou handoff |
| Configuração, transcrição e auditoria do copiloto | Claude · core/bootstrap | Entregas da F1a na divisão por fase; capacidades de mídia e classes de dados; cartão/contexto completos | Comportamento versionado com evals, simulação e volta (ADR-22, ADR-64); compromissos só de dados/textos aprovados (ADR-24); transcrição como entrada não confiável, com alternativa em falha; modelo em versão datada (ADR-27); transcrição e registro de decisão cifrados por conta e com retenção (ADR-34) |
| Instrumentação mínima para observação | Claude e Codex, cada qual em suas pastas | Critérios e classes de dado vigentes; configuração da telemetria técnica definida; cartão/contexto completos | Versão do agente/prompt/catalog identificável; contagens e tempos definidos; sem conteúdo pessoal ou texto livre em métricas por padrão; Langfuse permanece adiado e desligado até decisão conforme a ADR-94 |

### Gate de saída da F1a

- Evals aprovadas sem preço ou política inventados e sem violação dos critérios bloqueadores.
- Catálogo carregado, validado e publicado com preservação da versão anterior diante de falha.
- Revisão humana e execução seguem o kernel; nenhuma ação externa sai do modelo.
- Copiloto demonstrado em nota privada, sem resposta automática ao consumidor; catálogo, configuração,
  transcrição e auditoria cobertos pelos aceites da F1a da divisão por fase.
- Contrato/adaptador de saída privada publicados e integrados; ensaios comprovam visibilidade,
  isolamento, ausência de sugestão no holdout e respeito ao controle humano, sem contornar a ADR-58.
- Versão, prompt, modelo datado e catálogo identificados para reproduzir a avaliação.
- Observabilidade necessária à F1b validada, orçamento e protocolo preparados e versão declarada
  estável para uso supervisionado.
- Documentação viva e passagem de trabalho atualizadas; revisões e CI exigidos pelas regras do repo
  aprovados.

## A · Protocolo proposto para a F1b

### Antes do início

Registrar no issue de sincronia e na instalação do piloto, sem publicar dados privados:

- versão do sistema, configuração, prompt, modelo datado, pack e catálogo;
- responsável por operação, coleta, revisão e decisão do gate;
- protocolo de medição da baseline no próprio inbox e unidade de comparação: fração de holdout
  definida antes da observação e sorteada por conversa, sem sugestão. Se o volume não permitir, os primeiros
  dias da F1b rodam no inbox sem sugestões, com composição registrada, antes de ligar o copiloto
  (ADR-76). Atendimento anterior ao Fizzit não serve de baseline;
- definições de elegibilidade, aproveitamento correto, intervenção/handoff, abandono, conclusão,
  tempo poupado e custo, com denominadores explícitos;
- amostra mínima, ganho de tempo esperado, limite de intervenção, limites de qualidade e custo,
  método de cálculo e regra para estender a janela;
- política de acesso, retenção e agregação dos dados medidos.

Os valores de amostra, ganho esperado e limites econômicos dependem do perfil e orçamento do piloto;
este plano não os fixa. Zero violação de preço, política, autorização ou confirmação permanece
obrigatório independentemente da amostra.

### Durante e ao encerrar

- Supervisionar o uso e registrar versão e mudanças materiais. Não misturar versões sem segmentação.
- Medir aproveitamento correto contra catálogo/política, tempo humano em casos comparáveis,
  intervenção, abandono/conclusão e custo técnico e humano.
- Usar as definições de `criterios-piloto.md`: aproveitamento correto é sugestões usadas e aprovadas
  na revisão dividido por sugestões elegíveis; custo por conversa/pedido inclui LLM, canal, inbox,
  infraestrutura e tempo humano alocado. Sem pedidos, custo por pedido é indisponível, não zero.
  Custo por loja inclui instalação amortizada, suporte e operação recorrente. Registrar volume,
  composição, motivos/tempo de intervenção e janela de atribuição dos fluxos existentes, sem exigir
  pedido/Pix da F2 para medir a F1.
- Revisar incidentes e falsos positivos; qualquer violação bloqueadora interrompe a liberação e
  retorna para correção e nova avaliação.
- Ao completar a janela mínima, verificar representatividade. Se insuficiente, estender a janela;
  não completar lacunas com estimativas.
- Registrar evidências agregadas, limitações, decisão (passa, corrige e repete, ou não avança),
  responsável e próximas ações. O gate só passa quando critérios e amostra forem atendidos.

## Como transformar esta proposta em execução

1. A pessoa que orienta e os donos de fase aprovam ou ajustam esta decomposição.
2. O integrador reconcilia os registros de estado e registra no issue #16 o gate da F0 em `main`,
   com riscos, evidências, dependências e commit de partida para a F1 (protocolo, seção 5).
3. Só depois são criados os cartões/issues produtores de contratos/decisões da F1, com contexto
   completo antes de executar. A equipe Claude publica os contratos e decisões necessários.
4. Detalham-se os consumidores em issues e cartões com IDs reais, dono, escopo de pasta, ADRs,
   aceites, testes, `pare_se` e dependências do produtor declaradas, preservando o ownership.
5. Cada execução exige `python scripts/contexto.py <ID>` completo e sem bloqueio; aprovação desta
   proposta ou validação estrutural do cartão não substitui o gate nem o contexto.
6. Ao concluir a F1a, registrar a versão estável e preencher o protocolo da F1b antes de começar a
   janela de observação.
