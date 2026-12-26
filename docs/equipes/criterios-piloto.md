# Critérios do piloto

Este documento transforma o planejamento da ADR-70 em aceites verificáveis. As metas abaixo são
**alvos iniciais de engenharia para os ensaios**, não resultados medidos, SLA ou promessa ao cliente.
O core já tem entrada, outbox e isolamento implementados, mas nenhum fluxo do piloto está ligado
nem ensaiado, e os conectores ainda serão implementados. Campo pendente não significa aprovação.

O integrador registra o perfil do piloto e o orçamento na C0.13, antes de provisionar. Confirma ou
ajusta as metas com justificativa versionada antes do tráfego real, preservando os critérios de
isolamento, confirmação e recuperação. Meta alterada exige novo ensaio; não é ajustada depois de uma
falha só para registrar o gate como aprovado. Evidências e dados reais ficam na instalação privada;
o repositório recebe somente resultados anonimizados e dados fictícios.

## Metas técnicas propostas

As medições usam relógio monotônico para duração e UTC para correlação. Registrar versão do código,
configuração, cenário, carga, janela, quantidade de observações e resultados por etapa. Timeout,
falha e resultado desconhecido são contabilizados separadamente e nunca removidos para melhorar p95.

| Indicador | Alvo inicial para o piloto | Como medir e aprovar | Estado |
| --- | --- | --- | --- |
| Latência do ingress | p95 de até 500 ms | Do recebimento completo no serviço até o ACK emitido após commit do envelope/tarefa, sob carga; download e LLM não entram no ingress | Não medido |
| Espera da fila interativa pronta | p95 de até 2 s | Do trabalho elegível após commit até início do processamento; agrupamento é medido separadamente e aparece na duração total | Não medido |
| Idade máxima de trabalho interativo pronto | Até 30 s durante o ensaio | Maior idade observada; agendamentos futuros e mídia ainda não pronta são categorias distintas, não exclusões silenciosas | Não medido |
| Resposta de texto | p95 de até 15 s | Da entrada até aceite do envio pelo provedor, incluindo fila, agrupamento, modelo, kernel e outbox; entrega/leitura são medidas à parte | Não medido |
| Mídia | Prazo de captura/transcrição e alternativa definidos antes de habilitar o tipo | Medir captura e transcrição separadas; arquivo expirado, download travado e quota esgotada têm estado, prazo e alternativa explícitos | Prazo pendente |
| RPO de recuperação | Até 5 min de perda no cenário de restore | Comparar último estado durável recuperável com o ponto do incidente; incluir bancos e diário externo; reconciliar efeitos externos mesmo se estiverem fora desse intervalo | Pendente: não medido, aguarda a instância da ADR-101 |
| RTO de recuperação | Até 60 min no cenário ensaiado | Da declaração do incidente até operação segura após restore, chaves/mídia, exclusões e reconciliação aplicáveis; subir o processo sozinho não encerra o relógio | Pendente: não medido, aguarda a instância da ADR-101 |
| Carga de uma loja | 2 vezes o pico estimado ou observado, por 30 min | Perfil declara mensagens/minuto, conversas simultâneas, rajadas, mídia e reentregas; cumprir metas anteriores, isolamento e recuperação sem fila crescente | Perfil pendente |
| Integridade | Zero violações dos seis critérios bloqueadores | Injetar duplicidade, concorrência, crash, atraso e cancelamento; falhas deixam resposta ou exceção alertada e recuperável | Não ensaiado |

**Recuperação (C0.8, parcial).** O RPO e o RTO acima estão **pendentes: não medidos**, e assim
ficam até o ensaio de restore na instância gerenciada da ADR-101, que ainda não foi provisionada
(depende de conta, crédito e orçamento da pessoa que orienta o projeto). Um ensaio em Docker local
não substitui essa medição e não aprova nada. O que já existe é o comportamento do código depois de
um restore, provado por testes que simulam o estado pós-restore (efeitos suspensos, outbox
desconhecida até reconciliar e diário de exclusões reaplicado antes de liberar) e o runbook em
[`deploy/restauracao/`](../../deploy/restauracao/README.md); nenhum dos dois mede tempo nem perda.

As hipóteses do ensaio de RPO/RTO declaram dependências disponíveis e indisponíveis. Uma queda do
provedor externo não autoriza presumir um pagamento, reenviar efeito desconhecido ou liberar conta
sem reconciliação. Se o alvo não for alcançado, corrigir a solução ou revisar a meta e seus impactos
antes da operação real, mantendo a fase bloqueada até novo ensaio.

