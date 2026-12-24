# Spike X2.1 · Mercado Pago (Pix)

Leitura da documentação pública em 2026-12-24, sem chamar a API e sem credencial. **A X2.1 parou
antes do código:** dois pontos impedem cumprir `contracts/pagamento.py` v1 e pedem mudança de
contrato. "Confirmado" quer dizer escrito na documentação, não ensaiado em sandbox.

## O que impede o conector

| # | O contrato v1 exige | A documentação diz | Efeito |
| --- | --- | --- | --- |
| 1 | `PedidoDeCobranca` sem dado do pagador | `payer.email` é obrigatório para Pix, na [Payments API][criar] e na [Orders API][order] | O conector não tem como montar a cobrança. E-mail inventado ou da loja no lugar do pagador não tem apoio na documentação |
| 2 | `ler(cabecalhos, corpo)` autentica o aviso, e corpo alterado levanta `AvisoNaoAutenticado` (caso "aviso só aponta a cobrança") | A [assinatura][webhook] cobre `data.id` **da query da URL**, `x-request-id` e `ts`; o corpo fica fora | A porta não recebe a query, e corpo adulterado com cabeçalhos válidos não é detectável. O caso não passa sem fingir uma garantia que o provedor não dá |

O [guia do Pix][pix] também manda enviar tipo e número do documento, mas a referência não marca
`payer.identification` como obrigatório e os exemplos do guia variam. Se o e-mail basta: não
confirmado.

## Pontos do contrato que se degradam, sem impedir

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
| Valor pago diferente do cobrado | **Não confirmado** | Existem `total_paid_amount` e `overpaid_amount`, sem explicação para Pix |
| Recusa sem efeito | **Não confirmado** | O 400 é descrito como erro nos dados e o 500 como falha interna. Não diz que 4xx prova que nada foi criado |
| Aviso | **Confirmado** | HMAC-SHA256 em `x-signature` (`ts`, `v1`); reenvio a cada 15 minutos sem resposta em 22 s. Pagamento de teste não gera aviso ([webhooks][webhook]) |

A Orders API não resolve o bloqueio 1. A [busca de orders][ordens] por `external_reference` existe, em
janelas de até 30 dias.

## Pedido à equipe de contratos

1. **Pagador.** Levar o e-mail em `PedidoDeCobranca`, classificado como dado pessoal e fora do `repr`.
   Exemplo mínimo: `PedidoDeCobranca(..., pagador=Pagador(email="cliente@example.com"))`. Quem orienta
   o projeto decide de onde ele vem: pedir ao cliente final muda a conversa e a base legal (LGPD).
2. **Aviso.** `ler` recebe também a query da URL, e o caso passa a adulterar o que o provedor assina.
   Exemplo mínimo: `ler(cabecalhos, corpo, consulta={"data.id": "123"})`. O id devolvido deve ser o
   da query, que é o assinado, nunca o do corpo.
3. **Capacidade.** Separar "localiza cobrança por chave" de "localiza estorno por chave".
4. **Chave.** Limitar a chave da cobrança a 64 caracteres de `[A-Za-z0-9_-]`, ou aceitar a recusa.

Os itens 1 e 2 bloqueiam; 3 e 4 convêm entrar na mesma mudança. Antes de ligar, conferir em sandbox
tudo o que está "não confirmado" ou "em parte".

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
