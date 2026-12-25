"""Adaptador da cifra da quarentena sobre a cifra por conta de `core/base` (C0.4b, ADR-57)."""

from __future__ import annotations

import os

import pytest

from core.base.api import (
    ChaveDeOutraConta,
    CifraIlegivel,
    chave_da_conta,
    cifrar,
    criar_chave_da_conta,
)
from core.entrada.api import CifraDaQuarentenaPorChave, conta_da_quarentena

CELULA = "celula-0001"


class _Cofre:
    def __init__(self) -> None:
        self.guardadas: dict[str, bytes] = {}

    def ler(self, conta: str) -> bytes | None:
        return self.guardadas.get(conta)

    def gravar_se_ausente(self, conta: str, embrulhada: bytes) -> bool:
        if conta in self.guardadas:
            return False
        self.guardadas[conta] = embrulhada
        return True

    def apagar(self, conta: str) -> None:
        self.guardadas.pop(conta, None)


def test_cifra_com_a_chave_dedicada_da_quarentena_e_nao_abre_com_outra() -> None:
    cofre, mestra = _Cofre(), os.urandom(32)
    reservada = conta_da_quarentena(CELULA)
    for conta in (reservada, "conta-aaaaaaaaaaaaaaaag"):
        criar_chave_da_conta(cofre, mestra, conta)
    chave = chave_da_conta(cofre, mestra, reservada)
    cifra = CifraDaQuarentenaPorChave(chave, celula=CELULA)

    corpo = b'{"content": "Cliente Teste"}'
    cifrado = cifra.cifrar(corpo)
    assert corpo not in cifrado and cifra.decifrar(cifrado) == corpo
    assert cifra.cifrar(corpo) != cifrado  # nonce novo a cada cifragem
    assert "Cliente" not in repr(cifra)

    # Chave de conta real não serve à quarentena, nem a de outra célula.
    with pytest.raises(ChaveDeOutraConta):
        CifraDaQuarentenaPorChave(
            chave_da_conta(cofre, mestra, "conta-aaaaaaaaaaaaaaaag"), celula=CELULA
        )
    with pytest.raises(ChaveDeOutraConta):
        CifraDaQuarentenaPorChave(chave, celula="celula-0002")
    # O cifrado da quarentena não abre como outro dado da mesma chave, e vice-versa.
    with pytest.raises(CifraIlegivel):
        cifra.decifrar(cifrar(chave, corpo, associado=b"outro/contexto"))
    adulterado = cifrado[:-1] + bytes([cifrado[-1] ^ 1])
    with pytest.raises(CifraIlegivel):
        cifra.decifrar(adulterado)