## Perfil, limites e orçamento que precisam ser preenchidos

| Campo obrigatório | Fonte e momento | Estado atual |
| --- | --- | --- |
| Pico em mensagens/minuto e conversas simultâneas por loja | Estimativa da operação antes do ensaio; substituir por pico observado quando disponível | Pendente |
| Composição da carga, rajadas, mídia e repetição de webhook | Perfil sintético representativo, registrado antes do teste de carga | Pendente |
| Prazo de aceite da loja, validade comercial/reserva e validade suportada pelo Pix | Política publicada da loja e capacidade verificada no provedor, antes da F2 real | Pendente |
| Prazo de captura/transcrição e de alternativa para mensagem crítica | Capacidades do canal e operação, antes de habilitar cada tipo | Pendente |
| Cotas antes do tenant | Tamanho, taxa por origem/célula, backlog de quarentena, retenção e alerta agregado na F0 (ADR-71) | Pendente |
| Orçamento mensal da instalação e limite incremental por loja | Inclui banco, réplica, inbox, objetos, cofre, monitoramento, canal e modelo; registrado antes de provisionar | Pendente |
| Custo humano | Tempo de implantação, manutenção, suporte e intervenção por loja; valor de hora e amortização registrados na instalação privada | Pendente |
| Limites econômicos | Custo máximo por conversa e pedido e limite de horas de suporte; definidos antes de observar o resultado | Pendente |
| Baseline e amostra do copiloto | Fração de holdout sorteada por conversa (ou dias iniciais sem sugestão, se o volume não permitir), unidade de comparação, mínimo de observações e critérios de qualidade, antes da F1b (ADR-76) | Pendente |
| Janela de operação estável | Ciclo representativo, com período de pico e responsáveis definidos antes do piloto | Pendente |

Não iniciar Pix real com perfil, metas, responsáveis ou orçamento pendentes. Custos e volumes reais
não são inventados para completar esta tabela: devem ser registrados com a operação e medidos no
ambiente. A pendência é explícita para impedir que a ausência de dado vire um aceite implícito.

## Topologia e recuperação dos bancos

A C0.13 compara pelo menos estas opções, mantendo a separação lógica do core, controle e Chatwoot:

| Opção | Registrar na decisão |
| --- | --- |
| Três bancos lógicos num serviço gerenciado | Papéis/credenciais distintos, limite e pools de conexão, CPU/IO compartilhados, PITR disponível por serviço/banco e impacto comum de falha |
| Instalações gerenciadas separadas | Custo adicional, conexões, manutenção, restauração, autonomia de falha e benefício para a carga/contrato do piloto |

Para cada opção, registrar custo mensal nas condições efetivamente cotadas, região, armazenamento,
backup, retenção, mecanismo de recuperação e teste de isolamento. Distinguir réplica de leitura de
redundância com failover para alta disponibilidade; uma não prova automaticamente a outra. Não há
exigência de três clusters só porque existem três bancos lógicos. Escolher a menor topologia que
atenda aos limites registrados e à ADR-65, sem inventar fornecedor, preço ou recuperação já comprovada.

## Fluxo pago e ensaios obrigatórios

O fluxo inicial é: confirmação do cliente da revisão vigente → reserva limitada → aceite da loja
da mesma revisão → emissão do Pix → pagamento consultado e validado → notificação com `Iniciar
preparo` → ação autenticada e validada no estado atual → preparo (ADR-67, ADR-90).
Os prazos vêm de dados publicados; o modelo não os escreve. Aceite tardio não revive uma solicitação
expirada. Rejeição ou silêncio encerram sem emitir cobrança e liberam a reserva conforme seu estado.
Aviso antigo, mesmo não duplicado, nunca autoriza preparo sozinho. A equipe segue o procedimento de
iniciar no servidor; a interface apresenta recibo e estado atual.

Antes do primeiro Pix real, registrar evidência sandbox dos seguintes casos:

- Cliente confirma duas vezes; outra conversa edita enquanto há confirmação ou aceite antigo.
- A loja rejeita, fica sem resposta ou responde depois do prazo: não há cobrança nova nem preparo.
- Cobrança ainda aguarda admissão na fila e o pedido é cancelado: as precondições de domínio impedem
  início do efeito. Estorno/cancelamento válidos usam suas próprias condições; efeito submetido
  permanece em reconciliação/compensação, nunca vira "não aconteceu" só porque o pedido mudou.
