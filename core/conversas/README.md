# core/conversas

Camada 1 do core (ADR-78): worker do turno, histórico, handoff e aguardando humano. Regras gerais em
[`core/AGENTS.md`](../AGENTS.md).

## Worker do turno (C0.6; ADR-02, ADR-82, ADR-89)

`Turnos(chaves=..., relogio=..., limites=LimitesDoTurno(reivindicacao, lote, varredura=100,
espera=1 min, tentativas=5, sem_resposta=5 min, falhas_de_leitura=3, refeitas=5,
pausa_ao_refazer=5 s), alertar=...)` não guarda conexão, engine nem trava entre chamadas: dois
processos do worker disputam pelo banco. O `bootstrap/` abre cada transação; aqui só se recebe a da
etapa.

1. `reivindicar(tx)`, transação curta da conta: percorre `core.entrada.api.conversas_pendentes`
   (pendente mais antigo primeiro, até `varredura` conversas, **sem** as conversas com
   reivindicação ou recuo em vigor, excluídas antes do limite), cria a conversa do core se falta,
   trava a linha com `FOR UPDATE SKIP LOCKED` só se não há reivindicação em vigor, lê até `lote`
   envelopes pendentes envelope a envelope (`ler_pendentes`) na ordem de admissão (mensagens
   rápidas agrupadas) e grava prazo (`relogio() + reivindicacao`), geração nova e mais uma
   tentativa. Devolve `Reivindicacao(conta, conversa_id, conversa, geracao, envelopes)` (`repr` sem
   envelopes) ou `None`.
2. Modelo e rede, fora de qualquer transação: o copiloto (abaixo), ainda não ligado. No atendimento
   ligado, o `bootstrap/atendimento` monta a resposta fixa na mesma transação do `concluir` (C0.9).
3. `concluir(tx, reivindicacao)`, transação curta de escrita: trava a conversa e revalida a mesma
   geração com prazo em vigor; se perdeu, `None` e nada muda. Se vale, registra o turno (único por
   conversa e geração), liga cada envelope ao turno (um envelope em um só turno que vale), tira-os
   da fila por `core.entrada.api.marcar_consumidos`, libera a conversa e zera as tentativas. Se
   algum já tinha saído, porque um humano respondeu durante a etapa 2, devolve `None` sem turno e
   sem resposta, e libera a conversa na hora. Repetir o mesmo `concluir` dá `None`.

`vigiar(tx)` (tarefa agendada, transação curta da conta) emite `AlertaDoTurno(sem_resposta, conta,
conversa_id)` para cada conversa (até `varredura`) cujo envelope pendente mais antigo chegou
(`recebido_em`) há mais de `sem_resposta`, e devolve quantas. `ref_da_conversa(tx, conversa_id)` diz qual é a conversa no provedor. `rearmar(tx, conversa_id)` é a ação
do operador que zera as tentativas e as refeitas e libera a conversa parada (`False` se não é da
conta).

### Copiloto (C1.7; ADR-88, ADR-89)

`Copiloto` tem as duas etapas com banco; entre elas roda o [`core/agente`](../agente/README.md), sem
transação. O pipeline está em `bootstrap/atendimento/copiloto.py`.

- **`preparar(tx, reivindicacao, alvo)`** confere controle, crachá do bot, configuração publicada,
  provedor ligado (nome, região e retenção, ADR-34), pack e tools, e monta as falas. Configuração que
  o validador atual não aceita para com `configuracao_recusada`. Se o modelo não pode ser chamado, conclui o turno e devolve
  `Parada`. Só o controle humano para sem alerta. Cartão, mesmo dividido em mensagens, e mídia vão a
  uma pessoa (o áudio, só em canal sem transcrição; abaixo). Erro na própria preparação também fecha o turno, com `copiloto_parado`: se subisse,
  desfaria a contagem da tentativa e a conversa voltaria para sempre.
- **`aplicar(tx, preparo, resultado)`** confere de novo reivindicação, controle, crachá, versão da
  configuração, e relê os itens e as informações usados na resposta. Se algo mudou, devolve
  `Recusada`, nada fica gravado e a conversa é solta na hora: o próximo turno recomeça com o dado
  novo, até o teto de tentativas.
- **O que grava:** o turno, o registro de decisão do kernel e, sem sugestão, um alerta durável:
  `copiloto_pessoa`, `copiloto_sem_modelo` ou `copiloto_parado` (só o operador resolve).
- **Id que a loja não tem:** a proposta não é gravada, nem no registro de decisão. O turno fecha e
  vai a uma pessoa. Id não conferido nunca é gravado: proposta que pede uma pessoa guarda só o motivo.
