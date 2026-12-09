"""Aceite da C0.4b: classe de dado em toda coluna do schema `core` (ADR-37, ADR-94).

Escritos antes do código: falham até a C0.4b existir. A varredura passa a ser uma função de
`core/base`, a fonte única da classe (ADR-37) que a cifra, a redação de log, a exportação e a
exclusão vão ler; o teste confere a função contra uma leitura independente do catálogo.

Contrato esperado de `core.base.api`:

- `classes_das_colunas(conexao) -> dict[tuple[str, str], ClasseDeDado]`: para cada coluna de
  tabela, tabela particionada, view, view materializada e tabela externa do schema `core`
  (`relkind` em `r`, `p`, `v`, `m`, `f`), a chave `(tabela, coluna)` sem o schema e a classe lida de
  `COMMENT ON COLUMN ... IS 'classe:<classe>'`, como `contracts.classificacao.ClasseDeDado`. Coluna
  sem comentário válido não entra no dicionário.
- `colunas_sem_classe(conexao) -> list[str]`: `core.<tabela>.<coluna>` de cada coluna sem
  comentário, com comentário fora do formato `classe:<classe>` ou com classe fora das cinco da
  ADR-37; em ordem. Lista vazia quando tudo está classificado. Só lê o catálogo: serve à conexão
  da aplicação e à do dono, dentro ou fora de transação, e não confirma nem desfaz nada.
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import Engine, text

pytestmark = pytest.mark.banco

DONO = "fizzit_owner"
CATALOGO = text(
    "SELECT c.relname, a.attname, coalesce(col_description(c.oid, a.attnum), '') "
    "FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace "
    "JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped "
    "WHERE n.nspname = 'core' AND c.relkind IN ('r', 'p', 'v', 'm', 'f')"
)


def test_toda_coluna_do_schema_core_tem_classe_de_dado(engine_app: Engine) -> None:
    from contracts.classificacao import ClasseDeDado
    from core.base.api import classes_das_colunas, colunas_sem_classe

    with engine_app.connect() as con:
        catalogo = {(t, c): str(comentario) for t, c, comentario in con.execute(CATALOGO)}
        sem_classe = colunas_sem_classe(con)
        classes = classes_das_colunas(con)

    assert sem_classe == []
    assert set(classes) == set(catalogo), "a varredura não enxerga todas as colunas do core"
    for (tabela, coluna), classe in classes.items():
        assert isinstance(classe, ClasseDeDado)
        assert catalogo[(tabela, coluna)] == f"classe:{classe.value}", f"core.{tabela}.{coluna}"
    # O dado pessoal do consumidor já vive classificado em `contatos` (ADR-11, ADR-95).
    assert any(
        t.startswith("contatos_") and c is ClasseDeDado.PESSOAL for (t, _), c in classes.items()
    )


def test_coluna_nova_sem_classe_reprova(engine_app: Engine, engine_admin: Engine) -> None:
    from core.base.api import colunas_sem_classe

    tabela = f"organizacao_sem_classe_{uuid.uuid4().hex[:8]}"
    nomeadas = [f"core.{tabela}.{c}" for c in ("classe_invalida", "sem_classe", "sem_prefixo")]
    with engine_admin.connect() as bruta:
        con = bruta.execution_options(isolation_level="READ COMMITTED")
        with con.begin() as tx:
            con.execute(text(f'SET LOCAL ROLE "{DONO}"'))
            con.execute(
                text(
                    f"CREATE TABLE core.{tabela} (tenant_id text NOT NULL, id uuid NOT NULL, "
                    "sem_classe text, classe_invalida text, sem_prefixo text, "
                    "PRIMARY KEY (tenant_id, id))"
                )
            )
            for coluna, comentario in (
                ("tenant_id", "classe:interna"),
                ("id", "classe:interna"),
                ("classe_invalida", "classe:secreta"),
                ("sem_prefixo", "pessoal"),
            ):
                con.execute(text(f"COMMENT ON COLUMN core.{tabela}.{coluna} IS '{comentario}'"))
            achadas = colunas_sem_classe(con)
            tx.rollback()

    assert [a for a in achadas if f".{tabela}." in a] == nomeadas
    # A tabela nasceu e morreu na transação desfeita; o schema real segue limpo.
    with engine_app.connect() as con:
        assert colunas_sem_classe(con) == []
