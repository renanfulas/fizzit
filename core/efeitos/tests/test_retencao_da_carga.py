"""O texto enviado ao cliente sai depois do prazo, e a operação fica (issue #230; ADR-130).

A linha é o que impede repetir o efeito; a carga é só o dado pessoal dela. Operação que ainda pode
ser enviada, lida ou decidida por uma pessoa conserva a carga, e o banco recusa o contrário.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

from core.base.api import transacao
from core.efeitos.api import (
    ConflitoDeOrigem,
    EstadoDaOperacao,
    apagar_cargas_vencidas,
    ha_carga_vencida,
    registrar_operacao,
)
from core.efeitos.tests.apoio import A, B, cena, ciclos, pedido, registrar, situacao

PRAZO = timedelta(days=90)
ANTIGA = datetime(2025, 1, 1, tzinfo=UTC)
AGORA = ANTIGA + PRAZO + timedelta(seconds=1)
TERMINADAS = {EstadoDaOperacao.ACEITA, EstadoDaOperacao.FALHOU, EstadoDaOperacao.BLOQUEADA}


def _levar(admin: Engine, operacao: UUID, estado: EstadoDaOperacao, em: datetime = ANTIGA) -> None:
    """Põe a operação no estado, com a última mudança em `em`."""
    with admin.connect() as con:
        con.execute(
            text(
                "UPDATE core.efeitos_operacao SET estado = CAST(:e AS text), atualizada_em = :em, "
                "tentativa_id = CASE WHEN CAST(:e AS text) = 'em_voo' THEN gen_random_uuid() END, "
                "tentativa_modo = CASE WHEN CAST(:e AS text) = 'em_voo' THEN 'enviar' END, "
                "em_voo_ate = CASE WHEN CAST(:e AS text) = 'em_voo' THEN now() END, "
                "prazo_de_reconciliacao = CASE WHEN CAST(:e AS text) IN "
                "('desconhecida', 'escalada') THEN now() END WHERE id = :i"
            ),
            {"e": estado.value, "em": em, "i": operacao},
        )


def _sem_carga(admin: Engine) -> set[UUID]:
    with admin.connect() as con:
        achadas = con.execute(
            text("SELECT id FROM core.efeitos_operacao WHERE carga_cifrada IS NULL")
        )
        return set(achadas.scalars())


def _apagar(engine: Engine, conta: str = A, *, agora: datetime = AGORA, lote: int = 50) -> int:
    with transacao(engine, conta) as tx:
        return apagar_cargas_vencidas(tx, agora=agora, prazo=PRAZO, lote=lote)


def _ha_vencida(engine: Engine, antes: datetime) -> bool:
    with transacao(engine, A, somente_leitura=True) as tx:
        return ha_carga_vencida(tx, antes=antes)


@pytest.mark.banco
def test_so_a_operacao_terminada_perde_a_carga_e_a_linha_fica_igual(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    por_estado = {}
    for estado in EstadoDaOperacao:
        por_estado[estado] = registrar(banco, chaves[A], A, uso=(("mensagens", 1),)).operacao_id
        _levar(engine_admin, por_estado[estado], estado)
    acompanhada, alheia = registrar(banco, chaves[A], A), registrar(banco, chaves[B], B)
    for registro in (acompanhada, alheia):
        _levar(engine_admin, registro.operacao_id, EstadoDaOperacao.ACEITA)
    with engine_admin.connect() as con:
        con.execute(
            text(
                "UPDATE core.efeitos_operacao SET status_proxima_em = now(), "
                "status_vence_em = now() WHERE id = :i"
            ),
            {"i": acompanhada.operacao_id},
        )
    antes = {i: situacao(banco, A, i) for i in por_estado.values()}

    assert _apagar(banco) == len(TERMINADAS)

    assert _sem_carga(engine_admin) == {por_estado[estado] for estado in TERMINADAS}
    assert {i: situacao(banco, A, i) for i in por_estado.values()} == antes
    assert not _ha_vencida(banco, AGORA)


@pytest.mark.banco
def test_apaga_em_lotes_da_mais_antiga_e_so_depois_do_prazo(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    velhas = [registrar(banco, chaves[A], A).operacao_id for _ in range(3)]
    for dia, operacao in enumerate(velhas):
        _levar(engine_admin, operacao, EstadoDaOperacao.ACEITA, ANTIGA + timedelta(days=dia))
    recente = registrar(banco, chaves[A], A).operacao_id
    _levar(engine_admin, recente, EstadoDaOperacao.ACEITA, datetime.now(UTC))

    assert _apagar(banco, agora=ANTIGA + PRAZO) == 0
    assert not _ha_vencida(banco, ANTIGA) and _ha_vencida(banco, ANTIGA + timedelta(seconds=1))
    depois = ANTIGA + PRAZO + timedelta(days=10)
    assert _apagar(banco, agora=depois, lote=2) == 2
    assert _sem_carga(engine_admin) == set(velhas[:2])
    assert _apagar(banco, agora=depois, lote=2) == 1
    # Relógio do processo um ano adiantado: o do banco segura o que acabou de sair.
    assert _apagar(banco, agora=datetime.now(UTC) + timedelta(days=365)) == 0
    assert _sem_carga(engine_admin) == set(velhas)


@pytest.mark.banco
def test_operacao_travada_por_outra_transacao_e_pulada_e_sai_depois(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    travada, livre = (registrar(banco, chaves[A], A).operacao_id for _ in range(2))
    for operacao in (travada, livre):
        _levar(engine_admin, operacao, EstadoDaOperacao.ACEITA)
    outra = engine_admin.execution_options(isolation_level="READ COMMITTED")
    with outra.begin() as con:
        con.execute(
            text("SELECT 1 FROM core.efeitos_operacao WHERE id = :i FOR UPDATE"), {"i": travada}
        )
        assert _apagar(banco) == 1
        assert _sem_carga(engine_admin) == {livre}
    assert _apagar(banco) == 1
    assert _sem_carga(engine_admin) == {travada, livre}


@pytest.mark.banco
def test_sem_a_carga_o_mesmo_pedido_nao_vira_outro_envio(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    c = cena(chaves)
    agregado, destinatario = uuid4(), uuid4()
    campos: dict[str, Any] = {
        "origem": "conversas:resposta:0001",
        "agregado": agregado,
        "destinatario": destinatario,
    }
    feita = registrar(banco, chaves[A], A, **campos)
    ciclos(c.despachante, banco, c.relogio, A, voltas=2)
    _levar(engine_admin, feita.operacao_id, EstadoDaOperacao.ACEITA)
    assert _apagar(banco) == 1

    repetida = registrar(banco, chaves[A], A, **campos)
    assert (repetida.operacao_id, repetida.nova) == (feita.operacao_id, False)
    assert repetida.estado is EstadoDaOperacao.ACEITA
    with pytest.raises(ConflitoDeOrigem), transacao(banco, A) as tx:
        registrar_operacao(tx, chaves[A], pedido(**campos, versao=2))
    ciclos(c.despachante, banco, c.relogio, A, voltas=2)
    assert c.provedor.tipos(feita.operacao_id) == ["executar"]


@pytest.mark.banco
def test_o_banco_recusa_operacao_em_aberto_sem_carga(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    aberta = registrar(banco, chaves[A], A).operacao_id
    apagada = registrar(banco, chaves[A], A).operacao_id
    _levar(engine_admin, apagada, EstadoDaOperacao.ACEITA)
    assert _apagar(banco) == 1
    for operacao, mudanca in (
        (aberta, "carga_cifrada = NULL"),
        (apagada, "estado = 'pendente'"),
        (apagada, "status_proxima_em = now(), status_vence_em = now()"),
    ):
        recusa = pytest.raises(IntegrityError, match="efeitos_operacao_sem_carga_ck")
        with recusa, transacao(banco, A) as tx:
            tx.execute(
                text(f"UPDATE core.efeitos_operacao SET {mudanca} WHERE id = :i"), {"i": operacao}
            )


@pytest.mark.banco
@pytest.mark.parametrize("ha_outra", [True, False])
def test_a_prova_da_chave_pula_a_carga_apagada(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any], ha_outra: bool
) -> None:
    """Carga que não abre só é defeito da linha se a chave abre outra; a apagada não prova nada."""
    c = cena(chaves)
    if ha_outra:
        registrar(banco, chaves[A], A)
        ciclos(c.despachante, banco, c.relogio, A, voltas=1)
    estragada = registrar(banco, chaves[A], A).operacao_id
    apagada = registrar(banco, chaves[A], A).operacao_id  # a mais nova, que a prova olharia antes
    _levar(engine_admin, apagada, EstadoDaOperacao.ACEITA)
    assert _apagar(banco) == 1
    with engine_admin.connect() as con:
        con.execute(
            text("UPDATE core.efeitos_operacao SET carga_cifrada = :x WHERE id = :i"),
            {"x": b"\x01" + bytes(40), "i": estragada},
        )

    ciclos(c.despachante, banco, c.relogio, A, voltas=1)

    lida = situacao(banco, A, estragada)
    alertas = [str(alerta.motivo) for alerta in c.alertas]
    if ha_outra:
        assert (lida.estado, lida.motivo) == (EstadoDaOperacao.FALHOU, "carga_ilegivel")
        assert alertas == ["recusado"]
    else:
        assert (lida.estado, lida.motivo) == (EstadoDaOperacao.PENDENTE, None)
        assert alertas == ["chave_indisponivel"]


@pytest.mark.parametrize(
    "troca",
    [{"lote": 0}, {"lote": True}, {"prazo": timedelta(hours=23)}, {"agora": datetime(2027, 1, 1)}],
    ids=["lote-zero", "lote-bool", "prazo-curto", "sem-fuso"],
)
def test_limites_fora_do_contrato_sao_recusados_antes_do_banco(troca: dict[str, Any]) -> None:
    validos: dict[str, Any] = {"agora": AGORA, "prazo": PRAZO, "lote": 1}
    sem_banco: Any = None
    with pytest.raises(ValueError):
        apagar_cargas_vencidas(sem_banco, **(validos | troca))
