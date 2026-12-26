"""Achado M1 da revisão de segurança da C0.4b: a chave da conta não muda de conta.

- `ChaveDaConta` e `_Segredo` recusam atribuir e apagar atributo depois do `__init__`, inclusive
  atributo novo (`__slots__` sozinho não impede reatribuir `_conta`).
- A conta entra na derivação da chave do dado (HKDF): mesmo burlando a guarda com
  `object.__setattr__`, a chave adulterada cifra algo que nem a chave real de origem nem a do
  destino abrem, e o índice cego sai diferente dos dois.
"""

from __future__ import annotations

import os

import pytest
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from core.base.api import (
    ChaveDaConta,
    CifraIlegivel,
    chave_da_conta,
    chave_do_indice,
    cifrar,
    criar_chave_da_conta,
    decifrar,
)
from core.base.dominio import cifra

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


def _chaves() -> tuple[ChaveDaConta, ChaveDaConta]:
    cofre, mestra = _Cofre(), os.urandom(32)
    criar_chave_da_conta(cofre, mestra, A)
    criar_chave_da_conta(cofre, mestra, B)
    return chave_da_conta(cofre, mestra, A), chave_da_conta(cofre, mestra, B)


@pytest.mark.parametrize("atributo", ["_conta", "_material", "_dado", "conta", "outro", "__x"])
def test_chave_da_conta_nao_aceita_atribuir_nem_apagar(atributo: str) -> None:
    chave_a, chave_b = _chaves()
    valores: dict[str, object] = {
        "_conta": B,
        "_material": chave_b._material,
        "_dado": chave_b._dado,
    }
    with pytest.raises(AttributeError):
        setattr(chave_a, atributo, valores.get(atributo, B))
    with pytest.raises(AttributeError):
        delattr(chave_a, atributo)
    assert chave_a.conta == A
    texto = b"dado ficticio"
    assert decifrar(chave_a, cifrar(chave_a, texto, associado=b""), associado=b"") == texto


def test_reatribuir_conta_como_no_achado_e_recusado() -> None:
    chave_a, _ = _chaves()
    with pytest.raises(AttributeError):
        chave_a._conta = B
    assert chave_a.conta == A


@pytest.mark.parametrize("atributo", ["_valor", "outro"])
def test_segredo_nao_aceita_atribuir_nem_apagar(atributo: str) -> None:
    valor = os.urandom(32)
    segredo = cifra._Segredo(valor)
    with pytest.raises(AttributeError):
        setattr(segredo, atributo, os.urandom(32))
    with pytest.raises(AttributeError):
        delattr(segredo, atributo)
    assert segredo._valor == valor


def test_conta_adulterada_por_object_setattr_nao_abre_em_lugar_nenhum() -> None:
    """Prova o dado associado e a derivação do índice, não a conta no HKDF da chave de dado.

    O dado associado já leva a conta e o índice já a tinha no `info`: este teste passaria mesmo sem
    a conta no `info` da chave de dado. Essa prova direta é
    `test_conta_no_hkdf_da_chave_de_dado_muda_o_cifrado_com_mesmo_nonce_e_mesmo_associado`.
    """
    cofre, mestra = _Cofre(), os.urandom(32)
    criar_chave_da_conta(cofre, mestra, A)
    criar_chave_da_conta(cofre, mestra, B)
    chave_a, chave_b = chave_da_conta(cofre, mestra, A), chave_da_conta(cofre, mestra, B)
    indice_a, indice_b = chave_do_indice(chave_a), chave_do_indice(chave_b)
    adulterada = chave_da_conta(cofre, mestra, A)
    # Fora do modelo de ameaça (README): burla a guarda de propósito, como no achado.
    object.__setattr__(adulterada, "_conta", B)
    assert adulterada.conta == B
    texto = b"dado ficticio"
    for associado in (b"", b"contatos/linha/telefone"):
        cifrado = cifrar(adulterada, texto, associado=associado)
        for real in (chave_a, chave_b):
            with pytest.raises(CifraIlegivel):
                decifrar(real, cifrado, associado=associado)
        # Nem o que a chave real de A ou de B cifrou abre com a adulterada.
        for real in (chave_a, chave_b):
            with pytest.raises(CifraIlegivel):
                decifrar(adulterada, cifrar(real, texto, associado=associado), associado=associado)
    assert chave_do_indice(adulterada) not in (indice_a, indice_b)


def test_conta_no_hkdf_da_chave_de_dado_muda_o_cifrado_com_mesmo_nonce_e_mesmo_associado(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Prova direta da conta no `info` do HKDF: só a chave de dado difere, nada mais.

    Mesmo material, mesmo texto, mesmo nonce fixado e mesmo dado associado (passado direto a
    `_selar`, para a conta do dado associado não mascarar a do HKDF): se os cifrados diferem, foi
    a chave.
    """
    material = os.urandom(32)
    chave_a = cifra._nova_chave(A, cifra._Segredo(material))
    chave_b = cifra._nova_chave(B, cifra._Segredo(material))
    monkeypatch.setattr(os, "urandom", lambda tamanho: b"\x07" * tamanho)
    associado = b"mesmo/dado/associado"
    texto = b"dado ficticio"
    cifrado_a = cifra._selar(chave_a._dado, texto, associado)
    cifrado_b = cifra._selar(chave_b._dado, texto, associado)
    assert cifrado_a[:13] == cifrado_b[:13]  # versão e nonce iguais
    assert cifrado_a != cifrado_b
    # Controle: a mesma conta e o mesmo nonce dão o mesmo cifrado (a diferença acima é da conta).
    outra_a = cifra._nova_chave(A, cifra._Segredo(material))
    assert cifra._selar(outra_a._dado, texto, associado) == cifrado_a


def test_conta_entra_na_derivacao_da_chave_do_dado() -> None:
    """Mesmo material em outra conta deriva outra chave de dado, além do dado associado."""
    chave_a, _ = _chaves()
    material = chave_a._material._valor
    forcada_b = cifra._nova_chave(B, cifra._Segredo(material))
    associado = b"tabela/linha/campo"
    cifrado = cifrar(forcada_b, b"dado ficticio", associado=associado)
    # A chave de dado de A, com o dado associado que B usou, não abre: a conta muda a chave.
    aead_de_a = AESGCM(cifra._hkdf(material, cifra._info_do_dado(A)))
    with pytest.raises(InvalidTag):
        aead_de_a.decrypt(cifrado[1:13], cifrado[13:], cifra._aad_do_dado(forcada_b, associado))
    assert cifra._info_do_dado(A) != cifra._info_do_dado(B)
    # E a de B, derivada com a conta B, abre (a derivação é a que o módulo usa).
    aead_de_b = AESGCM(cifra._hkdf(material, cifra._info_do_dado(B)))
    assert aead_de_b.decrypt(
        cifrado[1:13], cifrado[13:], cifra._aad_do_dado(forcada_b, associado)
    ) == (b"dado ficticio")
