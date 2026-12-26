# Resumo semanal da loja · ensaio local

Prévia da F4 para conferir o que vale receber na segunda-feira. A cafeteria fictícia
tem duas semanas de vendas ou estornos, presença ou ausência de oferta por produto
e dias com conciliação concluída. O ensaio não configura um envio nem acessa dados
de clientes.

```sh
python -m evals.packs.relatorio_semanal --saida caminho/para/previas
```

| Prévia gerada | O que conferir |
| --- | --- |
| `resumo-gerencia.html` | Café coado lidera com 24 unidades. R$ 165,00 recebidos, R$ 5,00 estornados e R$ 160,00 líquidos, frente a R$ 100,00 na semana anterior. |
| `resumo-equipe.html` | Mesmos indicadores de produtos. A prévia da equipe é gerada sem números financeiros. |
| `resumo-parcial.html` | Seis dos sete dias conciliados. Exibe os registros de produtos e guarda o total financeiro para a semana completa. |

O pão de queijo ficou à venda, mas não saiu. A torta grande esteve indisponível. O bolo
tem dias sem registro de oferta. O ensaio trata as três situações de forma diferente.

## Como o resumo é calculado

- Segunda a domingo no fuso da loja. Um instante que ainda é domingo na loja pertence
  à semana anterior, mesmo quando já é segunda em UTC.
- Vendas pagas somam unidades na data do recebimento. Estornos são deduzidos pelo dia
  em que ocorreram, inclusive se a venda for de outra semana. As unidades são das
  vendas pagas originais. O líquido exibido deduz estornos do que foi recebido, sem
  representar lucro, taxas ou o saldo do banco.
- Cada fato tem origem e escopo de conta e loja. Reentregas idênticas só contam uma vez.
  Origens em conflito e estornos maiores que a venda correspondente são erros da amostra.
- Para informar ausência de venda, é preciso ter sete dias de vendas conciliados e
  conhecer a oferta do produto nesses sete dias. Os demais resultados mostram a
  cobertura observada. A comparação financeira exige conciliação nas duas semanas.

## Passagem para a fase de produção

O ensaio está fora da trilha de execução da [F4](../../../docs/plano.md). Os modelos de
dados desta pasta descrevem a amostra. A integração precisará de fontes operacionais
autorizadas para recebimentos, estornos, disponibilidade e conciliação. A definição
de destinatários e a seleção de indicadores devem usar os escopos atuais de cada papel.
A linha da semana e a entrega recorrente deverão tolerar repetição e usar os mecanismos
do projeto para efeitos externos. A amostra local só gera arquivos HTML.

```sh
python -m pytest -q evals/packs/relatorio_semanal
python -m ruff check evals/packs/relatorio_semanal
python -m mypy --strict --explicit-package-bases evals/packs/relatorio_semanal
```
