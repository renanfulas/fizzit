# core/entrada

Camada 5 do core (ADR-78): admissão de webhooks antes da conta, com limites, autenticação da
origem, deduplicação, roteamento pela cópia local dos vínculos e quarentena cifrada (ADR-57,
ADR-59, ADR-71, ADR-97), inclusive a quarentena na própria conta da mensagem que a interpretação
recusa (ADR-100). Regras gerais em [`core/AGENTS.md`](../AGENTS.md); cifra e sessão em
[`core/base/README.md`](../base/README.md). A C0.6 acrescenta o envelope da conta, a fila do turno,
a tarefa de captura de mídia e o código HTTP da resposta (seção "Envelope e fila do turno"); o
worker do turno está em [`core/conversas`](../conversas/README.md).

## Fluxo (o `bootstrap/` faz o papel do ponto de entrada)

1. `preparar(requisicao)`, **sem transação**, nesta ordem:
   1. tamanho do corpo acima de `tamanho_maximo`, credencial acima de `MAXIMO_CREDENCIAL` (4096
      bytes), ou campo alegado acima do máximo (namespace 128, conexão e id do evento 256):
      `Recusada("tamanho")`, **antes** de autenticar;
   2. campo alegado fora do formato (`[A-Za-z0-9._:-]` no namespace, ASCII imprimível sem espaço
      nos outros): `Recusada("invalida")`;
   3. autenticação: o `Autenticador` devolve `EventoAutenticado(origem, id_evento)` exato, com
      `OrigemAutenticada` exata, ou nada vale (`Recusada("nao_autenticada")`, sem consultar o
      diretório e sem guardar nada); id do evento autenticado fora do formato dá
      `Recusada("invalida")`. Daqui em diante vale só o id **autenticado**, nunca o alegado na
      requisição (ver "Premissas do autenticador");
   4. cotas por origem autenticada e por célula, em janela fixa (`Recusada("taxa_origem")` ou
      `Recusada("taxa_celula")`); recusa não consome cota;
   5. rota pela porta de consulta (`DiretorioDeRotas.resolver`, só a cópia local da célula). Sem
      rota válida, `Preparado.conta` é a pseudo-conta da quarentena.
