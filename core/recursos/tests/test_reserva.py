"""Aceite da C2.3: última unidade, cobrança aberta segura a reserva e contas isoladas."""

from __future__ import annotations

import threading
import uuid
from collections.abc import Callable
from dataclasses import replace
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import Engine, text
from sqlalchemy.exc import IntegrityError

from contracts.conta import ContaDivergente
from contracts.fakes.conta import id_de_conta_ficticio
from contracts.pedido import ItemPedido, PedidoRef
from core.base.api import transacao
from core.recursos import api
from core.recursos.api import DesfechoDaCobranca, MotivoDaLiberacao, MotivoDaRecusa
from core.recursos.infra import repositorio
from core.recursos.tests.apoio import (
    AGORA,
    AUTOR,
    DEPOIS,
    PRAZO,
    TABELAS,
    A,
    B,
    Cena,
    nova_cena,
    nova_loja,
    outro_engine,
    um,
)

pytestmark = pytest.mark.banco

M = MotivoDaRecusa


def _negada(resposta: object, motivo: MotivoDaRecusa, *itens: str) -> None:
    assert resposta == api.ReservaNegada(motivo, itens)


def _em_seguida(
    cena: Cena, primeira: Callable[[Any], object], segunda: Callable[[Any], object]
) -> tuple[object, object]:
    """Roda `segunda` em outra conexão com `primeira` ainda sem confirmar; ela precisa esperar."""
    rival = outro_engine(cena.engine)
    respostas: list[object] = []

    def concorrer() -> None:
        try:
            with transacao(rival, cena.conta) as tx:
                respostas.append(segunda(tx))
        except Exception as erro:
            respostas.append(erro)

    fio = threading.Thread(target=concorrer)
    try:
        with transacao(cena.engine, cena.conta) as tx:
            resposta = primeira(tx)
            fio.start()
            fio.join(timeout=0.5)
            assert respostas == [], "a segunda transação não esperou a primeira"
        fio.join(timeout=10)
    finally:
        rival.dispose()
    return resposta, respostas[0]


# --- Aceite 1: duas transações pela última unidade, uma vence ------------------------------------


@pytest.mark.parametrize("primeira_confirma", [True, False], ids=["confirma", "desfaz"])
def test_duas_transacoes_pela_ultima_unidade(engine_app: Engine, primeira_confirma: bool) -> None:
    cena = nova_cena(engine_app)
    cena.quantidade("P", 1)
    rival = outro_engine(engine_app)
    um_pedido, outro = cena.pedido(), cena.pedido()
    respostas: list[object] = []
    fio = threading.Thread(
        target=lambda: respostas.append(replace(cena, engine=rival).reservar(outro, um()))
    )
    try:
        try:
            with transacao(engine_app, A) as tx:
                feita = api.reservar(
                    tx, cena.loja, um_pedido, 1, um(), expira_em=PRAZO, agora=AGORA
                )
                assert isinstance(feita, api.ReservaAplicada)
                fio.start()
                fio.join(timeout=0.5)
                assert respostas == [], "a segunda reserva não esperou a primeira"
                if not primeira_confirma:
                    raise RuntimeError("falha de quem chamou")
        except RuntimeError:
            assert not primeira_confirma
        fio.join(timeout=10)
    finally:
        rival.dispose()
    if primeira_confirma:
        assert respostas == [api.ReservaNegada(M.INDISPONIVEL, ("P",))]
    else:
        assert isinstance(respostas[0], api.ReservaAplicada)
    assert cena.recurso("P").reservado == 1


def test_muitas_transacoes_ao_mesmo_tempo_nunca_passam_do_saldo(engine_app: Engine) -> None:
    cena = nova_cena(engine_app)
    cena.quantidade("P", 3)
    cena.quantidade("G", 3)
    engines = [outro_engine(engine_app) for _ in range(8)]
    respostas: list[object] = []
    largada = threading.Barrier(len(engines))

    def concorrer(engine: Engine, itens: list[ItemPedido]) -> None:
        largada.wait(timeout=10)
        respostas.append(replace(cena, engine=engine).reservar(cena.pedido(), itens))

    # Metade pede na ordem inversa: a trava em ordem fixa evita o impasse.
    fios = [
        threading.Thread(target=concorrer, args=(e, [*um("P"), *um("G")][:: 1 if n % 2 else -1]))
        for n, e in enumerate(engines)
    ]
    try:
        for fio in fios:
            fio.start()
        for fio in fios:
            fio.join(timeout=20)
    finally:
        for engine in engines:
            engine.dispose()
    assert len(respostas) == 8
    assert sum(isinstance(r, api.ReservaAplicada) for r in respostas) == 3
    assert (cena.recurso("P").reservado, cena.recurso("G").reservado) == (3, 3)


