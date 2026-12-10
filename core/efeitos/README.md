# core/efeitos

Camada 7 do core (ADR-78): operações externas duráveis, outbox por classe, sequência por
destinatário, registro de uso e trava de efeitos por conta (ADR-15, ADR-50, ADR-53, ADR-58, ADR-68,
ADR-79). Regras gerais em [`core/AGENTS.md`](../AGENTS.md); sessão e cifra em
[`core/base/README.md`](../base/README.md). Eventos de domínio pela outbox ainda não existem.

Tabelas (migration `202612101000_claude_efeitos_outbox.sql`, RLS forçada e classe em cada coluna):
`core.efeitos_operacao` (intenção, chave, sequência, estado, carga cifrada), `core.efeitos_sequencia`
(último número por destinatário), `core.efeitos_uso` e `core.efeitos_trava`.

## Registro (na transação de quem muda o estado)

`registrar_operacao(tx, chave, pedido)` chama `exigir_chave_da_transacao` e grava, na transação
recebida, a intenção, a chave de idempotência (`fz-<id>`, fixa para sempre), o número de sequência
do destinatário, a carga cifrada com a chave da conta (dado associado: tabela, linha e campo) e o
uso. Se quem chama desfaz a transação, tudo some junto, inclusive o número de sequência.

- `PedidoDeOperacao` valida na construção e de novo no registro: `origem` em `[a-z0-9:._-]` (até
  256), `acao` e `agregado.tipo` em `[a-z_]`, revisão e versão inteiras não negativas, precondições
  só `str` (`[a-z0-9:._-]`, até 128), `int` ou `bool` (até 32 chaves), versão de controle só e
  obrigatória no `conversacional`, destinatário UUID opaco (nunca telefone), carga `bytes` até
  1 MiB. Fora disso, `PedidoInvalido` com mensagem que cita só o campo.
- Deduplicação por `(conta, origem)`, com trava consultiva da origem na transação: a mesma origem
  com o mesmo pedido devolve a operação existente (`nova=False`, estado atual), sem gravar outra
  operação nem outro uso, inclusive em transações concorrentes. Pedido diferente (a carga é
  comparada decifrada; `True` e `1` são precondições diferentes) levanta `ConflitoDeOrigem`.
- Sequência por `(conta, destinatario)`: a linha de `core.efeitos_sequencia` fica travada até o fim
  da transação do registro, então números do mesmo destinatário saem em ordem de confirmação, sem
  buraco nem repetição.
- O id de correlação do span atual vai para a coluna `correlacao` (ADR-85).

## Despacho (worker do `bootstrap/`, ADR-89)

Por conta, a cada volta: `admitir(tx)` numa transação curta; `executar(tentativa)` sem transação
nem conexão; `concluir(tx, tentativa, desfecho)` noutra transação curta. O despachante não guarda
conexão, engine nem trava entre chamadas.

1. **Admissão** (`pg_try_advisory_xact_lock` por conta: um segundo despachante na mesma conta não
   admite nada naquela volta, e a trava some no commit, antes da rede):
   1. tentativa com prazo `em_voo` vencido: envio vira `desconhecida` com alerta
      `resultado_desconhecido`; leitura vencida só libera a operação para ler de novo;
   2. `desconhecida` com prazo de reconciliação vencido e sem leitura em voo vira `escalada`, com
      alerta `prazo_de_reconciliacao`, nunca reenviada;
   3. cabeça de cada destinatário (menor sequência em `pendente`, `em_voo` ou `desconhecida`) e as
      operações sem destinatário. `em_voo` e leitura em voo seguram; `proxima_em` no futuro
      segura; `pendente` vira envio (se a conta não está travada) e `desconhecida` vira leitura;
   4. envio: o `ConferenteDePrecondicoes` confere na mesma transação; motivo devolvido deixa a
      operação `bloqueada` (motivo curto `[a-z_]`), alerta `precondicao_invalida`, e a fila do
      destinatário segue na mesma volta. Valendo, a operação fica `em_voo` com um id de tentativa
      novo e prazo `em_voo`. Até `lote` tentativas por volta.
2. **Execução**: `ENVIAR` chama `provedor.executar`; `RECONCILIAR` só `provedor.reconciliar`.
   `EfeitoRecusado` vira recusa (definitiva ou transitória); qualquer outra exceção e resposta sem
   id utilizável viram resultado desconhecido; leitura que falha é indeterminada. Só o tipo conta:
   a mensagem da exceção é descartada. Span `efeitos.executar` com módulo, etapa, operação, id da
   operação, conta e resultado.
3. **Conclusão**: só vale para a tentativa vigente (id de tentativa na linha); conclusão tardia de
   despachante que caiu é ignorada.

| Desfecho | Novo estado | Alerta |
| --- | --- | --- |
| Envio aceito, ou leitura `EFETIVADO` | `aceita`, com `id_externo` | — |
| Recusa definitiva | `falhou`, com motivo | `recusado` |
| Recusa transitória | `pendente`, mesma chave, depois de `espera`; segura a fila | — |
| Tempo esgotado ou exceção | `desconhecida`, prazo `relogio() + prazo_de_reconciliacao`, leitura depois de `espera` | `resultado_desconhecido` |
| Leitura `NAO_EFETIVADO` | `pendente`; reenvia com a mesma chave depois de conferir de novo | — |
| Leitura `INDETERMINADO` | segue `desconhecida`; lê de novo depois de `espera` | — |

`situacao(tx, id)` e `listar_pendencias(tx)` (`desconhecida` e `escalada`) tornam o resultado
desconhecido observável. A sequência ordena admissão e envio, não a exibição ao cliente (ADR-79).

## Trava da conta (ADR-53)

`travar_efeitos(tx, motivo)` (idempotente, mantém o primeiro motivo), `liberar_efeitos(tx)` e
`efeitos_travados(tx)`. Travada, a conta registra normalmente e a reconciliação por leitura segue;
nenhum envio dela é admitido. Outras contas não são afetadas.

## Privacidade

A carga é dado pessoal: só cifrada no banco, fora do `repr` de pedido, efeito e tentativa, e nunca
em alerta, span, log ou mensagem de erro. `id_externo` pode ser um WAMID, que embute o telefone:
fica inteiro na coluna (classe `pessoal`) para reconciliação, fora do `repr` e de alerta e span
(ADR-97). O módulo não loga; alertas só pelo `alertar` injetado, com motivo, conta, id da operação,
ação e classe.

## Limites e pendências

- Sem consulta confiável no provedor (o Chatwoot no modo transporte, enquanto `source_id` e
  `echo_id` não forem ensaiados, ADR-96 condição 1), o conector deve responder `INDETERMINADO`: a
  operação escala no prazo e nunca é reenviada sozinha.
- O alerta é emitido no fim de `admitir`/`concluir`, antes do commit de quem chama: se a transação
  for desfeita depois, a transição é refeita na volta seguinte e o alerta pode repetir.
- Políticas de cobrança, preparo e despacho (F2/F3, ADR-90) não estão aqui: o conferente do dono
  do agregado decide as precondições. Nenhum worker do `bootstrap/` liga o despachante ainda.