- **Contexto:** só as mensagens do turno. O que veio antes na conversa ainda não vai ao modelo.
- Nada é enviado: quem publica a sugestão registra a nota na transação do `aplicar`, com
  `core.envio.api.registrar_nota` e a origem `origem_da_nota(turno_id)` (C1.10; ligação na C1.9).

### Áudio (C1.8; ADR-138)

`AlvoDoCopiloto.transcreve` diz se o canal tem transcrição; vem do servidor. Sem ela, mensagem com
anexo para em `SEM_TEXTO` antes do modelo.

- **Antes de baixar:** `preparar` faz todas as conferências e o sorteio do grupo, e só então devolve
  o `Preparo` com os anexos em `midias`. Parada nenhuma baixa nada. No grupo sem sugestão, o turno com
  anexo para em `SEM_TEXTO`, para o atendente ser chamado igual nos dois grupos (ADR-133).
- **Etapa 2:** quem roda o turno transcreve com [`core/midia`](../midia/README.md) e chama
  `com_transcricao(preparo, transcritas)`. As falas seguem a ordem das mensagens; o texto da mesma
  mensagem vem antes do áudio, como fala separada. `None` quer dizer cartão, inteiro ou dividido entre
  áudios e textos.
- **Sem texto ou com cartão falado:** `encerrar(tx, preparo, motivo, precisa_do_operador=...)` no
  lugar de `aplicar`. Confere de novo reivindicação e controle, conclui o turno com alerta
  (`copiloto_pessoa`, ou `copiloto_parado` se só o operador resolve) e não grava registro de decisão.
- **O que fica gravado:** só o registro de decisão do turno que foi ao modelo, cifrado, com a
  transcrição já redigida. Turno refeito (`Recusada`) baixa e transcreve de novo.
- **Medição:** com o grupo já sorteado, a `Parada` traz `observacao`, e o turno conta nos dois grupos.

### Grupo sem sugestão (C1.10; ADR-76)

- **Sorteio:** `preparar` sorteia o grupo da conversa uma vez, depois de todas as conferências, que
  valem para os dois grupos. O grupo fica em `core.conversas_grupo`, que não aceita alteração: fração
  ou configuração nova, repetição e recuperação leem o gravado.
- **Fração:** `AlvoDoCopiloto.fracao_sem_sugestao`, de 0 a 1, obrigatória e sem valor padrão (ADR-119).
- **Conversa sem sugestão:** o turno é concluído sem modelo, sem nota de sugestão (o chamado de áudio ou imagem é do `bootstrap/`, ADR-133), sem registro de decisão e sem
  alerta, com `Parada(GRUPO_SEM_SUGESTAO)`.
- **Medição:** `Preparo.observacao` e a `Parada` desse grupo trazem `ObservacaoDaConversa(grupo,
  atribuida_agora, atribuida_em, versoes)`, o que os fatos de `contracts/medicao.py` pedem. As
  `versoes` são as do turno; só com `atribuida_agora` elas são também as do sorteio.

### Conversa que mudou antes do envio (C0.21; ADR-110)

Em canal que confere antes de enviar, a resposta só sai se ninguém escreveu depois da última
mensagem que o turno viu.

- **Na etapa 1**, `Reivindicacao.ultima_vista` traz essa mensagem. **Na etapa 3**, na mesma
  transação do `concluir`, registre a resposta com
  `core.envio.api.montar_resposta(origem=origem_da_resposta(turno_id), ultima_vista=...)` e
  `responder`.
- **Uma resposta por vez.** Enquanto a resposta não termina, inclusive com resultado desconhecido, a
  conversa não vai a outro turno. O que chegar espera na fila.
- **`refazer(tx, origem)`** é a porta `core.efeitos.api.RefazResposta`; o `bootstrap/` passa o
  `Turnos` ao `Despachante(refaz=...)`. Na transação que encerra a resposta velha sem envio, as
  mensagens dela voltam à fila e a conversa pede releitura. Uma queda não separa as duas coisas.
  Se a conversa já teve outro turno depois dele, nada volta à fila: só acontece com a resposta que o
  gerente reenviou (ADR-131), e ela termina com alerta.
- **O turno seguinte** só começa depois da releitura e de `pausa_ao_refazer` vezes o número de
  refeitas. Ele vê tudo o que o cliente escreveu, e nada do que um humano já respondeu. A resposta
  dele tem turno, origem e chave próprios.
- **Limite.** Mensagem refeita `refeitas` vezes para a conversa, com o alerta durável
  `refeitas_esgotadas` (módulo `conversas`, referência no id da conversa), repetido pelo `alertar` a
  cada recuo. Ela volta quando um humano responde ou o operador chama `rearmar`. As mensagens
  continuam na fila.
- **Depois da volta do despachante**, quem a roda lê já as conversas de
  `core.entrada.api.conversas_a_reler` (o `bootstrap/atendimento` faz isso). Sem isso o cliente
  espera a varredura, de um minuto.

