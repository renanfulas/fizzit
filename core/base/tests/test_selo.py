"""O que se sela com a parte pública só abre com a privada e no mesmo contexto (ADR-136)."""

from __future__ import annotations

import os
import pickle

import pytest

from core.base.api import ChaveDoSelo, CifraIlegivel, SeloPublico

DADO, ONDE = b"marcador-pessoal", b"linha-1"


def test_sela_com_a_publica_e_abre_so_com_a_privada_no_mesmo_contexto() -> None:
    chave = ChaveDoSelo(os.urandom(32))
    publico = SeloPublico(bytes(chave.publico))
    selado = publico.selar(DADO, associado=ONDE)
    assert DADO not in selado and publico.selar(DADO, associado=ONDE) != selado
    assert chave.abrir(selado, associado=ONDE) == DADO
    outra = ChaveDoSelo(os.urandom(32))
    alterado = selado[:5] + bytes([selado[5] ^ 1]) + selado[6:]
    for tentativa, quem, onde in (
        (selado, chave, b"linha-2"),
        (selado, outra, ONDE),
        (selado[:-1], chave, ONDE),
        (b"", chave, ONDE),
        (bytes(len(selado)), chave, ONDE),
        (selado[:1] + bytes(len(selado) - 1), chave, ONDE),
        (alterado, chave, ONDE),
    ):
        with pytest.raises(CifraIlegivel):
            quem.abrir(tentativa, associado=onde)


def test_a_parte_publica_nao_abre_e_a_privada_nao_aparece() -> None:
    material = b"0123456789abcdef0123456789abcdef"
    chave = ChaveDoSelo(material)
    assert not hasattr(chave.publico, "abrir")
    assert material.decode() not in repr(chave) + str(chave)
    with pytest.raises(TypeError):
        pickle.dumps(chave)
    with pytest.raises(ValueError):
        ChaveDoSelo(b"curta")
    with pytest.raises(ValueError):
        SeloPublico(b"curta")
