"""Selo de sentido único: um processo sela com a parte pública, e só o dono da privada abre.

É como a página pública entrega o e-mail de quem paga ao atendimento sem ter a chave da conta
(ADR-136). X25519 com par efêmero por selo, HKDF-SHA256 e AES-256-GCM. Regra pura, sem banco e sem
log; mensagem de exceção nunca traz dado, chave nem selado.

Formato: versão (1 byte), pública efêmera (32), nonce (12) e o cifrado com a etiqueta (16). O selo
não diz quem selou: quem abre confere o conteúdo.
"""

from __future__ import annotations

import os
from typing import NoReturn, final

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from core.base.dominio.cifra import CifraIlegivel

_VERSAO = b"\x01"
_CHAVE = 32
_NONCE = 12
_INICIO = 1 + _CHAVE + _NONCE
_MINIMO = _INICIO + 16
_INFO = b"fizzit/hkdf/selo/v1"


def _aead(privada: X25519PrivateKey, publica: X25519PublicKey, partes: bytes) -> AESGCM:
    """`partes`: as duas públicas, para o selo só valer entre elas."""
    return AESGCM(
        HKDF(algorithm=hashes.SHA256(), length=_CHAVE, salt=partes, info=_INFO).derive(
            privada.exchange(publica)
        )
    )


@final
class SeloPublico:
    """A parte que vai ao processo que sela. Não é segredo e não abre nada."""

    __slots__ = ("_bruta", "_publica")

    def __init__(self, publica: bytes) -> None:
        if len(publica) != _CHAVE:
            raise ValueError("a parte pública do selo tem 32 bytes")
        self._bruta = bytes(publica)
        self._publica = X25519PublicKey.from_public_bytes(self._bruta)

    def __bytes__(self) -> bytes:
        return self._bruta

    def selar(self, dado: bytes, *, associado: bytes) -> bytes:
        """`associado` prende o selado à linha dele: abrir exige o mesmo."""
        efemera = X25519PrivateKey.generate()
        publica = efemera.public_key().public_bytes_raw()
        nonce = os.urandom(_NONCE)
        aead = _aead(efemera, self._publica, publica + self._bruta)
        return _VERSAO + publica + nonce + aead.encrypt(nonce, dado, associado)


@final
class ChaveDoSelo:
    """A parte privada, só no processo do atendimento. Opaca: sem material em `repr` nem pickle."""

    __slots__ = ("_privada", "publico")

    def __init__(self, privada: bytes) -> None:
        if len(privada) != _CHAVE:
            raise ValueError("a chave do selo tem 32 bytes")
        self._privada = X25519PrivateKey.from_private_bytes(privada)
        self.publico = SeloPublico(self._privada.public_key().public_bytes_raw())

    def abrir(self, selado: bytes, *, associado: bytes) -> bytes:
        """O dado, ou `CifraIlegivel`: outra chave, outro contexto, alterado ou truncado."""
        if len(selado) >= _MINIMO and selado[:1] == _VERSAO:
            publica, nonce = selado[1 : 1 + _CHAVE], selado[1 + _CHAVE : _INICIO]
            try:
                aead = _aead(
                    self._privada,
                    X25519PublicKey.from_public_bytes(publica),
                    publica + bytes(self.publico),
                )
                return aead.decrypt(nonce, selado[_INICIO:], associado)
            except (InvalidTag, ValueError):  # ValueError: ponto efêmero degenerado
                pass
        raise CifraIlegivel("selado não abre com esta chave")

    def __repr__(self) -> str:
        return "<chave do selo>"

    def __reduce__(self) -> NoReturn:
        raise TypeError("a chave do selo não se serializa")
