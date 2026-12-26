"""Formato do id de conta (ADR-105): o que o contrato aceita e o que o verificador pega."""

from __future__ import annotations

import pytest
from pydantic import TypeAdapter, ValidationError

from contracts.conta import (
    ALFABETO_DO_ID_DE_CONTA,
    TenantId,
    id_de_conta_valido,
    verificador_do_id_de_conta,
)
from contracts.fakes.conta import id_de_conta_ficticio

ID = TypeAdapter(TenantId)
CORPO = "7k3m9q2x5tbv8nhd"  # fictício
VALIDO = "conta-" + CORPO + verificador_do_id_de_conta(CORPO)


@pytest.mark.parametrize(
    "valor",
    [VALIDO, "conta-aaaaaaaaaaaaaaaag", id_de_conta_ficticio(0), "quarentena-celula-a"],
)
def test_aceita_o_id_no_formato(valor: str) -> None:
    assert ID.validate_python(valor) == valor


@pytest.mark.parametrize(
    "valor",
    [
        "empresa-xxxx",
        "maria-souza",
        "conta-aaaaaaaaaaaaaaaa0",  # verificador errado
        "conta-aaaaaaaaaaaaaaag",  # curto
        "conta-aaaaaaaaaaaaaaaaag",  # longo
        "conta-iloubbbbbbbbbbbbb",  # letras fora do alfabeto
        VALIDO.upper(),
        VALIDO + "\n",
        "quarentena-",
        "quarentena-" + "a" * 54,
        "",
    ],
)
def test_recusa_fora_do_formato(valor: str) -> None:
    assert not id_de_conta_valido(valor)
    with pytest.raises(ValidationError):
        ID.validate_python(valor)


def test_verificador_pega_a_troca_de_um_caractere() -> None:
    inicio = len("conta-")
    for posicao in range(inicio, len(VALIDO)):
        for outro in ALFABETO_DO_ID_DE_CONTA:
            if outro != VALIDO[posicao]:
                assert not id_de_conta_valido(VALIDO[:posicao] + outro + VALIDO[posicao + 1 :])


def test_verificador_pega_a_troca_de_vizinhos_menos_zero_com_z() -> None:
    """Todos os pares do alfabeto, nas duas paridades de posição."""
    escapou = set()
    for a in ALFABETO_DO_ID_DE_CONTA:
        for b in ALFABETO_DO_ID_DE_CONTA:
            if a == b:
                continue
            for antes, depois in ((CORPO[:4], CORPO[6:]), (CORPO[:5], CORPO[7:])):
                if verificador_do_id_de_conta(antes + a + b + depois) == verificador_do_id_de_conta(
                    antes + b + a + depois
                ):
                    escapou.add(frozenset((a, b)))
    assert escapou == {frozenset(("0", "z"))}
