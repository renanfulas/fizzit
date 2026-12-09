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
- sem pontuação, com dígito na raiz, dentro de uma sequência alfanumérica que fora dele só tem
  dígitos: `9<cnpj>`, `<cnpj>7`, `<telefone><cnpj>`, `<telefone>/<cnpj>` e `<telefone>_<cnpj>`
  são mascarados. Menos de oito dígitos colados vão junto na marca; um telefone colado vira
  `[telefone]`. Se mais de uma janela de 14 caracteres da sequência fecha, mascara a união.

Número que engoliria o começo de um CNPJ é cortado antes dele, e CNPJ que começa dentro do domínio
de um e-mail (`<email>12.ABC.345/01DE-35`) estende o `[email]` até o fim do CNPJ.
Outra pontuação não é CNPJ: `ingredientes-12`, `CAMISETAAZUL-01` e `NF-e 1234ABCD5678-12` passam
intactos. `cnpj_alfanumerico_valido` aceita só `0-9A-Za-z` e a pontuação `./-`, e reprova catorze
caracteres iguais.

Ids técnicos (issue #28, item 3): sem pontuação, letra colada antes ou depois reprova a janela, para
não trocar pedaço de hash, UUID ou txid por `[cnpj]`. Medição com fuzz (20 mil ids aleatórios cada,
`trace <id> fim`), antes e depois:

| Id | Antes | Depois |
| --- | --- | --- |
| Hash hexadecimal de 40 caracteres | 1,71% | 0,08% |
| UUID sem hífen (32 hexadecimais) | 1,22% | 0,10% |
| Txid de 35 caracteres `[A-Za-z0-9]` | 0,35% | 0% |
| SKU isolado de 14 caracteres terminado em dois dígitos | 0,89% | 0,89% |

O resto em hash e UUID vem de trecho com oito dígitos seguidos (que já vira `[telefone]`) colado à
janela. No mesmo fuzz (2 mil CNPJs por caso), nenhum pedaço ficou visível nos casos do issue #28
(depois de domínio, `_` ou `@`; depois de telefone com `/`, `_`, colado ou com espaço invisível;
`9` ou `7` colado; com espaços), que antes vazavam de 28% a 100% das vezes.

Limites conhecidos: o CNPJ sem pontuação colado a letra (`cnpj12ABC34501DE35`) fica visível, risco
aceito para preservar ids técnicos (antes era mascarado); SKU isolado de 14 caracteres com
verificador certo por acaso vira `[cnpj]`, porque não se distingue de um CNPJ; separadores fora das
formas acima (tabulação, dois espaços, mistura de `.` e espaço) não são reconhecidos.

E-mail é mascarado inteiro mesmo com parte local acima de 64 caracteres ou com caracteres `atext`
da RFC 5322 (`!#$%&'*+/=?^_`{|}~-`, como o apóstrofo de `o'hara`; issue #20, item 6): o início
recua até o começo da sequência de caracteres de parte local e absorve telefone, CPF ou CNPJ colado
nela (`joao<telefone>xxx@dominio` vira só `[email]`; como `/` é desses caracteres, um CNPJ canônico
colado antes do e-mail também), em custo linear; número colado a um `@dominio` também vira só
`[email]`. Nome e endereço não são detectados. Detalhes e limites no docstring de
`dominio/saneamento.py`. Complementa o filtro de atributo de `observabilidade`, que
não limpa texto livre.

Limitação de camada: `conversas` está na camada 1 (ADR-78); `kernel`, `efeitos` e
`observabilidade`, abaixo dela, não podem importar `sanear_texto`. Se uma delas precisar sanear
texto livre, a regra muda de lugar (por exemplo para `base`) por decisão do integrador.

Fica para a onda 3: tabelas, worker do turno, histórico, resumo e estado de conversa (sem Redis) e
handoff com a versão de controle.