2. `gravar(tx, preparado)` na transação que o `bootstrap/` abriu com `preparado.conta`:
   - rota conhecida: confere que a conta é a da rota, registra `(namespace autenticado, id_evento
     autenticado)` em `core.entrada_evento` (deduplicação durável, nunca pelo id da Meta lido do
     corpo, ADR-96) e chama `entregar(tx, EventoAdmitido)`; repetido dá `Duplicada` sem
     `entregar`, e repetido com conteúdo diferente dá também o alerta `colisao`;
   - conta desconhecida: trava consultiva da quarentena **da célula** (chave de dois inteiros, a
     classe fixa e um inteiro derivado da pseudo-conta por SHA-256 na aplicação, sem `hashtext`;
     uma célula não espera a outra, issue #46 B6), deduplicação, backlog por origem e por
     célula (`Recusada("backlog_origem" | "backlog_celula")`, devolvendo a cota), e grava o corpo
     cifrado pela `CifraDaQuarentena` com `expira_em = recebido_em + retencao`.
   - rota conhecida e interpretador que recusa o corpo: o registro do evento é desfeito e a
     mensagem vira item da quarentena **na própria conta** (`EmQuarentena(motivo=
     "interpretacao")`, ver "Mensagem venenosa e interpretador lento" e "Quarentena de
     interpretação na conta").
3. Só `Admitida`, `Duplicada` e `EmQuarentena` têm `ack=True`; o `bootstrap/` responde 200 só
   depois do commit. `Recusada` tem `ack=False`: nada persistiu e a resposta é o erro do contrato,
   nunca 200 (ADR-71).

## Envelope e fila do turno (C0.6; ADR-02, ADR-55, ADR-71, ADR-95, ADR-98)

O `bootstrap/` monta `Envelopes(chaves=..., interpretador=...)` e passa `envelopes.entregar` como o
`entregar` da `Entrada`. A rota HTTP faz `preparar` sem transação; `Recusada` responde
`codigo_http(recusada)` sem abrir transação; senão `gravar` numa transação curta da conta do
`Preparado` e **só depois do commit** responde `codigo_http(resultado)`. Se o commit falhar, nada do
envelope nem da deduplicação fica, e a repetição do provedor é admitida de novo.

`codigo_http`: `Admitida`, `Duplicada` e `EmQuarentena` (inclusive `motivo="interpretacao"`) dão
200; `Recusada` nunca dá 200: `tamanho` 413, `invalida` 400, `nao_autenticada` 401,
`interpretacao` 422 (só no reprocesso de um item `interpretacao` que segue venenoso: a cópia
fica),
`taxa_origem` e `backlog_origem` 429 (a origem tenta de novo), `taxa_celula` e `backlog_celula`
503 (sobrecarga do serviço) e, quando a cópia da mensagem venenosa não persiste na quarentena da
conta (ADR-100), `taxa_namespace`, `taxa_conta` e `backlog_namespace` 429, `backlog_conta` e
`quarentena_indisponivel` 503. Outro objeto levanta `TypeError`.

`entregar(tx, evento)`, chamado pela `Entrada` depois da deduplicação:

1. `ContaDaTransacaoDivergente` se a transação não é da conta da rota (nem do canal da rota);
   `exigir_chave_da_transacao` antes de tocar nas tabelas (`ChaveDeOutraConta`).
2. O `InterpretadorDeEvento` do contrato `contracts.interpretacao` (v1; porta do conector) lê
   `MensagemRecebida` do corpo autenticado. Quando houver uma seleção de botão ou lista, o
   interpretador traz o identificador em `opcao_id`, em envelope sem texto ou mídia.
   `None` (status, por exemplo) não cria envelope, mas a deduplicação vale. O core não confia que
   o conector usou `blindar`: as `Envelopes` chamam `blindar(interpretador.interpretar)`. Qualquer
   exceção do interpretador e objeto fora do contrato viram `MensagemInvalida` do contrato,
   levantada fora do `except` (sem `__cause__` nem `__context__` com o corpo; A4); `MemoryError`
   sobe como um novo, sem argumentos nem cadeia. A chamada é medida (`cronometro`, padrão
   `time.perf_counter`) e `entregar` devolve a duração. Ver "Mensagem venenosa" abaixo.
3. `texto` passa por `redigir_links` (ADR-136) e depois por `redigir_cartoes`. Os campos estruturados, incluindo `opcao_id`,
   voltam como chegaram (ADR-95). Texto digitado que repete o identificador de um botão continua
   sendo texto.
4. Grava `core.entrada_envelope` pendente, com remetente, id da mensagem, id do evento, opção e
   texto cifrados com a chave da conta e associados a tabela, linha e campo, o índice cego do id do
   evento na versão de escrita, e uma linha em `core.entrada_captura` por mídia, na mesma
   transação, sem download (ADR-55).

Fila (cada função recebe a transação da etapa; pendente é `consumido_em` e `ilegivel_em` nulos):
`conversas_pendentes(tx, *, limite, excluir=())` (as conversas de `excluir`, até
`MAXIMO_EXCLUIDAS`, saem **antes** do limite: o worker passa as reivindicadas e em recuo, A2),
`envelopes_pendentes(tx, chave, conversa, *, limite)` (decifrados, na ordem de admissão;
`CifraIlegivel` se algum não abre), `ler_pendentes(tx, chave, conversa, *, limite)` (decifra
envelope a envelope e devolve `LeituraDaFila(envelopes, ilegiveis)`, A2),
`registrar_leitura(tx, leitura, *, falhas_de_leitura=3)` (cada ilegível soma uma falha e só sai
da fila, marcado `ilegivel_em` e cifrado para investigação, na terceira falha seguida; leitura
boa zera as falhas; M3 da revisão), `envelopes_ilegiveis(tx, *, limite)` e
`devolver_a_fila(tx, ids)` (ação do operador: limpa `ilegivel_em` e as falhas; id de outra conta
não muda nada),
`conversas_sem_resposta(tx, *, recebido_antes_de, limite)` (pendente mais antigo chegou antes do
instante: cliente sem resposta),
`ler_envelope(tx, chave, envelope_id)` (`None` se não é da conta), `marcar_consumidos(tx, ids)`
(idempotente; devolve quantos mudaram) e `capturas_pendentes(tx, *, limite=1000)`. `Envelope`,
`MensagemRecebida`, `RefConversa` e `CapturaPendente` têm `repr` sem remetente, texto, id da
mensagem nem id de mídia.

Decisões desta tarefa (regra mais segura):

- **Interpretador dentro da transação, depois da deduplicação:** a repetição não interpreta de novo
  e nada é lido antes de o evento estar autenticado e deduplicado. Por isso a porta é só CPU (sem
  rede, disco, download nem espera) sobre um corpo já limitado em tamanho.
- **Porta do contrato:** `InterpretadorDeEvento`, `MensagemRecebida` (Pydantic imutável:
  atribuir campo levanta `TypeError`; `midias` é `tuple`, e lista só é aceita por
  `model_validate_json`), `MensagemInvalida` (não é `ValueError`; mensagem só com o nome do campo),
  `resumo_para_log`, `blindar`, `TEMPO_LIMITE_DO_INTERPRETADOR` (100 ms) e
  `TAMANHO_DE_REFERENCIA` (256 KiB) moram em `contracts.interpretacao` (v1, PR #76);
  `core.entrada.api` reexporta a porta, a mensagem, os erros e as duas constantes. O fake e o kit
  de contrato estão em `contracts.fakes.interpretacao`.
- **O que o `bootstrap/` garante ao ligar a rota:** `LimitesDaEntrada.tamanho_maximo` em até
  `TAMANHO_DE_REFERENCIA` (256 KiB), com **trava na montagem** (a montagem falha se passar; o
  tempo-limite do conector só vale até esse tamanho, e o core não o impõe porque a quarentena
  aceita corpo maior; issue #81); o interpretador do conector que passou no kit
  `contracts.fakes.interpretacao.verificar_interpretador`; nada além de `resumo_para_log(erro)`
  em log de erro do interpretador; e, para `BaseException` que não é `Exception` vinda da entrega
  (`KeyboardInterrupt`, `SystemExit`, que o `blindar` deixa passar como vieram), nenhum log dos
  `args` nem do traceback: eles podem carregar o corpo (issue #81). `MemoryError` já sai novo,
  sem argumentos nem cadeia.
- **Remetente e WAMID cifrados, sem índice cego:** ficam só cifrados com a chave da conta (ADR-98).
  A deduplicação continua pelo id do evento autenticado (ADR-96), não pelo WAMID (alinhamento do
  texto com o `core/AGENTS.md`: issue #70, A5). O índice cego do id da mensagem e do remetente
  que não é telefone exige finalidade nova em `contracts.privacidade.FinalidadeDoIndice`: pedido
  de contrato quando a busca por eles existir.
- **Conversa e mídias em claro:** são ids opacos do provedor (conversa do Chatwoot, id de mídia) e
  a fila agrupa por conversa sem chave. Barreira barata, agora no modelo do contrato (revisão
  B4): conversa com telefone (10 dígitos seguidos, mesmo com separadores), `@` ou `wamid.`
  (`IdDaConversa`, ADR-117) e id de mídia com `://` dão `MensagemInvalida`, sem eco do valor. O contrato v1 fixa `conversa` e `midias` como ids opacos
  do provedor, nunca telefone nem URL; a barreira não substitui essa garantia do conector.
- **Envelope consumido:** `consumido_em` marca a saída da fila, por turno ou porque um humano já
  respondeu (C0.20); o envelope fica para o histórico até
  o prazo da conta (ver "Retenção").
- **Ordem de admissão:** `admitido_em` (`clock_timestamp()` do banco, um relógio para todos os
  processos) e o id; sem sequência, para não exigir privilégio novo do papel da aplicação.
  "Em ordem" vale entre envelopes **já confirmados** (revisão B6): `admitido_em` é o instante da
  gravação, não do commit. Duas admissões concorrentes da mesma conversa podem confirmar fora da
  ordem de `admitido_em`; se o worker reivindicar entre os dois commits, o envelope mais antigo que
  confirmou depois entra no turno seguinte. Ordem estrita de chegada não é prometida.
- Segunda barreira contra envelope duplicado: `UNIQUE (tenant_id, namespace, id_evento_indice)`
  (só na versão de escrita; a primeira barreira, `core.entrada_evento`, consulta todas as vivas).

## Entrada por leitura (C0.20; ADR-110)

Em canal cujo aviso só acorda a leitura, o que vira envelope é a mensagem lida pela porta
`contracts.leitura.LeitorDeConversas`. A deduplicação, a cifra, a fila e o worker são os mesmos.
`LeituraDoCanal` separa as etapas de banco das de rede; o `bootstrap/` as alterna e confirma cada
transação:

| Varredura (uma por minuto e por canal) | Aviso de uma conversa | Onde |
| --- | --- | --- |
| `iniciar(tx, canal)` | — | transação curta |
| `listar(leitor, varredura)` | — | rede |
| `planejar(tx, listagem)` | `planejar_aviso(tx, conversa)` | transação curta |
| `ler(leitor, plano)` | `ler(leitor, plano)` | rede |
| `gravar(tx, feita)` | `gravar(tx, feita)` | transação curta |

`vigiar(tx, canal)` roda numa tarefa separada, porque é a varredura que pode ter parado.

- **Uma mensagem, um envelope.** O evento é o `MensagemLida.id`, no namespace `leitura:<canal>`.
  Aviso repetido, varredura repetida e os dois ao mesmo tempo dão um envelope só.
- **Ponto de partida.** A primeira chamada de `iniciar`, `vigiar` ou `planejar_aviso` grava a hora em
  `partida`. Mensagem escrita antes é histórico: não vira envelope nem alerta. Ligue a varredura
  antes de anunciar o canal.
- **Até onde lê.** Volta até a página da última mensagem já tratada e a relê inteira, porque uma
  mensagem pode ficar visível atrás de outra mais nova. Nunca se guia pela hora: mensagem entregue
  com atraso tem hora antiga.
- **Marca.** Avança só na transação que grava as mensagens, até o maior `alterada_em` da primeira
  página, e a rodada seguinte ainda volta `folga` atrás. Se duas rodadas do mesmo canal se cruzam,
  a que grava depois é descartada (`superada`).
- **Falha de uma conversa não segura as outras.** Ela fica devida (`devida_em`) e é relida na rodada
  seguinte; depois de `falhas_da_conversa` seguidas, alerta e passa a ser relida em rodízio. O que
  não coube na rodada também fica devido. De uma leitura que falhou no meio, nada se grava. A
  conversa gravada com um id que o contrato hoje recusa (ADR-117) conta como falha na rodada
  que chega a ela: não é lida, alerta igual, não toma a vaga das outras, e o canal segue. Isso vale para a linha do
  banco: se o provedor ainda lista essa conversa, a listagem falha e alerta `varredura_parada`
  (#228, item 1).
- **Humano respondeu.** Conta como respondida a mensagem registrada **e** escrita antes da dele: a
  resposta do celular pode ser registrada atrasada, atrás de uma mensagem que ele não viu, e essa
  continua na fila. A respondida entra no histórico, fora da fila, e as pendentes mais antigas da
  conversa saem dela, inclusive a ilegível. Se o worker está com uma delas na mão, a conversa inteira
  é relida na rodada seguinte e a última vista não avança. Um turno que já as tinha reivindicado não
  se registra. Mensagem do bot não conta: ele pode não ter visto a do cliente.
- **O atendente assume e devolve (C0.24; ADR-115).** Vale a ordem dos registros no trecho lido:
  mensagem de humano que nenhum encerramento fecha assume a conversa, e encerramento feito por uma
  pessoa, quando é o último sinal, a devolve ao bot e derruba a resposta que ainda não saiu. `gravar`
  passa a troca à porta `ControleDaConversa` na mesma transação, antes de pôr as mensagens na fila.
  O encerramento também responde a tudo o que veio antes dele.
- **Cada registro vale uma vez (#244).** Toda mensagem de humano e todo encerramento lidos ficam em
  `core.entrada_evento`, no namespace `atendente:<canal>` (marca e conversa, cifradas e por índice
  cego), tenham trocado o controle ou não. Só o que ainda não foi visto troca quem atende: reler a
  página não desfaz uma troca feita depois por outro caminho, e o registro que o provedor deixa de
  mostrar (quem resolveu foi removido ou renomeado, mensagem apagada) não faz o anterior valer de
  novo. A mensagem de humano nova assume mesmo fora de ordem, atrás de outra já vista.
  O registro cobre também a hora de escrita, em segundos: o provedor reinstalado ou voltando a um
  backup reemite ids, e o mesmo id com outra hora é outra mensagem, que assume o controle e gera
  `colisao`, uma vez por hora nova.
  `sinal_do_atendente_cifrado` guarda o último sinal aplicado: se outra leitura o trocou depois do
  plano desta, só esta conversa é desfeita e lida de novo.
  Humano no histórico, antes de `partida`, conta: a primeira leitura volta até achar um sinal ou até
  o começo da conversa. A leitura que para em `paginas_por_conversa` sem achar sinal deixa a
  conversa com o humano, com `leitura_falhou`: na dúvida, o bot não fala.
- **Pergunta que o atendente não viu.** A resposta do celular registrada atrás da pergunta cala o
  bot, e o provedor deixa de mostrar o cliente esperando. A espera fica em `nao_vista_desde` e gera
  `espera_vencida` no mesmo prazo, uma vez; acaba se o atendente escreve de novo ou encerra.
- **Ordem das travas.** `gravar` pega a conversa do core e o controle, depois a linha de
  `core.entrada_leitura`, depois os eventos, e nunca espera pela fila. Mude a ordem e duas leituras
  da mesma conversa se travam.
- **`recebido_em`** é a hora em que o cliente escreveu; `atrasado` conta a partir dela.
- **`contato`** é o id para responder, cifrado como o remetente.
- **`ultima_vista(tx, chave, conversa)`** é o que o envio confere (C0.21). No turno, leia-a **antes**
  da fila, na mesma transação, e guarde-a com `fixar_vista` depois de mexer na fila.
- **Releitura (C0.21).** `devolver_para_releitura(tx, conversa, ids)` devolve à fila as mensagens da
  resposta que caiu porque a conversa mudou. A conversa só volta a um turno depois de uma leitura
  planejada com essa exigência já gravada, que volta até a mensagem fixada: assim ela acha o humano
  que respondeu no meio, mesmo que outra leitura já tenha passado dele. A leitura que falha mantém a
  conversa segura; a conversa que o provedor não tem mais é solta. Se ela para em
  `paginas_por_conversa` antes de chegar lá, o que não foi alcançado sai da fila, com o alerta
  `leitura_falhou`, porque o humano pode estar no trecho não lido. `conversas_a_reler(tx, limite=)`
  dá ao worker as que ele deve ler já; as que falharam ficam com a varredura.
- **Colisão.** O resumo cobre só conversa, id e hora de escrita. Texto, mídia, contato e remetente
  mudam sozinhos no provedor e não disparam o alerta. A hora não muda entre leituras da mesma
  mensagem; no Chatwoot ela é `created_at` ou `external_created_at`.

Limites aceitos: mensagem que fica visível atrás da página da última tratada não é lida (a lista de
espera alerta); acima de `paginas_por_conversa` a leitura para, com alerta; edição da mensagem no
provedor não muda o envelope; o registro do atendente que o core nunca leu ainda vale quando aparece
(uma mensagem antiga pode calar o bot; um encerramento antigo, atrás de uma mensagem que o provedor
apagou, pode devolvê-lo, mesmo que o controle tenha sido tomado por código depois dele); na primeira
leitura depois desta mudança, só o último sinal aplicado conta como visto, então uma conversa já
relida pode voltar ao atendente uma vez; o encerramento não tem hora, então um id de encerramento
reemitido conta como visto e a conversa segue com o humano até outro; se o provedor reescrever a
hora de uma mensagem do atendente (no Chatwoot, se `external_created_at` sumir da mensagem, por
exemplo ao apagá-la; não verificado), ela assume o controle uma vez, com `colisao`; a varredura que
troca o controle de várias conversas pode cruzar com a admissão de vários envios, e então o banco
desfaz uma das duas: a conversa é lida na rodada seguinte, ou o envio volta à fila com o alerta
`conferente_indisponivel`.

## Retenção (issue #230; ADR-39, ADR-49, ADR-129)

`RetencaoDaEntrada` apaga o que passou do prazo, por conta. O `bootstrap/` roda cada item de `etapas`
numa transação curta, repete enquanto algum lote vier cheio e alerta quando `atrasada(tx)`.

| Tabela | Prazo padrão | Contado de |
| --- | --- | --- |
| `core.entrada_envelope` (texto cifrado) e as capturas dele em `core.entrada_captura` | 90 dias | quando saiu da fila |
| `core.entrada_evento` (o que impede admitir duas vezes) | 180 dias | hora da mensagem |
| `core.entrada_quarentena_descarte` | 180 dias | descarte |
| `core.entrada_quarentena`, itens da conta | o prazo fixado na gravação | `expira_em` |

- **Mensagem antiga nunca volta como nova.** Apagar o registro de uma mensagem que ainda aparece na
  conversa a faria ser lida e respondida de novo. Por isso a leitura trata como histórico a mensagem
  sem registro escrita há mais de `LimitesDaLeitura.idade_maxima` (30 dias), e o registro dura no
  mínimo 90 dias. Consequência: processo parado por mais de 30 dias não responde o que ficou para
  trás dessa idade. `espera_vencida` alerta se o provedor ainda mostra o cliente esperando; se um bot
  escreveu depois dele, não há resposta nem alerta.
- **O banco segura o mínimo.** Um gatilho recusa apagar das duas trilhas a linha com menos de 90
  dias, qualquer que seja a configuração. A aplicação não tem `UPDATE` nelas, então também não
  envelhece a linha para apagá-la. O envelope não tem gatilho: o prazo dele (mínimo de um dia) é
  conferido também no relógio do banco, o mesmo de `consumido_em`.
- **Exclusão de conta (#134):** os gatilhos barram até o papel dono. As duas trilhas precisam do
  mesmo caminho controlado que a exclusão der a `autorizacao_auditoria`.
- **O que não vence:** envelope pendente e envelope ilegível, porque há cliente sem resposta, com
  alerta; e, em `core.entrada_evento`, o registro do que o atendente fez (namespace que começa com
  `atendente`, #244): apagado, ele voltaria a trocar quem atende a conversa. A limpeza o pula, e um
  gatilho próprio recusa apagá-lo com qualquer idade. Só sai na exclusão da conta, até haver uma
  regra que o trate como histórico.
- **Atraso** é medido nos dados (algo passou do prazo há mais de `tolerancia`, um dia), não na
  memória do processo: limpeza que nunca roda também alerta. Processo religado depois de mais de um
  dia parado pode alertar uma vez, antes da primeira limpeza.
- Fica de fora a quarentena **sem conta** (`Entrada.descartar_vencidas`) e a trilha de descarte dela:
  precisam da chave da célula e entram com o canal por webhook (#231).

## Id do evento cifrado e índice cego (issue #54; ADR-95, ADR-97, ADR-98)

`core.entrada_evento`, `core.entrada_quarentena`, `core.entrada_quarentena_descarte` e
`core.entrada_envelope` não guardam mais o id do evento em claro
(`202612101400_claude_entrada_id_evento_cifrado.sql`): `id_evento_cifrado` (AES-GCM com a chave da
conta; na quarentena e no descarte, a da pseudo-conta, ADR-97; dado associado com tabela, linha e
campo) e `id_evento_indice` (índice cego `v<n>:<64 hex>`), os dois com classe `pessoal`. A
deduplicação é `UNIQUE (tenant_id, namespace, id_evento_indice)` e nada do id vai ao SQL em claro.

- `Entrada(..., chaves=..., versoes_do_indice=VersoesDoIndice((1,)))`: `chaves(conta)` sem I/O,
  inclusive a da pseudo-conta `quarentena-<celula>`; o `bootstrap/` passa as mesmas versões às
  `Envelopes`. A fonte é chamada por `gravar` concorrentes com a transação aberta, então é só
  consulta em memória, segura entre threads, do que o `bootstrap/` já carregou: nada de cofre nem
  rede dentro dela (ADR-89). Criar chave é passo de provisionamento, fora da transação, e só para a
  pseudo-conta `quarentena-<celula>` ao subir a célula (ADR-97); para conta real, chave ausente é
  `ChaveDaContaAusente`, com falha e alerta, nunca criação: o cofre não distingue conta nova de
  conta excluída, e recriar a chave reabriria a gravação de dado pessoal de quem pediu exclusão
  (ADR-11). Nesse provisionamento, processos que sobem juntos disputam o compare-and-set do cofre:
  quem perde (`ChaveJaExiste` de `criar_chave_da_conta`) relê a vencedora com `chave_da_conta`,
  sem sobrescrever, para que todos usem a mesma chave e o índice cego deduplique (ADR-95). O
  `ChavesSobDemanda` dos testes junta os dois passos na chamada, para não exigir preparo em cada
  teste, e trata a corrida assim; a regressão
  `test_primeira_chave_da_conta_criada_em_corrida_relida_por_quem_perde` a força.
- **Versões vivas (ADR-98):** a deduplicação consulta o índice de **todas** as versões de
  `VersoesDoIndice` (a primeira é a de escrita), sob trava consultiva derivada do índice da menor
  versão viva, para que dois processos em versões diferentes não admitam o mesmo evento. Rotação
  em dois passos: todos com `(1, 2)` (escreve `v1`, consulta as duas), depois `(2, 1)`; a `1` só
  sai da lista quando nenhuma linha a usa (reindexação em lote: pendente, não implementada).
- **Índice provisório (pedido de contrato):** `contracts.privacidade.FinalidadeDoIndice` não tem
  finalidade para id de evento. Até ter, `infra/id_evento.py` calcula o índice no mesmo formato de
  `indice_cego` (HMAC-SHA256 com `core.base.api.chave_do_indice`, prefixo, finalidade `id_evento`
  e versão na mensagem), com normalização identidade. Pedido ao `arquiteto-contratos`:
  `FinalidadeDoIndice.ID_EVENTO = "id_evento"` com normalização identidade; com o mesmo formato, a
  troca não muda nenhum índice gravado.
- **Migração:** o SQL não tem a chave da conta para indexar linhas antigas. As tabelas nunca foram
  ligadas a rota no `bootstrap/` e estão vazias; se houver linha, o `ADD COLUMN ... NOT NULL`
  falha e a migração inteira é desfeita, sem perder deduplicação. Instalação com dado precisaria
  de migração em duas fases com reindexação pela aplicação.
- Log e trace: `core/entrada` não loga; desde a C0.7b abre o span `entrada.envelope` só por
  `core.observabilidade.api` e grava o `traceparent` desse span em `core.entrada_envelope`
  (coluna `traceparent`, classe `interna`; nunca lido de cabeçalho nem do corpo do cliente). O
  worker de `conversas` o retoma (teste `test_entrada_nao_loga_e_so_instrumenta_pela_api_da_observabilidade`);
  alertas são agregados sem id. O teste de que o **conector** não leva o WAMID a log nem a trace
  segue no gate do #46.

## Mensagem venenosa e interpretador lento (achados A1 e A4 do #69; ADR-100)

Na `Entrada._admitir`, o registro do evento e o `entregar` rodam num ponto de salvamento
(`core.base.api.ponto_de_salvamento`, ADR-99). Se o interpretador falha (`MensagemInvalida`
genérica, ver acima), só o bloco é desfeito: nenhum evento nem envelope fica, e sai o alerta
agregado `interpretacao` por origem, sem corpo nem id, sempre em memória (fora da transação, que
pode ser desfeita). A cota da origem consumida **não** é devolvida: cada repetição do provedor
reinterpreta o corpo e conta contra ela até o 200, então a repetição se contém em `taxa_origem`.

Daí em diante (ADR-100, item 1(a), escolha de quem orienta o projeto):

- **Na borda**, a mensagem vira item da quarentena na própria conta (seção "Quarentena de
  interpretação na conta"): `EmQuarentena(motivo="interpretacao")`, e o `bootstrap/` responde 200
  **só depois do commit** da cópia (ADR-02, ADR-71: entrada autenticada, dentro dos limites e não
  interpretável não é "entrada inválida"; persiste e recebe ACK). Repetição do mesmo evento dá
  `Duplicada` (200), sem item novo.
- **Se a cópia não persiste** (taxa ou backlog da conta ou do namespace, limites da conta
  ausentes, erro do banco), nada fica, nem o alerta durável, que seria desfeito com a cópia: a
  resposta é `Recusada` com 429 ou 503, nunca 200, e sai o alerta agregado `interpretacao` mais o
  do motivo da recusa (`backlog_conta` quando o backlog está cheio, por exemplo), sem corpo nem id.
- **No reprocesso de um item `interpretacao`** (já na quarentena da conta), a falha dá
  `Recusada("interpretacao")` e nada mais é gravado: a cópia que está na quarentena fica (#78).
- **No reprocesso de um item `sem_rota`** cuja rota passou a existir (issue #88, B1), a falha faz
  o mesmo que na borda: a cópia vai para a quarentena **da conta** (mesmo serviço
  `QuarentenaDaConta`, chave, limites, retenção e alerta durável da conta) e o resultado é
  `EmQuarentena(motivo="interpretacao")` com o `quarentena_id` do item da célula, que só então
  pode ser apagado (`apagar_da_quarentena`). Repetir o reprocesso dá `Duplicada` com o mesmo
  `quarentena_id`, sem cópia nova. Se a cópia na conta não persiste (limites ausentes, backlog ou
  taxa da conta, erro do banco), o resultado é a `Recusada` do motivo e o item da célula fica.
  Antes, o item ficava na pseudo-conta com o prazo curto e o descarte apagava a única cópia.

Testes: `tests/test_quarentena_da_conta.py`; os testes da borda que esperavam
`Recusada("interpretacao")` com 422 (`test_envelope_bordas.py`, `test_gate_entrada.py`,
`test_interpretacao_lenta_que_falha.py`, `test_interpretador_do_contrato.py`) passaram a esperar
`EmQuarentena(motivo="interpretacao")` com 200, sem evento nem envelope e com a cópia cifrada.

Interpretador lento: as `Envelopes` medem só a chamada ao interpretador (`time.perf_counter`) num
`try`/`finally` e `entregar` devolve a duração; acima de `TEMPO_LIMITE_DO_INTERPRETADOR` (100 ms, do
contrato) a `Entrada` anota o alerta `interpretacao_lenta`. Quando a interpretação falha, a
`MensagemInvalida` do contrato não leva a duração: o `finally` a anota em `evento.medida`
(`MedidaDaInterpretacao`, um objeto por evento criado pela `Entrada`, só com a duração), e a
`Entrada` a lê depois de converter o erro em `Recusada("interpretacao")` (issue #81). Assim um
corpo hostil que faz o conector gastar 300 ms e falhar gera `interpretacao` e
`interpretacao_lenta`, sem corpo nem `resumo_para_log`; a exceção segue exata e sem cadeia. A
entrega inteira (com a trava e o banco) também é cronometrada pela `Entrada` (`cronometro`, padrão
`time.perf_counter`) contra `LimitesDaEntrada.teto_da_interpretacao` (padrão 500 ms). Um
`entregar` que não seja o das `Envelopes` e não anote a medida só conta com esse teto na falha. No
máximo um alerta por evento; o resultado não muda. Não há
tempo-limite em processo: o teste de pureza (sem socket nem disco) e de tempo do interpretador é o
kit de contrato do conector (`verificar_interpretador`, X0.4). O alerta é agregado e não leva nem
o `resumo_para_log` do erro: só a contagem por origem.

## Premissas do autenticador

O `Autenticador` é injetado pelo `bootstrap/` (um por namespace). Ele garante:

- o `id_evento` que devolve está coberto pela credencial: entra no que a assinatura cobre, ou é
  lido do corpo assinado. Id alegado fora disso (cabeçalho solto, por exemplo) não pode voltar:
  quem repete uma requisição válida trocando o id admitiria o mesmo evento outra vez;
- o id do evento é único no namespace (o id da mensagem por instalação do Chatwoot, por exemplo;
  nunca o id original da Meta, ADR-96). Como defesa em profundidade o id já fica só cifrado, e a
  deduplicação é pelo índice cego dele, `(namespace, id_evento_indice)`, em todas as versões vivas
  (ADR-98, #54; ver "Id do evento cifrado e índice cego"). O mesmo evento com conteúdo diferente (comparado pelo `resumo`, HMAC do corpo como recebido com a chave da conta, ver "Tabelas") não entra, recebe
  ACK e gera o alerta agregado `colisao`. Provedor que muda bytes do corpo no retry também gera
  `colisao`: o alerta é para investigar, o evento repetido nunca é admitido duas vezes.

## Alertas

A `api` nunca abre, confirma nem desfaz transação (ADR-82) e nunca loga. O que a operação precisa
sai por `drenar_alertas()`: um `AlertaAgregado(motivo, celula, origem, quantidade)` por
`(motivo, origem)`, sem corpo, credencial nem id de evento; `origem` é `None` nos motivos de célula e
nos anteriores à autenticação. O motivo `quarentena` sinaliza cliente sem resposta (critério 6) e
`descarte`, item vencido; `colisao`, mesmo `(namespace, id_evento)` com conteúdo diferente;
`conteudo_divergente`, cifrado da quarentena que não abre (`CifraIlegivel`) ou não é da linha
(`ConteudoDivergente`) no reprocesso, ou id do evento da quarentena que não abre na listagem e
no descarte; `interpretacao`, mensagem venenosa (cliente sem resposta, critério 6), tenha a cópia
persistido ou não; `taxa_namespace`, `taxa_conta`, `backlog_namespace`, `backlog_conta` e
`quarentena_indisponivel`, a cópia da mensagem venenosa que não persistiu (ADR-100);
`interpretacao_lenta`, entrega acima do teto.

Alertas **duráveis** da leitura (ADR-110), na transação que os constata: `varredura_parada`
(referência à linha do canal, repetido a cada `repetir_alerta` enquanto durar), `leitura_falhou`,
`relogio_adiantado` (referência à linha do canal, no máximo um por canal a cada `repetir_alerta`,
entregue ou não o anterior: mensagem de cliente com hora mais de `adiantamento_tolerado`, 5 s, à
frente da nossa; o canal se acha em `core.entrada_varredura.canal_id`),
`espera_vencida` (um por espera, mesmo que nenhuma mensagem tenha entrado; também na espera que só
`nao_vista_desde` guarda) e `colisao`, com
referência à linha da conversa em `core.entrada_leitura`.

Alertas **duráveis** da quarentena da conta (ADR-100): `core.efeitos.api.registrar_alerta`
na transação da conta, módulo `entrada` (`MODULO_DO_ALERTA`), motivo do catálogo
`MotivoDoAlertaDuravel` (`interpretacao` ao gravar o item, `descarte` ao descartá-lo, `colisao`
quando o mesmo evento chega com outro corpo, issue #88 B4), referência ao id do item, sem corpo
nem id do evento.

**Colisão na quarentena da conta (decisão do #88, B4):** a resposta segue `Duplicada` (200) e o
corpo novo **continua não gravado**: o item guardado é a referência, a premissa de id único por
namespace falhou e guardar o segundo corpo exigiria outra linha para o mesmo índice (a
deduplicação é `UNIQUE (tenant_id, namespace, id_evento_indice)`). O que muda é o alerta: além do
agregado `colisao`, sai o durável `colisao` na mesma transação, com referência ao id do item
guardado. Cada repetição com corpo diferente grava um alerta (o volume é contido pela taxa da
origem, que a repetição consome). A colisão contra `core.entrada_evento` (evento já admitido) e
na quarentena da célula segue só com o alerta agregado, até a ligação dos alertas da entrada ao
destino durável (#63). Desfeita a transação, o alerta some com o item; a
entrega (reservar, entregar sem transação, confirmar, filtrando por `modulo="entrada"`) é a do
`core/efeitos/README.md` e fica para a ligação no `bootstrap/`. O dicionário de alertas guarda até 1024 chaves; o excedente agrega sem
origem.

## Quarentena (ADR-57, ADR-97)

- Código em `servicos/quarentena.py` (`Quarentena`), montada e chamada pela fachada `Entrada` de
  `servicos/admissao.py`; quem chama de fora usa só a `api`.
- Mora no schema `core`, sob a pseudo-conta reservada `quarentena-<celula>`
  (`Entrada.conta_da_quarentena`), com a RLS por conta de sempre. A célula precisa caber no formato
  da conta (`quarentena-` e a célula em `[a-z0-9-]`, até 53). Nenhuma rota leva a ela: o diretório recusa vincular conta com o
  prefixo `quarentena-`, rota recebida para conta reservada vai para a quarentena, e o banco recusa
  o prefixo trocado nos dois sentidos.
- O conteúdo cifrado leva a origem e o id do evento junto do corpo: um cifrado copiado para outra
  linha levanta `ConteudoDivergente` no reprocesso.
- Reprocesso (job do operador): `listar_quarentena(tx, origem)` na transação da pseudo-conta lista
  só o que ainda está no prazo (`expira_em > agora`), mesmo que o descarte não tenha rodado;
  `preparar_reprocesso(item)` decifra e resolve a rota (`None` se segue desconhecida ou se o item
  venceu); cifrado ilegível ou de outra linha levanta a exceção e anota `conteudo_divergente`;
  `gravar` confere o prazo de novo (`QuarentenaVencida`, nada gravado) e grava na
  transação da conta, pela admissão normal (sem a taxa da borda), com `recebido_em` da primeira
  chegada e `atrasado` se passou do `frescor`; só então, depois do commit,
  `apagar_da_quarentena(tx, item, resultado=<o que gravar devolveu>)` em outra transação. Queda
  entre as duas etapas não duplica: o reprocesso seguinte dá `Duplicada`.
- **Protocolo do apagamento (M1 da revisão do gate; issue #78):** só `Admitida` ou `Duplicada`
  do reprocesso **deste** item liberam o apagamento; no item `sem_rota`, também
  `EmQuarentena(motivo="interpretacao")` deste item, a cópia gravada na quarentena da conta quando
  a interpretação recusa a mensagem (issue #88, B1). `preparar_reprocesso` põe o id do item no
  `Preparado` (`quarentena_id` e `motivo_da_quarentena`) e `gravar` o devolve no recibo
  (`Admitida.quarentena_id`, `Duplicada.quarentena_id` ou `EmQuarentena.quarentena_id`, fora da
  comparação e do `repr`); `apagar_da_quarentena` confere
  `resultado.quarentena_id == item.id`. Qualquer outro resultado levanta
  `ReprocessoNaoConfirmado` e a cópia fica, porque ela é a única: `Recusada` de uma mensagem
  venenosa cuja cópia não persistiu na conta, `Recusada` de backlog, recibo montado à mão (`Admitida()` sem id ou com
  id de outro tipo), recibo da borda (sem `quarentena_id`), recibo do reprocesso de outro item
  (laço de lote com defeito) ou colisão: o mesmo id de evento já admitido na conta com outro
  conteúdo dá `Duplicada` **sem** `quarentena_id` e o alerta `colisao`, e a cópia divergente
  fica para investigação (B2 da revisão de segurança). O job do operador nunca apaga sem o resultado confirmado do
  reprocesso. Limite: um recibo forjado com o id certo passa; a conferência protege contra erro de
  quem chama, não contra código hostil dentro do processo.
- `descartar_vencidas(tx, *, lote=1000)` apaga, em lotes, o que tem `expira_em <= agora` e grava
  `core.entrada_quarentena_descarte` sem conteúdo; repetir não duplica o registro.
- Número de cartão (ADR-95, ADR-97): o corpo fica cifrado com prazo curto e descarte sem conteúdo
  e **não** é redigido ao reprocessar. O pagamento previsto é página hospedada com Apple Pay ou
  Google Wallet (o cliente não digita cartão no chat); a redação de texto livre segue nos pontos de
  gravação do envelope, log e envio ao modelo, e o reprocesso passa pela admissão normal.
- Cifra: `CifraDaQuarentena` é injetada. Em produção, `CifraDaQuarentenaPorChave(chave, celula=...)`
  usa a cifra de `core/base` com a chave da pseudo-conta (`chave_da_conta(cofre, mestra,
  conta_da_quarentena(celula))`); chave de outra conta levanta `ChaveDeOutraConta`. O corpo
  decifrado segue para `entregar`, que recifra com a chave da conta (C0.6).

## Quarentena de interpretação na conta (ADR-100, item 1(a))

Código em `servicos/quarentena_da_conta.py` (`QuarentenaDaConta`), montada e chamada pela
`Entrada`. O item `interpretacao` **não é** a quarentena da ADR-57 (já tem conta): só reaproveita
a tabela `core.entrada_quarentena`, a deduplicação, o backlog, o prazo, o descarte sem conteúdo e
o reprocesso pelo operador com o protocolo do #78 (`quarentena_id`, intacto).

- **Na conta, com a chave da conta:** `tenant_id` da conta da rota, `motivo` `interpretacao`,
  corpo empacotado com origem e id do evento e cifrado com a chave da conta (dado associado com
  tabela, linha e campo, `infra/cifra.py`: `cifrar_conteudo_da_conta`), id do evento cifrado e
  índice cego com a chave de índice da conta (ADR-11, ADR-98). A chave da pseudo-conta segue
  restrita à entrada sem conta (ADR-57); a exclusão, a exportação e o apagamento da chave da conta
  (ADR-39, ADR-60) cobrem o item. A RLS da conta vale: o item não existe para outra conta.
- **Limites da conta, fora do orçamento da célula (ADR-06, ADR-71):** a `Entrada` recebe
  `limites_da_conta(conta) -> LimitesDaQuarentenaDaConta` (sem I/O), com `backlog_por_conta`,
  `backlog_por_namespace`, `taxa_por_conta`, `taxa_por_namespace` (por `LimitesDaEntrada.janela`,
  em memória por processo, `dominio/cotas.py`: `CotasDaConta`) e `retencao`. Sem ele, ou se ele
  falha ou devolve outro tipo, a cópia não persiste: `Recusada("quarentena_indisponivel")` (503).
  Deduplicação antes dos limites, inclusive antes de ler a configuração: a repetição de um item
  já guardado tem ACK (`Duplicada`, 200) mesmo com o backlog cheio e mesmo se os limites da conta
  sumiram ou falham depois de o item estar guardado (issue #88, B3). A gravação roda sob trava consultiva da conta (`pg_advisory_xact_lock(classe,
  inteiro)`, o inteiro por SHA-256 da conta na aplicação), sem esperar pelas outras contas, e num ponto de salvamento: erro do banco
  desfaz só a cópia e devolve a taxa consumida (o teste monta taxa 1 por conta e por namespace e
  falha sem a devolução, issue #88, B2).
- **Retenção da conta (ADR-49, ADR-39):** `expira_em = recebido_em + retencao` da conta, fixado na
  gravação; precisa cobrir o tempo de corrigir o conector. O prazo curto de
  `LimitesDaEntrada.retencao` (ADR-57, ADR-97) segue só para a entrada sem conta.
- **Operador e jobs:** `listar_quarentena_da_conta(tx, origem, *, limite=1000)` na transação da
  conta (a pseudo-conta levanta `ContaDaTransacaoDivergente`), só itens no prazo;
  `preparar_reprocesso(item)` decifra com a chave da conta e devolve `None` se o item venceu ou se
  a rota da origem já não leva à conta do item; `gravar` na transação da conta; e
  `apagar_da_quarentena(tx, item, resultado=...)` na transação da conta do item, com a mesma
  conferência do `quarentena_id`. `descartar_vencidas_da_conta(tx, *, lote=1000)`, na transação de
  cada conta, apaga os vencidos, grava `core.entrada_quarentena_descarte` com `motivo`
  `interpretacao`, sem conteúdo, e o alerta durável `descarte` por item. A leitura do conteúdo
  continua só do operador, e a leitura auditada é pendência do #46.
- **Nada em claro:** mensagem de erro, `repr` e alerta sem eco do corpo; WAMID e telefone nunca
  crus em log, trace, erro ou `repr` (ADR-95, ADR-98).

## Tabelas (`migrations/core/202612091100_claude_entrada_quarentena.sql` e C0.6)

| Tabela | Colunas | Observação |
| --- | --- | --- |
| `core.entrada_evento` | `tenant_id`, `id`, `namespace`, `conexao`, `id_evento_cifrado` e `id_evento_indice` (`pessoal`), `resumo` (`pessoal`), `recebido_em`, `admitido_em` | Único por `(tenant_id, namespace, id_evento_indice)`; conta real, nunca `quarentena-`; também guarda os registros do atendente já vistos (`atendente:<canal>`) |
| `core.entrada_quarentena` | `tenant_id`, `id`, `namespace`, `conexao`, `id_evento_cifrado` e `id_evento_indice` (`pessoal`), `conteudo_cifrado` (`pessoal`), `resumo` (`pessoal`), `recebido_em`, `expira_em`, `motivo` (`interna`) | `quarentena-*` só com `motivo` `sem_rota`, conta real só com `interpretacao` (`202612111010_claude_entrada_quarentena_da_conta.sql`, ADR-100); único por `(tenant_id, namespace, id_evento_indice)` |
| `core.entrada_quarentena_descarte` | `tenant_id`, `id`, `namespace`, `conexao`, `id_evento_cifrado` e `id_evento_indice` (`pessoal`), `recebido_em`, `descartado_em`, `motivo` (`interna`) | Sem conteúdo; a mesma amarração conta e motivo; único por `(tenant_id, namespace, id_evento_indice, recebido_em)` |
| `core.entrada_envelope` | `tenant_id`, `id`, `namespace`, `id_evento_cifrado` e `id_evento_indice` (`pessoal`), `canal_id`, `conversa`, `remetente_cifrado` (`pessoal`), `id_mensagem_cifrado` (`pessoal`), `texto_cifrado` (`pessoal`), `midias`, `recebido_em`, `atrasado`, `admitido_em`, `consumido_em`, `ilegivel_em`, `contato_cifrado` (`pessoal`), `opcao_id_cifrado` (`pessoal`) | C0.6 (`202612101200_claude_entrada_envelope.sql`, `202612101410_claude_entrada_envelope_ilegivel.sql`) C0.20 (contato) e C2.7 (opção); único por `(tenant_id, namespace, id_evento_indice)` |
| `core.entrada_captura` | `tenant_id`, `id`, `envelope_id`, `posicao`, `midia`, `estado`, `criada_em` | C0.6; uma por mídia do envelope, `estado` só `pendente` até o downloader (ADR-55) |
| `core.entrada_varredura` | `tenant_id`, `id`, `canal_id`, `partida`, `marca`, `rodada`, `completa_em`, `parada_alertada_em`, `relogio_alertado_em` | C0.20 (`202612221000_claude_entrada_leitura.sql`) e `202612242300_claude_entrada_relogio_por_canal.sql`; uma por canal |
| `core.entrada_leitura` | `tenant_id`, `id`, `canal_id`, `conversa`, `devida_em`, `tentada_em`, `falhas`, `espera_alertada`, `colisao_em`, `nao_vista_desde`, `ultima_vista_cifrada` e `sinal_do_atendente_cifrado` (`pessoal`) | C0.20 e C0.24 (`202612232200_claude_entrada_atendente.sql`); uma por conversa lida, devida ou em espera |

Todas com chave `(tenant_id, id)` UUIDv7, RLS forçada com a política de `core/base` e classe em cada
coluna. `namespace`, `conexao` e `id_evento_indice` usam `COLLATE "C"` (teste de catálogo): a igualdade já
seria exata com qualquer colação determinística, que é o caso da colação do banco; o `"C"` fixa
também a ordem byte a byte nos índices, sem depender da colação do banco.

**`resumo` com chave (issue #46, item 10):** HMAC-SHA256 do corpo como recebido
(`infra/resumo.py`), com chave derivada da chave da conta do escopo da linha: a da conta da rota
em `core.entrada_evento` e no item `interpretacao`, a da pseudo-conta `quarentena-<celula>` no item
`sem_rota`. Derivação: HMAC de `chave_do_indice(chave, versao=1)` com o rótulo
`fizzit/entrada/resumo-do-corpo/v1`, separado das mensagens do índice cego; a versão é fixa e não
acompanha a rotação de `VersoesDoIndice` (senão a repetição de evento antigo daria falsa colisão).
A troca da chave mestra só reembrulha a chave da conta, sem mudar o material dela, então o resumo
não muda. Se um dia a chave da conta for trocada (#228), o resumo já gravado deixa de bater e a
repetição do evento daria falsa colisão.
Classe `pessoal` (pseudônimo do conteúdo). Antes era o SHA-256 sem chave, que deixava confirmar
um corpo curto por tentativa offline. A migration `202612121000_claude_entrada_resumo_com_chave.sql`
falha fechada se `core.entrada_evento` ou `core.entrada_quarentena` tiver linha (o SQL não tem a
chave para recalcular; a deduplicação não depende do resumo); instalação com dado precisaria
recalcular pela aplicação antes. Falta uma derivação com finalidade própria em `core/base` (hoje
reaproveita a chave de índice com rótulo separado): pendência, sem mudança de valor se o rótulo
for mantido.

## Antes de ligar a entrada no `bootstrap/` (issue #46, ADR-97)

O #46 foi fechado: o que resta está no #231 (canal por webhook e pré-produção), no #230 (o que falta
da retenção) e no #134 (exportação e exclusão de conta).

Pela ADR-110, o Chatwoot entra por aviso e leitura, e parte desta lista deixa de bloqueá-lo. O que
vale para cada issue está em
[`plano-f0-entrada-por-leitura.md`](../../docs/equipes/plano-f0-entrada-por-leitura.md#destino-das-issues-e-dos-prs).
A lista inteira segue valendo para canal que só manda webhook.

- Cota e backlog por namespace, com orçamento separado da célula, na entrada sem conta (hoje as
  cotas são por origem e por célula, em memória por processo: com vários processos, o limite
  efetivo é por processo). A quarentena de interpretação na conta já tem backlog e taxa por conta
  e por namespace (ADR-100); a taxa dela também é por processo.
- `limites_da_conta` montado a partir da configuração de cada conta (ADR-100); sem ele, toda
  mensagem venenosa recebe 503.
- Descarte agendado da quarentena sem conta (`descartar_vencidas` em job periódico) e limpeza da
  trilha dele; a leitura já ignora item vencido. A da conta já roda (ver "Retenção").
- Leitura da quarentena só pelo operador, com autorização e trilha de auditoria (ADR-57).
- Visão só de consulta das rotas montada no `bootstrap/` (a `Entrada` já embrulha e recusa
  objeto que cadastra vínculos).
- Teto HTTP de tamanho antes de ler o corpo (a `Entrada` só confere depois de recebido).
- `drenar_alertas` ligado a um destino de alerta (o motivo `quarentena` é cliente sem resposta,
  critério 6).
- Ponto de entrada do `bootstrap/` sem variáveis locais com corpo ou credencial no traceback.
- GRANTs mínimos do papel da aplicação nas tabelas `core.entrada_*` (B5 do #46): o `preparar` já
  tira `UPDATE` das trilhas `core.entrada_evento` e `core.entrada_quarentena_descarte`; faltam as
  outras tabelas.
- **Contador do backlog em tabela (#46, B6, parte que ficou):** a trava já é por célula (feito),
  mas `contar_backlog` ainda faz `count` limitado (`LIMIT` do backlog) a cada gravação, na
  quarentena da célula e na da conta. Um contador em tabela precisa ser mantido na gravação, no
  apagamento do reprocesso e no descarte, sob a mesma trava, com RLS e classe de dado: desenho
  novo, não feito aqui.
- Pendências do #88 que ficam: **B5** (com a retenção longa da conta, o corpo venenoso fica sem
  redação de cartão, cifrado com a chave da conta; registrar na ADR-100 ou no #46), **I1** (forma
  de telefone com mais de 512 caracteres cai em "longo demais") e **I3** (sem rotina de exclusão e
  exportação de conta para conferir ADR-39 e ADR-60).
- #70, A5 e A7: deduplicação também pelo WAMID e ordem da fila pelo relógio do ingress.
- Issue #54 feito no core (id do evento cifrado e por índice cego); falta o teste do conector
  provando que o WAMID não vai a log nem a trace (ADR-98, gate do #46).
- C0.6: alerta durável (issue #63) para cliente sem resposta; `InterpretadorDeEvento` (publicado
  em `contracts.interpretacao` v1 e já usado pelo core) implementado pelo conector e aprovado no
  kit `verificar_interpretador`; `tamanho_maximo` da rota em até `TAMANHO_DE_REFERENCIA`;
  as linhas de `core.entrada_captura` seguem `pendente`: na F1a quem baixa o áudio é o turno
  (ADR-138), e nada as consome.
- Pendência M2 / A1 e A4 do #69: feitas no core (ver "Mensagem venenosa e interpretador
  lento"); o destino da mensagem venenosa é a ADR-100 (item na quarentena da conta, com alerta
  durável). Falta ligar os alertas agregados ao destino durável (#63) e rodar o kit de pureza e
  tempo do contrato contra o conector (X0.4).

### O que a ligação no `bootstrap/` garante, cada item com teste (issue #81; base do cartão)

1. **Trava do tamanho:** a montagem da `Entrada` falha se `LimitesDaEntrada.tamanho_maximo`
   passar de `TAMANHO_DE_REFERENCIA` (256 KiB, `contracts.interpretacao`). Teste: montar com
   `TAMANHO_DE_REFERENCIA + 1` levanta erro e nenhuma rota sobe; com o valor exato, monta.
2. **Sem eco de `BaseException` da entrega:** o ponto de entrada não loga `args`, `str` nem
   traceback de `BaseException` que não é `Exception` vinda de `gravar`/`entregar`
   (`KeyboardInterrupt`, `SystemExit`, que o `blindar` deixa passar como vieram), e só
   `resumo_para_log(erro)` de `ErroDeInterpretacao`. Teste: um interpretador que levanta
   `SystemExit` e `KeyboardInterrupt` com um marcador do corpo nos `args`; o marcador não aparece
   em nenhum registro de log capturado nem em span, e a transação é desfeita.
3. **Sem locais com corpo ou credencial no traceback** (já listado acima): captura de locais
   desligada; teste com o mesmo marcador.

### Pendências da revisão de segurança do gate (sobre `1a3fe05`)

Corrigidos nesta branch: M1 (apagar da quarentena exige reprocesso admitido), M2 (`repr` do
registro de descarte sem id), M3 (ilegível só depois de falhas seguidas, `devolver_a_fila`), M4
(teste da leitura que levanta), B2 (equivalência do índice com o contrato) e B5 (este README).
Ficam registrados, sem código nesta branch:

- **A1: destino durável da mensagem venenosa:** resolvido pela ADR-100, item 1(a) (ver "Quarentena
  de interpretação na conta").
- **B3: a rotação do índice cego é disciplina operacional, não trava do código.** O passo
  intermediário `(1, 2)` em **todos** os processos antes de `(2, 1)` é obrigatório; pular direto
  para `(2,)`, ou tirar a `1` da lista com linha `v1` viva, readmite reentregas antigas
  (critério 4). Falta a reindexação em lote que permite aposentar uma versão com segurança.
- **B4: `CHECK` no banco para "classe conversacional ⇒ agregado `conversa`" em
  `core.efeitos_operacao`**, como segunda barreira do A3; fica para depois do merge do #72, que
  mexe em `core/efeitos`.
- **B1:** a lista de conversas ocupadas excluídas da varredura tem limite de 1000, ordenada por
  `reivindicada_ate`; com mais de 1000 ocupadas a janela volta a ficar presa. Alternativas: `NOT EXISTS`
  contra `conversas_conversa` por uma porta da entrada, ou paginar.
- **B6:** a medida da entrega inteira contra `teto_da_interpretacao` inclui a espera da trava
  consultiva e o `registrar_evento` e pode dar falso positivo sob disputa; a interpretação em si
  agora tem medida própria contra `TEMPO_LIMITE_DO_INTERPRETADOR`. Não há tempo-limite que
  interrompa a chamada (o kit do contrato confere o tempo no conector, X0.4).
- **B7:** `vigiar` repete `sem_resposta` a cada rodada, sem deduplicação. O envelope ilegível sai do
  `vigiar`, e com o M3 o cliente afetado gera N alertas `envelope_ilegivel` (um por falha de
  leitura, até `LimitesDoTurno.falhas_de_leitura`, padrão 3, antes da marcação `ilegivel_em`), todos
  em memória até o `alertar` do `core.conversas.Turnos` ser ligado ao destino durável (issue #63);
  depois da marcação, nenhum alerta novo dele.

## Nota de gatilho

A entrada por leitura fica em `leitura.py` de cada camada (`dominio/`, `infra/`, `servicos/`). O resto de
`servicos/` está dividido em `admissao.py` (autenticar, limitar, rotear, deduplicar, admitir; a
fachada `Entrada`), `quarentena.py` (guardar, listar, preparar reprocesso, apagar, descartar, na
pseudo-conta) e `quarentena_da_conta.py` (o mesmo para o item `interpretacao` na conta, ADR-100),
dentro do módulo `entrada`. Dividir a quarentena em módulo próprio quando ela ganhar retenção e
leitura pelo operador, ou quando um arquivo de serviço passar de ~500 linhas, o que vier primeiro.
