# Agenda de reposição da loja

Este ensaio calcula quais avisos a equipe ainda precisa receber e quando. Usa um histórico
fictício, um instante de corte e as preferências da loja. Roda sem rede, banco ou relógio do
servidor. O módulo não agenda jobs, publica estoque, dispara mensagens nem integra um pack.

## Rodar na raiz do projeto

Com as dependências de desenvolvimento instaladas, rode os três comandos na sequência.

```sh
python -m evals.packs.reposicao evals/packs/reposicao/exemplo.json --em 2026-12-18T14:00:00-03:00
python -m evals.packs.reposicao evals/packs/reposicao/exemplo.json --em 2026-12-18T15:00:00-03:00
python -m evals.packs.reposicao evals/packs/reposicao/exemplo.json --em 2026-12-21T08:00:00-03:00 --vencidos
```

Na sexta-feira às 14h, a loja Norte fica sem as tortas G e P. O primeiro comando retorna a
compra imediata de G, crítica, e a de P na segunda às 8h. No segundo, a compra de G já foi
informada. Só para G, a próxima ação passa a ser conferir a entrega no sábado às 15h. O
terceiro retorna uma lista vazia. A equipe já recebeu o aviso de G e P voltou no domingo.
`--vencidos` inclui o instante exato de vencimento e exclui os avisos futuros. A saída usa UTC.

## Como experimentar outra sequência

Edite uma cópia do [exemplo](exemplo.json) com dados fictícios. Use uma entrada por conta e
loja. Configure fuso IANA, dia de compra (segunda = 0, domingo = 6), hora local e códigos
críticos. Cada evento leva produto, identificador da falta e instante com fuso. Use um novo
identificador quando o mesmo produto se esgotar novamente.

| Fato confirmado | Efeito no cálculo |
| --- | --- |
| `esgotou` | Próxima janela semanal, inclusive se for agora. Para produto crítico, imediato. |
| `comprou` | Substitui a compra pela conferência no dia seguinte, à mesma hora local da primeira compra. |
| `avisou_compra`, `avisou_entrega` | Retira o aviso da etapa correspondente das pendências. |
| `adiou_compra`, `adiou_entrega` | Reagenda apenas a etapa atual para amanhã, à mesma hora local do pedido de adiamento. |
| `voltou`, `encerrou` | Encerra o acompanhamento da falta. Só o primeiro fato representa retorno ao estoque. |

Os fatos até o corte são ordenados pelo instante. Em empate, a compra precede o aviso,
o adiamento prevalece sobre o aviso e o encerramento prevalece sobre ambos. Uma hora local
repetida usa a primeira ocorrência. Uma hora inexistente avança pelo salto do relógio.
Histórico sem abertura ou com duas faltas simultâneas do mesmo produto é rejeitado.

## Verificar

```sh
python -m pytest evals/packs/reposicao -q
python -m mypy --strict evals/packs/reposicao
python -m ruff check evals/packs/reposicao
```

Execute os testes explicitamente. O diretório de evals fica fora da coleta padrão do projeto.
A função `calcular_agenda` recompõe a lista a cada chamada. Repetir a leitura não registra
envio. O arquivo é material de ensaio, sem compromisso de formato para o catálogo ou o canal.
Uma integração futura deve receber fatos autorizados da loja, conferir se a falta e a etapa
continuam vigentes e usar a entrega idempotente do core. Código de produção nunca importa evals.
