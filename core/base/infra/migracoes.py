"""Executor de migrations em SQL puro (ADR-94).

Aplica os arquivos `.sql` de um diretório em ordem de nome, cada um numa transação explícita
própria junto com o registro em `core.base_migracoes`. Roda conectado com o papel dono dos objetos
(`fizzit_owner`), nunca com o papel da aplicação, numa conexão em `AUTOCOMMIT` sem transação
aberta. Uma trava consultiva impede dois executores ao mesmo tempo.

Reprova antes de aplicar qualquer arquivo:
- nome fora de `AAAAMMDDHHMM_<equipe>_<descricao>.sql`;
- comando de controle de transação em qualquer posição de comando (`BEGIN`, `START`, `COMMIT`,
  `END`, `ROLLBACK`, `ABORT`, `SAVEPOINT`, `RELEASE`, `PREPARE TRANSACTION`), fora de literais,
  identificadores entre aspas, comentários e corpos `$tag$...$tag$`;
- arquivo aplicado alterado, arquivo aplicado ausente do disco ou arquivo novo com nome anterior
  à última migration aplicada.

Defesa em profundidade: antes de gravar o registro, o executor confere que a transação que abriu
continua aberta e é a mesma (mesmo xid). Corpo de função `BEGIN ATOMIC ... END` não é aceito; use
corpo entre `$tag$`.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path
from typing import Any

from psycopg.pq import TransactionStatus
from sqlalchemy import Connection, text

NOME_VALIDO = re.compile(r"\d{12}_[a-z]+_[a-z0-9_]+\.sql")
# Palavras que, no início de um comando, controlam a transação.
CONTROLE_DE_TRANSACAO = frozenset(
    {"begin", "start", "commit", "end", "rollback", "abort", "savepoint", "release"}
)
_CARACTERE_DE_IDENTIFICADOR = re.compile(r"[A-Za-z0-9_$\u0080-\U0010ffff]")
_TAG_DOLAR = re.compile(r"\$(?:[A-Za-z_\u0080-\U0010ffff][A-Za-z0-9_\u0080-\U0010ffff]*)?\$")
_INICIO_DE_COMANDO = re.compile(r"\s*([A-Za-z_]+)(?:\s+([A-Za-z_]+))?")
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
-- O registro fica só de leitura para todos menos o dono: PUBLIC e cada papel com privilégio.
REVOKE INSERT, UPDATE, DELETE, TRUNCATE, REFERENCES, TRIGGER ON core.base_migracoes FROM PUBLIC;
DO $registro$
DECLARE
    papel text;
BEGIN
    -- Privilégios padrão do schema dão DML à aplicação; o registro fica só de leitura para ela.
    FOR papel IN
        SELECT DISTINCT r.rolname
        FROM pg_class c
        CROSS JOIN LATERAL aclexplode(c.relacl) a
        JOIN pg_roles r ON r.oid = a.grantee
        WHERE c.oid = 'core.base_migracoes'::regclass AND a.grantee <> c.relowner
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
    """Migration recusada: formato, controle de transação, ordem, alteração ou conexão errada."""


def _soma(conteudo: str) -> str:
    return hashlib.sha256(conteudo.encode("utf-8")).hexdigest()


def validar_nome(nome: str) -> None:
    """Levanta `MigracaoInvalida` se o nome inteiro não for `AAAAMMDDHHMM_<equipe>_<desc>.sql`."""
    if not NOME_VALIDO.fullmatch(nome):
        raise MigracaoInvalida(f"{nome!r}: use AAAAMMDDHHMM_<equipe>_<descricao>.sql")


def _fim_do_trecho(sql: str, inicio: int, aspa: str, com_escape: bool) -> int:
    """Posição logo depois do literal ou identificador entre aspas que começa em `inicio`."""
    i = inicio + 1
    while i < len(sql):
        if com_escape and sql[i] == "\\":
            i += 2
            continue
        if sql[i] == aspa:
            if sql.startswith(aspa * 2, i):
                i += 2
                continue
            return i + 1
        i += 1
    raise MigracaoInvalida("literal ou identificador entre aspas sem fim")


def _fim_do_comentario(sql: str, inicio: int) -> int:
    """Posição logo depois do comentário de bloco (aninhável) que começa em `inicio`."""
    profundidade, i = 1, inicio + 2
    while profundidade:
        if i >= len(sql):
            raise MigracaoInvalida("comentário de bloco sem fim")
        if sql.startswith("/*", i):
            profundidade, i = profundidade + 1, i + 2
        elif sql.startswith("*/", i):
            profundidade, i = profundidade - 1, i + 2
        else:
            i += 1
    return i


def _sem_literais(sql: str) -> str:
    """Troca comentários, literais, identificadores entre aspas e corpos `$tag$` por espaço.

    O que sobra é só a estrutura de comandos: as palavras fora de texto e os `;` que os separam.
    """
    saida: list[str] = []
    i, n = 0, len(sql)
    while i < n:
        caractere = sql[i]
        anterior = sql[i - 1] if i else ""
        if sql.startswith("--", i):
            fim = sql.find("\n", i)
            i = n if fim < 0 else fim
            saida.append(" ")
        elif sql.startswith("/*", i):
            i = _fim_do_comentario(sql, i)
            saida.append(" ")
        elif caractere == "$" and not _CARACTERE_DE_IDENTIFICADOR.match(anterior):
            tag = _TAG_DOLAR.match(sql, i)
            if tag is None:
                saida.append(caractere)
                i += 1
                continue
            fim = sql.find(tag.group(0), tag.end())
            if fim < 0:
                raise MigracaoInvalida(f"corpo {tag.group(0)} sem fim")
            i = fim + len(tag.group(0))
            saida.append(" ")
        elif caractere in "'\"":
            # E'...' aceita barra invertida como escape; o E não pode ser fim de outra palavra.
            antes_do_e = sql[i - 2] if i >= 2 else ""
            com_escape = (
                caractere == "'"
                and anterior in ("e", "E")
                and not _CARACTERE_DE_IDENTIFICADOR.match(antes_do_e)
            )
            i = _fim_do_trecho(sql, i, caractere, com_escape)
            saida.append(" ")
        else:
            saida.append(caractere)
            i += 1
    return "".join(saida)


def controle_de_transacao(sql: str) -> str | None:
    """Primeiro comando de controle de transação do arquivo, ou `None` se não houver."""
    for comando in _sem_literais(sql).split(";"):
        inicio = _INICIO_DE_COMANDO.match(comando)
        if inicio is None:
            continue
        primeira, segunda = inicio.group(1).lower(), (inicio.group(2) or "").lower()
        if primeira in CONTROLE_DE_TRANSACAO or (primeira, segunda) == ("prepare", "transaction"):
            return " ".join(comando.split()[:2])
    return None


def ler_migracoes(diretorio: Path) -> list[tuple[str, str, str]]:
    """Lê e valida os arquivos sem tocar no banco; devolve (nome, conteúdo, soma) em ordem."""
    lidas = []
    for arquivo in sorted(diretorio.glob("*.sql")):
        validar_nome(arquivo.name)
        conteudo = arquivo.read_text(encoding="utf-8")
        comando = controle_de_transacao(conteudo)
        if comando is not None:
            raise MigracaoInvalida(
                f"{arquivo.name}: {comando!r} é controle de transação, que é do executor"
            )
        lidas.append((arquivo.name, conteudo, _soma(conteudo)))
    return lidas


def pendentes(
    lidas: list[tuple[str, str, str]], aplicadas: dict[str, str]
) -> list[tuple[str, str, str]]:
    """Migrations a aplicar, em ordem; reprova histórico divergente do disco."""
    ausentes = sorted(set(aplicadas) - {nome for nome, _, _ in lidas})
    if ausentes:
        raise MigracaoInvalida(f"aplicadas e ausentes do disco: {', '.join(ausentes)}")
    ultima = max(aplicadas, default="")
    novas = []
    for nome, conteudo, soma in lidas:
        if nome in aplicadas:
            if aplicadas[nome] != soma:
                raise MigracaoInvalida(f"{nome} mudou depois de aplicada")
            continue
        if nome < ultima:
            raise MigracaoInvalida(f"{nome} é anterior à última aplicada ({ultima})")
        novas.append((nome, conteudo, soma))
    return novas


def _driver(conexao: Connection) -> Any:
    return conexao.connection.driver_connection


def _executar(conexao: Connection, sql: str) -> None:
    """Envia o SQL pelo protocolo simples: vários comandos numa única transação implícita."""
    _driver(conexao).execute(sql)


def _exigir_autocommit(conexao: Connection) -> None:
    driver = _driver(conexao)
    if not getattr(driver, "autocommit", False):
        raise MigracaoInvalida("o executor exige conexão em AUTOCOMMIT")
    if driver.info.transaction_status != TransactionStatus.IDLE:
        raise MigracaoInvalida("o executor exige conexão sem transação aberta")


def aplicar_arquivo(conexao: Connection, nome: str, conteudo: str, soma: str) -> None:
    """Aplica um arquivo e grava o registro na mesma transação explícita.

    Se o arquivo encerrou ou trocou a transação do executor, levanta `MigracaoInvalida` sem gravar
    o registro.
    """
    driver = _driver(conexao)
    driver.execute("BEGIN")
    try:
        xid = driver.execute("SELECT pg_current_xact_id()").fetchone()[0]
        driver.execute(conteudo)
        status = driver.info.transaction_status
        if status != TransactionStatus.INTRANS or (
            driver.execute("SELECT pg_current_xact_id()").fetchone()[0] != xid
        ):
            raise MigracaoInvalida(f"{nome} encerrou a transação do executor")
        driver.execute("INSERT INTO core.base_migracoes (nome, soma) VALUES (%s, %s)", (nome, soma))
        driver.execute("COMMIT")
    except BaseException:
        if driver.info.transaction_status in (TransactionStatus.INTRANS, TransactionStatus.INERROR):
            driver.execute("ROLLBACK")
        raise


def aplicar_migracoes(conexao: Connection, diretorio: Path) -> list[str]:
    """Aplica as migrations pendentes de `diretorio`, em ordem de nome; devolve as aplicadas.

    `conexao` deve estar em modo `AUTOCOMMIT`, sem transação aberta, com o papel dono: cada arquivo
    e o seu registro formam uma transação atômica.
    """
    _exigir_autocommit(conexao)
    lidas = ler_migracoes(diretorio)
    conexao.execute(text("SELECT pg_advisory_lock(:k)"), {"k": TRAVA})
    try:
        _executar(conexao, CRIAR_REGISTRO)
        aplicadas = {
            nome: soma
            for nome, soma in conexao.execute(text("SELECT nome, soma FROM core.base_migracoes"))
        }
        novas: list[str] = []
        for nome, conteudo, soma in pendentes(lidas, aplicadas):
            aplicar_arquivo(conexao, nome, conteudo, soma)
            novas.append(nome)
        return novas
    finally:
        conexao.execute(text("SELECT pg_advisory_unlock(:k)"), {"k": TRAVA})
