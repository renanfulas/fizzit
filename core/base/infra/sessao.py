"""Sessão de banco por conta: abre a transação e aplica `SET LOCAL app.tenant_id` (ADR-82, ADR-94).

Único lugar do core que confirma ou desfaz transação. Quem chama é o ponto de entrada no
`bootstrap/` (rota, worker, tarefa agendada); a `api` dos módulos recebe a conexão devolvida aqui e
nunca confirma, desfaz nem abre outra. Cada etapa do turno abre a sua transação curta (ADR-89).

Não instrumenta: `base` fica abaixo de `observabilidade` (ADR-85).
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

from sqlalchemy import Connection, Engine, text


class SemConta(Exception):
    """Sessão pedida sem conta: levantada antes de tocar no banco (ADR-18)."""


def validar_conta(conta: object) -> str:
    """Devolve a conta se for texto não vazio, sem espaço nas bordas; senão levanta `SemConta`."""
    if not isinstance(conta, str) or not conta.strip():
        raise SemConta("transação pedida sem conta (app.tenant_id)")
    if conta != conta.strip():
        raise SemConta("conta com espaço nas bordas")
    return conta


@contextmanager
def transacao(engine: Engine, conta: str, *, somente_leitura: bool = False) -> Iterator[Connection]:
    """Abre uma transação curta na conta, confirma ao sair e desfaz se houver exceção.

    `somente_leitura=True` abre a transação como `READ ONLY` (consultas das tools e do contexto,
    ADR-89): qualquer escrita falha no banco.
    """
    conta = validar_conta(conta)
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
