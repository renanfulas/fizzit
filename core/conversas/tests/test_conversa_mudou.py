"""Aceite da C0.21: a resposta só sai se a conversa não mudou, e a nova considera tudo (ADR-110).

A loja inteira roda sobre os fakes do contrato: leitura, turno, outbox e envio (`apoio_refeitas`).
Cada teste traz um jeito de a conversa mudar entre a decisão e o envio.
"""

from __future__ import annotations

from collections.abc import Iterator
from datetime import timedelta
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import Engine

from contracts.canal import IdentidadeNoCanal, ResultadoDesconhecido, Texto
from contracts.fakes.canal import CONTATO_FICTICIO
from contracts.leitura import AutorDaMensagem
from core.base.api import transacao
from core.conversas.api import MotivoDoAlertaDoTurno, listar_turnos, rearmar
from core.conversas.tests.apoio import (
    CANAL_A,
    A,
    Relogio,
    chaves_ficticias,
    conferir_catalogo,
    engine_curto,
    limpar_core,
)
from core.conversas.tests.apoio_refeitas import CONVERSA, ESPERA, HUMANO, PAUSA, PRAZO, Loja
from core.efeitos import api as efeitos
from core.entrada import api as entrada
from core.envio import api as envio

pytestmark = pytest.mark.banco

MINUTO = timedelta(minutes=1)


@pytest.fixture
def banco(engine_admin: Engine, engine_app: Engine) -> Iterator[Engine]:
    limpar_core(engine_admin)
    engine = engine_curto(engine_app)
    yield engine
    engine.dispose()


@pytest.fixture
def loja(banco: Engine) -> Loja:
    return Loja(banco, chaves_ficticias(), Relogio())


def _decidir(loja: Loja, texto: str) -> None:
    """O cliente escreve, a leitura grava e o turno registra a resposta, ainda não enviada."""
    loja.canal.escrever(texto)
    loja.ler()
    assert loja.responder()


# -- 1. A última vista vai com a resposta -------------------------------------------------------


def test_a_ultima_vista_e_a_mesma_em_todas_as_tentativas(loja: Loja) -> None:
    primeira = loja.canal.escrever("um")
    loja.ler()
    assert loja.responder()
    loja.canal.transporte.programar_falha_ao_conferir()
    loja.despachar()  # a conferência falhou: nada saiu, e a mesma resposta será tentada de novo
    assert loja.canal.enviadas == []

    # A saudação automática não muda a conversa, mas a leitura avança até ela.
    loja.canal.escrever("Olá!", AutorDaMensagem.AUTOMATICA)
    loja.ler()
    loja.relogio.avancar(ESPERA)
    loja.despachar()

    antes, depois = loja.canal.tentados
    assert antes == depois and antes.ultima_vista == primeira
    assert loja.canal.enviadas == ["R: um"]


# -- 2. O cliente escreve antes do envio --------------------------------------------------------


def test_cliente_escreve_antes_do_envio_e_sai_uma_resposta_so_com_tudo(loja: Loja) -> None:
    _decidir(loja, "um")
    loja.canal.escrever("dois")
    loja.ler()
    assert not loja.responder()  # uma resposta por vez: a segunda espera a primeira terminar

    loja.despachar()
    [velha] = loja.operacoes
    assert loja.situacao(velha).estado is efeitos.EstadoDaOperacao.FALHOU
    assert loja.situacao(velha).motivo == efeitos.MOTIVO_CONVERSA_MUDOU
    assert loja.canal.enviadas == []
    assert loja.alertas() == []  # é rotina

    loja.relogio.avancar(PAUSA)
    assert not loja.responder()  # só depois de reler a conversa
    assert loja.reler() == 1
    assert loja.reler() == 0
    assert loja.responder()
    loja.despachar()
    assert loja.canal.enviadas == ["R: um + dois"]
    assert loja.na_fila() == []