def test_trava_segue_a_mesma_ordem_ao_reservar_e_ao_liberar(engine_app: Engine) -> None:
    cena = nova_cena(engine_app, locais=2)
    itens = ["a", "B", "_c", "10", "9"]  # a ordem do idioma e a dos bytes divergem aqui
    for local in (0, 1):
        for item in itens:
            cena.quantidade(item, 1, local=local)
    with transacao(engine_app, A) as tx:
        travados = repositorio.travar_recursos(tx, A, cena.locais, itens)
    ordem = [(r.local, r.item) for r in travados]
    assert len(ordem) == 10 and ordem == sorted(ordem)


def test_local_compartilhado_por_duas_lojas_vende_a_ultima_uma_vez(engine_app: Engine) -> None:
    cena = nova_cena(engine_app)
    cena.quantidade("P", 1)
    with transacao(engine_app, A) as tx:
        vizinha = replace(cena, loja=nova_loja(tx, A, cena.locais))
    cena.reservado(um())
    _negada(vizinha.reservar(cena.pedido(), um()), M.INDISPONIVEL, "P")


def test_um_item_em_falta_nao_reserva_nenhum(engine_app: Engine) -> None:
    cena = nova_cena(engine_app)
    cena.quantidade("P", 5)
    cena.quantidade("G", 1)
    pedido = cena.pedido()
    itens = [*um("X"), *um("P"), *um("G", 2)]
    _negada(cena.reservar(pedido, itens), M.INDISPONIVEL, "X", "G")
    assert (cena.recurso("P").reservado, cena.recurso("G").reservado) == (0, 0)
    with transacao(engine_app, A) as tx:
        assert api.ler_reserva(tx, pedido, 1) is None


# --- Aceite 2: vencimento não libera recurso com cobrança ainda aberta ---------------------------


def test_vencimento_nao_libera_com_cobranca_aberta(engine_app: Engine) -> None:
    cena = nova_cena(engine_app)
    cena.quantidade("P", 1)
    pedido = cena.reservado(um())
    assert isinstance(cena.cobrar(pedido), api.ReservaAplicada)
    for motivo in MotivoDaLiberacao:
        _negada(cena.liberar(pedido, motivo), M.COBRANCA_ABERTA)
    _negada(cena.reservar(cena.pedido(), um()), M.INDISPONIVEL, "P")
    # O provedor confirmou que ela não recebe mais: aí o vencimento libera.
    assert isinstance(cena.encerrar(pedido, DesfechoDaCobranca.FECHADA), api.ReservaAplicada)
    solta = cena.liberar(pedido)
    assert isinstance(solta, api.ReservaAplicada) and not solta.repetida
    assert cena.recurso("P").reservado == 0
    cena.reservado(um())


def test_o_banco_recusa_soltar_reserva_com_cobranca_aberta(engine_app: Engine) -> None:
    cena = nova_cena(engine_app)
    cena.quantidade("P", 1)
    pedido = cena.reservado(um())
    cena.cobrar(pedido)
    with pytest.raises(IntegrityError), transacao(engine_app, A) as tx:
        tx.execute(
            text(
                "UPDATE core.recursos_reserva SET estado = 'liberada', motivo = 'vencimento', "
                "encerrada_em = now() WHERE pedido_id = :p"
            ),
            {"p": pedido.id},
        )
    assert cena.ler(pedido).estado is api.EstadoDaReserva.ATIVA


def test_vencimento_nunca_libera_reserva_paga(engine_app: Engine) -> None:
    cena = nova_cena(engine_app)
    cena.quantidade("P", 1)
    pedido = cena.reservado(um())
    cena.cobrar(pedido)
    cena.encerrar(pedido, DesfechoDaCobranca.PAGA)
    for motivo in MotivoDaLiberacao:
        if motivo is not MotivoDaLiberacao.CANCELAMENTO:
            _negada(cena.liberar(pedido, motivo), M.COBRANCA_PAGA)
    with transacao(engine_app, A) as tx:
        assert pedido.id not in [r.pedido for r in api.vencidas(tx, agora=DEPOIS, limite=100)]
    assert isinstance(cena.liberar(pedido, MotivoDaLiberacao.CANCELAMENTO), api.ReservaAplicada)


