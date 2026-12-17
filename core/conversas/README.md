# core/conversas

Camada 1 do core (ADR-78): worker do turno, histórico, handoff e aguardando humano. Regras gerais em
[`core/AGENTS.md`](../AGENTS.md).

## Hoje (C0.1b)

Só o saneamento de dado pessoal em texto de conversa, regra pura trazida do projeto base e
reescrita: `core.conversas.api.sanear_texto(texto)` troca e-mail, CNPJ, CPF e telefone por
`[email]`, `[cnpj]`, `[cpf]` e `[telefone]` (sequência de mais de quinze dígitos vira `[numero]`) e
devolve `TextoSaneado` com a contagem por tipo, nunca os valores. Serve para texto que vai a log,
trace ou exibição; o registro de decisão não passa por aqui, porque a ADR-34 manda guardá-lo
cifrado sob a chave da conta, não saneado.

CPF e CNPJ sem pontuação só são mascarados se os dígitos verificadores fecham; qualquer outra
sequência de oito dígitos ou mais vira telefone, mesmo colada em letra, `_` ou `+`. Antes das
regras somem os caracteres invisíveis de formato (Unicode `Cf`) e traços tipográficos viram `-`.
As regras rodam numa só varredura com repetições limitadas: custo linear, resultado idempotente.
Falsos positivos conhecidos (mascarar a mais é melhor que vazar): `R$ 12.345.678,90`, datas
completas, CEP, código EAN, números de pedido longos e listas de números separados por vírgula.
CNPJ alfanumérico (formato em vigor) também vira `[cnpj]`, sempre com letra e verificadores certos,
em três formas:

- máscara canônica `12.ABC.345/01DE-35` (separadores nas posições exatas, mesmo colada a dígitos ou
  letras antes ou depois);
