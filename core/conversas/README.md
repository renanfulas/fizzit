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
CNPJ alfanumérico (formato em vigor) também vira `[cnpj]`, sempre com letra e verificadores certos:
na máscara canônica `12.ABC.345/01DE-35` (separadores nas posições exatas, mesmo colado a dígitos
antes ou depois) ou sem pontuação com dígito na raiz. Outra pontuação não é CNPJ:
`ingredientes-12`, `CAMISETAAZUL-01` e `NF-e 1234ABCD5678-12` passam intactos. Limites conhecidos (a revisão de segurança aprovou
com eles; issue #28): o formato com espaços (`12 ABC 345 01DE 35`) não é reconhecido; o canônico colado
depois de um domínio de e-mail (`contato@example.com12.ABC...`) deixa a parte final à mostra; o sem
pontuação encostado num número, ou depois de `/` ou `_`, fica quase inteiro à mostra; e, sem
pontuação, um trecho de 14 caracteres dentro de um hash ou id técnico com verificador certo por acaso
vira `[cnpj]` (cerca de 1% de hash hexadecimal de 40 caracteres). `cnpj_alfanumerico_valido` aceita só `0-9A-Za-z` e a
pontuação `./-`, e reprova catorze caracteres iguais. E-mail é mascarado inteiro mesmo com parte
local acima de 64 caracteres: o início recua até o começo da sequência de caracteres de parte
local e absorve telefone, CPF ou CNPJ colado nela (`joao<telefone>xxx@dominio` vira só `[email]`),
em custo linear; número colado a um `@dominio` também vira só `[email]`. Nome e endereço não são
detectados. Detalhes e limites no
docstring de `dominio/saneamento.py`. Complementa o filtro de atributo de `observabilidade`, que
não limpa texto livre.

Limitação de camada: `conversas` está na camada 1 (ADR-78); `kernel`, `efeitos` e
`observabilidade`, abaixo dela, não podem importar `sanear_texto`. Se uma delas precisar sanear
texto livre, a regra muda de lugar (por exemplo para `base`) por decisão do integrador.

Fica para a onda 3: tabelas, worker do turno, histórico, resumo e estado de conversa (sem Redis) e
handoff com a versão de controle.
