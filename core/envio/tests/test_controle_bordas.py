"""Bordas do controle bot/humano da C0.6, além dos testes de aceite (`test_controle.py`).

- `PedidoDeResposta` recusa versão fora do formato e não mostra a carga no `repr`.
- `devolver_ao_bot` com o bot no controle não muda a versão.
- `ConferenteDoControle` só aceita o agregado de conversa, com versão de controle, na conta da
  transação, com o bot e na versão atual; o resto é `controle_mudou` (falha fechada).
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from uuid import uuid4

import pytest
from sqlalchemy import Engine

from core.efeitos.api import ClasseDoEfeito, Conferencia, RefAgregado
from core.envio.api import (
    AGREGADO_CONVERSA,
    ConferenteDoControle,
    Controle,
    PedidoDeResposta,
    assumir,
    devolver_ao_bot,
    estado_do_controle,
)
from core.envio.tests.apoio import A, engine_curto, limpar_core


def test_pedido_de_resposta_recusa_versao_e_esconde_a_carga() -> None:
    for versao in (-1, True, 2**63):
        with pytest.raises(ValueError):
            PedidoDeResposta(
                conversa_id=uuid4(),
                origem="conversas:turno:0001",
                destinatario=uuid4(),
                versao_controle=versao,
                carga=b"x",
            )
    pedido = PedidoDeResposta(
        conversa_id=uuid4(),
        origem="conversas:turno:0001",
        destinatario=uuid4(),
        versao_controle=0,
        carga=b"Cliente Teste MARCADOR-0001",
    )
    assert "MARCADOR" not in repr(pedido)
    assert "MARCADOR" not in str(pedido)


@pytest.fixture
def banco_envio(engine_admin: Engine, engine_app: Engine) -> Iterator[Engine]:
    limpar_core(engine_admin)
    engine = engine_curto(engine_app)
    yield engine
    engine.dispose()


def _conferencia(conversa: Any, versao: int | None, **ajustes: Any) -> Conferencia:
    valores: dict[str, Any] = {
        "conta": A,
        "operacao_id": uuid4(),
        "acao": "enviar_mensagem",
        "classe": ClasseDoEfeito.CONVERSACIONAL,
        "agregado": RefAgregado(tipo=AGREGADO_CONVERSA, id=conversa),
        "revisao": 0,
        "versao": 0,
        "precondicoes": {},
        "versao_controle": versao,
    }
    valores.update(ajustes)
    return Conferencia(**valores)


@pytest.mark.banco
def test_devolver_ao_bot_com_o_bot_nao_muda_a_versao(banco_envio: Engine) -> None:
    from core.base.api import transacao

    conversa = uuid4()
    with transacao(banco_envio, A) as tx:
        estado = devolver_ao_bot(tx, conversa)
        assert (estado.controle, estado.versao) == (Controle.BOT, 0)
        assert estado_do_controle(tx, conversa) == estado


@pytest.mark.banco
def test_conferente_falha_fechado(banco_envio: Engine) -> None:
    from core.base.api import transacao

    conferente = ConferenteDoControle()
    conversa = uuid4()
    with transacao(banco_envio, A) as tx:
        assert conferente.conferir(tx, _conferencia(conversa, 0)) is None
        assert conferente.conferir(tx, _conferencia(conversa, 1)) == "controle_mudou"
        assert (
            conferente.conferir(
                tx,
                _conferencia(
                    conversa, None, classe=ClasseDoEfeito.TRANSACIONAL, versao_controle=None
                ),
            )
            == "controle_mudou"
        )
        outro = _conferencia(conversa, 0, agregado=RefAgregado(tipo="rascunho", id=conversa))
        assert conferente.conferir(tx, outro) == "controle_mudou"
        assert conferente.conferir(tx, _conferencia(conversa, 0, conta="empresa-bbbb")) == (
            "controle_mudou"
        )
        humano = assumir(tx, conversa)
        assert conferente.conferir(tx, _conferencia(conversa, humano.versao)) == "controle_mudou"
        bot = devolver_ao_bot(tx, conversa)
        assert conferente.conferir(tx, _conferencia(conversa, bot.versao)) is None
