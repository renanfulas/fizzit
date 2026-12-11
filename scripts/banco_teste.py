"""Banco de teste isolado por execução, para várias suítes rodarem no mesmo Postgres (ADR-83).

As fixtures `banco` apagam e recriam os schemas `core`, `controle` e `fizzit_prova`. O código e as
migrations fixam o nome `core` (políticas, funções, `core.base_migracoes`), então um schema por
execução não basta: cada execução (e cada worker do `pytest-xdist`) ganha um **banco próprio**,
criado do `template0` e removido no fim, mesmo com falha.

Nome: `<banco configurado>_iso_<sufixo>_test` (ex.: `fizzit_test_iso_p4120a7f3_gw1_test`). O sufixo
vem de `FIZZIT_TEST_ISOLAMENTO` ou, sem ela, do PID com quatro caracteres aleatórios; o worker do
xdist (`gw0`, `gw1`...) é acrescentado. O banco configurado em `FIZZIT_TEST_*_DATABASE_URL` só
serve de porta de entrada do administrador e da trava; seus schemas nunca são tocados.

Papéis são globais no servidor. São criados uma vez, sob trava consultiva no banco configurado, com
`duplicate_object` tolerado e sem `ALTER` quando os atributos já estão certos: duas execuções
simultâneas não se atropelam e quem já usa o papel não é derrubado.

Cada execução segura uma conexão de guarda aberta no próprio banco. Por isso a varredura de órfãos
(`python scripts/banco_teste.py --varrer`) usa `DROP DATABASE` sem `FORCE`: o Postgres recusa
apagar banco em uso, e só sobra para ela banco de execução que morreu sem limpar.
"""

from __future__ import annotations

import argparse
import contextlib
import os
import re
import secrets
import sys
from dataclasses import dataclass, field

import psycopg
from psycopg import errors, sql
from sqlalchemy.engine import make_url

VARIAVEL_APP = "FIZZIT_TEST_DATABASE_URL"
VARIAVEL_ADMIN = "FIZZIT_TEST_ADMIN_DATABASE_URL"
VARIAVEL_ISOLAMENTO = "FIZZIT_TEST_ISOLAMENTO"
MARCA = "_iso_"
# Chave da trava consultiva que serializa papéis, criação e varredura (texto "FIZZ" em hexa).
TRAVA = 0x46495A5A
LIMITE_NOME = 63
_SUFIXO = re.compile(r"^[a-z0-9_]{1,24}$")

# Papéis globais das fixtures: donos de objetos sem login e os dois papéis de aplicação (o do core
# vem da URL da aplicação; o do controle usa a mesma senha, ADR-81).
PAPEIS_SEM_LOGIN = ("fizzit_owner", "fizzit_controle_dono", "fizzit_prova_dono")
PAPEL_CONTROLE = "fizzit_controle"


class ConfiguracaoInvalida(ValueError):
    """URL ausente, banco sem `_test` ou nome isolado inválido."""


class BancoEmUso(RuntimeError):
    """O banco isolado pedido tem conexão aberta: é de outra execução viva."""


def _em_uso(conexao: psycopg.Connection, nome: str) -> bool:
    """Há conexão no banco? Olhar antes do DROP evita a espera de 5 s do Postgres por banco."""
    linha = conexao.execute(
        "SELECT count(*) FROM pg_stat_activity WHERE datname = %s", (nome,)
    ).fetchone()
    return bool(linha and linha[0])


def banco_da_url(url: str) -> str:
    return make_url(url).database or ""


def trocar_banco(url: str, banco: str) -> str:
    return make_url(url).set(database=banco).render_as_string(hide_password=False)


def para_psycopg(url: str) -> str:
    """URL aceita pelo psycopg (sem o sufixo de driver do SQLAlchemy)."""
    return make_url(url).set(drivername="postgresql").render_as_string(hide_password=False)


def validar_urls(app_url: str, admin_url: str) -> str:
    """Confere que as duas URLs apontam para o mesmo banco `_test`; devolve o nome dele."""
    app, admin = make_url(app_url), make_url(admin_url)
    for nome, url in ((VARIAVEL_APP, app), (VARIAVEL_ADMIN, admin)):
        if not (url.database or "").endswith("_test"):
            raise ConfiguracaoInvalida(
                f"{nome} aponta para um banco que não termina em _test: provisionamento recusado"
            )
    if (app.host, app.port, app.database) != (admin.host, admin.port, admin.database):
        raise ConfiguracaoInvalida(
            f"{VARIAVEL_APP} e {VARIAVEL_ADMIN} apontam para bancos diferentes"
        )
    return str(admin.database)