def test_resposta_nova_tem_chave_e_origem_proprias_e_so_nasce_depois(loja: Loja) -> None:
    _decidir(loja, "um")
    loja.canal.escrever("dois")
    loja.despachar()
    assert len(loja.operacoes) == 1  # refazer devolve as mensagens; quem responde é o turno
    loja.relogio.avancar(PAUSA)
    assert loja.reler() == 1
    assert loja.responder()
    loja.despachar()

    velha, nova = loja.canal.tentados
    assert velha.chave_idempotencia != nova.chave_idempotencia
    assert loja.operacoes[0] != loja.operacoes[1]
    conversa_id = loja.situacao(loja.operacoes[1]).agregado.id
    with transacao(loja.engine, A) as tx:
        primeiro, segundo = listar_turnos(tx, conversa_id)
    assert primeiro.turno_id != segundo.turno_id
    assert set(primeiro.envelopes) < set(segundo.envelopes)


# -- 3. O humano responde antes do envio --------------------------------------------------------


@pytest.mark.parametrize("lida", ["antes do envio", "depois do envio", "no meio da devolução"])
def test_humano_responde_antes_do_envio_e_nada_mais_sai(loja: Loja, lida: str) -> None:
    _decidir(loja, "um")
    loja.relogio.avancar(MINUTO)
    loja.canal.escrever("Já resolvi", HUMANO)
    if lida == "antes do envio":
        loja.ler()
        loja.despachar()
    elif lida == "depois do envio":
        loja.despachar()
    else:
        # A leitura viu o humano, mas começou antes da devolução: não vale como releitura.
        feita = loja.ler_da_rede()
        loja.despachar()
        loja.gravar(feita)
        loja.relogio.avancar(PAUSA)
        assert not loja.responder()

    loja.relogio.avancar(PAUSA)
    assert not loja.responder()
    # Lida antes do envio, a tomada do atendente já barra a resposta na admissão, com o alerta da
    # outbox, e não há o que reler (ADR-115).
    barrada = lida == "antes do envio"
    assert loja.reler() == (0 if barrada else 1)
    assert not loja.responder()
    assert loja.na_fila() == [] and loja.canal.enviadas == []
    assert loja.alertas() == ([("efeitos", "precondicao_invalida")] if barrada else [])

    # Encerrado o atendimento, a conversa segue: a mensagem seguinte tem resposta própria, sem a que
    # o humano respondeu.
    loja.relogio.avancar(MINUTO)
    loja.canal.encerrar()
    loja.canal.escrever("dois")
    loja.ler()
    assert loja.responder()
    loja.despachar()
    assert loja.canal.enviadas == ["R: dois"]


def test_releitura_volta_ate_o_humano_que_outra_leitura_ja_passou(loja: Loja) -> None:
    """Com a resposta já admitida, o humano respondeu e encerrou, o cliente escreveu mais que uma
    página e tudo foi lido antes de a resposta cair: a releitura não pode parar na última leitura,
    senão o bot responderia "um"."""
    _decidir(loja, "um")
    novas = [f"nova {n}" for n in range(loja.canal.leitor.por_pagina + 1)]

    def chega_tudo() -> None:
        loja.relogio.avancar(timedelta(seconds=1))
        loja.canal.escrever("Já resolvi", HUMANO)
        loja.canal.encerrar()
        for texto in novas:
            loja.canal.escrever(texto)
        loja.ler()

    loja.despachar(antes_de_executar=chega_tudo)
    loja.relogio.avancar(PAUSA)
    assert loja.reler() == 1
    assert loja.na_fila() == novas
    assert loja.responder()
    loja.despachar()
    assert loja.canal.enviadas == ["R: " + " + ".join(novas)]


def test_humano_responde_enquanto_o_turno_decide(loja: Loja) -> None:
    """A leitura tira a mensagem da fila antes da etapa 3: rotina, sem turno e sem resposta."""
    loja.canal.escrever("um")
    loja.ler()
    reivindicacao = loja.reivindicar()
    assert reivindicacao is not None
    loja.relogio.avancar(timedelta(seconds=1))
    loja.canal.escrever("Já resolvi", HUMANO)
    loja.ler()
    assert loja.concluir(reivindicacao) is None
    with transacao(loja.engine, A) as tx:
        assert listar_turnos(tx, reivindicacao.conversa_id) == []

    # A conversa foi solta na hora: não espera a reivindicação vencer.
    loja.relogio.avancar(timedelta(seconds=1))
    loja.canal.encerrar()
    loja.canal.escrever("dois")
    loja.ler()
    assert loja.responder()
    loja.despachar()
    assert loja.canal.enviadas == ["R: dois"]


