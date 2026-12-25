# Spike X2.1 · Mercado Pago (Pix)

Leitura da documentação pública em 2026-12-24, sem chamar a API e sem credencial. "Confirmado" quer
dizer escrito na documentação, não ensaiado em sandbox. O levantamento parou a X2.1 em dois pontos; o
contrato foi ajustado (ADR-123) e o conector está em
[`connectors/mercadopago/`](../../connectors/mercadopago/README.md).

## O que impedia o conector (resolvido no contrato)

| # | O contrato v1 exigia | A documentação diz | Efeito |
| --- | --- | --- | --- |
| 1 | `PedidoDeCobranca` sem dado do pagador | `payer.email` é obrigatório para Pix, na [Payments API][criar] e na [Orders API][order] | O conector não tem como montar a cobrança. E-mail inventado ou da loja no lugar do pagador não tem apoio na documentação |
| 2 | `ler(cabecalhos, corpo)` autentica o aviso, e corpo alterado levanta `AvisoNaoAutenticado` (caso "aviso só aponta a cobrança") | A [assinatura][webhook] cobre `data.id` **da query da URL**, `x-request-id` e `ts`; o corpo fica fora | A porta não recebe a query, e corpo adulterado com cabeçalhos válidos não é detectável. O caso não passa sem fingir uma garantia que o provedor não dá |

O [guia do Pix][pix] também manda enviar tipo e número do documento, mas a referência não marca
`payer.identification` como obrigatório e os exemplos do guia variam. Se o e-mail basta: não
confirmado.

## Pontos que degradavam (resolvidos no contrato)

| # | Ponto | Documentação | Consequência |
| --- | --- | --- | --- |
| 3 | Achar estorno pela nossa chave | O [pedido][estornar] só aceita `amount`; pedido e [lista][estornos] não devolvem referência nossa nem a chave de idempotência | Estorno não se localiza por chave. `localiza_por_chave` é um campo só para cobrança e estorno, então teria de ser `False`, e a busca de cobrança, que existe, ficaria sem uso |
| 4 | `chave` (`IdOpaco`: até 128, com `.` e `:`) | `external_reference`: até 64, só letras, números, `-` e `_` | Chave fora desse formato teria de ser recusada antes do envio |

## Comportamento por comportamento (Payments API)

