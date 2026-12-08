# core/base

Camada 12 do core (ADR-78): sessão de banco com `SET LOCAL`, UUIDv7 e executor de migrations.
Não instrumenta: fica abaixo de `observabilidade` (ADR-85). Regras gerais em
[`core/AGENTS.md`](../AGENTS.md).

## Api (`core.base.api`)

| Nome | Uso |
| --- | --- |
| `transacao(engine, conta, *, somente_leitura=False)` | Só o ponto de entrada no `bootstrap/` chama. Abre a transação, aplica `set_config('app.tenant_id', conta, true)` (equivale a `SET LOCAL`), confirma ao sair e desfaz se houver exceção. Conta vazia, ausente ou com espaço nas bordas levanta `SemConta` antes de tocar no banco. `somente_leitura=True` abre `READ ONLY`, para contexto e tools (ADR-89). |
| `conta_da_transacao(conexao)` | Conta aplicada na transação recebida; a `api` dos módulos grava `tenant_id` com ela, nunca com parâmetro de quem chama. |
| `aplicar_migracoes(conexao, diretorio)` | Executor de SQL puro (ADR-94), com o papel dono e conexão em `AUTOCOMMIT`. |
| `novo_id()` | UUIDv7, crescente dentro do processo. |

Commit e rollback do core só existem aqui (ADR-82). A conexão devolvida por `transacao` é a
transação da etapa: quem a recebe não confirma, não desfaz e não abre outra. Modelo e rede nunca
esperam com ela aberta (ADR-89).

## Migrations (`migrations/core/`)

- Nome `AAAAMMDDHHMM_claude_<descricao>.sql`; aplicadas em ordem de nome, cada arquivo numa
  transação própria junto com o registro em `core.base_migracoes` (nome, soma SHA-256, data).
- O arquivo não traz `BEGIN;`, `COMMIT` nem `ROLLBACK`. Migration aplicada não muda: se o arquivo
  mudar, o executor reprova; a correção vira arquivo novo.
- Uma trava consultiva impede dois executores ao mesmo tempo. O papel da aplicação só lê
  `core.base_migracoes`.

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

```bash
FIZZIT_RODAR_ADIADOS=1 pytest -m banco -rs
```
