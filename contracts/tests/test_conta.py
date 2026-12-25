from __future__ import annotations

from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError

from contracts.conta import (
    PADRAO_DO_TENANT_ID,
    ContaDivergente,
    EmpresaRef,
    IdExterno,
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
    assert erro.value.esperado == "conta-aaaaaaaaaaaaaaaag"
    assert erro.value.recebido == "conta-bbbbbbbbbbbbbbbbr"


def test_tipos_diferentes_com_mesmo_id_nao_sao_iguais() -> None:
    loja: object = LojaRef(tenant_id="conta-aaaaaaaaaaaaaaaag", id="x-1")
    assert loja != MarcaRef(tenant_id="conta-aaaaaaaaaaaaaaaag", id="x-1")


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
        LojaRef.model_validate(
            {"tipo": "marca", "tenant_id": "conta-aaaaaaaaaaaaaaaag", "id": "x-1"}
        )


@pytest.mark.parametrize("fuso", ["UTC", "America/Sao_Paulo", "America/Argentina/Buenos_Aires"])
def test_fusos_iana_validos(fuso: str) -> None:
    assert (
        TenantContext(tenant_id="conta-aaaaaaaaaaaaaaaag", fuso_horario=fuso).fuso_horario == fuso
    )


def test_contexto_e_referencias_sao_imutaveis_e_voltam_do_json() -> None:
    contexto = TenantContext.model_validate(exemplos.CONTEXTO)
    with pytest.raises(ValidationError):
        setattr(contexto, "tenant_id", "conta-bbbbbbbbbbbbbbbbr")  # noqa: B010
    assert TenantContext.model_validate_json(contexto.model_dump_json()) == contexto
    loja = LojaRef.model_validate(exemplos.LOJA)
    assert REFERENCIA.validate_json(loja.model_dump_json()) == loja


def test_limites_aceitos_da_conta_e_do_id() -> None:
    contexto = TenantContext(tenant_id=exemplos.CONTA_NO_LIMITE, fuso_horario="UTC")
    assert contexto.tenant_id == exemplos.CONTA_NO_LIMITE
    for id_ in exemplos.IDS_VALIDOS:
        assert LojaRef(tenant_id="conta-aaaaaaaaaaaaaaaag", id=id_).id == id_


def test_formato_da_conta_no_json_schema_e_o_do_core() -> None:
    propriedade = TenantContext.model_json_schema()["properties"]["tenant_id"]
    assert propriedade["pattern"] == PADRAO_DO_TENANT_ID
    assert propriedade["maxLength"] == 64
    referencia = LojaRef.model_json_schema()["properties"]
    assert referencia["tenant_id"]["pattern"] == PADRAO_DO_TENANT_ID
    assert referencia["id"]["pattern"] == "^[A-Za-z0-9._:-]{1,128}$"


@pytest.mark.parametrize(
    "update",
    [
        {"tenant_id": "Empresa-AAAA"},
        {"tenant_id": "a" * 65},
        {"tenant_id": "conta-aaaaaaaaaaaaaaaag\x00"},
        {"fuso_horario": "-03:00"},
        {"extra": "x"},
    ],
    ids=["maiúscula", "65 caracteres", "NUL", "fuso", "campo extra"],
)
def test_model_copy_do_contexto_revalida(update: dict[str, Any]) -> None:
    contexto = TenantContext.model_validate(exemplos.CONTEXTO)
    with pytest.raises(ValidationError):
        contexto.model_copy(update=update)


@pytest.mark.parametrize(
    "update",
    [
        {"id": "loja\u200b-0001"},
        {"id": "loja 0001"},
        {"tenant_id": "EMPRESA-AAAA"},
        {"tipo": "marca"},
    ],
    ids=["U+200B", "espaço", "conta maiúscula", "troca de tipo"],
)
def test_model_copy_da_referencia_revalida(update: dict[str, Any]) -> None:
    loja = LojaRef.model_validate(exemplos.LOJA)
    with pytest.raises(ValidationError):
        loja.model_copy(update=update)


def test_model_copy_valido_e_model_construct_revalidam() -> None:
    loja = LojaRef.model_validate(exemplos.LOJA)
    assert loja.model_copy(update={"id": "loja-0002"}) == LojaRef(
        tenant_id="conta-aaaaaaaaaaaaaaaag", id="loja-0002"
    )
    assert LojaRef.model_construct(tenant_id="conta-aaaaaaaaaaaaaaaag", id="loja-0001") == loja
    with pytest.raises(ValidationError):
        LojaRef.model_construct(tenant_id="conta-aaaaaaaaaaaaaaaag", id="loja-0001\x00")
    with pytest.raises(ValidationError):
        TenantContext.model_construct(tenant_id="EMPRESA", fuso_horario="UTC")


@pytest.mark.parametrize(
    "valor",
    ["wamid.HBgLabc123==", "abc+def/ghi", "pessoa@example.com", "17841400000000000", "x" * 256],
)
def test_id_externo_aceita_ids_reais_de_provedor(valor: str) -> None:
    assert TypeAdapter(IdExterno).validate_python(valor) == valor


@pytest.mark.parametrize("valor", ["", "com espaco", "nul\x00", "invisivel​", "x" * 257, "fim\n"])
def test_id_externo_recusa_espaco_controle_e_invisivel(valor: str) -> None:
    with pytest.raises(ValidationError):
        TypeAdapter(IdExterno).validate_python(valor)
