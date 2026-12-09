"""Sessão de banco por conta: abre a transação e aplica `SET LOCAL app.tenant_id` (ADR-82, ADR-94).

Único lugar do core que confirma ou desfaz transação. Quem chama é o ponto de entrada no
`bootstrap/` (rota, worker, tarefa agendada); a `api` dos módulos recebe a conexão devolvida aqui e
nunca confirma, desfaz nem abre outra. Cada etapa do turno abre a sua transação curta (ADR-89).

O engine sai de `criar_engine`: ao devolver a conexão ao pool, ele desfaz a transação pendente e
roda `RESET ALL` e `RESET ROLE`, para que um `SET` de sessão (sem `LOCAL`) não vaze a conta para a
próxima conexão. `transacao` recusa engine sem essa limpeza.

Não instrumenta: `base` fica abaixo de `observabilidade` (ADR-85).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy import Connection, Engine, create_engine, event, text
from sqlalchemy.engine import URL
from sqlalchemy.engine.interfaces import DBAPIConnection
from sqlalchemy.pool import ConnectionPoolEntry, PoolResetState

from core.base.dominio.cifra import ChaveDaConta, ChaveDeOutraConta
from core.base.dominio.conta import FORMATO_CONTA, SemConta, validar_conta

__all__ = [
    "EXPRESSAO_DA_POLITICA",
    "FORMATO_CONTA",
    "EngineSemLimpeza",
    "SemConta",
    "conta_da_transacao",
    "criar_engine",
    "exigir_chave_da_transacao",
    "transacao",
    "validar_conta",
]

# USING e WITH CHECK de toda política de conta do schema `core`, como o catálogo os devolve.
EXPRESSAO_DA_POLITICA = "(tenant_id = core.base_conta_atual())"


class EngineSemLimpeza(Exception):
    """Engine criado fora de `criar_engine`: um `SET` de sessão poderia vazar no pool."""


def _limpar_sessao(
    dbapi_connection: DBAPIConnection,
    connection_record: ConnectionPoolEntry,
    reset_state: PoolResetState,
) -> None:
    """Desfaz a transação pendente e volta os parâmetros da sessão ao padrão da conexão.

    Se falhar, o pool invalida a conexão em vez de devolvê-la.
    """
    if not reset_state.asyncio_safe:
        return
    dbapi_connection.rollback()
    cursor = dbapi_connection.cursor()
    try:
        cursor.execute("RESET ALL")
        # `RESET ALL` não cobre o papel; a aplicação não deveria trocá-lo, mas não fica herança.
        cursor.execute("RESET ROLE")
    finally:
        cursor.close()
    dbapi_connection.commit()


def criar_engine(url: str | URL, **opcoes: Any) -> Engine:
    """Engine do core com limpeza da sessão a cada devolução ao pool.

    Aceita as opções de `sqlalchemy.create_engine`, menos `pool_reset_on_return` (a limpeza
    substitui o `ROLLBACK` padrão) e `hide_parameters`, fixado em `True`: parâmetros (cifrados,
    índices cegos, ids) não aparecem em log nem na mensagem de `IntegrityError`/`DBAPIError`.
    """
    for fixada in ("pool_reset_on_return", "hide_parameters"):
        if fixada in opcoes:
            raise ValueError(f"{fixada} é fixado por criar_engine")
    engine = create_engine(url, pool_reset_on_return=None, hide_parameters=True, **opcoes)
    event.listen(engine, "reset", _limpar_sessao)
    return engine


@contextmanager
def transacao(engine: Engine, conta: str, *, somente_leitura: bool = False) -> Iterator[Connection]:
    """Abre uma transação curta na conta, confirma ao sair e desfaz se houver exceção.

    `somente_leitura=True` abre a transação como `READ ONLY` (consultas das tools e do contexto,
    ADR-89): qualquer escrita falha no banco.
    """
    conta = validar_conta(conta)
    if not event.contains(engine, "reset", _limpar_sessao):
        raise EngineSemLimpeza("use core.base.api.criar_engine para criar o engine")
    with engine.connect() as conexao, conexao.begin():
        if somente_leitura:
            conexao.execute(text("SET TRANSACTION READ ONLY"))
        # `is_local = true` equivale a `SET LOCAL`: some ao fim da transação, sem vazar no pool.
        conexao.execute(text("SELECT set_config('app.tenant_id', :conta, true)"), {"conta": conta})
        yield conexao


def conta_da_transacao(conexao: Connection) -> str:
    """Conta aplicada na transação corrente; falha no banco se não houver (ADR-94)."""
    valor = conexao.execute(text("SELECT current_setting('app.tenant_id')")).scalar_one()
    return validar_conta(valor)


def exigir_chave_da_transacao(conexao: Connection, chave: ChaveDaConta) -> str:
    """Confere que a chave é da conta da transação e devolve a conta.

    Chamada pela `api` de quem cifra ou indexa antes de tocar nas próprias tabelas: chave de outra
    conta levanta `ChaveDeOutraConta` (só lê `current_setting`, nenhuma tabela é consultada).
    """
    conta = conta_da_transacao(conexao)
    if type(chave) is not ChaveDaConta or chave.conta != conta:
        raise ChaveDeOutraConta("a chave recebida não é da conta da transação")
    return conta
