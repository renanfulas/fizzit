from __future__ import annotations

import pytest
from pydantic import ValidationError

from contracts.conta import ContaDivergente, LojaRef
from contracts.fakes.conta import FUSO_PADRAO, conta_ficticia


def test_conta_de_uma_loja_nasce_com_um_de_cada() -> None:
    conta = conta_ficticia()
    assert conta.contexto.tenant_id == "conta-aaaaaaaaaaaaaaaag"
    assert conta.contexto.fuso_horario == FUSO_PADRAO
    assert len(conta.lojas) == 1
    assert len(conta.locais_estoque) == 1
    for referencia in (conta.empresa, conta.marca, *conta.lojas, *conta.locais_estoque):
        assert conta.contexto.conferir(referencia) is referencia


def test_ids_sao_deterministicos_e_unicos() -> None:
    conta = conta_ficticia(lojas=2)
    assert conta == conta_ficticia(lojas=2)
    ids = [r.id for r in (conta.empresa, conta.marca, *conta.lojas, *conta.locais_estoque)]
    assert len(ids) == len(set(ids)) == 6


def test_contas_diferentes_nao_compartilham_id_e_se_recusam() -> None:
    aaaa = conta_ficticia("conta-aaaaaaaaaaaaaaaag")
    bbbb = conta_ficticia("conta-bbbbbbbbbbbbbbbbr")
    assert aaaa.lojas[0].id != bbbb.lojas[0].id
    with pytest.raises(ContaDivergente):
        aaaa.contexto.conferir(bbbb.lojas[0])


def test_erros_do_fake() -> None:
    with pytest.raises(ValueError):
        conta_ficticia(lojas=0)
    with pytest.raises(ValidationError):
        conta_ficticia("")
    with pytest.raises(ValidationError):
        conta_ficticia(fuso_horario="-03:00")
    with pytest.raises(ValidationError):
        conta_ficticia("Empresa-AAAA")
    with pytest.raises(ValidationError):
        conta_ficticia("a" * 65)


def test_ids_do_fake_cumprem_o_formato_do_contrato() -> None:
    conta = conta_ficticia("conta-bbbbbbbbbbbbbbbbr", lojas=3)
    for referencia in (conta.empresa, conta.marca, *conta.lojas, *conta.locais_estoque):
        assert LojaRef.model_validate({"tenant_id": referencia.tenant_id, "id": referencia.id})
