"""Modelos do status de entrega v1 (ADR-116)."""

from __future__ import annotations

from typing import Any

import pytest
from pydantic import ValidationError

from contracts.canal import DeliveryStatus, Recibo
from contracts.classificacao import ClasseDeDado, classe_do_campo
from contracts.examples import status_de_entrega as ex
from contracts.status_de_entrega import ConsultaDeStatus, StatusLido


@pytest.mark.parametrize("dados", [ex.CONSULTA, ex.CONSULTA_SEM_CONVERSA])
def test_consulta_dos_exemplos(dados: dict[str, Any]) -> None:
    assert ConsultaDeStatus.model_validate(dados).id_externo == "90017"


@pytest.mark.parametrize("dados", ex.CONSULTAS_INVALIDAS.values(), ids=ex.CONSULTAS_INVALIDAS)
def test_consulta_invalida(dados: dict[str, Any]) -> None:
    with pytest.raises(ValidationError) as erro:
        ConsultaDeStatus.model_validate(dados)
    assert "input_value" not in str(erro.value)


@pytest.mark.parametrize(
    "dados",
    [ex.ENVIADA, ex.ENTREGUE, ex.FALHOU, ex.FALHOU_SEM_CODIGO, ex.INDETERMINADO],
)
def test_respostas_dos_exemplos(dados: dict[str, Any]) -> None:
    lido = StatusLido.model_validate(dados)
    assert StatusLido.model_validate(lido.model_dump()) == lido


@pytest.mark.parametrize("dados", ex.RESPOSTAS_INVALIDAS.values(), ids=ex.RESPOSTAS_INVALIDAS)
def test_resposta_invalida(dados: dict[str, Any]) -> None:
    with pytest.raises(ValidationError) as erro:
        StatusLido.model_validate(dados)
    assert "input_value" not in str(erro.value)


def test_atalhos() -> None:
    assert StatusLido.indeterminado().status is None
    assert StatusLido.falhou().codigo_erro is None
    assert StatusLido.falhou("131047").codigo_erro == "131047"


def test_copia_revalida() -> None:
    with pytest.raises(ValidationError):
        StatusLido.falhou("131047").model_copy(update={"status": DeliveryStatus.ENVIADA})


def test_o_id_externo_e_dado_pessoal_e_nao_aparece() -> None:
    consulta = ConsultaDeStatus.model_validate(ex.CONSULTA)
    assert classe_do_campo(ConsultaDeStatus, "id_externo") is ClasseDeDado.PESSOAL
    assert consulta.id_externo not in repr(consulta)
    assert consulta.id_externo not in str(consulta)


def test_codigo_lido_cabe_no_recibo() -> None:
    recibo = Recibo.model_validate(
        {
            "chave_idempotencia": "chave-0001",
            "canal": ex.CANAL,
            "id_externo": "90017",
            "status": "enviada",
            "atualizado_em": "2027-01-04T12:00:00+00:00",
        }
    )
    lido = StatusLido.model_validate(ex.FALHOU)
    assert lido.status is not None
    avancado = recibo.avancar(lido.status, recibo.atualizado_em, lido.codigo_erro)
    assert (avancado.status, avancado.codigo_erro) == (DeliveryStatus.FALHOU, "131047")