@pytest.mark.parametrize("cobranca_primeiro", [True, False], ids=["cobranca", "vencimento"])
def test_vencimento_disputa_com_a_abertura_da_cobranca(
    engine_app: Engine, cobranca_primeiro: bool
) -> None:
    cena = nova_cena(engine_app)
    cena.quantidade("P", 1)
    pedido = cena.reservado(um())
    rival = outro_engine(engine_app)
    respostas: list[object] = []

    # Os dois relógios divergem: para um o prazo venceu, para o outro ainda não.
    def cobrar(tx: Any) -> object:
        return api.abrir_cobranca(
            tx, pedido, 1, "cobranca-1", expira_em=DEPOIS + timedelta(minutes=5), agora=AGORA
        )

    def vencer(tx: Any) -> object:
        return api.liberar(tx, pedido, 1, MotivoDaLiberacao.VENCIMENTO, agora=DEPOIS)

    antes, depois = (cobrar, vencer) if cobranca_primeiro else (vencer, cobrar)

    def concorrer() -> None:
        with transacao(rival, A) as tx:
            respostas.append(depois(tx))

    fio = threading.Thread(target=concorrer)
    try:
        with transacao(engine_app, A) as tx:
            assert isinstance(antes(tx), api.ReservaAplicada)
            fio.start()
            fio.join(timeout=0.5)
            assert respostas == [], "a segunda transição não esperou a primeira"
        fio.join(timeout=10)
    finally:
        rival.dispose()
    _negada(respostas[0], M.COBRANCA_ABERTA if cobranca_primeiro else M.ENCERRADA)
    assert cena.recurso("P").reservado == (1 if cobranca_primeiro else 0)


# --- Prazo ---------------------------------------------------------------------------------------


def test_so_vence_no_prazo_e_no_instante_dele(engine_app: Engine) -> None:
    cena = nova_cena(engine_app)
    cena.quantidade("P", 1)
    pedido = cena.reservado(um())
    _negada(cena.liberar(pedido, agora=PRAZO - timedelta(microseconds=1)), M.PRAZO_NAO_VENCEU)
    _negada(cena.cobrar(pedido, agora=PRAZO, expira_em=DEPOIS), M.PRAZO_VENCIDO)
    assert isinstance(cena.liberar(pedido, agora=PRAZO), api.ReservaAplicada)


def test_o_relogio_sozinho_nao_solta_a_reserva_vencida(engine_app: Engine) -> None:
    cena = nova_cena(engine_app)
    cena.quantidade("P", 1)
    cena.reservado(um())
    tarde = cena.reservar(cena.pedido(), um(), agora=DEPOIS, expira_em=DEPOIS + timedelta(hours=1))
    _negada(tarde, M.INDISPONIVEL, "P")


def test_cobranca_leva_a_reserva_ao_prazo_do_pagamento(engine_app: Engine) -> None:
    cena = nova_cena(engine_app)
    cena.quantidade("P", 1)
    pedido = cena.reservado(um())
    novo = PRAZO + timedelta(hours=1)
    assert isinstance(cena.cobrar(pedido, expira_em=novo), api.ReservaAplicada)
    cena.encerrar(pedido, DesfechoDaCobranca.FECHADA)
    _negada(cena.liberar(pedido, agora=DEPOIS), M.PRAZO_NAO_VENCEU)
    assert cena.ler(pedido).expira_em == novo


@pytest.mark.parametrize("prazo", [AGORA, AGORA - timedelta(seconds=1), PRAZO.replace(tzinfo=None)])
def test_reserva_sem_prazo_util_e_erro_de_uso(engine_app: Engine, prazo: Any) -> None:
    cena = nova_cena(engine_app)
    cena.quantidade("P", 1)
    with pytest.raises(ValueError):
        cena.reservar(cena.pedido(), um(), expira_em=prazo)


def test_vencidas_lista_por_prazo_com_a_situacao_da_cobranca(engine_app: Engine) -> None:
    conta = id_de_conta_ficticio(2)
    cena = nova_cena(engine_app, conta)
    cena.quantidade("P", 9)
    pedidos = [
        cena.reservado(um(), expira_em=AGORA + timedelta(minutes=minutos)) for minutos in (3, 1, 2)
    ]
    cena.reservado(um(), expira_em=DEPOIS + timedelta(minutes=1))
    cena.cobrar(pedidos[1], expira_em=AGORA + timedelta(minutes=1))
    with transacao(engine_app, conta, somente_leitura=True) as tx:
        primeira = api.vencidas(tx, agora=DEPOIS, limite=2)
        resto = api.vencidas(tx, agora=DEPOIS, limite=2, apos=primeira[-1])
    assert [r.pedido for r in (*primeira, *resto)] == [pedidos[n].id for n in (1, 2, 0)]
    assert [r.cobranca for r in primeira] == [
        api.SituacaoDaCobranca.ABERTA,
        api.SituacaoDaCobranca.NENHUMA,
    ]


# --- Ligada à revisão ----------------------------------------------------------------------------