- Catálogo altera preço, item esgota, loja pausa ou fecha: o preço congelado é preservado somente
  até sua validade, enquanto disponibilidade, reserva, autorização e bloqueios atuais são revalidados.
  Editar cria revisão recalculada pelo catálogo atual completo, mostra diferenças e exige confirmação
  e aceite novos; o cliente não recebe uma mistura silenciosa de versões.
- A loja aceita e o cliente não paga: a loja recebe "expirada, não prepare", a reserva é liberada e o
  cliente é avisado; aceite e aviso de pagamento não substituem a ação autenticada de início (ADR-90).
- Aviso de pagamento atrasado chega depois do cancelamento; iniciar preparo é recusado por estado
  ou versão incompatível. Iniciar e cancelar concorrem sobre a mesma versão: só uma transição vence,
  e cancelamento de pedido já em preparo usa seu fluxo próprio.
- Clique repetido em iniciar preparo não repete a transição. A resposta traz recibo histórico e
  estado atual; um recibo antigo não é exibido como autorização vigente para pedido cancelado.
- Comando no número compartilhado do operador verifica referência assinada de conta/loja/pedido,
  revisão, ação, validade e identidade antes de resolver a conta. Sob `SET LOCAL`, crachá e escopo
  atuais autorizam a operação. Uma pessoa em duas lojas não muda a conta por texto ambíguo;
  referência alterada, expirada ou destinada a outra identidade é rejeitada (ADR-91).
- Aviso à equipe não contém telefone, endereço nem texto livre do cliente. Link de detalhe exige
  sessão da identidade destinatária e crachá/escopo revalidados antes do consumo e da exibição;
  encaminhamento, revogação e outra loja não revelam dados. GET de prévia não consome, POST
  autenticado consome uma vez; expiração, auditoria e `no-store` são verificadas, sem promessa de
  impedir cópia ou captura pelo usuário autorizado (ADR-74, ADR-92).
- Pagamento ocorre no limite ou é descoberto após cancelamento/liberação: não libera preparo de
  pedido encerrado; gera exceção e devolução com teto, ator e prazo conforme política publicada.
- Crash antes/depois de chamada externa, resposta perdida, webhook repetido e evento fora de ordem.
- Aviso de pagamento que nunca chega: a consulta agendada acha o pagamento e o pedido segue.
- Pago e ninguém inicia, pagamento em disputa e devolução recusada depois de aceita: cada um alerta uma
  pessoa no prazo, e o cliente sabe o que está acontecendo.
- Ataque à página de pagamento (ADR-136), por quem não a construiu: adivinhar, alterar, encaminhar e
  reusar o link; trocar valor ou loja no envio; código malicioso no nome do item; abrir a página dentro
  de outro site; rajada de visitas com o atendimento no ar; muitos pedidos confirmados sem pagar;
  comprovante falso na conversa; processo da página invadido; banco restaurado com cobrança já
  emitida. Nenhum muda preço, cobra duas vezes, revela dado, libera preparo ou derruba o
  atendimento.
- Credencial real do provedor só no cofre de produção, que ainda não existe, com troca e revogação
  ensaiadas. O nome de quem recebe, visto no banco do pagador, é o da empresa da loja. Durante o piloto a
  conta recebedora não muda; só se troca a credencial da mesma conta.
- Risco aceito: página invadida pode mostrar o Pix de outra pessoa. A defesa é o nome de quem recebe,
  dito também na conversa.
- Handoff com envio em trânsito preserva efeitos transacionais válidos e bloqueia novas mensagens
  conversacionais do bot; falta de atendente tem espera, prazo e alerta.
- Restore anterior a envio, pagamento ou exclusão inicia suspenso e reconcilia antes de liberar.
- Mídia e provedor indisponíveis geram alternativa sem bloquear o ACK durável; modo sem LLM funciona.

Antes de observar o copiloto na F1, registrar também os aceites das ADR-88 e ADR-89: tools recebem
apenas portas de consulta com escopo do servidor, não alcançam comandos ou escrevem no banco; cada
consulta termina sua transação curta antes de devolver ao modelo. Um modelo lento não mantém conexão
ou lock de banco; alteração de revisão/estado enquanto ele responde é recusada ou reavaliada na
transação de aplicação, sem gravar proposta obsoleta.

Antes de habilitar despacho na F3, repetir os cenários de operação na fila, cancelamento, timeout,
duplicidade e compensação com o provedor de entrega escolhido. A integração de despacho não é
dependência para o primeiro Pix da F2.

