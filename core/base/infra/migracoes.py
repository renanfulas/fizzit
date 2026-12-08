"""Executor de migrations em SQL puro (ADR-94).

Aplica os arquivos `.sql` de um diretório em ordem de nome, cada um numa transação própria junto
com o registro em `core.base_migracoes`. Roda conectado com o papel dono dos objetos
(`fizzit_owner`), nunca com o papel da aplicação. Uma trava consultiva impede dois executores ao
mesmo tempo. Arquivo já aplicado e depois alterado reprova: migration publicada não muda, vira
outra.

O arquivo não pode conter `BEGIN`, `COMMIT` nem `ROLLBACK`: a transação é do executor.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from sqlalchemy import Connection, text

NOME_VALIDO = re.compile(r"^\d{12}_[a-z]+_[a-z0-9_]+\.sql$")
# `BEGIN;` abre transação; o `BEGIN` de um corpo PL/pgSQL não termina em ponto e vírgula.
TRANSACAO_NO_ARQUIVO = re.compile(
    r"^\s*(begin\s*;|commit\b|rollback\b|start\s+transaction\b)", re.I | re.M
)
# Chave fixa da trava consultiva do executor (texto "fizzit-migr" em hexadecimal, truncado).
TRAVA = 0x66697A7A69742D6D

CRIAR_REGISTRO = """
CREATE TABLE IF NOT EXISTS core.base_migracoes (
    nome text PRIMARY KEY,
    soma text NOT NULL,
    aplicada_em timestamptz NOT NULL DEFAULT now()
);
COMMENT ON TABLE core.base_migracoes IS 'Migrations aplicadas; sem dado de conta.';
COMMENT ON COLUMN core.base_migracoes.nome IS 'classe:interna';
COMMENT ON COLUMN core.base_migracoes.soma IS 'classe:interna';
COMMENT ON COLUMN core.base_migracoes.aplicada_em IS 'classe:interna';
DO $registro$
DECLARE
    papel text;
BEGIN
    -- Privilégios padrão do schema dão DML à aplicação; o registro fica só de leitura para ela.
    FOR papel IN
        SELECT DISTINCT grantee FROM information_schema.role_table_grants
        WHERE table_schema = 'core' AND table_name = 'base_migracoes'
          AND grantee NOT IN (current_user, 'PUBLIC')
    LOOP
        EXECUTE format(
            'REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER '
            'ON core.base_migracoes FROM %I', papel
        );
    END LOOP;
END
$registro$;
"""


class MigracaoInvalida(Exception):
    """Arquivo fora do formato, com controle de transação ou alterado depois de aplicado."""


def _soma(conteudo: str) -> str:
    return hashlib.sha256(conteudo.encode("utf-8")).hexdigest()


def _executar(conexao: Connection, sql: str) -> None:
    """Envia o SQL pelo protocolo simples: vários comandos numa única transação implícita."""
    driver: Any = conexao.connection.driver_connection
    driver.execute(sql)


def ler_migracoes(diretorio: Path) -> list[tuple[str, str, str]]:
    """Lê e valida os arquivos sem tocar no banco; devolve (nome, conteúdo, soma) em ordem."""
    lidas = []
    for arquivo in sorted(diretorio.glob("*.sql")):
        if not NOME_VALIDO.match(arquivo.name):
            raise MigracaoInvalida(f"{arquivo.name}: use AAAAMMDDHHMM_<equipe>_<descricao>.sql")
        conteudo = arquivo.read_text(encoding="utf-8")
        if TRANSACAO_NO_ARQUIVO.search(conteudo):
            raise MigracaoInvalida(f"{arquivo.name}: controle de transação é do executor")
        lidas.append((arquivo.name, conteudo, _soma(conteudo)))
    return lidas


def aplicar_migracoes(conexao: Connection, diretorio: Path) -> list[str]:
    """Aplica as migrations pendentes de `diretorio`, em ordem de nome; devolve as aplicadas.

    `conexao` deve estar em modo `AUTOCOMMIT` com o papel dono: cada arquivo e o seu registro
    formam uma transação atômica.
    """
    lidas = ler_migracoes(diretorio)
    conexao.execute(text("SELECT pg_advisory_lock(:k)"), {"k": TRAVA})
    try:
        _executar(conexao, CRIAR_REGISTRO)
        aplicadas = {
            nome: soma
            for nome, soma in conexao.execute(text("SELECT nome, soma FROM core.base_migracoes"))
        }
        novas: list[str] = []
        for nome, conteudo, soma in lidas:
            if nome in aplicadas:
                if aplicadas[nome] != soma:
                    raise MigracaoInvalida(f"{nome} mudou depois de aplicada")
                continue
            # Nome validado por NOME_VALIDO e soma hexadecimal: seguros como literais.
            _executar(
                conexao,
                f"{conteudo}\n;\nINSERT INTO core.base_migracoes (nome, soma) "
                f"VALUES ('{nome}', '{soma}');",
            )
            novas.append(nome)
        return novas
    finally:
        conexao.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": TRAVA})