# -- 4. Resultado desconhecido ------------------------------------------------------------------


def test_resultado_desconhecido_nunca_vira_resposta_nova(loja: Loja) -> None:
    _decidir(loja, "um")
    loja.canal.transporte.programar_falha(
        ResultadoDesconhecido("sem recibo"), saiu_mesmo_assim=True
    )
    loja.despachar()
    [duvidosa] = loja.operacoes
    loja.canal.escrever("dois")
    loja.ler()
    for _ in range(3):
        loja.relogio.avancar(ESPERA)
        loja.despachar()
        assert loja.situacao(duvidosa).estado is efeitos.EstadoDaOperacao.DESCONHECIDA
        assert not loja.responder()

    # Vencido o prazo, uma pessoa resolve a duvidosa, e a conversa segue só com o que é novo.
    loja.relogio.avancar(PRAZO)
    loja.despachar()
    assert loja.situacao(duvidosa).estado is efeitos.EstadoDaOperacao.ESCALADA
    assert loja.responder()
    loja.despachar()
    assert loja.canal.enviadas == ["R: um", "R: dois"]


# -- 6. O cliente que não para de escrever ------------------------------------------------------


@pytest.mark.parametrize("saida", ["humano", "operador"])
def test_cliente_que_nao_para_de_escrever_tem_limite_com_alerta(banco: Engine, saida: str) -> None:
    loja = Loja(banco, chaves_ficticias(), Relogio(), refeitas=2)
    loja.canal.escrever("0")
    loja.ler()
    for n in (1, 2):
        assert loja.alertas() == []
        assert loja.responder()
        loja.canal.escrever(str(n))
        loja.despachar()
        loja.relogio.avancar(PAUSA * n - timedelta(seconds=1))
        assert loja.reler() == 1
        assert not loja.responder()  # a pausa cresce a cada vez
        loja.relogio.avancar(timedelta(seconds=1))
    assert loja.alertas() == [("conversas", "refeitas_esgotadas")]
    for _ in range(3):
        assert not loja.responder()
        loja.relogio.avancar(MINUTO)
    assert [a.motivo.value for a in loja.alertas_do_turno] == ["refeitas_esgotadas"] * 3
    assert loja.na_fila() == ["0", "1", "2"]  # nada se perdeu
    assert loja.canal.enviadas == [] and len(loja.canal.tentados) == 2

    if saida == "humano":
        loja.canal.escrever("Já resolvi", HUMANO)
        loja.canal.encerrar()
        loja.relogio.avancar(MINUTO)
        loja.canal.escrever("obrigado")
        loja.ler()
        esperada = "R: obrigado"
    else:
        conversa_id = loja.situacao(loja.operacoes[0]).agregado.id
        with transacao(banco, A) as tx:
            assert rearmar(tx, conversa_id)
        esperada = "R: 0 + 1 + 2"
    loja.relogio.avancar(MINUTO)
    assert loja.responder()
    loja.despachar()
    assert loja.canal.enviadas == [esperada]
    assert loja.alertas() == [("conversas", "refeitas_esgotadas")]


def test_limite_que_baixa_com_a_conversa_no_meio_tambem_alerta(loja: Loja) -> None:
    _decidir(loja, "um")
    loja.canal.escrever("dois")
    loja.despachar()
    assert loja.alertas() == [] and loja.alertas_do_turno == []
    loja.refeitas = 1
    loja.reiniciar()
    loja.relogio.avancar(PAUSA)
    assert loja.reler() == 1
    assert not loja.responder()
    [alerta] = loja.alertas_do_turno
    assert alerta.motivo is MotivoDoAlertaDoTurno.REFEITAS_ESGOTADAS
    assert alerta.conversa_id == loja.situacao(loja.operacoes[0]).agregado.id


# -- 5. Dois workers ao mesmo tempo -------------------------------------------------------------


@pytest.fixture
def outro_worker(engine_app: Engine) -> Iterator[Engine]:
    engine = engine_curto(engine_app)
    yield engine
    engine.dispose()