def sufixo_da_execucao(worker: str | None = None, base: str | None = None) -> str:
    """Sufixo único da execução: `FIZZIT_TEST_ISOLAMENTO` ou PID+aleatório, mais o worker."""
    escolhido = base if base is not None else os.environ.get(VARIAVEL_ISOLAMENTO, "")
    if not escolhido:
        escolhido = f"p{os.getpid()}{secrets.token_hex(2)}"
    partes = [escolhido.lower()]
    if worker:
        partes.append(worker.lower())
    sufixo = "_".join(partes)
    if not _SUFIXO.match(sufixo):
        raise ConfiguracaoInvalida(
            f"{VARIAVEL_ISOLAMENTO} aceita só [a-z0-9_], até 24 caracteres com o worker"
        )
    return sufixo


def nome_isolado(banco_base: str, sufixo: str) -> str:
    nome = f"{banco_base}{MARCA}{sufixo}_test"
    if len(nome) > LIMITE_NOME:
        raise ConfiguracaoInvalida(f"nome de banco isolado passa de {LIMITE_NOME} caracteres")
    return nome


def _padrao_orfaos(banco_base: str) -> str:
    """Padrão `LIKE` dos bancos isolados derivados de `banco_base` (`_` escapado)."""
    return (banco_base + MARCA).replace("_", r"\_") + "%" + r"\_test"


def _travar(conexao: psycopg.Connection) -> None:
    conexao.execute("SELECT pg_advisory_lock(%s)", (TRAVA,))


def _destravar(conexao: psycopg.Connection) -> None:
    conexao.execute("SELECT pg_advisory_unlock(%s)", (TRAVA,))


def _atributos(conexao: psycopg.Connection, nome: str) -> tuple[bool, ...] | None:
    linha = conexao.execute(
        "SELECT rolsuper, rolbypassrls, rolcreatedb, rolcreaterole FROM pg_roles "
        "WHERE rolname = %s",
        (nome,),
    ).fetchone()
    return None if linha is None else tuple(bool(v) for v in linha)


def _garantir_papel(conexao: psycopg.Connection, nome: str, senha: str | None) -> None:
    """Cria o papel se faltar e tira privilégios a mais; não escreve quando já está certo."""
    linha = _atributos(conexao, nome)
    if linha is None:
        opcoes = (
            sql.SQL("NOLOGIN")
            if senha is None
            else sql.SQL("LOGIN PASSWORD {}").format(sql.Literal(senha))
        )
        # Outra execução sem a trava (versão antiga das fixtures) pode ter criado primeiro.
        with contextlib.suppress(errors.DuplicateObject):
            conexao.execute(sql.SQL("CREATE ROLE {} {}").format(sql.Identifier(nome), opcoes))
        linha = _atributos(conexao, nome)
    if linha is None or any(linha):
        conexao.execute(
            sql.SQL("ALTER ROLE {} NOSUPERUSER NOBYPASSRLS NOCREATEDB NOCREATEROLE").format(
                sql.Identifier(nome)
            )
        )


def provisionar_papeis(conexao: psycopg.Connection, app_url: str) -> None:
    """Cria os papéis do teste uma vez no servidor; chamar com a trava consultiva tomada."""
    app = make_url(app_url)
    senha = app.password if isinstance(app.password, str) else ""
    for nome in PAPEIS_SEM_LOGIN:
        _garantir_papel(conexao, nome, None)
    for nome in (str(app.username), PAPEL_CONTROLE):
        _garantir_papel(conexao, nome, senha)
    for dono in PAPEIS_SEM_LOGIN:
        membro = conexao.execute(
            "SELECT pg_has_role(current_user, %s, 'MEMBER')", (dono,)
        ).fetchone()
        if not (membro and membro[0]):
            conexao.execute(sql.SQL("GRANT {} TO CURRENT_USER").format(sql.Identifier(dono)))


