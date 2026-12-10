# core/conversas

Camada 1 do core (ADR-78): worker do turno, histórico, handoff e aguardando humano. Regras gerais em
[`core/AGENTS.md`](../AGENTS.md).

## Worker do turno (C0.6; ADR-02, ADR-82, ADR-89)

`core.conversas.api.Turnos(chaves=..., relogio=..., limites=LimitesDoTurno(reivindicacao, lote,
candidatas=100))` serializa os turnos de cada conversa por reivindicação lógica com prazo e
geração, sem guardar conexão, engine nem trava entre chamadas: vários workers (vários processos)
disputam pelo banco. O worker do `bootstrap/` roda três etapas, cada uma na sua transação curta:

1. `reivindicar(tx) -> Reivindicacao | None`: percorre as conversas com envelope pendente
   (`core.entrada.api.conversas_pendentes`, pela pendência mais antiga, até `candidatas`), dá a
   cada uma um id estável no core (`conversa_id`, o que `core.envio` usa no controle bot/humano) e
   pega a primeira livre (sem reivindicação ou com prazo vencido) por `UPDATE ... FOR UPDATE SKIP
   LOCKED`, com geração nova e prazo `relogio() + reivindicacao`. Lê os pendentes dela, na ordem de
   chegada, até `lote` (mensagens rápidas agrupadas). Conversa reivindicada por outro, com prazo em
   vigor, é pulada; duas transações concorrentes nunca pegam a mesma conversa.
2. Fora de qualquer transação, o trabalho do turno. **Nesta tarefa nada:** modelo, rascunho e
   resposta entram na F1 e na C0.9.
3. `concluir(tx, reivindicacao) -> TurnoRegistrado | None`: trava a linha da conversa e revalida a
   geração e o prazo. Reivindicação perdida (prazo vencido, outra geração, já concluída) devolve
   `None` sem mudar nada. Valendo, registra o turno com os envelopes reivindicados, tira-os da fila
   (`core.entrada.api.marcar_consumidos`) e libera a conversa. Um envelope nunca entra em dois
   turnos (`conversas_turno_envelope` tem chave `(tenant_id, envelope_id)`), e o mesmo `concluir`
   repetido, em série ou ao mesmo tempo, registra um turno só. Transação de outra conta levanta
   `ReivindicacaoDeOutraConta`.

Mensagem que chega durante o turno fica pendente para o turno seguinte da mesma conversa. Worker
que cai com a conversa na mão a perde quando o prazo vence: outro a retoma com geração nova, e a
conclusão atrasada do primeiro devolve `None`. `listar_turnos(tx, conversa_id)` lista os turnos na
ordem de registro (geração).

Tabelas (`migrations/core/202612101110_claude_conversas_turno.sql`, RLS forçada, só ids, nenhum
texto do cliente): `core.conversas_conversa` (id estável por `(tenant_id, canal_id, conversa)`,
`geracao`, `reivindicada_ate`), `core.conversas_turno` (único por `(tenant_id, conversa_id,
geracao)`) e `core.conversas_turno_envelope`.

Ainda não existe: a cota de turnos da conta (ADR-06), a ligação do worker no `bootstrap/` (espera o
alerta durável do issue #63 e o gate do #46) e o alerta de conversa sem resposta (critério 6).

## Saneamento de texto (C0.1b)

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

Fica para depois: histórico, resumo e estado de conversa (sem Redis), aguardando humano (ADR-66)
e o handoff que chama `core.envio.api.assumir`.
