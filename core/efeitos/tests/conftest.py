"""Fixtures dos testes de `efeitos` (ADR-83, ADR-94).

- `andaime` (sessão): schema `teste_efeitos` com a tabela `estado (tenant_id, agregado_id, versao,
  versao_controle)`, criado pelo administrador. Faz o papel do estado local do dono do agregado
  (o rascunho do kernel, a conversa do envio), que mora numa camada acima e que estes testes não
  podem importar. Não é tabela do core e sai ao fim da sessão.
- `banco`: esvazia as tabelas `core.efeitos_*` e o andaime antes do teste.
- `novo_engine`: engines da aplicação por `criar_engine`, cada um com pool de uma conexão e espera
  curta pelo pool: se a `api` abrir conexão própria por fora da transação recebida, o teste falha
  em segundos em vez de travar.
- `chaves`: chave da conta de `conta-aaaaaaaaaaaaaaaag` e `conta-bbbbbbbbbbbbbbbbr`, com mestra
  sorteada por teste.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from sqlalchemy import Engine, text

from core.efeitos.tests.apoio import ANDAIME, A, B, CofreFicticio, tabelas_de_efeitos


@pytest.fixture(scope="session")
def andaime(engine_app: Engine, engine_admin: Engine, papel_app: str) -> Iterator[str]:
    with engine_admin.connect() as con:
        con.execute(text(f"DROP SCHEMA IF EXISTS {ANDAIME} CASCADE"))
        con.execute(text(f"CREATE SCHEMA {ANDAIME}"))
        con.execute(
            text(
                f"CREATE TABLE {ANDAIME}.estado (tenant_id text NOT NULL, agregado_id uuid NOT "
                "NULL, versao bigint NOT NULL, versao_controle bigint, "
                "PRIMARY KEY (tenant_id, agregado_id))"
            )
        )
        con.execute(text(f'GRANT USAGE ON SCHEMA {ANDAIME} TO "{papel_app}"'))
        con.execute(
            text(f'GRANT SELECT, INSERT, UPDATE, DELETE ON {ANDAIME}.estado TO "{papel_app}"')
        )
    yield ANDAIME
    with engine_admin.connect() as con:
        con.execute(text(f"DROP SCHEMA IF EXISTS {ANDAIME} CASCADE"))


@pytest.fixture
def novo_engine(engine_app: Engine) -> Iterator[Callable[[], Engine]]:
    from core.base.api import criar_engine

    url = engine_app.url.render_as_string(hide_password=False)
    criados: list[Engine] = []

    def fabricar() -> Engine:
        engine = criar_engine(url, pool_size=1, max_overflow=0, pool_timeout=3)
        criados.append(engine)
        return engine

    yield fabricar
    for engine in criados:
        engine.dispose()


@pytest.fixture
def banco(engine_admin: Engine, andaime: str, novo_engine: Callable[[], Engine]) -> Engine:
    """Engine da aplicação (pool de uma conexão) com efeitos e andaime vazios."""
    tabelas = [f'core."{t}"' for t in tabelas_de_efeitos(engine_admin)]
    with engine_admin.connect() as con:
        con.execute(text(f"TRUNCATE {', '.join([*tabelas, f'{andaime}.estado'])} CASCADE"))
    return novo_engine()


@pytest.fixture
def chaves() -> dict[str, Any]:
    from core.base.api import chave_da_conta, criar_chave_da_conta

    cofre = CofreFicticio()
    mestra = os.urandom(32)
    for conta in (A, B):
        criar_chave_da_conta(cofre, mestra, conta)
    return {conta: chave_da_conta(cofre, mestra, conta) for conta in (A, B)}
