# core/conversas

Camada 1 do core (ADR-78): worker do turno, histórico, handoff e aguardando humano. Regras gerais em
[`core/AGENTS.md`](../AGENTS.md).

## Saneador de texto livre (mudou de lugar na ADR-106)

`sanear_texto` não mora mais aqui: a ADR-106 o pôs em `core/base` (função pura, camada 12), para
`conversas`, `kernel`, `efeitos` e `observabilidade` o importarem de `core.base.api`. O código, as
regras, os limites e os testes estão em [`core/base/README.md`](../base/README.md), seção "Saneador
de texto livre". `conversas` ainda não o chama em produção: quem ligar o saneador ao texto do
cliente que vai a log, trace ou exibição importa de `core.base.api` e cita os limites de lá.

## Worker do turno (C0.6; ADR-02, ADR-82, ADR-89)

`Turnos(chaves=..., relogio=..., limites=LimitesDoTurno(reivindicacao, lote, varredura=100,
espera=1 min, tentativas=5, sem_resposta=5 min, falhas_de_leitura=3), alertar=...)` não guarda conexão, engine nem trava
entre chamadas: dois processos do worker disputam pelo banco. O `bootstrap/` abre cada transação;
aqui só se recebe a da etapa.

1. `reivindicar(tx)`, transação curta da conta: percorre `core.entrada.api.conversas_pendentes`
   (pendente mais antigo primeiro, até `varredura` conversas, **sem** as conversas com
   reivindicação ou recuo em vigor, excluídas antes do limite), cria a conversa do core se falta,
   trava a linha com `FOR UPDATE SKIP LOCKED` só se não há reivindicação em vigor, lê até `lote`
   envelopes pendentes envelope a envelope (`ler_pendentes`) na ordem de admissão (mensagens
   rápidas agrupadas) e grava prazo (`relogio() + reivindicacao`), geração nova e mais uma
   tentativa. Devolve `Reivindicacao(conta, conversa_id, conversa, geracao, envelopes)` (`repr` sem
   envelopes) ou `None`.
2. Modelo e rede, fora de qualquer transação: F1 e C0.9. Nesta tarefa o turno só é registrado.
3. `concluir(tx, reivindicacao)`, transação curta de escrita: trava a conversa e revalida a mesma
   geração com prazo em vigor; se perdeu, `None` e nada muda. Se vale, registra o turno (único por
   conversa e geração), liga cada envelope ao turno (chave primária pelo envelope: um envelope em
   um turno só), tira-os da fila por `core.entrada.api.marcar_consumidos` (se algum já tinha saído,
   `EnvelopeJaConsumido` desfaz tudo), libera a conversa e zera as tentativas. Repetir o mesmo
   `concluir` dá `None`.

`vigiar(tx)` (tarefa agendada, transação curta da conta) emite `AlertaDoTurno(sem_resposta, conta,
conversa_id)` para cada conversa (até `varredura`) cujo envelope pendente mais antigo chegou
(`recebido_em`) há mais de `sem_resposta`, e devolve quantas. `rearmar(tx, conversa_id)` é a ação
do operador que zera as tentativas e libera a conversa parada (`False` se não é da conta).

`listar_turnos(tx, conversa_id)` devolve `TurnoRegistrado(turno_id, conversa_id, envelopes)` na
ordem do registro. `conversa_id` é o id estável da conversa no core para a mesma `RefConversa`; é
ele que `core.envio` usa no controle bot/humano.

Decisões desta tarefa:

- **Reivindicação vencida:** quem passou do prazo perde a conversa para a próxima reivindicação,
  que sobe a geração; a conclusão atrasada devolve `None` sem registrar nada, e os envelopes
  voltam no turno seguinte. O prazo é lido do relógio injetado (UTC), o mesmo nas duas etapas.