@dataclass
class BancoIsolado:
    """Banco próprio de uma execução; `remover()` é idempotente."""

    nome: str
    app_url: str
    admin_url: str
    _admin_base: str
    _guarda: psycopg.Connection | None = field(default=None, repr=False)

    @classmethod
    def criar(cls, app_url: str, admin_url: str, sufixo: str) -> BancoIsolado:
        base = validar_urls(app_url, admin_url)
        nome = nome_isolado(base, sufixo)
        banco = cls(
            nome=nome,
            app_url=trocar_banco(app_url, nome),
            admin_url=trocar_banco(admin_url, nome),
            _admin_base=admin_url,
        )
        with psycopg.connect(para_psycopg(admin_url), autocommit=True, connect_timeout=5) as admin:
            _travar(admin)
            try:
                provisionar_papeis(admin, app_url)
                # Sobra de execução anterior com o mesmo FIZZIT_TEST_ISOLAMENTO: sem FORCE, um
                # banco em uso por outra execução viva faz o CREATE falhar em vez de derrubá-la.
                if _em_uso(admin, nome):
                    raise BancoEmUso(nome)
                admin.execute(sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(nome)))
                admin.execute(
                    sql.SQL("CREATE DATABASE {} TEMPLATE template0 ENCODING 'UTF8'").format(
                        sql.Identifier(nome)
                    )
                )
                try:
                    banco._guarda = psycopg.connect(
                        para_psycopg(banco.admin_url), autocommit=True, connect_timeout=5
                    )
                except BaseException:
                    admin.execute(
                        sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(
                            sql.Identifier(nome)
                        )
                    )
                    raise
            finally:
                _destravar(admin)
        return banco

    def remover(self) -> None:
        if self._guarda is not None:
            self._guarda.close()
            self._guarda = None
        with psycopg.connect(para_psycopg(self._admin_base), autocommit=True) as admin:
            # FORCE só no próprio banco: derruba conexões que a execução esqueceu no pool.
            admin.execute(
                sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(self.nome))
            )


def listar_isolados(admin_url: str) -> list[str]:
    with psycopg.connect(para_psycopg(admin_url), autocommit=True, connect_timeout=5) as admin:
        return _nomes(admin, banco_da_url(admin_url))


def varrer_orfaos(admin_url: str) -> tuple[list[str], list[str]]:
    """Apaga bancos isolados sem conexão; devolve (apagados, em uso)."""
    base = banco_da_url(admin_url)
    if not base.endswith("_test"):
        raise ConfiguracaoInvalida(f"{VARIAVEL_ADMIN} não termina em _test: varredura recusada")
    apagados: list[str] = []
    em_uso: list[str] = []
    with psycopg.connect(para_psycopg(admin_url), autocommit=True, connect_timeout=5) as admin:
        _travar(admin)
        try:
            for nome in _nomes(admin, base):
                if _em_uso(admin, nome):
                    em_uso.append(nome)
                    continue
                try:
                    # IF EXISTS: a execução dona pode apagar o próprio banco (sem a trava) entre a
                    # listagem e o DROP.
                    admin.execute(
                        sql.SQL("DROP DATABASE IF EXISTS {}").format(sql.Identifier(nome))
                    )
                    apagados.append(nome)
                except errors.ObjectInUse:
                    em_uso.append(nome)
        finally:
            _destravar(admin)
    return apagados, em_uso


def _nomes(admin: psycopg.Connection, base: str) -> list[str]:
    return [
        str(linha[0])
        for linha in admin.execute(
            "SELECT datname FROM pg_database WHERE datname LIKE %s ORDER BY 1",
            (_padrao_orfaos(base),),
        ).fetchall()
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    grupo = parser.add_mutually_exclusive_group(required=True)
    grupo.add_argument("--listar", action="store_true", help="lista os bancos isolados")
    grupo.add_argument(
        "--varrer", action="store_true", help="apaga bancos isolados sem execução viva"
    )
    args = parser.parse_args(argv)
    admin_url = os.environ.get(VARIAVEL_ADMIN, "")
    if not admin_url:
        print(f"{VARIAVEL_ADMIN} ausente", file=sys.stderr)
        return 2
    if args.listar:
        for nome in listar_isolados(admin_url):
            print(nome)
        return 0
    apagados, em_uso = varrer_orfaos(admin_url)
    for nome in apagados:
        print(f"apagado: {nome}")
    for nome in em_uso:
        print(f"em uso, mantido: {nome}")
    print(f"{len(apagados)} apagado(s), {len(em_uso)} em uso")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