def test_repetir_a_mesma_revisao_nao_reserva_de_novo_nem_renova(engine_app: Engine) -> None:
    cena = nova_cena(engine_app)
    cena.quantidade("P", 5)
    pedido = cena.reservado(um("P", 2))
    de_novo = cena.reservar(pedido, um("P", 2), expira_em=DEPOIS)
    assert de_novo == api.ReservaAplicada(cena.ler(pedido), repetida=True)
    assert cena.recurso("P").reservado == 2 and cena.ler(pedido).expira_em == PRAZO
    with pytest.raises(api.ReservaDivergente):
        cena.reservar(pedido, um("P", 3))


def test_outra_revisao_so_reserva_depois_de_soltar_a_anterior(engine_app: Engine) -> None:
    cena = nova_cena(engine_app)
    cena.quantidade("P", 5)
    pedido = cena.reservado(um("P", 2))
    _negada(cena.reservar(pedido, um("P", 3), revisao=2), M.OUTRA_REVISAO)
    _negada(cena.liberar(pedido, MotivoDaLiberacao.REVISAO, revisao=2), M.SEM_RESERVA)
    cena.liberar(pedido, MotivoDaLiberacao.REVISAO)
    assert isinstance(cena.reservar(pedido, um("P", 3), revisao=2), api.ReservaAplicada)
    # O vencimento atrasado da revisão antiga não solta a nova.
    antiga = cena.liberar(pedido, revisao=1)
    assert isinstance(antiga, api.ReservaAplicada) and antiga.repetida
    assert cena.recurso("P").reservado == 3


def test_o_mesmo_pedido_ao_mesmo_tempo_reserva_uma_vez(engine_app: Engine) -> None:
    cena = nova_cena(engine_app)
    cena.quantidade("P", 5)
    pedido = cena.pedido()
    rival = outro_engine(engine_app)
    respostas: list[object] = []
    fio = threading.Thread(
        target=lambda: respostas.append(replace(cena, engine=rival).reservar(pedido, um()))
    )
    try:
        with transacao(engine_app, A) as tx:
            api.reservar(tx, cena.loja, pedido, 1, um(), expira_em=PRAZO, agora=AGORA)
            fio.start()
            fio.join(timeout=0.5)
            assert respostas == []
        fio.join(timeout=10)
    finally:
        rival.dispose()
    assert respostas == [api.ReservaAplicada(cena.ler(pedido), repetida=True)]
    assert cena.recurso("P").reservado == 1


def test_liberar_alcanca_a_reserva_refeita_enquanto_esperava(engine_app: Engine) -> None:
    cena = nova_cena(engine_app)
    cena.quantidade("P", 5)
    pedido = cena.reservado(um())

    def refazer(tx: Any) -> object:
        api.liberar(tx, pedido, 1, MotivoDaLiberacao.VENCIMENTO, agora=DEPOIS)
        prazo = DEPOIS + timedelta(minutes=5)
        return api.reservar(tx, cena.loja, pedido, 1, um(), expira_em=prazo, agora=DEPOIS)

    _, solta = _em_seguida(
        cena,
        refazer,
        lambda tx: api.liberar(tx, pedido, 1, MotivoDaLiberacao.CANCELAMENTO, agora=DEPOIS),
    )
    assert isinstance(solta, api.ReservaAplicada) and not solta.repetida
    assert cena.ler(pedido).estado is api.EstadoDaReserva.LIBERADA
    assert cena.recurso("P").reservado == 0


def test_duas_revisoes_ao_mesmo_tempo_sem_item_em_comum(engine_app: Engine) -> None:
    cena = nova_cena(engine_app)
    cena.quantidade("P", 5)
    cena.quantidade("G", 5)
    pedido = cena.pedido()
    primeira, segunda = _em_seguida(
        cena,
        lambda tx: api.reservar(tx, cena.loja, pedido, 1, um(), expira_em=PRAZO, agora=AGORA),
        lambda tx: api.reservar(tx, cena.loja, pedido, 2, um("G"), expira_em=PRAZO, agora=AGORA),
    )
    assert isinstance(primeira, api.ReservaAplicada)
    _negada(segunda, M.OUTRA_REVISAO)
    assert (cena.recurso("P").reservado, cena.recurso("G").reservado) == (1, 0)


def test_pagamento_tardio_exige_reserva_nova(engine_app: Engine) -> None:
    cena = nova_cena(engine_app)
    cena.quantidade("P", 1)
    pedido = cena.reservado(um())
    cena.liberar(pedido)
    _negada(cena.consumir(pedido), M.ENCERRADA)
    _negada(cena.cobrar(pedido), M.ENCERRADA)
    de_novo = cena.reservar(pedido, um(), agora=DEPOIS, expira_em=DEPOIS + timedelta(minutes=1))
    assert isinstance(de_novo, api.ReservaAplicada) and not de_novo.repetida
    assert cena.ler(pedido).estado is api.EstadoDaReserva.ATIVA


