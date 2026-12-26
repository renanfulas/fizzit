"""Canais em que as notas pararam porque uma saiu pública (ADR-125).

Só uma pessoa religa: confere a conversa no provedor e apaga o registro do canal. Na dúvida, o
canal fica parado.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Protocol

from contracts.canal import CanalRef


class NotasParadas(Protocol):
    def parada(self, canal: CanalRef) -> bool: ...

    def parar(self, canal: CanalRef) -> bool:
        """`False` se a parada vale só neste processo."""
        ...


class NotasParadasEmMemoria:
    def __init__(self) -> None:
        self._canais: set[CanalRef] = set()

    def parada(self, canal: CanalRef) -> bool:
        return canal in self._canais

    def parar(self, canal: CanalRef) -> bool:
        self._canais.add(canal)
        return True


class NotasParadasEmArquivo:
    """Um arquivo por canal parado, fora do banco: o restore não religa as notas.

    A pasta precisa existir: pasta que não está lá é volume não montado, não canal livre.
    """

    def __init__(self, diretorio: Path) -> None:
        if not diretorio.is_dir():
            raise ValueError("a pasta das notas paradas não existe")
        self._diretorio = diretorio
        self._memoria = NotasParadasEmMemoria()

    def _arquivo(self, canal: CanalRef) -> Path:
        nome = hashlib.sha256(f"{canal.tenant_id}\x1f{canal.id}".encode()).hexdigest()[:32]
        return self._diretorio / nome

    def parada(self, canal: CanalRef) -> bool:
        if self._memoria.parada(canal):
            return True
        try:
            self._arquivo(canal).stat()
        except FileNotFoundError:
            return not self._diretorio.is_dir()
        except OSError:
            return True
        return True

    def parar(self, canal: CanalRef) -> bool:
        self._memoria.parar(canal)  # vale neste processo mesmo que o disco falhe
        try:
            self._arquivo(canal).write_text(
                f"conta={canal.tenant_id}\ncanal={canal.id}\n", encoding="utf-8"
            )
        except OSError:
            return False
        return True
