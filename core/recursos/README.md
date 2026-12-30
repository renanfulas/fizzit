# core/recursos

Camada 6 do core (ADR-78): estoque por local e reserva atômica ligada à revisão do pedido (ADR-20,
ADR-51). Regras gerais em [`core/AGENTS.md`](../AGENTS.md).

O módulo não lê catálogo, pedido nem cobrança. O kernel confere o catálogo e o estado do pedido, e
quem conduz a cobrança registra aqui a abertura e o desfecho dela.

## Api (`core.recursos.api`)

| Função | Quando chamar |
| --- | --- |
| `gravar_recurso(tx, local, item, controle, *, esperada, autor)` | Cadastrar o item no local ou trocar o controle e o saldo |
| `ler_recurso(tx, local, item)` | Ver controle, reservado, `livre`, `falta` e versão |
| `reservar(tx, loja, pedido, revisao, itens, *, expira_em, agora)` | Confirmação da revisão |
| `abrir_cobranca(tx, pedido, revisao, cobranca, *, expira_em, agora)` | Na transação que grava a intenção de cobrar; troca o prazo da reserva pelo do pagamento |
| `encerrar_cobranca(tx, pedido, revisao, cobranca, desfecho)` | Depois de consultar o provedor: `fechada` ou `paga` |
| `liberar(tx, pedido, revisao, motivo, *, agora)` | Vencimento, recusa, cancelamento ou revisão nova |
| `consumir(tx, pedido, revisao, *, agora)` | Início do preparo: baixa o saldo |
| `conferir_saldo_da_reserva(tx, pedido, revisao)` | Trava a reserva ativa e seus recursos para conferir saldo físico antes de aceitar ou iniciar preparo |
| `vencidas(tx, *, agora, limite, apos=None)` | Tarefa de vencimento: o que passou do prazo, com a situação da cobrança |
| `ler_reserva(tx, pedido, revisao)` | A reserva ativa da revisão ou a última encerrada |

- Toda função recebe a transação do ponto de entrada (ADR-82). `ReservaNegada` e `RecursoMudou` não
  mudam nada; exceção é uso errado.
- `agora` e os prazos vêm de quem chama, da configuração da loja. Não há valor padrão.
- Autorizar é de quem chama, antes.

## Regras

- **Tudo ou nada.** `reservar` trava os recursos em ordem de local e item, decide e soma por
  atualização condicional. Quem disputa a última unidade espera e recebe `indisponivel`.
- **Uma reserva ativa por pedido.** Repetir a revisão devolve a que existe, sem renovar o prazo;
  outra revisão exige soltar a anterior. Depois de solta, reservar de novo cria outra reserva: é o
  caminho do pagamento tardio. Conferir se o pedido ainda pode avançar é do kernel.
- **Consumido é o fim do pedido aqui.** Depois de `consumir`, reservar a mesma revisão ou outra dá
  `encerrada`: pela ADR-122, pedido em preparo não se edita, e mudar é cancelar e fazer outro. Um
  índice único repete a regra. Repetir `consumir` devolve a mesma reserva e não baixa de novo.
- **O relógio não solta nada.** Vencida, a reserva continua presa até alguém chamar `liberar`.
- **Cobrança aberta segura sempre**, seja qual for o motivo, e um `CHECK` da tabela repete a regra.
  Tempo esgotado e resultado desconhecido não são desfecho. Reserva paga só sai por `cancelamento` e
  não aparece em `vencidas`: quem cancela um pedido pago precisa chamar `liberar`.
- **Cobrança fechada não reabre** na mesma reserva, nem depois de trocada por outra. Se o provedor
  mostrar como paga uma cobrança que não é a atual, `encerrar_cobranca` responde
  `cobranca_divergente` e nada muda: a C2.5 trata como exceção, com alerta e devolução. No pagamento
  tardio, a reserva nova recebe `abrir_cobranca` e `encerrar_cobranca(paga)` com o id da cobrança já
  paga; sem isso, ela vence como qualquer outra.
- **Modos.** `PorQuantidade` conta unidades e desconta o estoque de segurança; `PorDisponibilidade`
  é disponível ou esgotado; `SemControle` sempre atende. O reservado é somado em todos.
- **Item sem cadastro no local é `indisponivel`.** Para vender sem controle, cadastre `SemControle`.
- **Esgotado aqui vale para o local**, e portanto para todas as lojas que ele abastece; o do catálogo
  vale para uma loja e marca. Os dois precisam permitir a venda.
- **Um local por item.** Com vários locais, o item sai inteiro do primeiro, em ordem de id, que o
  cobre. Não divide entre locais.
- **Contagem.** `esperada` é a versão vista antes de contar; uma saída no meio, em qualquer modo, a invalida. Contagem
  menor que o reservado é aceita, para não seguir vendendo o que não existe, e aparece em `falta`:
  quem chama avisa a equipe.
- Antes de aceitar ou iniciar o preparo, quem conduz o pedido confere o saldo físico nos mesmos
  locais da reserva (`conferir_saldo_da_reserva`). Unidades já reservadas para o pedido
  não disputam o saldo livre para venda. Uma contagem insuficiente ou esgotamento impede começar.
  A conferência olha um pedido só; o kernel nega o aceite também quando `falta` é maior que zero.

## Tabelas (`migrations/core/202612260100_claude_recursos.sql`)

| Tabela | Uma linha por |
| --- | --- |
| `core.recursos_item` | item num local de estoque |
| `core.recursos_ajuste` | cadastro ou ajuste feito por pessoa ou rotina (trilha) |
| `core.recursos_reserva` | reserva de uma revisão |
| `core.recursos_reserva_linha` | item reservado e o local de onde sai |

`pedido_id` não tem chave estrangeira: a tabela do pedido é do kernel, camada acima.

## O que ainda não existe

- Agenda de profissional e outros recursos com horário.
- Local cuja fonte da verdade é um sistema externo: falta decidir como o saldo de lá se combina com
  o reservado daqui.
- A tarefa que chama `vencidas`. A reserva com cobrança já é resolvida pela varredura de
  [`core/pagamentos`](../pagamentos/README.md), que consulta o provedor e alerta no prazo (ADR-51).

## Testes

`python -m pytest core/recursos -q`, com Postgres.
