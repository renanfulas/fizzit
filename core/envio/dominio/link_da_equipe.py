"""Texto do link de detalhe enviado à equipe (ADR-74, ADR-92).

Leva só a conta, o id do registro e um segredo aleatório, assinados com chave própria do link.
Loja, pedido, destinatário e validade ficam no banco. O link é credencial: não vai a log.
"""

from __future__ import annotations

import hmac
import re
import uuid
from base64 import b64decode, urlsafe_b64encode
from dataclasses import dataclass, field
from hashlib import sha256

_VERSAO = "v1"
_FINALIDADE = b"fizzit/canal-da-equipe/link-de-detalhe\x00"
_FORMATO = re.compile(rf"{_VERSAO}\.([A-Za-z0-9_-]{{1,256}})\.([A-Za-z0-9_-]{{43}})")


@dataclass(frozen=True)
class LinkLido:
    conta: str
    id: uuid.UUID
    segredo: str = field(repr=False)


def resumo_do_segredo(segredo: str) -> bytes:
    """O que o banco guarda: com ele não se remonta o link."""
    return sha256(segredo.encode("ascii")).digest()


def _codificar(dados: bytes) -> str:
    return urlsafe_b64encode(dados).rstrip(b"=").decode("ascii")


class AssinaturaDoLink:
    def __init__(self, chave: bytes) -> None:
        if len(chave) < 32:
            raise ValueError("chave de assinatura precisa ter ao menos 32 bytes")
        self._chave = chave

    def montar(self, link: LinkLido) -> str:
        corpo = _codificar(f"{link.conta}|{link.id.hex}|{link.segredo}".encode("ascii"))
        mensagem = f"{_VERSAO}.{corpo}"
        return f"{mensagem}.{self._assinar(mensagem)}"

    def ler(self, token: str) -> LinkLido | None:
        """Os dados só de um link que esta chave assinou; qualquer outro texto dá ``None``."""
        partes = _FORMATO.fullmatch(token)
        if partes is None:
            return None
        corpo, assinatura = partes.groups()
        if not hmac.compare_digest(self._assinar(f"{_VERSAO}.{corpo}"), assinatura):
            return None
        try:
            texto = b64decode(corpo + "=" * (-len(corpo) % 4), altchars=b"-_", validate=True)
            conta, link_id, segredo = texto.decode("ascii").split("|")
            return LinkLido(conta, uuid.UUID(hex=link_id), segredo)
        except ValueError:
            return None

    def _assinar(self, mensagem: str) -> str:
        return _codificar(
            hmac.digest(self._chave, _FINALIDADE + mensagem.encode("ascii"), "sha256")
        )
