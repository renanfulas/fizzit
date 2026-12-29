# core/kernel

Camada 3 do core (ADR-78): o pedido, da revisão ao preparo, e o registro de decisão do copiloto
(ADR-34). Regras gerais em [`core/AGENTS.md`](../AGENTS.md).

## Pedido (`core.kernel.api`)

Implementa `contracts/pedido.py` (C2.4). Nada o liga ainda: faltam a cobrança (C2.5), o link (C2.10)
e o `bootstrap/`.

| Função | O que faz |
| --- | --- |
| `revisar_pedido(tx, chave, pedido, *, agora, portas)` | Grava uma revisão com preço congelado |
| `executar_comando_do_pedido(tx, chave, comando, *, agora, portas)` | Aplica uma transição, a reserva, o recibo e as intenções, ou nada |
| `ler_situacao_do_pedido`, `ler_revisao_do_pedido` | Consulta, para loja que quem chama já autorizou |
| `travar_situacao_do_pedido(tx, loja, pedido, *, chave_de_comando)` | Trava e relê antes de um comando na mesma transação |
| `listar_pedidos_sem_aceite(tx, *, agora, limite, apos=None)` | Os que venceram sem aceite, para quem vai expirá-los |
| `registrar_envio_do_destino(tx, pedido, revisao, operacao)` | Liga à revisão o envio que mostra o endereço dela |
| `conferir_envio_do_destino(tx, operacao)` | Depois de uma falha de entrega: alerta se o pedido já foi confirmado |
| `ler_email_do_pagador`, `apagar_email_do_pagador`, `registrar_email_recusado` | Para o módulo de pagamentos |
| `alertar_pedido(tx, pedido, motivo)` | Um alerta por motivo enquanto a situação não muda |

**`PortasDoPedido`** é o que o ponto de entrada liga. Todas usam a transação recebida, sem rede:

- `ler_venda`: catálogo, prazos, limites, horário e destino publicados. `None` se falta algum, e o
  comando é negado: nenhum tem valor padrão. Leia o catálogo com `obter(..., travar=True)`.
- `ler_cobrancas`: as cobranças do pedido, se alguma ainda pode receber e o que o provedor disse da
  paga. O kernel não importa `pagamentos`.
- `autorizar`: o acesso de agora, também na repetição.
- `gravar_efeitos`: chamada por último, com a situação anterior e a nova. É onde o aceite e a
  correção do e-mail viram intenção de cobrança, e o cancelamento, pedido de fechamento.

**Regras de quem chama**

- Confirme a transação também na negativa: ela pode ter gravado alerta. Exceção desfaz tudo.
- `apagar_email_do_pagador` na transação em que a cobrança nasce.
- `registrar_email_recusado` e `conferir_envio_do_destino` travam só o pedido. Se um comando vier na
  mesma transação, chame antes `travar_situacao_do_pedido` com a chave dele, para manter a ordem das
  travas: comando, pedido, pedidos abertos da loja, reserva, recursos.
- O cliente do pedido é o id da identidade no canal, o mesmo `destinatario` da outbox.

**O que ele garante**

- **Limites.** Contar os pedidos abertos e confirmar é um passo só, serializado por loja.
- **E-mail.** Cifrado, em tabela própria. Sai quando a cobrança nasce, o pedido encerra ou uma revisão
  nova desfaz a confirmação. Nunca vai ao recibo, que guarda `para_comparar()`.
- **Endereço mostrado.** Vale o último resultado de cada envio, e basta um efetivado. Falha depois da
  confirmação não a desfaz: grava o alerta `destino_nao_entregue`.
- **Recontagem para menos.** O aceite é negado enquanto o estoque não cobre todas as reservas, até a
  equipe recusar algum pedido. O preparo confere e consome na mesma transação: o primeiro leva.
- **Cancelar com cobrança que ainda pode receber** segura a reserva. O módulo de pagamentos a solta,
  com `recursos.liberar`, quando provar que a cobrança fechou.

Alertas (módulo `kernel`): `limite_do_cliente`, `limite_da_loja`, `reserva_em_falta`,
`pedido_pago_sem_estoque`, `prazo_de_aceite_vencido`, `pedido_pago_cancelado`, `destino_nao_entregue`.

## Registro de decisão (`core.kernel.api`)

| Função | O que faz |
| --- | --- |
| `registrar_decisao(tx, chave, *, turno, conversa, escopo, configuracao_versao, decisao, agora)` | Grava o turno; `False` se já estava gravado igual |
| `ler_decisao(tx, chave, turno, *, agora)` | Abre o registro; `None` se não há ou venceu |
| `apagar_decisoes_vencidas(tx, *, agora, lote)` | Apaga um lote de vencidas da conta |

`DecisaoDoCopiloto` guarda o que o modelo recebeu, as chamadas de tool, a proposta ou a falha e a
resposta do pack.

- **Cifrado.** O conteúdo inteiro é `bytea` cifrado com a chave da conta, preso ao turno. Em claro
  ficam só ids, a versão da configuração e as datas.
- **Retenção.** O prazo é `retencao_da_decisao_em_dias` da versão publicada que valeu no turno, sem
  valor padrão, e fica fixado no registro. Vencido não se lê, mesmo antes de ser apagado.
- **Só com configuração publicada.** Versão que não existe no escopo é recusada, também por chave
  estrangeira. Modelo, prompt, pack e política saem dela, por `core.configuracao.api.obter`.
- **Um por turno, imutável.** Repetir com outro conteúdo levanta `DecisaoDivergente`.
- **Cartão.** O que o modelo e o pack escreveram passa por `redigir_cartoes` antes de gravar
  (ADR-95). As falas já chegam redigidas, pelo contrato.
- Autorizar quem lê é de quem chama.

O `bootstrap/` apaga as vencidas de cada conta de hora em hora e alerta quando
`ha_decisao_vencida(tx, antes=)` mostra atraso (ADR-129).

**O que falta:** a exclusão a pedido do cliente (ADR-39) precisará alcançar esta tabela e as do pedido.

## Testes

`python -m pytest core/kernel -q`, com Postgres.