def test_liberar_duas_vezes_devolve_o_recurso_uma_vez(engine_app: Engine) -> None:
    cena = nova_cena(engine_app)
    cena.quantidade("P", 5)
    cena.reservado(um("P", 2))
    pedido = cena.reservado(um("P", 2))
    cena.liberar(pedido)
    outra = cena.liberar(pedido, MotivoDaLiberacao.CANCELAMENTO)
    assert isinstance(outra, api.ReservaAplicada) and outra.repetida
    assert outra.reserva.motivo is MotivoDaLiberacao.VENCIMENTO
    assert cena.recurso("P").reservado == 2


# --- Cobrança ------------------------------------------------------------------------------------


def test_cobranca_so_se_encerra_pelo_proprio_id(engine_app: Engine) -> None:
    cena = nova_cena(engine_app)
    cena.quantidade("P", 1)
    pedido = cena.reservado(um())
    _negada(cena.encerrar(pedido, DesfechoDaCobranca.FECHADA), M.COBRANCA_DIVERGENTE)
    cena.cobrar(pedido)
    repetida = cena.cobrar(pedido, agora=DEPOIS, expira_em=DEPOIS + timedelta(days=1))
    assert isinstance(repetida, api.ReservaAplicada) and repetida.repetida
    assert repetida.reserva.expira_em == PRAZO
    _negada(cena.cobrar(pedido, "cobranca-2"), M.COBRANCA_ABERTA)
    _negada(cena.encerrar(pedido, DesfechoDaCobranca.FECHADA, "cobranca-2"), M.COBRANCA_DIVERGENTE)
    cena.encerrar(pedido, DesfechoDaCobranca.FECHADA)
    # A repetição atrasada da abertura não reabre a que já fechou; outra cobrança pode abrir.
    _negada(cena.cobrar(pedido), M.COBRANCA_DIVERGENTE)
    assert isinstance(cena.cobrar(pedido, "cobranca-2"), api.ReservaAplicada)


def test_nenhuma_cobranca_fechada_da_reserva_reabre(engine_app: Engine) -> None:
    cena = nova_cena(engine_app)
    cena.quantidade("P", 1)
    pedido = cena.reservado(um())
    for numero in (1, 2, 3):
        assert isinstance(cena.cobrar(pedido, f"cobranca-{numero}"), api.ReservaAplicada)
        cena.encerrar(pedido, DesfechoDaCobranca.FECHADA, f"cobranca-{numero}")
    for numero in (1, 2, 3):
        _negada(cena.cobrar(pedido, f"cobranca-{numero}"), M.COBRANCA_DIVERGENTE)
    # Paga depois de trocada: não muda a reserva; é exceção de quem conduz a cobrança.
    _negada(cena.encerrar(pedido, DesfechoDaCobranca.PAGA, "cobranca-1"), M.COBRANCA_DIVERGENTE)


def test_pagamento_descoberto_depois_de_fechada_vale_e_nao_volta(engine_app: Engine) -> None:
    cena = nova_cena(engine_app)
    cena.quantidade("P", 1)
    pedido = cena.reservado(um())
    cena.cobrar(pedido)
    cena.encerrar(pedido, DesfechoDaCobranca.FECHADA)
    assert isinstance(cena.encerrar(pedido, DesfechoDaCobranca.PAGA), api.ReservaAplicada)
    _negada(cena.encerrar(pedido, DesfechoDaCobranca.FECHADA), M.COBRANCA_PAGA)
    _negada(cena.cobrar(pedido, "cobranca-2"), M.COBRANCA_PAGA)


# --- Consumo -------------------------------------------------------------------------------------


def test_consumir_baixa_o_saldo_uma_vez(engine_app: Engine) -> None:
    cena = nova_cena(engine_app)
    cena.quantidade("P", 5)
    pedido = cena.reservado(um("P", 2))
    cena.cobrar(pedido)
    _negada(cena.consumir(pedido), M.COBRANCA_ABERTA)
    cena.encerrar(pedido, DesfechoDaCobranca.PAGA)
    assert isinstance(cena.consumir(pedido), api.ReservaAplicada)
    outra = cena.consumir(pedido)
    assert isinstance(outra, api.ReservaAplicada) and outra.repetida
    recurso = cena.recurso("P")
    assert (recurso.controle, recurso.reservado) == (api.PorQuantidade(saldo=3, seguranca=0), 0)
    _negada(cena.liberar(pedido, MotivoDaLiberacao.CANCELAMENTO), M.ENCERRADA)