- com um espaço entre os grupos (`12 ABC 345 01DE 35`), com dígito na raiz;
- sem pontuação, com dígito na raiz, dentro de uma sequência alfanumérica (letras e dígitos
  seguidos): a sequência inteira vira `[cnpj]`, sem sobra parcial (decisão fail-closed da revisão
  do PR #35), quando antes do CNPJ só há `letras + dígitos` ou depois dele só `dígitos + letras`
  (basta um lado). `cnpj<cnpj>`, `<cnpj>obrigado`, `oi<cnpj>`, `9<cnpj>`, `<telefone><cnpj>`,
  `<cnpj>1468857984010x`, `1x<cnpj>`, `<cnpj>z2w`, `cnpj:<cnpj>obrigado2` e dois CNPJs colados
  viram um só `[cnpj]`. Caractere invisível entre os dois some na normalização e eles ficam
  colados: o resultado é o mesmo `[cnpj]` inteiro.

Número, CPF ou CNPJ numérico que engoliria o começo de um CNPJ é cortado antes dele, e a sobra até o
último dígito continua mascarada com o tipo original, mesmo com menos de oito dígitos:
`(DD) NNNNN-NNNN<cnpj>` vira `[telefone]-[cnpj]`, e `<telefone>/<cnpj>` vira `[telefone]/[cnpj]`.
CNPJ que começa dentro do domínio de um e-mail (`<email>12.ABC.345/01DE-35`) estende o `[email]`
até o fim do CNPJ. Outra pontuação não é CNPJ: `ingredientes-12`, `CAMISETAAZUL-01` e
`NF-e 1234ABCD5678-12` passam intactos. `cnpj_alfanumerico_valido` aceita só `0-9A-Za-z` e a
pontuação `./-`, e reprova catorze caracteres iguais.

Ids técnicos (issue #28, item 3): id técnico (hash, UUID, txid, trace id) deve ir em atributo
estruturado com lista de permissão (ADR-85), não em texto livre saneado. Em texto livre ele pode ser
alterado: oito dígitos seguidos viram `[telefone]`, e um trecho que fecha como CNPJ junto da borda
do id vira `[cnpj]` com o id inteiro. Medição com fuzz (20 mil ids aleatórios cada, `id <id> fim`):
taxa de id alterado (qualquer alteração) e, entre parênteses, a parte com `[cnpj]`. A regra de hoje
("basta um lado", decisão da segunda revisão do PR #35) troca cerca de 3 pontos de id alterado por
nenhum vazamento com trecho misto de um lado só.

| Id | `main` antes do PR | Um lado e outro (revisão anterior) | Agora (basta um lado) |
| --- | --- | --- | --- |
| Hash hexadecimal de 40 caracteres | 29,1% (1,7%) | 27,8% (0,7%) | 29,8% (4,9%) |
| UUID sem hífen (32 hexadecimais) | 23,6% (1,3%) | 22,5% (0,6%) | 24,7% (4,1%) |
| Txid de 35 caracteres `[A-Za-z0-9]` | 0,3% (0,3%) | 0,01% (0,01%) | 0,3% (0,3%) |
| SKU isolado de 14 caracteres terminado em dois dígitos | 1,1% (1,1%) | 1,1% (1,1%) | 1,1% (1,1%) |

No fuzz de vazamento (2 mil CNPJs por caso), nenhum pedaço de CNPJ, telefone ou CPF ficou visível
nos casos do issue #28 e da revisão do PR #35: depois de domínio, `_` ou `@`; depois de telefone com
`/`, `_`, hífen, espaço, colado ou com espaço invisível (todos os formatos de telefone dos testes);
CPF formatado colado; `9` ou `7` colado; colado a palavra; com espaços; com três caracteres
aleatórios `[a-z0-9]` colados de um lado (antes 39% de vazamento).

Limites conhecidos: CNPJ sem pontuação entre trechos que misturam letras e dígitos dos dois lados
ao mesmo tempo (`x1y<cnpj>z2w`, como no meio de um hash) fica visível, de propósito, para não
apagar todo id técnico. O vazamento sobe com o contexto colado: com caracteres aleatórios `[a-z0-9]` de cada lado, 4% com 2, 16% com 3, 59% com 6 e 87% com 10 (`[A-Za-z0-9]`: 1,8%, 7,3%, 32% e 62%; hexadecimal: 6%, 25%, 77% e 94,5%); dois caracteres de cada lado já bastam (`1A<cnpj>A1`) e no meio de um hash de 10 a 20 caracteres de cada lado fica visível em 80% a 98%. Quem ligar `sanear_texto` a log, trace ou exibição deve citar este limite no cartão, mandar id técnico só em atributo estruturado (ADR-85), nunca colado a texto livre do cliente, e ter teste de aceite que prove isso. SKU isolado de 14 caracteres com verificador certo por acaso vira `[cnpj]`, porque não se
distingue de um CNPJ; separadores fora das formas acima (tabulação, dois espaços, mistura de `.` e
espaço) não são reconhecidos.

E-mail é mascarado inteiro mesmo com parte local acima de 64 caracteres ou com caracteres `atext`
da RFC 5322 (`!#$%&'*+/=?^_`{|}~-`, como o apóstrofo de `o'hara`; issue #20, item 6): o início
recua até o começo da sequência de caracteres de parte local e absorve telefone, CPF ou CNPJ colado
nela (`joao<telefone>xxx@dominio` vira só `[email]`; como `/` é desses caracteres, um CNPJ canônico
colado antes do e-mail também), em custo linear; número colado a um `@dominio` também vira só
`[email]`, e um `@dominio` colado logo depois de um e-mail entra na mesma marca. Ficam inteiros,
sem máscara, e-mails fora da forma comum: parte local entre aspas (`"a b"@dominio`), comentário
entre parênteses, literal de IP no domínio (`usuario@[192.0.2.1]`), `@` e `.` de largura total e
domínio com mais de dez rótulos ou rótulo acima de 63 caracteres. Nome e endereço não são
detectados. Detalhes e limites no docstring de
`dominio/saneamento.py`. Complementa o filtro de atributo de `observabilidade`, que
não limpa texto livre.

Limitação de camada: `conversas` está na camada 1 (ADR-78); `kernel`, `efeitos` e
`observabilidade`, abaixo dela, não podem importar `sanear_texto`. Se uma delas precisar sanear
texto livre, a regra muda de lugar (por exemplo para `base`) por decisão do integrador.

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
