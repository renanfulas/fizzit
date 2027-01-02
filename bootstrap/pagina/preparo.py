"""O papel da página no Postgres: o que recebe e a conferência de que não alcança mais nada.

O papel nasce com quem opera o banco, como os demais (ADR-94). Uma página invadida pode o que ele
pode, então o processo se recusa a subir com um papel largo.
"""

from __future__ import annotations

import re

from sqlalchemy import Connection, text

_IDENTIFICADOR = re.compile(r"[a-z_][a-z0-9_]{0,62}")
_LE = ("tenant_id", "resumo", "revisao", "versao", "resposta")
_GRAVA = ("tenant_id", "id", "resumo", "revisao", "versao", "selado", "criada_em")
"""Sem `resposta`: a página não responde ao próprio toque. Sem ler `selado`."""

_PAGINA, _CONFIRMACAO = "core.kernel_pagina", "core.kernel_confirmacao"
_ESPERADO = (
    {(_PAGINA, "", "SELECT")}
    | {(_CONFIRMACAO, coluna, "SELECT") for coluna in _LE}
    | {(_CONFIRMACAO, coluna, "INSERT") for coluna in _GRAVA}
)

# Direito herdado de outro papel ou de PUBLIC também conta.
_ALCANCADO = """
WITH tabela AS (
    SELECT c.oid, n.nspname || '.' || c.relname AS nome, c.relkind
    FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
    WHERE n.nspname NOT IN ('pg_catalog', 'information_schema') AND n.nspname !~ '^pg_t'
      AND c.relkind IN ('r', 'p', 'v', 'm', 'f', 'S')
)
SELECT nome, '' AS coluna, direito FROM tabela
CROSS JOIN unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'DELETE', 'TRUNCATE', 'REFERENCES',
    'TRIGGER']) AS direito
WHERE relkind <> 'S' AND has_table_privilege(CAST(:papel AS name), oid, direito)
UNION ALL
SELECT nome, a.attname, direito FROM tabela
JOIN pg_attribute a ON a.attrelid = tabela.oid AND a.attnum > 0 AND NOT a.attisdropped
CROSS JOIN unnest(ARRAY['SELECT', 'INSERT', 'UPDATE', 'REFERENCES']) AS direito
WHERE relkind <> 'S' AND has_column_privilege(CAST(:papel AS name), tabela.oid, a.attnum, direito)
  AND NOT has_table_privilege(CAST(:papel AS name), tabela.oid, direito)
UNION ALL
SELECT nome, '', direito FROM tabela
CROSS JOIN unnest(ARRAY['USAGE', 'SELECT', 'UPDATE']) AS direito
WHERE relkind = 'S' AND has_sequence_privilege(CAST(:papel AS name), oid, direito)
UNION ALL
SELECT nspname, '', 'CREATE' FROM pg_namespace
WHERE nspname NOT IN ('pg_catalog', 'information_schema') AND nspname !~ '^pg_t'
  AND has_schema_privilege(CAST(:papel AS name), oid, 'CREATE')
"""
_PODERES = """
SELECT rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb OR rolreplication
    OR EXISTS (SELECT 1 FROM pg_auth_members WHERE member = r.oid)
FROM pg_roles r WHERE rolname = :papel
"""


class PapelLargo(Exception):
    """O papel alcança mais que as duas tabelas da página."""


class PapelSemPreparo(Exception):
    """O papel não existe ou ainda não recebeu o que a página usa."""


def _conferir_excesso(conexao: Connection, papel: str) -> set[tuple[str, str, str]]:
    poderes = conexao.execute(text(_PODERES), {"papel": papel}).scalar_one_or_none()
    if poderes is None:
        raise PapelSemPreparo("o papel da página não existe")
    alcancado = {
        (str(nome), str(coluna), str(direito))
        for nome, coluna, direito in conexao.execute(text(_ALCANCADO), {"papel": papel})
    }
    if poderes or alcancado - _ESPERADO:
        raise PapelLargo("o papel da página alcança mais que as tabelas dela")
    return alcancado


def conferir_papel(conexao: Connection) -> None:
    """Na partida, com a credencial da própria página."""
    papel = str(conexao.execute(text("SELECT current_user")).scalar_one())
    if _conferir_excesso(conexao, papel) != _ESPERADO:
        raise PapelSemPreparo("rode `preparar` antes de `servir`")


def preparar_pagina(conexao: Connection, *, papel: str) -> None:
    """Concede o mínimo. `conexao` é do papel dono, em AUTOCOMMIT, depois das migrations.

    Repetir não muda nada. Papel que já alcança outra coisa, como o do atendimento, é recusado.
    """
    if not _IDENTIFICADOR.fullmatch(papel):
        raise ValueError("nome de papel fora do formato")
    _conferir_excesso(conexao, papel)
    for concessao in (
        "USAGE ON SCHEMA core",
        f"SELECT ON {_PAGINA}",
        f"SELECT ({', '.join(_LE)}), INSERT ({', '.join(_GRAVA)}) ON {_CONFIRMACAO}",
    ):
        conexao.execute(text(f'GRANT {concessao} TO "{papel}"'))
