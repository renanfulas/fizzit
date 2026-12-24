"""Bordas da cifra por conta (C0.4b): nonce, adulteração, contexto, cofre e chave mestra.

Complementa os aceites de `test_cifra.py` sem banco. Dados fictícios montados em tempo de execução.
"""

from __future__ import annotations

import os
import pickle
import secrets
import time

import pytest

from core.base.api import (
    ChaveDaConta,
    ChaveDaContaAusente,
    ChaveJaExiste,
    ChaveMestraInvalida,
    CifraIlegivel,
    SemConta,
    chave_da_conta,
    chave_do_indice,
    cifrar,
    criar_chave_da_conta,
    decifrar,
)

A, B = "conta-aaaaaaaaaaaaaaaag", "conta-bbbbbbbbbbbbbbbbr"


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


class _CofreQuePerdeACorrida(_Cofre):
    """Outro processo grava a chave da conta entre a leitura e a gravação deste."""

    def gravar_se_ausente(self, conta: str, embrulhada: bytes) -> bool:
        outra = os.urandom(len(embrulhada))
        super().gravar_se_ausente(conta, outra)
        return super().gravar_se_ausente(conta, embrulhada)


def _dado() -> bytes:
    return ("Cliente Teste " + secrets.token_hex(4)).encode()


@pytest.fixture
def chave() -> ChaveDaConta:
    cofre, mestra = _Cofre(), os.urandom(32)
    criar_chave_da_conta(cofre, mestra, A)
    return chave_da_conta(cofre, mestra, A)


def test_nonce_nunca_se_repete_na_mesma_chave(chave: ChaveDaConta) -> None:
    dado = _dado()
    cifrados = [cifrar(chave, dado, associado=b"") for _ in range(2000)]
    nonces = {c[1:13] for c in cifrados}
    assert len(nonces) == len(cifrados)
    assert all(decifrar(chave, c, associado=b"") == dado for c in cifrados[:10])


def test_qualquer_byte_adulterado_nao_abre(chave: ChaveDaConta) -> None:
    cifrado = cifrar(chave, _dado(), associado=b"")
    for posicao in range(len(cifrado)):
        estragado = bytearray(cifrado)
        estragado[posicao] ^= 0x80
        with pytest.raises(CifraIlegivel):
            decifrar(chave, bytes(estragado), associado=b"")
    with pytest.raises(CifraIlegivel):
        decifrar(chave, cifrado + b"\x00", associado=b"")
    with pytest.raises(CifraIlegivel):
        decifrar(chave, cifrado[:29], associado=b"")


def test_contexto_diferente_nao_abre(chave: ChaveDaConta) -> None:
    dado = _dado()
    cifrado = cifrar(chave, dado, associado=b"linha-1/nome")
    assert decifrar(chave, cifrado, associado=b"linha-1/nome") == dado
    for outro in (b"", b"linha-2/nome", b"linha-1/endereco"):
        with pytest.raises(CifraIlegivel):
            decifrar(chave, cifrado, associado=outro)


def test_dado_vazio_cifra_e_abre(chave: ChaveDaConta) -> None:
    assert decifrar(chave, cifrar(chave, b"", associado=b""), associado=b"") == b""


def test_cofre_sem_a_chave_e_corrida_na_criacao() -> None:
    mestra = os.urandom(32)
    with pytest.raises(ChaveDaContaAusente):
        chave_da_conta(_Cofre(), mestra, A)
    with pytest.raises(ChaveJaExiste):
        criar_chave_da_conta(_CofreQuePerdeACorrida(), mestra, A)


def test_dupla_criacao_nao_mexe_em_outra_conta() -> None:
    cofre, mestra = _Cofre(), os.urandom(32)
    criar_chave_da_conta(cofre, mestra, A)
    criar_chave_da_conta(cofre, mestra, B)
    antes = dict(cofre.guardadas)
    for conta in (A, B):
        with pytest.raises(ChaveJaExiste):
            criar_chave_da_conta(cofre, mestra, conta)
    assert cofre.guardadas == antes


def test_embrulho_adulterado_ou_truncado_nao_abre() -> None:
    cofre, mestra = _Cofre(), os.urandom(32)
    criar_chave_da_conta(cofre, mestra, A)
    embrulhada = cofre.guardadas[A]
    for estragado in (embrulhada[:-1], embrulhada[:5], b"", bytes([2]) + embrulhada[1:]):
        cofre.guardadas[A] = estragado
        with pytest.raises(CifraIlegivel):
            chave_da_conta(cofre, mestra, A)


def test_mestra_e_conta_invalidas_falham_sem_mostrar_a_chave() -> None:
    curta = os.urandom(16)
    with pytest.raises(ChaveMestraInvalida) as erro:
        criar_chave_da_conta(_Cofre(), curta, A)
    assert curta.hex() not in str(erro.value)
    for conta in ("", "Empresa XXXX", " conta-aaaaaaaaaaaaaaaag"):
        with pytest.raises(SemConta):
            criar_chave_da_conta(_Cofre(), os.urandom(32), conta)


def test_chave_nao_se_serializa(chave: ChaveDaConta) -> None:
    with pytest.raises(TypeError):
        pickle.dumps(chave)


def test_versao_do_indice_fora_da_faixa(chave: ChaveDaConta) -> None:
    for versao in (0, -1, 0x10000, True):
        with pytest.raises(ValueError):
            chave_do_indice(chave, versao=versao)
    assert chave_do_indice(chave, versao=0xFFFF) != chave_do_indice(chave)


def test_cifra_de_texto_longo_em_tempo_linear(chave: ChaveDaConta) -> None:
    dado = b"x" * 200_000
    inicio = time.perf_counter()
    assert decifrar(chave, cifrar(chave, dado, associado=b""), associado=b"") == dado
    assert time.perf_counter() - inicio < 1.0