@pytest.mark.parametrize("com_cobranca", [True, False], ids=["paga", "sem-cobranca"])
def test_pedido_consumido_nao_reserva_nem_baixa_de_novo(
    engine_app: Engine, com_cobranca: bool
) -> None:
    cena = nova_cena(engine_app)
    cena.quantidade("P", 5)
    pedido = cena.reservado(um("P", 2))
    if com_cobranca:
        cena.cobrar(pedido)
        cena.encerrar(pedido, DesfechoDaCobranca.PAGA)
    cena.consumir(pedido)
    _negada(cena.reservar(pedido, um("P", 2)), M.ENCERRADA)
    _negada(cena.reservar(pedido, um("P", 1), revisao=2), M.ENCERRADA)
    _negada(cena.cobrar(pedido, "cobranca-2"), M.ENCERRADA)
    outra = cena.consumir(pedido)
    assert isinstance(outra, api.ReservaAplicada) and outra.repetida
    recurso = cena.recurso("P")
    assert (recurso.controle, recurso.reservado) == (api.PorQuantidade(saldo=3, seguranca=0), 0)


def test_reservar_que_esperou_o_consumo_e_recusado(engine_app: Engine) -> None:
    cena = nova_cena(engine_app)
    cena.quantidade("P", 5)
    pedido = cena.reservado(um())
    primeira, segunda = _em_seguida(
        cena,
        lambda tx: api.consumir(tx, pedido, 1, agora=AGORA),
        lambda tx: api.reservar(tx, cena.loja, pedido, 1, um(), expira_em=PRAZO, agora=AGORA),
    )
    assert isinstance(primeira, api.ReservaAplicada)
    _negada(segunda, M.ENCERRADA)


def test_o_banco_recusa_segunda_reserva_de_pedido_consumido(engine_app: Engine) -> None:
    cena = nova_cena(engine_app)
    cena.quantidade("P", 5)
    pedido = cena.reservado(um())
    cena.consumir(pedido)
    for estado in ("ativa", "consumida"):
        with pytest.raises(IntegrityError), transacao(engine_app, A) as tx:
            tx.execute(
                text(
                    "INSERT INTO core.recursos_reserva (tenant_id, id, pedido_id, revisao, "
                    "loja_id, criada_em, expira_em, estado, encerrada_em) "
                    "SELECT tenant_id, :id, pedido_id, revisao, loja_id, criada_em, expira_em, "
                    "CAST(:e AS text), CASE WHEN :e = 'consumida' THEN criada_em END "
                    "FROM core.recursos_reserva WHERE pedido_id = :p"
                ),
                {"id": uuid.uuid4(), "e": estado, "p": pedido.id},
            )


@pytest.mark.parametrize("controle", [api.PorDisponibilidade(esgotado=False), api.SemControle()])
def test_consumir_avanca_a_versao_em_todo_modo(engine_app: Engine, controle: api.Controle) -> None:
    cena = nova_cena(engine_app)
    antes = cena.controlar("P", controle).versao
    cena.consumir(cena.reservado(um()))
    depois = cena.recurso("P")
    assert (depois.versao, depois.controle) == (antes + 1, controle)


# --- Modos de controle e escolha do local --------------------------------------------------------


@pytest.mark.parametrize(
    ("controle", "cabe"),
    [
        (api.PorQuantidade(saldo=3, seguranca=1), True),
        (api.PorQuantidade(saldo=3, seguranca=2), False),
        (api.PorQuantidade(saldo=0, seguranca=5), False),
        (api.PorDisponibilidade(esgotado=False), True),
        (api.PorDisponibilidade(esgotado=True), False),
        (api.SemControle(), True),
    ],
)
def test_cada_modo_de_controle(engine_app: Engine, controle: api.Controle, cabe: bool) -> None:
    cena = nova_cena(engine_app)
    cena.controlar("P", controle)
    resposta = cena.reservar(cena.pedido(), um("P", 2))
    if cabe:
        assert isinstance(resposta, api.ReservaAplicada)
    else:
        _negada(resposta, M.INDISPONIVEL, "P")
    assert cena.recurso("P").reservado == (2 if cabe else 0)


def test_trocar_de_modo_nao_esquece_o_que_ja_esta_reservado(engine_app: Engine) -> None:
    cena = nova_cena(engine_app)
    cena.controlar("P", api.SemControle())
    pedido = cena.reservado(um("P", 3))
    cena.quantidade("P", 4)
    _negada(cena.reservar(cena.pedido(), um("P", 2)), M.INDISPONIVEL, "P")
    cena.liberar(pedido)
    cena.reservado(um("P", 4))


def test_contagem_menor_que_o_reservado_e_aceita_e_nao_vende_mais(engine_app: Engine) -> None:
    cena = nova_cena(engine_app)
    cena.quantidade("P", 5)
    pedido = cena.reservado(um("P", 4))
    cena.quantidade("P", 3)
    assert (cena.recurso("P").livre, cena.recurso("P").falta) == (0, 1)
    _negada(cena.reservar(cena.pedido(), um()), M.INDISPONIVEL, "P")
    assert isinstance(cena.consumir(pedido), api.ReservaAplicada)
    assert cena.recurso("P").controle == api.PorQuantidade(saldo=0, seguranca=0)


