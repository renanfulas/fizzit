# `core/pagamentos`: cobrança, conferência e estorno

Camada 4 (ADR-78). Cobra a revisão aceita, descobre no provedor o que aconteceu com o dinheiro e
devolve só o que a ADR-63 permite (C2.5; ADR-25, ADR-51, ADR-63, ADR-67, ADR-68, ADR-123). Nada o
liga ainda: a montagem é da C2.8.

Outros módulos importam só `core.pagamentos.api`. O kernel não importa este módulo, nem o contrário:
o `bootstrap/` liga as portas dos dois.

## Regras

- **O estado daqui não prova nada sobre o provedor.** Antes de emitir, busca no provedor todas as
  chaves que o pedido pode ter usado. A desta revisão se adota. A de revisão anterior se fecha, com a
  consulta como prova; se ela ainda vale, nada sai (`cobranca_de_outra_revisao`). A que fechou segue
  sendo lida, sem ocupar ninguém: se o cliente a pagar depois, abre `cobranca_sem_par`.
- A chave nasce só de conta, pedido, revisão e tentativa. Mudar essa conta faz um banco restaurado
  cobrar de novo; um teste a fixa.
- Provedor e recebedor ficam gravados na cobrança e no estorno, e o banco recusa mudá-los. Toda
  operação posterior usa os gravados, mesmo que a empresa tenha trocado.
- O aviso do provedor só antecipa a leitura (`registrar_aviso`). Pagamento perdido é achado pela
  varredura.
- Nada que chegue com uma chamada em voo se perde. A chamada grava o que provou, mas não adia a
  releitura que um aviso ou a conferência pediu, nem desfaz o que uma pessoa decidiu no meio.
- Lista vazia, cortada ou ausente nunca autoriza cobrar. A lista só aponta diferença; quem muda
  estado é a leitura da cobrança, uma a uma.
- Teto, prazos, janela e limites vêm de `PoliticaDePagamento`, sem valor padrão. Sem ela, o aceite
  falha inteiro (`ConfiguracaoDePagamentoAusente`).
- O código Pix só existe cifrado, em `leitura`.

## Como a cobrança anda

1. **Intenção.** No aceite e na correção do e-mail, `gravar_efeitos_do_pedido` abre a cobrança na
   reserva e grava a linha `pendente`, na transação do pedido.
2. **Etapa.** `admitir_etapa` (transação curta) escolhe uma chamada; `executar_etapa` chama o
   provedor sem transação; `concluir_etapa` (outra transação) grava o que ficou provado. Uma
   admissão superada não grava nada.
3. **Desfecho.** Aberta: apaga o e-mail do pagador. Fechada: solta a reserva e, se o prazo passou,
   vence o pedido. Paga pelo valor exato: registra o pagamento no kernel. O resto vira exceção.

| Situação | Significa |
| --- | --- |
| `pendente`, `incerta` | Nada saiu daqui; saiu e não se sabe o que houve |
| `emitida` | Lida aberta no provedor |
| `recusada`, `fechada` | O provedor provou que não a criou, ou que não recebe mais |
| `sem_desfecho` | Venceu sem resposta, e ninguém viu o código. Segue sendo lida |
| `paga`, `devolvida` | Recebeu, mesmo que outro valor; devolveu tudo |

Cobrança encerrada continua sendo lida até uma leitura feita **depois** da janela do pagamento
tardio. É assim que o pagamento atrasado aparece sem ninguém procurar.

## Estorno

Automático só em dois casos, até o teto por operação e com aviso ao titular (ADR-63):

- pedido vencido, pago depois, e a reserva não caberia mais;
- segunda cobrança paga do mesmo pedido, com a que quitou relida como paga no provedor.

Teto, estado do pedido e as cobranças são conferidos de novo antes de cada envio. Cancelado e pago,
valor diferente, acima do teto ou sem teto: exceção `devolucao` ou `valor_divergente`, para uma
pessoa. `devolucao` só fecha quando o provedor mostra a devolução inteira.

## Alertas

Cada exceção alerta com o próprio motivo (`MotivoDaExcecao`) e de novo, uma vez, se passar do prazo
(`excecao_atrasada`). Os outros:

| Alerta | Quando |
| --- | --- |
| `pedido_expirou_sem_cobranca` | A loja aceitou, e o cliente nunca teve como pagar |
| `cobranca_recusada` | Recusa definitiva que não é do e-mail |
| `pago_sem_preparo_loja`, `pago_sem_preparo_operador` | Prazos contados do pagamento |
| `cancelamento_esgotado`, `cancelamento_sem_suporte` | O provedor não fecha a cobrança |
| `cobranca_divergente`, `leitura_divergente`, `cobranca_reabriu`, `reserva_divergente` | O que se leu não combina com o que está gravado |
| `cobranca_fechada_antes_do_prazo`, `vencimento_negado` | O pedido ficou sem cobrança, ou o kernel recusou vencer |
| `estorno_automatico`, `estorno_nao_executado`, `devolucao_parada` | Dinheiro voltando, ou parado |
| `cobranca_espera_liberacao`, `devolucao_espera_liberacao` | Conta travada ou restaurada sem conferência |
| `recebedores_sem_confirmacao` | Depois de um restore, ninguém confirmou a lista de recebedores: a cobrança não sai |
| `conferencia_sem_lista`, `conferencia_atrasada` | A conferência diária não fechou |
| `cobranca_de_outra_revisao`, `cobranca_em_outro_recebedor` | Uma cobrança antiga do pedido ainda vale, e a nova não saiu |
| `outro_recebedor_sem_prova` | Pedido anterior à liberação, e a lista de outro recebedor da restauração não provou o que há lá: a cobrança não sai |
| `politica_ausente`, `etapa_falhou` | Configuração retirada; defeito numa etapa |