Na F0, ensaiar também a fronteira antes do tenant: evento não autenticado é rejeitado antes da
quarentena; origem autenticada sem rota tem tamanho/taxa/backlog limitados; repetição deduplica;
saturação não gera 200 para uma entrada não persistida e produz alerta agregado sem payload pessoal.

Pagamento antes do aceite não faz parte da liberação inicial. Uma variante futura exige política
publicada, prazo máximo para pedido pago sem aceite, destino da reserva, compensação e os mesmos
ensaios de corrida e resultado desconhecido antes de ser habilitada.

## Valor observado, custo e estabilidade

A F1a termina quando o copiloto está utilizável, instrumentado e estável. A F1b começa nessa data e
observa pelo menos 14 dias; construção e observação não ocupam a mesma janela. Mudança material
de versão/configuração é registrada e não é misturada silenciosamente com a amostra anterior.
Se o volume for insuficiente, ampliar a observação; não substituir a evidência pelo calendário.

| Medida | Definição para comparação |
| --- | --- |
| Aproveitamento correto | Sugestões usadas que passam pela revisão de catálogo/política dividido por sugestões elegíveis; similaridade de texto sozinha não prova correção |
| Tempo poupado | Tempo humano por atendimento comparado com baseline de casos equivalentes, com volume e composição registrados |
| Intervenção/handoff | Atendimentos que exigem correção ou tomada humana, motivos e tempo gasto |
| Abandono/conclusão | Definição do início e fim da jornada e janela de atribuição; contar o funil por etapas, incluindo espera pelo aceite da loja |
| Custo por conversa/pedido | LLM, canal, inbox, infraestrutura e tempo humano alocado, com denominadores explícitos; sem pedidos, custo por pedido é indisponível, não zero |
| Custo por loja | Instalação amortizada, suporte e operação recorrente, além do custo técnico |

O responsável define antes da observação o mínimo de amostra, ganho de tempo esperado, limite de
intervenção e orçamento econômico. Zero violação de preço/política/confirmação continua obrigatório.
O Gate Copiloto exige janela e amostra; o Gate Piloto exige os ensaios e o pedido real controlado;
o Gate Operação Estável exige o ciclo representativo com custos e valor observados dentro dos
limites declarados. Registrar resultado e responsável, não somente uma lista de caixas marcadas.

## Expansão e Gate de Dados

Só iniciar delivery, outro canal, plataforma ou clínica depois da estabilidade e de demanda
identificada, com responsável e capacidade de implantação/suporte disponíveis. Delivery começa por
um provedor. API genérica e descoberta de plugins são condicionadas a consumidor; os contratos
genéricos permanecem. A trilha de agência precisa dos seus gates técnicos e de uma agência de teste,
sem tirar a única pessoa de operação das obrigações do piloto.

Desde o primeiro fluxo comercial pertinente, os fatos existentes preservam origem deduplicável,
variante/eligibilidade/exposição quando houver oferta, conversão, cancelamento/devolução, margem e
janela de atribuição, com classes de dados permitidas. O transporte é contrato e outbox; os jobs
de aprendizado continuam fora do turno. Isso não antecipa modelos nem exige ofertar upsell na F2.

O Gate de Dados é específico por hipótese: completude e atribuição verificadas, amostra e janela
declaradas antes do experimento e controle/holdout. Upsell exige evidência suficiente de exposições
e conversões; recompra exige também ciclos observáveis e backtest registrado. Cada método tem seu
aceite; não se bloqueia upsell só por faltar histórico de recompra. Não há semana automática de
aprovação nem número universal de observações inventado. Até atender seu gate, ofertas fixas e
experimentos simples permanecem como controle. Clínica depende também de demanda validada,
revisão jurídica e capacidade para dados sensíveis.

## Registro de execução

Estado inicial: **nenhuma meta foi medida nesta alteração de documentação**. O integrador mantém
na instalação o cenário, versão, resultados, responsáveis, pendências e decisão de cada gate. A
equipe publica apenas o resumo anonimizado no issue de sincronia correspondente, depois de executado.
Os comandos de documentação verificam links e referências; não demonstram desempenho ou recuperação.

C0.8 (parcial, 2026-12): código, testes e runbook de restauração entregues; **ensaio de restore,
RPO e RTO não executados**, à espera da instância da ADR-101. Estado: RPO "pendente: não medido";
RTO "pendente: não medido". O gate de recuperação segue aberto.