def test_consumo_devolve_a_reserva_que_mudou_mesmo_com_relogio_recuado(engine_app: Engine) -> None:
    cena = nova_cena(engine_app)
    cena.quantidade("P", 4)
    pedido = cena.reservado(um())
    antiga = cena.ler(pedido)
    assert isinstance(cena.liberar(pedido, api.MotivoDaLiberacao.REVISAO), api.ReservaAplicada)
    nova = cena.reservar(pedido, um(), agora=AGORA - timedelta(seconds=1))
    assert isinstance(nova, api.ReservaAplicada) and nova.reserva.id != antiga.id
    consumida = cena.consumir(pedido)
    assert isinstance(consumida, api.ReservaAplicada)
    assert consumida.reserva.id == cena.ler(pedido).id == nova.reserva.id
    assert consumida.reserva.estado is api.EstadoDaReserva.CONSUMIDA


def _conferir(cena: Cena, pedido: PedidoRef) -> api.ReservaAplicada | api.ReservaNegada:
    with transacao(cena.engine, cena.conta) as tx:
        return api.conferir_saldo_da_reserva(tx, pedido, 1)


def test_saldo_da_reserva_conta_o_que_o_proprio_pedido_segura(engine_app: Engine) -> None:
    cena = nova_cena(engine_app)
    cena.quantidade("P", 4)
    pedido = cena.reservado(um(quantidade=4))
    conferida = _conferir(cena, pedido)
    assert isinstance(conferida, api.ReservaAplicada) and not conferida.repetida
    cena.quantidade("P", 3)
    assert _conferir(cena, pedido) == api.ReservaNegada(api.MotivoDaRecusa.INDISPONIVEL, ("P",))


def test_saldo_da_reserva_recusa_item_esgotado_depois_de_reservado(engine_app: Engine) -> None:
    cena = nova_cena(engine_app)
    cena.controlar("P", api.PorDisponibilidade(esgotado=False))
    pedido = cena.reservado(um())
    assert isinstance(_conferir(cena, pedido), api.ReservaAplicada)
    cena.controlar("P", api.PorDisponibilidade(esgotado=True))
    assert _conferir(cena, pedido) == api.ReservaNegada(api.MotivoDaRecusa.INDISPONIVEL, ("P",))


def test_saldo_da_reserva_exige_reserva_ativa(engine_app: Engine) -> None:
    cena = nova_cena(engine_app)
    cena.quantidade("P", 4)
    assert _conferir(cena, cena.pedido()) == api.ReservaNegada(api.MotivoDaRecusa.SEM_RESERVA)
    pedido = cena.reservado(um())
    assert isinstance(cena.liberar(pedido), api.ReservaAplicada)
    assert _conferir(cena, pedido) == api.ReservaNegada(api.MotivoDaRecusa.ENCERRADA)


def test_item_sai_inteiro_do_primeiro_local_que_cobre(engine_app: Engine) -> None:
    cena = nova_cena(engine_app, locais=2)
    cena.quantidade("P", 2, local=0)
    cena.quantidade("P", 3, local=1)
    _negada(cena.reservar(cena.pedido(), um("P", 4)), M.INDISPONIVEL, "P")
    primeiro, segundo = cena.reservado(um("P", 1)), cena.reservado(um("P", 3))
    assert [linha.local for linha in cena.ler(primeiro).linhas] == [cena.locais[0]]
    assert [linha.local for linha in cena.ler(segundo).linhas] == [cena.locais[1]]


# --- Cadastro do recurso -------------------------------------------------------------------------


def test_contagem_feita_antes_de_uma_saida_nao_vale(engine_app: Engine) -> None:
    cena = nova_cena(engine_app)
    cena.quantidade("P", 5)
    vista = cena.recurso("P").versao
    pedido = cena.reservado(um("P", 2))
    assert cena.recurso("P").versao == vista, "reservar não muda o saldo contado"
    cena.consumir(pedido)
    with transacao(engine_app, A) as tx:
        resposta = api.gravar_recurso(
            tx,
            cena.locais[0],
            "P",
            api.PorQuantidade(saldo=5, seguranca=0),
            esperada=vista,
            autor=AUTOR,
        )
        nova = api.gravar_recurso(
            tx, cena.locais[0], "P", api.SemControle(), esperada=None, autor=AUTOR
        )
    assert resposta == nova == api.RecursoMudou(atual=vista + 1)
    assert cena.recurso("P").controle == api.PorQuantidade(saldo=3, seguranca=0)


