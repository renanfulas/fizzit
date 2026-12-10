# controle/ — dono: equipe Claude

O plano de controle da instalação (ADR-40, ADR-52, ADR-59, ADR-81). Desde a C0.4c tem o diretório
de rotas de uma célula com vínculos fixos (`controle.api`; uso em [`README.md`](README.md)).

- Guarda contas, células, vínculos de canal (número da marca e número do operador) com geração e
  validade, relação com agência e provisionamento. Nunca guarda dado de conversa, pedido ou cliente.
- Banco e papéis próprios, separados do Postgres da célula; não usa a RLS por conta do core.
- Importa só `contracts/`. O core não importa esta pasta: lê as rotas pelo contrato publicado em
  `contracts/` e implementado aqui, ligado pelo `bootstrap/`.
- A validade das rotas é concedida à célula e renovada em lote, nunca consultada por mensagem; na F0
  os vínculos são fixos e a validade ainda não é verificada (ADR-59).
- O DDL fica em `controle/esquema.py` (`aplicar_esquema`, papel dono `fizzit_controle_dono`); a
  aplicação usa `fizzit_controle`. Origem com `COLLATE "C"` e unicidade exata de
  `(namespace, conexao)`: é ela, e não uma trava em memória, que decide o `vincular` concorrente.
  Toda coluna com `classe:publica` ou `classe:interna`; nada de `json`, `jsonb` ou `bytea`.
- `resolver` nunca faz SQL: responde da cópia local, renovada em lote por `recarregar()`.
- A quarentena de entrada fica na célula, no módulo `core/entrada`, nunca aqui (ADR-57). Conta com
  o prefixo `quarentena-` é a pseudo-conta dela e nunca recebe vínculo (`ContaReservada`, e
  `CHECK` no banco).
- Ativa o número em espera do operador quando o principal é restringido (ADR-84).
- Número compartilhado é vínculo da instalação, não uma conta implícita (ADR-91). A referência
  assinada do comando resolve a conta antes do acesso sob RLS; identidade e crachá atuais são
  conferidos na sessão dessa conta. Não guardar pedido ou dado pessoal no diretório global para
  contornar a resolução; texto ambíguo pede contexto autenticado.
- Toda regra nova com teste no mesmo commit. Veja o guia em
  [`docs/arquitetura/README.md`](../docs/arquitetura/README.md).
