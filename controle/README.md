# controle/

Plano de controle da instalação (ADR-52, ADR-59, ADR-81). Regras em [`AGENTS.md`](AGENTS.md).
Na F0 (C0.4c): uma célula e vínculos fixos.

## Api (`controle.api`)

| Nome | Uso |
| --- | --- |
| `aplicar_esquema(conexao)` | Cria as tabelas do schema `controle` com o papel dono (`fizzit_controle_dono`), numa conexão em `AUTOCOMMIT`, depois que o provisionamento criou o schema e os privilégios do papel da aplicação (`fizzit_controle`). O DDL vive em `controle/esquema.py`, não em `migrations/core/` (decisão 2 do cartão C0.4c). |
| `Diretorio(engine, *, celula)` | `DiretorioDeRotas` e `CadastroDeVinculos` v1 de uma célula. Carrega a cópia dos vínculos da célula ao ser criado; `resolver` responde só dela, sem SQL por mensagem; `recarregar()` renova a cópia numa consulta só. |
| `Diretorio.vincular(origem, canal)` | Transação curta própria. `INSERT ... ON CONFLICT (namespace, conexao) DO NOTHING` e releitura do vínculo vencedor: concorrência dá um sucesso e uma `ReatribuicaoDesabilitada`. Repetir com o mesmo canal devolve a mesma rota. A cópia local só aprende a rota depois do commit (commit que falha não deixa rota em memória). Geração 1, sem troca nem remoção. |
| `Diretorio.criar_conta(apelido=None)` | Cadastra uma conta na célula e devolve o id gerado (ADR-105). O `apelido` é o nome legível, de até 80 caracteres visíveis, para quem opera: nunca vai a log, trace, métrica nem chave. |
| `Diretorio.apelido(conta)` | Lê o apelido, ou `None`. |
| `gerar_id_de_conta()` | Id novo: `conta-`, 80 bits de `secrets` em base32 de Crockford e verificador. Ninguém escolhe e nunca muda, porque a chave de dado da conta deriva dele. |
| `ContaReservada` | `CanalInvalido` para conta com o prefixo `quarentena-` (`PREFIXO_RESERVADO`), reservado à quarentena da célula (ADR-57). |
| `CelulaDivergente` | `ReatribuicaoDesabilitada` quando a conta do canal já está em outra célula. |

O core não importa esta pasta: o `bootstrap/` entrega a `core/entrada` só uma visão com `resolver`.

## Tabelas (schema `controle`)

| Tabela | Colunas | Observação |
| --- | --- | --- |
| `celula` | `id`, `criada_em` | |
| `conta` | `tenant_id`, `apelido`, `celula`, `criada_em` | `CHECK` aceita só `conta-` (ADR-105), nunca `quarentena-`. Schema criado antes não ganha a coluna nem o `CHECK`: não há dado real a migrar |
| `vinculo` | `id`, `namespace`, `conexao`, `tenant_id`, `canal_id`, `celula`, `geracao`, `criado_em` | Único por `(namespace, conexao)`, `COLLATE "C"` (byte a byte). O papel `fizzit_controle` lê e insere; `aplicar_esquema`, rodado por outro papel (o dono), tira dele `UPDATE`, `DELETE` e `TRUNCATE`; no `preparar` de desenvolvimento do `bootstrap/` o próprio papel cria as tabelas e continua podendo alterá-las. Diretório criado antes disso precisa do mesmo `REVOKE` à mão. |

Toda coluna com `classe:interna` (classes de `contracts.rotas.CLASSES_DO_DIRETORIO`); nenhum
`json`, `jsonb` ou `bytea`, nenhuma coluna de conversa, pedido ou cliente.

## Testes

`controle/tests/conftest.py` provisiona o schema `controle` no banco isolado da execução (fixture
`banco_isolado` do `conftest.py` da raiz, que cria os papéis globais; mesmas variáveis do core,
banco terminado em `_test`) e dá a cada diretório um engine com uma conexão. Execução paralela e
varredura de órfãos: seção "Testes" de `core/base/README.md`.