def test_resposta_registrada_durante_a_selecao_segura_o_outro_worker(
    loja: Loja, outro_worker: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """B lista as respostas em aberto, A registra a dele e solta a conversa, e só então B a escolhe
    pela mensagem nova: sem conferir de novo com a conversa travada, seriam duas respostas."""
    loja.canal.escrever("um")
    loja.ler()
    de_a = loja.reivindicar()
    assert de_a is not None
    loja.canal.escrever("dois")
    loja.ler()
    listar = envio.conversas_com_resposta_em_aberto

    def e_a_registra(tx: Any, **campos: Any) -> Any:
        abertas = listar(tx, **campos)
        assert loja.concluir(de_a) is not None
        return abertas

    monkeypatch.setattr(envio, "conversas_com_resposta_em_aberto", e_a_registra)
    with transacao(outro_worker, A) as tx:
        assert loja.turnos.reivindicar(tx) is None
    assert len(loja.operacoes) == 1


def test_resposta_que_cai_durante_a_selecao_ainda_exige_a_releitura(
    loja: Loja, outro_worker: Engine, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Como acima, mas a resposta de A também cai antes de B travar a conversa. O relógio de B está
    adiantado, então a pausa não o segura: quem segura é a releitura exigida."""
    loja.canal.escrever("um")
    loja.ler()
    de_a = loja.reivindicar()
    assert de_a is not None
    loja.canal.escrever("dois")
    loja.ler()
    listar, selecionar = envio.conversas_com_resposta_em_aberto, entrada.conversas_pendentes

    def e_a_registra(tx: Any, **campos: Any) -> Any:
        abertas = listar(tx, **campos)
        assert loja.concluir(de_a) is not None
        return abertas

    def e_a_resposta_cai(tx: Any, **campos: Any) -> Any:
        candidatas = selecionar(tx, **campos)
        loja.despachar()
        return candidatas

    monkeypatch.setattr(envio, "conversas_com_resposta_em_aberto", e_a_registra)
    monkeypatch.setattr(entrada, "conversas_pendentes", e_a_resposta_cai)
    adiantado = Relogio()
    adiantado.avancar(MINUTO)
    de_b = loja.novo_turnos(adiantado)
    with transacao(outro_worker, A) as tx:
        assert de_b.reivindicar(tx) is None
    assert loja.situacao(loja.operacoes[0]).motivo == efeitos.MOTIVO_CONVERSA_MUDOU
    assert loja.na_fila() == ["um", "dois"]


# -- 7. Queda no meio ---------------------------------------------------------------------------


def test_queda_entre_encerrar_a_velha_e_registrar_a_nova_nao_perde_mensagem(loja: Loja) -> None:
    _decidir(loja, "um")
    loja.canal.escrever("dois")

    # Queda antes de confirmar: o encerramento e a devolução caem juntos.
    def cair() -> None:
        raise RuntimeError("queda")

    with pytest.raises(RuntimeError, match="queda"):
        loja.despachar(antes_de_confirmar=cair)
    assert loja.na_fila() == []
    assert loja.situacao(loja.operacoes[0]).estado is efeitos.EstadoDaOperacao.EM_VOO
    assert not loja.responder()

    # A tentativa vence, o provedor diz que nada saiu, e a mesma resposta tenta de novo e cai.
    loja.canal.reconciliacao = efeitos.Reconciliacao.NAO_EFETIVADO
    loja.relogio.avancar(MINUTO)
    for _ in range(4):
        loja.despachar()
        loja.relogio.avancar(ESPERA)
    assert loja.na_fila() == ["um"]
    assert loja.reler() == 1
    assert loja.responder()
    loja.despachar()
    assert loja.canal.enviadas == ["R: um + dois"]


def test_processo_novo_continua_a_resposta_que_o_anterior_encerrou(loja: Loja) -> None:
    _decidir(loja, "um")
    loja.canal.escrever("dois")
    loja.despachar()
    assert loja.na_fila() == ["um"]
    loja.reiniciar()  # caiu depois de confirmar o encerramento, antes de qualquer resposta nova
    loja.relogio.avancar(PAUSA)
    assert loja.reler() == 1
    assert loja.responder()
    loja.despachar()
    assert loja.canal.enviadas == ["R: um + dois"]


def test_quem_refaz_falha_e_a_resposta_termina_com_alerta(banco: Engine) -> None:
    class Quebrado:
        def refazer(self, tx: Any, origem: str) -> bool:
            raise RuntimeError("MARCADOR-0001")

    loja = Loja(banco, chaves_ficticias(), Relogio(), refaz=Quebrado())
    _decidir(loja, "um")
    loja.canal.escrever("dois")
    loja.despachar()
    assert loja.situacao(loja.operacoes[0]).estado is efeitos.EstadoDaOperacao.FALHOU
    assert loja.alertas() == [("efeitos", "recusado")]


def test_mensagem_que_nao_volta_a_fila_termina_com_alerta(
    loja: Loja, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Voltou menos do que o turno tinha (um expurgo, por exemplo): nada fica pela metade."""
    devolver = entrada.devolver_para_releitura
    monkeypatch.setattr(entrada, "devolver_para_releitura", lambda *args: devolver(*args) - 1)
    _decidir(loja, "um")
    loja.canal.escrever("dois")
    loja.despachar()
    assert loja.situacao(loja.operacoes[0]).estado is efeitos.EstadoDaOperacao.FALHOU
    assert loja.alertas() == [("efeitos", "recusado")]
    assert loja.na_fila() == [] and loja.reler() == 0


# -- 8 e 10. Quem não é conferido ---------------------------------------------------------------


def test_aviso_transacional_nao_passa_pela_conferencia(loja: Loja) -> None:
    loja.canal.escrever("um")
    loja.ler()
    aviso = efeitos.PedidoDeOperacao(
        origem=f"kernel:confirmacao:{uuid4()}",
        acao="enviar_mensagem",
        classe=efeitos.ClasseDoEfeito.TRANSACIONAL,
        agregado=efeitos.RefAgregado(tipo="rascunho", id=uuid4()),
        revisao=1,
        versao=1,
        precondicoes={},
        versao_controle=None,
        destinatario=loja.destinatario,
        carga=envio.carga_do_envio(
            para=IdentidadeNoCanal(canal=CANAL_A, id_no_canal=CONTATO_FICTICIO),
            conteudo=Texto(corpo="Pedido confirmado"),
            ultima_entrada_em=loja.relogio(),
            conversa=CONVERSA,
        ),
    )
    with transacao(loja.engine, A) as tx:
        efeitos.registrar_operacao(tx, loja.chaves[A], aviso)
    loja.canal.escrever("dois")
    loja.canal.escrever("Já resolvi", HUMANO)
    loja.despachar()
    assert loja.canal.enviadas == ["Pedido confirmado"]


def test_canal_que_nao_confere_funciona_como_antes(banco: Engine) -> None:
    loja = Loja(banco, chaves_ficticias(), Relogio(), confere=False)
    _decidir(loja, "um")
    loja.canal.escrever("dois")
    loja.ler()
    assert loja.responder()  # não espera a primeira sair
    loja.despachar()
    loja.despachar()
    assert loja.canal.enviadas == ["R: um", "R: dois"]
    assert all(e.ultima_vista is None for e in loja.canal.tentados)


# -- Porta e banco ------------------------------------------------------------------------------


def test_refazer_so_uma_vez_e_so_na_conta_do_turno(loja: Loja) -> None:
    _decidir(loja, "um")
    conversa_id = loja.situacao(loja.operacoes[0]).agregado.id
    with transacao(loja.engine, A) as tx:
        [turno] = listar_turnos(tx, conversa_id)
    origem = f"conversas:turno:{turno.turno_id}"
    with transacao(loja.engine, "conta-bbbbbbbbbbbbbbbbr") as tx:
        assert not loja.turnos.refazer(tx, origem)
    with transacao(loja.engine, A) as tx:
        assert not loja.turnos.refazer(tx, f"kernel:confirmacao:{turno.turno_id}")
        assert not loja.turnos.refazer(tx, "conversas:turno:nao-e-uuid")
        assert loja.turnos.refazer(tx, origem)
        assert not loja.turnos.refazer(tx, origem)
    assert loja.na_fila() == ["um"]


def test_catalogo_com_rls_forcada_e_classe_nas_colunas_novas(
    banco: Engine, engine_admin: Engine
) -> None:
    conferir_catalogo(engine_admin, "conversas_")