- **Envelope ilegível sai da fila só depois de N falhas (A2 do #69 e M3 da revisão do gate):** os
  pendentes são decifrados um a um. O que não abre soma uma falha (`falhas_de_leitura` em
  `core.entrada_envelope`), sai o alerta `AlertaDoTurno(envelope_ilegivel, conta, conversa_id)`,
  sem dado do cliente, e a conversa inteira recua por `espera` com geração nova (a ordem não é
  pulada e a próxima falha só conta depois do recuo). Na `LimitesDoTurno.falhas_de_leitura`-ésima
  falha seguida (padrão 3) o envelope é marcado `ilegivel_em` e sai da fila, cifrado para
  investigação, e os legíveis seguem no turno; leitura boa zera as falhas. Um cofre que devolva a
  chave errada por algum tempo gera alertas e recuo, não marcação imediata de todos os pendentes; o
  que foi marcado por engano o operador devolve com `core.entrada.api.devolver_a_fila(tx, ids)`
  (lista: `envelopes_ilegiveis(tx)`). Se a leitura inteira falha (erro de banco, por exemplo), ela
  roda num ponto de salvamento (`core.base.api.ponto_de_salvamento`, ADR-99): só a leitura é
  desfeita, a conversa recua por `espera` com geração nova e alerta `envelope_ilegivel`, e a
  reivindicação passa à próxima conversa. O coletor (`alertar`, injetado pelo `bootstrap/`) segue o
  despachante da C0.4d: exceção dele é engolida e contada em `alertas_nao_entregues`; sem coletor,
  todo alerta conta como não entregue.
- **Varredura sem bloqueio (A2 do #69):** a seleção exclui, antes do limite, até
  `core.entrada.api.MAXIMO_EXCLUIDAS` (1000) conversas com reivindicação ou recuo em vigor, então
  `varredura` conversas ocupadas na frente da fila não escondem as de trás. Com mais de 1000
  ocupadas ao mesmo tempo na conta, as excedentes voltam a ocupar a janela.
- **Teto de tentativas (A2 do #69):** cada reivindicação que entrega envelopes soma uma tentativa;
  concluir zera. Na `tentativas`-ésima sem conclusão (turno que sempre cai na etapa 2), a conversa
  não vai mais ao worker: recua por `espera` com geração nova e alerta `tentativas_esgotadas` a
  cada recuo, até o operador chamar `rearmar`.
- Trace (C0.7b): `reivindicar` retoma o `traceparent` do envelope mais antigo e abre
  `conversas.fila`; `Reivindicacao.traceparent` leva o contexto à etapa 3, onde `concluir` abre
  `conversas.turno`. Quem registra a outbox no turno usa `core.observabilidade.api.retomar_contexto`
  com esse valor.
- Cota de turnos por conta (ADR-06) e destino durável dos alertas (issue #63) entram com a ligação
  no `bootstrap/`.

### Tabelas (`migrations/core/202612101210_claude_conversas_turno.sql` e `202612101420_claude_conversas_tentativas.sql`)

| Tabela | Colunas | Observação |
| --- | --- | --- |
| `core.conversas_conversa` | `tenant_id`, `id`, `canal_id`, `conversa`, `geracao`, `reivindicada_ate`, `criada_em`, `tentativas` | Única por `(tenant_id, canal_id, conversa)` |
| `core.conversas_turno` | `tenant_id`, `id`, `conversa_id`, `geracao`, `registrado_em` | Único por `(tenant_id, conversa_id, geracao)` |
| `core.conversas_turno_envelope` | `tenant_id`, `envelope_id`, `turno_id`, `posicao` | Chave `(tenant_id, envelope_id)`: um envelope, um turno |

Todas com RLS forçada pela política de `core/base` e classe `interna` em cada coluna; nenhuma
guarda texto, remetente ou id de mensagem do cliente. A conversa do provedor (`conversa`) fica em
claro: é o id opaco da conversa no Chatwoot (ADR-96), nunca telefone.

Fica para depois: histórico, resumo e estado de conversa (sem Redis), aguardando humano (ADR-66) e
o handoff disparado pela conversa, que chama `core.envio.api.assumir`.
