# core/base

Camada 12 do core (ADR-78): sessão de banco com `SET LOCAL`, UUIDv7 e executor de migrations.
Não instrumenta: fica abaixo de `observabilidade` (ADR-85). Regras gerais em
[`core/AGENTS.md`](../AGENTS.md).

## Api (`core.base.api`)

| Nome | Uso |
| --- | --- |
| `criar_engine(url, **opcoes)` | Único jeito de criar o engine do core. Ao devolver a conexão ao pool, desfaz a transação pendente e roda `RESET ALL` e `RESET ROLE`: um `SET app.tenant_id` sem `LOCAL` não vaza para a próxima conexão. Se a limpeza falhar, o pool descarta a conexão. Não aceita `pool_reset_on_return`. |
| `transacao(engine, conta, *, somente_leitura=False)` | Só o ponto de entrada no `bootstrap/` chama. Abre a transação, aplica `set_config('app.tenant_id', conta, true)` (equivale a `SET LOCAL`), confirma ao sair e desfaz se houver exceção. Conta fora do formato `^[a-z0-9-]{1,64}$` (vazia, ausente, com espaço, maiúscula) levanta `SemConta` antes de tocar no banco; engine que não saiu de `criar_engine` levanta `EngineSemLimpeza`. `somente_leitura=True` abre `READ ONLY`, para contexto e tools (ADR-89). |
| `conta_da_transacao(conexao)` | Conta aplicada na transação recebida; a `api` dos módulos grava `tenant_id` com ela, nunca com parâmetro de quem chama. |
| `EXPRESSAO_DA_POLITICA` | Texto exato de `USING` e `WITH CHECK` que o catálogo devolve para toda política de conta; os testes de catálogo comparam com ele. |
| `aplicar_migracoes(conexao, diretorio)` | Executor de SQL puro (ADR-94), com o papel dono e conexão em `AUTOCOMMIT` sem transação aberta (senão levanta `MigracaoInvalida`). |
| `novo_id()` | UUIDv7, crescente dentro do processo. |

Commit e rollback do core só existem aqui (ADR-82). A conexão devolvida por `transacao` é a
transação da etapa: quem a recebe não confirma, não desfaz e não abre outra. Modelo e rede nunca
esperam com ela aberta (ADR-89).

## Migrations (`migrations/core/`)

- Nome exatamente `AAAAMMDDHHMM_claude_<descricao>.sql`; aplicadas em ordem de nome, cada
  arquivo numa transação explícita própria junto com o registro em `core.base_migracoes` (nome,
  soma SHA-256, data).
- O arquivo não traz controle de transação em nenhuma posição de comando (início do arquivo ou
  depois de `;`): `BEGIN`, `START`, `COMMIT`, `END`, `ROLLBACK`, `ABORT`, `SAVEPOINT`, `RELEASE`,
  `PREPARE TRANSACTION`. O filtro ignora literais, identificadores entre aspas, comentários e
  corpos `$tag$...$tag$`; literal ou corpo sem fim reprova. Corpo de função `BEGIN ATOMIC ... END`
  não é aceito: use corpo entre `$tag$`.
- Defesa em profundidade: antes de gravar o registro, o executor confere que a transação que abriu
  segue aberta e com o mesmo xid; se não, reprova sem registrar.
- Migration aplicada não muda: arquivo alterado, arquivo aplicado ausente do disco ou arquivo novo
  com nome anterior à última aplicada reprovam antes de aplicar qualquer coisa. A correção vira
  arquivo novo, com nome posterior.
- Uma trava consultiva impede dois executores ao mesmo tempo. A escrita em `core.base_migracoes` é
  revogada de `PUBLIC` e de todo papel que não seja o dono; a aplicação só lê.

## Política de RLS

Toda tabela de conta do schema `core` usa a função `core.base_conta_atual()` (STABLE,
SECURITY INVOKER) na política, em `USING` e `WITH CHECK`:

```sql
ALTER TABLE core.<modulo>_<tabela> ENABLE ROW LEVEL SECURITY;
ALTER TABLE core.<modulo>_<tabela> FORCE ROW LEVEL SECURITY;
CREATE POLICY <modulo>_<tabela>_conta ON core.<modulo>_<tabela>
    USING (tenant_id = core.base_conta_atual())
    WITH CHECK (tenant_id = core.base_conta_atual());
```

A função lê `current_setting('app.tenant_id')` sem `missing_ok` e levanta erro `42501` se a conta
estiver vazia: consulta sem conta falha, não devolve zero linhas. Não troque por
`(SELECT core.base_conta_atual())`: o subselect só é avaliado quando há linha e deixaria uma tabela
vazia responder sem erro.

Cada coluna leva `COMMENT ON COLUMN ... IS 'classe:<classe>'` com uma das cinco classes da ADR-37
(`publica`, `interna`, `pessoal`, `sensivel`, `financeira_fiscal`). Os testes de
`core/organizacao/tests/test_rls_catalogo.py` varrem todo o schema `core`.

## Testes

Os testes `banco` usam `FIZZIT_TEST_DATABASE_URL` (papel `fizzit_app`) e
`FIZZIT_TEST_ADMIN_DATABASE_URL` (provisiona papéis e schema); a fixture fica em `core/conftest.py`.
O provisionamento apaga o schema `core`, por isso só roda em banco cujo nome termina em `_test`: com
outro nome, falha no CI e é pulado localmente. Sem as duas variáveis os testes `banco` são pulados
localmente (e falham no CI, ADR-83); para rodá-los, exporte as duas URLs de um Postgres 16 de teste:

```bash
FIZZIT_TEST_DATABASE_URL=postgresql://fizzit_app:troque-aqui@localhost:55432/fizzit_test \nFIZZIT_TEST_ADMIN_DATABASE_URL=postgresql://postgres:troque-aqui@localhost:55432/fizzit_test \npytest -m banco -rs
```

O resultado esperado é nenhum teste pulado (`-rs` lista os pulados).
