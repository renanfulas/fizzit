# core/kernel

Camada 3 do core (ADR-78): o pedido, da revisão ao preparo, o link de pagamento e o registro de decisão do copiloto
(ADR-34). Regras gerais em [`core/AGENTS.md`](../AGENTS.md).

As regras de venda decididas por quem orienta o projeto estão na ADR-140: falha do endereço depois da
confirmação, estoque abaixo do reservado e pedido pago que não pode ir ao preparo, entre outras.

## Pedido (`core.kernel.api`)

Implementa `contracts/pedido.py` (C2.4). Nada o liga ainda: falta o `bootstrap/`
(C2.8).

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
  correção do e-mail viram intenção de cobrança, e o cancelamento, pedido de fechamento. No aceite e
  na correção, ela chama `recursos.abrir_cobranca` com `expira_em=depois.prazo` e
  `agora=depois.atualizado_em`, com id novo. Sem cobrança nova aberta na reserva, o kernel levanta
  exceção e nada fica gravado.
- `ler_pagamento`: o que a página do link mostra do pagamento, lido de `pagamentos`.

**Regras de quem chama**

- Confirme a transação também na negativa: ela pode ter gravado alerta. Exceção desfaz tudo.
- `apagar_email_do_pagador` na transação em que a cobrança nasce.
- **Ordem das travas:** comando, pedido, versão do catálogo (com `travar=True`), pedidos abertos da
  loja, reserva, recursos. Quem publica catálogo não trava pedido, reserva nem recurso na mesma
  transação.
- `registrar_email_recusado` e `conferir_envio_do_destino` travam só o pedido. Se um comando vier na
  mesma transação, chame antes `travar_situacao_do_pedido` com a chave dele.
- `conferir_envio_do_destino`: um pedido por transação. Vários, em ordens diferentes, travariam um
  ao outro.
- `registrar_email_recusado`: uma vez por tentativa. O kernel não conhece a tentativa; um aviso
  repetido depois da correção marcaria como recusado o e-mail novo, e quem chama deduplica. Feche
  também, na reserva, a cobrança recusada.
- Editar um pedido em `aguardando_aceite` tira da loja a solicitação que ela já viu. `revisar_pedido`
  não chama `gravar_efeitos`: quem chama avisa a loja, na mesma transação (ADR-73).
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

- **Dinheiro que já entrou.** Cobrança lida como paga ou contestada impede vencer o pedido, e
  cancelá-lo alerta, mesmo sem o pagamento registrado.

Alertas (módulo `kernel`), uma vez enquanto a situação do pedido não muda:

| Motivo | Quando |
| --- | --- |
| `limite_do_cliente`, `limite_da_loja` | Confirmação barrada |
| `prazo_de_aceite_vencido` | O pedido saiu da espera do aceite depois do prazo, por qualquer caminho |
| `reserva_em_falta` | Aceite barrado pela contagem |
| `valor_divergente`, `cobranca_divergente` | Pagamento que não quita o pedido |
| `pedido_pago_sem_estoque`, `preparo_<motivo da negativa>` | Pedido pago que não pôde entrar em preparo |
| `pedido_pago_cancelado` | Há dinheiro a devolver |
| `destino_nao_entregue` | O endereço não chegou, e o pedido já foi confirmado |

Pagamento de pedido já encerrado é negado sem alerta daqui: cabe ao módulo de pagamentos.

## Link de pagamento (`core.kernel.api`)

O cliente confirma e paga por um link (C2.10, ADR-136). A página HTTP é a C2.11, e quem liga as
portas é a C2.8.

| Quem | Função | O que faz |
| --- | --- | --- |
| Conversa | `enviar_link(tx, chave, loja, pedido, *, cliente, origem, montar_carga, referencias, agora, portas)` | Põe o link na outbox, só para o cliente do pedido. Enquanto vive, é o mesmo |
| Conversa | `conferir_envio_do_link(tx, conferencia)` | No conferente do despacho: link encerrado não sai |
| Conversa | `revogar_link`, `revogar_links_da_conta`, `apagar_links_vencidos` | Apagam o link e a página dele |
| Página | `ler_pagina(tx, referencias, link, *, agora)` | A linha pronta e se há toque esperando |
| Página | `pedir_confirmacao(tx, referencias, selo, link, *, revisao, versao, pagador, agora)` | Deixa o toque selado. Não confirma |
| Atendimento | `listar_confirmacoes`, `atender_confirmacao`, `ha_confirmacao_parada` | Confere o link de novo, executa e responde |

**`ReferenciasDoLink`** assina com um segredo só do link, diferente do canal da equipe, e diz a conta
antes da sessão. **`ChaveDoSelo`** fica no atendimento; a página recebe só `chave.publico`.
**`PoliticaDoLink`** (validade e prazo do toque) não tem valor padrão: sem ela não há link.

**Tabelas.** `kernel_link` guarda o resumo e, enquanto vive, o link cifrado. `kernel_pagina` é o que
a página lê. `kernel_confirmacao` é onde ela deixa o toque. As duas funções da página não tocam em
mais nada: o papel do banco dela pode ter só essas duas tabelas.

**Regras de quem chama**

- `chave_da_confirmacao(pedido, revisao)` é a chave da confirmação também no botão da conversa: a
  primeira vale.
- Quem muda a cobrança chama `atualizar_pagina` na mesma transação (porta `ao_mudar` de
  `pagamentos`). Os comandos do pedido já a chamam.
- Chame `revogar_links_da_conta` na transação de `efeitos.iniciar_restauracao`. O link de antes de
  uma restauração não confirma, mas a página dele abriria até o primeiro toque.
- A página mostra "esperando" até haver resposta. Nunca conclui "vencido" pelo próprio relógio.
- Alerte ao operador quando `ha_confirmacao_parada` for verdade: o atendimento parou.
- A mesma `origem` em `enviar_link`, depois de o link mudar, levanta `efeitos.ConflitoDeOrigem`.

**O que ele garante**

- O que já valeu responde `feito`, mesmo que o link tenha vencido ou sido revogado depois do toque.
- Resposta, pedido e linha da página mudam juntos. Toda resposta apaga o e-mail selado.
- O link vence só depois do prazo do pedido, que é o da cobrança.
- Conta em restauração deixa o toque esperando. O prazo dele continua correndo.

| Alerta | Quando |
| --- | --- |
| `confirmacao_sem_segredo` | Pedido que não prova ter o link; é da conta, sem pedido |
| `confirmacao_com_link_revogado` | Link revogado ou de antes de uma restauração |
| `confirmacao_desatualizada` | O pedido mudou depois do toque |
| `confirmacao_vencida` | O atendimento não respondeu no prazo, e nada foi executado |
| `politica_do_link_ausente` | A loja deixou de publicar os prazos do link |

`redigir_links` (`core.base.api`) tira o link do que o cliente cola de volta, na entrada, antes de
`redigir_cartoes`. O evento bruto da entrada continua cifrado, com o prazo dela.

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
- **Cartão e link.** O que o modelo e o pack escreveram passa por `redigir_links` e
  `redigir_cartoes` antes de gravar
  (ADR-95). As falas já chegam redigidas, pelo contrato.
- Autorizar quem lê é de quem chama.

O `bootstrap/` apaga as vencidas de cada conta de hora em hora e alerta quando
`ha_decisao_vencida(tx, antes=)` mostra atraso (ADR-129).

**O que falta:** a exclusão a pedido do cliente (ADR-39) precisará alcançar esta tabela e as do pedido.

## Testes

`python -m pytest core/kernel -q`, com Postgres.
