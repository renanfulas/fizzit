"""Cifra da quarentena sobre a cifra por conta de `core/base` (C0.4b; ADR-11, ADR-57).

A quarentena da célula usa uma chave dedicada: a chave da pseudo-conta reservada
`quarentena-<celula>`, criada e lida no cofre como a de qualquer conta (`core.base.api`). Essa
chave só cifra entrada ainda sem conta (exceção restrita da ADR-57 à ADR-11); ao reprocessar, o
corpo decifrado segue para a admissão normal, que recifra com a chave da conta.
"""

from __future__ import annotations

from core.base.api import ChaveDaConta, ChaveDeOutraConta, cifrar, decifrar
from core.entrada.dominio.conta import conta_da_quarentena

# Dado associado: o cifrado da quarentena não abre como outro dado da mesma chave.
_ASSOCIADO = b"entrada_quarentena/conteudo_cifrado/v1"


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
