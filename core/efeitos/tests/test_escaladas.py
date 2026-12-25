"""A decisão sobre a operação escalada: volta à fila uma vez ou nunca mais sai (ADR-131).

Quem pode decidir é de quem chama; aqui a decisão vale só para o que a pessoa viu, uma vez.
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import Engine, text

from core.base.api import transacao
from core.efeitos.api import (
    MOTIVO_DESCARTADA,
    EfeitosTravados,
    EscaladaMudou,
    EstadoDaOperacao,
    MotivoDoAlerta,
    OperacaoEscalada,
    RefAgregado,
    apagar_cargas_vencidas,
    descartar_escalada,
    iniciar_restauracao,
    liberar_efeitos,
    listar_escaladas,
    reenviar_escalada,
    travar_efeitos,
)
from core.efeitos.tests.apoio import (
    ACAO,
    ESPERA,
    INICIO,
    PRAZO,
    A,
    B,
    Cena,
    admitir,
    cena,
    ciclo,
    ciclos,
    concluir,
    contar,
    motivos,
    registrar,
    situacao,
)
from core.efeitos.tests.apoio_restauracao import como_administrador, limites

SEM_SAIDA = ("recusas_esgotadas", "sem_vaga_esgotada", "restauracao_nao_efetivada")
Decisao = Callable[..., None]


def _escalar(
    c: Cena, engine: Engine, chaves: dict[str, Any], conta: str = A, **campos: Any
) -> UUID:
    """A mensagem saiu sem resposta do provedor, e o prazo de reconciliação venceu."""
    registro = registrar(engine, chaves[conta], conta, **campos)
    operacao: UUID = registro.operacao_id
    _vencer(c, engine, operacao, conta)
    return operacao


def _vencer(c: Cena, engine: Engine, operacao: UUID, conta: str = A) -> None:
    c.provedor.roteiro[operacao] = ["timeout_nao_enviado"]
    c.provedor.sempre_indeterminado.add(operacao)
    ciclo(c.despachante, engine, conta)
    c.relogio.avancar(PRAZO + ESPERA)
    ciclo(c.despachante, engine, conta)
    assert situacao(engine, conta, operacao).estado == EstadoDaOperacao.ESCALADA


def _recusar_ate_escalar(c: Cena, engine: Engine, operacao: UUID) -> None:
    """O provedor recusa sem fazer nada, até o sistema desistir."""
    c.provedor.roteiro[operacao] = ["erro_transitorio"] * 20
    ciclos(c.despachante, engine, c.relogio, A, voltas=12)
    atual = situacao(engine, A, operacao)
    assert (atual.estado, atual.motivo) == (EstadoDaOperacao.ESCALADA, "recusas_esgotadas")


def _listar(engine: Engine, conta: str = A, acao: str = ACAO) -> list[OperacaoEscalada]:
    with transacao(engine, conta, somente_leitura=True) as tx:
        return listar_escaladas(tx, acao=acao)


def _decidir(
    decisao: Decisao, engine: Engine, vista: OperacaoEscalada, conta: str = A, acao: str = ACAO
) -> None:
    with transacao(engine, conta) as tx:
        decisao(tx, vista.operacao_id, acao=acao, desde=vista.desde)


@pytest.mark.parametrize("motivo", SEM_SAIDA)
def test_escalou_sabendo_que_nada_saiu(motivo: str) -> None:
    agregado = RefAgregado(tipo="conversa", id=uuid4())
    assert not OperacaoEscalada(uuid4(), agregado, motivo, INICIO, False).pode_ter_saido
    assert OperacaoEscalada(uuid4(), agregado, motivo, INICIO, True).pode_ter_saido


@pytest.mark.parametrize("motivo", [None, "restauracao", "motivo_novo"])
def test_na_duvida_a_mensagem_pode_ter_saido(motivo: str | None) -> None:
    agregado = RefAgregado(tipo="conversa", id=uuid4())
    assert OperacaoEscalada(uuid4(), agregado, motivo, INICIO, False).pode_ter_saido


@pytest.mark.banco
def test_reenviada_sai_uma_vez_com_a_mesma_chave(banco: Engine, chaves: dict[str, Any]) -> None:
    c = cena(chaves)
    operacao = _escalar(c, banco, chaves, destinatario=uuid4())
    (vista,) = _listar(banco)
    assert (vista.operacao_id, vista.pode_ter_saido) == (operacao, True)

    _decidir(reenviar_escalada, banco, vista)
    ciclos(c.despachante, banco, c.relogio, A)

    assert situacao(banco, A, operacao).estado == EstadoDaOperacao.ACEITA
    assert c.provedor.executadas() == [operacao, operacao]  # a que escalou e a reenviada
    assert len(c.provedor.chaves(operacao)) == 1
    assert [len(ids) for ids in c.provedor.efeitos.values()] == [1]
    assert _listar(banco) == []


@pytest.mark.banco
def test_reenviada_que_falha_de_novo_escala_e_alerta_de_novo(
    banco: Engine, chaves: dict[str, Any]
) -> None:
    c = cena(chaves)
    operacao = _escalar(c, banco, chaves)
    (antes,) = _listar(banco)
    _decidir(reenviar_escalada, banco, antes)
    _vencer(c, banco, operacao)

    (depois,) = _listar(banco)
    assert depois.operacao_id == operacao and depois.desde > antes.desde
    assert motivos(c.alertas, operacao).count(MotivoDoAlerta.PRAZO_DE_RECONCILIACAO) == 2


@pytest.mark.banco
def test_reenviada_recomeca_a_contagem_de_recusas(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    c = cena(chaves)
    operacao = registrar(banco, chaves[A], A).operacao_id
    _recusar_ate_escalar(c, banco, operacao)
    (vista,) = _listar(banco)
    assert (vista.motivo, vista.pode_ter_saido) == ("recusas_esgotadas", False)

    _decidir(reenviar_escalada, banco, vista)
    zerada = "SELECT count(*) FROM core.efeitos_operacao WHERE recusas = 0 AND motivo IS NULL"
    assert contar(engine_admin, zerada) == 1
    ciclo(c.despachante, banco, A)  # mais uma recusa não a escala de cara
    assert situacao(banco, A, operacao).estado == EstadoDaOperacao.PENDENTE


@pytest.mark.banco
@pytest.mark.parametrize("com_restore", [False, True])
def test_a_duvida_de_que_saiu_sobrevive_ao_reenvio_recusado(
    banco: Engine, chaves: dict[str, Any], com_restore: bool
) -> None:
    # A primeira pode ter saído. A reenviada foi recusada sem sair, e isso não diz nada sobre ela.
    c = cena(chaves)
    operacao = registrar(banco, chaves[A], A).operacao_id
    if com_restore:
        _recusar_ate_escalar(c, banco, operacao)
        with transacao(banco, A) as tx:
            iniciar_restauracao(tx, agora=c.relogio(), limites=limites())
        with transacao(banco, A) as tx:
            tx.execute(text("DELETE FROM core.efeitos_trava"))
    else:
        _vencer(c, banco, operacao)
    for _ in range(2):
        (vista,) = _listar(banco)
        assert vista.pode_ter_saido
        _decidir(reenviar_escalada, banco, vista)
        _recusar_ate_escalar(c, banco, operacao)
    (vista,) = _listar(banco)
    assert (vista.motivo, vista.pode_ter_saido) == ("recusas_esgotadas", True)


@pytest.mark.banco
def test_reenviada_espera_a_que_ja_esta_em_voo_para_o_mesmo_destinatario(
    banco: Engine, chaves: dict[str, Any]
) -> None:
    c, destino = cena(chaves), uuid4()
    antiga = _escalar(c, banco, chaves, destinatario=destino)
    nova = registrar(banco, chaves[A], A, destinatario=destino).operacao_id
    (em_voo,) = admitir(c.despachante, banco, A)
    assert em_voo.operacao_id == nova
    (vista,) = _listar(banco)
    _decidir(reenviar_escalada, banco, vista)

    assert admitir(cena(chaves, relogio=c.relogio).despachante, banco, A) == []
    concluir(c.despachante, banco, A, em_voo, c.despachante.executar(em_voo))
    ciclos(c.despachante, banco, c.relogio, A, voltas=2)
    assert situacao(banco, A, antiga).estado == EstadoDaOperacao.ACEITA
    assert situacao(banco, A, nova).estado == EstadoDaOperacao.ACEITA


@pytest.mark.banco
def test_descartada_nunca_sai_e_o_texto_dela_passa_a_vencer(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    c = cena(chaves)
    operacao = _escalar(c, banco, chaves)
    (vista,) = _listar(banco)
    _decidir(descartar_escalada, banco, vista)
    ciclos(c.despachante, banco, c.relogio, A)

    atual = situacao(banco, A, operacao)
    assert (atual.estado, atual.motivo) == (EstadoDaOperacao.BLOQUEADA, MOTIVO_DESCARTADA)
    assert c.provedor.executadas() == [operacao]
    como_administrador(
        engine_admin, "UPDATE core.efeitos_operacao SET atualizada_em = '2025-01-01Z'"
    )
    with transacao(banco, A) as tx:
        assert apagar_cargas_vencidas(tx, agora=INICIO, prazo=timedelta(days=90), lote=10) == 1


@pytest.mark.banco
@pytest.mark.parametrize("segunda", [reenviar_escalada, descartar_escalada])
@pytest.mark.parametrize("primeira", [reenviar_escalada, descartar_escalada])
def test_a_decisao_vale_uma_vez(
    banco: Engine, chaves: dict[str, Any], primeira: Decisao, segunda: Decisao
) -> None:
    c = cena(chaves)
    operacao = _escalar(c, banco, chaves)
    (vista,) = _listar(banco)
    _decidir(primeira, banco, vista)
    decidida = situacao(banco, A, operacao)
    with pytest.raises(EscaladaMudou):
        _decidir(segunda, banco, vista)
    assert situacao(banco, A, operacao) == decidida


@pytest.mark.banco
@pytest.mark.parametrize("decisao", [reenviar_escalada, descartar_escalada])
def test_decisao_sobre_a_escalada_anterior_nao_vale_para_a_nova(
    banco: Engine, chaves: dict[str, Any], decisao: Decisao
) -> None:
    c = cena(chaves)
    operacao = _escalar(c, banco, chaves)
    (antiga,) = _listar(banco)
    _decidir(reenviar_escalada, banco, antiga)
    _vencer(c, banco, operacao)
    with pytest.raises(EscaladaMudou):
        _decidir(decisao, banco, antiga)
    assert situacao(banco, A, operacao).estado == EstadoDaOperacao.ESCALADA


@pytest.mark.banco
@pytest.mark.parametrize("decisao", [reenviar_escalada, descartar_escalada])
def test_so_a_escalada_da_conta_e_da_acao_e_decidida(
    banco: Engine, chaves: dict[str, Any], decisao: Decisao
) -> None:
    c = cena(chaves)
    operacao = _escalar(c, banco, chaves)
    (vista,) = _listar(banco)
    pendente = registrar(banco, chaves[A], A).operacao_id
    assert _listar(banco, B) == [] and _listar(banco, A, "estornar") == []
    nunca_escalou = replace(vista, operacao_id=pendente)
    for conta, acao, alvo in (
        (B, ACAO, vista),
        (A, "estornar", vista),
        (A, ACAO, nunca_escalou),
    ):
        with pytest.raises(EscaladaMudou):
            _decidir(decisao, banco, alvo, conta, acao)
    assert situacao(banco, A, operacao).estado == EstadoDaOperacao.ESCALADA
    assert situacao(banco, A, pendente).estado == EstadoDaOperacao.PENDENTE


@pytest.mark.banco
def test_data_sem_fuso_e_recusada(banco: Engine) -> None:
    with transacao(banco, A) as tx, pytest.raises(ValueError, match="fuso"):
        descartar_escalada(tx, uuid4(), acao=ACAO, desde=datetime(2027, 1, 4))


@pytest.mark.banco
def test_conta_travada_nao_reenvia_mas_descarta(banco: Engine, chaves: dict[str, Any]) -> None:
    c = cena(chaves)
    primeira, segunda = _escalar(c, banco, chaves), _escalar(c, banco, chaves)
    uma, outra = _listar(banco)
    assert [uma.operacao_id, outra.operacao_id] == [primeira, segunda]
    with transacao(banco, A) as tx:
        travar_efeitos(tx, "incidente")
    with pytest.raises(EfeitosTravados):
        _decidir(reenviar_escalada, banco, uma)
    _decidir(descartar_escalada, banco, outra)
    with transacao(banco, A) as tx:
        liberar_efeitos(tx)
    _decidir(reenviar_escalada, banco, uma)
    ciclos(c.despachante, banco, c.relogio, A)
    assert situacao(banco, A, primeira).estado == EstadoDaOperacao.ACEITA
    assert situacao(banco, A, segunda).estado == EstadoDaOperacao.BLOQUEADA


@pytest.mark.banco
def test_escalada_pela_restauracao_sai_depois_da_decisao(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any]
) -> None:
    c = cena(chaves)
    operacao = registrar(banco, chaves[A], A).operacao_id
    como_administrador(
        engine_admin,
        "UPDATE core.efeitos_operacao SET estado = 'escalada', da_restauracao = true, "
        "motivo = 'restauracao_nao_efetivada', prazo_de_reconciliacao = now()",
    )
    (vista,) = _listar(banco)
    assert vista.pode_ter_saido is False
    _decidir(reenviar_escalada, banco, vista)
    ciclos(c.despachante, banco, c.relogio, A)
    assert situacao(banco, A, operacao).estado == EstadoDaOperacao.ACEITA
    assert c.provedor.executadas() == [operacao]


@pytest.mark.banco
@pytest.mark.parametrize("motivo", SEM_SAIDA)
def test_depois_de_um_restore_a_escalada_pode_ter_saido(
    banco: Engine, engine_admin: Engine, chaves: dict[str, Any], motivo: str
) -> None:
    # O banco voltou para antes de o gerente reenviar: a mensagem pode ter saído nesse intervalo.
    registrar(banco, chaves[A], A)
    como_administrador(
        engine_admin,
        "UPDATE core.efeitos_operacao SET estado = 'escalada', motivo = :m, "
        "prazo_de_reconciliacao = now()",
        m=motivo,
    )
    (antes,) = _listar(banco)
    with transacao(banco, A) as tx:
        assert iniciar_restauracao(tx, agora=INICIO, limites=limites()) == 0
    (depois,) = _listar(banco)
    assert (antes.pode_ter_saido, depois.pode_ter_saido) == (False, True)
    assert depois.motivo == motivo
    with pytest.raises(EscaladaMudou):
        _decidir(descartar_escalada, banco, antes)
    _decidir(descartar_escalada, banco, depois)


def _enquanto_aberta(
    outro: Engine, abrir: Callable[[Any], None], decisao: Decisao, vista: OperacaoEscalada
) -> Callable[[Engine], list[BaseException]]:
    """Faz `abrir` numa transação de `outro` e, antes do commit dela, pede a decisão pelo engine
    recebido: a decisão precisa esperar e ver o que a outra confirmou."""

    def rodar(engine: Engine) -> list[BaseException]:
        erros: list[BaseException] = []

        def decidir() -> None:
            try:
                _decidir(decisao, engine, vista)
            except BaseException as erro:
                erros.append(erro)

        with transacao(outro, A) as tx:
            abrir(tx)
            fio = threading.Thread(target=decidir)
            fio.start()
            fio.join(timeout=1)
            assert fio.is_alive(), "a decisão não esperou a outra transação"
        fio.join(timeout=10)
        assert not fio.is_alive()
        return erros

    return rodar


@pytest.mark.banco
def test_duas_decisoes_ao_mesmo_tempo_so_uma_vale(
    banco: Engine, novo_engine: Callable[[], Engine], chaves: dict[str, Any]
) -> None:
    c = cena(chaves)
    operacao = _escalar(c, banco, chaves)
    (vista,) = _listar(banco)

    def descartar(tx: Any) -> None:
        descartar_escalada(tx, vista.operacao_id, acao=ACAO, desde=vista.desde)

    (erro,) = _enquanto_aberta(novo_engine(), descartar, reenviar_escalada, vista)(banco)
    assert isinstance(erro, EscaladaMudou)
    assert situacao(banco, A, operacao).estado == EstadoDaOperacao.BLOQUEADA


@pytest.mark.banco
def test_reenvio_no_meio_do_inicio_da_restauracao_espera_e_recusa(
    banco: Engine, novo_engine: Callable[[], Engine], chaves: dict[str, Any]
) -> None:
    # Se passasse, a mensagem voltaria à fila sem a restauração a ver e sairia na liberação.
    c = cena(chaves)
    operacao = _escalar(c, banco, chaves)
    (vista,) = _listar(banco)

    def restaurar(tx: Any) -> None:
        iniciar_restauracao(tx, agora=INICIO, limites=limites())

    (erro,) = _enquanto_aberta(novo_engine(), restaurar, reenviar_escalada, vista)(banco)
    assert isinstance(erro, EfeitosTravados)
    assert situacao(banco, A, operacao).estado == EstadoDaOperacao.ESCALADA
