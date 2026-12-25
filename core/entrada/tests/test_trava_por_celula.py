"""Trava da quarentena por célula (issue #46, B6).

A trava consultiva que serializa as gravações da quarentena sem conta (backlog e deduplicação)
tinha chave fixa: duas células no mesmo banco se esperavam. Agora a chave vem da pseudo-conta da
célula: duas células não se serializam, a mesma célula sim. A prova usa `lock_timeout`: quem
esperaria pela trava falha em vez de travar o teste.

Dados fictícios: células `celula-0001` e `celula-0002`, ids sintéticos.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from unittest.mock import MagicMock

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import DBAPIError

from contracts.fakes.rotas import DiretorioFalso
from core.entrada import api
from core.entrada.tests.apoio import (
    AutenticadorFalso,
    ChavesSobDemanda,
    CifraFalsa,
    Entregas,
    Relogio,
    SoResolver,
    limites,
    requisicao,
)

ESPERA_DA_TRAVA = "55P03"  # lock_not_available


def _entrada(celula: str) -> api.Entrada:
    return api.Entrada(
        celula=celula,
        diretorio=SoResolver(DiretorioFalso(celula=celula)),
        autenticador=AutenticadorFalso(),
        cifra=CifraFalsa(),
        chaves=ChavesSobDemanda(),
        limites=limites(),
        relogio=Relogio(),
        entregar=Entregas(),
    )


def _preparar(entrada: api.Entrada, id_evento: str) -> Any:
    preparado = entrada.preparar(requisicao(id_evento))
    assert type(preparado) is api.Preparado and preparado.rota is None
    return preparado


def _gravar_com_espera_curta(
    engine: Engine, entrada: api.Entrada, preparado: Any, espera: str
) -> object:
    from core.base.api import transacao

    with transacao(engine, preparado.conta) as tx:
        tx.execute(text(f"SET LOCAL lock_timeout = '{espera}'"))
        return entrada.gravar(tx, preparado)


@pytest.mark.banco
def test_duas_celulas_nao_se_serializam_e_a_mesma_celula_sim(
    banco_ingress: Engine, engine_admin: Engine, novo_engine: Callable[[], Engine]
) -> None:
    from core.base.api import transacao

    primeira, segunda = _entrada("celula-0001"), _entrada("celula-0002")
    assert primeira.conta_da_quarentena != segunda.conta_da_quarentena
    p1 = _preparar(primeira, "e-trava-0001")
    p2 = _preparar(segunda, "e-trava-0002")
    p3 = _preparar(primeira, "e-trava-0003")
    outra_conexao, mais_uma = novo_engine(), novo_engine()

    with transacao(banco_ingress, p1.conta) as tx1:
        # A primeira célula grava e segura a trava dela até o fim da transação.
        assert primeira.gravar(tx1, p1) == api.EmQuarentena()
        # A outra célula grava sem esperar por ela.
        assert _gravar_com_espera_curta(outra_conexao, segunda, p2, "2s") == api.EmQuarentena()
        # A mesma célula espera: com espera curta, desiste com `lock_not_available`.
        with pytest.raises(DBAPIError) as erro:
            _gravar_com_espera_curta(mais_uma, primeira, p3, "200ms")
        assert getattr(erro.value.orig, "sqlstate", None) == ESPERA_DA_TRAVA

    # Liberada a trava (commit da primeira), a gravação da mesma célula entra.
    assert _gravar_com_espera_curta(mais_uma, primeira, p3, "2s") == api.EmQuarentena()
    with engine_admin.connect() as con:
        por_conta = {
            str(conta): int(quantos)
            for conta, quantos in con.execute(
                text("SELECT tenant_id, count(*) FROM core.entrada_quarentena GROUP BY 1")
            )
        }
    assert por_conta == {primeira.conta_da_quarentena: 2, segunda.conta_da_quarentena: 1}


def test_chave_da_trava_e_por_celula_e_cabe_em_32_bits() -> None:
    from core.entrada.infra.repositorio import chave_da_trava

    contas = [api.conta_da_quarentena(f"celula-{n:04d}") for n in range(200)]
    chaves = [chave_da_trava(conta) for conta in contas]
    assert all(-(2**31) <= chave < 2**31 for chave in chaves)
    assert len(set(chaves)) == len(chaves)
    assert chave_da_trava(contas[0]) == chave_da_trava(contas[0])


def test_trava_da_conta_usa_o_inteiro_calculado_na_aplicacao() -> None:
    from core.entrada.infra import repositorio

    tx = MagicMock()
    repositorio.travar_quarentena_da_conta(tx, "conta-ficticia")

    sql, parametros = tx.execute.call_args.args
    assert "hashtext" not in str(sql)
    assert parametros["c"] == repositorio.chave_da_trava("conta-ficticia")
