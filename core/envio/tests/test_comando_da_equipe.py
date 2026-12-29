from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from contracts.conta import LojaRef
from contracts.pedido import (
    AcaoDoPedido,
    AtorDoComando,
    ComandoDoPedido,
    PedidoRef,
    TipoDeAtor,
)
from core.envio.api import ReferenciasDaEquipe

CONTA = "conta-aaaaaaaaaaaaaaaag"
PESSOA = "pessoa-um"
AGORA = datetime(2027, 1, 15, 12, 30, tzinfo=UTC)
VALIDADE = AGORA + timedelta(minutes=1)


def _comando(acao: AcaoDoPedido = AcaoDoPedido.INICIAR_PREPARO) -> ComandoDoPedido:
    return ComandoDoPedido(
        acao=acao,
        chave="toque-um",
        pedido=PedidoRef(tenant_id=CONTA, id="pedido-um"),
        loja=LojaRef(tenant_id=CONTA, id="loja-um"),
        revisao=2,
        versao_esperada=5,
        valida_ate=VALIDADE,
        ator=AtorDoComando(tipo=TipoDeAtor.EQUIPE, id=PESSOA),
    )


@pytest.fixture
def referencias() -> ReferenciasDaEquipe:
    return ReferenciasDaEquipe(bytes(range(32)))


def _resolver(
    referencias: ReferenciasDaEquipe,
    referencia: str,
    *,
    origem: bool = True,
    pessoa: str | None = PESSOA,
    acao: AcaoDoPedido = AcaoDoPedido.INICIAR_PREPARO,
    agora: datetime = AGORA,
) -> ComandoDoPedido | None:
    return referencias.resolver(
        referencia,
        origem_autenticada=origem,
        identidade_autenticada=pessoa,
        acao_esperada=acao,
        agora=agora,
    )


@pytest.mark.parametrize(
    "acao",
    [
        AcaoDoPedido.ACEITAR,
        AcaoDoPedido.RECUSAR,
        AcaoDoPedido.INICIAR_PREPARO,
        AcaoDoPedido.CANCELAR,
    ],
)
def test_preserva_conta_e_precondicoes_do_comando_em_cada_toque(
    referencias: ReferenciasDaEquipe, acao: AcaoDoPedido
) -> None:
    comando = _comando(acao)
    referencia = referencias.emitir(comando)
    assert _resolver(referencias, referencia, acao=acao) == comando
    assert _resolver(referencias, referencia, acao=acao) == comando


def test_exige_origem_e_identidade_autenticadas(referencias: ReferenciasDaEquipe) -> None:
    referencia = referencias.emitir(_comando())
    assert _resolver(referencias, referencia, origem=False) is None
    assert _resolver(referencias, referencia, pessoa=None) is None
    assert _resolver(referencias, referencia, pessoa="pessoa-dois") is None


def test_acao_do_callback_precisa_corresponder_a_assinada(
    referencias: ReferenciasDaEquipe,
) -> None:
    referencia = referencias.emitir(_comando(AcaoDoPedido.ACEITAR))
    assert _resolver(referencias, referencia, acao=AcaoDoPedido.INICIAR_PREPARO) is None


def test_referencia_vence_no_instante_da_validade(referencias: ReferenciasDaEquipe) -> None:
    referencia = referencias.emitir(_comando())
    assert _resolver(referencias, referencia, agora=VALIDADE - timedelta(microseconds=1))
    assert _resolver(referencias, referencia, agora=VALIDADE) is None


def test_referencia_alterada_nao_resolve_conta_ou_comando(referencias: ReferenciasDaEquipe) -> None:
    referencia = referencias.emitir(_comando())
    ultimo = "A" if referencia[-1] != "A" else "B"
    assert _resolver(referencias, referencia[:-1] + ultimo) is None


def test_corpo_de_outra_conta_exige_propria_assinatura(referencias: ReferenciasDaEquipe) -> None:
    conta = "conta-bbbbbbbbbbbbbbbbr"
    comando = _comando().model_copy(
        update={
            "pedido": PedidoRef(tenant_id=conta, id="pedido-um"),
            "loja": LojaRef(tenant_id=conta, id="loja-um"),
        }
    )
    versao, corpo, _ = referencias.emitir(comando).split(".")
    assinatura_da_primeira_conta = referencias.emitir(_comando()).split(".")[-1]
    assert _resolver(referencias, f"{versao}.{corpo}.{assinatura_da_primeira_conta}") is None


def test_segredo_de_outra_instalacao_nao_resolve_comando(
    referencias: ReferenciasDaEquipe,
) -> None:
    outra = ReferenciasDaEquipe(bytes(reversed(range(32))))
    assert _resolver(outra, referencias.emitir(_comando())) is None


@pytest.mark.parametrize("referencia", ["", "v2.eA.eA", "v1.%20.eA", "x" * 4096, "🙂"])
def test_referencia_fora_do_formato_e_negada(
    referencias: ReferenciasDaEquipe, referencia: str
) -> None:
    assert _resolver(referencias, referencia) is None


def test_emissor_recusa_comando_que_nao_e_da_equipe(referencias: ReferenciasDaEquipe) -> None:
    confirmar = _comando().model_copy(
        update={
            "acao": AcaoDoPedido.CONFIRMAR,
            "ator": AtorDoComando(tipo=TipoDeAtor.CLIENTE, id="contato-um"),
        }
    )
    with pytest.raises(ValueError, match="comando da equipe"):
        referencias.emitir(confirmar)


def test_exige_segredo_proprio_de_tamanho_suficiente() -> None:
    with pytest.raises(ValueError, match="chave de assinatura"):
        ReferenciasDaEquipe(b"")
