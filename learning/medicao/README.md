# learning/medicao — medição do copiloto

Grava os fatos do contrato [`contracts/medicao.py`](../../contracts/medicao.py) e calcula as
métricas da F1b. Construído sem ligar (ADR-119): o `bootstrap/` ainda não o monta. Não sorteia o
grupo, não suprime sugestão e não aprova gate.

- `registro.RegistroDeFatosPostgres(engine)`: o `RegistroDeFatos` no schema `learning`
  ([`migrations/learning/`](../../migrations/learning/)). `fatos(contexto, desde=, ate=)` lê as
  conversas com fato no período.
- `relatorio.medir(contexto, fatos, desde=, ate=)`: um recorte por configuração publicada, separado
  pelo grupo da conversa. `custo_por_conversa`, `custo_por_pedido` e `situacao_da_amostra` recebem o
  que os fatos não têm: totais de custo, pedidos e o mínimo de amostra.

## Como ler o relatório

- Valor `None` é indisponível: falta denominador ou o fato que mede. Nunca é zero. Um recorte sem
  nenhum fato de intervenção não informa "0% de intervenção".
- Conversa conta no período da `conversa_atribuida`. Sem esse fato, ou com duas versões de
  configuração, fica fora dos recortes e é contada à parte.
- `aproveitamento` é uso por sugestão elegível. `aproveitamento_correto` sai indisponível: os fatos
  v1 não dizem se a sugestão usada passou pela revisão de catálogo e política.
- "Suficiente" fala só do tamanho da amostra de um recorte.

## Para ligar

O provisionamento cria o schema `learning` com o papel dono, dá `USAGE` no schema e `SELECT` e
`INSERT` nas tabelas ao papel da aplicação e aplica as migrations. O executor de `core/base` cuida
só do histórico do core; o de `learning` ainda não existe. Exclusão e retenção por conta (ADR-39,
ADR-49) precisam de um papel com `DELETE`, ainda não definido.

- Tabela de conta do schema `learning` leva o CHECK `<tabela>_formato_do_id` (ADR-105).
- `medicao_fatos_versao_sem_contato` repete no banco as regras de `VersaoPublicada`. Se o contrato
  mudar, a migration nova muda junto.
