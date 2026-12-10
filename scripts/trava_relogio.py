"""Trava de leitores e escritor entre os workers do `pytest-xdist` (testes de relógio).

Teste que mede tempo de parede contra um orçamento (`time.perf_counter() - inicio < limite`) não
tolera dividir a CPU com os outros workers: em `-n 6` ou mais, entradas adversariais que levam
2,5 s em série passam do limite de 3 s. Esses testes não são afrouxados nem pulados; rodam
sozinhos. Cada teste comum toma, como leitor, o byte do seu worker num arquivo de trava; o teste de
relógio toma, como escritor, o byte 0 (um escritor por vez) e depois os bytes de todos os workers,
em ordem. Enquanto ele roda, nenhum outro teste da mesma execução roda. Sem impasse: leitor só
segura o próprio byte e nunca espera com ele preso; escritor só espera segurando o byte 0 e os
bytes já tomados, em ordem crescente.

Trava de faixa de bytes do sistema (`fcntl.lockf` no POSIX, `msvcrt.locking` no Windows); o
sistema a solta se o processo morrer.
"""

from __future__ import annotations

import ast
import inspect
import os
import sys
import textwrap
import time
import types
from collections.abc import Callable
from pathlib import Path
from typing import IO

ESPERA = 0.02


def _travar(arquivo: IO[bytes], inicio: int, tamanho: int) -> None:
    if sys.platform == "win32":
        import msvcrt

        while True:
            arquivo.seek(inicio)
            try:
                msvcrt.locking(arquivo.fileno(), msvcrt.LK_NBLCK, tamanho)
                return
            except OSError:
                time.sleep(ESPERA)
    else:
        import fcntl

        fcntl.lockf(arquivo.fileno(), fcntl.LOCK_EX, tamanho, inicio, os.SEEK_SET)


def _soltar(arquivo: IO[bytes], inicio: int, tamanho: int) -> None:
    if sys.platform == "win32":
        import msvcrt

        arquivo.seek(inicio)
        msvcrt.locking(arquivo.fileno(), msvcrt.LK_UNLCK, tamanho)
    else:
        import fcntl

        fcntl.lockf(arquivo.fileno(), fcntl.LOCK_UN, tamanho, inicio, os.SEEK_SET)


class TravaDeRelogio:
    """Byte 0: vez do escritor. Byte 1 + i: worker i rodando teste comum."""

    def __init__(self, caminho: Path, indice: int, total: int) -> None:
        self.indice = indice
        self.total = total
        self.escritor = False
        self._arquivo = caminho.open("a+b")
        if self._arquivo.seek(0, os.SEEK_END) < total + 1:
            self._arquivo.write(b"\0" * (total + 1))
            self._arquivo.flush()

    def leitor_entra(self) -> None:
        _travar(self._arquivo, 1 + self.indice, 1)

    def leitor_sai(self) -> None:
        _soltar(self._arquivo, 1 + self.indice, 1)

    def escritor_entra(self) -> None:
        if self.escritor:
            return
        _travar(self._arquivo, 0, 1)
        for worker in range(self.total):
            _travar(self._arquivo, 1 + worker, 1)
        self.escritor = True

    def escritor_sai(self) -> None:
        if not self.escritor:
            return
        for worker in reversed(range(self.total)):
            _soltar(self._arquivo, 1 + worker, 1)
        _soltar(self._arquivo, 0, 1)
        self.escritor = False

    def fechar(self) -> None:
        self.escritor_sai()
        self._arquivo.close()


def _nomes_chamados(funcao: Callable[..., object]) -> tuple[set[str], bool]:
    """Nomes chamados pela função e se ela própria lê `perf_counter`."""
    try:
        arvore = ast.parse(textwrap.dedent(inspect.getsource(funcao)))
    except (OSError, TypeError, SyntaxError):
        return set(), False
    chamados: set[str] = set()
    mede = False
    for no in ast.walk(arvore):
        if isinstance(no, ast.Attribute) and no.attr == "perf_counter":
            mede = True
        if isinstance(no, ast.Name) and no.id == "perf_counter":
            mede = True
        if isinstance(no, ast.Call) and isinstance(no.func, ast.Name):
            chamados.add(no.func.id)
    return chamados, mede


def mede_relogio(funcao: Callable[..., object], modulo: types.ModuleType | None) -> bool:
    """Teste que lê `perf_counter`, direto ou por função do próprio módulo que lê."""
    chamados, mede = _nomes_chamados(funcao)
    if mede:
        return True
    if modulo is None:
        return False
    ajudantes = [getattr(modulo, nome, None) for nome in chamados]
    return any(
        isinstance(a, types.FunctionType)
        and a.__module__ == modulo.__name__
        and _nomes_chamados(a)[1]
        for a in ajudantes
    )
