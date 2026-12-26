# Conector Anthropic (Claude)

Faz um passo do modelo pela [Messages API](https://platform.claude.com/docs/en/api/messages/create) e o entrega pelo contrato `ProvedorDeModelo` v1 ([`contracts/provedor_de_modelo.py`](../../contracts/provedor_de_modelo.py)). O modelo só propõe: o conector não executa tool, não fala com o cliente e não guarda pedido nem resposta.

```python
provedor = build_anthropic(ConfiguracaoDoAnthropic(), SegredosDoAnthropic(chave_da_api=...))
resposta = provedor.completar(pedido)
```

O `bootstrap/` monta um por canal com copiloto, com a chave da conta (ADR-45). O conector não lê variável de ambiente nem proxy. Para desligar uma conta, o `bootstrap/` deixa de montá-lo.

## Configurar

| Campo | Onde | Valor |
| --- | --- | --- |
| `chave_da_api` | segredo | chave só do Fizzit, com limite de gasto no painel do provedor |
| `esforco` | configuração | `low` (padrão), `medium`, `high`, ou `None` para modelo que não aceita o campo |
| modelo, teto de tokens e prazo | em cada pedido | da configuração publicada; por exemplo `claude-sonnet-5-6` (ADR-126) |

Nos modelos atuais o raciocínio não se desliga, e conta no teto de tokens. Com teto baixo a resposta é cortada e vira `saida_invalida`.

## O que vai no pedido

- As instruções vão só em `system`, marcadas para cache. Fala do cliente e resultado de tool nunca vão ali.
- Fala do cliente é `user`; fala da loja é `assistant`. Transcrição leva uma marca. Se a conversa começou pela loja, entra uma linha que diz isso, porque a API exige começar pelo usuário.
- Conversa que termina na fala da loja é `pedido_recusado`, sem chamar a API.
- Proposta e argumentos de tool vão com schema estrito. O que a API não aceita no schema (máximos e mínimos) vai na descrição do campo, e quem confere é o contrato.
- O raciocínio do modelo não volta no passo seguinte: o contrato não o transporta, e a API aceita que ele seja omitido por inteiro.
- Não se usa o `fallbacks` da API, que troca de modelo quando há recusa: a versão é fixada (ADR-126). Recusa vira `recusa`.

## Falhas

| Código | Quando |
| --- | --- |
| `tempo_esgotado` | passou do prazo do pedido, que cobre a chamada inteira, ou HTTP 504 |
| `indisponivel` | rede, HTTP 5xx, 529, 408, 409 ou redirecionamento |
| `limite_de_uso` | HTTP 429 |
| `credencial_recusada` | HTTP 401, 402 (cobrança) ou 403 |
| `pedido_recusado` | HTTP 400, 404, 413 e outros 4xx. **O 400 inclui o limite de gasto definido no painel** |
| `recusa` | o modelo se negou |
| `saida_invalida` | resposta cortada, fora do schema, ilegível ou acima de 4 MiB |

O corpo do erro não é lido, porque pode repetir o pedido. Não há nova tentativa. `uso` soma os tokens lidos e gravados no cache, então o custo calculado sobre ele é aproximado; o detalhe vai na medida.

## Medida de cada chamada

`build_anthropic(..., medir=funcao)` entrega uma `MedidaDaChamada` por chamada que saiu, inclusive a que falhou: modelo pedido, falha, segundos e tokens, com o cache separado. Não leva conteúdo. O conector não escreve log; quem monta decide o destino. Erro dentro de `medir` é ignorado, para não custar a resposta ao cliente.

## Por que HTTP direto, sem o SDK

O contrato pede prazo da chamada inteira, nenhuma nova tentativa e nenhuma exceção com o pedido dentro. É o que o `aiohttp`, já usado pelos outros conectores, faz aqui sem dependência nova.

## Testes

`python -m pytest connectors/anthropic -q`, com respostas sintéticas e sem rede.

Ensaio manual em 2026-12-25 com `claude-sonnet-5-6`, catálogo e falas fictícios: 8 falas em `low` e em `medium`, 16 propostas como o esperado, média de 2,2 s e 2,3 s, máximo de 3,0 s, cerca de US$ 0,011 por resposta sem contar o desconto do cache. É amostra pequena; não substitui os evals com modelo (E1.1).
