# learning/medicao — medição do copiloto

Grava os fatos do contrato [`contracts/medicao.py`](../../contracts/medicao.py) e calcula as
métricas da F1b. Em desenvolvimento (C1.9, ADR-119), o [atendimento](../../bootstrap/README.md)
usa `RegistroDeFatosPostgres` quando há canal com copiloto configurado. O core sorteia o grupo
por conversa e decide quando suprimir a sugestão. A medição não aprova o gate do piloto.

- `registro.RegistroDeFatosPostgres(engine)`: o `RegistroDeFatos` no schema `learning`
  ([`migrations/learning/`](../../migrations/learning/)). `fatos(contexto, desde=, ate=)` lê as
  conversas com fato no período.
- `relatorio.medir(contexto, fatos, desde=, ate=)`: um recorte por configuração publicada, separado
  pelo grupo da conversa. `custo_por_conversa`, `custo_por_pedido` e `situacao_da_amostra` recebem o
  que os fatos não têm: totais de custo, pedidos e o mínimo de amostra.

## O que o atendimento registra

Depois de cada transação correspondente, o [medidor](../../bootstrap/atendimento/medicao.py)
registra a atribuição da conversa ao grupo e a elegibilidade da sugestão. Só registra a exibição
quando a nota é confirmada como privada. O vínculo entre turno e nota fica em memória. Se o
processo reiniciar antes da confirmação, a exibição fica sem registro.

O medidor ainda não emite fatos de revisão pelo atendente, intervenção humana ou encerramento
da conversa. Uma falha de gravação gera um registro no log e o atendimento continua.

## Como ler o relatório

- Valor `None` é indisponível: falta denominador ou o fato que mede. Nunca é zero. Um recorte sem
  nenhum fato de intervenção não informa "0% de intervenção".
- Conversa conta no período da `conversa_atribuida`. Sem esse fato, ou com duas versões de
  configuração, fica fora dos recortes e é contada à parte.
- `aproveitamento` é uso por sugestão elegível. `aproveitamento_correto` fica indisponível porque
  os fatos v1 não dizem se a sugestão usada passou pela revisão de catálogo e política (#308).
- "Suficiente" fala só do tamanho da amostra de um recorte.

## Preparo em desenvolvimento

Antes de `servir`, rode `preparar`. Com o papel dono, [`preparar_medicao`](../../bootstrap/atendimento/preparo.py)
cria o schema `learning`, aplica as migrations e mantém o histórico em `learning.base_migracoes`.
O papel da aplicação recebe `USAGE` no schema e `SELECT` e `INSERT` nas novas tabelas de medição,
sem acesso ao histórico de migrations. Exclusão e retenção por conta (ADR-39, ADR-49) ainda
dependem da definição de um papel com `DELETE`.

- Tabela de conta do schema `learning` leva o CHECK `<tabela>_formato_do_id` (ADR-105).
- `medicao_fatos_versao_sem_contato` repete no banco as regras de `VersaoPublicada`. Se o contrato
  mudar, a migration nova muda junto.
