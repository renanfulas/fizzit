from __future__ import annotations

from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from contracts.conta import (
    ContaDivergente,
    EmpresaRef,
    LocalEstoqueRef,
    LojaRef,
    MarcaRef,
    ReferenciaDaConta,
    TenantContext,
)
from contracts.examples import conta as exemplos

REFERENCIA: TypeAdapter[ReferenciaDaConta] = TypeAdapter(ReferenciaDaConta)


def test_referencias_do_exemplo_viram_o_tipo_certo() -> None:
    tipos = [type(REFERENCIA.validate_python(p)) for p in exemplos.REFERENCIAS]
    assert tipos == [EmpresaRef, MarcaRef, LojaRef, LocalEstoqueRef]


def test_contexto_aceita_referencia_da_propria_conta() -> None:
    contexto = TenantContext.model_validate(exemplos.CONTEXTO)
    loja = LojaRef.model_validate(exemplos.LOJA)
    assert contexto.conferir(loja) is loja


def test_mesmo_id_em_outra_conta_e_outra_referencia_e_e_recusado() -> None:
    contexto = TenantContext.model_validate(exemplos.CONTEXTO)
    loja = LojaRef.model_validate(exemplos.LOJA)
    alheia = LojaRef.model_validate(exemplos.LOJA_DE_OUTRA_CONTA)
    assert loja.id == alheia.id
    assert loja != alheia
    with pytest.raises(ContaDivergente) as erro:
        contexto.conferir(alheia)
    assert erro.value.esperado == "empresa-aaaa"
    assert erro.value.recebido == "empresa-bbbb"


def test_tipos_diferentes_com_mesmo_id_nao_sao_iguais() -> None:
    loja: object = LojaRef(tenant_id="empresa-aaaa", id="x-1")
    assert loja != MarcaRef(tenant_id="empresa-aaaa", id="x-1")


@pytest.mark.parametrize("motivo", sorted(exemplos.CONTEXTOS_INVALIDOS))
def test_contexto_invalido_e_recusado(motivo: str) -> None:
    payload: dict[str, Any] = exemplos.CONTEXTOS_INVALIDOS[motivo]
    with pytest.raises(ValidationError):
        TenantContext.model_validate(payload)


@pytest.mark.parametrize("motivo", sorted(exemplos.REFERENCIAS_INVALIDAS))
def test_referencia_invalida_e_recusada(motivo: str) -> None:
    with pytest.raises(ValidationError):
        REFERENCIA.validate_python(exemplos.REFERENCIAS_INVALIDAS[motivo])


def test_tipo_da_referencia_nao_pode_ser_trocado() -> None:
    with pytest.raises(ValidationError):
        LojaRef.model_validate({"tipo": "marca", "tenant_id": "empresa-aaaa", "id": "x-1"})


@pytest.mark.parametrize("fuso", ["UTC", "America/Sao_Paulo", "America/Argentina/Buenos_Aires"])
def test_fusos_iana_validos(fuso: str) -> None:
    assert TenantContext(tenant_id="empresa-aaaa", fuso_horario=fuso).fuso_horario == fuso


def test_contexto_e_referencias_sao_imutaveis_e_voltam_do_json() -> None:
    contexto = TenantContext.model_validate(exemplos.CONTEXTO)
    with pytest.raises(ValidationError):
        setattr(contexto, "tenant_id", "empresa-bbbb")  # noqa: B010
    assert TenantContext.model_validate_json(contexto.model_dump_json()) == contexto
    loja = LojaRef.model_validate(exemplos.LOJA)
    assert REFERENCIA.validate_json(loja.model_dump_json()) == loja
