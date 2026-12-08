from __future__ import annotations

import json
from typing import Any

import pytest
from pydantic import BaseModel, ValidationError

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
    # Money.model_construct revalida; só a implementação crua do BaseModel monta o valor
    # impossível, e é isso que o teste quer.
    real = Money(centavos=100, moeda=Moeda.BRL)
    outra = BaseModel.model_construct.__func__(Money, centavos=100, moeda="USD")  # type: ignore[attr-defined]
    with pytest.raises(MoedasDiferentes):
        real.somar(outra)
    with pytest.raises(MoedasDiferentes):
        real.subtrair(outra)


@pytest.mark.parametrize(
    "update",
    [
        {"centavos": 1.5},
        {"centavos": 10.0},
        {"centavos": True},
        {"centavos": "100"},
        {"centavos": CENTAVOS_MAXIMO + 1},
        {"moeda": "XXX"},
        {"reais": 1},
    ],
    ids=["float", "float inteiro", "bool", "texto", "acima do bigint", "moeda", "campo extra"],
)
def test_model_copy_com_update_revalida(update: dict[str, Any]) -> None:
    valor = Money(centavos=100, moeda=Moeda.BRL)
    with pytest.raises(ValidationError):
        valor.model_copy(update=update)


def test_model_copy_valido_devolve_money_novo() -> None:
    valor = Money(centavos=100, moeda=Moeda.BRL)
    copia = valor.model_copy(update={"centavos": 250})
    assert copia == Money(centavos=250, moeda=Moeda.BRL)
    assert type(copia.centavos) is int
    assert valor.model_copy() == valor
    assert valor.model_copy(deep=True) == valor


@pytest.mark.parametrize(
    "valores",
    [{"centavos": 1.5, "moeda": "BRL"}, {"centavos": 100}, {"centavos": 100, "moeda": "USD"}],
    ids=["float", "sem moeda", "moeda fora do enum"],
)
def test_model_construct_revalida(valores: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Money.model_construct(**valores)


def test_model_construct_valido() -> None:
    assert Money.model_construct(centavos=100, moeda=Moeda.BRL) == Money.zero(Moeda.BRL).somar(
        Money(centavos=100, moeda=Moeda.BRL)
    )
