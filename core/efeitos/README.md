# core/efeitos

Camada 7 do core (ADR-78): operações externas duráveis, outbox por classe, sequência por
destinatário, registro de uso, trava de efeitos por conta e restauração depois de um restore do
banco (ADR-15, ADR-50, ADR-53, ADR-58, ADR-60, ADR-68, ADR-79). Regras gerais em
[`core/AGENTS.md`](../AGENTS.md); sessão e cifra em [`core/base/README.md`](../base/README.md).
Eventos de domínio pela outbox ainda não existem.

Tabelas (migration `202612101000_claude_efeitos_outbox.sql`, RLS forçada e classe em cada coluna):
`core.efeitos_operacao` (intenção, chave, sequência, estado, carga cifrada), `core.efeitos_sequencia`
(último número por destinatário), `core.efeitos_uso` e `core.efeitos_trava`. Alertas duráveis em
`core.efeitos_alerta` (migration `202612101330_claude_efeitos_alerta.sql`, issue #63).

## Registro (na transação de quem muda o estado)

`registrar_operacao(tx, chave, pedido)` chama `exigir_chave_da_transacao` e grava, na transação
recebida, a intenção, a chave de idempotência (`fz-<id>`, fixa para sempre), o número de sequência
do destinatário, a carga cifrada com a chave da conta (dado associado: tabela, linha e campo) e o
uso. Se quem chama desfaz a transação, tudo some junto, inclusive o número de sequência.

- `PedidoDeOperacao` valida na construção e de novo no registro: `origem` em `[a-z0-9:._-]` (até
  256), `acao` e `agregado.tipo` em `[a-z_]`, revisão e versão inteiras não negativas, precondições
  só `str` (`[a-z0-9:._-]`, até 128), `int` ou `bool` (até 32 chaves), versão de controle só e
  obrigatória no `conversacional`, que só aceita agregado `conversa` (o conferente do controle é
  da conversa; achado A3 do #69), destinatário UUID opaco (nunca telefone), carga `bytes` até
  1 MiB. Fora disso, `PedidoInvalido` com mensagem que cita só o campo.
- Deduplicação por `(conta, origem)`, com trava consultiva da origem na transação: a mesma origem
  com o mesmo pedido devolve a operação existente (`nova=False`, estado atual), sem gravar outra
  operação nem outro uso, inclusive em transações concorrentes. Pedido diferente (a carga é
  comparada decifrada; `True` e `1` são precondições diferentes) levanta `ConflitoDeOrigem`.
  Depois que a carga saiu pelo prazo (ver "Retenção da carga"), comparam-se os outros campos.
- Sequência por `(conta, destinatario)`: a linha de `core.efeitos_sequencia` fica travada até o fim
  da transação do registro, então números do mesmo destinatário saem em ordem de confirmação, sem
  buraco nem repetição.
- O id de correlação do span atual vai para a coluna `correlacao`, e o `traceparent` dele para a
  coluna `traceparent` (ADR-85, C0.7b); o registro abre o span `efeitos.registrar`. O despachante
  retoma esse contexto em `executar` (`Tentativa.traceparent`), então o envio cai no mesmo trace
  da entrada, da fila e do turno.

## Despacho (worker do `bootstrap/`, ADR-89)

Por conta, a cada volta: `admitir(tx)` numa transação curta; `executar(tentativa)` sem transação
nem conexão; `concluir(tx, tentativa, desfecho)` noutra transação curta. O despachante não guarda
conexão, engine nem trava entre chamadas.

`chaves(conta)` **não pode fazer I/O**: roda com a transação de admissão aberta. O `bootstrap/`
resolve as chaves antes e entrega um mapa em memória.

1. **Admissão**:
   1. a chave da conta é resolvida e conferida (`exigir_chave_da_transacao`) antes de tudo; se
      falhar, a volta termina sem mudar nenhuma operação; a única escrita é o alerta
      `chave_indisponivel` da conta (sem operação), sujeito à janela de silêncio;
   2. `pg_try_advisory_xact_lock` por conta: um segundo despachante na mesma conta não admite nada
      naquela volta, e a trava some no commit, antes da rede;
   3. tentativa com prazo `em_voo` vencido: envio vira `desconhecida` com alerta
      `resultado_desconhecido` e só é lido depois da `carencia` (padrão `espera`); leitura `NAO_EFETIVADO`
      antes do fim da carência vale como indeterminada. Leitura vencida só libera a operação;
   4. `desconhecida` com prazo de reconciliação vencido e sem leitura em voo vira `escalada`, com
      alerta `prazo_de_reconciliacao`, nunca reenviada;
   5. cabeça de cada destinatário (menor sequência em `pendente`, `em_voo` ou `desconhecida`) e as
      operações sem destinatário. `em_voo` e leitura em voo seguram; `proxima_em` no futuro
      segura; `pendente` vira envio (se a conta não está travada) e `desconhecida` vira leitura.
      A elegibilidade é filtrada no SQL antes do `LIMIT` do lote;
   6. envio: o `ConferenteDePrecondicoes` confere na mesma transação, dentro de um ponto de
      salvamento; motivo devolvido deixa a operação `bloqueada` (motivo curto `[a-z_]`), alerta
      `precondicao_invalida`, e a fila do destinatário segue na mesma volta. Exceção do
      conferente (inclusive erro de SQL) desfaz só o que ele fez: a operação não é admitida nem
      barrada, recua pela `espera` com o alerta `conferente_indisponivel`, e as outras filas
      seguem. Para o `conversacional`, o conferente compara `versao_controle` (ADR-58). Valendo,
      a operação fica `em_voo` com um id de tentativa novo e prazo `em_voo`;
   7. a carga é decifrada com a chave da volta. Se não abre, só é defeito da linha
      (`falhou`, motivo `carga_ilegivel`) quando a mesma chave abre outra carga da conta; senão a
      volta para com `chave_indisponivel`, sem marcar nada. Até `lote` tentativas por volta.
2. **Execução**: com o prazo em voo já vencido, não chama a rede (`NAO_TENTADO`, a operação volta
   como estava). `Efeito.prazo` leva esse prazo ao provedor, cujo tempo-limite de rede precisa
   terminar antes dele com folga (menor que `em_voo` menos a margem de relógio): depois dele, outro
   despachante pode ler e reenviar. `ENVIAR` chama `provedor.executar`; `RECONCILIAR` só `provedor.reconciliar`.
   `EfeitoRecusado` vira recusa (definitiva ou transitória); qualquer outra exceção e resposta sem
   id utilizável viram resultado desconhecido; leitura que falha é indeterminada. Só o tipo conta:
   a mensagem da exceção é descartada. Sem vaga no pool de chamadas (teto da conta ou global),
   nada é chamado: `NAO_TENTADO` com alerta `pool_esgotado` (ver "Pool de chamadas" em "Limites e
   pendências").
   Span `efeitos.executar` com módulo, etapa, operação, id da operação, conta e resultado.
3. **Conclusão**: só vale para a tentativa vigente (id de tentativa na linha); conclusão tardia de
   despachante que caiu é ignorada.

| Desfecho | Novo estado | Alerta |
| --- | --- | --- |
| Envio aceito, ou leitura `EFETIVADO` | `aceita`, com `id_externo` | — |
| Envio aceito com id fora do contrato: contém WAMID real (issue #67) ou tem forma de telefone (ADR-100) | `aceita`, sem `id_externo` (o valor é descartado): o efeito saiu e não se repete, nem com leitura `NAO_EFETIVADO` depois | `id_externo_fora_do_contrato` |
| Envio aceito com id vazio ou acima de 512 caracteres | `desconhecida`, como o tempo esgotado: lê antes de repetir | `resultado_desconhecido` |
| Leitura `EFETIVADO` com id fora do contrato (WAMID real ou forma de telefone) | `aceita`, sem `id_externo` (o valor é descartado) | `id_externo_fora_do_contrato` |
| Recusa definitiva | `falhou`, com motivo (o código do canal, com `_` no lugar de `-`: `conversa_inexistente`, `conversa_de_outro_contato`, `conversa_mudou`) | `recusado`; `conversa_de_outro_contato` tem alerta com esse nome (risco de mandar dado à pessoa errada) |
| Recusa `conversa_mudou` de uma operação conversacional, com a porta `RefazResposta` ligada | `falhou`, motivo `conversa_mudou` | nenhum, se `refazer` devolve `True`; senão `recusado` |
| Recusa transitória | `pendente`, mesma chave, depois de `espera`; segura a fila | — |
| Tentativa sem efeito número `maximo_de_recusas` (padrão 10), ou depois de `prazo_de_recusas` desde a primeira; contam a recusa transitória e a leitura `NAO_EFETIVADO` que devolveria a operação a pendente | `escalada`, motivo `recusas_esgotadas`; a fila segue | `recusas_esgotadas` |
| Tempo esgotado ou exceção | `desconhecida`, prazo `relogio() + prazo_de_reconciliacao`, leitura depois de `espera`, carência até `relogio() + carencia` | `resultado_desconhecido` |
| Envio sem vaga seguido por `prazo_sem_vaga` (padrão: `prazo_de_recusas`) desde a primeira vez (#158) | `escalada`, motivo `sem_vaga_esgotada`; a fila segue. Qualquer tentativa que teve vaga zera a contagem | `sem_vaga_esgotada` (da operação) |
| Leitura `NAO_EFETIVADO` antes da carência (envio vencido ou tempo esgotado) | segue `desconhecida`, como indeterminada | — |
| Leitura `NAO_EFETIVADO` com a chamada de envio abandonada ainda viva (mesmo processo, issue #132) | segue `desconhecida`, como indeterminada, até a chamada terminar; no prazo de reconciliação escala | `prazo_de_reconciliacao`, se escalar |
| Sem vaga no pool de chamadas, no envio ou na leitura (issue #133) | volta como estava (`pendente` ou `desconhecida`, prazo de reconciliação intacto) e tenta de novo depois da `espera`; nada foi chamado, então repete direto, sem ler antes | `pool_esgotado` (da conta) |
| Leitura `NAO_EFETIVADO` depois da carência | `pendente`; reenvia com a mesma chave depois de conferir de novo; conta no teto acima | — |
| Leitura `INDETERMINADO` | segue `desconhecida`; lê de novo depois de `espera` | — |

**Resposta que caiu porque a conversa mudou (C0.21; ADR-110).** `Despachante(refaz=...)` recebe a porta
`RefazResposta`, do dono da resposta. `refazer(tx, origem)` roda na transação que encerra a operação,
dentro de um ponto de salvamento: devolver as mensagens e encerrar a resposta confirmam juntos. Só a
recusa definitiva `conversa_mudou` de operação conversacional passa por ela; resultado desconhecido e
aviso transacional, nunca. A resposta nova é outra operação, com origem e chave próprias.

`agregados_em_aberto(tx, tipo=, precondicao=)` lista os agregados com operação não terminada
(`pendente`, `em_voo` ou `desconhecida`) que registrou essa precondição verdadeira.

`situacao(tx, id)`, `listar_pendencias(tx)` (`desconhecida` e `escalada`) e `listar_falhas(tx)`
(`falhou` e `bloqueada`) tornam o resultado observável; cada `SituacaoDaOperacao` traz
`alertas_pendentes`, o número de alertas dela gravados e ainda não entregues. A sequência ordena
admissão e envio, não a exibição ao cliente (ADR-79).

## Decisão sobre a operação escalada (ADR-131, #137)

Escalada, a operação não anda sozinha. `listar_escaladas(tx, acao=)` mostra o que espera, e uma pessoa
decide. Quem pode decidir é conferido e registrado pelo módulo dono da ação, na mesma transação; para
mensagem, é `core/envio`.

- `reenviar_escalada(tx, id, acao=, desde=)` devolve a operação a `pendente`, com a mesma chave, as
  contagens de recusa zeradas e `da_restauracao` desligado. A admissão confere tudo de novo. Se falhar
  outra vez, escala e alerta outra vez. Com a conta travada, levanta `EfeitosTravados`.
- `descartar_escalada(tx, id, acao=, desde=)` a encerra como `bloqueada`, com motivo `descartada`.
- `desde` é a data que a lista trouxe. Se a operação mudou depois, as duas levantam `EscaladaMudou` e
  nada muda: decisão repetida ou atrasada não vale para uma escalada nova.
- `OperacaoEscalada.pode_ter_saido` é falso só quando se sabe que nada saiu (`recusas_esgotadas`,
  `sem_vaga_esgotada`, `restauracao_nao_efetivada`). Nos outros casos, reenviar pode repetir o efeito.
  A coluna `saida_incerta` guarda essa dúvida no reenvio e nunca é desligada: uma recusa posterior não
  diz nada sobre a tentativa que pode ter saído.
- O reenvio e o início da restauração se serializam pela mesma trava, para a operação não voltar à
  fila sem a restauração a ver. O reenvio confirmado antes de uma trava por incidente espera a
  liberação, como qualquer operação pendente.
- A reenviada volta com a sequência antiga, à frente das outras do destinatário. Se já há uma tentativa
  em aberto para ele, ela espera (ADR-79).

## Status de entrega depois do aceite (ADR-116, #204)

O provedor pode aceitar a mensagem e recusá-la depois. Com `LimitesDoDespacho.acompanhamento`
(`acoes`, `intervalos`, `prazo`) e a porta `LeitorDeStatusDoEfeito`, a operação de uma dessas ações
que termina `aceita`, por envio ou por reconciliação, agenda a releitura **na mesma transação**. O
worker a faz em três passos, como o despacho: `reservar_leituras_de_status(tx)` (curta, até `lote_da_releitura`,
por `em_voo`, `FOR UPDATE SKIP LOCKED`), `ler_status(leitura)` sem transação, com o tempo-limite do
despacho, e `concluir_leitura_de_status(tx, leitura, lido)` (curta, com o alerta na mesma
transação). A operação continua `aceita`: nada é reenviado, porque uma pessoa pode reenviar pelo
painel do canal.

Por padrão, a primeira leitura sai 10 s depois do aceite; os intervalos seguintes são 30 s, 1, 2 e
5 min, e há uma leitura no fim do prazo de 10 min.

| Leitura | O que acontece | Alerta |
| --- | --- | --- |
| `falhou`, a qualquer momento | grava o status e o código (só dígitos) e para | `falha_na_entrega`, uma vez |
| `entregue` ou `lida` | grava e para | — |
| `enviada` ou indeterminada antes do prazo | lê de novo, com recuo | — |
| `enviada` no fim do prazo | para | — |
| Indeterminada no fim do prazo, mesmo depois de `enviada` | para | `entrega_sem_leitura` |
| Sem vaga no pool de chamadas | volta depois de `espera`; a do fim continua sendo a do fim | `pool_esgotado` (da conta) |
| Ninguém conclui: passou `tolerancia` (2 min) do prazo, visto vencido pela vigia há `tolerancia` | a vigia (`vigiar_leituras_de_status`) encerra | `entrega_sem_leitura` |

Exceção do leitor, `id_externo` ausente (descartado por ter forma de telefone ou de WAMID) e carga
que não abre contam como leitura indeterminada. `situacao(tx, id)` traz `status_de_entrega` e
`codigo_da_falha`. A trava de efeitos não segura a releitura: ler não tem efeito.

**Depois de uma parada**, há acompanhamento vencido que ninguém teve chance de ler. A vigia conta a
`tolerancia` desde a primeira vez que este processo o viu vencido (`VencidosDaVigia`, em memória,
por conta), e nesse tempo a releitura faz a leitura final. Volta que falha ou demora não reinicia a
conta, então o que já tinha sido visto vencido antes de o banco cair não ganha outra espera. Um processo que caia antes de completar esse tempo, toda vez, não encerra nada pela vigia;
uma fila que a releitura não esvazie nele é encerrada como sem leitura.

As leituras saem em série, então cada volta reserva no máximo `lote_da_releitura`: quem vence no
meio de um lote espera o atual e o dele, e os dois cabem na `tolerancia` (3 leituras, com o
tempo-limite de 20 s). Com o lote cheio, a volta seguinte sai sem esperar.

A vigia roda fora da etapa de leitura: é ela que alerta quando a etapa para, falha a cada volta ou
não consegue vaga. Um `falhou` lido atrasado ainda alerta, mesmo depois de o acompanhamento ter
encerrado. Envios aceitos antes da migration que cria o acompanhamento não são relidos.

**Limites aceitos (ADR-116), revistos na P0.2 antes do primeiro cliente real:** falha que chega
depois do prazo não é vista, e `enviada` parada não alerta.

## Alertas duráveis (issue #63)

Toda transição que alerta (tabelas acima, mais `precondicao_invalida`, `conferente_indisponivel`,
`chave_indisponivel` e `pool_esgotado`) grava o alerta em `core.efeitos_alerta` **na mesma transação**, sem chamar o
coletor. Desfeita a transação, o alerta some com a transição; confirmada, ele sobrevive ao coletor
fora do ar e fica em `listar_alertas_pendentes(tx)`. Depois do commit, o worker entrega em três
passos, como o despacho (ADR-89):

1. `Despachante.reservar_alertas(tx)`, transação curta: até `lote` alertas sem reserva vigente
   recebem `entrega_ate = agora + em_voo` (`FOR UPDATE SKIP LOCKED`); o worker confirma.
2. `Despachante.entregar_alertas(alertas)`, **sem transação nem conexão**: chama o `alertar`
   injetado para cada um, com disjuntor: na primeira exceção da rodada (o tipo importa, a
   mensagem é descartada) aquele alerta conta em `alertas_nao_entregues` e é adiado, e os
   restantes não são tentados (`nao_tentados`), para não martelar um coletor fora do ar.
3. `Despachante.confirmar_alertas(tx, entrega)`, transação curta: grava `entregue_em` dos
   entregues (idempotente: confirmar de novo não muda nada), adia por `espera` os que falharam e
   devolve à fila, sem contar tentativa, os não tentados.

Entrega pelo menos uma vez: worker que cai entre a reserva e a confirmação deixa o alerta reservado
até `entrega_ate`; depois ele é reentregue com o mesmo `Alerta.id` (UUIDv7), que é a chave de
idempotência do coletor. Alerta da conta sem operação (`chave_indisponivel` e `pool_esgotado`) não
se repete enquanto o anterior não for entregue (índice único parcial) nem durante a janela de
silêncio depois da entrega (`LimitesDoDespacho.silencio_da_conta`, padrão 15 min; `None` desliga):
a chave fora do ar ou o pool cheio não gravam uma linha por volta. O alerta só leva conta, módulo, motivo, id da
operação, ação e classe; nunca carga, `id_externo`, telefone nem mensagem de erro.

**Para outros módulos (reuso pelo `bootstrap/`):** a `api` expõe o mesmo padrão sem o despachante:
`registrar_alerta(tx, modulo=, motivo=, referencia=, acao=, classe=, agora=, silencio=)` na
transação da transição (códigos `[a-z_]` e referência UUID; qualquer outra coisa levanta
`ValueError`). Com referência, cada chamada grava um alerta; `enquanto_pendente=True` devolve o que ainda
espera entrega para o mesmo módulo, motivo e referência (quem chama serializa). `motivo` é um código do catálogo do módulo (um `StrEnum` como `MotivoDoAlerta`),
nunca texto livre, nome, telefone ou mensagem de erro; no módulo `efeitos` só valem os valores de
`MotivoDoAlerta`, e linha antiga fora dele é entregue como `motivo_desconhecido`. Depois vêm
`reservar_alertas(tx, modulo=, agora=, reserva=, limite=)`, `entregar_alertas(alertas, coletor,
id_de=)` sem transação, `confirmar_alertas(tx, entrega, modulo=, agora=, espera=)` (só toca
alertas do `modulo`; ids que não são `UUID` levantam `ValueError`) e
`listar_alertas_pendentes(tx, modulo=None)`. O `Turnos` de `core/conversas` (camada 1) e a entrada
(camada 5) podem importá-la; cada um filtra pelo seu `modulo`.

## Retenção da carga (ADR-130, issue #230)

A carga é o texto que foi ao cliente. `apagar_cargas_vencidas(tx, agora=, prazo=, lote=)` apaga a das
operações da conta terminadas há mais de `prazo`, contado de `atualizada_em` e conferido também no
relógio do banco; `ha_carga_vencida(tx, antes=)` mostra o atraso. O `bootstrap/` roda as duas com o
prazo da mensagem do cliente (90 dias por padrão), de hora em hora.

- **A linha fica**, com origem, chave, estado, uso e `id_externo`: sem ela, o mesmo pedido viraria
  outro envio (critério 4). Ficam também a conversa (`agregado_id`) e o `destinatario`, pseudônimo que
  a chave da conta religa à pessoa; os dois saem com a exclusão de conta (#134).
- **Só perde a carga** a operação `aceita`, `falhou` ou `bloqueada` sem entrega acompanhada. O
  `CHECK` `efeitos_operacao_sem_carga_ck` recusa o resto, então operação sem carga nunca volta à fila.
- **A `escalada` conserva a carga** até alguém decidir sobre ela (ADR-131); descartada, o prazo começa
  a contar. Sem decisão, não tem prazo nem conta como atraso; resolver antes do primeiro cliente real
  (#230).

## Trava da conta (ADR-53)

`travar_efeitos(tx, motivo)` (idempotente, mantém o primeiro motivo), `liberar_efeitos(tx)` e
`efeitos_travados(tx)`. Travada, a conta registra normalmente e a reconciliação por leitura segue;
nenhum envio dela é admitido. Outras contas não são afetadas. O motivo `restauracao` é reservado:
`travar_efeitos` o recusa (`ValueError`) e `liberar_efeitos` não solta a trava dele
(`RestauracaoEmCurso`); ver a seção seguinte. `liberar_efeitos` é um único `DELETE` condicional
(`motivo <> 'restauracao'`), nunca ler e depois apagar: em `READ COMMITTED`, uma restauração
iniciada por outra conexão entre as duas instruções teria a trava dela apagada (teste com duas
conexões em `test_restauracao.py`).

Com a restauração em curso, `travar_efeitos` com outro motivo levanta `RestauracaoEmCurso` (#137,
M3). A conta tem uma trava só; engolir o incidente faria `concluir_restauracao` soltar os efeitos
com ele aberto. Quem trava por incidente repete depois que a restauração for concluída.

## Marca do banco (ADR-118)

`admitir(tx, marca_externa=)` compara a marca da conta (`core.efeitos_marca`) com a que o
`bootstrap/` guarda fora do banco. Banco atrás dela, ou `SEM_REGISTRO_DA_MARCA` com envio já
feito: a volta só lê, como na trava, e alerta `marca_do_banco_divergente`. Admitido um envio, a
marca soma um e vai em `Tentativa.marca`, que quem chama grava fora **depois do commit e antes de
executar**. `alinhar_marca` só é chamada pela liberação da restauração. `marca_externa=None`
desliga a conferência e é só para teste do kernel.

## Restauração depois de um restore (C0.8, parcial; ADR-53, ADR-60, ADR-75)

Restaurar o banco devolve a outbox a um ponto anterior ao que os provedores já viram: um item que o
banco mostra `pendente` pode já ter saído. Reenviar às cegas repete o efeito (critério 4). Por isso,
antes de qualquer worker, o `bootstrap/` (`bootstrap/restauracao.py`) chama, por conta:

1. `iniciar_restauracao(tx, agora=, limites=)`: **na mesma transação**, trava os efeitos com o
   motivo reservado `restauracao` e põe todo item `pendente`, `em_voo` ou `desconhecida` em
   `desconhecida` com `motivo = 'restauracao'` e `da_restauracao` ligado, sem tentativa em voo,
   prazo de reconciliação recomeçado em `agora` (o do banco restaurado é do passado) e carência de
   `max(carencia, em_voo)` antes de a leitura `NAO_EFETIVADO` valer. `aceita`, `falhou` e `bloqueada` ficam como
   estão. A `escalada` segue à espera de uma pessoa, mas perde a garantia de que nada saiu
   (`saida_incerta`): ela pode ter sido reenviada depois do ponto (ADR-131). **Obrigatório depois de cada restore, mesmo com a trava já posta**: repetir marca de novo
   tudo o que está em aberto, com prazos novos, e troca o id da restauração, o que invalida o recibo
   já emitido. Num segundo restore, para um ponto em que a trava já existia, o item `pendente` pode
   ter saído depois da liberação anterior. Repetir sem outro restore também é seguro; o preço é a
   resposta registrada durante a trava escalar, se não saiu, em vez de sair sozinha.
   Conta que já tem trava de **outro** motivo (um incidente, por exemplo) levanta
   `TravaDeOutroMotivo`, sem mudar nada: a restauração não herda nem substitui essa trava, e uma
   pessoa a solta de forma explícita (`liberar_efeitos`) antes de repetir o início. A gravação da
   trava só troca a da própria restauração, então uma posta por outra conexão no meio do início
   também recusa.
2. O despachante **só lê** enquanto a conta está travada. A conclusão tardia de uma tentativa do
   processo antigo é ignorada (o id de tentativa foi limpo). `EFETIVADO` fecha o item como `aceita`
   (o efeito não se repete); `NAO_EFETIVADO` depois da carência escala com `motivo =
   'restauracao_nao_efetivada'` e alerta `restauracao_nao_efetivada`; `INDETERMINADO` segue até o
   prazo e escala com `prazo_de_reconciliacao`. **Nada devolve sozinho um item da restauração a
   `pendente`**: a leitura `NAO_EFETIVADO` pula `_tentar_de_novo` e o `CHECK` da tabela recusa o item
   em `pendente` ou `em_voo` enquanto `da_restauracao` está ligado. Só a decisão de uma pessoa sobre o
   escalado o desliga (`reenviar_escalada`), e só depois de a conta ser liberada.
3. `situacao_da_restauracao(tx)`: `em_curso`, `a_reconciliar` (itens ainda desconhecidos) e
   `escaladas`.
4. `concluir_restauracao(tx, recibo)`: solta a trava se, e só se, a conta está em restauração
   (`RestauracaoNaoIniciada`), há o recibo do diário **desta** conta e **desta** restauração
   (`ExclusoesNaoReaplicadas`) e nada resta a reconciliar, aqui ou em outro módulo
   (`ReconciliacaoPendente`). Item `escalada`
   não bloqueia: não é elegível a envio e já gerou alerta. O `DELETE` da trava é condicional (`motivo = 'restauracao'`): nunca solta
   uma trava de outro motivo, e depois de concluir não sobra trava nenhuma.

Módulo de camada acima com o que resolver antes da liberação chama `prender_restauracao(tx, modulo)`
na transação do passo 1 e `soltar_restauracao(tx, modulo)` quando terminar. É o caso de
[`core/pagamentos`](../pagamentos/README.md), que relê cada cobrança no provedor.

**Diário de exclusões** (`infra/diario.py`, ADR-60): fora do banco restaurável, só de acréscimo,
pseudonimizado e cifrado. A porta `DiarioDeExclusoes` tem só `acrescentar` (idempotente por id, nunca
substitui), `ler`, `geracao` e `fechar`; o adaptador real (objetos em outra conta, ADR-65) depende da instância
da ADR-101. Cada entrada (`EntradaDeExclusao`: id, conta, tipo, referência, data) guarda um HMAC
(`pseudonimizar`, com a chave de índice da conta) e nunca o dado apagado. Sai cifrada com a chave da
conta, com conta e id no dado associado. **A exclusão da conta inteira (`tipo="conta"`) está
recusada**: `registrar_exclusao` levanta `ExclusaoDeContaInteiraRecusada` até a issue #134, porque a
entrada seria selada com a chave da própria conta, que a exclusão apaga (ADR-11), e não abriria mais.
`reaplicar_exclusoes(diario, chave, aplicar, restauracao=)` lê do começo ao fim **fora de
transação**, abre cada entrada (`DiarioIlegivel` se não abre ou se falta uma posição;
`DiarioIndisponivel` se o armazenamento falha ou é incoerente) e entrega a `aplicar`; só devolve o recibo
(`ExclusoesReaplicadas`, que o construtor não monta à mão) depois de fechar o diário. O módulo do
diário não importa banco. Cada módulo dono do dado implementa `AplicadorDeExclusoes` (idempotente, na
transação curta que recebe); tipo sem aplicador não é pulado (`TipoSemAplicador`).

**Geração do diário (#137).** Uma exclusão publicada pelo banco antigo pode chegar depois da última
leitura, e o banco restaurado não a teria. Por isso a reaplicação termina em `fechar(conta, ate=,
anterior=, geracao=)`, atômico com `acrescentar`: se algo entrou depois da posição lida, o diário não fecha e a
leitura continua; se fecha, só publica quem apresenta a geração nova, e o banco que ficou para trás
recebe `GeracaoEncerrada` (a exclusão não foi registrada, então não é dada como concluída: quem
publica relê a geração ou alerta). A geração é o id da restauração. `concluir_restauracao` a grava em
`core.efeitos_marca`, e `geracao_do_diario(tx)` a devolve a quem chama `registrar_exclusao`.
O diário nunca volta a uma geração superada: `fechar` leva a vigente lida **antes** da restauração em
curso (`anterior`) e levanta `GeracaoEncerrada` se ela já é outra, ou se a geração pedida já valeu e
foi superada. É o caso de duas pessoas na mesma conta, de um fechamento atrasado na rede e do restore
para dentro de uma restauração antiga sem repetir o início; quem recebe o erro repete o ritual.

**Fora desta tarefa por depender da instância (ADR-101)**: medição de RPO e RTO, ensaio de PITR e
adaptador real do diário.

**Pendências da restauração (C0.8, issue #137); nada disto foi implementado:**

- **Diário perdido ou truncado**: entrada que não abre trava a conta, sem caminho registrado para
  uma pessoa liberá-la mesmo assim; fim do diário apagado no armazenamento só é notado se acontece
  durante a leitura. A defesa é a retenção imutável do armazenamento (ADR-65).
- **Exclusão da conta inteira** (issue #134): o diário recusa `tipo="conta"`; o selo precisa de
  chave de instalação, legível sem a chave da conta.
- **Adaptadores e publicação**: diário real (objetos em outra conta), cofre e worker do despachante
  no `bootstrap/`; publicação do diário pela outbox na transação da exclusão (ADR-60); reespelhamento
  do inbox (ADR-75) e reconciliador de mídia.

## Privacidade

A carga é dado pessoal: só cifrada no banco, fora do `repr` de pedido, efeito e tentativa, e nunca
em alerta, span, log ou mensagem de erro. `id_externo` é o id que o transporte deu ao efeito (o do
Chatwoot, ADR-96), opaco, e **nunca** um WAMID, que embute o telefone (ADR-98, item 5; issue #67),
nem um telefone (ADR-100, item 2). `id_externo_fora_do_contrato` (e, por ele, `id_externo_valido`)
recusa:

- texto que contenha `wamid.` seguido de 24 ou mais caracteres base64 ou base64url, sem
  diferenciar maiúsculas (`WAMID_REAL`, a mesma regra da barreira de
  `tests/test_sem_dados_sensiveis.py`, sem exigir fronteira antes);
- texto que, inteiro (espaço nas pontas tolerado), tenha forma de telefone: `+` opcional e de 10
  a 15 dígitos (`FORMA_DE_TELEFONE`, o `^\+?\d{10,15}$` da ADR-100, por `fullmatch`; dígito
  Unicode também conta). **Falso positivo conhecido:** id numérico do transporte com 10 dígitos ou
  mais (o id de mensagem do Chatwoot passa disso acima de 999.999.999) cai no mesmo caminho e
  perde só a correlação de status, com o alerta.

A recusa vale no envio, na reconciliação, na construção de `Desfecho` e `Reconciliado`, na
gravação e na leitura de `situacao` (linha antiga não devolve o valor); o valor recusado não é
guardado nem citado em exceção, alerta ou span. No envio e na leitura `EFETIVADO`, id fora do
contrato deixa a operação `aceita` sem `id_externo`, com o alerta `id_externo_fora_do_contrato` (só
o fato, nunca o valor): o efeito saiu, e tratá-lo como desconhecido abriria um reenvio se a leitura
respondesse `NAO_EFETIVADO` depois da carência (critério 4; M1 da revisão de segurança;
`test_telefone_no_id_externo.py` e `test_wamid_no_id_externo.py`). Id sintético com menos de 24
caracteres depois de `wamid.`, id do Chatwoot até 9 dígitos e id com letras continuam válidos. A
recusa fica no código e não num `CHECK` da coluna de propósito: o erro de violação do Postgres
traz a linha inteira no `DETAIL`, e o valor iria parar na mensagem de erro.

**Classe da coluna `id_externo`: `interna` (ADR-100, item 2(a); fecha o #67).** A migration
`202612111000_claude_efeitos_id_externo_interna.sql` troca o comentário (antes `pessoal`) e corrige
o cabeçalho de `202612101000_claude_efeitos_outbox.sql`. Apoio: a recusa acima (um id recusado não
chega à coluna) e `Recibo.id_externo` (`contracts/canal.py`), já `INTERNA`.

- **Escopo:** vale para ids de provedores cujo contrato declare id opaco não pessoal (hoje o
  Chatwoot no modo transporte). Provedor novo cujo id seja pessoal ou financeiro (ADR-37) reabre a
  classe antes de usar a outbox; se ela voltar a `pessoal`, a coluna passa a cifrada com a chave da
  conta e a busca por ela exige índice cego (ADR-95). Sem busca por ela hoje, não há índice cego.
- **Exportação e exclusão:** como `interna`, a coluna não entra na exportação do titular (ADR-60)
  e sai com a exclusão da conta (ADR-39), junto da linha da operação.
- **Risco que sobra:** um id em outro formato com telefone embutido (dígitos com separador, como
  `55-11-...`, ou base64 sem o prefixo `wamid.`) não é detectado e depende do contrato do
  transporte e do kit do conector.
- **Pedido à equipe Codex:** o kit de contrato do conector (X0.4, `connectors/_testing/`) deve
  exigir que o `Recibo.id_externo` seja id opaco curto, sem WAMID e sem forma de telefone. Este
  módulo não edita `connectors/`.

O módulo não loga; alertas só pelo `alertar` injetado, depois do commit, com id, motivo, conta, id
da operação, ação e classe (os três últimos vazios no alerta da conta). `origem` e os textos de
`precondicoes` ficam em claro: só ids opacos e códigos, nunca dado do cliente (docstring de
`PedidoDeOperacao`).
O alerta gravado em `core.efeitos_alerta` tem só colunas de classe `interna`.

## Limites e pendências

- Sem consulta confiável no provedor (o Chatwoot no modo transporte, enquanto o marcador
  da mensagem não for ensaiado com WhatsApp de teste, ADR-96 condição 1), o conector deve responder `INDETERMINADO`: a
  operação escala no prazo e nunca é reenviada sozinha.
- **Alertas de outros módulos (issue #63, pendência da tarefa de ligação):** o `alertar` de
  `core.conversas.Turnos` (C0.6, M3) ainda roda dentro da transação com a linha travada, e os
  alertas agregados da entrada ficam em memória (`drenar_alertas`). Já duráveis na entrada, módulo
  `entrada`: os da quarentena da conta (`interpretacao`, `descarte` e, desde o #88 B4, `colisao`,
  sempre com referência ao id do item, sem corpo nem id do evento); ver `core/entrada/README.md`. Antes de ligar esses workers,
  a tarefa do `bootstrap/` precisa gravá-los por `registrar_alerta` na transação da transição e
  entregá-los no mesmo passo de entrega (ou fila em memória esvaziada depois do commit), sem
  rede com transação aberta. Este módulo não edita `conversas` nem `entrada`.
- **Coletor sem deduplicação:** a entrega é pelo menos uma vez; um coletor que não deduplica pelo
  `Alerta.id` pode receber o mesmo alerta duas vezes depois de uma queda. Alerta cuja entrega falha
  sempre fica pendente para sempre (sem teto nem escalada). **Pendência do worker:** expor como
  métrica o estoque de alertas pendentes por idade (`listar_alertas_pendentes`, com
  `tentativas_de_entrega`) e alertar, por outro canal, quando o mais antigo passar de um limite:
  é o sinal de coletor fora do ar.
- **Retenção (ADR-49, ADR-130):** os alertas entregues, que não têm dado pessoal, e a carga da
  operação `escalada` sobre a qual ninguém decidiu ainda não têm prazo (#230).
- **Ponto de salvamento no conferente (M2):** o conferente roda dentro de
  `core.base.api.ponto_de_salvamento(tx)`, que desfaz só o bloco e nunca confirma nem desfaz a
  transação de quem chama; o `SAVEPOINT` fica em `core/base`. **Pendência do integrador:**
  registrar a precisão da ADR-82 sobre `SAVEPOINT` (a numeração de ADRs está em disputa com o
  PR #52, então `docs/decisoes.md` não foi editado).
- **Chave sem outra carga para conferir (A3):** com uma única carga na conta (as outras já
  apagadas pelo prazo não contam) e cifrado que não abre, não dá para separar chave errada de linha
  corrompida: a volta para com `chave_indisponivel` até um operador agir.
- **Prazo em voo depende do provedor (A2):** o despachante não chama a rede depois do prazo, mas
  só o tempo-limite de rede do próprio provedor impede que uma chamada já iniciada termine depois
  dele. Vale também para a chamada abandonada pelo tempo-limite do despachante (abaixo).
- **Tempo-limite de toda chamada ao provedor (C0.7b, ADR-06):** `executar` e `reconciliar` rodam
  com `min(LimitesDoDespacho.tempo_limite, em_voo / 2)` (padrão 20 s). Estourou: envio vira
  `DESCONHECIDO` e leitura `INDETERMINADO`, sem nova tentativa no turno (reconcilia com a mesma
  chave, ADR-68). A chamada roda numa thread de um pool; o que ela devolver depois é descartado,
  mas ela pode seguir na rede até o prazo em voo, então, só nesse caso
  (`Desfecho.chamada_em_curso`), a carência conta de `max(agora, prazo da tentativa)`. Se a
  chamada terminar no instante do estouro, vale o que ela devolveu (inclusive `EfeitoRecusado`).
  O teto não mata a thread presa; o tempo-limite de rede do provedor continua necessário.
- **Chamada de envio abandonada além do prazo e da carência (issue #132):** um provedor que
  descumpre o contrato e fica pendurado depois de `prazo da tentativa + carência` faria a leitura
  dizer `NAO_EFETIVADO` (nada saiu **ainda**) e o reenvio duplicaria o efeito num provedor que não
  deduplica pela chave (critério 4; ADR-96). O `Despachante` guarda as operações cujo envio foi
  abandonado e cuja chamada ainda vive: a leitura `NAO_EFETIVADO` dessas operações vale como
  indeterminada (medida **antes** de ler, porque o efeito pode pousar depois do instante lido), e o
  mesmo envio não é chamado de novo (resultado desconhecido). Quando a chamada termina, a leitura
  volta a valer; se ela nunca termina, a operação escala no prazo de reconciliação, com alerta.
  `EFETIVADO` lido com a chamada viva continua valendo. **Cobre só o mesmo `Despachante`, no mesmo
  processo:** outro despachante ou processo não enxerga a chamada (o registro não é durável), e a
  proteção contra ele continua sendo o tempo-limite de rede do provedor menor que `em_voo`.
  `Despachante.envios_abandonados` conta as chamadas assim vivas (sinal de provedor pendurado, para
  métrica do worker).
- **Instância única do `Despachante` (requisito do worker):** o registro de chamadas abandonadas e
  as vagas vivem na instância. O worker do `bootstrap/` deve manter **um único `Despachante` durante
  a vida do processo**, para todas as contas; recriá-lo por volta ou por conta apaga o registro e a
  proteção da issue #132 some sem ninguém ver (a thread presa segue no pool antigo). O paralelismo
  de `executar` por conta deve ficar em no máximo `VAGAS_POR_CONTA`; acima disso o excedente recebe
  `NAO_TENTADO` com `pool_esgotado`.
- **Pool de chamadas (issue #133, ADR-06):** teto global `VAGAS_NO_PROVEDOR` (32 por
  `Despachante`) e teto por conta `VAGAS_POR_CONTA` (8, um quarto do pool). A garantia é esta: uma
  conta presa consome no máximo as vagas dela e não tira as das outras até o teto global; **várias
  contas presas ao mesmo tempo podem esgotar o pool global** (4 contas no teto já ocupam as 32) e
  deixar qualquer conta sem vaga. A vaga volta quando a chamada **termina**, inclusive a
  abandonada. Sem vaga, nada é chamado: `NAO_TENTADO` com o alerta
  `pool_esgotado` (da conta, sujeito à janela de silêncio), e a operação volta como estava para
  tentar de novo depois da `espera`, sem passar por leitura (o contrário de `DESCONHECIDO`, que manda
  ler antes de repetir uma chamada que pode ter saído). **Valores a confirmar:** `VAGAS_POR_CONTA`
  é um padrão conservador derivado do pool, ainda sem carga medida (ADR-70). **Pool cheio por tempo
  indefinido (#158):** o envio sem vaga por `prazo_sem_vaga` seguido escala com alerta da operação,
  e a fila do destinatário segue (ADR-79); não soma no `maximo_de_recusas`, que escalaria a conta
  inteira por um pico curto. A leitura sem vaga já termina no prazo de reconciliação. O processo
  **não se recicla sozinho** quando há chamada abandonada há muito tempo: reiniciar apaga o registro
  que protege contra reenvio (#132), a instalação ainda não tem supervisor que o suba de novo, e o
  cliente HTTP do canal tem prazo total. Rever quando houver deploy de produção. Dois limites
  aceitos: o tempo sem tentativa nenhuma (conta travada, worker parado, conferente fora) entra na
  contagem, então o primeiro pico depois dele pode escalar cedo (nada saiu); e cada item da fila de
  um destinatário conta o próprio prazo ao virar a cabeça, então quem avisa é o primeiro alerta.
- **`id_externo` em claro (B1, issue #67; M2 da revisão de segurança):** resolvido pela ADR-100,
  item 2(a): classe `interna`, com a recusa do WAMID e da forma de telefone como a defesa (seção
  "Privacidade"). A exportação e a exclusão por conta (ADR-39, ADR-60) da carga ainda não têm
  caminho.
- **Privilégios do papel da aplicação (B4):** `fizzit_app` tem UPDATE e DELETE em todas as tabelas
  `efeitos_*` (padrão do `core/conftest.py`), e poderia apagar histórico de operações e de uso ou a
  trava. Fecha com os GRANTs mínimos da issue #46.
- **Quem libera a trava (B5):** `travar_efeitos` e `liberar_efeitos` não têm autorização própria; ela
  fica na camada acima, com o crachá (ADR-47), e precisa de teste quando o comando existir.
- Políticas de cobrança, preparo e despacho (F2/F3, ADR-90) não estão aqui: o conferente do dono
  do agregado decide as precondições. O despachante é ligado por `bootstrap/atendimento` (C0.9),
  hoje só para a resposta de conversa.

## Limites aceitos do alerta durável

- **Liberação sem token de reserva:** `confirmar_alertas` devolve os não tentados zerando
  `entrega_ate` sem conferir a reserva original. Se a reserva de A venceu e B reservou de novo,
  a linha pode ser entregue duas vezes; o coletor idempotente por `Alerta.id` absorve isso, na
  mesma classe de risco da entrega pelo menos uma vez. Correção futura: filtrar o UPDATE por
  `entrega_ate = <reserva original>`.
- **Janela de silêncio e recaída:** a janela do `chave_indisponivel` (padrão 15 min) também cobre
  recaída da mesma causa: se a chave volta e cai de novo dentro da janela, o segundo alerta só sai
  quando a janela fecha. Com falha persistente, sai um alerta por janela.
