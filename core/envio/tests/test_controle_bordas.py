"""Bordas do controle bot/humano da C0.6 (além dos aceites): conferente, pedido e serialização."""

from __future__ import annotations

import threading
from collections.abc import Iterator
from dataclasses import replace
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import Engine

from core.envio.tests.apoio import A, api, chaves_ficticias, engine_curto, limpar_core


def _conferencia(tipo: str, classe: str, versao_controle: int | None) -> Any:
    efeitos = api("core.efeitos.api")
    return efeitos.Conferencia(
        conta=A,
        operacao_id=uuid4(),
        acao="enviar_mensagem",
        classe=efeitos.ClasseDoEfeito(classe),
        agregado=efeitos.RefAgregado(tipo=tipo, id=uuid4()),
        revisao=0,
        versao=0,
        precondicoes={},
        versao_controle=versao_controle,
    )


def test_pedido_de_resposta_valida_e_esconde_a_carga() -> None:
    envio = api("core.envio.api")
    pedido = envio.PedidoDeResposta(
        conversa_id=uuid4(),
        origem="conversas:turno:0001",
        destinatario=uuid4(),
        versao_controle=0,
        carga=b"MARCADOR-CARGA",
    )
    assert "MARCADOR-CARGA" not in repr(pedido)
    for ajuste in (
        {"versao_controle": -1},
        {"versao_controle": True},
        {"conversa_id": "nao-e-uuid"},
        {"destinatario": None},
        {"carga": "texto"},
    ):
        campos: dict[str, Any] = {
            "conversa_id": uuid4(),
            "origem": "conversas:turno:0001",
            "destinatario": uuid4(),
            "versao_controle": 0,
            "carga": b"x",
        }
        campos.update(ajuste)
        with pytest.raises(ValueError):
            envio.PedidoDeResposta(**campos)


@pytest.fixture
def banco(engine_admin: Engine, engine_app: Engine) -> Iterator[Engine]:
    limpar_core(engine_admin)
    engine = engine_curto(engine_app)
    yield engine
    engine.dispose()


@pytest.mark.banco
def test_conferente_recusa_o_que_nao_e_conversacional_do_bot(banco: Engine) -> None:
    from core.base.api import transacao

    envio = api("core.envio.api")
    conferente = envio.ConferenteDoControle()
    with transacao(banco, A) as tx:
        assert conferente.conferir(tx, _conferencia("conversa", "conversacional", 0)) is None
        assert conferente.conferir(tx, _conferencia("conversa", "conversacional", 1)) == (
            "controle_mudou"
        )
        assert conferente.conferir(tx, _conferencia("rascunho", "conversacional", 0)) == (
            "controle_mudou"
        )
        assert conferente.conferir(tx, _conferencia("conversa", "transacional", None)) == (
            "controle_mudou"
        )


@pytest.mark.banco
def test_tomada_espera_o_registro_da_resposta(banco: Engine, engine_app: Engine) -> None:
    """A tomada e o registro da resposta disputam a mesma trava: a tomada que chega durante o
    registro espera o commit dele e sobe a versão depois; a resposta já registrada cai na admissão.
    """
    from core.base.api import transacao

    envio = api("core.envio.api")
    chaves = chaves_ficticias()
    conversa = uuid4()
    outro = engine_curto(engine_app)
    resultado: dict[str, Any] = {}
    pronto = threading.Event()
    try:
        with transacao(banco, A) as tx:
            registrada = envio.responder(
                tx,
                chaves[A],
                envio.PedidoDeResposta(
                    conversa_id=conversa,
                    origem=f"conversas:turno:{uuid4()}",
                    destinatario=uuid4(),
                    versao_controle=0,
                    carga=b"{}",
                ),
            )
            assert isinstance(registrada, envio.RespostaRegistrada)

            def tomar() -> None:
                with transacao(outro, A) as tx2:
                    pronto.set()
                    resultado["estado"] = envio.assumir(tx2, conversa)

            tomada = threading.Thread(target=tomar)
            tomada.start()
            pronto.wait(timeout=10)
            tomada.join(timeout=0.5)
            assert tomada.is_alive(), "a tomada não esperou a trava do registro"
        tomada.join(timeout=10)
        assert resultado["estado"].versao == 1
        efeitos = api("core.efeitos.api")
        conferencia = replace(
            _conferencia("conversa", "conversacional", 0),
            agregado=efeitos.RefAgregado(tipo="conversa", id=conversa),
        )
        with transacao(banco, A) as tx:
            assert envio.ConferenteDoControle().conferir(tx, conferencia) == "controle_mudou"
    finally:
        outro.dispose()


