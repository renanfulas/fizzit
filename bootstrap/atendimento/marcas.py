"""A marca do banco guardada fora dele (#137, B2).

O despachante soma um à marca da conta a cada volta que admite envio; o mesmo valor é gravado aqui
antes da chamada ao provedor. Um restore volta a marca do banco e não volta a daqui, e o envio
para sozinho. Por isso o registro **nunca** entra no backup nem no restore do banco.
"""

from __future__ import annotations

import os
import re
import threading
from pathlib import Path
from typing import Protocol

from contracts.conta import id_de_conta_valido

_MARCA = re.compile(r"[0-9]{1,18}")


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
    """Um arquivo por conta numa pasta local, para desenvolvimento. Nunca para produção.

    Um processo do atendimento por conta (F0): a trava é do processo, e dois processos poderiam
    fazer o registro diminuir.
    """

    def __init__(self, pasta: Path) -> None:
        self._pasta = pasta
        self._trava = threading.Lock()

    def _caminho(self, conta: str) -> Path:
        if not id_de_conta_valido(conta):
            raise ValueError("conta fora do formato")
        return self._pasta / f"{conta}.marca"

    def ler(self, conta: str) -> int | None:
        try:
            texto = self._caminho(conta).read_text(encoding="ascii")
        except FileNotFoundError:
            return None
        if not _MARCA.fullmatch(texto):
            raise ValueError("registro da marca corrompido")
        return int(texto)

    def avancar(self, conta: str, marca: int) -> None:
        with self._trava:
            self._avancar(conta, marca)

    def _avancar(self, conta: str, marca: int) -> None:
        atual = self.ler(conta)
        if atual is not None and atual >= marca:
            return
        caminho = self._caminho(conta)
        self._pasta.mkdir(parents=True, exist_ok=True)
        temporario = caminho.with_suffix(f".{os.getpid()}.tmp")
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
