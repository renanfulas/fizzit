# Conector Google Sheets

Lê o catálogo completo de uma loja numa aba de planilha e o entrega pelo contrato `FonteDeCatalogo` v1 ([`contracts/catalogo.py`](../../contracts/catalogo.py)). Só lê: não altera a planilha e não publica. Quem publica é o core.

`build_google_sheets(escopo, configuracao, segredos).ler()` tem três resultados:

| Resultado | Quando |
| --- | --- |
| `CargaDeCatalogo` | todas as linhas valem |
| `CargaRecusada` | a planilha foi lida e tem erro; nenhuma linha é aproveitada |
| `FonteIndisponivel` | a planilha não foi lida por inteiro; nada se conclui sobre o catálogo |

## Ensaio com uma planilha de teste

Os testes automatizados do conector usam respostas sintéticas, sem rede. Em desenvolvimento, a equipe
também executou `python -m bootstrap.atendimento sincronizar-catalogo` com uma planilha no Google
Sheets e cinco itens fictícios ([registro do ensaio](https://github.com/renanfulas/fizzit/pull/357)).

| Leitura | Resultado observado |
| --- | --- |
| Primeira carga | O core publicou a versão 1 com os cinco itens. A equipe conferiu os preços no banco. |
| Mesma planilha | O comando informou que a planilha não mudou. A versão 1 continuou vigente. |
| Preço alterado | O core publicou a versão 2 com o novo preço. |
| Preço `a combinar` na linha 4 | A carga inteira foi recusada com `linha=4 campo=preco motivo=invalido`. A versão 2 continuou vigente. |
| Planilha restaurada | O core publicou a versão 3 com os valores originais. |

Cada execução do comando faz uma leitura. O ensaio deixou de fora a releitura periódica pelo
`servir`, os alertas e o uso de uma planilha de loja.

## A planilha

| | A | B | C | D | E | F |
| --- | --- | --- | --- | --- | --- | --- |
| **1** | formato | catalogo-1 | moeda | BRL | | |
| **2** | id | nome | preço | disponibilidade | grupo | variação |
| **3** | torta-p | Torta pequena | 12,50 | disponível | Torta | Pequena |
| **4** | torta-g | Torta grande | R$ 1.234,50 | esgotado | Torta | Grande |
| **5** | suco | Suco | 7,50 | disponível | | |

A linha 1 diz a versão do formato e a moeda, e a linha 2 tem os nomes das colunas. A moeda nunca é presumida; hoje só `BRL`.

| Coluna | Obrigatória | O que aceita |
| --- | --- | --- |
| `id` | sim | código estável do item: letras sem acento, números, `.`, `_`, `:` e `-`, até 128. Não pode repetir |
| `nome` | sim | até 120 caracteres |
| `preço` | sim | veja abaixo |
| `disponibilidade` | sim | `disponível` ou `esgotado` |
| `grupo` e `variação` | não | até 120 caracteres; os dois ou nenhum. A variação não repete no grupo |
| `categoria` | não | até 120 caracteres |
| `descrição` | não | até 500 caracteres |

- As colunas podem vir em qualquer ordem. Acento e maiúscula não importam no nome da coluna nem na disponibilidade.
- Coluna desconhecida ou repetida recusa a carga, assim como conteúdo numa coluna sem nome. Anotações ficam em outra aba.
- A carga substitui o catálogo inteiro: item que saiu da planilha sai do catálogo. Para tirar de venda por um tempo, use `esgotado`.
- Linha em branco é ignorada. Linha oculta ou filtrada **é lida**.
- Em célula mesclada só a primeira linha tem valor; as outras contam como vazias.
- Espaços a mais e quebras de linha viram um espaço. Caractere invisível é erro: redigite a célula.
- Até 5.000 itens.

### Preço

| Aceito | Vira |
| --- | --- |
| `12,50`, `R$ 12,50`, `R$12,50`, `12,5` | R$ 12,50 |
| `1.234,50`, `1234,50` | R$ 1.234,50 |
| `12` | R$ 12,00 |

| Recusado | Por quê |
| --- | --- |
| `12.50`, `1.234`, `1,234.50`, `12,500` | não dá para saber se o sinal separa milhar ou centavos; escreva `1.234,00` |
| `0,00`, `-5,00` | preço tem de ser maior que zero |
| `a combinar`, `10,00 a 12,00`, `US$ 12,50` | não é um preço em reais |
| célula que mostra `12,50` e guarda `12,499` | o valor exibido foi arredondado; na fórmula, use `ARRED(...; 2)` |

O maior preço é R$ 999.999.999,99.

A planilha precisa da localidade **Brasil** (Arquivo > Configurações). Em outra, o Google pode interpretar `12,50` de outro jeito ao digitar, antes de o conector ler; por isso ela é recusada.

Formate a coluna `id` como texto simples. Em outro formato, o Google transforma `1-2` em data e `007` em 7, e o id é recusado.

## Erros da carga

Cada erro traz linha (como aparece na planilha), campo e motivo, nunca o conteúdo. São no máximo 100; `total_de_erros` conta todos.

| Linha, campo, motivo | O que corrigir |
| --- | --- |
| 1, sem campo, `formato_incompativel` | a linha 1 não é a do formato, ou a versão é outra |
| 1, `moeda`, `ausente` ou `invalido` | D1 precisa ser `BRL` |
| 2, sem campo, `formato_incompativel` | coluna desconhecida, repetida ou faltando; a que falta vem junto como `ausente` |
| sem linha, `preco`, `formato_incompativel` | a localidade da planilha não é Brasil |
| linha do item, sem campo, `formato_incompativel` | há conteúdo fora das colunas |
| sem linha, `vazia` ou `limite_excedido` | nenhum item, ou mais de 5.000 |

## Configurar

1. No Google Cloud, crie um projeto, ative a Google Sheets API e crie uma conta de serviço **só para esta conta do Fizzit**, sem papel no projeto. Se duas contas dividissem a credencial, o id errado na configuração leria a planilha da outra.
2. Gere a chave JSON. `client_email` e `private_key` vão no cofre da conta, como `email_da_conta` e `chave_privada`. A quebra de linha da chave precisa ser real, não os caracteres `\n`.
3. Compartilhe a planilha com o e-mail da conta de serviço, como **leitor**.
4. Preencha `ConfiguracaoDoGoogleSheets`:

| Campo | Valor |
| --- | --- |
| `id_da_planilha` | o trecho do endereço entre `/d/` e `/edit` |
| `aba` | o nome exato da aba; renomeá-la exige mudar aqui |
| `tempo_limite` | segundos para a leitura inteira, até 60 (padrão 15) |

O `escopo` (marca e loja) vem do servidor. O conector não lê credencial, endereço nem proxy do ambiente. Para desligar uma loja, o `bootstrap/` deixa de montar a fonte dela. A sandbox é uma planilha de teste com dados fictícios.

Os segredos chegam por `SegredosDoGoogleSheets`, do construtor, de `model_validate` ou de `model_validate_json`. O erro de validação não traz o que foi recebido nem o nome de um campo desconhecido, que pode ser o segredo no lugar errado. JSON malformado lido por `TypeAdapter` ou por um modelo que contenha este não tem essa proteção: leia a credencial sozinha, com `model_validate_json`.

## Falhas de acesso

| Código | Definitiva | Causa |
| --- | --- | --- |
| `http-403`, `http-404` | sim | planilha não compartilhada, API desativada ou id errado |
| `http-400` | sim | a aba não existe |
| `http-401` | sim | acesso recusado |
| `http-429`, `http-5xx`, outros | não | limite de uso ou falha do Google |
| `sem-resposta` | não | rede ou tempo esgotado |
| `resposta-ilegivel` | não | resposta truncada ou fora do esperado |
| `resposta-grande` | sim | acima de 64 MiB |

O prefixo `credencial-` diz que a falha foi ao pedir o token: `credencial-http-400` costuma ser chave revogada ou relógio do servidor errado. Não há nova tentativa dentro de `ler`; repetir é de quem chama.

## Como lê

Um pedido de token ([conta de serviço](https://developers.google.com/identity/protocols/oauth2/service-account), escopo `spreadsheets.readonly`) e um [`spreadsheets.get`](https://developers.google.com/workspace/sheets/api/reference/rest/v4/spreadsheets/get). A resposta única traz a localidade e, de cada célula, o valor guardado e o exibido; comparar os dois é o que acusa arredondamento e conversão automática. O número vai do texto do JSON para `Decimal` e centavos, sem `float`.

Os testes ficam em `tests/`, com um Google falso em `tests/simulado.py`. Rode `python -m pytest connectors/google_sheets -q`.