### Cartão no chat (ADR-103)

A entrada troca o número do cartão por `MARCADOR_CARTAO` antes de gravar. Na etapa 2,
`aviso_de_cartao(reivindicacao.envelopes)` procura o marcador, e também o cartão dividido em
mensagens seguidas (com as falas transcritas, se passadas), e devolve o texto fixo `AVISO_DE_CARTAO`, ou `None`. O cartão dividido fica
gravado em pedaços. Por isso, na F1, turno com aviso não vai ao modelo, e o histórico enviado passa
pela mesma conferência, com as mensagens na ordem e sem nome de autor no texto.

#### Cartão escrito: limites

O cartão dividido só é achado em até quatro mensagens seguidas e cortado entre os grupos impressos
(4-4-4-4, 4-6-5 e 4-6-4). **Passam sem aviso**, e a F1 não pode contar com ele nesses casos:

- CVV ou validade colados à última parte, e outro número antes do cartão na mesma mensagem;
- corte fora dos grupos (6-6-4), e Amex ou Diners com dois grupos colados (10-5, 4-11);
- palavra ou rótulo no começo de uma parte que não é a primeira;
- na ponta de uma parte, qualquer sinal que não seja espaço, tabulação, quebra de linha, ponto,
  barra ou hífen: vírgula, dois-pontos, ponto e vírgula, parênteses, aspas, reticências, travessão,
  `º`, emoji, caractere invisível ou espaço especial;
- quatro partes com uma imagem ou mensagem vazia no meio;
- numa mensagem só, o que está em "Risco residual" no docstring de `contracts/privacidade.py`.

**Recebem o aviso sem ter mandado cartão** (amostra sintética): quatro números de pedido, um por
mensagem, em 4% das vezes, e oito, em 21%; dois telefones fixos sem DDD, em 7,5%; CEP e data de
nascimento sem pontuação, em 3,7%.

#### Cartão falado (C1.8, ADR-138)

A pontuação do ditado é o provedor quem escolhe, então a regra é outra, nas duas procuras: num áudio
só (`core/midia`, que redige) e do fim de um texto ao começo dos seguintes (aqui, em turno com fala
transcrita, quantas falas forem). Vale qualquer corte e qualquer agrupamento. Entre os algarismos
pode haver pontuação, espaço, `º`, `ª` e um "e", "é" ou "x" sozinho; CVV, validade ou os dois podem
vir colados depois do cartão. Fala sem algarismo nenhum ("hum", "peraí") não interrompe.

**Limites aceitos (por quem orienta o projeto, em 2026-12-30): passam sem aviso e podem chegar ao
modelo.** O falso positivo medido abaixo entra no mesmo aceite. Menos o dos turnos separados, cada
limite tem teste.

- **Número por extenso** ("quatro um um um"), inteiro ou em parte.
- **Palavra entre os algarismos**, num áudio só ou na ponta de uma parte: "depois", "aí", "e aí",
  "continuando", "um" por extenso; outra letra sozinha ("a", "o"); palavra numa fala que também tem
  número ("são 2").
- **Número colado antes do cartão**, no mesmo grupo ("94111 1111"), e colado depois com tamanho que
  não é de CVV (3 ou 4), validade (4) nem dos dois (7 ou 8). Num áudio só, com o total até 19
  algarismos, qualquer sobra colada depois é redigida.
- **Outro número no meio das partes**, como uma fala só com "5" entre as duas metades.
- **Turnos separados:** como no escrito, as partes precisam cair no mesmo turno.

**Recebem o aviso sem ter falado cartão** (20 mil casos por linha, semente fixa, números
sintéticos). O erro é o seguro: nada vai ao modelo e o atendente é chamado, mas o cliente lê o aviso
de cartão.

| O que foi falado | Duas falas | Uma fala |
| --- | --- | --- |
| Telefone e CEP com a pontuação de costume | 11% | 18% |
| Telefone e CPF com a pontuação de costume | 9% | 19% |
| Telefone e CEP, dígito a dígito | 43% | 43% |
| Telefone e CPF, dígito a dígito | 64% | 64% |
| Data, hora e telefone | — | 21% |
| Dois fixos sem DDD | 5% | — |
| Cinco números curtos, um por fala | 2% | — |
| Só o telefone ou só o CPF, dígito a dígito | — | 0% |
| CEP e número da casa | 0% | — |
| Telefone e CEP numa frase com palavras; quatro preços com "R$" em cada um | — | 0% |
| Dois celulares ligados por "e" | — | 20% |
| Quatro pares "quantidade x número" ligados por "e"; seis pares | — | 1%; 28% |
| Quatro preços sem "R$", "e" antes do último; cinco, "e" entre todos | — | 14%; 36% |