def test_cada_ajuste_deixa_trilha(engine_app: Engine) -> None:
    cena = nova_cena(engine_app)
    cena.quantidade("P", 5, seguranca=1)
    cena.controlar("P", api.PorDisponibilidade(esgotado=True))
    with transacao(engine_app, A, somente_leitura=True) as tx:
        trilha = tx.execute(
            text(
                "SELECT versao, modo, saldo, seguranca, esgotado, autor_tipo, autor_id "
                "FROM core.recursos_ajuste WHERE local_id = :l ORDER BY versao"
            ),
            {"l": cena.locais[0]},
        ).all()
    assert [tuple(linha) for linha in trilha] == [
        (1, "quantidade", 5, 1, None, "pessoa", AUTOR.id),
        (2, "disponibilidade", None, None, True, "pessoa", AUTOR.id),
    ]


def test_local_desconhecido_e_controle_invalido(engine_app: Engine) -> None:
    cena = nova_cena(engine_app)
    with pytest.raises(api.LocalDesconhecido), transacao(engine_app, A) as tx:
        api.gravar_recurso(tx, uuid.uuid4(), "P", api.SemControle(), esperada=None, autor=AUTOR)
    for saldo, seguranca in ((-1, 0), (0, -1)):
        with pytest.raises(ValueError):
            api.PorQuantidade(saldo=saldo, seguranca=seguranca)
    with pytest.raises(ValueError):
        cena.controlar("com espaço", api.SemControle())


# --- Contas isoladas -----------------------------------------------------------------------------


def _duas_contas(engine: Engine, monkeypatch: pytest.MonkeyPatch) -> tuple[Cena, Cena]:
    """Mesmos ids de loja e de local nas duas contas."""
    ids = [uuid.uuid4() for _ in range(3)]
    cenas = []
    for conta in (A, B):
        monkeypatch.setattr("core.organizacao.infra.repositorio.novo_id", iter(ids).__next__)
        cenas.append(nova_cena(engine, conta))
    monkeypatch.undo()
    assert cenas[0].locais == cenas[1].locais
    return cenas[0], cenas[1]


def test_mesmo_local_item_e_pedido_em_duas_contas(
    engine_app: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    da_a, da_b = _duas_contas(engine_app, monkeypatch)
    da_a.quantidade("P", 1)
    pedido = da_a.reservado(um())
    gemeo = pedido.model_copy(update={"tenant_id": B})
    _negada(da_b.reservar(gemeo, um()), M.INDISPONIVEL, "P")
    da_b.quantidade("P", 1)
    _negada(da_b.liberar(gemeo), M.SEM_RESERVA)
    assert isinstance(da_b.reservar(gemeo, um()), api.ReservaAplicada)
    da_b.liberar(gemeo)
    assert (da_a.recurso("P").reservado, da_b.recurso("P").reservado) == (1, 0)
    assert da_a.ler(pedido).estado is api.EstadoDaReserva.ATIVA


@pytest.mark.parametrize("tabela", TABELAS)
def test_rls_esconde_e_protege_as_linhas_de_outra_conta(engine_app: Engine, tabela: str) -> None:
    cena = nova_cena(engine_app)
    cena.quantidade("P", 1)
    cena.reservado(um())
    contar = text(f"SELECT count(*) FROM core.{tabela} WHERE tenant_id = :t")
    with transacao(engine_app, B) as tx:
        visto = tx.execute(contar, {"t": A}).scalar_one()
        apagou = tx.execute(
            text(f"DELETE FROM core.{tabela} WHERE tenant_id = :t"), {"t": A}
        ).rowcount
    assert (visto, apagou) == (0, 0)
    with transacao(engine_app, A) as tx:
        assert tx.execute(contar, {"t": A}).scalar_one() > 0


def test_referencia_de_outra_conta_e_recusada(engine_app: Engine) -> None:
    cena, alheia = nova_cena(engine_app), nova_cena(engine_app, B)
    prazo: dict[str, Any] = {"expira_em": PRAZO, "agora": AGORA}
    fora = alheia.pedido()
    chamadas: list[Callable[[Any], object]] = [
        lambda tx: api.reservar(tx, alheia.loja, cena.pedido(), 1, um(), **prazo),
        lambda tx: api.reservar(tx, cena.loja, fora, 1, um(), **prazo),
        lambda tx: api.abrir_cobranca(tx, fora, 1, "c", **prazo),
        lambda tx: api.encerrar_cobranca(tx, fora, 1, "c", DesfechoDaCobranca.PAGA),
        lambda tx: api.liberar(tx, fora, 1, MotivoDaLiberacao.VENCIMENTO, agora=DEPOIS),
        lambda tx: api.consumir(tx, fora, 1, agora=AGORA),
        lambda tx: api.ler_reserva(tx, fora, 1),
    ]
    for chamar in chamadas:
        with pytest.raises(ContaDivergente), transacao(engine_app, A) as tx:
            chamar(tx)
