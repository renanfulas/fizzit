# Spike X0.1 · Chatwoot

Ensaio local na release `v4.20.3`, com conta e mensagens sintéticas. O Chatwoot iniciou localmente
e as chamadas autenticadas da API Inbox foram exercitadas. Os resultados abaixo distinguem os
ensaios funcionais feitos, a inspeção de código e o que ainda depende de sandbox ou acesso externo.
Nenhum token ou segredo de teste é publicado.

## Resultado por pergunta

| # | Resposta | Evidência e limite | Impacto se não atender | Próximo ensaio |
|---|---|---|---|---|
| 1 | **Não verificado** | Não havia sandbox WhatsApp/Meta conectada; não foi possível comparar IDs recebidos pelo Agent Bot com IDs originais da Meta nem testar reentrega. | Sem identidade estável da origem, não confiar no ID do Chatwoot para deduplicar o ingress. | Conectar sandbox, comparar pelo menos 200 mensagens e reentregas concorrentes com os IDs da Meta. |
| 2 | **Não verificado** | Sem canal WhatsApp/Meta de teste, botões, listas e IDs semânticos das opções não foram exercitados. | Se só chegar texto renderizado, o core não distingue clique de texto digitado. | Enviar botão e lista pela sandbox e conferir o identificador devolvido no evento. |
| 3 | **Não verificado** | Sem credenciais e template de sandbox aprovado, não foi possível testar envio de template com variáveis fora da janela. | Não depender do Chatwoot para esse envio sem confirmar aprovação, variáveis e status da Meta. | Enviar template aprovado pela sandbox fora da janela e conferir o resultado na Meta. |
| 4a | **Não verificado (parcial)** | Nas chamadas recebidas pela API Inbox, sem credencial e com HMAC forjado houve HTTP 401; com HMAC válido houve HTTP 200. Isso testa autenticação de chamadas para o Chatwoot. Callback de saída não foi recebido: o SafeFetch da instalação recusou o destino local antes da entrega. O código da release define `X-Chatwoot-Timestamp` e `X-Chatwoot-Signature`, mas isso é inspeção de código, não entrega funcional verificada. | A autenticidade do caminho Chatwoot → bot continua sem prova; não habilitar esse ingress com base apenas no teste de entrada. | Receber callback em endpoint público de teste e validar assinatura, adulteração, ausência de credencial e replay. |
| 4b | **Não verificado** | Não foi feita amostra válida de 200+ mensagens com relógios monotônicos; não há p95 medido. | Sem p95, não confirmar que o acréscimo fica dentro do orçamento de 1,5 s. | Medir 200+ mensagens no caminho pretendido e publicar p50/p95/p99, amostra e ambiente. |
| 5 | **Não verificado (parcial)** | Na API Inbox local, conversas sintéticas alternaram entre `pending` e `open`; mensagens persistiram e o status permaneceu o definido. Não havia Agent Bot conectado, então parada/retomada do bot nem corrida com mensagem durante o handoff foram demonstradas. | O estado do inbox pode divergir do controle do bot; não declarar handoff seguro com este ensaio. | Conectar Agent Bot, alternar estado durante mensagens/reentregas e verificar ausência de resposta em `open` e retomada sem lacuna em `pending`. |
| 6a | **Não verificado (parcial)** | Foram feitas três chamadas autenticadas com tokens de duas contas sintéticas: `GET /api/v1/accounts/{conta_B}/inboxes` com token A → HTTP 401; `GET /api/v1/accounts/{conta_A}/conversations/{conversa_A}` com token B → HTTP 401; `GET /api/v1/accounts/{conta_B}/inboxes` com token B → HTTP 200. Isso cobre apenas esses dois tipos de endpoint e não prova isolamento de todos os objetos. | O isolamento foi observado nas rotas testadas, mas não há evidência suficiente para afirmar isolamento completo da instalação. | Cobrir contatos, agentes, anexos, tokens e demais endpoints usados pelo piloto, registrando método, rota e status sem credenciais. |
| 6b | **Não verificado** | Não foi ensaiada restauração seletiva de uma conta nem medido seu impacto sobre outras contas. | Não assumir que restore por empresa é possível numa instalação compartilhada. | Restaurar uma conta sintética num ambiente isolado e comparar as demais antes/depois. |
| 6c | **Sim (ensaio local)** | Em ambiente Compose isolado e com banco vazio, atualização de `v4.20.2` para `v4.20.3` respondeu HTTP 200 em 38,6 s desde a parada da versão anterior, incluindo migração e reinício. Não mede volume/dados de produção. | A janela observada vale apenas para esse ensaio pequeno; produção pode levar mais tempo. | Repetir com volume e dados representativos antes de prometer janela operacional. |
| 7a | **Sim (API Inbox local)** | A API Inbox local aceitou mensagens sintéticas de entrada e de saída. Não havia WhatsApp/Meta conectado; portanto não houve entrega nem reenvio a um cliente real. | A aceitação pela API não prova o comportamento de eco no canal externo. | Com sandbox, verificar origem e destino de cada mensagem e provar que gravação do core não reenvia ao consumidor. |
| 7b | **Sim (API Inbox local)** | Nota privada retornou HTTP 200 com `private=true`; anexo de texto e atribuição também retornaram HTTP 200. Ensaio com dados sintéticos na instalação local. | Resultado demonstra os recursos testados nessa versão, não compatibilidade de todos os tipos de mídia. | Repetir com tipos de mídia exigidos pelo piloto e verificar visibilidade/permissões. |
| 7c | **Não verificado** | A entrega do callback de saída foi bloqueada pelo SafeFetch ao apontar para destino local. Inspeção do código confirma campos como `message_type` e `sender`, mas não comprova recepção, correlação ou distinção em callback real. | Sem callback recebido, o core não pode depender desse evento para distinguir resposta do atendente de mensagem própria. | Usar endpoint público de teste, capturar mensagens do atendente, do core e notas privadas e comparar autoria, direção e correlação. |
| 7d | **Não** | Quatro criações com o mesmo `source_id` (duas sequenciais e duas concorrentes) retornaram IDs diferentes; a API não deduplica. Na `v4.20.3`, duas criações adicionais via `POST /api/v1/accounts/{conta}/conversations/{conversa}/messages` também retornaram HTTP 200 com IDs diferentes. `GET` na mesma rota devolveu `source_id` e encontrou ambos. Ensaio de paginação com 21 mensagens sintéticas: a página padrão trouxe as 20 mais recentes, e `GET .../messages?before={id_mais_recente}` trouxe a página anterior e localizou o primeiro marcador. A reconciliação paginada por leitura é possível; o servidor não impede duplicatas concorrentes. | Criar a mensagem é enviar ao cliente; após timeout, o resultado é desconhecido. Retry cego pode duplicar a mensagem. O conector precisa consultar o marcador e confirmar a serialização por destinatário da outbox antes de reenviar (ADR-32, ADR-50, ADR-68, ADR-79). | Provar que o envio da mesma chave não corre em paralelo pela outbox e interromper se a consulta paginada falhar ou retornar múltiplas mensagens. `echo_id` não apareceu na resposta ensaiada e não deve ser presumido. |