`resolver_excecao` exige o `visto` da `Excecao` que a pessoa leu. Se o fato mudou depois, devolve
`False` e o caso segue aberto: liste de novo e mostre o atual.

Disputa em andamento: a pessoa **assume** a exceção em vez de resolver. Resolvida antes da hora, ela
reabre na leitura seguinte.

## Varredura

`Vigia` faz uma etapa de cada cobrança e devolução em andamento. Um item que falha alerta e não segura
os outros, e nenhuma falha derruba `rodar`. `em_voo` precisa ser maior que o tempo-limite somado das
chamadas de uma etapa: até uma busca por tentativa de cada revisão do pedido, mais a emissão.

Quem monta (C2.8) liga `PortasDaCobranca.ao_mudar` a `core.kernel.api.atualizar_pagina`: é o que deixa
a página do link em dia com a cobrança (ADR-136). E chama também:

- `Vigia.reler_pedido`, fora de transação, antes de `iniciar_preparo`. Sem isso o kernel decide pela
  última leitura, que pode ter a idade de `intervalo_de_releitura`.
- `Vigia.conferir` uma vez por dia e por destino, com o período se sobrepondo ao anterior, e
  `alertar_conferencia_atrasada`.

## Depois de um restore

1. `iniciar_restauracao(tx, destinos, desde=, agora=)`, na mesma transação da de `core.efeitos`. Põe
   em dúvida o que está em andamento e segura a liberação da conta.
2. `Vigia.conferir_restauracao()`: lê a lista de cada destino desde o ponto restaurado e relê cada
   cobrança. A que só existe de um lado vira `cobranca_sem_par`.
3. Uma pessoa resolve cada exceção com `resolver_excecao`, que recebe de volta o `visto` listado.
4. `concluir_restauracao(tx, agora=)`, antes da de `core.efeitos`, na mesma transação.
5. Uma pessoa confere a lista de `recebedores_a_confirmar` e responde com `confirmar_recebedores`.

O passo 5 (ADR-142) não prende a conta: o resto volta a funcionar, mas **nenhuma cobrança nova sai** sem ele
(`recebedores_sem_confirmacao`). Pode vir antes do passo 4. Se falta um recebedor na lista, não
confirme: inicie outra restauração com todos, informando o mesmo ponto.

Iniciar de novo antes de concluir substitui a restauração anterior. A nova herda os destinos,
o ponto mais antigo (mesmo de um início sem destino) e os casos sem resolver, então a dúvida só acaba
quando ela for concluída. Lista da anterior que ainda estava em voo não grava nada.

O que só o provedor conhece fica em `pagamentos_esquecida` e segue sendo lido depois de a pessoa
resolver. Resolver cala só o fato visto: pagamento, devolução, disputa ou falta de leitura novos
reabrem o caso com alerta. Leitura cruzada por um aviso ou por outra leitura não grava nada; a
seguinte já está marcada. Se a loja aceitar o pedido de novo, o módulo lê essa cobrança em vez de
emitir.

Provedor que não busca pela chave, com lista que não veio ou com item sem id ou chave: pedido criado
antes da liberação não cobra. A cobrança alerta no prazo (`leitura_sem_solucao`), e o pedido só vence
quando alguém responde `nao_existe`. Em provedor que não busca estorno, a devolução de pedido
anterior à liberação vai a uma pessoa, tenha a lista vindo ou não.

O mesmo vale entre recebedores. Se a lista de **qualquer outro** destino da restauração não foi
provada, pedido anterior à liberação não cobra no destino atual, mesmo que ele busque pela chave
(`outro_recebedor_sem_prova`). No prazo ele vence com `pedido_expirou_sem_cobranca`, ou fica com uma
pessoa se o provedor atual não busca pela chave.
Passe em `destinos` todo recebedor que a empresa usou desde o ponto restaurado: o que ficar de fora
não é conferido, e a confirmação do passo 5 é a trava contra isso.

Pular os passos não faz sair cobrança: sem a conferência concluída da última restauração, este módulo
só lê, com o alerta `cobranca_espera_liberacao`.

## Testes

`core/pagamentos/tests/` cobre as regras puras e as chamadas ao provedor. O ensaio com o pedido de
verdade está em `core/kernel/tests/test_pagamentos.py`, porque este módulo não pode importar o kernel.
