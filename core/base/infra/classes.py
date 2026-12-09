"""Varredura da classe de dado de cada coluna do schema `core` (ADR-37, ADR-94).

Fonte única da classe no banco: `COMMENT ON COLUMN ... IS 'classe:<classe>'`, com uma das cinco
classes de `contracts.classificacao.ClasseDeDado`. Cifra, redação de log, exportação e exclusão
leem daqui. Só lê o catálogo: serve à conexão da aplicação e à do dono, dentro ou fora de
transação, e não confirma, desfaz nem abre transação.
"""

from __future__ import annotations

from sqlalchemy import Connection, text

from contracts.classificacao import ClasseDeDado

PREFIXO = "classe:"
_POR_VALOR = {classe.value: classe for classe in ClasseDeDado}

# Tabelas, tabelas particionadas, views, views materializadas e tabelas externas do schema `core`.
_COLUNAS = text(
    "SELECT c.relname, a.attname, col_description(c.oid, a.attnum) "
    "FROM pg_catalog.pg_class c "
    "JOIN pg_catalog.pg_namespace n ON n.oid = c.relnamespace "
    "JOIN pg_catalog.pg_attribute a "
    "ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped "
    "WHERE n.nspname = 'core' AND c.relkind IN ('r', 'p', 'v', 'm', 'f')"
)


def classe_do_comentario(comentario: str | None) -> ClasseDeDado | None:
    """Classe de um comentário exatamente `classe:<classe>`; qualquer outra forma dá `None`."""
    if comentario is None or not comentario.startswith(PREFIXO):
        return None
    return _POR_VALOR.get(comentario[len(PREFIXO) :])


def _catalogo(conexao: Connection) -> list[tuple[str, str, ClasseDeDado | None]]:
    linhas = conexao.execute(_COLUNAS).all()
    return sorted(
        (
            (str(tabela), str(coluna), classe_do_comentario(comentario))
            for tabela, coluna, comentario in linhas
        ),
        key=lambda linha: (linha[0], linha[1]),
    )


def classes_das_colunas(conexao: Connection) -> dict[tuple[str, str], ClasseDeDado]:
    """`(tabela, coluna) -> classe` de toda coluna do `core` com comentário válido."""
    return {
        (tabela, coluna): classe
        for tabela, coluna, classe in _catalogo(conexao)
        if classe is not None
    }


def colunas_sem_classe(conexao: Connection) -> list[str]:
    """`core.<tabela>.<coluna>` de cada coluna sem classe válida, em ordem; vazia se tudo ok."""
    return [
        f"core.{tabela}.{coluna}" for tabela, coluna, classe in _catalogo(conexao) if classe is None
    ]