Latência permanece não verificada nas perguntas 1, 2, 4b, 5 e 7, conforme o plano.

## Decisão posterior: ADR-96

Como 7d foi **não**, a regra do plano orientou propor Chatwoot como transporte. A pessoa que orienta
aceitou essa rota na ADR-96, publicada em `main` em 2026-12-08: Chatwoot é transporte e inbox, sem
espelhamento paralelo pela Meta e sem `HumanInbox`; a C0.14 não será executada. A ADR-96 libera X0.4,
condicionada à reconciliação por leitura antes de qualquer reenvio após timeout e à ausência de retry
cego. A consulta por `source_id` e a deduplicação por `echo_id` não foram exploradas neste spike.

O ensaio 7d rodou numa inbox de API, sem WhatsApp. Numa inbox de WhatsApp, mensagem de saída criada
com `source_id` não é entregue ao cliente (#194); por isso o marcador do conector fica em
`content_attributes` ([README do conector](../../connectors/chatwoot/README.md)).

As perguntas 1–5 e 4b continuam não verificadas sem sandbox da Meta; a pergunta 6a foi parcial e não
comprova isolamento abrangente. A ADR-96 limita o piloto a uma instalação Chatwoot por empresa e exige
ensaios antes de produção. O cartão X0.4 e o alinhamento da seção 7 do guia arquitetural já estão em
`main` (PR #40). R3 é dependência explícita do cartão; enquanto não houver registro canônico de
conclusão, `python scripts/contexto.py --situacao X0.4` mantém o bloqueio. Depois do registro, confira
no issue #16 as evidências de R3 e gere o pacote integral com `scripts/contexto.py X0.4`; respeite
qualquer outro bloqueio de decisão ou gate operacional que ele ou o cartão apresentem.

## X0.2 · Ambiente de desenvolvimento

`deploy/chatwoot/start.ps1` foi executado em instalação limpa, sem `.env` pré-existente: gerou
configuração local, preparou o banco e subiu Rails e Sidekiq. A interface respondeu HTTP 200. O
`.env` contém apenas valores locais e é ignorado pelo Git. O ambiente foi restaurado ao estado sem
inbox de teste: a verificação final encontrou uma conta e um usuário locais, zero inboxes e zero
tokens órfãos. Não há número ou inbox WhatsApp/Meta; esse acesso permanece pendente.

## X1.3 · Nota privada

Leitura do código público da `v4.17.1` e da `v4.20.3`, sem ensaio novo. Fontes e regras no
[README do conector](../../connectors/chatwoot/README.md).

| Ponto | Situação |
| --- | --- |
| Criar com `private: true` devolve `private: true` | Visto na 7b, numa inbox de API da `v4.20.3`; no código, igual nas duas versões |
| A leitura da conversa traz as notas e o campo `private` | Código das duas versões |
| Mensagem privada não é entregue ao canal | Código das duas versões. **Não verificado** num WhatsApp de verdade |
| `content_attributes` com os nossos campos volta igual na criação e na leitura da nota | Código das duas versões. **Não verificado** em ensaio |
| 422 pode vir depois de a mensagem ser gravada | Código das duas versões. **Não verificado** em ensaio |
| Por quanto tempo um POST perdido ainda pode criar a nota | **Não verificado**: sem limite documentado, a ausência nunca é conclusiva |
| O painel mostra o texto da nota sem as barras de proteção | **Não verificado** |
| Tempo para ler uma conversa longa antes de publicar | **Não verificado** |

Antes de ligar a nota (P0.2): publicar numa conversa de WhatsApp de teste e conferir, no aparelho do
cliente, que nada chegou; reler a nota pela chave; ver no painel o texto e a ausência de notificação
de menção.

## Evidência e fontes

- [API Inbox do Chatwoot](https://www.chatwoot.com/hc/user-guide/articles/1677839703-how-to-create-an-api-channel-inbox): configuração da inbox, mensagens e callbacks.
- [Agent Bots](https://app.chatwoot.com/hc/user-guide/articles/1677497472-how-to-use-agent-bots): eventos e transições documentadas de conversa.
- [Criar mensagem](https://developers.chatwoot.com/api-reference/messages/create-new-message) e [atribuir conversa](https://developers.chatwoot.com/api-reference/conversation-assignments/assign-conversation): endpoints exercitados localmente.
- [Código de assinatura do webhook na release `v4.20.3`](https://github.com/chatwoot/chatwoot/blob/v4.20.3/lib/webhooks/trigger.rb): referência de implementação; não substitui teste de entrega.
- [Modelo Message na release `v4.20.3`](https://github.com/chatwoot/chatwoot/blob/v4.20.3/app/models/message.rb): referência do campo `source_id`; o ensaio funcional acima demonstrou que repetir a criação não deduplicou.
- [Release oficial `v4.20.3`](https://github.com/chatwoot/chatwoot/releases/tag/v4.20.3): versão fixada no Compose em 08/12/2026.
