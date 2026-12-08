from __future__ import annotations

import json
from typing import Any

import pytest
from pydantic import ValidationError

from contracts.dinheiro import CENTAVOS_MAXIMO, Moeda, MoedasDiferentes, Money
from contracts.examples import dinheiro as exemplos


def test_caminho_feliz_do_exemplo() -> None:
    preco = Money.model_validate(exemplos.PRECO)
    desconto = Money.model_validate(exemplos.DESCONTO)
    assert preco.somar(desconto) == Money.model_validate(exemplos.TOTAL_ESPERADO)
    assert preco.subtrair(preco) == Money.zero(Moeda.BRL)


@pytest.mark.parametrize("motivo", sorted(exemplos.INVALIDOS))
def test_payload_invalido_e_recusado(motivo: str) -> None:
    payload: dict[str, Any] = exemplos.INVALIDOS[motivo]
    with pytest.raises(ValidationError):
        Money.model_validate(payload)
    with pytest.raises(ValidationError):
        Money.model_validate_json(json.dumps(payload))


def test_float_recusado_tambem_no_construtor() -> None:
    with pytest.raises(ValidationError):
        Money(centavos=10.0, moeda=Moeda.BRL)  # type: ignore[arg-type]


def test_ida_e_volta_em_json_preserva_inteiro() -> None:
    valor = Money(centavos=4290, moeda=Moeda.BRL)
    texto = valor.model_dump_json()
    assert texto == '{"centavos":4290,"moeda":"BRL"}'
    assert Money.model_validate_json(texto) == valor


def test_imutavel() -> None:
    valor = Money(centavos=100, moeda=Moeda.BRL)
    with pytest.raises(ValidationError):
        setattr(valor, "centavos", 200)  # noqa: B010


def test_soma_que_estoura_o_bigint_falha() -> None:
    maximo = Money(centavos=CENTAVOS_MAXIMO, moeda=Moeda.BRL)
    with pytest.raises(ValidationError):
        maximo.somar(Money(centavos=1, moeda=Moeda.BRL))


def test_moedas_diferentes_nao_se_misturam() -> None:
    # Só BRL existe na v1; a guarda protege contra moeda que entrar no enum depois.
    real = Money(centavos=100, moeda=Moeda.BRL)
    outra = Money.model_construct(centavos=100, moeda="USD")
    with pytest.raises(MoedasDiferentes):
        real.somar(outra)
    with pytest.raises(MoedasDiferentes):
        real.subtrair(outra)