@pytest.mark.banco
def test_encerrar_o_atendimento_sempre_muda_a_versao(banco: Engine) -> None:
    """A resposta de antes do encerramento não sai mais, mesmo com o bot já no controle."""
    from core.base.api import transacao

    envio = api("core.envio.api")
    conversa = uuid4()
    with transacao(banco, A) as tx:
        for versao in (1, 2):
            estado = envio.encerrar_atendimento(tx, conversa)
            assert (estado.controle, estado.versao) == (envio.Controle.BOT, versao)
        assert envio.assumir(tx, conversa).versao == 3
        assert envio.encerrar_atendimento(tx, conversa).versao == 4


@pytest.mark.banco
def test_outra_conta_com_o_mesmo_conversa_id_nao_toca_o_controle(banco: Engine) -> None:
    from core.base.api import ChaveDeOutraConta, transacao

    envio = api("core.envio.api")
    efeitos = api("core.efeitos.api")
    b = "conta-bbbbbbbbbbbbbbbbr"
    chaves = chaves_ficticias((A, b))
    conversa = uuid4()
    with transacao(banco, A) as tx:
        de_a = envio.assumir(tx, conversa)
    assert de_a.controle == envio.Controle.HUMANO and de_a.versao == 1

    # A conta B usa o mesmo conversa_id: assume, devolve e responde só no próprio controle.
    with transacao(banco, b) as tx:
        assert envio.estado_do_controle(tx, conversa).versao == 0
        assert envio.assumir(tx, conversa).versao == 1
        assert envio.devolver_ao_bot(tx, conversa).versao == 2
        resposta = envio.responder(
            tx,
            chaves[b],
            envio.PedidoDeResposta(
                conversa_id=conversa,
                origem=f"conversas:turno:{uuid4()}",
                destinatario=uuid4(),
                versao_controle=2,
                carga=b"{}",
            ),
        )
        assert isinstance(resposta, envio.RespostaRegistrada)
        # Chave de A numa transação de B: recusada antes da outbox.
        with pytest.raises(ChaveDeOutraConta):
            envio.responder(
                tx,
                chaves[A],
                envio.PedidoDeResposta(
                    conversa_id=conversa,
                    origem=f"conversas:turno:{uuid4()}",
                    destinatario=uuid4(),
                    versao_controle=2,
                    carga=b"{}",
                ),
            )

    with transacao(banco, A, somente_leitura=True) as tx:
        assert envio.estado_do_controle(tx, conversa) == de_a
        assert efeitos.situacao(tx, resposta.operacao_id) is None
    # Com o humano no controle de A, a resposta de A segue recusada.
    with transacao(banco, A) as tx:
        recusa = envio.responder(
            tx,
            chaves[A],
            envio.PedidoDeResposta(
                conversa_id=conversa,
                origem=f"conversas:turno:{uuid4()}",
                destinatario=uuid4(),
                versao_controle=1,
                carga=b"{}",
            ),
        )
    assert recusa == envio.RespostaRecusada("humano_no_controle")


def test_constante_do_agregado_igual_a_do_registro() -> None:
    """O tipo que o `envio` registra é o único conversacional que `core.efeitos` aceita (A3)."""
    efeitos = api("core.efeitos.api")
    envio = api("core.envio.api")
    efeitos.PedidoDeOperacao(
        origem="conversas:turno:0001",
        acao=envio.ACAO_RESPOSTA,
        classe=efeitos.ClasseDoEfeito.CONVERSACIONAL,
        agregado=efeitos.RefAgregado(tipo=envio.AGREGADO_CONVERSA, id=uuid4()),
        revisao=0,
        versao=0,
        precondicoes={},
        versao_controle=0,
        destinatario=uuid4(),
        carga=b"{}",
    )


@pytest.mark.banco
def test_composto_roteia_conversacional_pela_classe(banco: Engine) -> None:
    """Achado A3 do #69: mesmo que uma conversacional de outro agregado chegasse à admissão (o
    registro já a recusa), o composto a manda ao conferente do controle, que a bloqueia."""
    from core.base.api import transacao
    from core.envio.tests.apoio import ConferenteComposto

    composto = ConferenteComposto()
    with transacao(banco, A) as tx:
        assert composto.conferir(tx, _conferencia("conversa", "conversacional", 0)) is None
        assert composto.conferir(tx, _conferencia("rascunho", "conversacional", 0)) == (
            "controle_mudou"
        )
        assert composto.conferir(tx, _conferencia("rascunho", "transacional", None)) is None
