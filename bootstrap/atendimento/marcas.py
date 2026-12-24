"""A marca do banco guardada fora dele (#137, B2).

O despachante soma um à marca da conta a cada volta que admite envio; o mesmo valor é gravado aqui
antes da chamada ao provedor. Um restore volta a marca do banco e não volta a daqui, e o envio
para sozinho. Por isso o registro **nunca** entra no backup nem no restore do banco.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Protocol

_CONTA = re.compile(r"[a-z0-9-]{1,64}")


class RegistroDaMarca(Protocol):
    def ler(self, conta: str) -> int | None:
        """A última marca gravada, ou `None` se não há registro da conta."""

    def avancar(self, conta: str, marca: int) -> None:
        """Grava a marca de forma durável antes de voltar; nunca diminui."""


class MarcasEmMemoria:
    """Para teste e eval: vive no processo."""

    def __init__(self) -> None:
        self.marcas: dict[str, int] = {}

    def ler(self, conta: str) -> int | None:
        return self.marcas.get(conta)

    def avancar(self, conta: str, marca: int) -> None:
        self.marcas[conta] = max(marca, self.marcas.get(conta, marca))


class MarcasEmArquivo:
    """Um arquivo por conta numa pasta local, para desenvolvimento. Nunca para produção."""

    def __init__(self, pasta: Path) -> None:
        self._pasta = pasta

    def _caminho(self, conta: str) -> Path:
        if not _CONTA.fullmatch(conta):
            raise ValueError("conta fora do formato")
        return self._pasta / f"{conta}.marca"

    def ler(self, conta: str) -> int | None:
        try:
            return int(self._caminho(conta).read_text(encoding="ascii"))
        except FileNotFoundError:
            return None

    def avancar(self, conta: str, marca: int) -> None:
        atual = self.ler(conta)
        if atual is not None and atual >= marca:
            return
        caminho = self._caminho(conta)
        self._pasta.mkdir(parents=True, exist_ok=True)
        temporario = caminho.with_suffix(".tmp")
        with temporario.open("w", encoding="ascii") as arquivo:
            arquivo.write(str(marca))
            arquivo.flush()
            os.fsync(arquivo.fileno())
        os.replace(temporario, caminho)
        if os.name != "nt":  # no Windows não há fsync de pasta
            pasta = os.open(self._pasta, os.O_RDONLY)
            try:
                os.fsync(pasta)
            finally:
                os.close(pasta)
