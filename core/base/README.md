# core/base

Camada 12 do core (ADR-78): sessão de banco com `SET LOCAL`, UUIDv7, executor de migrations, cifra
por conta e varredura da classe de dado das colunas.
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
| `exigir_chave_da_transacao(conexao, chave)` | Devolve a conta da transação; levanta `ChaveDeOutraConta` se a `ChaveDaConta` é de outra conta. Só lê `current_setting`: a `api` de quem cifra chama antes de tocar nas próprias tabelas. |
| `classes_das_colunas(conexao)` | `(tabela, coluna) -> ClasseDeDado` de toda coluna do schema `core` (tabela, particionada, view, view materializada, externa) com comentário `classe:<classe>` válido. |
| `colunas_sem_classe(conexao)` | `core.<tabela>.<coluna>` de cada coluna sem comentário, fora do formato ou com classe fora das cinco da ADR-37, em ordem. Só lê o catálogo; serve ao papel da aplicação e ao dono, dentro ou fora de transação. |

Commit e rollback do core só existem aqui (ADR-82). A conexão devolvida por `transacao` é a
transação da etapa: quem a recebe não confirma, não desfaz e não abre outra. Modelo e rede nunca
esperam com ela aberta (ADR-89).

## Cifra por conta (`dominio/cifra.py`, ADR-11, ADR-37, ADR-95)

Regra pura, sem banco nem log; biblioteca `cryptography`.

| Nome | Uso |
| --- | --- |
| `CofreDeChaves` | `Protocol` com `ler(conta) -> bytes \| None`, `gravar(conta, embrulhada)` e `apagar(conta)`. Guarda a chave da conta já embrulhada pela chave mestra. O adaptador real (cofre de segredos) fica no `bootstrap/`, numa tarefa futura, e precisa gravar só se a conta ainda não tem chave. A chave mestra nunca fica no código nem no repositório: `.env.example` traz só a referência (`MASTER_KEY_REF`). |
| `criar_chave_da_conta(cofre, mestra, conta)` | Sorteia 256 bits (`os.urandom`, nunca derivados de mestra e conta), embrulha com AES-GCM pela mestra com a conta no dado associado e grava. Conta com chave levanta `ChaveJaExiste` sem sobrescrever; relê depois de gravar e levanta `ChaveJaExiste` se outra chave venceu a corrida. Mestra sem 32 bytes: `ChaveMestraInvalida`; conta fora do formato: `SemConta`. |
| `chave_da_conta(cofre, mestra, conta)` | Desembrulha. Sem chave no cofre: `ChaveDaContaAusente`. Mestra errada, embrulho de outra conta, adulterado ou truncado: `CifraIlegivel`. |
| `ChaveDaConta` | Opaca, com `conta`; `repr`/`str` mostram só a conta e o objeto não se serializa (pickle levanta `TypeError`). |
| `cifrar(chave, dado, *, associado=b"")` | AES-256-GCM com nonce aleatório de 96 bits por cifragem; conta e `associado` (por exemplo tabela, linha e campo) no dado associado. Formato `versão (1) + nonce (12) + cifrado com etiqueta (16)`, gravado em coluna `bytea`. |
| `decifrar(chave, cifrado, *, associado=b"")` | Só abre com a chave da conta e o mesmo `associado`; qualquer falha (outra conta, outro contexto, byte alterado, truncado, vazio, versão desconhecida) levanta `CifraIlegivel`, sem texto parcial. |
| `chave_do_indice(chave, *, versao=1)` | Chave do índice cego da conta (32 bytes), por HKDF-SHA256 com finalidade, versão e conta; vai para `contracts.privacidade.indice_cego` com a mesma `versao`. Versão de 1 a 65535. |

A chave da conta nunca é usada direto: a chave do dado e a do índice saem dela por HKDF com
finalidades diferentes. Apagar a chave do cofre (`apagar`) torna ilegível tudo o que foi cifrado
com ela, inclusive nos backups do banco; criar outra chave para a mesma conta não abre o dado
antigo (ADR-11). Mensagens de exceção nunca trazem dado, chave nem cifrado.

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
(`publica`, `interna`, `pessoal`, `sensivel`, `financeira_fiscal`), sem espaço nem texto a mais.
`colunas_sem_classe` é a fonte única dessa leitura (ADR-37): cifra, redação de log, exportação e
exclusão leem dela. Os testes de `core/organizacao/tests/test_rls_catalogo.py` e
`core/organizacao/tests/test_classe_de_dado.py` varrem todo o schema `core`, inclusive views. Coluna
pessoal guarda só cifrado (`bytea`) ou índice cego (`v<n>:<64 hex>`, classe `pessoal`).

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