Numa fala, números ligados só por "e" ou "x" passaram a contar como um só: telefone e CEP, dois
celulares, pedido com várias quantidades e lista de preços sem "R$" saíam sem aviso (0%) e agora
podem recebê-lo. É o preço de achar "1 e 1" e "4 x 1". Entre duas falas, telefone e CEP passaram de
8% a 11%: é o preço do CVV colado.

**Como reduzir.** Restringir o tamanho do número baixa a taxa e abre furo, então não foi feito: só 15
e 16 algarismos levaria o dígito a dígito de telefone e CEP de 43% a 24% (e deixaria passar 13, 14 e
17 a 19), e só 16, a 9% (e deixaria passar Amex e Diners). Sem abrir furo, sobram dois caminhos:

1. **Medir com voz real** como o provedor escreve telefone, CPF e CEP
   ([roteiro](../../docs/equipes/ensaio-audio-e-whatsapp.md)). Com a pontuação de costume a taxa é
   menos da metade da do dígito a dígito, então a taxa real depende disso.
2. **Mudar o que o cliente lê** quando o número só foi achado por esta procura: segurar o texto do
   modelo e chamar o atendente do mesmo jeito, com uma mensagem que não afirme que era cartão. Muda o
   aviso da ADR-103, então precisa da aprovação de quem orienta o projeto. Pesa sobretudo para quem
   dita um pedido grande, que hoje pode ler um aviso de cartão e ficar sem sugestão.

O texto do aviso só muda com aprovação de quem orienta o projeto; não pede o cartão de novo nem
ensina formato. O `bootstrap/atendimento` usa o aviso no lugar da resposta fixa (C0.9). Ele sai por
`montar_resposta`, como qualquer resposta, e segue as mesmas regras de controle humano dela. O
cartão dividido só é visto quando as partes caem no mesmo turno: com o worker pegando a fila a cada
segundo, mensagens digitadas com alguns segundos entre si viram turnos separados.

`listar_turnos(tx, conversa_id)` devolve `TurnoRegistrado(turno_id, conversa_id, envelopes)` na
ordem do registro. `conversa_id` é o id estável da conversa no core para a mesma `RefConversa`; é
ele que `core.envio` usa no controle bot/humano.

### Quem atende a conversa (C0.24; ADR-115)

`ControlePeloCanal` é a porta `core.entrada.api.ControleDaConversa`, que o `bootstrap/` passa à
`LeituraDoCanal`. O atendente que escreve no canal assume a conversa (`core.envio.api.assumir`), e a
pessoa que encerra o atendimento a devolve (`encerrar_atendimento`). Com o humano no controle, o que o
cliente escreve ainda vira turno, mas a resposta é recusada e nada sai. Quem alerta o cliente que
espera demais é a entrada (`espera_vencida`).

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
- Alertas duráveis (issue #63): o `bootstrap/atendimento` junta o que o `alertar` recebe e grava
  com `registrar_alerta` na mesma transação da etapa; o mesmo alerta da mesma conversa só se repete
  depois de uma hora. Cota de turnos por conta (ADR-06) ainda não existe.

### Tabelas (`migrations/core/202612101210_claude_conversas_turno.sql`, `202612101420_claude_conversas_tentativas.sql` e `202612221310_claude_conversas_refeitas.sql`)

| Tabela | Colunas | Observação |
| --- | --- | --- |
| `core.conversas_conversa` | `tenant_id`, `id`, `canal_id`, `conversa`, `geracao`, `reivindicada_ate`, `criada_em`, `tentativas` | Única por `(tenant_id, canal_id, conversa)` |
| `core.conversas_turno` | `tenant_id`, `id`, `conversa_id`, `geracao`, `registrado_em` | Único por `(tenant_id, conversa_id, geracao)` |
| `core.conversas_turno_envelope` | `tenant_id`, `turno_id`, `envelope_id`, `posicao`, `refeitas` | Chave `(tenant_id, turno_id, envelope_id)`. `refeitas` nulo: o turno vale para o envelope, e só um pode valer (índice único parcial) |
| `core.conversas_grupo` | `tenant_id`, `conversa_id`, `grupo`, `atribuida_em` | Em `202612252350_claude_conversas_grupo.sql`. Chave `(tenant_id, conversa_id)`; `grupo` em `com_sugestao`/`sem_sugestao`; gatilho recusa `UPDATE` |

Todas com RLS forçada pela política de `core/base` e classe `interna` em cada coluna; nenhuma
guarda texto, remetente ou id de mensagem do cliente. A conversa do provedor (`conversa`) fica em
claro: é o id opaco da conversa no Chatwoot (ADR-96), nunca telefone.

Fica para depois: histórico, resumo e estado de conversa (sem Redis), aguardando humano (ADR-66) e
o handoff pedido pelo cliente ou pelo kernel, que chama `core.envio.api.assumir`.