| Assunto | Resultado | O que está escrito |
| --- | --- | --- |
| Criar cobrança | **Confirmado** | `POST /v1/payments`, `payment_method_id: pix`; resposta 201, `pending`, código em `point_of_interaction.transaction_data.qr_code` ([guia][pix]) |
| Valor | **Confirmado** | Número com até duas casas decimais ([criar][criar]) |
| Idempotência | **Confirmado em parte** | `X-Idempotency-Key` obrigatório ao criar e ao estornar. Na Payments API não achamos por quanto tempo vale nem o que acontece com a mesma chave e outro corpo. A Orders API lista o erro `idempotency_key_already_used` |
| Busca pela nossa referência | **Confirmado em parte** | [`GET /v1/payments/search`][buscar] filtra por `external_reference`, nos últimos 12 meses; sem datas, usa 3 meses. Não diz em quanto tempo a cobrança nova aparece: ausência logo após o timeout não prova nada, logo `NaoLocalizado(conclusiva=False)` |
| Expiração | **Confirmado** | `date_of_expiration` entre 30 minutos e 30 dias da emissão; sem o campo, 24 horas ([guia][pix]) |
| Estado de vencida | **Confirmado em parte** | `cancelled` com `status_detail: expired`, mas o texto fala em 30 dias pendente ([obter][obter]). Não confirma que o Pix com vencimento próprio aparece assim |
| Pagamento depois de vencer ou cancelar | **Não confirmado** | Nada sobre `cancelled` virar `approved` |
| Cancelamento | **Confirmado** | [`PUT /v1/payments/{id}`][cancelar] com `status: cancelled`, em `pending`, `in_process` ou `authorized`. O cabeçalho de idempotência não consta |
| Estorno total e parcial | **Confirmado** | [`POST /v1/payments/{id}/refunds`][estornar], com `amount` no parcial |
| Prazo do estorno | **Não confirmado** | Existe o erro "Payment-too-old-to-be-refunded"; não achamos o prazo |
| Acumulado estornado | **Confirmado** | `transaction_amount_refunded` no pagamento |
| Conta e modo | **Confirmado** | [Obter][obter] devolve `collector_id`, quem recebe, e `live_mode`, falso no sandbox. A tabela diz texto e o exemplo traz número. Se usuário de teste com credencial de produção responde `true`: não confirmado |
| Lista de estornos | **Confirmado em parte** | A [lista][estornos] traz `id`, `payment_id`, `amount` e `status`; o exemplo mostra um objeto, não a lista. Não diz se `transaction_amount_refunded` conta o estorno `in_process`, nem se a lista omite o de rótulo `hidden`, que a pesquisa de pagamento omite: enquanto não fechar, o conector não envia outro. O `status` pode ser `authorized`, que o conector não traduz: a lista fica ilegível e nada é enviado |
| Valor pago diferente do cobrado | **Não confirmado** | Existem `total_paid_amount` e `overpaid_amount`, sem explicação para Pix. Conferir em sandbox se `total_paid_amount` muda depois de um estorno parcial: se mudar, `Cobranca.avancar` acusaria outro valor pago |
| Recusa sem efeito | **Não confirmado** | O 400 é descrito como erro nos dados e o 500 como falha interna. Não diz que 4xx prova que nada foi criado |
| Chave original | **Confirmado** | `metadata` é um objeto livre enviado ao criar e devolvido em [obter][obter] e [buscar][buscar]. Guarda a `chave` inteira; `external_reference` leva a derivada de 46 caracteres. Limite de tamanho do campo: não achamos |
| Código Pix na leitura | **Confirmado em parte** | A referência de [obter][obter] não mostra `point_of_interaction`. No [SDK oficial][sdk], a leitura devolve o mesmo tipo da criação, com o campo opcional. Se não vier, a leitura falha com `sem_codigo_pix`: depois de um timeout, uma pessoa resolve |
| Formato do erro | **Confirmado em parte** | A referência lista os códigos; que eles vêm em `cause` só aparece no SDK oficial |
| Aviso | **Confirmado** | HMAC-SHA256 em `x-signature` (`ts`, `v1`); reenvio a cada 15 minutos sem resposta em 22 s. Pagamento de teste não gera aviso ([webhooks][webhook]) |

A Orders API não resolve o bloqueio 1. A [busca de orders][ordens] por `external_reference` existe, em
janelas de até 30 dias.

## O que mudou no contrato

`PedidoDeCobranca.pagador` leva o e-mail, `ler` recebe a query da URL, as capacidades de localizar
cobrança e estorno são separadas e a referência no provedor pode ser derivada da chave.

## Antes de ligar

1. Decidir de onde vem o e-mail do cliente final: muda a conversa e a base legal (LGPD).
2. Conferir em sandbox tudo o que está "não confirmado" ou "em parte". Primeiro o código Pix na leitura
   e o estado do Pix vencido: sem eles, timeout e vencimento viram alerta para uma pessoa.

[criar]: https://www.mercadopago.com.br/developers/pt/reference/online-payments/checkout-api-payments/create-payment/post
[order]: https://www.mercadopago.com.br/developers/pt/reference/online-payments/checkout-api/create-order/post
[ordens]: https://www.mercadopago.com.br/developers/pt/reference/online-payments/checkout-api/search-order/get
[webhook]: https://www.mercadopago.com.br/developers/pt/docs/your-integrations/notifications/webhooks
[pix]: https://www.mercadopago.com.br/developers/pt/docs/checkout-api-payments/integration-configuration/integrate-pix
[buscar]: https://www.mercadopago.com.br/developers/pt/reference/online-payments/checkout-api-payments/search-payments/get
[obter]: https://www.mercadopago.com.br/developers/pt/reference/online-payments/checkout-api-payments/get-payment/get
[cancelar]: https://www.mercadopago.com.br/developers/pt/reference/online-payments/checkout-api-payments/create-cancellation/put
[estornar]: https://www.mercadopago.com.br/developers/pt/reference/online-payments/checkout-api-payments/create-refund/post
[estornos]: https://www.mercadopago.com.br/developers/pt/reference/online-payments/checkout-api-payments/get-refunds/get
[sdk]: https://github.com/mercadopago/sdk-nodejs/blob/master/src/clients/payment/commonTypes.ts
