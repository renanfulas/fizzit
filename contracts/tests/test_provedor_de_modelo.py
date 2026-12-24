"""Porta do provedor de modelo v1 e o fake."""

from __future__ import annotations

from dataclasses import replace
from typing import Any

import pytest
from pydantic import ValidationError

from contracts.fakes.canal import CasoDeContrato
from contracts.fakes.provedor_de_modelo import (
    CHAMADA_FICTICIA,
    PROPOSTA_FICTICIA,
    USO_FICTICIO,
    ProvedorFalso,
    RoteiroEsgotado,
    casos_do_provedor,
    cenario_do_provedor_falso,
    pedido_ficticio,
)
from contracts.provedor_de_modelo import (
    ChamadasDoModelo,
    CodigoDaFalhaDoModelo,
    FalaDaLoja,
    FalaDoCliente,
    FalhaDoModelo,
    PedidoAoModelo,
    ProvedorDeModelo,
    RespostaDaFerramenta,
    RespostaDoModelo,
)

CASOS = casos_do_provedor()


@pytest.mark.parametrize("caso", CASOS, ids=lambda c: c.nome)
def test_fake_cumpre_o_contrato(caso: CasoDeContrato) -> None:
    caso.verificar(caso.executar(cenario_do_provedor_falso()))


def test_casos_reprovam_erro_com_a_cadeia_original() -> None:
    class ComCadeia:
        def completar(self, pedido: PedidoAoModelo) -> RespostaDoModelo:
            try:
                raise TimeoutError("corpo do pedido")
            except TimeoutError as erro:
                raise FalhaDoModelo(CodigoDaFalhaDoModelo.TEMPO_ESGOTADO) from erro

    cenario = replace(
        cenario_do_provedor_falso(), falhas={CodigoDaFalhaDoModelo.TEMPO_ESGOTADO: ComCadeia()}
    )
    caso = next(c for c in CASOS if c.nome.endswith("tempo_esgotado"))
    with pytest.raises(AssertionError):
        caso.verificar(caso.executar(cenario))


def test_roteiro_em_ordem() -> None:
    falso = ProvedorFalso((CHAMADA_FICTICIA,), PROPOSTA_FICTICIA)
    assert isinstance(falso, ProvedorDeModelo)
    pedido = pedido_ficticio()
    assert falso.completar(pedido).chamadas == (CHAMADA_FICTICIA,)
    assert falso.completar(pedido).proposta == PROPOSTA_FICTICIA
    with pytest.raises(RoteiroEsgotado):
        falso.completar(pedido)
    assert falso.pedidos == [pedido] * 3


def test_so_configuracao_errada_precisa_do_operador() -> None:
    precisam = {c for c in CodigoDaFalhaDoModelo if FalhaDoModelo(c).precisa_do_operador}
    assert precisam == {
        CodigoDaFalhaDoModelo.CREDENCIAL_RECUSADA,
        CodigoDaFalhaDoModelo.PEDIDO_RECUSADO,
    }


def test_resposta_e_proposta_ou_chamadas() -> None:
    comum: dict[str, Any] = {"modelo": "modelo-ficticio", "uso": USO_FICTICIO}
    for dados in (
        {},
        {"proposta": PROPOSTA_FICTICIA, "chamadas": (CHAMADA_FICTICIA,)},
        {"chamadas": (CHAMADA_FICTICIA, CHAMADA_FICTICIA)},
    ):
        with pytest.raises(ValidationError):
            RespostaDoModelo(**comum, **dados)


def test_fala_com_cartao_nao_chega_ao_modelo() -> None:
    for fala in (FalaDoCliente, FalaDaLoja):
        with pytest.raises(ValidationError) as erro:
            fala(texto="meu cartao 4111 1111 1111 1111")
        assert "4111" not in str(erro.value)


def test_conteudo_fora_do_repr() -> None:
    assert "segredo" not in repr(pedido_ficticio("segredo"))
    assert "torta" not in repr(CHAMADA_FICTICIA)


def test_limites_do_pedido_sao_obrigatorios() -> None:
    dados = pedido_ficticio().model_dump()
    for campo in ("modelo", "maximo_de_tokens", "prazo_em_segundos"):
        with pytest.raises(ValidationError):
            PedidoAoModelo.model_validate({k: v for k, v in dados.items() if k != campo})
    for prazo in (0, -1, float("inf"), float("nan")):
        with pytest.raises(ValidationError):
            pedido_ficticio().model_copy(update={"prazo_em_segundos": prazo})


def test_toda_chamada_tem_uma_resposta() -> None:
    fala = FalaDoCliente(texto="Tem torta?", transcrita=True)
    chamadas = ChamadasDoModelo(chamadas=(CHAMADA_FICTICIA,))
    resposta = RespostaDaFerramenta(chamada=CHAMADA_FICTICIA.id, conteudo="{}")
    pedido = pedido_ficticio()
    certo = pedido.model_copy(update={"mensagens": (fala, chamadas, resposta)})
    assert PedidoAoModelo.model_validate_json(certo.model_dump_json()) == certo
    for mensagens in (
        (fala, chamadas),
        (fala, resposta),
        (fala, chamadas, fala, resposta),
        (fala, chamadas, resposta, resposta),
        (fala, chamadas, resposta, chamadas, resposta),
    ):
        with pytest.raises(ValidationError):
            pedido.model_copy(update={"mensagens": mensagens})
