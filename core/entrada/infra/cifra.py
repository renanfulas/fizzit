"""Cifra da quarentena sobre a cifra por conta de `core/base` (C0.4b; ADR-11, ADR-57).

A quarentena da célula usa uma chave dedicada: a chave da pseudo-conta reservada
`quarentena-<celula>`, criada e lida no cofre como a de qualquer conta (`core.base.api`). Essa
chave só cifra entrada ainda sem conta (exceção restrita da ADR-57 à ADR-11); ao reprocessar, o
corpo decifrado segue para a admissão normal, que recifra com a chave da conta.

O item da quarentena na própria conta (`motivo` `interpretacao`, ADR-100) não usa essa chave: é
cifrado com a chave da conta (`cifrar_conteudo_da_conta`).
"""

from __future__ import annotations

import uuid

from core.base.api import ChaveDaConta, ChaveDeOutraConta, cifrar, decifrar
from core.entrada.dominio.conta import conta_da_quarentena

# Dado associado: o cifrado da quarentena não abre como outro dado da mesma chave.
_ASSOCIADO = b"entrada_quarentena/conteudo_cifrado/v1"

# Item da quarentena na própria conta (ADR-100): dado associado com tabela, linha e campo, como o
# resto do que a conta cifra; o cifrado copiado para outra linha não abre.
_SEPARADOR = b"\x1f"
_TABELA = b"core.entrada_quarentena"
_CAMPO = b"conteudo_cifrado"


def _associado_da_conta(linha: uuid.UUID) -> bytes:
    return _SEPARADOR.join((_TABELA, linha.bytes, _CAMPO))


def cifrar_conteudo_da_conta(chave: ChaveDaConta, dado: bytes, *, linha: uuid.UUID) -> bytes:
    """Cifra o conteúdo do item `interpretacao` com a chave da conta (ADR-11, ADR-100)."""
    return cifrar(chave, dado, associado=_associado_da_conta(linha))


def decifrar_conteudo_da_conta(chave: ChaveDaConta, dado: bytes, *, linha: uuid.UUID) -> bytes:
    """Abre o conteúdo do item `interpretacao`; `CifraIlegivel` se não é desta chave e linha."""
    return decifrar(chave, dado, associado=_associado_da_conta(linha))


class CifraDaQuarentenaPorChave:
    """`CifraDaQuarentena` com a chave da pseudo-conta da quarentena da célula.

    O `bootstrap/` obtém a chave com `core.base.api.chave_da_conta(cofre, mestra,
    conta_da_quarentena(celula))`. Chave de outra conta levanta `ChaveDeOutraConta`.
    """

    __slots__ = ("_chave",)

    def __init__(self, chave: ChaveDaConta, *, celula: str) -> None:
        if type(chave) is not ChaveDaConta or chave.conta != conta_da_quarentena(celula):
            raise ChaveDeOutraConta("a chave não é a da quarentena desta célula")
        self._chave = chave

    def cifrar(self, dado: bytes) -> bytes:
        return cifrar(self._chave, dado, associado=_ASSOCIADO)

    def decifrar(self, dado: bytes) -> bytes:
        return decifrar(self._chave, dado, associado=_ASSOCIADO)

    def __repr__(self) -> str:
        return "CifraDaQuarentenaPorChave(<chave>)"
